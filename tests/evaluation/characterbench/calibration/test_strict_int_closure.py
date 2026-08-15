"""`#68` B2-A：A3-MC release boundary 的严格整数闭包。

本文件钉的命题**不是**「所有 dataclass 的直接构造都拒绝 bool」——那是 `#37` §14 第 30
项当初的过宽措辞，`MappingCandidate(occurrence_count=True)` 现在仍能作为普通 Python
对象构造出来。本文件钉的是：

    进入 A3-MC release trust boundary 的 `CalibrationCoreBuild` **当前对象图**中，
    机械可达的全部 `int` / `Optional[int]` 位置必须满足 exact-int；任何非法当前状态
    都不能跨过该边界。

两者的区别是 `#68` 全部证据强度的来源：门放在 release boundary 而不是各个
`__post_init__`，因此**构造之后**再污染（`_dedup()` 正是这样回写 `occurrence_count`）
同样挡得住。
"""

from __future__ import annotations

import copy
import dataclasses
import re
from typing import NamedTuple

import pytest

from evaluation.characterbench.calibration import build_calibration_set
from evaluation.characterbench.calibration.build_calibration_set import (
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import prepare_release, serialize_batches
from evaluation.characterbench.strict_int_invariants import (
    assert_exact_int_object_graph,
    int_kind,
    iter_strict_int_positions,
)
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)


@pytest.fixture
def make_build(make_candidate, monkeypatch):
    """每次调用都给出一个**全新对象图**的 build。

    不能复用同一个 build：`patch_context` 把 `prepare_risk_calibrated_candidates` 换成
    返回同一个 context 的 lambda，而 `MappingCandidate` 是 mutable——沿用同一个 context
    时，前一条用例的污染会带进后一条，后面的用例就不再是在干净基线上做单点污染。

    还必须 `deepcopy`：`synthetic_context()` 每次会新建 `MappingCandidate`，但候选里的
    `source_occurrences` 取自**模块级共享**的 `_PRE_AGGREGATION_OCCURRENCES`，
    `list(...)` 只拷贝列表、不拷贝元素。不深拷贝时，对 `SourceOccurrence` 的污染会写进
    那个共享夹具，毒化本 session 里后续所有用到它的测试——本档第一版正是这样，症状是
    另外几条不相干的用例莫名转红。
    """

    def factory() -> CalibrationCoreBuild:
        patch_context(monkeypatch, copy.deepcopy(synthetic_context(make_candidate)))
        return build_calibration_core([])

    return factory


@pytest.fixture
def build(make_build) -> CalibrationCoreBuild:
    return make_build()


def _positions(build: CalibrationCoreBuild):
    return list(iter_strict_int_positions(build, where="build"))


def _field_identities(build: CalibrationCoreBuild) -> set[str]:
    """位置 → `类型.字段` 身份集合。

    同一个字段会在对象图里出现很多次（每个候选一次），断言"覆盖面"要按
    `类型.字段` 身份去重，不按出现次数——出现次数会随夹具规模变化，不是合同。
    """
    return {f"{type(p.owner).__name__}.{p.name}" for p in _positions(build)}


# --------------------------------------------------------------------------
# 1. 全集闭合：机械可达位置 == 参数化 case 集合
# --------------------------------------------------------------------------

#: 冻结的字段身份全集。**不是**手工挑出来的清单，而是机械派生结果的固化快照——
#: 下面的 `test_case_table_equals_mechanical_closure` 会把它和活对象图逐一比对，
#: 新增或删除一个严格整数位而不同步这里，直接转红。
FROZEN_FIELD_IDENTITIES_V1 = frozenset({
    "MappingCandidate.occurrence_count",         # int            mapping owned
    "MappingCandidate.segment_index",            # int            mapping owned
    "MappingCandidate.source_annotation_score",  # Optional[int]  mapping owned
    "RuleOutput.occurrence_count",               # int            calibration owned
    "SelectionGroup.population_count",           # int            calibration owned
    "SelectionGroup.semantic_group_count",       # Optional[int]  calibration owned
    "SourceOccurrence.annotation_score",         # Optional[int]  mapping owned
    "SourceOccurrence.segment_index",            # int            mapping owned
})


def test_case_table_equals_mechanical_closure(build):
    """case 集合与机械闭包必须逐字相等。

    这是 `#68` 对 §14 第 30 项误判的直接反制：第 30 项之所以被外推，正是因为"测了哪些
    字段"和"实际有哪些字段"之间没有任何断言把它们绑在一起。少一个字段是漏测，多一个
    字段是清单没跟上删改——两个方向都必须红。
    """
    assert _field_identities(build) == set(FROZEN_FIELD_IDENTITIES_V1)


def test_closure_reaches_both_owning_packages(build):
    """闭包必须同时含 calibration 侧与 mapping 侧的位置。

    `SourceOccurrence` / `MappingCandidate` 的源码 owner 是 A1，但它们实际嵌在进入
    release boundary 的对象图里。若某次重构让闭包只剩 calibration 侧，本条转红——
    那意味着边界验证悄悄缩小了覆盖面。
    """
    owners = {type(p.owner) for p in _positions(build)}
    packages = {
        "mapping" if ".mapping." in tp.__module__ else "calibration" for tp in owners
    }
    assert packages == {"mapping", "calibration"}, (
        f"闭包只覆盖了 {packages}——边界验证的覆盖面被缩小了"
    )


def test_the_closure_is_not_empty(build):
    """非空守卫：闭包为空时下面每一条参数化用例都会空转成"通过"。"""
    assert _positions(build), "机械闭包为空——参数化污染用例将全部空转"


# --------------------------------------------------------------------------
# 2. 逐位置 bool 污染 → release boundary 必须 FAIL
# --------------------------------------------------------------------------


def _contaminate(position) -> None:
    """把目标位置改成 `True`——在对象**构造完成之后**污染。

    frozen dataclass 用 `object.__setattr__` 绕过：这不是在测试里作弊，而正是本档要挡的
    现实威胁模型——`_dedup()` 一类的下游代码本来就会在构造之后回写字段。
    """
    if dataclasses.is_dataclass(position.owner) and type(
        position.owner
    ).__dataclass_params__.frozen:
        object.__setattr__(position.owner, position.name, True)
    else:
        setattr(position.owner, position.name, True)


def test_every_reachable_field_identity_rejects_bool(build, make_build):
    """闭包里**每一个字段身份**单独污染都必须被 release boundary 挡住。

    逐身份跑而不是抽样：抽样正是第 30 项的病根。每次都重建一个干净 build，避免上一条
    的污染残留让后一条"顺便"通过。
    """
    identities = sorted(_field_identities(build))
    assert identities, "非空守卫"
    for identity in identities:
        fresh = make_build()
        target = next(
            p
            for p in _positions(fresh)
            if f"{type(p.owner).__name__}.{p.name}" == identity
        )
        _contaminate(target)
        with pytest.raises(ValueError) as excinfo:
            assert_calibration_core_invariants(fresh)
        message = str(excinfo.value)
        assert "bool" in message, f"{identity} 的诊断未点明 bool 被排除：{message}"
        assert target.name in message, f"{identity} 的诊断未点明字段：{message}"


def test_diagnostic_carries_types_not_values(make_build):
    """诊断只报字段路径 + 期望类型 + 实得类型名，不回显值（隐私纪律）。"""
    fresh = make_build()
    _contaminate(_positions(fresh)[0])
    with pytest.raises(ValueError) as excinfo:
        assert_calibration_core_invariants(fresh)
    message = str(excinfo.value)
    assert "bool" in message
    assert "True" not in message, f"诊断回显了值：{message}"


#: 合法的诊断路径语法：`build` 起头，之后只能是 `.标识符`、`.keys()`、`.values()`
#: 或 `[序数]`。任何被 `repr()` 拼进来的 str key 都带引号，必然违反本式。
_SAFE_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*(\(\))?|\[\d+\])*$")


def test_no_path_echoes_a_dict_key(build):
    """**路径本身也不许带值。**

    `MappingRunContext.grouped_candidates` 的 key 是 persona_id。第一版 walker 用
    `f"{path}[{key!r}]"` 拼路径，于是诊断消息实测长这样：

        …grouped_candidates['persona_context_ec2727'][0].occurrence_count 必须是 int…

    persona_id 是值不是 schema，它会随异常进日志、进 CI 输出。两道断言：语法白名单挡住
    **任何**被 `repr` 拼进路径的 key（换个夹具、换个带敏感 key 的 dict 依然有效），
    逐 key 反查钉死本次实测到的那条泄漏。
    """
    positions = _positions(build)
    assert positions, "非空守卫"
    for position in positions:
        assert _SAFE_PATH.match(position.path), f"路径含结构以外的内容：{position.path}"

    persona_ids = [k for k in build.context.grouped_candidates if k]
    assert persona_ids, "夹具里没有 grouped_candidates key，反查会空转"
    paths = "\n".join(p.path for p in positions)
    leaked = sorted(k for k in persona_ids if k in paths)
    assert not leaked, f"{len(leaked)} 个 persona_id 被拼进了诊断路径"


def test_dict_keys_are_walked_too(build):
    """dict 的 key 侧也要遍历——否则"对象图"的定义在 key 处静默截断。

    当前闭包里全部 key 都是 `str`，因此这一支**不新增**任何严格整数位；本条钉的是
    walker 确实下到了 key 侧，而不是靠"反正现在没有结构体 key"糊过去。用一个显式的
    结构体 key 探针直接验证，不依赖生产夹具将来是否长出这种形状。
    """
    probe = {_HashableProbe(count=True): "value"}
    with pytest.raises(ValueError, match="count"):
        assert_exact_int_object_graph(probe, where="probe")


class _HashableProbe(NamedTuple):
    """可做 dict key 的结构体：`NamedTuple` 天然 hashable。"""

    count: int


# --------------------------------------------------------------------------
# 3. Optional[int] 三向：None 放行 / 真 int 放行 / bool 拒绝
# --------------------------------------------------------------------------


@dataclasses.dataclass
class _OptionalProbe:
    required: int
    optional: "int | None"


def test_optional_int_allows_none():
    """`Optional[int]` 的 `None` 必须继续放行——否则 helper 把它错做成 required int。"""
    assert_exact_int_object_graph(_OptionalProbe(required=1, optional=None))


def test_optional_int_allows_real_int():
    assert_exact_int_object_graph(_OptionalProbe(required=1, optional=7))


def test_optional_int_rejects_bool():
    """M2 反制：只认 `int`、不认 `Optional[int]` 的实现会漏掉这一条。"""
    with pytest.raises(ValueError, match="optional"):
        assert_exact_int_object_graph(_OptionalProbe(required=1, optional=True))


def test_required_int_rejects_bool():
    with pytest.raises(ValueError, match="required"):
        assert_exact_int_object_graph(_OptionalProbe(required=True, optional=None))


def test_int_kind_recognises_both_forms():
    """`Optional[int]` 与 `int | None` 必须同解。"""
    from typing import Optional

    assert int_kind(int) == "int"
    assert int_kind(Optional[int]) == "Optional[int]"
    assert int_kind(int | None) == "Optional[int]"
    assert int_kind(str) is None
    assert int_kind(bool) is None
    assert int_kind(list[int]) is None


# --------------------------------------------------------------------------
# 4. 生产接线 + fail-stop：非法对象图不得先进入任何 artifact 序列化
# --------------------------------------------------------------------------


def test_prepare_release_rejects_contaminated_build(make_build):
    """删掉 `assert_calibration_core_invariants` 里的严格整数子门禁，本条必须转红。

    用生产入口 `prepare_release_artifacts` 而不是直接调 helper——这正是第 33 项的教训：
    callee 单测证明不了 production wiring。
    """
    fresh = make_build()
    _contaminate(next(p for p in _positions(fresh) if p.name == "occurrence_count"))
    with pytest.raises(ValueError, match="bool"):
        prepare_release.prepare_release_artifacts(fresh, PIPELINE_METADATA)


def test_no_payload_is_assembled_before_the_gate(make_build, monkeypatch):
    """M4 反制：不只是"最终会失败"，而是**非法对象图不得先进入任何 artifact 序列化**。

    把严格整数门禁挪到 payload 装配之后，本条转红（spy 会被调用到）。这与 `#24` PR4
    4G 的 E4G-9 是同一类信任边界证据。
    """
    calls: list[str] = []
    real = prepare_release.build_private_batch_payloads_v1

    def spy(*args, **kwargs):
        calls.append("build_private_batch_payloads_v1")
        return real(*args, **kwargs)

    monkeypatch.setattr(prepare_release, "build_private_batch_payloads_v1", spy)

    fresh = make_build()
    _contaminate(next(p for p in _positions(fresh) if p.name == "occurrence_count"))
    with pytest.raises(ValueError, match="bool"):
        prepare_release.prepare_release_artifacts(fresh, PIPELINE_METADATA)
    assert calls == [], "非法对象图在门禁之前就进入了 payload 装配"


# --------------------------------------------------------------------------
# 5. 三个生产入口各自的接线证据
# --------------------------------------------------------------------------


class _SubgateReached(Exception):
    """具名哨兵。用自定义异常而不是 `ValueError`，是为了不和门禁自己抛的
    `ValueError` 混淆——否则"入口确实调到了子门禁"和"入口因为别的原因也抛
    ValueError"这两件事在断言里长得一模一样。"""


#: 三个真实生产入口。**不是**再复制三份完整污染场景：性质证据（子门禁自己判得对）
#: 由上面 13 条行为用例 + M1–M5 承担，这里只回答另一半——**每个入口是否真的接到了
#: 那个子门禁**。`#67` 第 33 项的教训正是这两半不能互相替代。
_PRODUCTION_ENTRIES = {
    "build_calibration_core": lambda build: build_calibration_core([]),
    "prepare_release_artifacts": lambda build: prepare_release.prepare_release_artifacts(
        build, PIPELINE_METADATA
    ),
    "build_private_batch_payloads_v1": (
        lambda build: serialize_batches.build_private_batch_payloads_v1(build)
    ),
}


@pytest.mark.parametrize("entry", sorted(_PRODUCTION_ENTRIES))
def test_every_production_entry_reaches_the_strict_int_subgate(
    entry, make_build, monkeypatch
):
    """删掉任一入口到 `assert_calibration_core_invariants` 的调用，对应 case 必须转红。

    先拿到干净 build，再换哨兵——顺序反了的话 `make_build()` 自己就会先撞上哨兵。
    """
    fresh = make_build()

    def sentinel(root, *, where="root"):
        raise _SubgateReached(where)

    monkeypatch.setattr(
        build_calibration_set, "assert_exact_int_object_graph", sentinel
    )
    with pytest.raises(_SubgateReached):
        _PRODUCTION_ENTRIES[entry](fresh)


def test_valid_build_still_passes(build):
    """正向：未污染的 build 必须继续通过，门禁不得误伤合法资产。"""
    assert_calibration_core_invariants(build)
    prepare_release.prepare_release_artifacts(build, PIPELINE_METADATA)
