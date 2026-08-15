"""`#68` B2-C：candidate identity binding 的生产接线。

本文件钉的命题是**接线**，不是 validator 自身的正确性——后者由
`test_candidate_id_digest.py` 用生产 parser 单独承担。这里只回答一件事：

    `validate_mapping_candidate_binding()` 是否真的被 `CalibrationRecord` 的生产
    验证路径调用。

B2-C 之前它**生产侧零调用点**（`#67` 判定）：只有定义、延期登记注释与直接调用它的单元
测试。`io/candidate_authority.py:40` 与 `io/ingestion.py:46/172` 里的提及是明确留给
`#68` 的职责登记，不是生产接线。因此本档要补的不是「少调一次函数」，而是 `#37` §7.3
冻结的两层设计整体未接线。

两道门，**同一个 validator**：

    构造边界   CalibrationRecord.__post_init__
               → 直接构造 / pending_from_candidate / from_dict / replace 四条路径
    当前状态   assert_calibration_core_invariants(build)
               → 遍历 build.all_records，回答"产物装配时仍然合法吗"

为什么两道都要：构造瞬间合法证明不了当前状态合法。`CalibrationRecord` 是 frozen 且
生产侧零构造后回写（实测 `evaluation/` 下 `__setattr__` 命中数为 0），但
`object.__setattr__` 仍可绕过——B2-C 明确**不**声称能挡住它，只声称 release boundary
上会被当前状态门禁抓住。本文件的 C2 组用的正是这条篡改路径。
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import inspect
import re
import textwrap

import pytest

from evaluation.characterbench.calibration import build_calibration_set
from evaluation.characterbench.calibration import schema as schema_module
from evaluation.characterbench.calibration.build_calibration_set import (
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import prepare_release
from evaluation.characterbench.calibration.schema import CalibrationRecord
from evaluation.characterbench.wire_decode import WireDecodeError
from tests.evaluation.characterbench.calibration.candidate_identity_fixtures import (
    make_candidate_identity,
)
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)

#: 合法身份与一个**同形状但属于另一个 persona** 的 persona_id。
#: 两者都由 make_candidate_identity() 产出，因此不会因为手写宽度错误而"因为别的原因"红。
LEGAL_PERSONA, LEGAL_CID = make_candidate_identity("b2c", 1)
OTHER_PERSONA, _ = make_candidate_identity("b2cother", 1)


@pytest.fixture
def legal_record(make_candidate) -> CalibrationRecord:
    return CalibrationRecord.pending_from_candidate(
        make_candidate(persona_id=LEGAL_PERSONA, candidate_id=LEGAL_CID),
        batch="batch1", sampling_reason="batch1_context_dependent",
    )


@pytest.fixture
def make_build(make_candidate, monkeypatch):
    """与 B2-A 同形的 build 工厂：每次全新对象图，且 deepcopy。

    刻意在本文件另起一份而不是跨文件复用 B2-A 的 fixture——pytest 的模块级 fixture 本就
    不跨文件可见，而 `synthetic_context()` 的候选里 `source_occurrences` 取自模块级共享
    夹具，不 deepcopy 时本档的污染会毒化其他文件的用例。
    """
    def factory() -> CalibrationCoreBuild:
        patch_context(monkeypatch, copy.deepcopy(synthetic_context(make_candidate)))
        return build_calibration_core([])

    return factory


def _tamper(record: CalibrationRecord, persona_id: str = OTHER_PERSONA) -> CalibrationRecord:
    """先合法构造、再越过 frozen 写入。

    C2 的反例必须这样造：直接构造一条非法记录测的是构造门禁（C1 已覆盖），
    证明不了 build / prepare_release 自己承重。

    这里用 `object.__setattr__` 是**显式、受控的构造后篡改方式**，不声称它是唯一的绕过
    手段——`CalibrationRecord` 没有 `__slots__`，`record.__dict__[...] = ...` 同样得到该
    形态。C2 要证的是「当前状态门禁承重」，与篡改用了哪种手段无关。
    """
    object.__setattr__(record, "persona_id", persona_id)
    return record


class _ExactTypeViolatingCid(str):
    """值、hash 与原 CID 完全相同，只有 exact type 不同的 sentinel。

    `parse_mapping_candidate_id()` 用 `type(cid) is not str` 精确判定，因此它抛的是
    `TypeError` 而不是 `ValueError`——这正是 C2 helper 除 `ValueError` 外还要接住
    `TypeError` 的原因。

    为什么必须用 str 子类而不是直接塞 `123`：门禁之前有两处碰 `mapping_candidate_id`——
    `record_ids != group_ids` 的有序比较与 `len(set(...))` 去重。两者都是值/哈希语义，
    改**值**会让用例先以「记录顺序不一致」转红，根本走不到绑定门禁；本 sentinel 的
    `==` / `hash` 与原串一致，因此能且只能在最后那道门上失败。
    （`assert_exact_int_object_graph` 只遍历 strict-int 位置，看不见 str 字段。）
    """


def _tamper_cid_type(record: CalibrationRecord) -> CalibrationRecord:
    object.__setattr__(
        record, "mapping_candidate_id", _ExactTypeViolatingCid(record.mapping_candidate_id),
    )
    return record


# ---------------------------------------------------------------------------
# 单一权威
# ---------------------------------------------------------------------------

def test_both_gates_call_the_same_validator():
    """两道门用的是**同一个函数对象**，不是各自一份实现。

    两套 parse/regex 各自演化正是 `#37` §7.3 分层要防的事；身份相等把这件事钉死，
    比"两边行为看起来一样"强——后者在两份实现同时漂移时同样成立。
    """
    assert (
        build_calibration_set.validate_mapping_candidate_binding
        is schema_module.validate_mapping_candidate_binding
    )


def test_the_core_helper_does_not_reimplement_parsing():
    """当前状态门禁只调 validator，不自己解析 ID。"""
    source = inspect.getsource(build_calibration_set._assert_record_candidate_bindings)
    tree = ast.parse(textwrap.dedent(source))
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "validate_mapping_candidate_binding" in called
    assert not re.search(r"\bre\.", source), "当前状态门禁里出现了自己的正则"
    assert ".split(" not in source, "当前状态门禁里出现了自己的 ID 切分"


# ---------------------------------------------------------------------------
# C1 构造边界：四条路径
# ---------------------------------------------------------------------------

def test_direct_construction_rejects_mismatched_binding(legal_record):
    """最基础的一条路径：直接调构造器，不经过任何 classmethod。"""
    fields = {f.name: getattr(legal_record, f.name) for f in dataclasses.fields(legal_record)}
    fields["persona_id"] = OTHER_PERSONA
    with pytest.raises(ValueError, match="与记录顶层 persona_id 不一致"):
        CalibrationRecord(**fields)


def test_pending_from_candidate_rejects_mismatched_binding(make_candidate):
    """builder 侧入口。`#67` 之前这条路径完全没有绑定校验。"""
    with pytest.raises(ValueError, match="与记录顶层 persona_id 不一致"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(persona_id=OTHER_PERSONA, candidate_id=LEGAL_CID),
            batch="batch1", sampling_reason="batch1_context_dependent",
        )


def test_replace_reruns_the_binding_gate(legal_record):
    """`dataclasses.replace()` 会重跑 `__post_init__` —— 这正是构造门禁能覆盖
    "改一个字段" 这类修改的原因。"""
    with pytest.raises(ValueError, match="与记录顶层 persona_id 不一致"):
        dataclasses.replace(legal_record, persona_id=OTHER_PERSONA)


def test_from_dict_fails_closed_as_wire_decode_error(legal_record):
    """wire 解码路径的**外部**预期是 `WireDecodeError`，不是底层 `ValueError`。

    core 的构造异常在 `decode_dataclass_strict()` 外被统一包装；断底层文本等于把 wire
    的诊断合同焊死在 core 的消息上，core 改一个字就会红在 wire 层。
    """
    wire = legal_record.to_dict()
    wire["persona_id"] = OTHER_PERSONA
    with pytest.raises(WireDecodeError):
        CalibrationRecord.from_dict(wire, where="probe")


def test_from_dict_still_accepts_a_consistent_binding(legal_record):
    """正向控制：接线没有把合法 wire 一并拒掉。"""
    assert CalibrationRecord.from_dict(legal_record.to_dict()) == legal_record


# ---------------------------------------------------------------------------
# C2 当前状态边界
# ---------------------------------------------------------------------------

def test_core_invariants_reject_a_tampered_build(make_build):
    """构造之后被污染的 build 不得跨过 release trust boundary。"""
    build = make_build()
    _tamper(build.all_records[0])
    with pytest.raises(AssertionError, match=r"candidate identity binding 不一致"):
        assert_calibration_core_invariants(build)


def test_the_failure_is_an_assertion_error_not_a_value_error(make_build):
    """错误类别与本层其余 11 处失败一致。

    validator 抛 `ValueError`，这一层统一重抛 `AssertionError`——不这样做，"core 不变量
    违反 == AssertionError" 这条分类在恰好最需要它的路径上不成立。

    `__cause__` 断的是 `ValueError` 而不是 `(ValueError, TypeError)` 析取：析取对两种
    cause 都成立，因此没有任何用例能区分两条捕获分支，`TypeError` 那条就只剩代码阅读
    做保证。判别性由本条与下一条**分别**承担。
    """
    build = make_build()
    _tamper(build.all_records[0])
    with pytest.raises(AssertionError) as excinfo:
        assert_calibration_core_invariants(build)
    assert not isinstance(excinfo.value, ValueError)
    assert isinstance(excinfo.value.__cause__, ValueError)


def test_an_exact_type_violation_also_lands_as_assertion_error(make_build):
    """`TypeError` 那条捕获分支的判别性证据。

    `object.__setattr__` 能产生的不止「persona 不匹配」，还有「exact type 不是 str」——
    后者在 validator 里走 `TypeError`。只捕 `ValueError` 时本条转红（P8）。
    """
    build = make_build()
    index = 0
    tampered = build.all_records[index]
    original = tampered.mapping_candidate_id
    _tamper_cid_type(tampered)

    # 前置：sentinel 没有改变值语义，因此不会在到达门禁之前因为别的理由被拒。
    assert tampered.mapping_candidate_id == original
    assert hash(tampered.mapping_candidate_id) == hash(original)
    assert type(tampered.mapping_candidate_id) is not str

    with pytest.raises(AssertionError, match=r"candidate identity binding 不一致") as excinfo:
        assert_calibration_core_invariants(build)

    assert f"[{index}]" in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, TypeError)
    # 诊断边界对 chained cause 同样成立：只报字段名与类型名，不回显取值。
    assert original not in str(excinfo.value)
    assert original not in str(excinfo.value.__cause__)


def test_prepare_release_rejects_a_tampered_build(make_build):
    """用生产入口而不是直接调 helper —— 这正是第 33 项的教训：
    callee 单测证明不了 production wiring。"""
    build = make_build()
    _tamper(build.all_records[0])
    with pytest.raises(AssertionError, match=r"candidate identity binding 不一致"):
        prepare_release.prepare_release_artifacts(build, PIPELINE_METADATA)


def test_no_payload_is_assembled_before_the_binding_gate(make_build, monkeypatch):
    """M4 同形：非法当前状态不得先进入任何 artifact 序列化。

    `io/prepare_release.py` 把「core 不变量先于 payload」列为有合同意义的偏序之一；
    把门禁挪到 payload 装配之后，本条转红。
    """
    calls: list[str] = []
    real = prepare_release.build_private_batch_payloads_v1

    def spy(*args, **kwargs):
        calls.append("build_private_batch_payloads_v1")
        return real(*args, **kwargs)

    monkeypatch.setattr(prepare_release, "build_private_batch_payloads_v1", spy)

    build = make_build()
    _tamper(build.all_records[0])
    with pytest.raises(AssertionError):
        prepare_release.prepare_release_artifacts(build, PIPELINE_METADATA)
    assert calls == [], "被污染的 build 在门禁之前就进入了 payload 装配"


def test_a_legal_build_still_passes(make_build):
    """正向控制：新增门禁没有把合法 build 判非法。"""
    assert assert_calibration_core_invariants(make_build()) is None


# ---------------------------------------------------------------------------
# 诊断边界
# ---------------------------------------------------------------------------

def test_the_diagnostic_locates_by_ordinal_and_leaks_no_identifier(make_build):
    """只报序数，不报 `mapping_candidate_id` / `persona_id` / 记录内容。

    candidate ID 内嵌**明文角色名**，回显即越过 `#68` 冻结的数据边界。定位能力由
    `[index]` 提供——那是序数不是输入内容，与 B2-A「路径用序数而不是真实 key」同口径。
    """
    build = make_build()
    index = 1
    tampered = build.all_records[index]
    legal_cid, legal_persona = tampered.mapping_candidate_id, tampered.persona_id
    _tamper(tampered)

    with pytest.raises(AssertionError) as excinfo:
        assert_calibration_core_invariants(build)

    message = str(excinfo.value)
    assert f"[{index}]" in message, "诊断没有给出可定位的序数"
    for leaked in (legal_cid, legal_persona, OTHER_PERSONA):
        assert leaked not in message
    assert tampered.character_name not in message
