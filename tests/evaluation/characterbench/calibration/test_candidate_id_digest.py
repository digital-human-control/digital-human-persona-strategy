"""`candidate_id_digest_v1` 的合同（`#37` §1.3 / 设计文档 §7.0，`#24` PR3）。

## 这组测试要挡的具体缺陷

摘要函数是**公开 manifest 里唯一代表整组 candidate ID 的值**（设计文档 §7.0：ID 列表
本身等于公开角色名单，只能发布聚合摘要）。它一旦漂移，公开产物与私有批次就再也对不上，
而且没有第二条路径能发现——公开侧已经没有 ID 列表可比。

四类缺陷，每类各自证明：

1. **少了 `sorted()`** → 摘要随插入顺序漂移。用**乱序输入 + 字面量 golden** 挡。
2. **静默去重**（把签名当 `AbstractSet` 用）→ 上游 selection group 构建错误被吞掉。
3. **省掉形状校验** → `["a","b"]` 与 `["a\\nb"]` 的 payload 都是 `b"a\\nb"`，摘要完全相同。
   这条碰撞在下面用 `hashlib` 直接算出来，不是推测。
4. **绕开形状层**（自己写一份判断，或者干脆删掉）→ 合法输入的 golden 仍然全绿，
   只有非法输入测试能间接发现。用 spy 直接证明每个 ID 都真的过了 parser。

## golden 是手工冻结的字面量

`#37` §6.1 点名的自证写法是「期望值由被测对象自己算」。这里的三个 golden 都是把
payload 手写出来、用独立的 `hashlib` 一次算出、再粘成字面量的：

    'cand:persona_alpha_0f1e2d:0000000000000001\\n'
    'cand:persona_beta_9a8b7c:00000000000000a0\\n'
    'cand:persona_gamma_c1a2b3:00000000000000ff'

**期望值里不调用生产的 parser，也不调用生产的排序。** 测试内出现的 `hashlib` 只用于
证明「若不排序/不校验会怎样」这类反例，从不用来生成 golden 本身。

ID 用字面量而不是 `candidate_identity_fixtures.make_candidate_identity()`：golden 的
可复核性要求读者能直接看见被哈希的那串字节，而 helper 的 `short_hash` 来自 sha1，在
源码里看不出来。
"""
from __future__ import annotations

import hashlib
import itertools

import pytest

from evaluation.characterbench.calibration import candidate_identity
from evaluation.characterbench.calibration.candidate_identity import (
    candidate_id_digest_v1,
)

# ---------------------------------------------------------------- 手工冻结的 golden

#: `sha256(b"")`。`#37` §1.3 明确允许空集合并把它冻结为 golden vector——抽样核心自己
#: 把空结果定义为合法（空池且 `target_total == 0`），摘要原语不应比它更严格。
EMPTY_DIGEST = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

#: 三个形状合法的 ID，**按码位升序**写在这里（`alpha` < `beta` < `gamma`，前缀相同）。
SORTED_IDS = (
    "cand:persona_alpha_0f1e2d:0000000000000001",
    "cand:persona_beta_9a8b7c:00000000000000a0",
    "cand:persona_gamma_c1a2b3:00000000000000ff",
)

#: 传给被测函数的顺序：**乱序**。若实现漏了 `sorted()`，算出来的就不是下面这个值。
UNSORTED_IDS = (SORTED_IDS[2], SORTED_IDS[0], SORTED_IDS[1])

#: `sha256("\\n".join(SORTED_IDS).encode("utf-8"))`，独立算出后粘贴。
TRIPLE_DIGEST = "5a24556c654e4743ae7b1de0effc692d78abf0cbb01795503350d69a951abbf7"

#: 单元素：payload 里没有分隔符，是 `"\\n".join` 的边界。
SINGLE_DIGEST = "6c50a46b6f148a252ba6a3c9d46f4277f631f04536b7c2e7983d0ce1ed56e2e5"


# ---------------------------------------------------------------- golden vectors

def test_empty_collection_matches_sha256_of_empty_bytes():
    assert candidate_id_digest_v1([]) == EMPTY_DIGEST


def test_empty_collection_accepts_any_empty_container():
    """空集合是合法输入这件事不能只对 `list` 成立。"""
    assert candidate_id_digest_v1(()) == EMPTY_DIGEST
    assert candidate_id_digest_v1(set()) == EMPTY_DIGEST


def test_single_id_matches_frozen_golden():
    assert candidate_id_digest_v1([SORTED_IDS[0]]) == SINGLE_DIGEST


def test_unsorted_input_matches_the_sorted_golden():
    """乱序进，golden 出——这一条就是 `sorted()` 的存在证明。"""
    assert candidate_id_digest_v1(UNSORTED_IDS) == TRIPLE_DIGEST


def test_golden_would_not_match_if_sorting_were_dropped():
    """证明上一条有鉴别力：不排序时算出来的是另一个值。

    没有这一条时，`UNSORTED_IDS` 万一被人「顺手整理」成升序，
    `test_unsorted_input_matches_the_sorted_golden` 会退化成一条什么都不证明的用例，
    而且仍然是绿的。这里把「乱序 ≠ 升序」钉成断言。
    """
    unsorted_payload = "\n".join(UNSORTED_IDS)
    assert list(UNSORTED_IDS) != sorted(UNSORTED_IDS), "输入必须是乱序，否则上一条空转"
    assert hashlib.sha256(unsorted_payload.encode("utf-8")).hexdigest() != TRIPLE_DIGEST


def test_digest_is_sixty_four_lowercase_hex():
    digest = candidate_id_digest_v1(SORTED_IDS)
    assert len(digest) == 64
    assert digest == digest.lower()
    assert set(digest) <= set("0123456789abcdef")


# ---------------------------------------------------------------- 顺序无关

def test_reversed_input_yields_the_same_digest():
    assert candidate_id_digest_v1(SORTED_IDS[::-1]) == candidate_id_digest_v1(SORTED_IDS)


def test_every_permutation_yields_exactly_one_digest():
    """3 个 ID 的全部 6 种排列必须收敛到同一个值，且等于 golden。

    只比「正序 == 逆序」会漏掉部分排序缺陷（例如只交换首尾的实现）。
    """
    digests = {candidate_id_digest_v1(p) for p in itertools.permutations(SORTED_IDS)}
    assert digests == {TRIPLE_DIGEST}


def test_container_type_does_not_change_the_digest():
    """摘要只看元素集合与排序结果，不看容器。"""
    assert candidate_id_digest_v1(list(SORTED_IDS)) == TRIPLE_DIGEST
    assert candidate_id_digest_v1(tuple(SORTED_IDS)) == TRIPLE_DIGEST
    assert candidate_id_digest_v1(frozenset(SORTED_IDS)) == TRIPLE_DIGEST


# ---------------------------------------------------------------- 拒绝重复

def test_duplicate_ids_raise():
    with pytest.raises(ValueError):
        candidate_id_digest_v1([SORTED_IDS[0], SORTED_IDS[1], SORTED_IDS[0]])


def test_duplicates_really_change_the_digest():
    """证明「静默去重」不是无害的便利，而是把两种不同输入映射成同一个值。

    `#37` §1.3 的实测结论：`["a","b"]` 与 `["a","b","a"]` 摘要不同。这里用合法 ID 复现，
    同时说明为什么合同选择 raise 而不是 dedup——去重会让上游 selection group 的构建
    错误产出一个看起来完全正常的摘要。
    """
    two = "\n".join(sorted(SORTED_IDS[:2]))
    three_with_dup = "\n".join(sorted([*SORTED_IDS[:2], SORTED_IDS[0]]))
    assert two != three_with_dup
    assert (
        hashlib.sha256(two.encode("utf-8")).hexdigest()
        != hashlib.sha256(three_with_dup.encode("utf-8")).hexdigest()
    )


def test_duplicate_check_runs_before_shape_validation():
    """合同把去重检查写在形状校验**之前**，顺序本身是可观察行为。

    输入同时重复且非法时，两种实现给出的诊断不同。把顺序钉住，免得将来有人改成
    「先 parse 再查重」——那会让「上游把同一个 ID 塞了两次」这类缺陷报成形状错误。
    """
    with pytest.raises(ValueError, match="唯一"):
        candidate_id_digest_v1(["cand:mr0:context", "cand:mr0:context"])


def test_duplicate_error_does_not_echo_candidate_ids():
    """异常消息不得复述 candidate ID 正文。

    数据边界：真实 candidate ID 内嵌角色名 slug，异常会进日志与 CI 输出。允许报数量，
    不允许报正文。
    """
    with pytest.raises(ValueError) as excinfo:
        candidate_id_digest_v1([SORTED_IDS[0], SORTED_IDS[0]])
    message = str(excinfo.value)
    for cid in SORTED_IDS:
        assert cid not in message
        assert cid.split(":")[1] not in message


def test_set_input_can_never_trigger_the_duplicate_check():
    """已知边界：调用方先 `set()` 时，本原语**没有能力**发现重复。

    合同把签名定成 `Collection[str]` 而不是 `AbstractSet[str]`，正是为了让调用方**不要**
    这么做；但类型注解拦不住运行期传进来的 `set`。所以这条不变量的真正防线在装配层
    （RED-2 必须传 list/tuple 并保留重复），不在这里。

    显式记下来，免得日后有人看见「重复 → raise」就以为整条链路已经防住了。
    """
    duplicated = [SORTED_IDS[0], SORTED_IDS[1], SORTED_IDS[0]]
    assert candidate_id_digest_v1(set(duplicated)) == candidate_id_digest_v1(
        SORTED_IDS[:2]
    )


# ---------------------------------------------------------------- 形状校验是合同的一部分

@pytest.mark.parametrize(
    "illegal",
    [
        pytest.param("cand:mr0:context", id="legacy_fixture_shape"),
        pytest.param("", id="empty_string"),
        pytest.param("cand:persona_alpha_0f1e2d", id="two_segments"),
        pytest.param("cand:persona_alpha_0f1e2d:0000000000000001:x", id="four_segments"),
        pytest.param("mapping:persona_alpha_0f1e2d:0000000000000001", id="wrong_prefix"),
        pytest.param("cand:persona_alpha_0F1E2D:0000000000000001", id="uppercase_hash"),
        pytest.param("cand:persona_alpha_0f1e2d:0000000000000001x", id="digest_too_long"),
        pytest.param("cand:persona_alpha_0f1e2d:000000000000000", id="digest_too_short"),
        pytest.param("cand:persona_alpha_0f1e2d:00000000000000AB", id="digest_uppercase"),
        pytest.param("cand:alpha_0f1e2d:0000000000000001", id="missing_persona_prefix"),
    ],
)
def test_illegal_shape_is_rejected(illegal):
    with pytest.raises(ValueError):
        candidate_id_digest_v1([illegal])


def test_illegal_shape_is_rejected_even_among_legal_ids():
    """一条非法就整体拒绝，不是「跳过非法的、给合法的算一个」。

    静默跳过会产出一个能通过所有下游检查、但少了一条 ID 的摘要。
    """
    with pytest.raises(ValueError):
        candidate_id_digest_v1([*SORTED_IDS, "cand:mr0:context"])


def test_trailing_newline_id_is_rejected():
    """`$` 在末尾换行**之前**匹配，所以 `search`/`match` 会放行带尾随换行的 digest。

    形状层用 `fullmatch` 挡住它；这条证明摘要路径继承了该防护，而不是另开一份判断。
    """
    with pytest.raises(ValueError):
        candidate_id_digest_v1([SORTED_IDS[0] + "\n"])


def test_newline_collision_is_real_and_is_blocked_by_the_shape_layer():
    """形状校验不是额外检查，是摘要正确性的前提。

    先用 `hashlib` 证明碰撞真实存在：`["a","b"]` 与 `["a\\nb"]` 的 payload 完全相同。
    再证明两者都进不了摘要函数。**如果哪天这两个 `raises` 变绿而上面的相等断言仍成立，
    那就意味着两组不同的输入拿到了同一个公开摘要。**
    """
    pair = ["a", "b"]
    joined = ["a\nb"]
    payload_pair = "\n".join(sorted(pair))
    payload_joined = "\n".join(sorted(joined))
    assert payload_pair == payload_joined == "a\nb"
    assert (
        hashlib.sha256(payload_pair.encode("utf-8")).hexdigest()
        == hashlib.sha256(payload_joined.encode("utf-8")).hexdigest()
    )

    with pytest.raises(ValueError):
        candidate_id_digest_v1(pair)
    with pytest.raises(ValueError):
        candidate_id_digest_v1(joined)


def test_non_str_element_raises_type_error():
    """`match` 不是装饰：裸的 `raises(TypeError)` 在这里会因为**第二个原因**变绿。

    实测（注入"删掉形状校验"后）：`sorted(["cand:...", 12345])` 自己就抛
    `TypeError: '<' not supported between instances of 'int' and 'str'`。也就是说没有
    形状层时这条仍然是绿的，它证明不了自己想证明的事。钉住形状层的消息才有鉴别力。
    """
    with pytest.raises(TypeError, match="必须是 str"):
        candidate_id_digest_v1([SORTED_IDS[0], 12345])


def test_shape_error_does_not_echo_the_candidate_id():
    """形状层的消息同样不得复述正文——非法 ID 也可能内嵌真实角色 slug。"""
    leaky = "cand:persona_alpha_0f1e2d:NOT_A_DIGEST"
    with pytest.raises(ValueError) as excinfo:
        candidate_id_digest_v1([leaky])
    assert leaky not in str(excinfo.value)
    assert "persona_alpha_0f1e2d" not in str(excinfo.value)


# ---------------------------------------------------------------- 形状层真的被调用了

def test_every_id_passes_through_the_shape_parser(monkeypatch):
    """spy：每个 ID 都必须实际经过 `parse_mapping_candidate_id()`。

    没有这一条时，把那行 `parse_mapping_candidate_id(...)` 删掉，**全部合法输入的
    golden 仍然全绿**，只有非法输入测试会红——那是间接证据，而且下一个人很容易把它
    误判成「非法输入本来就该由调用方保证」。

    **patch 的是 `candidate_identity` 里的名字，不是 `schema` 里的。** 生产模块写的是
    `from .schema import parse_mapping_candidate_id`，名字在导入时就绑进了本模块的全局
    命名空间；改 `schema.parse_mapping_candidate_id` 不会影响已经绑定的那个引用。
    """
    seen = []
    original = candidate_identity.parse_mapping_candidate_id

    def spy(cid):
        seen.append(cid)
        return original(cid)

    monkeypatch.setattr(candidate_identity, "parse_mapping_candidate_id", spy)

    assert candidate_id_digest_v1(UNSORTED_IDS) == TRIPLE_DIGEST
    assert len(seen) == len(SORTED_IDS)
    assert sorted(seen) == sorted(SORTED_IDS)


def test_shape_parser_is_the_production_one(monkeypatch):
    """spy 的另一半：被调用的必须是**生产的** parser，不是本模块内联的一份。

    只数调用次数时，实现者可以在本模块里定义一个同名的宽松函数把 spy 骗过去。这里让
    parser 无条件抛错，若摘要仍然算得出来，说明真正生效的是别的判断。
    """
    def exploding(cid):
        raise AssertionError("形状层被绕开了")

    monkeypatch.setattr(candidate_identity, "parse_mapping_candidate_id", exploding)

    with pytest.raises(AssertionError, match="形状层被绕开了"):
        candidate_id_digest_v1(SORTED_IDS)


# ---------------------------------------------------------------- 确定性

def test_repeated_calls_are_stable():
    """同一输入连算多次必须一致——挡住任何进程内状态（缓存、累积 hasher）。"""
    assert len({candidate_id_digest_v1(SORTED_IDS) for _ in range(5)}) == 1


def test_input_container_is_not_mutated():
    """摘要函数不得就地排序调用方的列表。

    `sorted()` 返回新列表，`list.sort()` 不会——后者会把调用方手里的顺序改掉，而调用方
    （批次写入）**依赖它自己那份顺序**去写记录。
    """
    caller_list = list(UNSORTED_IDS)
    candidate_id_digest_v1(caller_list)
    assert caller_list == list(UNSORTED_IDS)
