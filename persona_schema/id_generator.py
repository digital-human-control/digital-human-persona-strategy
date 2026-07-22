"""
persona_schema.id_generator

确定性 constraint_id 生成规则： <persona_id>:<constraint_type>:<subtype>:<content_hash>

v0.1 严格化版，相对第一版修的三处问题：
  1. 空内容不再能生成"看起来合法"的ID —— 直接抛 ValueError。
  2. 不再哈希调用方任意拼接的自由文本，而是哈希一个结构化 payload（dict），
     经 canonical 化（NFKC归一化 + 按key排序 + 固定分隔符的JSON）后再哈希，
     同一逻辑内容不会因为调用方拼字符串的习惯不同而得到不同ID。
  3. 哈希从 SHA1 8位（32bit）升级为 SHA256 截断12位（48bit），
     长期版本化约束库不适合用太短的哈希。
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"\s+", "", text)
    return text.strip()


def _canonicalize(payload: dict[str, Any]) -> str:
    normalized: dict[str, str] = {}
    for key in sorted(payload.keys()):
        value = payload[key]
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            value = "、".join(_normalize(str(v)) for v in value)
        else:
            value = _normalize(str(value))
        if value:
            normalized[key] = value
    return json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def generate_constraint_id(
    persona_id: str,
    constraint_type: str,
    subtype: str,
    payload: dict[str, Any],
    hash_length: int = 12,
) -> str:
    """
    persona_id       角色ID，例如 "persona_023"
    constraint_type  五类之一: identity_fact / relationship / value_boundary / prohibited_item / language_style
    subtype          子类型；没有子类型的传空字符串 "" 或 "_"
    payload          决定这条约束"是什么"的结构化字段，例如
                      {"subject": "佟湘玉", "relation": "spouse", "value": "妻子是佟湘玉"}
                      —— 不要传一个调用方自己拼好的字符串，交给这个函数统一canonical化，
                      否则同一个逻辑约束会因为不同人拼字符串的习惯不同得到不同ID。
    """
    if not persona_id:
        raise ValueError("persona_id 不能为空，防止跨角色碰撞")

    canonical = _canonicalize(payload)
    if canonical == "{}":
        raise ValueError(
            f"payload 归一化后为空，无法为空内容生成ID "
            f"(persona_id={persona_id}, constraint_type={constraint_type}, subtype={subtype})"
        )

    content_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:hash_length]
    subtype_part = subtype or "_"
    return f"{persona_id}:{constraint_type}:{subtype_part}:{content_hash}"
