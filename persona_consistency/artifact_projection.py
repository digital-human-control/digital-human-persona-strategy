"""Persona payload 的产物投影（`#15` Phase 1）。

**authority 范围仅限 Persona 自己的 payload。** 签名刻意是 payload → payload 而不是
signal → signal：`trace` / `candidate_binding` / `signal_id` 等属于共享 `RuntimeSignal`
外壳，它们能否落盘外发由公共合同决定，不归 `#15`。收整个 signal 就等于本模块替公共合同
宣布那些字段安全——benchmark 路径上尤其危险，`candidate_binding` 本身就带逐候选 ID 与
`reply_text_sha256`。用类型边界表达比用一句免责声明可靠：收 payload 就没有越权的机会。

删除**只在这里发生**。持有方各自裁剪就是第二个删除 authority，而两个 authority 漂移时
漏掉的那条正好会是出事的那条。
"""
from __future__ import annotations

from persona_consistency.models import PersonaSignalContractError

# runtime-only：撞 `AGENTS.md` §3（明文 persona_id / 逐条 ID 列表），不得进入任何产物。
_PAYLOAD_DROP = frozenset({"constraint_ids"})
_SNAPSHOT_REF_DROP = frozenset({"persona_id"})

# 已知键集合。**不是**「除了要删的都放行」——payload 将来长出新字段时，
# 那种写法会把新字段合法带出去，而它完全符合白名单。
_PAYLOAD_KEYS = frozenset(
    {
        "finding_codes",
        "constraint_ids",
        "persona_snapshot_ref",
        "evaluated_constraint_types",
    }
)
_SNAPSHOT_REF_KEYS = frozenset(
    {"persona_id", "schema_version", "release_stage", "snapshot_manifest_sha256"}
)


def _reject_unknown(actual: dict, known: frozenset, where: str) -> None:
    unknown = sorted(set(actual) - known)
    if unknown:
        raise PersonaSignalContractError(
            f"{where} 出现未登记的键 {unknown}；"
            "新字段必须先在 #15 合同里确定它是否 runtime-only，再决定投影行为"
        )


def project_persona_signal_payload_for_artifact(payload: dict) -> dict:
    """返回可进入产物、日志、PR 正文与 benchmark 导出的 Persona payload。"""
    _reject_unknown(payload, _PAYLOAD_KEYS, "persona payload")

    ref = payload.get("persona_snapshot_ref")
    if ref is not None:
        _reject_unknown(ref, _SNAPSHOT_REF_KEYS, "persona_snapshot_ref")

    projected = {k: v for k, v in payload.items() if k not in _PAYLOAD_DROP}
    if ref is not None:
        projected["persona_snapshot_ref"] = {
            k: v for k, v in ref.items() if k not in _SNAPSHOT_REF_DROP
        }
    return projected
