from __future__ import annotations

import copy
import dataclasses
from typing import Any

import pytest

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence
from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
)


@pytest.fixture
def snapshot_fields():
    # 放在 conftest 而不是各测试文件各抄一份：这个 helper 原来在 test_sampling.py
    # 与 test_build_calibration_set.py 里逐字重复，连理由注释都一样。深拷贝这条
    # 要求当初是按 Critical 级缺陷修回来的，两份拷贝意味着下一次修复只会落到其中
    # 一份，而另一份会安安静静地退回恒真断言。
    def factory(candidates):
        # 必须深拷贝：getattr() 对 list 字段（mapping_risk_flags/
        # source_record_uids/source_domains/source_fact_texts/segment_indices/
        # source_annotation_scores/source_occurrences）拿到的是同一个对象引用，
        # 浅快照下 before 里的 list 和 after 里的 list 是同一个，就地
        # append/clear 之后两边一起变，`before == after` 永远成立——等于把这组
        # 测试整体废掉。
        # 这是这两个模块最该保护的属性（确定性抽样最容易出的不是排序错误，而是
        # 入参对象被偷偷改写），其中 source_occurrences 是 PR1 的内存内字段，
        # 必须原样活着传到 builder，被清空也不会有任何序列化产物暴露出来。
        return [
            {
                field.name: copy.deepcopy(getattr(candidate, field.name))
                for field in dataclasses.fields(candidate)
            }
            for candidate in candidates
        ]

    return factory


@pytest.fixture
def make_candidate():
    def factory(
        *,
        candidate_id: str = "cand:persona_test_000001:0000000000000001",
        persona_id: str = "persona_test_000001",
        character_name: str = "测试角色",
        source_record_uid: str = "uid_001",
        source_domain: str = "身份背景",
        raw_fact_text: str = "性格开朗",
        source_fact_text: str = "性格开朗",
        segment_index: int = 0,
        constraint_type_candidate: str = "identity_fact",
        subtype_candidate: str | None = "personality",
        relation: str | None = None,
        status: str | None = None,
        subject: str | None = None,
        value: str | None = "性格开朗",
        topic: str | None = None,
        preferred_position: str | None = None,
        mapping_method: str = "content_keyword_match",
        mapping_confidence: float = 0.6,
        mapping_status: str = "needs_review",
        mapping_reason: str = "测试候选",
        mapping_risk_tier: str | None = "MR3",
        mapping_risk_reason: str = "测试风险",
        mapping_risk_flags: list[str] | None = None,
        persona_resolution_pending: bool = False,
        context_dependent: bool = False,
        annotation_score: int | None = 3,
        semantic_support_review_pending: bool = False,
        source_occurrences: list[SourceOccurrence] | None = None,
        # Review fix 1：source_occurrences被覆盖为多来源时，下面六个扁平
        # 字段必须跟着从occurrence列表派生，否则调用方拿到的候选会在
        # 扁平字段和source_occurrences之间自相矛盾——下游测试断言会失败，
        # 看起来像Task 4/5自己的缺陷，实际是这个fixture没同步。这里每个
        # 字段仍然可以被显式传参覆盖，显式传参优先于派生值。
        occurrence_count: int | None = None,
        source_record_uids: list[str] | None = None,
        source_domains: list[str] | None = None,
        source_annotation_scores: list[int] | None = None,
        source_fact_texts: list[str] | None = None,
        segment_indices: list[int] | None = None,
    ) -> MappingCandidate:
        occurrences = (
            list(source_occurrences) if source_occurrences is not None else None
        )
        if occurrences:
            # 派生投影和_dedup()保持一致：record_uid/domain/segment_index/
            # annotation_score各自去重排序，fact_text去重排序且跳过空串。
            derived_occurrence_count = len(occurrences)
            derived_source_record_uids = sorted({o.record_uid for o in occurrences})
            derived_source_domains = sorted({o.source_domain for o in occurrences})
            derived_source_fact_texts = sorted(
                {o.source_fact_text for o in occurrences if o.source_fact_text}
            )
            derived_segment_indices = sorted({o.segment_index for o in occurrences})
            derived_source_annotation_scores = sorted(
                {o.annotation_score for o in occurrences if o.annotation_score is not None}
            )
        else:
            derived_occurrence_count = 1
            derived_source_record_uids = [source_record_uid]
            derived_source_domains = [source_domain]
            derived_source_fact_texts = [source_fact_text]
            derived_segment_indices = [segment_index]
            derived_source_annotation_scores = (
                [] if annotation_score is None else [annotation_score]
            )

        candidate = MappingCandidate(
            persona_id=persona_id,
            character_name=character_name,
            source_record_uid=source_record_uid,
            source_domain=source_domain,
            raw_fact_text=raw_fact_text,
            constraint_type_candidate=constraint_type_candidate,
            mapping_method=mapping_method,
            mapping_confidence=mapping_confidence,
            mapping_status=mapping_status,
            mapping_reason=mapping_reason,
            mapping_risk_tier=mapping_risk_tier,
            mapping_risk_reason=mapping_risk_reason,
            mapping_risk_flags=list(mapping_risk_flags or []),
            subtype_candidate=subtype_candidate,
            value=value,
            subject=subject,
            relation=relation,
            status=status,
            topic=topic,
            preferred_position=preferred_position,
            occurrence_count=(
                occurrence_count if occurrence_count is not None else derived_occurrence_count
            ),
            source_record_uids=(
                list(source_record_uids)
                if source_record_uids is not None
                else derived_source_record_uids
            ),
            persona_resolution_pending=persona_resolution_pending,
            source_annotation_score=annotation_score,
            source_annotation_scores=(
                list(source_annotation_scores)
                if source_annotation_scores is not None
                else derived_source_annotation_scores
            ),
            source_domains=(
                list(source_domains) if source_domains is not None else derived_source_domains
            ),
            source_semantic_support_review_pending=semantic_support_review_pending,
            source_fact_text=source_fact_text,
            segment_index=segment_index,
            source_fact_texts=(
                list(source_fact_texts)
                if source_fact_texts is not None
                else derived_source_fact_texts
            ),
            segment_indices=(
                list(segment_indices) if segment_indices is not None else derived_segment_indices
            ),
            context_dependent=context_dependent,
            mapping_candidate_id=candidate_id,
        )
        candidate.source_occurrences = (
            occurrences
            if occurrences is not None
            else [SourceOccurrence.from_candidate(candidate)]
        )
        return candidate

    return factory


@pytest.fixture
def make_processed_record():
    def factory(
        *,
        character_name: str,
        record_uid: str,
        facts: list[str],
        raw_domain: str = "身份背景",
        annotation_score: int = 3,
        profile_text: str | None = None,
        semantic_support_review_pending: bool = False,
        eligibility_status: str = "eligible",
        eligibility_reasons: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "character_profile": profile_text or f"{character_name}的简介",
            "annotation_score": annotation_score,
            "processing_metadata": {
                "normalized_character_name": character_name,
                "record_uid": record_uid,
                "domain_metadata": {"raw_domain": raw_domain},
                "cleaned_profile_facts": list(facts),
                "quality_assessment": {
                    "semantic_support_review_pending": semantic_support_review_pending,
                },
                "mapping_eligibility": {
                    "schema_version": MAPPING_ELIGIBILITY_SCHEMA_VERSION,
                    "status": eligibility_status,
                    "reasons": list(eligibility_reasons or []),
                },
            },
        }

    return factory
