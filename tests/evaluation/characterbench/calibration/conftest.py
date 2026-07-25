from __future__ import annotations

from typing import Any

import pytest

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence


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
    ) -> MappingCandidate:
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
            occurrence_count=1,
            source_record_uids=[source_record_uid],
            persona_resolution_pending=persona_resolution_pending,
            source_annotation_score=annotation_score,
            source_annotation_scores=[] if annotation_score is None else [annotation_score],
            source_domains=[source_domain],
            source_semantic_support_review_pending=semantic_support_review_pending,
            source_fact_text=source_fact_text,
            segment_index=segment_index,
            source_fact_texts=[source_fact_text],
            segment_indices=[segment_index],
            context_dependent=context_dependent,
            mapping_candidate_id=candidate_id,
        )
        candidate.source_occurrences = (
            list(source_occurrences)
            if source_occurrences is not None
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
            },
        }

    return factory
