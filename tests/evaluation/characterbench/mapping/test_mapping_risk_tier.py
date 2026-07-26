"""
A3-MC（Issue #24）映射风险分层测试。

核心口径：mapping_risk_tier 只描述"这条候选的映射归属有多不确定"，
不掺入 benchmark 严重性（annotation_score）和数据质量疑点
（semantic_support_review_pending）——那两类分别属于 A5 和 A2/A6 链。

MR0 是发布阻塞级风险：persona 归属或跨分句关系 owner 未解决，
可能把别人的事实写进当前 persona 的约束库。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.characterbench.mapping.layer1_mapper import (
    MappingCandidate,
    apply_mapping_risk,
    mapping_risk_tier,
    validate_mapping_risk_assignment,
)
from evaluation.characterbench.mapping.run_layer1 import auto_mapped_audit_pool


def _candidate(**overrides) -> MappingCandidate:
    """构造一条"没有任何映射风险"的普通 needs_review 候选，测试按需覆盖字段。"""
    base = dict(
        persona_id="persona_test_abc123",
        character_name="测试角色",
        source_record_uid="uid_001",
        source_domain="身份背景",
        raw_fact_text="他的妈妈是李红",
        constraint_type_candidate="identity_fact",
        mapping_method="content_keyword_match",
        mapping_confidence=0.45,
        mapping_status="needs_review",
        mapping_reason="测试用候选",
    )
    base.update(overrides)
    return MappingCandidate(**base)


# ---------- MR0：映射归属阻塞 ----------


def test_persona_resolution_pending_is_mr0():
    tier, _, flags = mapping_risk_tier(_candidate(persona_resolution_pending=True))
    assert tier == "MR0"
    assert "persona_resolution_pending" in flags


def test_context_dependent_is_mr0():
    tier, _, flags = mapping_risk_tier(_candidate(context_dependent=True))
    assert tier == "MR0"
    assert "context_dependent" in flags


def test_both_mr0_flags_are_both_recorded():
    tier, _, flags = mapping_risk_tier(
        _candidate(persona_resolution_pending=True, context_dependent=True)
    )
    assert tier == "MR0"
    assert set(flags) == {"persona_resolution_pending", "context_dependent"}


def test_context_dependent_with_unknown_type_is_mr0_not_mr2():
    """MR0 必须先于 MR2 命中，否则归属不明的候选会被当成普通的类型未知项。"""
    tier, _, _ = mapping_risk_tier(
        _candidate(context_dependent=True, constraint_type_candidate="unknown")
    )
    assert tier == "MR0"


def test_auto_mapped_with_persona_resolution_pending_is_mr0():
    """auto_mapped 不改变归属风险：persona 冲突仍然是发布阻塞级。"""
    tier, _, flags = mapping_risk_tier(
        _candidate(mapping_status="auto_mapped", mapping_confidence=0.9,
                   persona_resolution_pending=True)
    )
    assert tier == "MR0"
    assert "persona_resolution_pending" in flags


# ---------- 不得单独触发 MR0 的来源元数据 ----------


def test_annotation_score_1_alone_is_not_mr0():
    """annotation_score 是 benchmark 标签，属于 A5 链，不是映射风险。"""
    tier, _, flags = mapping_risk_tier(_candidate(source_annotation_score=1))
    assert tier != "MR0"
    assert flags == []


def test_semantic_support_pending_alone_is_not_mr0():
    """语义支持待复核属于 A2/A6 数据质量链，不是映射风险。"""
    tier, _, flags = mapping_risk_tier(
        _candidate(source_semantic_support_review_pending=True)
    )
    assert tier != "MR0"
    assert flags == []


# ---------- MR1-MR5 ----------


def test_needs_review_relationship_is_mr1():
    tier, _, _ = mapping_risk_tier(
        _candidate(constraint_type_candidate="relationship")
    )
    assert tier == "MR1"


def test_plain_unknown_type_is_mr2():
    tier, _, _ = mapping_risk_tier(
        _candidate(constraint_type_candidate="unknown", mapping_method="fallback_default",
                   mapping_confidence=0.3)
    )
    assert tier == "MR2"


def test_mid_confidence_known_type_keyword_hit_is_mr3():
    tier, _, _ = mapping_risk_tier(
        _candidate(constraint_type_candidate="identity_fact",
                   mapping_method="content_keyword_match", mapping_confidence=0.6)
    )
    assert tier == "MR3"


def test_other_needs_review_is_mr4():
    tier, _, _ = mapping_risk_tier(
        _candidate(constraint_type_candidate="identity_fact",
                   mapping_method="fallback_default", mapping_confidence=0.3)
    )
    assert tier == "MR4"


def test_auto_mapped_without_mr0_risk_is_mr5():
    tier, _, _ = mapping_risk_tier(
        _candidate(mapping_status="auto_mapped", mapping_confidence=0.9)
    )
    assert tier == "MR5"


def test_audit_sample_selected_does_not_affect_tier():
    """audit_sample_selected 只表示是否被抽中，与风险定级正交。"""
    sampled = mapping_risk_tier(
        _candidate(mapping_status="auto_mapped", mapping_confidence=0.9,
                   audit_sample_selected=True)
    )
    unsampled = mapping_risk_tier(
        _candidate(mapping_status="auto_mapped", mapping_confidence=0.9,
                   audit_sample_selected=False)
    )
    assert sampled[0] == unsampled[0] == "MR5"


def test_mr3_threshold_follows_auto_mapped_threshold_constant():
    """MR3 的置信度上界必须跟随 _AUTO_MAPPED_THRESHOLD，不得硬编码 0.8。"""
    from evaluation.characterbench.mapping import layer1_mapper

    just_below = layer1_mapper._AUTO_MAPPED_THRESHOLD - 0.01
    tier, _, _ = mapping_risk_tier(
        _candidate(mapping_method="content_keyword_match", mapping_confidence=just_below)
    )
    assert tier == "MR3"


# ---------- 发布审计池与风险分层正交 ----------


def test_audit_pool_is_every_auto_mapped_candidate():
    """审计池的口径是 mapping_status，与 MR 等级无关。"""
    auto_a = _candidate(mapping_status="auto_mapped", mapping_confidence=0.9,
                        source_record_uid="uid_a")
    auto_b = _candidate(mapping_status="auto_mapped", mapping_confidence=0.85,
                        source_record_uid="uid_b")
    pending = _candidate(mapping_status="needs_review", source_record_uid="uid_c")

    pool = auto_mapped_audit_pool([auto_a, auto_b, pending])

    assert len(pool) == 2
    assert pending not in pool


def test_mr0_auto_mapped_candidate_stays_in_audit_pool():
    """#24 的核心回归：auto_mapped + persona_resolution_pending 落 MR0，
    但绝不能因此被排除出发布审计池——否则 verify_release_csv 的门禁会漏项。"""
    risky = _candidate(mapping_status="auto_mapped", mapping_confidence=0.9,
                       persona_resolution_pending=True)

    tier, _, _ = mapping_risk_tier(risky)
    pool = auto_mapped_audit_pool([risky])

    assert tier == "MR0"
    assert risky in pool


# ---------- 字段迁移 ----------


def test_apply_mapping_risk_fills_all_three_fields():
    grouped = {"persona_test_abc123": [_candidate(context_dependent=True)]}

    apply_mapping_risk(grouped)
    c = grouped["persona_test_abc123"][0]

    assert c.mapping_risk_tier == "MR0"
    assert c.mapping_risk_reason
    assert c.mapping_risk_flags == ["context_dependent"]


def test_old_review_priority_fields_are_gone():
    """迁移必须彻底，不留会被下游继续读取的旧字段。"""
    c = _candidate()

    assert not hasattr(c, "review_priority")
    assert not hasattr(c, "review_reason")


def test_serialized_candidate_exposes_risk_fields_not_review_priority():
    c = _candidate(persona_resolution_pending=True)
    apply_mapping_risk({"p": [c]})

    d = c.to_dict()

    assert d["mapping_risk_tier"] == "MR0"
    assert d["mapping_risk_flags"] == ["persona_resolution_pending"]
    assert "review_priority" not in d
    assert "review_reason" not in d


# ---------- 合同层：非法状态与未定级不得被静默兜底 ----------


def test_invalid_mapping_status_cannot_fall_into_mr5():
    """MR5 的定义是"mapping_status == auto_mapped 且未命中 MR0"。
    在此之前的实现用"不是 needs_review 就返回 MR5"兜底，任何非法状态
    都会被静默定级成风险最低的一档。当前流水线只产出两种状态，所以这是
    合同层漏洞而不是线上缺陷，但它必须在扩展状态枚举之前封住。"""
    with pytest.raises(ValueError, match="unsupported mapping_status"):
        mapping_risk_tier(_candidate(mapping_status="pending"))


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"context_dependent": True},
        {"persona_resolution_pending": True},
        {"context_dependent": True, "persona_resolution_pending": True},
    ],
    ids=["无flag", "context_dependent", "persona_pending", "两个flag"],
)
def test_invalid_mapping_status_is_rejected_even_when_mr0_would_hit(overrides):
    """非法状态与命中 MR0 曾是两条互相遮蔽的路径。

    上面那条测试只覆盖了"非法状态且不带任何 MR0 flag"。而 flags 的计算和
    `return "MR0"` 原本排在状态校验之前，于是候选只要带上 context_dependent
    或 persona_resolution_pending，函数在第一段就返回了，末尾的 raise 根本
    走不到——非法 mapping_status 被静默放行。之后
    validate_mapping_risk_assignment() 只检查 mapping_risk_tier 是否合法，
    看到 "MR0" 同样放行，最终产物就能带着非法状态落盘。

    所以这里必须把三种命中 MR0 的组合都钉住：合同是"除两种合法状态外一律
    报错"，就不能让任何一条正常返回路径排在校验前面。"""
    with pytest.raises(ValueError, match="unsupported mapping_status"):
        mapping_risk_tier(_candidate(mapping_status="pending", **overrides))


def test_ungraded_candidate_has_no_tier_instead_of_looking_like_mr4():
    """定级依赖 persona 同名冲突这类跨 persona 信息，只能在 map_dataset()
    之后由 apply_mapping_risk() 补齐。库调用方如果跳过这一步直接序列化，
    产物必须表现为"没有定级"，不能顶着一个看起来合法的 MR4。"""
    c = _candidate()

    assert c.mapping_risk_tier is None
    assert c.to_dict()["mapping_risk_tier"] is None


def test_validate_mapping_risk_assignment_rejects_ungraded_candidates():
    graded = _candidate(source_record_uid="uid_graded")
    apply_mapping_risk({"p": [graded]})
    ungraded = _candidate(source_record_uid="uid_ungraded")
    ungraded.mapping_candidate_id = "cand:persona_test_abc123:ungraded"

    with pytest.raises(RuntimeError, match="valid mapping risk tier"):
        validate_mapping_risk_assignment([graded, ungraded])


def test_validate_mapping_risk_assignment_passes_after_apply():
    grouped = {"p": [_candidate(), _candidate(mapping_status="auto_mapped",
                                              mapping_confidence=0.9)]}
    apply_mapping_risk(grouped)

    validate_mapping_risk_assignment(grouped["p"])  # 不抛异常即通过
