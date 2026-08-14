"""completed snapshot 的语义组合入口（`#24` PR4 §5，RED-4F）。

## 命名刻意区分两个入口

    ingest_completed_decision_snapshot   已拿到 JSON payload + 已读取私有批次后的语义摄入
    ingest_completed_decision_artifact   从原始 artifact bytes 开始的完整摄入（4G，未建）

本档能声称的是：**给定已读取的目标私有批次与 completed-decision payload，存在唯一生产
语义入口**，完成 schema → terminal → authority lookup → ownership → annotation graft →
业务校验 → coverage 重算 → artifact 声明一致性验证。

**不能**声称 `completed_decisions` artifact 已完成端到端可信摄入——还缺原始 decision
bytes、4A 的 raw-byte bundle identity、4B 的 batch reader。名字里的 `snapshot`
就是为了让这个区别在调用点可见。

## 输入是 parsed batches，不是已建好的 index

让调用方传 index，「4C 是否真的走过」就重新变成调用方的责任，单一入口欠账没有减少。
入口自己建索引，4C 的接线才真正被本档承担。

## 只调用既有 authority，不重复已在下游发生的判断

逻辑顺序是：

    payload → RED-1 顶层 schema → RED-2 entry wire → RED-3 terminal gate
            → 4C authority index → 4D-1 ownership → 4D-2 graft + 业务校验
            → 4E 唯一性 → coverage 重算 → counts 交叉核对 → 声明比对

其中 RED-2 / RED-3 / 4D-1 / 4E 唯一性已在 `ingest_completed_decisions()` 内部发生，
本模块**不重复调用**——那张顺序表描述的是 authority 关系，不是调用清单。

## `calibration_batch_version` 的比对在这里

RED-1 刻意不与常量比对该字段：「目标批次由摄入层与**批次**比对」（design §6.5:760）。
本档是第一个同时握有 artifact 与 parsed batches 的位置，那笔显式推迟到期。

## 声明值的 authority 关系

    artifact 声明 ──验证过的声明──┐
                                  ├─ equality gate
    batch / decision 事实 ─重算──┘

三条都不行：忽略声明只返回派生值；用声明值驱动派生；从未经顶层校验的裸 dict 再读一次。

## 一条不做

`private_batch_bundle_sha256` **不做密码学验证**：本档手里没有 raw batch bytes，
没有能力证明它对应所供批次字节，只保留形状已验证的声明。真正的绑定由 4G 接 4A。
顺手在这里"验证"，只能验证成一个假的东西。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..schema import CalibrationRecord
from .batch_reader import PrivateBatchRead
from .candidate_authority import build_candidate_authority_index
from .decision_artifact import assert_decision_artifact_top_level_schema_v1
from .decision_coverage import (
    SnapshotCoverage,
    assert_declared_coverage_matches,
    assert_snapshot_counts_consistent,
    derive_snapshot_coverage,
)
from .ingestion import IngestionConsistencyError, ingest_completed_decisions


@dataclass(frozen=True)
class IngestedDecisionSnapshot:
    """一次 snapshot 摄入的完整结果。

    四个 metadata 字段**投影自已验证的 payload**，不是从模块常量恢复的——后续
    `preview.N` / `final` 要把它们投影进 `source_decision_artifact`，那时若改用常量，
    产物就不再能证明它描述的是哪一份输入文件。

    `coverage` 直接嵌 4E 的结果对象，不手抄任何统计字段：同一个生产事实存两份时，
    调用方要回答「该信哪一个」，而两者漂移没有任何东西会报错。
    """

    decision_schema_version: str
    calibration_batch_version: str
    private_batch_bundle_sha256: str
    batch_bundle_digest_version: str
    records: tuple[CalibrationRecord, ...]
    coverage: SnapshotCoverage


def _assert_batches_target_the_declared_version(
    private_batches: tuple[PrivateBatchRead, ...], declared: str, *, where: str,
) -> None:
    """每个私有批次的 `calibration_batch_version` 必须等于 artifact 声明的那个。

    两两之间的一致性由此顺带成立：都等于同一个声明值。少了这条，一份声明其他批次版本
    的 decision 文件可以摄入当前批次——而 candidate ID 恰好都能查到时不会有任何症状。
    """
    for position, parsed in enumerate(private_batches):
        if type(parsed) is not PrivateBatchRead:
            raise IngestionConsistencyError(
                f"{where}.private_batches[{position}] 必须是已解析的私有批次，"
                f"实得 {type(parsed).__name__}"
            )
        if parsed.calibration_batch_version != declared:
            raise IngestionConsistencyError(
                f"{where}.private_batches[{position}] 的 calibration_batch_version 与"
                " completed_decisions.json 声明的目标批次版本不一致；"
                "decision 文件只能摄入它自己声明的那个批次版本"
            )


def ingest_completed_decision_snapshot(
    payload: object,
    *,
    private_batches: tuple[PrivateBatchRead, ...],
    where: str,
) -> IngestedDecisionSnapshot:
    """payload + 已读取的私有批次 → 已验证的 snapshot 摄入结果。

    不接受 raw bytes、路径、manifest 或上一份 snapshot——前三者属 4G，
    最后一个属 `LIMITATION-PR4-SNAPSHOT-MONOTONICITY`（schema 无 chain authority）。
    """
    assert_decision_artifact_top_level_schema_v1(payload)
    # 到这里 payload 的八个键与各自形状已被验证，下面的取值都是"验证过的声明"。

    _assert_batches_target_the_declared_version(
        private_batches, payload["calibration_batch_version"], where=where,
    )

    index = build_candidate_authority_index(*private_batches)
    records = ingest_completed_decisions(payload["decisions"], index, where=where)

    coverage = derive_snapshot_coverage(
        covered_ids=frozenset(record.mapping_candidate_id for record in records),
        batch_candidate_ids=frozenset(index),
        terminal_decisions=tuple(record.annotation.decision for record in records),
    )
    assert_snapshot_counts_consistent(coverage, where=where)
    assert_declared_coverage_matches(payload, coverage, where=where)

    return IngestedDecisionSnapshot(
        decision_schema_version=payload["decision_schema_version"],
        calibration_batch_version=payload["calibration_batch_version"],
        private_batch_bundle_sha256=payload["private_batch_bundle_sha256"],
        batch_bundle_digest_version=payload["batch_bundle_digest_version"],
        records=records,
        coverage=coverage,
    )
