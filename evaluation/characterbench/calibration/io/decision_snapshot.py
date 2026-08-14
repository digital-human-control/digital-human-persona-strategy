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

import hashlib
import json
from dataclasses import dataclass
from typing import Optional

from ..schema import CalibrationRecord
from ...wire_decode import WireDecodeError
from .batch_reader import (
    PrivateBatchRead,
    read_private_calibration_batch,
    verify_bundle_binding_v1,
)
from .candidate_authority import build_candidate_authority_index
from .decision_artifact import assert_decision_artifact_top_level_schema_v1
from .decision_coverage import (
    SnapshotCoverage,
    assert_declared_coverage_matches,
    assert_snapshot_counts_consistent,
    derive_snapshot_coverage,
)
from .ingestion import IngestionConsistencyError, ingest_completed_decisions


class DecisionArtifactError(ValueError):
    """decision artifact 的**字节边界**失败：不是合法 UTF-8，或不是合法 JSON。

    与顶层 schema 失败分开成两类，attribution 才是机械的：前者是「这份字节根本不是一份
    decision artifact」，后者是「是一份 artifact，但结构不符合冻结 schema」。
    混成一类时，`test_the_byte_boundary_is_not_a_second_schema_authority` 无从判定。
    """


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

    #: 本 snapshot 来自哪一份 decision artifact 的**字节身份**。
    #:
    #: 只有 4G 手里有 `decision_bytes`，因此只有它能重算；4F 这条入口从已解析的 payload
    #: 开始，结构上拿不到，只能是 `None`。annotation state 产物的
    #: `source_decision_artifact.sha256` 必须投影它——于是「未经字节级摄入的路径不得
    #: 产出公开冻结产物」成为一条可执行的性质，而不是一句约定。
    decision_artifact_sha256: Optional[str]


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
    decision_artifact_sha256: Optional[str] = None,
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
        decision_artifact_sha256=decision_artifact_sha256,
    )


def _load_decision_payload_bytes(decision_bytes: bytes, *, where: str) -> object:
    """decision artifact bytes → Python 对象。**薄，且不是第二套 schema authority。**

    只做两步：严格 UTF-8 解码与 `json.loads`。结构判定全部归 RED-1——把这里改造成
    「bytes / str / dict 三吃」的 parser，就等于让 schema 有两个入口。

    不转述 codec / JSON parser 的原始消息：它们带偏移、行列与字节片段，而 decision 正文
    含 `evidence.evidence_span`——真实来源原文的精确子串。与 4B-3 对批次字节的边界政策相同。
    """
    if type(decision_bytes) is not bytes:
        raise DecisionArtifactError(
            f"{where} 必须收 decision artifact 的原始 bytes，"
            f"实得 {type(decision_bytes).__name__}"
        )
    try:
        text = decision_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise DecisionArtifactError(f"{where} 不是合法 UTF-8 decision artifact") from None
    try:
        return json.loads(text)
    except ValueError:
        raise DecisionArtifactError(f"{where} 不是合法 JSON decision artifact") from None


def ingest_completed_decision_artifact(
    decision_bytes: bytes,
    *,
    batch1_bytes: bytes,
    batch2_bytes: bytes,
    where: str,
) -> IngestedDecisionSnapshot:
    """三份原始字节 → 已验证的 snapshot。**PR4 的最终可信摄入入口。**

        decision_bytes
              ↓  UTF-8 + json.loads（薄字节边界）
              ↓  RED-1 顶层 exact schema
              ↓  4A raw-byte bundle identity —— 用**已验证的**声明值
              ↓  4B-3 严格重建两份私有批次
              ↓  4F 语义摄入
        IngestedDecisionSnapshot

    ## 签名不留旁路

    不收 `Path`、不收已解析批次、不收 authority index。多一个旁路参数，字节绑定就变成
    外层可选调用——本函数存在的唯一理由随之消失。

    ## 4A 严格先于 4B 的 authority 使用

    reader 当然可以被独立调用（那是它的模块合同），但在生产路径上，**未经密码学绑定的
    批次字节不得进入语义 authority 路径**。绑定失败即 fail-stop，reader 与 4F 一次都不跑。
    这是本函数与此前所有组合层真正不同的地方：前面各档的顺序问题只影响诊断质量，
    这里影响的是信任来源。

    ## 4A 消费的是已验证的声明

    声明值只在 RED-1 通过之后才被取用。4A 不是「顺手也替 RED-1 验一下 SHA 格式」的
    替代入口。

    ## 与 4F 各有一次 batch version 比对，两者都要留

        4A   decision 声明 ↔ 所供 raw bytes 的绑定
        4F   decision 声明 ↔ 已解析批次域的一致性

    同一个事实在两个信任边界承担不同职责，与 `record_count` 的有意重复同族。
    本函数里 4A 先跑，因此版本不符由身份层拒绝——**不能据此认为 4F 那条可以删**。

    ## LIMITATION-PR4-BATCH-RELEASE-AUTHENTICITY 仍然成立

        能   decision artifact ↔ **所供**私有批次字节，内容绑定成立
        不能 所供字节就是外部正式发布、未经整体替换的 authentic release

    两者被同时替换并重新生成匹配摘要时，本函数完全自洽。收口措辞只能是
    **supplied-batch content binding verified**，外部 release authority 属 `#32`。
    """
    # 三个输入面在任何 authority 之前先各自把型别钉住。少了批次这两条，`Path` 会一路
    # 走到 PR3 的 `_file_identity` 里撞 `AttributeError`——那是实现细节泄漏，不是 fail closed。
    for label, raw in (("batch1_bytes", batch1_bytes), ("batch2_bytes", batch2_bytes)):
        if type(raw) is not bytes:
            raise WireDecodeError(
                f"{where}.{label} 必须收私有批次的原始 bytes，实得 {type(raw).__name__}"
            )

    payload = _load_decision_payload_bytes(decision_bytes, where=where)
    assert_decision_artifact_top_level_schema_v1(payload)

    # 到这里声明值才成为"已验证的声明"，可以交给身份层做绑定。
    verify_bundle_binding_v1(
        batch1_bytes=batch1_bytes,
        batch2_bytes=batch2_bytes,
        declared_batch_version=payload["calibration_batch_version"],
        declared_bundle_sha256=payload["private_batch_bundle_sha256"],
    )

    # 绑定成立之后才重建：顺序颠倒时，未经绑定的字节会先成为语义 authority。
    private_batches = tuple(
        read_private_calibration_batch(raw, where=f"{where}.{label}")
        for label, raw in (("batch1", batch1_bytes), ("batch2", batch2_bytes))
    )

    return ingest_completed_decision_snapshot(
        payload, private_batches=private_batches, where=where,
        # 字节身份直接取原始字节，与 bundle SHA 同一条政策：不 decode → reserialize → hash。
        decision_artifact_sha256=hashlib.sha256(decision_bytes).hexdigest(),
    )
