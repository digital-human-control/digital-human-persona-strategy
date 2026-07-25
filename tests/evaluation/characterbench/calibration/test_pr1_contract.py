from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext,
    prepare_risk_calibrated_candidates,
)


def test_source_occurrence_contract_is_ready_for_calibration(make_candidate):
    occurrence = make_candidate(segment_index=10).source_occurrences[0]
    # 11个字段是canonical_payload()的全部内容；这里只钉数量，字段改名/漏字段
    # 已经由mapping测试套件里的test_canonical_payload_covers_all_eleven_fields
    # 用dataclasses.fields()对照钉住了，这里不重复。
    assert len(occurrence.canonical_payload()) == 11
    # 前三项是人类可读的自然顺序（record_uid -> segment_index -> raw_fact_text），
    # 校准批次文件按这个顺序展示给标注人，顺序一变，人工审阅体验就变了。
    assert occurrence.sort_key()[:3] == (
        occurrence.record_uid,
        10,
        occurrence.raw_fact_text,
    )
    # Fix 2（协调者复核）：sort_key()必须恰好是4元素。如果退化回3元素，
    # 第4项（canonical JSON决胜位）保证全序的作用就悄悄消失了——前三项相同
    # 的两个occurrence会变得排序不确定。
    assert len(occurrence.sort_key()) == 4
    # occurrence_id()的"occ:"前缀和68位长度（4 + 64位hex）是长期写入人工
    # 标注结果的稳定格式；派生用的五个身份字段已经由mapping测试套件里的
    # test_occurrence_id_ignores_mapping_judgement_fields /
    # test_occurrence_id_differs_on_each_source_identity_field钉住，这里
    # 只钉格式本身。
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
    # 返回类型必须是MappingRunContext本身，不是普通dict或元组——校准builder
    # 要直接用它的grouped_candidates/all_candidates/collision_report/
    # pending_persona_ids四个字段。
    assert isinstance(context, MappingRunContext)
    assert context.all_candidates
    # 定级必须在prepare_risk_calibrated_candidates()内部就完成，校准阶段
    # 不会补——tier为None会让"跳过定级直接进入校准"的产物看起来正常。
    assert all(c.mapping_risk_tier is not None for c in context.all_candidates)
    # 校准阶段用mapping_candidate_id做人工决策的主键，这个ID不能是空串。
    assert all(c.mapping_candidate_id for c in context.all_candidates)
    # 校准UI要展示"是哪条来源导致了这个候选"，没有source_occurrences就没有
    # 可展示的证据，人工判断owner时无从下手。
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
    # prepare_risk_calibrated_candidates()的文档明确说audit_sample_selected
    # 恒为False——审计抽样只在run()里发生。如果未来校准builder误以为这个
    # 标记已经被设置好、直接拿它筛审计样本，会静默拿到空集；这里钉住"恒为
    # False"这个前提，回归时能第一时间发现。
    assert all(c.audit_sample_selected is False for c in context.all_candidates)


def test_make_candidate_derives_flat_fields_from_source_occurrences_override(
    make_candidate,
):
    # Fix 1（协调者复核）：source_occurrences被覆盖为多来源时，
    # occurrence_count/source_record_uids/source_domains/
    # source_annotation_scores/source_fact_texts/segment_indices六个扁平
    # 字段必须跟着从occurrence列表派生——用和_dedup()一致的投影
    # （各自去重排序，fact_text/annotation_score跳过空值）。否则Task 2-5
    # 注入多个occurrence后对扁平字段做断言，测试的其实是一个自相矛盾的
    # 候选，看起来像自己的缺陷，实际是这个fixture没同步。
    occurrence_a = make_candidate(
        source_record_uid="uid_a",
        source_domain="身份背景",
        raw_fact_text="妈妈是李红",
        source_fact_text="妈妈是李红",
        segment_index=0,
        annotation_score=2,
    ).source_occurrences[0]
    occurrence_b = make_candidate(
        source_record_uid="uid_b",
        source_domain="家庭背景",
        raw_fact_text="爸爸是王强",
        source_fact_text="爸爸是王强",
        segment_index=1,
        annotation_score=4,
    ).source_occurrences[0]

    candidate = make_candidate(source_occurrences=[occurrence_a, occurrence_b])

    assert candidate.occurrence_count == 2
    assert candidate.source_record_uids == sorted({"uid_a", "uid_b"})
    assert candidate.source_domains == sorted({"身份背景", "家庭背景"})
    assert candidate.source_fact_texts == sorted({"妈妈是李红", "爸爸是王强"})
    assert candidate.segment_indices == sorted({0, 1})
    assert candidate.source_annotation_scores == sorted({2, 4})


def test_make_candidate_explicit_override_wins_over_derived_source_occurrences(
    make_candidate,
):
    # 调用方显式传入的扁平字段必须优先于派生值，否则调用方没法在派生结果的
    # 基础上做局部覆盖来构造边界场景（例如故意让某个扁平字段和occurrence
    # 列表不一致，测试下游对这种不一致的处理）。
    occurrence_a = make_candidate(
        source_record_uid="uid_a", segment_index=0,
    ).source_occurrences[0]
    occurrence_b = make_candidate(
        source_record_uid="uid_b", segment_index=1,
    ).source_occurrences[0]

    candidate = make_candidate(
        source_occurrences=[occurrence_a, occurrence_b],
        source_domains=["手动覆盖域"],
    )

    assert candidate.source_domains == ["手动覆盖域"]
    # 其余没有被显式覆盖的字段仍然按occurrence列表派生。
    assert candidate.occurrence_count == 2
