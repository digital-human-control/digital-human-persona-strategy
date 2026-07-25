from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext,
    prepare_risk_calibrated_candidates,
)


def test_source_occurrence_contract_is_ready_for_calibration(make_candidate):
    occurrence = make_candidate(segment_index=10).source_occurrences[0]
    assert len(occurrence.canonical_payload()) == 11
    assert occurrence.sort_key()[:3] == (
        occurrence.record_uid,
        10,
        occurrence.raw_fact_text,
    )
    assert occurrence.occurrence_id().startswith("occ:")
    assert len(occurrence.occurrence_id()) == 68


def test_prepare_returns_fully_graded_candidates_with_occurrences(
    make_processed_record,
):
    records = [
        make_processed_record(
            character_name="同名角色",
            record_uid="uid_a",
            facts=["背景甲"],
            profile_text="甲甲甲甲甲甲甲甲",
        ),
        make_processed_record(
            character_name="同名角色",
            record_uid="uid_b",
            facts=["妈妈是李红,他的爸爸是王强"],
            profile_text="乙乙乙乙乙乙乙乙",
        ),
    ]
    context = prepare_risk_calibrated_candidates(records)
    assert isinstance(context, MappingRunContext)
    assert context.all_candidates
    assert all(c.mapping_risk_tier is not None for c in context.all_candidates)
    assert all(c.mapping_candidate_id for c in context.all_candidates)
    assert all(c.source_occurrences for c in context.all_candidates)


def test_calibration_contract_does_not_depend_on_audit_sample_flag(
    make_processed_record,
):
    context = prepare_risk_calibrated_candidates([
        make_processed_record(
            character_name="测试角色",
            record_uid="uid_only",
            facts=["妈妈是李红"],
        )
    ])
    assert context.all_candidates
    assert all(c.audit_sample_selected is False for c in context.all_candidates)
