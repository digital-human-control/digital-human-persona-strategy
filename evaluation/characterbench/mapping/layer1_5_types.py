"""
evaluation.characterbench.mapping.layer1_5_types

Layer1.5（LLM结构化预标注）的接口契约。
见 docs/characterbench/layer1_5_design.md 第4/5/6/7节。

这个模块只包含：
  - 输入/输出数据结构（dataclass形式，对应设计文档里的JSON schema）
  - 纯代码、不需要调用模型的校验函数（validate_llm_output）

不包含：任何网络调用、模型选型、API key、prompt正文。真正接入模型是
后续独立的一轮工作，这个模块提前把"输出必须长什么样、怎么判断输出可信"
定下来、写好测试，方便接入时直接复用，不用等到那时候才现场设计。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Optional

# 跟 persona_schema.RelationType / RelationStatus 保持同一套枚举值，
# 这里不 import persona_schema（避免这个纯数据模块反过来依赖运行时schema），
# 但取值必须手动保持同步——如果persona_schema那边扩表，这里也要跟着改。
ALLOWED_RELATION_TYPES = frozenset({
    "spouse", "parent", "child", "sibling", "friend", "colleague", "teacher", "student",
    "employer", "employee", "partner", "rival", "classmate", "family_member", "in_law",
    "teammate", "ally", "authority", "other",
})
ALLOWED_RELATION_STATUS = frozenset({"current", "former", "unknown"})


@dataclass(frozen=True)
class EntityRef:
    entity_id: str
    name: str
    role: str  # "persona" | "other"

    def __post_init__(self):
        if not self.entity_id:
            raise ValueError("EntityRef.entity_id 不能为空")
        if not self.name:
            raise ValueError("EntityRef.name 不能为空")
        if self.role not in ("persona", "other"):
            raise ValueError(f"EntityRef.role 必须是 'persona' 或 'other'，实际是 {self.role!r}")


@dataclass(frozen=True)
class RelationProposal:
    owner_entity_id: str
    relation: str
    target_entity_id: str
    status: str
    evidence_span: str


@dataclass(frozen=True)
class Layer15Input:
    persona_id: str
    persona_name: str
    source_fact_text: str
    rule_candidate_ids: tuple[str, ...] = field(default_factory=tuple)

    def task_id(self) -> str:
        """l15:<persona_id>:<source_fact_text哈希前12位>——见设计文档第7节。
        跟mapping_candidate_id不是一回事：一次task可能对应Layer1的多个候选。
        """
        digest = hashlib.sha256(self.source_fact_text.encode("utf-8")).hexdigest()[:12]
        return f"l15:{self.persona_id}:{digest}"


@dataclass(frozen=True)
class Layer15Output:
    entities: tuple[EntityRef, ...]
    relations: tuple[RelationProposal, ...]
    abstain_reason: Optional[str] = None
    unresolved_references: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self):
        # abstain_reason的三态契约：None=未弃权，非空字符串=明确弃权，
        # 空字符串=非法——"弃权但没给理由"不是一个应该存在的状态，
        # 硬性拒绝在构造时就报错，不留到validate_llm_output()才发现。
        if self.abstain_reason is not None and not self.abstain_reason.strip():
            raise ValueError(
                "Layer15Output.abstain_reason 不能是空字符串——要么是None(未弃权)，"
                "要么是非空的弃权理由，空字符串代表'弃权但没有理由'，这是非法状态"
            )


class Layer15ValidationError(Exception):
    """模型输出没通过校验，不应该产出llm_proposed候选，按abstain处理。"""


def validate_llm_output(source_fact_text: str, output: Layer15Output) -> list[str]:
    """返回问题列表；非空表示这次模型输出不可信，调用方应该丢弃全部
    relations、整条fact保持needs_review状态，不产出任何llm_proposed候选。

    这个函数不需要模型，纯代码校验，现在就可以写、可以测——将来真正接入
    模型时，这是第一道防线，模型输出必须先过这一关才有资格进入
    llm_proposed状态。
    """
    problems: list[str] = []

    if output.abstain_reason is not None:
        if output.relations:
            problems.append(
                "abstain_reason非空但relations不为空——模型表示弃权时不应该同时给出关系建议，"
                "这是矛盾状态，不能既弃权又被读取出关系"
            )
        return problems

    persona_entities = [e for e in output.entities if e.role == "persona"]
    if len(persona_entities) != 1:
        problems.append(
            f"应该恰好有1个role='persona'的entity，实际有{len(persona_entities)}个"
        )

    entity_ids = [e.entity_id for e in output.entities]
    if len(entity_ids) != len(set(entity_ids)):
        duplicates = sorted({eid for eid in entity_ids if entity_ids.count(eid) > 1})
        problems.append(f"entities里存在重复的entity_id: {duplicates}")
    entity_id_set = set(entity_ids)

    for rel in output.relations:
        if not rel.evidence_span.strip():
            problems.append(f"owner={rel.owner_entity_id!r} 的evidence_span不能为空——空字符串"
                             f"是任何source_fact_text的子串（Python里''in任何字符串都是True），"
                             f"不做单独检查的话会被''in source_fact_text''悄悄放过")
        elif rel.evidence_span not in source_fact_text:
            problems.append(
                f"evidence_span {rel.evidence_span!r} 在source_fact_text中找不到，疑似模型编造"
            )
        if rel.relation not in ALLOWED_RELATION_TYPES:
            problems.append(f"relation {rel.relation!r} 不在persona_schema.RelationType枚举内")
        if rel.status not in ALLOWED_RELATION_STATUS:
            problems.append(f"status {rel.status!r} 不在persona_schema.RelationStatus枚举内")
        if rel.owner_entity_id not in entity_id_set:
            problems.append(f"owner_entity_id {rel.owner_entity_id!r} 没有在entities列表里声明")
        if rel.target_entity_id not in entity_id_set:
            problems.append(f"target_entity_id {rel.target_entity_id!r} 没有在entities列表里声明")

    return problems


def relations_owned_by_persona(output: Layer15Output) -> tuple[RelationProposal, ...]:
    """只取owner_entity_id指向role='persona'那个entity的relation——
    "父亲是风行涛"如果owner其实是风惜云（role='other'），这里会被过滤掉，
    不会被误当成persona自己的约束。调用前应该先跑validate_llm_output()
    确认输出本身没问题。

    弃权(abstain_reason非空)时无条件返回空——不依赖调用方记得先检查
    abstain_reason，这里做一层防御，即使某处校验被绕过，也不会把弃权
    状态下的relations误读出来。
    """
    if output.abstain_reason is not None:
        return ()
    persona_ids = {e.entity_id for e in output.entities if e.role == "persona"}
    return tuple(r for r in output.relations if r.owner_entity_id in persona_ids)
