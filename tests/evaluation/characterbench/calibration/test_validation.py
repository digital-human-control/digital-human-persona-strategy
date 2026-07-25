from dataclasses import replace

import pytest

from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
)
from evaluation.characterbench.calibration.validation import (
    CalibrationValidationError,
    require_valid_calibration_record,
    validate_calibration_record,
)


def pending_record(make_candidate, **candidate_kwargs):
    return CalibrationRecord.pending_from_candidate(
        make_candidate(**candidate_kwargs), batch="batch1", sampling_reason="测试"
    )


def completed_annotation(record, decision, owner_role="persona", corrected=None, matches=None):
    occurrence = record.source_occurrences[0]
    return HumanAnnotation(
        decision,
        matches,
        OwnerAnnotation(owner_role, record.character_name),
        corrected,
        EvidenceAnnotation(occurrence.occurrence_id(), occurrence.raw_fact_text),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )


def test_pending_record_is_valid(make_candidate):
    assert validate_calibration_record(pending_record(make_candidate)) == []


def test_pending_rejects_any_non_null_human_field(make_candidate):
    record = pending_record(make_candidate)
    invalid = replace(record, annotation=replace(record.annotation, note="不应填写"))
    assert any("全部人工字段必须为 null" in p for p in validate_calibration_record(invalid))


@pytest.mark.parametrize(
    ("candidate_kwargs", "corrected"),
    [
        (
            {},
            CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None),
        ),
        (
            {
                "constraint_type_candidate": "relationship",
                "subtype_candidate": None,
                "relation": "sibling",
                "status": "current",
                "subject": "风写月",
                "value": None,
                "raw_fact_text": "大哥是风写月",
                "source_fact_text": "大哥是风写月",
            },
            CorrectedConstraint("relationship", None, "sibling", "current", "风写月", None, None, None),
        ),
        (
            {
                "constraint_type_candidate": "value_boundary",
                "subtype_candidate": None,
                "value": None,
                "topic": "承诺",
                "preferred_position": "重视承诺",
                "raw_fact_text": "他重视承诺",
                "source_fact_text": "他重视承诺",
            },
            CorrectedConstraint("value_boundary", None, None, None, None, None, "承诺", "重视承诺"),
        ),
    ],
)
def test_human_confirmed_accepts_three_constraint_types(make_candidate, candidate_kwargs, corrected):
    record = pending_record(make_candidate, **candidate_kwargs)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=True
    )
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


def test_human_confirmed_requires_persona_owner(make_candidate):
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None)
    annotation = completed_annotation(
        record,
        AnnotationDecision.HUMAN_CONFIRMED,
        owner_role="other",
        corrected=corrected,
        matches=True,
    )
    assert any("owner.role 必须是 persona" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_matches_rule_output_must_equal_semantic_comparison(make_candidate):
    record = pending_record(
        make_candidate,
        constraint_type_candidate="relationship",
        subtype_candidate=None,
        relation="parent",
        status="current",
        subject="李红",
        value=None,
        raw_fact_text="妈妈是李红",
        source_fact_text="妈妈是李红",
    )
    corrected = CorrectedConstraint("relationship", None, "sibling", "current", "李红", None, None, None)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=True
    )
    assert any("matches_rule_output" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_human_confirmed_accepts_legitimate_divergence(make_candidate):
    # 与上面的 test_matches_rule_output_must_equal_semantic_comparison 是一对：
    # 同一个候选/corrected组合（rule_output是parent，人工订正成sibling），
    # 复用同一份已经证明"真实存在语义分歧"的fixture。上面那个测试断言
    # matches=True时被拒绝；这个测试断言matches=False（如实记录分歧）时
    # 必须放行——这是标注员记录"规则输出错了"这一最有价值场景的合法路径，
    # 不能被误判成非法。
    record = pending_record(
        make_candidate,
        constraint_type_candidate="relationship",
        subtype_candidate=None,
        relation="parent",
        status="current",
        subject="李红",
        value=None,
        raw_fact_text="妈妈是李红",
        source_fact_text="妈妈是李红",
    )
    corrected = CorrectedConstraint("relationship", None, "sibling", "current", "李红", None, None, None)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


@pytest.mark.parametrize("decision", [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED])
def test_rejected_and_unsupported_require_review_fields(make_candidate, decision):
    record = pending_record(make_candidate)
    annotation = HumanAnnotation(decision, None, None, None, None, None, None, None)
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("owner 必填" in p for p in problems)
    assert any("evidence 必填" in p for p in problems)
    assert any("reviewer 必填" in p for p in problems)
    assert any("review_timestamp 必填" in p for p in problems)


@pytest.mark.parametrize("decision", [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED])
def test_rejected_and_unsupported_fully_valid_record_is_valid(make_candidate, decision):
    # rejected/unsupported是最常被人工使用的状态之一（"这条事实不属于这个
    # persona"），必须有一个正例证明合法字段组合真的能通过校验，而不是只
    # 验证了各种非法组合会被拒绝。
    record = pending_record(make_candidate)
    annotation = completed_annotation(record, decision, owner_role="other")
    # 钉住合法的null组合，防止completed_annotation默认值被悄悄改动后，
    # 这个测试还在断言[]却已经不是在验证同一件事。
    assert annotation.corrected_constraint is None
    assert annotation.matches_rule_output is None
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


@pytest.mark.parametrize("decision", [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED])
def test_rejected_and_unsupported_forbid_corrected_constraint_and_matches(make_candidate, decision):
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None)
    annotation = completed_annotation(
        record, decision, corrected=corrected, matches=False
    )
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("corrected_constraint 必须为 null" in p for p in problems)
    assert any("matches_rule_output 必须为 null" in p for p in problems)


def test_duplicate_occurrence_id_fails_without_first_match_fallback(make_candidate):
    occurrence = make_candidate().source_occurrences[0]
    record = pending_record(make_candidate, source_occurrences=[occurrence, occurrence])
    problems = validate_calibration_record(record)
    assert problems == [
        "当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"
    ]


def test_evidence_must_belong_to_current_candidate(make_candidate):
    record = pending_record(make_candidate)
    foreign = make_candidate(
        source_record_uid="uid_foreign",
        source_fact_text="外部原文",
        raw_fact_text="外部原文",
    ).source_occurrences[0]
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(foreign.occurrence_id(), "外部原文"),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert any("不属于当前候选" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


@pytest.mark.parametrize(("span", "fragment"), [("", "不能为空"), ("不存在的证据", "精确子串")])
def test_evidence_span_is_nonempty_exact_substring(make_candidate, span, fragment):
    record = pending_record(make_candidate)
    occurrence = record.source_occurrences[0]
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(occurrence.occurrence_id(), span),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


@pytest.mark.parametrize(
    ("corrected", "fragment"),
    [
        (CorrectedConstraint("identity_fact", "bad", None, None, None, "值", None, None), "subtype"),
        (CorrectedConstraint("relationship", None, "bad", "current", "某人", None, None, None), "relation"),
        (CorrectedConstraint("relationship", None, "friend", "bad", "某人", None, None, None), "status"),
        (CorrectedConstraint("value_boundary", None, None, None, None, None, "", "立场"), "topic"),
    ],
)
def test_corrected_constraint_rejects_invalid_shape(make_candidate, corrected, fragment):
    record = pending_record(make_candidate)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


@pytest.mark.parametrize(
    ("corrected", "fragment"),
    [
        (
            # identity_fact本身合法（subtype/value都对），但多填了一个
            # 别的类型才有的字段relation。
            CorrectedConstraint("identity_fact", "personality", "sibling", None, None, "性格开朗", None, None),
            "identity_fact 不得填写其他类型字段",
        ),
        (
            # relationship本身合法（relation/status/subject都对），但多填了
            # 一个别的类型才有的字段subtype。
            CorrectedConstraint("relationship", "personality", "sibling", "current", "某人", None, None, None),
            "relationship 不得填写其他类型字段",
        ),
        (
            # value_boundary本身合法（topic/preferred_position都对），但多
            # 填了一个别的类型才有的字段subtype。
            CorrectedConstraint("value_boundary", "personality", None, None, None, None, "承诺", "重视承诺"),
            "value_boundary 不得填写其他类型字段",
        ),
    ],
)
def test_corrected_constraint_rejects_cross_type_field(make_candidate, corrected, fragment):
    record = pending_record(make_candidate)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_require_valid_raises_joined_problems(make_candidate):
    record = pending_record(make_candidate)
    invalid = replace(record, annotation=replace(record.annotation, note="不应填写"))
    with pytest.raises(CalibrationValidationError, match="pending"):
        require_valid_calibration_record(invalid)
