"""`CalibrationRecord` 及其传递闭包的 wire 逆变换（`#24` PR4 RED-4B-2，合同 §4.5）。

## 三层，分别归因

    第一层  wire decoder / from_dict          exact keys / 类型 / enum / list→tuple /
                                              nested / 路径化诊断
    第二层  dataclass __post_init__           构造不变量；不满足时对象根本不能存在。
                                              from_dict 捕获 ValueError 后转成安全的
                                              WireDecodeError（路径化、去值化、去原文）
    第三层  validate_calibration_record       人工标注状态矩阵、evidence grounding、
                                              corrected_constraint 业务语义、owner/reviewer

**测试必须按层归因，不能混记。** 六个类型里四个带 `__post_init__`
（`OwnerAnnotation` / `EvidenceAnnotation` / `RuleOutput` / `CalibrationRecord`），
`CorrectedConstraint` 与 `HumanAnnotation` 没有。

举例，`occurrence_count != len(source_occurrences)`：

    wire 类型结构合法 → CalibrationRecord.__post_init__ FAIL
    → from_dict 转成安全 WireDecodeError → **不进入** validate_calibration_record

这既不能拿来证明 validator 生效，也不能拿来证明 from_dict 偷跑了 validator。

## 本档承重测试：from_dict 没有偷跑 validator

    HumanAnnotation: decision = human_confirmed，其余人工字段全部 null

    第一层            PASS   （键齐、类型对、enum 合法）
    第二层            无     （HumanAnnotation 没有 __post_init__）
    CalibrationRecord 构造   PASS
    第三层            FAIL   （owner / evidence / reviewer / review_timestamp 必填）

`HumanAnnotation` 恰好没有 `__post_init__` 不是运气——字段矩阵本来就归 validator。
若有人把 `validate_calibration_record()` 塞进 `from_dict`，这条精准转红。

## 反序列化层不是 terminal gate

`decision = "pending"` 在**本层必须通过**：它是 PR2 域的合法状态。拒绝它是 RED-3 的
completed-decision terminal gate 的职责，两者不能合并（否则 RED-3 只能靠这里顺便失败）。

## source_occurrences 必须走专用 wire inverse

`SourceOccurrence` 的 calibration wire 是 12 键并带 `occurrence_id` 重算比对，而它的
逆函数是模块函数 `source_occurrence_from_dict()` 而不是类型上的 `from_dict`。通用解码器
直接按 dataclass 字段递归会按 11 个字段去要求它，正好错，且整个跳过 occurrence_id
verifier。因此规则是：**拥有专用 wire inverse 的领域类型必须走注册的专用 decoder。**
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration import schema as schema_module
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
    RuleOutput,
    source_occurrence_to_dict,
)
from evaluation.characterbench.calibration.validation import validate_calibration_record
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence
from evaluation.characterbench.wire_decode import WireDecodeError

LEAK_CANARY = "LEAK_CANARY_9f2c"


# ---------------------------------------------------------------------------
# 合成对象
# ---------------------------------------------------------------------------

def make_occurrence(**overrides) -> SourceOccurrence:
    payload = {
        "record_uid": "uid_rec_a",
        "source_domain": "domain_a",
        "annotation_score": 3,
        "semantic_support_review_pending": False,
        "source_fact_text": "合成来源原文片段",
        "segment_index": 0,
        "raw_fact_text": "合成原始原文",
        "mapping_method": "rule",
        "mapping_confidence": 0.75,
        "mapping_status": "auto_mapped",
        "context_dependent": False,
    }
    payload.update(overrides)
    return SourceOccurrence(**payload)


def make_rule_output(**overrides) -> RuleOutput:
    payload = {
        "constraint_type_candidate": "identity_fact",
        "subtype_candidate": None,
        "relation": None,
        "status": None,
        "subject": "合成主语",
        "value": "合成取值",
        "topic": None,
        "preferred_position": None,
        "mapping_method": "rule",
        "mapping_confidence": 0.75,
        "mapping_status": "auto_mapped",
        "occurrence_count": 1,
    }
    payload.update(overrides)
    return RuleOutput(**payload)


def make_record(*, annotation: HumanAnnotation | None = None, occurrences=None,
                **overrides) -> CalibrationRecord:
    occurrences = occurrences if occurrences is not None else (make_occurrence(),)
    payload = {
        "mapping_candidate_id": "cand:persona_wire_0000aa:0123456789abcdef",
        "batch": "batch1",
        "sampling_reason": "batch1_context_dependent",
        "persona_id": "persona_wire_0000aa",
        "character_name": "合成角色",
        # MR0 ⟺ flags 非空（__post_init__ 的构造不变量）。两者必须一致，
        # 否则 fixture 自己就先被第二层拒掉，后面所有归因都失去意义。
        "mapping_risk_tier": "MR0",
        "mapping_risk_flags": ("context_dependent",),
        "rule_output": make_rule_output(occurrence_count=len(occurrences)),
        "source_occurrences": tuple(occurrences),
        "annotation": annotation if annotation is not None else HumanAnnotation.pending(),
    }
    payload.update(overrides)
    return CalibrationRecord(**payload)


# ---------------------------------------------------------------------------
# 逐类型：结构逆变换
# ---------------------------------------------------------------------------

LEAF_CASES = [
    (OwnerAnnotation, OwnerAnnotation(role="persona", entity_name="合成实体")),
    (EvidenceAnnotation, EvidenceAnnotation(
        occurrence_id="occ:" + "a" * 64, evidence_span="合成片段")),
    (CorrectedConstraint, CorrectedConstraint(
        constraint_type="identity_fact", subtype=None, relation=None, status=None,
        subject="合成主语", value="合成取值", topic=None, preferred_position=None)),
    (RuleOutput, make_rule_output()),
    (HumanAnnotation, HumanAnnotation.pending()),
]


@pytest.mark.parametrize(
    ("cls", "obj"), LEAF_CASES, ids=[cls.__name__ for cls, _ in LEAF_CASES],
)
def test_round_trip(cls, obj):
    """正向控制。round-trip **不能**单独作为 exact-schema 的证据——缺键/多键/错类型
    各自另有用例，因为一个把未知键忽略掉的实现同样能 round-trip 成功。"""
    wire = obj.to_dict()
    assert cls.from_dict(wire) == obj
    assert cls.from_dict(wire).to_dict() == wire


@pytest.mark.parametrize(
    ("cls", "obj"), LEAF_CASES, ids=[cls.__name__ for cls, _ in LEAF_CASES],
)
def test_every_missing_key_is_red(cls, obj):
    wire = obj.to_dict()
    for key in sorted(wire):
        broken = {k: v for k, v in wire.items() if k != key}
        with pytest.raises(WireDecodeError) as excinfo:
            cls.from_dict(broken)
        assert f"['{key}']" in str(excinfo.value)


@pytest.mark.parametrize(
    ("cls", "obj"), LEAF_CASES, ids=[cls.__name__ for cls, _ in LEAF_CASES],
)
def test_unknown_key_is_red(cls, obj):
    wire = dict(obj.to_dict())
    wire["surprise_field"] = 1
    with pytest.raises(WireDecodeError, match=r"\['surprise_field'\]"):
        cls.from_dict(wire)


def test_the_expected_keys_come_from_the_dataclass_not_a_restated_table():
    """每个类型的 wire 键集合都等于其 dataclass 字段集合——正逆两侧共用同一 authority。"""
    for cls, obj in LEAF_CASES:
        assert set(obj.to_dict()) == {f.name for f in dataclasses.fields(cls)}


# ---------------------------------------------------------------------------
# Optional：可为 null，不可缺键
# ---------------------------------------------------------------------------

def test_optional_value_may_be_null():
    wire = make_rule_output().to_dict()
    assert wire["subtype_candidate"] is None
    assert RuleOutput.from_dict(wire).subtype_candidate is None


def test_optional_key_may_not_be_absent():
    wire = dict(make_rule_output().to_dict())
    del wire["subtype_candidate"]
    with pytest.raises(WireDecodeError, match=r"\['subtype_candidate'\]"):
        RuleOutput.from_dict(wire)


def test_nested_optional_object_may_be_null_but_the_key_must_exist():
    wire = dict(HumanAnnotation.pending().to_dict())
    assert wire["owner"] is None
    assert HumanAnnotation.from_dict(wire).owner is None

    del wire["owner"]
    with pytest.raises(WireDecodeError, match=r"\['owner'\]"):
        HumanAnnotation.from_dict(wire)


# ---------------------------------------------------------------------------
# enum：四态全通过，未知 fail closed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value", ["human_confirmed", "rejected", "unsupported", "pending"],
)
def test_all_four_decision_states_deserialize(value):
    """含 `pending`。

    反序列化层不是 RED-3 的 completed-decision terminal gate：`pending` 是 PR2 域的
    合法状态。本层拒绝它会让 RED-3 只能靠这里顺便失败，两档证据不再独立。
    """
    wire = dict(HumanAnnotation.pending().to_dict())
    wire["decision"] = value
    assert HumanAnnotation.from_dict(wire).decision is AnnotationDecision(value)


def test_an_unknown_decision_state_fails_closed_on_the_production_path():
    """从真实生产路径证明 enum 分支，不再只靠 4B-1 的合成探针。"""
    wire = dict(HumanAnnotation.pending().to_dict())
    wire["decision"] = "future_state"
    with pytest.raises(WireDecodeError, match="已知取值"):
        HumanAnnotation.from_dict(wire)


# ---------------------------------------------------------------------------
# 承重：三层分别归因
# ---------------------------------------------------------------------------

def structurally_valid_but_business_invalid_wire() -> dict:
    """结构完全合法、业务非法：`human_confirmed` 且人工字段全为 null。

    `HumanAnnotation` 没有 `__post_init__`，`CalibrationRecord.__post_init__` 也不看
    annotation，因此它能被构造出来——只有第三层会拒。
    """
    wire = make_record().to_dict()
    wire["annotation"] = dict(wire["annotation"])
    wire["annotation"]["decision"] = "human_confirmed"
    return wire


def test_e4b2_8_from_dict_does_not_run_the_business_validator():
    """本档承重测试。

    若有人把 `validate_calibration_record()` 塞进 `from_dict`，这条精准转红。
    """
    record = CalibrationRecord.from_dict(structurally_valid_but_business_invalid_wire())
    assert record.annotation.decision is AnnotationDecision.HUMAN_CONFIRMED
    # 第三层确实会拒它 —— 否则这条测试就没有区分力。
    assert validate_calibration_record(record) != []


def test_a_structural_error_never_reaches_the_business_validator():
    """反向控制：结构错误在第一层就断，validator 一次都不会被调用。"""
    wire = make_record().to_dict()
    wire["persona_id"] = 12345
    with pytest.raises(WireDecodeError, match="persona_id"):
        CalibrationRecord.from_dict(wire)


def test_a_construction_invariant_failure_is_a_wrapped_wire_error():
    """第二层：`occurrence_count != len(source_occurrences)`。

    归因必须写清楚——这**不**证明 validator 生效，也**不**证明 from_dict 偷跑了
    validator。它证明的是：构造不变量失败被转成了带路径的安全 WireDecodeError。
    """
    wire = make_record().to_dict()
    wire["rule_output"] = dict(wire["rule_output"])
    wire["rule_output"]["occurrence_count"] = 99
    with pytest.raises(WireDecodeError) as excinfo:
        CalibrationRecord.from_dict(wire, where="records[2].calibration_record")
    message = str(excinfo.value)
    assert "records[2].calibration_record" in message
    assert "CalibrationRecord" in message
    assert "构造不变量" in message


def test_the_wrapped_construction_error_does_not_relay_the_core_message():
    """第二层的包装必须去值化、去原文。

    `RuleOutput.__post_init__` 的原始消息里带 `{self.mapping_status!r}`。wire decoder
    已经是诊断边界，无条件转述 core 消息等于给未来任何新增的 `__post_init__` 消息
    开一条回显通道。
    """
    wire = dict(make_rule_output().to_dict())
    wire["mapping_status"] = LEAK_CANARY
    with pytest.raises(WireDecodeError) as excinfo:
        RuleOutput.from_dict(wire, where="probe")
    message = str(excinfo.value)
    assert LEAK_CANARY not in message
    assert LEAK_CANARY not in repr(excinfo.value)
    assert "probe" in message
    assert "RuleOutput" in message
    # 不把 core 的具体措辞冻结成公共合同。
    assert "必须属于" not in message


def test_only_input_caused_value_errors_are_wrapped(monkeypatch):
    """程序错误不得被伪装成"输入不合法"。

    只捕获当前 `__post_init__` 明确使用的 `ValueError`；`AttributeError` / `TypeError`
    这类实现 bug 必须原样冒出来，否则一个真正的代码缺陷会被当成脏输入长期忽略。
    """
    def boom(self):
        raise AttributeError("implementation bug, not bad input")

    monkeypatch.setattr(OwnerAnnotation, "__post_init__", boom)
    with pytest.raises(AttributeError):
        OwnerAnnotation.from_dict({"role": "persona", "entity_name": "合成实体"})


# ---------------------------------------------------------------------------
# source_occurrences 必须走专用 wire inverse
# ---------------------------------------------------------------------------

def test_source_occurrences_go_through_the_dedicated_wire_inverse(monkeypatch):
    """spy 包裹**真实**函数，行为不变，只多记一次调用。

    通用递归会按 11 个 dataclass 字段去要求 12 键 wire，并整个跳过 occurrence_id
    verifier——那是本档最容易出现的"看起来在验证、实际验证了错误对象"。
    """
    calls = []
    real = schema_module.source_occurrence_from_dict

    def spy(payload, *, where="source_occurrence"):
        calls.append(where)
        return real(payload, where=where)

    monkeypatch.setattr(schema_module, "source_occurrence_from_dict", spy)

    wire = make_record(occurrences=(make_occurrence(), make_occurrence(segment_index=1)))
    CalibrationRecord.from_dict(wire.to_dict(), where="probe")

    assert len(calls) == 2
    assert calls == ["probe.source_occurrences[0]", "probe.source_occurrences[1]"]


def test_a_tampered_occurrence_id_is_still_caught_through_the_record():
    """端到端：occurrence_id verifier 没有被 `CalibrationRecord` 这一层绕过去。"""
    wire = make_record().to_dict()
    wire["source_occurrences"] = [dict(item) for item in wire["source_occurrences"]]
    wire["source_occurrences"][0]["occurrence_id"] = "occ:" + "0" * 64
    with pytest.raises(WireDecodeError, match="occurrence_id"):
        CalibrationRecord.from_dict(wire)


# ---------------------------------------------------------------------------
# 整条记录
# ---------------------------------------------------------------------------

def test_calibration_record_round_trips():
    original = make_record()
    wire = original.to_dict()
    assert CalibrationRecord.from_dict(wire) == original
    assert CalibrationRecord.from_dict(wire).to_dict() == wire


def test_risk_flags_wire_list_becomes_a_tuple():
    """frozen dataclass 的不可变性依赖 tuple；读回来还是 list 就漂了。"""
    original = make_record()
    wire = original.to_dict()
    assert isinstance(wire["mapping_risk_flags"], list)
    assert CalibrationRecord.from_dict(wire).mapping_risk_flags == ("context_dependent",)


def test_nested_diagnostics_carry_the_full_breadcrumb():
    wire = make_record().to_dict()
    wire["rule_output"] = dict(wire["rule_output"])
    wire["rule_output"]["mapping_confidence"] = "0.75"
    with pytest.raises(WireDecodeError, match=r"probe\.rule_output\.mapping_confidence"):
        CalibrationRecord.from_dict(wire, where="probe")


@pytest.mark.parametrize("field", ["character_name", "persona_id", "sampling_reason"])
def test_diagnostics_never_echo_record_values(field):
    wire = make_record().to_dict()
    wire[field] = [LEAK_CANARY]
    with pytest.raises(WireDecodeError) as excinfo:
        CalibrationRecord.from_dict(wire)
    assert LEAK_CANARY not in str(excinfo.value)
    assert LEAK_CANARY not in repr(excinfo.value)
