"""
persona_schema.models

v0.1（第二轮严格化）。相对上一轮的关键变化：

1. 必填字段校验从 .create() 移进每个类自己的 __post_init__()——不管是走
   .create()、loader直接构造、还是未来数据库反序列化，都会执行同一套校验，
   不再是".create()严格、其他路径宽松"。
2. 每个类新增 expected_constraint_id()，PersonaConstraints.validate() 据此
   核对"当前内容"和"当前ID"是否还对得上——只改value不改constraint_id这种
   篡改/半途migration，现在会被明确抓出来。
3. LanguageStyle的ID payload补上avoided_phrases；ValueBoundary补上strength。
   哪些字段进ID、哪些不进，是明确的产品决策，写在每个 _payload() 旁边的注释里，
   不是随手漏掉。
4. Relationship 新增 status（current/former/unknown）正交字段，处理"前女友"
   这类关系；RelationType 词表基于对250条真实数据的核验扩到19个值。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Optional

from .id_generator import generate_constraint_id

SCHEMA_VERSION = "0.1.0"


class IdentitySubtype(str, Enum):
    BACKGROUND = "background"
    EXPERIENCE = "experience"
    ACHIEVEMENT = "achievement"
    INTEREST = "interest"
    PERSONALITY = "personality"


class RelationType(str, Enum):
    """关系归一化词表。v0.1基于对250条attribute_consistency_bot真实数据中
    全部43条relationship_setting记录的核验确定，覆盖基础关系+6个数据驱动新增值。
    冻结后扩表会影响已生成的constraint_id，扩表前评估影响面。

    没有强行拆分的近义词（明确归入更通用的类型，原文进source_relation）：
      confidant → friend；coach → teacher；fan → other；companion → 视上下文
    """
    SPOUSE = "spouse"
    PARENT = "parent"
    CHILD = "child"
    SIBLING = "sibling"
    FRIEND = "friend"
    COLLEAGUE = "colleague"
    TEACHER = "teacher"
    STUDENT = "student"
    EMPLOYER = "employer"
    EMPLOYEE = "employee"
    PARTNER = "partner"
    RIVAL = "rival"
    # 数据驱动新增（250条真实数据核验后确认需要）：
    CLASSMATE = "classmate"          # "从小学开始就是同班同学" 等，至少3条
    FAMILY_MEMBER = "family_member"  # "视为家人"/"家族成员"，非血缘但被当作家人
    IN_LAW = "in_law"                # 姻亲：妹夫、大舅子等
    TEAMMATE = "teammate"            # 教练/队友/球迷的复合关系场景
    ALLY = "ally"                    # 共同守护世界、同伴、结盟关系
    AUTHORITY = "authority"          # 君主/统治者与其臣民、所属地的关系
    OTHER = "other"


class RelationStatus(str, Enum):
    """与 RelationType 正交的状态轴，处理"前女友""前妻""曾经的老师"这类
    关系。不建议为每个"前-"关系单独开一个RelationType值。"""
    CURRENT = "current"
    FORMER = "former"
    UNKNOWN = "unknown"


class ValueBoundaryStrength(str, Enum):
    SOFT = "soft"
    HARD = "hard"


class ProhibitedSeverity(str, Enum):
    SOFT = "soft"
    HARD = "hard"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _as_tuple(items: Optional[Iterable[str]]) -> tuple[str, ...]:
    return tuple(items) if items else ()


@dataclass(frozen=True)
class IdentityFact:
    constraint_id: str
    subtype: IdentitySubtype
    value: str
    source_domain: Optional[str] = None  # 保留 CharacterBench 原始 domain，便于溯源，不参与哈希

    def __post_init__(self):
        _require(bool(self.value and self.value.strip()), "IdentityFact.value 不能为空")

    def _payload(self) -> dict[str, Any]:
        return {"subtype": self.subtype.value, "value": self.value}

    def expected_constraint_id(self, persona_id: str) -> str:
        return generate_constraint_id(persona_id, "identity_fact", self.subtype.value, self._payload())

    @classmethod
    def create(cls, persona_id: str, subtype: IdentitySubtype, value: str,
               source_domain: Optional[str] = None) -> "IdentityFact":
        obj = cls(constraint_id="", subtype=subtype, value=value, source_domain=source_domain)
        cid = obj.expected_constraint_id(persona_id)
        object.__setattr__(obj, "constraint_id", cid)
        return obj

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_id": self.constraint_id,
            "constraint_type": "identity_fact",
            "subtype": self.subtype.value,
            "value": self.value,
            "source_domain": self.source_domain,
        }


@dataclass(frozen=True)
class Relationship:
    constraint_id: str
    subject: str            # 关系另一方，例如 "用户" 或另一个 persona_id
    relation: RelationType
    value: str               # 人类可读描述，例如 "用户是角色的妹妹"
    status: RelationStatus = RelationStatus.CURRENT
    source_relation: Optional[str] = None  # CharacterBench 原始关系措辞，未归一化前的文本

    def __post_init__(self):
        _require(bool(self.subject and self.subject.strip()), "Relationship.subject 不能为空")
        _require(bool(self.value and self.value.strip()), "Relationship.value 不能为空")

    def _payload(self) -> dict[str, Any]:
        return {"subject": self.subject, "relation": self.relation.value,
                "value": self.value, "status": self.status.value}

    def expected_constraint_id(self, persona_id: str) -> str:
        return generate_constraint_id(persona_id, "relationship", self.relation.value, self._payload())

    @classmethod
    def create(cls, persona_id: str, subject: str, relation: RelationType, value: str,
               status: RelationStatus = RelationStatus.CURRENT,
               source_relation: Optional[str] = None) -> "Relationship":
        obj = cls(constraint_id="", subject=subject, relation=relation, value=value,
                   status=status, source_relation=source_relation)
        cid = obj.expected_constraint_id(persona_id)
        object.__setattr__(obj, "constraint_id", cid)
        return obj

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_id": self.constraint_id,
            "constraint_type": "relationship",
            "subject": self.subject,
            "relation": self.relation.value,
            "value": self.value,
            "status": self.status.value,
            "source_relation": self.source_relation,
        }


@dataclass(frozen=True)
class ValueBoundary:
    constraint_id: str
    topic: str
    preferred_position: str
    strength: ValueBoundaryStrength = ValueBoundaryStrength.SOFT
    # exceptions 是"附属配置"，不进ID payload：调整豁免场景不代表这是一条
    # 不同的价值边界。ID标识的是核心规则(topic+position+strength)，exceptions
    # 的变化只通过 persona_version 追踪，不改变 constraint_id。
    exceptions: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self):
        object.__setattr__(self, "exceptions", tuple(self.exceptions))
        _require(bool(self.topic and self.topic.strip()), "ValueBoundary.topic 不能为空")
        _require(bool(self.preferred_position and self.preferred_position.strip()),
                  "ValueBoundary.preferred_position 不能为空")

    def _payload(self) -> dict[str, Any]:
        return {"topic": self.topic, "preferred_position": self.preferred_position,
                "strength": self.strength.value}

    def expected_constraint_id(self, persona_id: str) -> str:
        return generate_constraint_id(persona_id, "value_boundary", self.topic, self._payload())

    @classmethod
    def create(cls, persona_id: str, topic: str, preferred_position: str,
               strength: ValueBoundaryStrength = ValueBoundaryStrength.SOFT,
               exceptions: Optional[Iterable[str]] = None) -> "ValueBoundary":
        obj = cls(constraint_id="", topic=topic, preferred_position=preferred_position,
                   strength=strength, exceptions=_as_tuple(exceptions))
        cid = obj.expected_constraint_id(persona_id)
        object.__setattr__(obj, "constraint_id", cid)
        return obj

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_id": self.constraint_id,
            "constraint_type": "value_boundary",
            "topic": self.topic,
            "preferred_position": self.preferred_position,
            "strength": self.strength.value,
            "exceptions": list(self.exceptions),
        }


@dataclass(frozen=True)
class ProhibitedItem:
    constraint_id: str
    scenario: str
    prohibited_behavior: str
    fallback_action: str
    # trigger_patterns 是"如何检测"的实现细节，fallback_action 是"如何应对"的
    # 实现细节；两者都不进ID payload，只有scenario+prohibited_behavior（这条
    # 禁止事项到底是什么）+ severity（已经作为ID的subtype槊位，见下方
    # generate_constraint_id的第三个参数）决定ID。调整触发词/兜底话术不算
    # "变成另一条禁止事项"，只通过 persona_version 追踪。
    trigger_patterns: tuple[str, ...] = field(default_factory=tuple)
    severity: ProhibitedSeverity = ProhibitedSeverity.HARD

    def __post_init__(self):
        object.__setattr__(self, "trigger_patterns", tuple(self.trigger_patterns))
        _require(bool(self.scenario and self.scenario.strip()), "ProhibitedItem.scenario 不能为空")
        _require(bool(self.prohibited_behavior and self.prohibited_behavior.strip()),
                  "ProhibitedItem.prohibited_behavior 不能为空")
        _require(bool(self.fallback_action and self.fallback_action.strip()),
                  "ProhibitedItem.fallback_action 不能为空——禁止事项必须给出替代动作")

    def _payload(self) -> dict[str, Any]:
        return {"scenario": self.scenario, "prohibited_behavior": self.prohibited_behavior}

    def expected_constraint_id(self, persona_id: str) -> str:
        return generate_constraint_id(persona_id, "prohibited_item", self.severity.value, self._payload())

    @classmethod
    def create(cls, persona_id: str, scenario: str, prohibited_behavior: str, fallback_action: str,
               trigger_patterns: Optional[Iterable[str]] = None,
               severity: ProhibitedSeverity = ProhibitedSeverity.HARD) -> "ProhibitedItem":
        obj = cls(constraint_id="", scenario=scenario, prohibited_behavior=prohibited_behavior,
                   fallback_action=fallback_action, trigger_patterns=_as_tuple(trigger_patterns),
                   severity=severity)
        cid = obj.expected_constraint_id(persona_id)
        object.__setattr__(obj, "constraint_id", cid)
        return obj

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_id": self.constraint_id,
            "constraint_type": "prohibited_item",
            "scenario": self.scenario,
            "prohibited_behavior": self.prohibited_behavior,
            "fallback_action": self.fallback_action,
            "trigger_patterns": list(self.trigger_patterns),
            "severity": self.severity.value,
        }


@dataclass(frozen=True)
class LanguageStyle:
    constraint_id: str
    formality: Optional[str] = None
    sentence_length: Optional[str] = None
    empathy_level: Optional[str] = None
    preferred_phrases: tuple[str, ...] = field(default_factory=tuple)
    # avoided_phrases 现在纳入ID payload——之前漏了，会导致"避免说A" 和
    # "避免说B" 在其余字段相同时得到同一个ID，这是内容层面的语义bug，不是
    # 附属配置，必须参与哈希。
    avoided_phrases: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self):
        object.__setattr__(self, "preferred_phrases", tuple(self.preferred_phrases))
        object.__setattr__(self, "avoided_phrases", tuple(self.avoided_phrases))
        _require(
            any([self.formality, self.sentence_length, self.empathy_level,
                 self.preferred_phrases, self.avoided_phrases]),
            "LanguageStyle 至少要有一个非空属性，全部为空没有任何约束意义",
        )

    def _payload(self) -> dict[str, Any]:
        return {
            "formality": self.formality,
            "sentence_length": self.sentence_length,
            "empathy_level": self.empathy_level,
            "preferred_phrases": sorted(self.preferred_phrases) if self.preferred_phrases else None,
            "avoided_phrases": sorted(self.avoided_phrases) if self.avoided_phrases else None,
        }

    def expected_constraint_id(self, persona_id: str) -> str:
        return generate_constraint_id(persona_id, "language_style", self.formality or "_", self._payload())

    @classmethod
    def create(cls, persona_id: str, formality: Optional[str] = None, sentence_length: Optional[str] = None,
               empathy_level: Optional[str] = None, preferred_phrases: Optional[Iterable[str]] = None,
               avoided_phrases: Optional[Iterable[str]] = None) -> "LanguageStyle":
        obj = cls(constraint_id="", formality=formality, sentence_length=sentence_length,
                   empathy_level=empathy_level, preferred_phrases=_as_tuple(preferred_phrases),
                   avoided_phrases=_as_tuple(avoided_phrases))
        cid = obj.expected_constraint_id(persona_id)
        object.__setattr__(obj, "constraint_id", cid)
        return obj

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_id": self.constraint_id,
            "constraint_type": "language_style",
            "formality": self.formality,
            "sentence_length": self.sentence_length,
            "empathy_level": self.empathy_level,
            "preferred_phrases": list(self.preferred_phrases),
            "avoided_phrases": list(self.avoided_phrases),
        }


@dataclass(frozen=True)
class PersonaConstraints:
    """一个角色的完整人设约束库。persona_consistency 和 dialogue_strategy
    唯一应该读取的人设数据结构。整体不可变：任何"修改"都应该是构造一个新实例，
    而不是就地改字段——这样两个消费方谁都不可能意外改到对方也在用的同一份数据。
    """
    persona_id: str
    schema_version: str = SCHEMA_VERSION
    persona_version: str = "1.0.0"
    identity_facts: tuple[IdentityFact, ...] = field(default_factory=tuple)
    relationships: tuple[Relationship, ...] = field(default_factory=tuple)
    value_boundaries: tuple[ValueBoundary, ...] = field(default_factory=tuple)
    prohibited_items: tuple[ProhibitedItem, ...] = field(default_factory=tuple)
    language_style: tuple[LanguageStyle, ...] = field(default_factory=tuple)

    def __post_init__(self):
        # 允许调用方传 list 图方便，内部一律固化成 tuple，保证真正不可变。
        # 注意：这里只做类型固化，不做内容校验/不自动raise——
        # 校验走 validate()，由 loader 在 strict=True 时显式调用并决定要不要抛异常，
        # 保留"允许先构造出一个已知有问题的对象，再检查问题在哪"的调试路径。
        for attr in ("identity_facts", "relationships", "value_boundaries",
                     "prohibited_items", "language_style"):
            object.__setattr__(self, attr, tuple(getattr(self, attr)))

    def all_groups(self) -> dict[str, tuple]:
        return {
            "identity_facts": self.identity_facts,
            "relationships": self.relationships,
            "value_boundaries": self.value_boundaries,
            "prohibited_items": self.prohibited_items,
            "language_style": self.language_style,
        }

    def all_constraint_ids(self) -> set[str]:
        return {item.constraint_id for group in self.all_groups().values() for item in group}

    def get_by_id(self, constraint_id: str):
        for group in self.all_groups().values():
            for item in group:
                if item.constraint_id == constraint_id:
                    return item
        return None

    def validate(self) -> list[str]:
        """内容级校验：
          - 重复ID / persona前缀不匹配（结构层）
          - constraint_id 与当前内容重新计算出的ID是否一致（内容篡改/半途migration检测）
        必填字段是否为空这一类"单个约束自身是否合法"的检查，已经在每个类自己的
        __post_init__ 里无条件执行（不管走.create()、loader、还是直接构造，
        都逃不掉），这里不再重复。
        """
        problems: list[str] = []
        seen: set[str] = set()
        for group_name, group in self.all_groups().items():
            for item in group:
                if not item.constraint_id:
                    problems.append(f"{group_name} 中存在空 constraint_id")
                    continue
                if item.constraint_id in seen:
                    problems.append(f"重复的 constraint_id: {item.constraint_id}")
                seen.add(item.constraint_id)
                if not item.constraint_id.startswith(f"{self.persona_id}:"):
                    problems.append(f"constraint_id 未以 persona_id 前缀开头，可能跨角色碰撞: {item.constraint_id}")

                expected = item.expected_constraint_id(self.persona_id)
                if item.constraint_id != expected:
                    problems.append(
                        f"constraint_id 与当前内容不一致（内容可能被篡改或ID未随内容更新）: "
                        f"现有={item.constraint_id!r}, 按当前内容应为={expected!r}"
                    )
        return problems

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "schema_version": self.schema_version,
            "persona_version": self.persona_version,
            "identity_facts": [x.to_dict() for x in self.identity_facts],
            "relationships": [x.to_dict() for x in self.relationships],
            "value_boundaries": [x.to_dict() for x in self.value_boundaries],
            "prohibited_items": [x.to_dict() for x in self.prohibited_items],
            "language_style": [x.to_dict() for x in self.language_style],
        }
