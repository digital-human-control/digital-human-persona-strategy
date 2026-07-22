"""
persona_schema.loader

读写单个角色的持久化实例文件（personas/<persona_id>.yaml）。
只做 IO + 结构转换 + 反序列化时的完整性校验，不做业务判断
——业务判断是 checker.py / manager.py 的事。

严格化要点：
  - 每条记录的 constraint_type 字段必须与它所在的数组一致，不一致直接抛
    PersonaSchemaValidationError，不静默纠正。
  - schema_version 必须与当前包实现的 SCHEMA_VERSION 完全一致；本包只实现了
    v0.1，不应该悄悄接受声称是未来版本或不同版本的文件。真正需要兼容旧版时，
    应该另外做一层显式的 migration（v0.1 YAML → migration → 当前schema对象），
    不要让 loader 自己猜。
  - load_persona() 默认 strict=True：加载后自动跑 PersonaConstraints.validate()
    （含 constraint_id 与当前内容是否一致的核对），有问题直接抛异常。只有明确
    传 strict=False 才允许带着已知问题继续用（仅供离线调试工具使用）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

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

_GROUP_EXPECTED_TYPE = {
    "identity_facts": "identity_fact",
    "relationships": "relationship",
    "value_boundaries": "value_boundary",
    "prohibited_items": "prohibited_item",
    "language_style": "language_style",
}


class PersonaSchemaValidationError(Exception):
    """persona 文件本身不合法：字段缺失、constraint_type 与所在数组不一致、
    schema_version 不匹配，或 PersonaConstraints.validate() 发现内容级问题
    （重复ID/前缀不匹配/constraint_id与内容不一致）。
    """


def save_persona(persona: PersonaConstraints, directory: Path) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{persona.persona_id}.yaml"
    with path.open("w", encoding="utf-8") as f:
        yaml.dump(persona.to_dict(), f, allow_unicode=True, sort_keys=False)
    return path


def _check_constraint_type(group_name: str, entry: dict[str, Any]) -> None:
    expected = _GROUP_EXPECTED_TYPE[group_name]
    actual = entry.get("constraint_type")
    if actual is not None and actual != expected:
        raise PersonaSchemaValidationError(
            f"{group_name} 数组中的记录 constraint_id={entry.get('constraint_id')!r} "
            f"标注 constraint_type={actual!r}，但按所在数组应为 {expected!r}——"
            f"文件已损坏或被手工改错，拒绝静默纠正。"
        )


def load_persona(path: Path, strict: bool = True) -> PersonaConstraints:
    """strict=True（默认）：加载后立即跑内容校验，有问题直接抛异常，不允许
    带着已知问题的数据流入 persona_consistency / dialogue_strategy。
    strict=False 仅供离线调试工具使用，正式 pipeline 不应该传这个参数。
    """
    path = Path(path)
    with path.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f)

    file_schema_version = raw.get("schema_version")
    if file_schema_version != SCHEMA_VERSION:
        raise PersonaSchemaValidationError(
            f"{path} 的 schema_version={file_schema_version!r}，但本包只实现了 "
            f"{SCHEMA_VERSION!r}。不同版本的schema字段含义可能不同，拒绝静默按当前"
            f"版本解释——如果确实需要兼容旧版本，请先做显式的 migration。"
        )

    for group_name in _GROUP_EXPECTED_TYPE:
        for entry in raw.get(group_name, []):
            _check_constraint_type(group_name, entry)

    persona = PersonaConstraints(
        persona_id=raw["persona_id"],
        schema_version=raw.get("schema_version", SCHEMA_VERSION),
        persona_version=raw.get("persona_version", "1.0.0"),
        identity_facts=[
            IdentityFact(
                constraint_id=x["constraint_id"],
                subtype=IdentitySubtype(x["subtype"]),
                value=x["value"],
                source_domain=x.get("source_domain"),
            )
            for x in raw.get("identity_facts", [])
        ],
        relationships=[
            Relationship(
                constraint_id=x["constraint_id"],
                subject=x["subject"],
                relation=RelationType(x["relation"]),
                value=x["value"],
                status=RelationStatus(x.get("status", "current")),
                source_relation=x.get("source_relation"),
            )
            for x in raw.get("relationships", [])
        ],
        value_boundaries=[
            ValueBoundary(
                constraint_id=x["constraint_id"],
                topic=x["topic"],
                preferred_position=x["preferred_position"],
                strength=ValueBoundaryStrength(x.get("strength", "soft")),
                exceptions=x.get("exceptions", []),
            )
            for x in raw.get("value_boundaries", [])
        ],
        prohibited_items=[
            ProhibitedItem(
                constraint_id=x["constraint_id"],
                scenario=x["scenario"],
                prohibited_behavior=x["prohibited_behavior"],
                fallback_action=x["fallback_action"],
                trigger_patterns=x.get("trigger_patterns", []),
                severity=ProhibitedSeverity(x.get("severity", "hard")),
            )
            for x in raw.get("prohibited_items", [])
        ],
        language_style=[
            LanguageStyle(
                constraint_id=x["constraint_id"],
                formality=x.get("formality"),
                sentence_length=x.get("sentence_length"),
                empathy_level=x.get("empathy_level"),
                preferred_phrases=x.get("preferred_phrases", []),
                avoided_phrases=x.get("avoided_phrases", []),
            )
            for x in raw.get("language_style", [])
        ],
    )

    if strict:
        problems = persona.validate()
        if problems:
            raise PersonaSchemaValidationError(
                f"{path} 未通过内容校验，共 {len(problems)} 个问题:\n" + "\n".join(f"  - {p}" for p in problems)
            )
    return persona
