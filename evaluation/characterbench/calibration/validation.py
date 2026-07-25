from __future__ import annotations

from typing import Optional

from persona_schema import IdentitySubtype
from evaluation.characterbench.mapping.layer1_5_types import (
    ALLOWED_RELATION_STATUS,
    ALLOWED_RELATION_TYPES,
)
from .schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
)


class CalibrationValidationError(ValueError):
    """人工校准记录没有满足冻结 schema。"""


def _nonblank(value: Optional[str]) -> bool:
    return bool(value and value.strip())


def _validate_corrected_constraint(corrected: CorrectedConstraint) -> list[str]:
    problems: list[str] = []
    if corrected.constraint_type not in {"identity_fact", "relationship", "value_boundary"}:
        return ["corrected_constraint.constraint_type 非法"]
    if corrected.constraint_type == "identity_fact":
        if corrected.subtype not in {item.value for item in IdentitySubtype}:
            problems.append("identity_fact.subtype 不在枚举内")
        if not _nonblank(corrected.value):
            problems.append("identity_fact.value 不能为空")
        if any(v is not None for v in (
            corrected.relation, corrected.status, corrected.subject,
            corrected.topic, corrected.preferred_position,
        )):
            problems.append("identity_fact 不得填写其他类型字段")
    elif corrected.constraint_type == "relationship":
        if corrected.relation not in ALLOWED_RELATION_TYPES:
            problems.append("relationship.relation 不在枚举内")
        if corrected.status not in ALLOWED_RELATION_STATUS:
            problems.append("relationship.status 不在枚举内")
        if not _nonblank(corrected.subject):
            problems.append("relationship.subject 不能为空")
        if any(v is not None for v in (
            corrected.subtype, corrected.value, corrected.topic,
            corrected.preferred_position,
        )):
            problems.append("relationship 不得填写其他类型字段")
    else:
        if not _nonblank(corrected.topic):
            problems.append("value_boundary.topic 不能为空")
        if not _nonblank(corrected.preferred_position):
            problems.append("value_boundary.preferred_position 不能为空")
        if any(v is not None for v in (
            corrected.subtype, corrected.relation, corrected.status,
            corrected.subject, corrected.value,
        )):
            problems.append("value_boundary 不得填写其他类型字段")
    return problems


def _validate_evidence(record: CalibrationRecord, evidence: EvidenceAnnotation) -> list[str]:
    occurrence_by_id = {o.occurrence_id(): o for o in record.source_occurrences}
    if len(occurrence_by_id) != len(record.source_occurrences):
        return ["当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"]
    occurrence = occurrence_by_id.get(evidence.occurrence_id)
    if occurrence is None:
        return ["evidence.occurrence_id 不属于当前候选"]
    if not evidence.evidence_span.strip():
        return ["evidence.evidence_span 不能为空"]
    if evidence.evidence_span not in occurrence.source_fact_text:
        return ["evidence.evidence_span 必须是来源原文的精确子串"]
    return []


def _required_review_fields(annotation: HumanAnnotation) -> list[str]:
    problems: list[str] = []
    if annotation.owner is None:
        problems.append("owner 必填")
    if annotation.evidence is None:
        problems.append("evidence 必填")
    if not _nonblank(annotation.reviewer):
        problems.append("reviewer 必填")
    if not _nonblank(annotation.review_timestamp):
        problems.append("review_timestamp 必填")
    return problems


def validate_calibration_record(record: CalibrationRecord) -> list[str]:
    ids = [o.occurrence_id() for o in record.source_occurrences]
    if len(ids) != len(set(ids)):
        return ["当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"]

    annotation = record.annotation
    if annotation.decision is AnnotationDecision.PENDING:
        fields = (
            annotation.matches_rule_output, annotation.owner,
            annotation.corrected_constraint, annotation.evidence,
            annotation.reviewer, annotation.review_timestamp, annotation.note,
        )
        return [] if all(v is None for v in fields) else ["pending 时全部人工字段必须为 null"]

    problems = _required_review_fields(annotation)
    if annotation.evidence is not None:
        problems.extend(_validate_evidence(record, annotation.evidence))

    if annotation.decision is AnnotationDecision.HUMAN_CONFIRMED:
        if annotation.owner is not None and annotation.owner.role != "persona":
            problems.append("human_confirmed 时 owner.role 必须是 persona")
        if annotation.corrected_constraint is None:
            problems.append("human_confirmed 时 corrected_constraint 必填")
        else:
            problems.extend(_validate_corrected_constraint(annotation.corrected_constraint))
        if not isinstance(annotation.matches_rule_output, bool):
            problems.append("human_confirmed 时 matches_rule_output 必须是布尔值")
        elif annotation.corrected_constraint is not None:
            expected = record.rule_output.semantic_tuple() == annotation.corrected_constraint.semantic_tuple()
            if annotation.matches_rule_output != expected:
                problems.append("matches_rule_output 与语义字段比较结果不一致")
    elif annotation.decision in {AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED}:
        if annotation.corrected_constraint is not None:
            problems.append(f"{annotation.decision.value} 时 corrected_constraint 必须为 null")
        if annotation.matches_rule_output is not None:
            problems.append(f"{annotation.decision.value} 时 matches_rule_output 必须为 null")
    else:
        problems.append(f"未知 decision: {annotation.decision!r}")
    return problems


def require_valid_calibration_record(record: CalibrationRecord) -> None:
    problems = validate_calibration_record(record)
    if problems:
        raise CalibrationValidationError("\n".join(problems))
