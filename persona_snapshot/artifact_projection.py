"""`persona_snapshot_manifest` → 可进仓库 / PR 的投影（`#10` Phase 1）。

## 白名单构造，不是「复制后删几个字段」

manifest 里同时住着可公开的版本号与计数，和 `AGENTS.md` §3 明令禁止进仓库的东西
（`persona_id` 明文、逐条 ID 列表）。删除白名单对**新增字段**是沉默的：manifest 将来
长出一个字段时，「复制后删这几个」会把它合法带出去。构造式白名单则默认不带。

## 每个冻结键都必须被分类

`ARTIFACT_SAFE_MANIFEST_KEYS ∪ ARTIFACT_EXCLUDED_REASONS = MANIFEST_KEYS_V1`，
双向精确相等，由测试钉住。少了这条，新字段既不在白名单也不在排除表时不会有任何东西
报错——而「没被分类」读起来跟「已确认可公开」一模一样。

## 具名执行者

`AGENTS.md` §3 是一条**声明**。声明没有执行者时，下游任何一个合规的白名单都可能把
嵌套正文带出去。边界因此由这一个函数承担；删掉它，产物里就会出现 persona 身份。

## 为什么保留四个来源引用

`source_private_batch_bundle_sha256` / `source_completed_decisions_sha256` /
两个 `source_*_manifest` 都是**单个** bundle 或 manifest 的聚合摘要，不是逐条哈希；
§3 允许「聚合摘要」。去掉它们，公开产物就无法回答「这份 preview 来自哪一批决策」，
而可追溯性正是发布 manifest 的存在理由。
"""

from __future__ import annotations

from typing import Mapping

from .eligibility import EXCLUDED_BY_REASON_KEYS
from .manifest import MANIFEST_KEYS_V1
from .member_index import PersonaSnapshotContractError

ARTIFACT_SAFE_MANIFEST_KEYS: tuple[str, ...] = (
    "persona_snapshot_manifest_version",
    "persona_snapshot_version",
    "persona_snapshot_release_stage",
    "persona_schema_version",
    "persona_compiler_version",
    "persona_snapshot_serialization_version",
    "persona_yaml_bytes_version",
    "canonical_member_index_version",
    "persona_snapshot_artifact_sha256",
    "source_layer1_release_manifest",
    "source_calibration_manifest",
    "source_private_batch_bundle_sha256",
    "source_completed_decisions_sha256",
    "source_annotation_complete",
    "source_decision_counts",
    "excluded_by_reason_counts",
    "included_constraint_types",
    "included_constraint_count",
    "included_source_candidate_count",
)

#: 排除项与**理由**一起登记。只列键名时，后来的人无从判断它是被裁定过还是被漏掉。
ARTIFACT_EXCLUDED_REASONS: dict[str, str] = {
    "release_scope": "含 persona_ids —— AGENTS.md §3 禁止 persona_id 明文进仓库",
    "included_personas": "persona_id 列表 —— 同时踩明文与逐条 ID 列表两条",
}

_PROVENANCE_KEYS = frozenset({"sha256", "unavailable_reason"})

_SOURCE_DECISION_COUNTS_KEYS = frozenset(
    {"human_confirmed", "rejected", "unsupported", "pending"}
)

_NESTED_KEY_SETS: dict[str, frozenset[str]] = {
    "source_layer1_release_manifest": _PROVENANCE_KEYS,
    "source_calibration_manifest": _PROVENANCE_KEYS,
    "source_decision_counts": _SOURCE_DECISION_COUNTS_KEYS,
    "excluded_by_reason_counts": frozenset(EXCLUDED_BY_REASON_KEYS),
}


def _assert_nested(value: object, *, field: str, known: frozenset[str]) -> dict:
    if not isinstance(value, Mapping):
        raise PersonaSnapshotContractError(f"{field} 必须是映射，实得 {type(value).__name__}")
    unknown = sorted(set(value) - known)
    if unknown:
        raise PersonaSnapshotContractError(
            f"{field} 出现未登记的键 {unknown}；新字段必须先在 #10 合同里确定它"
            "是否可进仓库，再决定投影行为"
        )
    return dict(value)


def project_persona_snapshot_manifest_for_artifact(
    manifest: Mapping[str, object],
) -> dict:
    """只保留白名单字段，逐项构造。未登记的键（含嵌套）一律失败关闭。"""
    actual = set(manifest)
    expected = set(MANIFEST_KEYS_V1)
    if actual != expected:
        raise PersonaSnapshotContractError(
            f"manifest 的键集合必须恰好是冻结合同；多出 {sorted(actual - expected)}，"
            f"缺少 {sorted(expected - actual)}"
        )

    projected: dict[str, object] = {}
    for key in ARTIFACT_SAFE_MANIFEST_KEYS:
        value = manifest[key]
        known = _NESTED_KEY_SETS.get(key)
        projected[key] = (
            _assert_nested(value, field=key, known=known) if known is not None else value
        )
    return projected
