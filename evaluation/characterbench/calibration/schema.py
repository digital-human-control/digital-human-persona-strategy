from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence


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
