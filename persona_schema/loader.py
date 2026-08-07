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


#: persona YAML 的字节合同版本。**与 `SCHEMA_VERSION` 是两个正交的轴**：
#: schema 版本描述字段含义，字节合同版本描述同一份内容如何落成确定的字节。
#: 字段没变而字节规则变了，该升的是这个；反之该升 `SCHEMA_VERSION`。
PERSONA_YAML_BYTES_VERSION = "persona_yaml_bytes_v1"

#: 仓库里现在有**三份**字节合同，尾随换行规则**不一致**，这是刻意的，不是疏漏：
#:
#:   characterbench_pipeline_json_bytes_v1   无尾随 LF
#:   calibration_artifact_json_bytes_v1      恰好一个尾随 LF
#:   persona_yaml_bytes_v1                   恰好一个尾随 LF   ← 本文件
#:
#: 前者那条「不加尾随 LF」是由既有身份锚 `input_sha256` 倒推出来的，persona YAML
#: 没有对应锚点，不能照抄。这里选「恰好一个尾随 LF」的理由是实测：`yaml.dump()`
#: 本来就以单个 LF 结尾，冻结这条规则**不改变仓库内既有示例的 SHA-256**
#: （`8b87d7e5…`，1959 字节）——冻结现状比创造一次无谓的字节迁移好。
_TRAILING_NEWLINE_POLICY = "exactly_one_lf"

_BOM = b"\xef\xbb\xbf"


class PersonaSchemaValidationError(Exception):
    """persona 文件本身不合法：字段缺失、constraint_type 与所在数组不一致、
    schema_version 不匹配，或 PersonaConstraints.validate() 发现内容级问题
    （重复ID/前缀不匹配/constraint_id与内容不一致）。
    """


class PersonaSerializationError(Exception):
    """落盘字节不满足 `persona_yaml_bytes_v1`。

    **只抛不改。** 这里刻意不做「发现 CR 就替换成 LF」这类规范化：实测
    PyYAML 6.0.3 从不吐裸 CR 字节（值里的 `\\r` 被转义成双引号标量里的 `\\r`
    两个字符，且 round-trip 相等），所以出现裸 CR 只可能意味着 PyYAML 行为变了
    或 writer 被改坏。那两种情况都必须让人看见，而不是被静默改写掉——静默改写
    还会在「值本身就含 CR」时损坏数据。
    """


def serialize_persona_yaml_v1(persona: PersonaConstraints) -> bytes:
    """把 persona 序列化成 `persona_yaml_bytes_v1` 规定的确定字节。

    ## 合同

    | 项 | 规则 |
    | --- | --- |
    | 编码 | UTF-8，**无 BOM** |
    | 行尾 | **只有 LF**，任何位置不得出现 CR |
    | 文件结尾 | **恰好一个 LF** |
    | 字段顺序 | `PersonaConstraints.to_dict()` 的顺序，`sort_keys=False` |
    | 非 ASCII | `allow_unicode=True`，中文直接落字面量，不转 `\\uXXXX` |
    | PyYAML | 由 `constraints/serialization-py313.txt` 钉死 `6.0.3` |

    ## 为什么必须二进制写

    旧实现是 `path.open("w", encoding="utf-8")` + `yaml.dump(..., f)`。实测：
    同一个 persona 在 Windows 上落盘 **2008 字节**，在 LF 基准下是 **1959 字节**，
    差值 49 恰好等于文件里的 LF 总数——文本模式把每个 `\\n` 翻成 `\\r\\n`。
    两个平台落盘 SHA-256 完全不同，而内容一模一样。

    因此身份必须以**字节**为准：先拿到规范字符串，编码成 UTF-8，二进制写。
    平台的换行策略从此不参与结果。
    """
    text = yaml.dump(persona.to_dict(), allow_unicode=True, sort_keys=False)
    data = text.encode("utf-8")

    if data.startswith(_BOM):
        raise PersonaSerializationError(
            f"{PERSONA_YAML_BYTES_VERSION} 禁止 BOM，实际以 BOM 开头。")
    if b"\r" in data:
        raise PersonaSerializationError(
            f"{PERSONA_YAML_BYTES_VERSION} 只允许 LF，产出中出现 "
            f"{data.count(chr(13).encode())} 个 CR 字节。实测 PyYAML 6.0.3 从不吐裸 CR，"
            f"出现即意味着 emitter 行为改变或 writer 被改坏——不静默替换，请人工确认。")
    if not data.endswith(b"\n") or data.endswith(b"\n\n"):
        raise PersonaSerializationError(
            f"{PERSONA_YAML_BYTES_VERSION} 要求恰好一个尾随 LF，实际尾部字节为 "
            f"{data[-3:]!r}。")
    return data


def save_persona(persona: PersonaConstraints, directory: Path) -> Path:
    """按 `persona_yaml_bytes_v1` 落盘。**二进制写，不走文本模式。**

    这是 persona YAML 的 canonical writer 入口：`run_layer1.py` 的
    `personas_preview/` 与将来 `#10` 的 Persona Snapshot 都应经由它，
    而不是各自调 `yaml.dump`。
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{persona.persona_id}.yaml"
    with path.open("wb") as f:
        f.write(serialize_persona_yaml_v1(persona))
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
