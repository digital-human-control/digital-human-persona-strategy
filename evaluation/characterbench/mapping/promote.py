"""
evaluation.characterbench.mapping.promote

把Layer1产出的候选（MappingCandidate）转成真正的 persona_schema 对象。

只promote mapping_status=="auto_mapped" 的候选。

v4.1修正：之前auto_mapped候选构造失败时会被悄悄记进skipped列表、run_layer1.py
也没往summary里写，等于一条本该出现在预览人设里的约束凭空消失。现在改成：
auto_mapped候选构造失败 = 直接抛异常，中止这次promote——"标成auto_mapped却连
schema自己的校验都过不了"说明Layer1分类逻辑或schema接口有bug，应该让人立刻
看到，不是安静跳过再假装这个角色没问题。
"""
from __future__ import annotations

from typing import Any

from persona_schema import (
    IdentityFact,
    IdentitySubtype,
    PersonaConstraints,
    RelationStatus,
    RelationType,
    Relationship,
)

from .layer1_mapper import MappingCandidate


class PromotionError(Exception):
    """一条标记为auto_mapped的候选，构造成真正的persona_schema对象时失败了。
    这是Layer1逻辑或schema接口的bug，不是可以安静跳过的正常情况。"""


def promote_auto_mapped(persona_id: str, candidates: list[MappingCandidate]) -> tuple[PersonaConstraints, dict[str, Any]]:
    """返回 (仅含auto_mapped候选的PersonaConstraints预览, 处理报告)。
    处理报告包含重复内容去重掉的条数——那是正常情况，不算错误，跟
    PromotionError(异常构造失败)是两回事。
    """
    identity_facts: list[IdentityFact] = []
    relationships: list[Relationship] = []
    duplicate_skipped: list[str] = []
    seen_ids: set[str] = set()

    for c in candidates:
        if c.mapping_status != "auto_mapped":
            continue
        try:
            if c.constraint_type_candidate == "identity_fact":
                obj = IdentityFact.create(
                    persona_id, IdentitySubtype(c.subtype_candidate), c.value, source_domain=c.source_domain,
                )
                if obj.constraint_id in seen_ids:
                    duplicate_skipped.append(f"{c.mapping_candidate_id}: 内容与已有约束重复")
                    continue
                seen_ids.add(obj.constraint_id)
                identity_facts.append(obj)
            elif c.constraint_type_candidate == "relationship":
                obj = Relationship.create(
                    persona_id, c.subject, RelationType(c.relation), c.value,
                    status=RelationStatus(c.status), source_relation=c.raw_fact_text,
                )
                if obj.constraint_id in seen_ids:
                    duplicate_skipped.append(f"{c.mapping_candidate_id}: 内容与已有约束重复")
                    continue
                seen_ids.add(obj.constraint_id)
                relationships.append(obj)
            else:
                raise PromotionError(
                    f"候选 {c.mapping_candidate_id} 被标为auto_mapped，但constraint_type_candidate="
                    f"{c.constraint_type_candidate!r} 不是promote_auto_mapped能处理的类型——"
                    f"这不应该发生，说明分类逻辑给了不一致的mapping_status/type组合。"
                )
        except ValueError as e:
            raise PromotionError(
                f"候选 {c.mapping_candidate_id} 被标为auto_mapped，但构造persona_schema对象时被拒绝"
                f"({e})——说明Layer1的置信度判断和schema自己的校验规则不一致，需要排查，不能跳过。"
            ) from e

    persona = PersonaConstraints(persona_id=persona_id, identity_facts=identity_facts, relationships=relationships)
    report = {"duplicate_skipped_count": len(duplicate_skipped), "duplicate_skipped": duplicate_skipped}
    return persona, report
