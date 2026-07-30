from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from evaluation.characterbench.mapping.layer1_mapper import (
    _VALID_MAPPING_STATUSES,
    _VALID_RISK_TIERS,
    MappingCandidate,
)
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence

# 刻意 import 这两个下划线名字，而不是在这里重列一遍 MR0-MR5 和两个 status。
# layer1_mapper.py 在 _RISK_TIERS 上方写着"A3-MC等级表的唯一定义处……等级增删时
# 只应该有一个地方需要改"。复制一份枚举等于给同一条规则留两个会各自漂移的实现，
# 而漂移的方向恰好是"新增的等级在 mapping 侧合法、在 calibration 侧被拒"。
# 跨模块引用私有名不好看，但比分叉便宜；把它们提升为公开 API 要动 mapping/，
# 而 PR2 的隔离要求是最终 diff 不修改 mapping/。

# flags 在 layer1_mapper 里是 mapping_risk_tier() 内部的字面量，没有可复用的
# 命名常量，只能在这里列一份。test_schema.py 用一条测试把它钉死在
# mapping_risk_tier() 真正能产出的集合上，这样这份副本不会静默漂移。
VALID_RISK_FLAGS = frozenset({"context_dependent", "persona_resolution_pending"})


class AnnotationDecision(str, Enum):
    HUMAN_CONFIRMED = "human_confirmed"
    REJECTED = "rejected"
    UNSUPPORTED = "unsupported"
    PENDING = "pending"


@dataclass(frozen=True)
class OwnerAnnotation:
    role: str
    entity_name: str

    def __post_init__(self) -> None:
        if self.role not in {"persona", "other"}:
            raise ValueError("OwnerAnnotation.role 必须是 persona 或 other")
        if not self.entity_name.strip():
            raise ValueError("OwnerAnnotation.entity_name 不能为空")

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "entity_name": self.entity_name}


@dataclass(frozen=True)
class EvidenceAnnotation:
    occurrence_id: str
    evidence_span: str

    def __post_init__(self) -> None:
        if not self.occurrence_id.startswith("occ:"):
            raise ValueError("EvidenceAnnotation.occurrence_id 必须以 occ: 开头")
        digest = self.occurrence_id[4:]
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("EvidenceAnnotation.occurrence_id 必须包含 64 位小写十六进制 sha256")

    def to_dict(self) -> dict[str, str]:
        return {"occurrence_id": self.occurrence_id, "evidence_span": self.evidence_span}


@dataclass(frozen=True)
class CorrectedConstraint:
    constraint_type: str
    subtype: Optional[str]
    relation: Optional[str]
    status: Optional[str]
    subject: Optional[str]
    value: Optional[str]
    topic: Optional[str]
    preferred_position: Optional[str]

    def semantic_tuple(self) -> tuple[Optional[str], ...]:
        return (
            self.constraint_type, self.subtype, self.relation, self.status,
            self.subject, self.value, self.topic, self.preferred_position,
        )

    def to_dict(self) -> dict[str, Optional[str]]:
        return {
            "constraint_type": self.constraint_type,
            "subtype": self.subtype,
            "relation": self.relation,
            "status": self.status,
            "subject": self.subject,
            "value": self.value,
            "topic": self.topic,
            "preferred_position": self.preferred_position,
        }


@dataclass(frozen=True)
class RuleOutput:
    constraint_type_candidate: str
    subtype_candidate: Optional[str]
    relation: Optional[str]
    status: Optional[str]
    subject: Optional[str]
    value: Optional[str]
    topic: Optional[str]
    preferred_position: Optional[str]
    mapping_method: str
    mapping_confidence: float
    mapping_status: str
    occurrence_count: int

    def __post_init__(self) -> None:
        # 反序列化路径上这是唯一一道门：PR3 的读取器直接构造 RuleOutput，
        # from_candidate() 的任何前置检查都绕不到。
        if self.mapping_status not in _VALID_MAPPING_STATUSES:
            raise ValueError(
                f"RuleOutput.mapping_status 必须属于 {sorted(_VALID_MAPPING_STATUSES)}，"
                f"实际为 {self.mapping_status!r}"
            )
        if self.occurrence_count <= 0:
            raise ValueError(
                f"RuleOutput.occurrence_count 必须为正数，实际为 {self.occurrence_count}"
            )

    @classmethod
    def from_candidate(cls, candidate: MappingCandidate) -> "RuleOutput":
        return cls(
            candidate.constraint_type_candidate,
            candidate.subtype_candidate,
            candidate.relation,
            candidate.status,
            candidate.subject,
            candidate.value,
            candidate.topic,
            candidate.preferred_position,
            candidate.mapping_method,
            candidate.mapping_confidence,
            candidate.mapping_status,
            candidate.occurrence_count,
        )

    def semantic_tuple(self) -> tuple[Optional[str], ...]:
        return (
            self.constraint_type_candidate, self.subtype_candidate, self.relation,
            self.status, self.subject, self.value, self.topic,
            self.preferred_position,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_type_candidate": self.constraint_type_candidate,
            "subtype_candidate": self.subtype_candidate,
            "relation": self.relation,
            "status": self.status,
            "subject": self.subject,
            "value": self.value,
            "topic": self.topic,
            "preferred_position": self.preferred_position,
            "mapping_method": self.mapping_method,
            "mapping_confidence": self.mapping_confidence,
            "mapping_status": self.mapping_status,
            "occurrence_count": self.occurrence_count,
        }


@dataclass(frozen=True)
class HumanAnnotation:
    decision: AnnotationDecision
    matches_rule_output: Optional[bool]
    owner: Optional[OwnerAnnotation]
    corrected_constraint: Optional[CorrectedConstraint]
    evidence: Optional[EvidenceAnnotation]
    reviewer: Optional[str]
    review_timestamp: Optional[str]
    note: Optional[str]

    @classmethod
    def pending(cls) -> "HumanAnnotation":
        return cls(AnnotationDecision.PENDING, None, None, None, None, None, None, None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "matches_rule_output": self.matches_rule_output,
            "owner": None if self.owner is None else self.owner.to_dict(),
            "corrected_constraint": (
                None if self.corrected_constraint is None
                else self.corrected_constraint.to_dict()
            ),
            "evidence": None if self.evidence is None else self.evidence.to_dict(),
            "reviewer": self.reviewer,
            "review_timestamp": self.review_timestamp,
            "note": self.note,
        }


def source_occurrence_to_dict(occurrence: SourceOccurrence) -> dict[str, object]:
    return {"occurrence_id": occurrence.occurrence_id(), **occurrence.canonical_payload()}


@dataclass(frozen=True)
class CalibrationRecord:
    mapping_candidate_id: str
    batch: str
    sampling_reason: str
    persona_id: str
    character_name: str
    mapping_risk_tier: str
    mapping_risk_flags: tuple[str, ...]
    rule_output: RuleOutput
    source_occurrences: tuple[SourceOccurrence, ...]
    annotation: HumanAnnotation

    def __post_init__(self) -> None:
        if self.batch not in {"batch1", "batch2"}:
            raise ValueError("CalibrationRecord.batch 必须是 batch1 或 batch2")
        if not self.mapping_candidate_id:
            raise ValueError("CalibrationRecord.mapping_candidate_id 不能为空")
        if not self.mapping_risk_tier:
            raise ValueError("CalibrationRecord.mapping_risk_tier 不能为空")
        if not self.source_occurrences:
            raise ValueError("CalibrationRecord.source_occurrences 不能为空")

        # 上面四条只查"非空"，非空的**错误值**一路畅通。下面五条补的是这个缺口。
        if self.mapping_risk_tier not in _VALID_RISK_TIERS:
            raise ValueError(
                f"CalibrationRecord.mapping_risk_tier 必须属于 {sorted(_VALID_RISK_TIERS)}，"
                f"实际为 {self.mapping_risk_tier!r}"
            )

        unknown_flags = set(self.mapping_risk_flags) - VALID_RISK_FLAGS
        if unknown_flags:
            raise ValueError(
                f"CalibrationRecord.mapping_risk_flags 含未知取值 {sorted(unknown_flags)}，"
                f"合法集合为 {sorted(VALID_RISK_FLAGS)}"
            )

        # MR0 ⟺ flags 非空。mapping_risk_tier() 里 MR0 只在 `if flags:` 分支
        # 返回，其余分支走到时 flags 恒为空——两者各自合法但互相矛盾的记录，
        # 描述的是规则根本产不出来的状态，只可能来自手改或错误的反序列化。
        if (self.mapping_risk_tier == "MR0") != bool(self.mapping_risk_flags):
            raise ValueError(
                "CalibrationRecord 的 MR0 与 mapping_risk_flags 必须同时成立："
                f"tier={self.mapping_risk_tier!r} flags={list(self.mapping_risk_flags)}"
            )

        if self.rule_output.occurrence_count != len(self.source_occurrences):
            raise ValueError(
                "CalibrationRecord.rule_output.occurrence_count 必须等于 "
                f"source_occurrences 长度：{self.rule_output.occurrence_count} != "
                f"{len(self.source_occurrences)}"
            )

        occurrence_ids = [o.occurrence_id() for o in self.source_occurrences]
        if len(occurrence_ids) != len(set(occurrence_ids)):
            raise ValueError(
                "CalibrationRecord.source_occurrences 存在重复 occurrence_id，"
                "evidence 将无法唯一定位来源"
            )

    @classmethod
    def pending_from_candidate(
        cls,
        candidate: MappingCandidate,
        *,
        batch: str,
        sampling_reason: str,
    ) -> "CalibrationRecord":
        if not candidate.mapping_candidate_id:
            raise ValueError("candidate.mapping_candidate_id 不能为空")
        if candidate.mapping_risk_tier is None:
            raise ValueError("candidate.mapping_risk_tier 尚未定级")
        if not candidate.source_occurrences:
            raise ValueError("candidate.source_occurrences 不能为空")
        return cls(
            candidate.mapping_candidate_id,
            batch,
            sampling_reason,
            candidate.persona_id,
            candidate.character_name,
            candidate.mapping_risk_tier,
            tuple(candidate.mapping_risk_flags),
            RuleOutput.from_candidate(candidate),
            tuple(sorted(candidate.source_occurrences, key=lambda o: o.sort_key())),
            HumanAnnotation.pending(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mapping_candidate_id": self.mapping_candidate_id,
            "batch": self.batch,
            "sampling_reason": self.sampling_reason,
            "persona_id": self.persona_id,
            "character_name": self.character_name,
            "mapping_risk_tier": self.mapping_risk_tier,
            "mapping_risk_flags": list(self.mapping_risk_flags),
            "rule_output": self.rule_output.to_dict(),
            "source_occurrences": [source_occurrence_to_dict(o) for o in self.source_occurrences],
            "annotation": self.annotation.to_dict(),
        }
