"""`persona_snapshot_manifest` preview payload（`#10` Phase 1）。

## 三类字段

```
A  #10 自己拥有         版本常量、产物摘要、覆盖范围与计数
B  投影自上游 authority  persona_schema_version / source_* / decision counts
C  当前没有生产者        source_layer1_release_manifest / source_calibration_manifest
```

B 类**一律投影，不重算**。`#10` 正文自己写过「来源链靠引用追溯，不建第二份事实源」；
`source_decision_counts` 与 `source_annotation_complete` 的权威在 `coverage`，本模块
只搬运。

C 类既不伪造占位 SHA，也不把键删掉——删掉会让「没有声称过来源」与「来源不可用」不可
区分。取而代之是一个二选一恰好成立的对象，并且带 `unavailable_reason` 的 manifest
只允许是 `preview`：`#10` 对 rc1 的要求是「全部来源 manifest 可追溯」，对 preview 没有
这一条。两个发布级别的差别因此成为一条可执行的性质。

## 版本是两根轴

目录形状下产物字节由两件事共同决定：`persona_yaml_bytes_v1`（每个成员文件，`#41`）与
`canonical_member_index_v1`（成员清单的聚合，`#10`）。只记其中一个时，另一个升版本会
静默改变 `persona_snapshot_artifact_sha256` 而 manifest 上的版本号纹丝不动。三个都记，
且复合版本不得是任一子版本的别名。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping, Optional

from evaluation.characterbench.calibration.io.annotation_state import (
    derive_annotation_completion,
    project_source_decision_counts,
)
from persona_schema.loader import PERSONA_YAML_BYTES_VERSION
from persona_schema.models import SCHEMA_VERSION

from .eligibility import EXCLUDED_BY_REASON_KEYS, ReleaseScope
from .member_index import (
    CANONICAL_MEMBER_INDEX_VERSION,
    PersonaSnapshotContractError,
    persona_snapshot_artifact_sha256,
)

if TYPE_CHECKING:  # pragma: no cover
    from evaluation.characterbench.calibration.io.decision_snapshot import (
        IngestedDecisionSnapshot,
    )

PERSONA_SNAPSHOT_MANIFEST_VERSION = "persona_snapshot_manifest_v1"

#: `#10` 自己的复合序列化版本。**不是**任一子版本的别名——见模块 docstring。
PERSONA_SNAPSHOT_SERIALIZATION_VERSION = "persona_snapshot_bytes_v1"

PERSONA_COMPILER_VERSION = "persona_compiler_v0.1.0"

PERSONA_SNAPSHOT_RELEASE_STAGES: tuple[str, ...] = ("preview", "rc1", "v1.0")

#: 一期只有一个取值。加第二个必须是一次显式的合同变更。
PROVENANCE_UNAVAILABLE_REASONS: tuple[str, ...] = ("PRODUCER_NOT_IMPLEMENTED",)

_PROVENANCE_KEYS = frozenset({"sha256", "unavailable_reason"})

_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")

MANIFEST_KEYS_V1: tuple[str, ...] = (
    # 自身身份
    "persona_snapshot_manifest_version",
    "persona_snapshot_version",
    "persona_snapshot_release_stage",
    "persona_schema_version",
    "persona_compiler_version",
    # 序列化身份（两根轴 + 复合版本）
    "persona_snapshot_serialization_version",
    "persona_yaml_bytes_version",
    "canonical_member_index_version",
    "persona_snapshot_artifact_sha256",
    # 上游来源链（引用，不复制）
    "source_layer1_release_manifest",
    "source_calibration_manifest",
    "source_private_batch_bundle_sha256",
    "source_completed_decisions_sha256",
    # 覆盖范围与决策统计
    "source_annotation_complete",
    "source_decision_counts",
    "excluded_by_reason_counts",
    "release_scope",
    "included_personas",
    "included_constraint_types",
    "included_constraint_count",
    "included_source_candidate_count",
)


@dataclass(frozen=True)
class CompiledSnapshot:
    """编译结果里 manifest 需要的部分。计数由编译器给出，不由 manifest 推断。

    `included_constraint_count` 与 `included_source_candidate_count` 分开记：即使当前
    通常一候选对应一约束，也不得把这个关系写成永久假设（`#10` 正文第 2 条口径）。
    """

    members: tuple[Mapping[str, str], ...]
    included_personas: tuple[str, ...]
    included_constraint_types: tuple[str, ...]
    included_constraint_count: int
    included_source_candidate_count: int

    def __post_init__(self) -> None:
        if not self.members:
            raise PersonaSnapshotContractError(
                "空快照不得发布：它同样能算出一个外观合法的 manifest"
            )
        if len(self.members) != len(set(self.included_personas)):
            raise PersonaSnapshotContractError(
                f"成员数 {len(self.members)} 与 persona 数 "
                f"{len(set(self.included_personas))} 不一致：目录形状下每个 persona "
                "恰好一个 YAML 成员"
            )
        for name, value in (
            ("included_constraint_count", self.included_constraint_count),
            ("included_source_candidate_count", self.included_source_candidate_count),
        ):
            if not isinstance(value, int) or value <= 0:
                raise PersonaSnapshotContractError(f"{name} 必须是正整数，实得 {value!r}")
        if not self.included_constraint_types:
            raise PersonaSnapshotContractError("included_constraint_types 不得为空")


def unavailable_provenance(reason: str) -> dict[str, Optional[str]]:
    """构造「来源当前不存在，已登记」的引用对象。"""
    if reason not in PROVENANCE_UNAVAILABLE_REASONS:
        raise PersonaSnapshotContractError(
            f"unavailable_reason 必须属于 {list(PROVENANCE_UNAVAILABLE_REASONS)}，"
            f"实得 {reason!r}"
        )
    return {"sha256": None, "unavailable_reason": reason}


def _assert_provenance(value: object, *, field: str) -> dict[str, Optional[str]]:
    if not isinstance(value, Mapping) or set(value) != _PROVENANCE_KEYS:
        raise PersonaSnapshotContractError(
            f"{field} 的键集合必须恰好是 {sorted(_PROVENANCE_KEYS)}，实得 {value!r}"
        )
    sha256 = value["sha256"]
    reason = value["unavailable_reason"]
    if (sha256 is None) == (reason is None):
        raise PersonaSnapshotContractError(
            f"{field} 必须二选一恰好成立：给出 sha256，或登记 unavailable_reason。"
            "两者同时给出意味着这份 manifest 既声称可追溯又声称不可用；两者同时为空"
            "则让「没有声称过来源」与「来源不可用」不可区分"
        )
    if sha256 is not None and not _SHA256_RE.fullmatch(str(sha256)):
        raise PersonaSnapshotContractError(f"{field}.sha256 必须是 64 位小写十六进制")
    if reason is not None and reason not in PROVENANCE_UNAVAILABLE_REASONS:
        raise PersonaSnapshotContractError(
            f"{field}.unavailable_reason 必须属于 {list(PROVENANCE_UNAVAILABLE_REASONS)}"
        )
    return {"sha256": sha256, "unavailable_reason": reason}


def build_persona_snapshot_manifest_v1(
    snapshot: "IngestedDecisionSnapshot",
    *,
    release_scope: ReleaseScope,
    compiled: CompiledSnapshot,
    persona_snapshot_version: str,
    excluded_by_reason_counts: Mapping[str, int],
    source_layer1_release_manifest: Mapping[str, object],
    source_calibration_manifest: Mapping[str, object],
    release_stage: str = "preview",
    where: str = "persona_snapshot_manifest",
) -> dict:
    """组装 preview manifest。缺 mandatory provenance 直接拒绝，不降级成 Optional。"""
    from evaluation.characterbench.calibration.io.decision_snapshot import (
        IngestedDecisionSnapshot,
    )

    if type(snapshot) is not IngestedDecisionSnapshot:
        raise PersonaSnapshotContractError(
            f"{where} 必须收 IngestedDecisionSnapshot，实得 {type(snapshot).__name__}"
        )
    if type(compiled) is not CompiledSnapshot:
        raise PersonaSnapshotContractError(
            f"{where} 必须收 CompiledSnapshot，实得 {type(compiled).__name__}"
        )
    if snapshot.decision_artifact_sha256 is None:
        raise PersonaSnapshotContractError(
            f"{where} 的 snapshot 不带 decision artifact 的字节身份："
            "未经字节级摄入的路径不得产出公开冻结产物"
        )
    if release_stage not in PERSONA_SNAPSHOT_RELEASE_STAGES:
        raise PersonaSnapshotContractError(
            f"release_stage 必须属于 {list(PERSONA_SNAPSHOT_RELEASE_STAGES)}，"
            f"实得 {release_stage!r}"
        )
    if not isinstance(persona_snapshot_version, str) or not persona_snapshot_version:
        raise PersonaSnapshotContractError("persona_snapshot_version 必须是非空字符串")

    layer1 = _assert_provenance(
        source_layer1_release_manifest, field="source_layer1_release_manifest",
    )
    calibration = _assert_provenance(
        source_calibration_manifest, field="source_calibration_manifest",
    )
    unresolved = [
        field
        for field, value in (
            ("source_layer1_release_manifest", layer1),
            ("source_calibration_manifest", calibration),
        )
        if value["unavailable_reason"] is not None
    ]
    if unresolved and release_stage != "preview":
        raise PersonaSnapshotContractError(
            f"{release_stage} 要求全部来源 manifest 可追溯，但 {unresolved} 仍登记为"
            "不可用；只有 preview 允许带未解决的来源引用"
        )

    if tuple(excluded_by_reason_counts) != EXCLUDED_BY_REASON_KEYS:
        raise PersonaSnapshotContractError(
            f"excluded_by_reason_counts 的键序必须是 {list(EXCLUDED_BY_REASON_KEYS)}，"
            f"实得 {list(excluded_by_reason_counts)}"
        )

    manifest = {
        "persona_snapshot_manifest_version": PERSONA_SNAPSHOT_MANIFEST_VERSION,
        "persona_snapshot_version": persona_snapshot_version,
        "persona_snapshot_release_stage": release_stage,
        "persona_schema_version": SCHEMA_VERSION,
        "persona_compiler_version": PERSONA_COMPILER_VERSION,
        "persona_snapshot_serialization_version": PERSONA_SNAPSHOT_SERIALIZATION_VERSION,
        "persona_yaml_bytes_version": PERSONA_YAML_BYTES_VERSION,
        "canonical_member_index_version": CANONICAL_MEMBER_INDEX_VERSION,
        "persona_snapshot_artifact_sha256": persona_snapshot_artifact_sha256(
            compiled.members
        ),
        "source_layer1_release_manifest": layer1,
        "source_calibration_manifest": calibration,
        "source_private_batch_bundle_sha256": snapshot.private_batch_bundle_sha256,
        "source_completed_decisions_sha256": snapshot.decision_artifact_sha256,
        "source_annotation_complete": derive_annotation_completion(
            snapshot.coverage, where=where,
        ),
        "source_decision_counts": project_source_decision_counts(
            snapshot.coverage, where=where,
        ),
        "excluded_by_reason_counts": dict(excluded_by_reason_counts),
        "release_scope": {
            "persona_ids": sorted(release_scope.persona_ids),
            "constraint_types": sorted(release_scope.constraint_types),
        },
        "included_personas": sorted(set(compiled.included_personas)),
        "included_constraint_types": sorted(set(compiled.included_constraint_types)),
        "included_constraint_count": compiled.included_constraint_count,
        "included_source_candidate_count": compiled.included_source_candidate_count,
    }
    if tuple(manifest) != MANIFEST_KEYS_V1:
        raise PersonaSnapshotContractError(f"{where} 的顶层键序不符合冻结合同")
    return manifest
