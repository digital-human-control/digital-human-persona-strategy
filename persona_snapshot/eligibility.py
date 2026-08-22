"""人工真值门：`#10` 冻结的编译器不变量。

```
human_confirmed  →  eligible_for_compile
rejected         →  never included
unsupported      →  never included
pending          →  never included
llm_proposed     →  never included unless later becomes human_confirmed
```

## 白名单，不是黑名单

`COMPILE_ELIGIBLE_DECISIONS` 只列**能进**的取值。写成「排除那三个」时，
`AnnotationDecision` 将来多一个成员就会默认放行——而 `#10` 的整个存在理由就是
「只有人工确认的约束能进 P」。第五行（`llm_proposed`）因此不需要一条自己的分支：
它不是 decision 的取值，构造不出来；即使伪造出来，白名单也会排除它。

## 只接受 `IngestedDecisionSnapshot`

`validate_calibration_record`（PR2 业务校验）在生产路径上只跑过一次——
`ingestion.py` 的 graft 之后。绕开这个载体直接传 records，等于绕开那次校验，
`human_confirmed` 记录的 `corrected_constraint` 就可能是 `None`。
这与 `build_annotation_state_v1()` 的入口约束是同一条，故沿用同一形状。

## 计数投影自 `coverage`，不从 `records` 重数

`SnapshotCoverage.source_decision_counts` 是 4E 的重算值，覆盖**整个批次**；
`snapshot.records` 只是本次 decision 文件覆盖到的部分。从 records 重数会得到一个
更小、但看起来同样合理的分母，且两者漂移时没有任何东西会报错。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from evaluation.characterbench.calibration.schema import AnnotationDecision

from .member_index import PersonaSnapshotContractError

if TYPE_CHECKING:  # pragma: no cover
    from evaluation.characterbench.calibration.io.decision_snapshot import (
        IngestedDecisionSnapshot,
    )
    from evaluation.characterbench.calibration.schema import CalibrationRecord

#: 能进 P 快照的 decision 取值。**白名单**——见模块 docstring。
COMPILE_ELIGIBLE_DECISIONS: frozenset[AnnotationDecision] = frozenset(
    {AnnotationDecision.HUMAN_CONFIRMED}
)

#: `persona_snapshot_manifest.excluded_by_reason_counts` 的冻结键序。
EXCLUDED_BY_REASON_KEYS: tuple[str, ...] = (
    "outside_release_scope", "rejected", "unsupported", "pending",
)

#: 按 decision 分桶的三个键，逐个取自 `coverage.source_decision_counts`。
_DECISION_BUCKETS: tuple[str, ...] = ("rejected", "unsupported", "pending")


@dataclass(frozen=True)
class ReleaseScope:
    """本轮 preview 声明纳入的范围。

    两个集合都不得为空：空 scope 会让 preview 变成一份外观合法的空快照，而
    `#10` 的失败原子性要求「宁可失败后什么都没有」。
    """

    persona_ids: frozenset[str]
    constraint_types: frozenset[str]

    def __post_init__(self) -> None:
        if not self.persona_ids:
            raise PersonaSnapshotContractError("release_scope.persona_ids 不得为空")
        if not self.constraint_types:
            raise PersonaSnapshotContractError("release_scope.constraint_types 不得为空")

    def contains(self, record: "CalibrationRecord") -> bool:
        return (
            record.persona_id in self.persona_ids
            and effective_constraint_type(record) in self.constraint_types
        )


def effective_constraint_type(record: "CalibrationRecord") -> str:
    """这条记录**实际**属于哪个 constraint type。

    取 `annotation.corrected_constraint.constraint_type`，不取
    `rule_output.constraint_type_candidate`——后者是规则的猜测，前者才是人工真值。
    对 `human_confirmed` 记录，`corrected_constraint` 由 PR2 业务校验保证必填。
    """
    corrected = record.annotation.corrected_constraint
    if corrected is None:
        raise PersonaSnapshotContractError(
            f"{record.mapping_candidate_id} 是 human_confirmed 却没有 corrected_constraint；"
            "这条记录没有经过 ingestion 的业务校验"
        )
    return corrected.constraint_type


def _assert_snapshot(snapshot: object) -> "IngestedDecisionSnapshot":
    from evaluation.characterbench.calibration.io.decision_snapshot import (
        IngestedDecisionSnapshot,
    )

    if type(snapshot) is not IngestedDecisionSnapshot:
        raise PersonaSnapshotContractError(
            "必须收 IngestedDecisionSnapshot，实得 "
            f"{type(snapshot).__name__}；绕开这个载体等于绕开 ingestion 的业务校验"
        )
    return snapshot


def select_compilable_records(
    snapshot: "IngestedDecisionSnapshot", *, release_scope: ReleaseScope,
) -> tuple["CalibrationRecord", ...]:
    """本轮 scope 内、已人工确认的记录，按 `mapping_candidate_id` 确定排序。"""
    snapshot = _assert_snapshot(snapshot)
    selected = [
        record
        for record in snapshot.records
        if record.annotation.decision in COMPILE_ELIGIBLE_DECISIONS
        and release_scope.contains(record)
    ]
    selected.sort(key=lambda record: record.mapping_candidate_id)
    return tuple(selected)


def excluded_by_reason_counts(
    snapshot: "IngestedDecisionSnapshot", *, release_scope: ReleaseScope,
) -> dict[str, int]:
    """为什么没有进入本快照。键序冻结。

    三个 decision 桶投影自 `coverage`；`outside_release_scope` 只统计**已人工确认
    但落在 scope 之外**的记录——否则一条被 reject 且出界的候选会被计两次，
    `included + sum(excluded)` 随之不再等于全集。
    """
    snapshot = _assert_snapshot(snapshot)
    counts = snapshot.coverage.source_decision_counts
    missing = [key for key in _DECISION_BUCKETS if key not in counts]
    if missing:
        raise PersonaSnapshotContractError(
            f"coverage.source_decision_counts 缺少冻结键：{missing}"
        )
    outside = sum(
        1
        for record in snapshot.records
        if record.annotation.decision in COMPILE_ELIGIBLE_DECISIONS
        and not release_scope.contains(record)
    )
    projected = {"outside_release_scope": outside}
    projected.update({key: counts[key] for key in _DECISION_BUCKETS})
    return {key: projected[key] for key in EXCLUDED_BY_REASON_KEYS}
