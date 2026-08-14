"""annotation state 的语义投影（`#24` PR4 §7.2，RED-4H）。

## 不重新发明 completion

`#37` §5.2 冻结的通用不变量是

    source_annotation_complete == (source_decision_counts["pending"] == 0)

而 4E 已经证明，在合法 PR4 snapshot 里 `pending == |batch_ids - covered_ids|`、
`covers_full_batch == (covered_ids == batch_ids)`。所以 completion 从**重算后的
snapshot 状态**得到，既不相信任何外部声明，也不从 `covers_full_batch` 单链复制。

## 独立计算 + 交叉核对，不是互相实现

    complete           counts["pending"] == 0      —— 计数来源
    covers_full_batch  covered_ids == batch_ids    —— 集合来源
    交叉核对            两者必须一致

**判别输入是 `covered ⊋ batch`**：`|batch − covered| == 0` 但集合不等，前者给 `True`
后者给 `False`。管线里这种输入被 `assert_snapshot_counts_consistent` 挡在上游，
但本函数对任意 coverage 对象定义，因此这条交叉核对在单元层真的会触发。

与 4E 同一条经验：equality invariant 只能交叉核对，不能成为两个量唯一的共同实现。

## 顺序取自冻结常量，值取自 4E

`source_decision_counts` 的四键顺序是 `#37` §6 冻结的字节合同（`sort_keys=False`），
从 `privacy_gate.SOURCE_DECISION_COUNTS_KEYS_V1` **import**，不复述；四个值**投影**
4E 的重算结果，不在这里重数一遍——重数就是第二事实源。
"""
from __future__ import annotations

from typing import Mapping

from ..schema import AnnotationDecision
from .decision_coverage import SnapshotCoverage
from .ingestion import IngestionConsistencyError
from .privacy_gate import SOURCE_DECISION_COUNTS_KEYS_V1


def derive_annotation_completion(coverage: SnapshotCoverage, *, where: str) -> bool:
    """重算后的覆盖状态 → `source_annotation_complete`。

    不收任何声明值：本函数的签名里没有 artifact，也没有上一份 annotation state。
    """
    if type(coverage) is not SnapshotCoverage:
        raise IngestionConsistencyError(
            f"{where} 必须收重算得到的 SnapshotCoverage，实得 {type(coverage).__name__}"
        )

    complete = coverage.source_decision_counts[AnnotationDecision.PENDING.value] == 0
    if complete is not coverage.covers_full_batch:
        # 两个来源不一致，只可能是 covered 越出了批次全集（混入其他批次的 candidate）。
        raise IngestionConsistencyError(
            f"{where} 的 source_annotation_complete 与 covers_full_batch 不一致："
            "前者由 pending 计数派生，后者由覆盖集合与批次集合判等得到；"
            "两者分歧说明覆盖集合越出了批次候选全集"
        )
    return complete


def project_source_decision_counts(
    coverage: SnapshotCoverage, *, where: str,
) -> dict[str, int]:
    """4E 的重算计数 → annotation state 的四键有序映射。

    **投影，不重数。** 键序来自 `#37` §6 冻结的字节合同并由 `privacy_gate` 提供；
    值逐个取自 `coverage`，本函数不接触 records、不接触 decision 文件。
    """
    counts = coverage.source_decision_counts
    missing = [key for key in SOURCE_DECISION_COUNTS_KEYS_V1 if key not in counts]
    if missing:
        raise IngestionConsistencyError(
            f"{where} 的重算计数缺少冻结键：{missing}"
        )
    return {key: counts[key] for key in SOURCE_DECISION_COUNTS_KEYS_V1}


def assert_counts_projection_is_faithful(
    projected: Mapping[str, int], coverage: SnapshotCoverage, *, where: str,
) -> None:
    """投影结果必须逐键等于 4E 的重算值，且键序等于冻结合同。

    单独成一条而不是塞进上面那个函数：投影与「投影没有被后续步骤改写」是两件事，
    builder 在拿到映射之后仍然有机会覆盖某一项。
    """
    if tuple(projected) != SOURCE_DECISION_COUNTS_KEYS_V1:
        raise IngestionConsistencyError(
            f"{where}.source_decision_counts 的键序不符合冻结字节合同"
        )
    for key in SOURCE_DECISION_COUNTS_KEYS_V1:
        if projected[key] != coverage.source_decision_counts[key]:
            raise IngestionConsistencyError(
                f"{where}.source_decision_counts[{key}] 与 4E 的重算值不一致；"
                "annotation state 只投影重算结果，不自行统计"
            )
