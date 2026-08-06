"""
persona_schema — 人设约束库的共享契约层（shared contract package），persona_schema_v0.1。

这个包只做一件事：定义"一个角色的人设由什么构成"、如何生成稳定ID、如何做
基本的内容校验。它不包含任何检测逻辑、不包含任何策略选择逻辑——那些分别
属于 persona_consistency/ 和 dialogue_strategy/，各自只 import 这个包，
互不 import 对方。

推荐的运行时依赖方式（组合根模式，由 pipeline.py 承担）：

    from persona_schema.loader import load_persona

    persona = load_persona(persona_path)          # 只加载一次
    strategy_manager = DialogueStrategyManager(persona_constraints=persona)
    consistency_checker = PersonaConsistencyChecker(persona_constraints=persona)

不要让 persona_consistency 和 dialogue_strategy 各自调用 load_persona()——
两次独立加载可能读到不同版本，而且两个模块本不需要知道人设数据存在文件里。

对应 GitHub Issue 3 / B1。两层结构：
  - identity_facts / relationships  ：必须可直接支撑 A3 映射
  - value_boundaries                ：基础结构，本周期支持少量观点数据
  - prohibited_items / language_style：扩展结构，模型形状已定，
    完整判定逻辑留到后续周期
"""

from .models import (
    SCHEMA_VERSION,
    IdentityFact,
    IdentitySubtype,
    LanguageStyle,
    PersonaConstraints,
    ProhibitedItem,
    ProhibitedSeverity,
    RelationStatus,
    RelationType,
    Relationship,
    ValueBoundary,
    ValueBoundaryStrength,
)
from .id_generator import generate_constraint_id
from .loader import (
    PERSONA_YAML_BYTES_VERSION,
    PersonaSchemaValidationError,
    PersonaSerializationError,
    load_persona,
    save_persona,
    serialize_persona_yaml_v1,
)

__all__ = [
    "SCHEMA_VERSION",
    "PersonaConstraints",
    "IdentityFact",
    "IdentitySubtype",
    "Relationship",
    "RelationType",
    "RelationStatus",
    "ValueBoundary",
    "ValueBoundaryStrength",
    "ProhibitedItem",
    "ProhibitedSeverity",
    "LanguageStyle",
    "generate_constraint_id",
    "load_persona",
    "save_persona",
    "PersonaSchemaValidationError",
    "PersonaSerializationError",
    "PERSONA_YAML_BYTES_VERSION",
    "serialize_persona_yaml_v1",
]
