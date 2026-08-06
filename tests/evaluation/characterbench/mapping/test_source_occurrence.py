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
    CharacterBench 里分数越低越严重，0 会被下游读成"最严重"。

    顺带断言 semantic_support_review_pending 确实读的是候选的
    source_semantic_support_review_pending，不是被串线读成了
    context_dependent——这里特意让两个布尔字段取不同值
    （source_semantic_support_review_pending=True，context_dependent
    保持_candidate()默认的False）：全仓库唯一设置过
    semantic_support_review_pending 的另一个测试
    （test_from_candidate_copies_all_eleven_fields）把两个布尔字段都设成
    True，串线读到 context_dependent 也一样得到True，测试照样绿。这里
    两者不同值，串线就会让断言失败。"""
    c = _candidate(source_annotation_score=None, source_semantic_support_review_pending=True)
    o = SourceOccurrence.from_candidate(c)

    assert o.annotation_score is None
    assert o.semantic_support_review_pending == c.source_semantic_support_review_pending


def test_sort_key_is_record_uid_then_segment_then_text():
    o = SourceOccurrence.from_candidate(
        _candidate(source_record_uid="uid_z", segment_index=3, raw_fact_text="文本")
    )

    assert o.sort_key()[:3] == ("uid_z", 3, "文本")


def test_sorting_is_independent_of_construction_order():
    a = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_a", segment_index=0))
    b = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_b", segment_index=0))
    c = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_a", segment_index=1))

    forward = sorted([a, b, c], key=lambda o: o.sort_key())
    backward = sorted([c, b, a], key=lambda o: o.sort_key())

    assert forward == backward
    assert [o.sort_key()[:3] for o in forward] == [("uid_a", 0, "妈妈是李红"),
                                                    ("uid_a", 1, "妈妈是李红"),
                                                    ("uid_b", 0, "妈妈是李红")]


def test_is_frozen():
    """来源快照是历史事实，不该被下游改写。"""
    o = SourceOccurrence.from_candidate(_candidate())

    with pytest.raises(dataclasses.FrozenInstanceError):
        o.record_uid = "uid_changed"


# ---------- 字段不得污染 A3-L1 主产物 ----------

_EXPECTED_TO_DICT_KEY_ORDER = [
    "persona_id", "character_name", "source_record_uid", "source_domain",
    "raw_fact_text", "constraint_type_candidate", "mapping_method",
    "mapping_confidence", "mapping_status", "mapping_reason",
    "mapping_risk_tier", "mapping_risk_reason", "mapping_risk_flags",
    "subtype_candidate", "value", "subject", "relation", "status", "topic",
    "preferred_position", "occurrence_count", "source_record_uids",
    "persona_resolution_pending", "source_annotation_score",
    "source_annotation_scores", "source_domains",
    "source_semantic_support_review_pending", "audit_sample_selected",
    "source_fact_text", "segment_index", "source_fact_texts",
    "segment_indices", "context_dependent", "mapping_candidate_id",
]


def test_candidate_has_source_occurrences_field_defaulting_to_empty():
    c = _candidate()

    assert c.source_occurrences == []


def test_to_dict_excludes_source_occurrences():
    """95.8% 的候选只有一个 occurrence，序列化等于把顶层字段逐字复制一遍，
    会让 candidates.json 涨 33%；而且它一进 to_dict() 就会连带改 CSV 列、
    产物 SHA 和 v4.15 manifest 基线。to_dict() 用的是 dict(self.__dict__)，
    所以必须显式 pop，不能只靠"不去写它"。"""
    c = _candidate()
    c.source_occurrences = [SourceOccurrence.from_candidate(_candidate())]

    d = c.to_dict()

    assert "source_occurrences" not in d


def test_to_dict_field_set_is_unchanged():
    """A3-L1 主产物字段不仅集合要保持不变，声明顺序也要保持不变——
    to_dict() 用 dict(self.__dict__)，键序跟 dataclass 字段声明顺序一致；
    run_layer1.py 里 CSV 的列名又是从 candidates_json[0].keys() 派生的。
    只断言集合相等挡不住"把 MappingCandidate 里的字段重新分组排列"这类
    改动——字段集合不变，但 JSON 键序和 CSV 列序会变，冻结产物的 SHA 会
    静默失效。所以这里按序比较 list，不是比较 set。"""
    c = _candidate()

    assert list(c.to_dict().keys()) == _EXPECTED_TO_DICT_KEY_ORDER


def test_source_occurrences_does_not_participate_in_equality():
    """compare=False：来源快照是追溯信息，不是候选身份的一部分。"""
    a = _candidate()
    b = _candidate()
    b.source_occurrences = [SourceOccurrence.from_candidate(_candidate())]

    assert a == b


def test_source_occurrences_does_not_participate_in_dedup_key():
    c = _candidate()
    key_before = c.dedup_key()
    c.source_occurrences = [SourceOccurrence.from_candidate(_candidate())]

    assert c.dedup_key() == key_before


# ---------- _dedup() 必须在保守聚合之前捕获 ----------

from evaluation.characterbench.mapping.layer1_mapper import _dedup


def _pair_sharing_one_dedup_key():
    """两条会被判成同一逻辑候选的来源：一条干净的 auto_mapped，
    一条跨分句指代的 needs_review。保守聚合会把代表候选降级。"""
    clean = _candidate(
        source_record_uid="uid_a", source_domain="身份背景",
        source_fact_text="妈妈是李红", segment_index=0, raw_fact_text="妈妈是李红",
        mapping_confidence=0.9, mapping_status="auto_mapped",
        context_dependent=False, relation="parent", subject="李红",
    )
    risky = _candidate(
        source_record_uid="uid_b", source_domain="社会关系",
        source_fact_text="张三很好,他的妈妈是李红", segment_index=1,
        raw_fact_text="他的妈妈是李红",
        mapping_confidence=0.6, mapping_status="needs_review",
        context_dependent=True, relation="parent", subject="李红",
    )
    return clean, risky


def test_occurrences_capture_pre_aggregation_state():
    """核心回归：保守聚合会把代表候选降级成 needs_review / context_dependent，
    但两条 occurrence 必须各自保留自己原本的状态。如果在聚合之后才快照，
    两条都会变成聚合后的值，"是哪个来源导致降级"就再也查不出来了。"""
    clean, risky = _pair_sharing_one_dedup_key()

    result = _dedup([clean, risky])

    assert len(result) == 1
    rep = result[0]
    assert rep.mapping_status == "needs_review"      # 代表候选已被降级
    assert rep.context_dependent is True

    by_uid = {o.record_uid: o for o in rep.source_occurrences}
    assert by_uid["uid_a"].mapping_status == "auto_mapped"     # 来源保持原状
    assert by_uid["uid_a"].context_dependent is False
    assert by_uid["uid_a"].mapping_confidence == 0.9
    assert by_uid["uid_b"].mapping_status == "needs_review"
    assert by_uid["uid_b"].context_dependent is True


def test_degrading_source_is_locatable():
    """标注人要能直接指出是哪个来源拖低了结论。"""
    clean, risky = _pair_sharing_one_dedup_key()

    rep = _dedup([clean, risky])[0]
    culprits = [o.record_uid for o in rep.source_occurrences if o.context_dependent]

    assert culprits == ["uid_b"]


def test_occurrences_are_sorted_independent_of_input_order():
    clean, risky = _pair_sharing_one_dedup_key()
    forward = _dedup([clean, risky])[0]
    clean2, risky2 = _pair_sharing_one_dedup_key()
    backward = _dedup([risky2, clean2])[0]

    assert [o.sort_key() for o in forward.source_occurrences] == \
           [o.sort_key() for o in backward.source_occurrences]
    assert [o.record_uid for o in forward.source_occurrences] == ["uid_a", "uid_b"]


def test_occurrence_count_matches_occurrences_length():
    clean, risky = _pair_sharing_one_dedup_key()

    rep = _dedup([clean, risky])[0]

    assert rep.occurrence_count == len(rep.source_occurrences) == 2


def test_five_flat_lists_are_projections_of_occurrences():
    """五个扁平列表必须能由 source_occurrences 完全推导。固定输入下实测
    1899 条零不一致，这里把它固化成通用不变量。"""
    clean, risky = _pair_sharing_one_dedup_key()
    clean.source_annotation_score = 4
    risky.source_annotation_score = 2

    rep = _dedup([clean, risky])[0]
    occ = rep.source_occurrences

    assert sorted({o.record_uid for o in occ}) == rep.source_record_uids
    assert sorted({o.source_domain for o in occ}) == rep.source_domains
    assert sorted({o.segment_index for o in occ}) == rep.segment_indices
    assert sorted({o.source_fact_text for o in occ if o.source_fact_text}) == rep.source_fact_texts
    assert sorted({o.annotation_score for o in occ
                   if o.annotation_score is not None}) == rep.source_annotation_scores


def test_single_source_candidate_gets_one_occurrence():
    c = _candidate()

    rep = _dedup([c])[0]

    assert len(rep.source_occurrences) == 1
    assert rep.source_occurrences[0].record_uid == "uid_001"


# ---------- 全序排序键与稳定来源身份 ----------


def _occ(**overrides) -> SourceOccurrence:
    return SourceOccurrence.from_candidate(_candidate(**overrides))


def test_canonical_payload_covers_all_eleven_fields():
    """字段增删时这个测试必须一起改——canonical_payload 漏字段会让两条
    实际不同的 occurrence 拿到相同排序键，静默退回非全序状态。"""
    import dataclasses

    o = _occ()
    declared = {f.name for f in dataclasses.fields(SourceOccurrence)}

    assert set(o.canonical_payload().keys()) == declared
    assert len(declared) == 11


def test_sort_key_distinguishes_occurrences_differing_only_in_source_fact_text():
    """这是原三元组键的碰撞场景：record_uid / segment_index / raw_fact_text
    全部相同，只有拆分前的原文不同。"""
    a = _occ(source_fact_text="妈妈是李红,名叫合成寅", segment_index=0,
             raw_fact_text="妈妈是李红")
    b = _occ(source_fact_text="妈妈是李红,爸爸是王强", segment_index=0,
             raw_fact_text="妈妈是李红")

    assert a.sort_key() != b.sort_key()


def test_sort_key_distinguishes_occurrences_differing_only_in_mapping_fields():
    """来源事实完全一致，只有映射判断不同——排序仍须全序。"""
    a = _occ(mapping_method="content_keyword_match", mapping_status="auto_mapped",
             mapping_confidence=0.9)
    b = _occ(mapping_method="fallback_default", mapping_status="needs_review",
             mapping_confidence=0.3)

    assert a.sort_key() != b.sort_key()


def test_sort_is_stable_under_input_reversal_for_colliding_prefix():
    a = _occ(source_fact_text="原文甲", raw_fact_text="共同片段")
    b = _occ(source_fact_text="原文乙", raw_fact_text="共同片段")

    forward = sorted([a, b], key=lambda o: o.sort_key())
    backward = sorted([b, a], key=lambda o: o.sort_key())

    assert [o.sort_key() for o in forward] == [o.sort_key() for o in backward]


def test_segment_index_sorts_numerically_not_lexicographically():
    """真实数据 segment_index 最大到 21。如果排序键把 segment_index 变成
    字符串（例如整个键退化成 canonical JSON 字符串），"10" 会排在 "9"
    前面，顺序被打乱。"""
    occs = [_occ(segment_index=i) for i in (0, 2, 9, 10, 11, 21)]

    ordered = [o.segment_index for o in sorted(reversed(occs), key=lambda o: o.sort_key())]

    assert ordered == [0, 2, 9, 10, 11, 21]


def test_occurrence_id_is_prefixed_full_sha256():
    o = _occ()

    oid = o.occurrence_id()

    assert oid.startswith("occ:")
    assert len(oid) == len("occ:") + 64
    assert all(ch in "0123456789abcdef" for ch in oid[4:])


def test_occurrence_id_ignores_mapping_judgement_fields():
    """evidence 指向的是"哪一条来源文本"，不是"当时用了什么映射方法"。
    规则版本变化不该让已经完成的人工标注失效。"""
    base = _occ(mapping_method="content_keyword_match", mapping_status="auto_mapped",
                mapping_confidence=0.9, context_dependent=False,
                source_annotation_score=1, source_semantic_support_review_pending=False)
    changed = _occ(mapping_method="fallback_default", mapping_status="needs_review",
                   mapping_confidence=0.3, context_dependent=True,
                   source_annotation_score=4, source_semantic_support_review_pending=True)

    assert base.occurrence_id() == changed.occurrence_id()


def test_occurrence_id_differs_on_each_source_identity_field():
    base = _occ()

    variants = [
        _occ(source_record_uid="uid_other"),
        _occ(source_domain="社会关系"),
        _occ(source_fact_text="完全不同的原文"),
        _occ(segment_index=7),
        _occ(raw_fact_text="不同的片段文本"),
    ]

    for v in variants:
        assert v.occurrence_id() != base.occurrence_id()


def test_occurrence_ids_are_unique_within_a_deduped_candidate():
    """PR2 的 evidence validator 会断言候选内 occurrence_id 唯一，
    重复时必须 fail-fast，不允许退化成"取第一条匹配"。"""
    clean, risky = _pair_sharing_one_dedup_key()

    rep = _dedup([clean, risky])[0]
    ids = [o.occurrence_id() for o in rep.source_occurrences]

    assert len(ids) == len(set(ids)) == 2


def test_sort_keys_are_unique_within_a_deduped_candidate():
    """全序的作用域是单个候选的 occurrence 列表——sort_key() 只在 _dedup()
    里排序同一组的成员。跨候选可以共享排序键（同一段原文支撑多个不同约束时
    11 个字段全部相同），那是数据的正常性质，不是缺陷。"""
    clean, risky = _pair_sharing_one_dedup_key()

    rep = _dedup([clean, risky])[0]
    keys = [o.sort_key() for o in rep.source_occurrences]

    assert len(keys) == len(set(keys)) == 2
