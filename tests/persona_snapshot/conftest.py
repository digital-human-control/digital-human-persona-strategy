"""`#10` 测试共用的记录 / snapshot 工厂。

放在 conftest 而不是各测试文件各抄一份：calibration 的 conftest 已经因为同一个理由
留过一条注释——两份拷贝意味着下一次修复只会落到其中一份，另一份会安安静静地退回
恒真断言。
"""

from __future__ import annotations

from typing import Mapping, Optional

from evaluation.characterbench.calibration.io.decision_coverage import SnapshotCoverage
from evaluation.characterbench.calibration.io.decision_snapshot import (
    IngestedDecisionSnapshot,
)
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
)
from tests.evaluation.characterbench.calibration.test_calibration_record_wire import (
    make_occurrence,
    make_record,
)

DECISION_KEYS = ("human_confirmed", "rejected", "unsupported", "pending")


def confirmed_annotation(
    *,
    constraint_type: str = "identity_fact",
    subtype: Optional[str] = "background",
    value: str = "合成取值",
    evidence_span: str = "合成片段",
    reviewer: str = "synthetic_reviewer",
    review_timestamp: str = "2026-08-22T00:00:00Z",
) -> HumanAnnotation:
    occurrence = make_occurrence()
    return HumanAnnotation(
        decision=AnnotationDecision.HUMAN_CONFIRMED,
        matches_rule_output=False,
        owner=OwnerAnnotation(role="persona", entity_name="合成实体"),
        corrected_constraint=CorrectedConstraint(
            constraint_type=constraint_type, subtype=subtype, relation=None,
            status=None, subject=None, value=value, topic=None, preferred_position=None,
        ),
        evidence=EvidenceAnnotation(
            occurrence_id=occurrence.occurrence_id(), evidence_span=evidence_span,
        ),
        reviewer=reviewer,
        review_timestamp=review_timestamp,
        note=None,
    )


def plain_annotation(decision: AnnotationDecision) -> HumanAnnotation:
    return HumanAnnotation(
        decision=decision, matches_rule_output=None, owner=None,
        corrected_constraint=None, evidence=None, reviewer="synthetic_reviewer",
        review_timestamp="2026-08-22T00:00:00Z", note=None,
    )


def calibration_record(persona_id: str, suffix: str, annotation: HumanAnnotation):
    """`mapping_candidate_id` 必须内嵌 `persona_id`，否则 schema 层先拒。"""
    return make_record(
        mapping_candidate_id=f"cand:{persona_id}:{suffix}",
        persona_id=persona_id,
        annotation=annotation,
    )


def ingested_snapshot(
    records,
    *,
    counts: Optional[Mapping[str, int]] = None,
    artifact_sha256: Optional[str] = "f" * 64,
) -> IngestedDecisionSnapshot:
    records = tuple(records)
    if counts is None:
        counts = {
            key: sum(r.annotation.decision.value == key for r in records)
            for key in DECISION_KEYS
        }
    pending = counts.get("pending", 0)
    covered = sum(counts.values()) - pending
    return IngestedDecisionSnapshot(
        decision_schema_version="1.0.0",
        calibration_batch_version="batch_v1",
        private_batch_bundle_sha256="e" * 64,
        batch_bundle_digest_version="v1",
        records=records,
        coverage=SnapshotCoverage(
            covered_candidate_count=covered,
            batch_total_candidate_count=sum(counts.values()),
            pending_count=pending,
            covers_full_batch=pending == 0,
            source_decision_counts=dict(counts),
        ),
        decision_artifact_sha256=artifact_sha256,
    )
