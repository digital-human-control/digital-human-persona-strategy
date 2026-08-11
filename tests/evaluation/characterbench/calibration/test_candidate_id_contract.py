"""`mapping_candidate_id` 的两层校验合同（`#37` §7.3，`#24` PR3 RED）。

## 为什么必须是两层而不是一个函数

`#37` §7.3 把理由写得很直接：摘要函数 `candidate_id_digest_v1()` 的输入是**一组 ID**，
没有、也不应该有 `record_persona_id`。若只冻结一个两参数的 validator，实现者只能四选一：

    改摘要函数签名 · 给 validator 加可选参数 · 让摘要路径绕开校验 · 写两个同名不同行为的函数

四条路都会让「统一 validator」名存实亡。因此冻结**两个名字不同、职责不同**的函数：

    parse_mapping_candidate_id(cid)                   形状层  → candidate_id_digest_v1() 调用
    validate_mapping_candidate_binding(cid, persona)  绑定层  → CalibrationRecord 校验调用

## 本文件最关键的一组：拆层证明

「形状合法但属于另一个 persona」的 ID：

    形状层  放行     ← 它没有记录可比，按设计就该放行
    绑定层  拒绝

**两条各有测试，缺一则分层未被证明**——只写「绑定层拒绝」的话，一个把两层合并成同一个
函数的实现同样能通过，而那正是本节要防的退化。

## 放在 schema.py 的理由

核心层唯一无环的既有位置。`validation.py` 已经 `from .schema import ...`，形状层若放
那里、再让 `CalibrationRecord`（在 `schema.py`）调用，就成环了。而绑定层的调用方正是
`CalibrationRecord`，所以两层跟着它走。`re` 不在无写盘门禁的 `_FORBIDDEN_IMPORT_ROOTS`
里，放核心层不违反边界。

> **`candidate_id_digest_v1` 的落点尚未裁定**，它的消费方是 manifest 生成（`io/` 侧），
> 与本文件两层的消费方不同，另行处理。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.schema import (
    ParsedCandidateId,
    parse_mapping_candidate_id,
    validate_mapping_candidate_binding,
)
from tests.evaluation.characterbench.calibration.candidate_identity_fixtures import (
    make_candidate_identity,
)


# ---------------------------------------------------------------- 形状层：正向

def test_parse_returns_persona_id_and_digest():
    persona_id, cid = make_candidate_identity("alpha", 1)
    parsed = parse_mapping_candidate_id(cid)
    assert parsed.persona_id == persona_id
    assert parsed.digest == f"{1:016x}"


def test_parse_result_is_a_named_pair():
    """返回值要能按名取用。`#37` 冻结的是 `ParsedCandidateId(persona_id, digest)` 两项。

    只断言可解包不够——那样 `tuple` 也能过，而调用方按名访问时会炸。
    """
    _, cid = make_candidate_identity("beta", 2)
    parsed = parse_mapping_candidate_id(cid)
    assert parsed.persona_id
    assert parsed.digest
    assert tuple(parsed) == (parsed.persona_id, parsed.digest)
    assert isinstance(parsed, ParsedCandidateId)


def test_helper_produces_shape_legal_ids():
    """测试 helper 自己也要过生产校验。

    helper **不复制生产正则**（否则同一条规则会有两份实现各自漂移），因此它构造出来的
    东西是否真的合法，只能由生产 parser 回答。这条一旦红，说明 helper 与合同脱钩了。
    """
    for label, ordinal in [("alpha", 0), ("mr1", 17), ("中文角色", 255)]:
        persona_id, cid = make_candidate_identity(label, ordinal)
        assert parse_mapping_candidate_id(cid).persona_id == persona_id


def test_empty_safe_name_is_legal():
    """角色名全是空白时生产端会产出 `persona__<6hex>`。

    `#37` §7.3 第 4 条：正则用 `*` 而非 `+` 正是为它。**这不是宽松，是与生成器一致**——
    生成器能产出的形状，校验就必须接受，否则真实数据会被自己的门禁挡在外面。
    """
    assert parse_mapping_candidate_id("cand:persona__aabbcc:0123456789abcdef").persona_id == (
        "persona__aabbcc"
    )


def test_cjk_safe_name_is_legal():
    """`[\\w一-鿿]` 白名单含中日韩字符——`_slugify_persona_id()` 只替换非字词字符。"""
    assert parse_mapping_candidate_id(
        "cand:persona_测试角色_aabbcc:0123456789abcdef"
    ).persona_id == "persona_测试角色_aabbcc"


# ---------------------------------------------------------------- 形状层：反向

def test_parse_rejects_non_str():
    """`type(cid) is not str` → TypeError。

    不用 `isinstance`：将来若有人传一个 `str` 子类的路径对象，静默通过比报错危险得多。
    """
    for bad in (None, 123, b"cand:persona_a_aabbcc:0123456789abcdef", ["cand"]):
        with pytest.raises(TypeError):
            parse_mapping_candidate_id(bad)


@pytest.mark.parametrize(
    "cid, why",
    [
        ("cand:persona_a_aabbcc", "只有两段"),
        ("cand:persona_a_aabbcc:0123456789abcdef:extra", "四段"),
        ("persona_a_aabbcc:0123456789abcdef", "缺 cand 前缀且只有两段"),
        ("", "空串"),
        (":::", "全是分隔符"),
    ],
)
def test_parse_requires_exactly_three_segments(cid, why):
    """恰好三段，不多不少。

    `#37` §7.3 第 1 条：`persona_id` 不可能含 `:`——`safe_name` 由
    `re.sub(r"[^\\w一-鿿]", "_", ...)` 产生，冒号会被替换成 `_`，所以按 `:` 切分无歧义。
    """
    with pytest.raises(ValueError):
        parse_mapping_candidate_id(cid)


@pytest.mark.parametrize("prefix", ["can", "candi", "CAND", "Cand", "", "x"])
def test_parse_rejects_wrong_prefix(prefix):
    with pytest.raises(ValueError):
        parse_mapping_candidate_id(f"{prefix}:persona_a_aabbcc:0123456789abcdef")


@pytest.mark.parametrize(
    "persona_id, why",
    [
        ("persona_a_aabbc", "short hash 只有 5 位"),
        ("persona_a_aabbccd", "short hash 有 7 位"),
        ("persona_a_AABBCC", "short hash 大写"),
        ("persona_a_aabbcg", "short hash 含非十六进制字符 g"),
        ("person_a_aabbcc", "前缀不是 persona_"),
        ("persona_aabbcc", "缺少 safe_name 与 short hash 之间的分隔"),
        ("persona_a-b_aabbcc", "safe_name 含连字符，生成器不可能产出"),
        ("persona_a b_aabbcc", "safe_name 含空格，生成器已去空白"),
        ("", "空 persona_id"),
    ],
)
def test_parse_rejects_malformed_persona_id(persona_id, why):
    with pytest.raises(ValueError):
        parse_mapping_candidate_id(f"cand:{persona_id}:0123456789abcdef")


@pytest.mark.parametrize(
    "digest, why",
    [
        ("0123456789abcde", "15 位"),
        ("0123456789abcdef0", "17 位"),
        ("0123456789ABCDEF", "大写"),
        ("0123456789abcdeg", "含非十六进制字符 g"),
        ("", "空"),
        ("0123456789abcde ", "尾随空格"),
    ],
)
def test_parse_rejects_malformed_digest(digest, why):
    with pytest.raises(ValueError):
        parse_mapping_candidate_id(f"cand:persona_a_aabbcc:{digest}")


@pytest.mark.parametrize(
    "cid",
    [
        "cand:persona_a_aabbcc:0123456789abcdef\n",
        "\ncand:persona_a_aabbcc:0123456789abcdef",
        "cand:persona_a\n_aabbcc:0123456789abcdef",
        "cand:persona_a_aabbcc:0123456789abcdef\r",
    ],
)
def test_parse_rejects_embedded_newlines(cid):
    """含换行的 ID 必须在**形状层**就被拒。

    `#37` §1.3 实测过一次真实碰撞：不做形状校验时，`["a", "b"]` 与 `["a\\nb"]` 的
    `"\\n".join(sorted(...))` payload 都是 `b"a\\nb"`，`candidate_id_digest_v1` 摘要完全相同。

    **这条保证必须由形状层单独提供**——摘要路径拿不到 `record_persona_id`，永远调不到
    绑定层。`fullmatch` 天然拒绝尾随换行（`re.match` 不会）。
    """
    with pytest.raises(ValueError):
        parse_mapping_candidate_id(cid)


# ---------------------------------------------------------------- 绑定层

def test_binding_accepts_matching_persona():
    persona_id, cid = make_candidate_identity("gamma", 3)
    validate_mapping_candidate_binding(cid, persona_id)      # 不抛即通过


def test_binding_rejects_mismatched_persona():
    _, cid = make_candidate_identity("gamma", 3)
    other_persona_id, _ = make_candidate_identity("delta", 3)
    with pytest.raises(ValueError):
        validate_mapping_candidate_binding(cid, other_persona_id)


@pytest.mark.parametrize(
    "cid",
    [
        "cand:persona_a_aabbcc",                      # 段数错
        "cand:persona_a_AABBCC:0123456789abcdef",     # persona 形状错
        "cand:persona_a_aabbcc:0123456789ABCDEF",     # digest 形状错
        "cand:persona_a_aabbcc:0123456789abcdef\n",   # 含换行
    ],
)
def test_binding_delegates_shape_rejection(cid):
    """绑定层必须先过形状层——形状非法的 ID 在绑定层同样被拒。

    不是「顺便也拒」：`#37` §7.3 要求绑定层**内部调用**形状层而不是复制正则，
    两套正则各自演化正是本节要防的事。
    """
    with pytest.raises(ValueError):
        validate_mapping_candidate_binding(cid, "persona_a_aabbcc")


@pytest.mark.parametrize("segment", ["persona", "digest"])
def test_shape_layer_uses_fullmatch_not_search(segment):
    """`#37` §7.3 第 2 条点名 `fullmatch` 而非 `search`。

    **这条测试初版通过的原因是错的**，留作教训：原来构造的是 `f"XX{cid}YY"`，它被
    `prefix != "cand"` 拦下，**根本没走到正则**——一条声称在测 fullmatch 的测试，
    实际测的是前缀检查。

    正则本身带 `^` 与 `$`，所以「中间合法、前后有垃圾」在 `search` 下也不通过。
    `fullmatch` 与 `search` 唯一的行为差是**尾随换行**：`$` 会在末尾换行**之前**匹配，
    于是 `search` 放行而 `fullmatch` 拒绝。实测：

        P.fullmatch("persona_a_aabbcc\\n")  →  None
        P.search   ("persona_a_aabbcc\\n")  →  <Match 'persona_a_aabbcc'>

    因此这里把换行放进**段内**，段数与前缀都保持合法，让失败只可能来自该段的正则。
    """
    persona_id = "persona_a_aabbcc"
    digest = "0123456789abcdef"
    if segment == "persona":
        cid = f"cand:{persona_id}\n:{digest}"
    else:
        cid = f"cand:{persona_id}:{digest}\n"

    assert len(cid.split(":")) == 3, "构造必须保持三段，否则会被段数检查顺便拦下"
    assert cid.split(":")[0] == "cand", "构造必须保持合法前缀，否则测不到正则"

    with pytest.raises(ValueError):
        parse_mapping_candidate_id(cid)
    with pytest.raises(ValueError):
        validate_mapping_candidate_binding(cid, persona_id)


# ---------------------------------------------------------------- 拆层证明（最关键）

def test_shape_legal_but_wrong_persona_passes_shape_layer():
    """**形状层按设计放行**——它没有记录可比。

    与下一条组成拆层证明。只有下一条时，一个把两层合并成同一函数的实现也能通过。
    """
    _, cid = make_candidate_identity("owner_a", 1)
    parsed = parse_mapping_candidate_id(cid)                 # 不抛
    assert parsed.persona_id.startswith("persona_owner_a_")


def test_shape_legal_but_wrong_persona_fails_binding_layer():
    """**绑定层拒绝**同一个 ID。

    这一类最危险：它「结构看起来像 ID、但属于另一个 persona」，能一路通过摘要与覆盖检查。
    """
    _, cid = make_candidate_identity("owner_a", 1)
    victim_persona_id, _ = make_candidate_identity("owner_b", 1)
    with pytest.raises(ValueError):
        validate_mapping_candidate_binding(cid, victim_persona_id)


def test_layers_are_not_the_same_function():
    """同一输入下两层结论相反，证明分层真的生效而不是退化成同一个函数。

    把上面两条合成一条断言：形状层放行 **且** 绑定层拒绝，必须同时成立。
    """
    _, cid = make_candidate_identity("owner_a", 1)
    other_persona_id, _ = make_candidate_identity("owner_b", 1)

    parse_mapping_candidate_id(cid)                          # 形状层：放行
    with pytest.raises(ValueError):                          # 绑定层：拒绝
        validate_mapping_candidate_binding(cid, other_persona_id)


def test_binding_goes_through_the_shape_layer(monkeypatch):
    """绑定层**必须经过**形状层，不得复制第二份正则。

    这是 `#37` §7.3「绑定层内部调用形状层，不复制正则」的机器证明：把形状层换成一个
    会记账的实现，绑定层跑一次后计数必须 > 0。若将来有人在绑定层内联一份正则，
    本条会红——而单看行为的测试全都还是绿的。
    """
    from evaluation.characterbench.calibration import schema as schema_module

    calls: list[str] = []
    real = schema_module.parse_mapping_candidate_id

    def counting(cid):
        calls.append(cid)
        return real(cid)

    monkeypatch.setattr(schema_module, "parse_mapping_candidate_id", counting)

    persona_id, cid = make_candidate_identity("zeta", 9)
    schema_module.validate_mapping_candidate_binding(cid, persona_id)

    assert calls == [cid], f"绑定层未经过形状层（调用记录：{len(calls)} 次）"


# ---------------------------------------------------------------- helper 的排序性质

def test_helper_digest_is_fixed_width():
    """固定宽度是迁移旧 fixture 的前提。

    `sampling.py` 按 `mapping_candidate_id` 排序；变宽的 digest 会让迁移后的顺序漂移，
    导致 sampling 测试因为**与 ID 合同无关**的原因转红。
    """
    for ordinal in (0, 1, 15, 16, 255, 4096):
        _, cid = make_candidate_identity("w", ordinal)
        assert len(cid.rsplit(":", 1)[1]) == 16


def test_helper_lexical_order_matches_ordinal_order():
    """同一 label 下，词法序 == ordinal 数值序。

    有了这条，迁移旧 fixture 时才能**显式重建**原有的排序关系，而不是靠「看起来顺序没变」。
    """
    ids = [make_candidate_identity("same", n)[1] for n in (0, 1, 2, 9, 10, 11, 255)]
    assert ids == sorted(ids)


def test_helper_rejects_bool_ordinal():
    """`bool` 是 `int` 子类；`True` 会产出与 `1` 相同的 digest，让两条 fixture 撞车。"""
    with pytest.raises(TypeError):
        make_candidate_identity("w", True)
