from dataclasses import FrozenInstanceError

import pytest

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


def test_pending_annotation_is_exactly_all_null():
    annotation = HumanAnnotation.pending()
    assert annotation.decision is AnnotationDecision.PENDING
    assert annotation.to_dict() == {
        "decision": "pending",
        "matches_rule_output": None,
        "owner": None,
        "corrected_constraint": None,
        "evidence": None,
        "reviewer": None,
        "review_timestamp": None,
        "note": None,
    }


def test_rule_output_and_annotation_are_separate(make_candidate):
    candidate = make_candidate(
        constraint_type_candidate="relationship",
        subtype_candidate=None,
        relation="parent",
        status="current",
        subject="李红",
        value=None,
    )
    record = CalibrationRecord.pending_from_candidate(
        candidate,
        batch="batch1",
        sampling_reason="context_dependent 全覆盖",
    )
    assert record.rule_output.relation == "parent"
    assert record.annotation.corrected_constraint is None
    assert record.annotation.matches_rule_output is None


def test_pending_record_serializes_occurrence_id_plus_eleven_fields(make_candidate):
    record = CalibrationRecord.pending_from_candidate(
        make_candidate(),
        batch="batch2",
        sampling_reason="MR3 subtype_candidate two_per_group",
    )
    payload = record.to_dict()
    occurrence = payload["source_occurrences"][0]
    assert occurrence["occurrence_id"].startswith("occ:")
    assert len(occurrence) == 12
    assert "record_uid" in occurrence
    assert "mapping_status" in occurrence


def test_source_occurrence_payload_order_is_stable(make_candidate):
    occurrence = make_candidate().source_occurrences[0]
    payload = source_occurrence_to_dict(occurrence)
    assert list(payload) == ["occurrence_id", *occurrence.canonical_payload().keys()]


def test_pending_record_sorts_occurrences_by_pr1_sort_key(make_candidate):
    first = make_candidate(
        candidate_id="cand:x:1",
        source_record_uid="uid_b",
        segment_index=10,
    ).source_occurrences[0]
    second = make_candidate(
        candidate_id="cand:x:2",
        source_record_uid="uid_a",
        segment_index=2,
    ).source_occurrences[0]
    record = CalibrationRecord.pending_from_candidate(
        make_candidate(source_occurrences=[first, second]),
        batch="batch1",
        sampling_reason="测试",
    )
    assert list(record.source_occurrences) == [second, first]


@pytest.mark.parametrize("batch", ["", "Batch 1", "batch3"])
def test_record_rejects_unknown_batch(make_candidate, batch):
    with pytest.raises(ValueError, match="batch1 或 batch2"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(), batch=batch, sampling_reason="测试"
        )


def test_pending_record_requires_id_tier_and_occurrence(make_candidate):
    with pytest.raises(ValueError, match="mapping_candidate_id"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(candidate_id=""), batch="batch1", sampling_reason="测试"
        )
    with pytest.raises(ValueError, match="mapping_risk_tier"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(mapping_risk_tier=None), batch="batch1", sampling_reason="测试"
        )
    with pytest.raises(ValueError, match="source_occurrences"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(source_occurrences=[]), batch="batch1", sampling_reason="测试"
        )


def test_schema_objects_are_frozen():
    owner = OwnerAnnotation(role="persona", entity_name="测试角色")
    with pytest.raises(FrozenInstanceError):
        owner.role = "other"


def test_owner_and_evidence_local_shape_validation():
    with pytest.raises(ValueError, match="persona 或 other"):
        OwnerAnnotation(role="invalid", entity_name="测试")
    with pytest.raises(ValueError, match="entity_name"):
        OwnerAnnotation(role="persona", entity_name=" ")
    with pytest.raises(ValueError, match="occ:"):
        EvidenceAnnotation(occurrence_id="bad", evidence_span="证据")
    with pytest.raises(ValueError, match="64 位"):
        EvidenceAnnotation(occurrence_id="occ:abcd", evidence_span="证据")


def test_corrected_constraint_has_stable_field_order():
    corrected = CorrectedConstraint(
        "relationship", None, "sibling", "current", "风写月", None, None, None
    )
    assert list(corrected.to_dict()) == [
        "constraint_type", "subtype", "relation", "status", "subject",
        "value", "topic", "preferred_position",
    ]


def test_rule_output_copies_candidate(make_candidate):
    candidate = make_candidate()
    output = RuleOutput.from_candidate(candidate)
    assert output.mapping_status == candidate.mapping_status
    assert output.occurrence_count == candidate.occurrence_count
