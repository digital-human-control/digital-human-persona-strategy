"""snapshot coverage 与 decision-set 语义（`#24` PR4 §5，RED-4E）。

## 纯集合函数，不是管线的一部分

在完整摄入管线里，唯一性门禁保证 `covered_ids` 无重复，unknown-candidate 门禁保证
`covered_ids ⊆ batch_ids`。两者一起**蕴含**「数量相等 ⟺ 集合相等」——也就是说在集成
层，把 `covers_full_batch` 写成 `len(a) == len(b)` 一个用例都不会红。

因此本模块的函数对**任意集合**定义，不预设子集关系：`covered={A,C}` / `batch={A,B}`
是合法输入，两种写法在这里给出不同答案。判别力存在于单元层，不在集成层——这一点在
验收记录里必须写清楚，不能把集成层的绿当成集合判等被验证过。

## 三个量独立计算，事后交叉核对

    covers_full_batch   covered_ids == batch_candidate_ids
    pending_count       len(batch_candidate_ids - covered_ids)
    不变量               covers_full_batch == (pending_count == 0)

**不得**把前者实现成后者：判别输入是 `covered ⊋ batch`——pending 为 0，集合却不等，
必须给 `False`（design §6.5:790 冻结为集合相等）。那正是「混入其他批次的 candidate」。

`pending_count` 用集合差而不是 `batch_total - len(covered)`：两者在 `covered ⊆ batch`
时恒等，但 `covered={A,C}` / `batch={A,B}` 时减法给 0——而 B 从来没有人看过。

## 两个层级完全不同的 pending

    AnnotationDecision.PENDING   annotation 的初始状态（批次域）
    pending_count                未出现在本快照里的批次候选（覆盖域）

`decisions[]` 已被 RED-3 冻结为只含三种终态，所以覆盖域的 pending **只能派生**。
design §6.5:66 写明：未被任何 decision 覆盖的候选继续计为 `pending`，因此四项之和恒等于
**批次总条数**而不是已摄入条数——把它读成「已摄入记录的统计」会让 `sum == total` 与
阶段性摄入直接冲突。

## 声明值不是事实

`covers_full_batch` / `covered_candidate_count` / `batch_total_candidate_count` 是
`completed_decisions.json` 的顶层声明值（RED-1 的 8 键）。design §6.5:787-791 要求
重算后与声明值比对。`derive_snapshot_coverage()` 的签名里**没有** artifact 参数，
这比写一条「不要读它」的注释更强。

## 不做

    跨 snapshot monotonicity     LIMITATION-PR4-SNAPSHOT-MONOTONICITY：当前 schema
                                 没有 previous artifact / chain authority
    source_annotation_complete   属 annotation 产物（design §7.2）
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence

from ..schema import AnnotationDecision


@dataclass(frozen=True)
class SnapshotCoverage:
    """一份 completed snapshot 对目标批次的覆盖事实。**全部是重算值，无一来自声明。**"""

    covered_candidate_count: int
    batch_total_candidate_count: int
    pending_count: int
    covers_full_batch: bool
    source_decision_counts: Mapping[str, int]


def _error(message: str) -> Exception:
    # 延迟 import：ingestion 依赖本模块，反向 import 只在构造异常时发生，不形成模块级环。
    from .ingestion import IngestionConsistencyError

    return IngestionConsistencyError(message)


def assert_unique_decision_candidates(
    candidate_ids: Sequence[str], *, where: str,
) -> frozenset[str]:
    """`decisions[]` 的候选 ID 必须两两不同，返回覆盖集合。

    重复必须 fail closed。`first-wins` / `last-wins` / 「两条都摄入」三种处理都会静默
    产出一个看起来正常的结果：前两者丢掉一条人工结论且无法判定丢的是哪条，后者让
    `covered_candidate_count` 虚高，`covers_full_batch` 随之提前为真——design §6.5:802
    点名的第一种错误文件。
    """
    seen: dict[str, int] = {}
    for position, candidate_id in enumerate(candidate_ids):
        if candidate_id in seen:
            # 只报两个下标，不回显 ID —— 定位靠位置。
            raise _error(
                f"{where}.decisions 中同一 candidate 出现多条 decision："
                f"decisions[{seen[candidate_id]}] 与 decisions[{position}]。"
                "重复不得按先到或后到取舍，也不得两条都摄入"
            )
        seen[candidate_id] = position
    return frozenset(seen)


def derive_snapshot_coverage(
    *,
    covered_ids: frozenset[str],
    batch_candidate_ids: frozenset[str],
    terminal_decisions: Iterable[AnnotationDecision],
) -> SnapshotCoverage:
    """三个来源 → 一份重算的覆盖事实。**没有 artifact 参数。**

    对任意集合定义，不预设 `covered_ids ⊆ batch_candidate_ids`：子集关系由摄入层的
    unknown-candidate 门禁保证，本函数若也假设它，「集合判等 vs 数量判等」就不再可证伪。
    """
    tally = Counter(decision.value for decision in terminal_decisions)
    counts = {
        item.value: tally.get(item.value, 0)
        for item in AnnotationDecision
        if item is not AnnotationDecision.PENDING
    }
    # 覆盖域的 pending：批次里没被这份快照覆盖的那部分，与 decision 枚举无关。
    counts[AnnotationDecision.PENDING.value] = len(batch_candidate_ids - covered_ids)

    return SnapshotCoverage(
        covered_candidate_count=len(covered_ids),
        batch_total_candidate_count=len(batch_candidate_ids),
        pending_count=len(batch_candidate_ids - covered_ids),
        covers_full_batch=covered_ids == batch_candidate_ids,
        source_decision_counts=MappingProxyType(counts),
    )


def assert_snapshot_counts_consistent(coverage: SnapshotCoverage, *, where: str) -> None:
    """四项之和 == 批次总条数，且三项终态之和 == 覆盖数。

    两条都是交叉核对，不是重新推导：任何一边单独写错时，两个和之一会对不上。
    `covered ⊋ batch`（混入其他批次的 candidate）也在这里暴露。
    """
    total = sum(coverage.source_decision_counts.values())
    if total != coverage.batch_total_candidate_count:
        raise _error(
            f"{where} 的 source_decision_counts 之和（{total}）与批次总条数"
            f"（{coverage.batch_total_candidate_count}）不一致；未被覆盖的候选必须继续"
            "计为 pending，四项之和恒等于批次总条数而不是已摄入条数"
        )

    terminal = total - coverage.source_decision_counts[AnnotationDecision.PENDING.value]
    if terminal != coverage.covered_candidate_count:
        raise _error(
            f"{where} 的终态计数之和（{terminal}）与覆盖候选数"
            f"（{coverage.covered_candidate_count}）不一致；每个被覆盖的候选恰好一条 decision"
        )


def assert_declared_coverage_matches(
    declared: Mapping[str, object], coverage: SnapshotCoverage, *, where: str,
) -> None:
    """artifact 声明的三个覆盖字段必须逐个等于重算值。

    **声明值是待验证值，不是重算来源**——与 4A 对 `private_batch_bundle_sha256` 的处理
    同源。漏掉其中任何一个字段，那个数字就完全不设防。

    用 `type(...) is not` 比对而不是 `==`：`covered_candidate_count = True` 会因为
    `True == 1` 静默通过。
    """
    expected = {
        "covers_full_batch": (coverage.covers_full_batch, bool),
        "covered_candidate_count": (coverage.covered_candidate_count, int),
        "batch_total_candidate_count": (coverage.batch_total_candidate_count, int),
    }
    for field, (value, kind) in expected.items():
        if field not in declared:
            raise _error(f"{where} 缺少覆盖声明字段 {field}")
        actual = declared[field]
        if type(actual) is not kind:
            raise _error(
                f"{where}.{field} 的类型不是 {kind.__name__}（bool 与 int 明确区分），"
                f"实得 {type(actual).__name__}"
            )
        if actual != value:
            # 只报字段名与两个数字，不回显任何候选 ID。
            raise _error(
                f"{where}.{field} 的声明值与从私有批次重算的结果不一致："
                f"声明 {actual}，重算 {value}。声明值是待验证值，不是重算来源"
            )
