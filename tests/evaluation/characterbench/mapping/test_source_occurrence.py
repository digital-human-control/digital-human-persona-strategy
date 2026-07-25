"""
SourceOccurrence 测试。

这个结构存在的唯一理由：_dedup() 把同一逻辑候选的多个来源聚合成代表候选时，
五个扁平列表各自去重排序，来源之间的对应关系就丢了。它必须在聚合之前捕获，
且排序与输入顺序无关。
"""
import dataclasses
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence


def _candidate(**overrides) -> MappingCandidate:
    base = dict(
        persona_id="persona_test_abc123",
        character_name="测试角色",
        source_record_uid="uid_001",
        source_domain="身份背景",
        raw_fact_text="妈妈是李红",
        constraint_type_candidate="relationship",
        mapping_method="content_keyword_match",
        mapping_confidence=0.75,
        mapping_status="needs_review",
        mapping_reason="测试用候选",
    )
    base.update(overrides)
    return MappingCandidate(**base)


def test_from_candidate_copies_all_eleven_fields():
    c = _candidate(
        source_record_uid="uid_a",
        source_domain="社会关系",
        source_annotation_score=2,
        source_semantic_support_review_pending=True,
        source_fact_text="妈妈是李红,他的爸爸是王强",
        segment_index=1,
        raw_fact_text="他的爸爸是王强",
        mapping_method="fallback_default",
        mapping_confidence=0.3,
        mapping_status="needs_review",
        context_dependent=True,
    )

    o = SourceOccurrence.from_candidate(c)

    assert o.record_uid == "uid_a"
    assert o.source_domain == "社会关系"
    assert o.annotation_score == 2
    assert o.semantic_support_review_pending is True
    assert o.source_fact_text == "妈妈是李红,他的爸爸是王强"
    assert o.segment_index == 1
    assert o.raw_fact_text == "他的爸爸是王强"
    assert o.mapping_method == "fallback_default"
    assert o.mapping_confidence == 0.3
    assert o.mapping_status == "needs_review"
    assert o.context_dependent is True


def test_annotation_score_none_is_preserved_not_defaulted():
    """没有 annotation score 的来源必须保持 None，不能被填成 0——
    CharacterBench 里分数越低越严重，0 会被下游读成"最严重"。"""
    o = SourceOccurrence.from_candidate(_candidate(source_annotation_score=None))

    assert o.annotation_score is None


def test_sort_key_is_record_uid_then_segment_then_text():
    o = SourceOccurrence.from_candidate(
        _candidate(source_record_uid="uid_z", segment_index=3, raw_fact_text="文本")
    )

    assert o.sort_key() == ("uid_z", 3, "文本")


def test_sorting_is_independent_of_construction_order():
    a = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_a", segment_index=0))
    b = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_b", segment_index=0))
    c = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_a", segment_index=1))

    forward = sorted([a, b, c], key=lambda o: o.sort_key())
    backward = sorted([c, b, a], key=lambda o: o.sort_key())

    assert forward == backward
    assert [o.sort_key() for o in forward] == [("uid_a", 0, "妈妈是李红"),
                                                ("uid_a", 1, "妈妈是李红"),
                                                ("uid_b", 0, "妈妈是李红")]


def test_is_frozen():
    """来源快照是历史事实，不该被下游改写。"""
    o = SourceOccurrence.from_candidate(_candidate())

    with pytest.raises(dataclasses.FrozenInstanceError):
        o.record_uid = "uid_changed"
