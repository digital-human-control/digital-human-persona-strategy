"""candidate authority index（`#24` PR4 §4，RED-4C）。

## 只做两件事

    build_candidate_authority_index(batch1, batch2)   唯一性 —— 重复即 FAIL
    require_authoritative_candidate(index, cid)       存在性 —— 未绑定即 FAIL

输入**只接受 `batch_reader` 的解析结果**，不接受 raw bytes、文件路径、decision artifact
或 manifest——那会重新侵入身份通道与读取层的职责。

## 索引值不扁平化

`batch_reader` 特意返回 envelope 对，就是为了不丢 `selection_group ↔ calibration_record`。
若这里做成 `mapping_candidate_id -> CalibrationRecord`，`selection_group` 与 `batch_id`
又丢了，后面已冻结的 group/file consistency 检查还得重新找回来，甚至制造第二张平行表。

## duplicate 在**建索引时**失败，不在查找时

即使没有任何 decision 引用那个重复 candidate，也必须失败——本模块建立的是
**candidate authority**，不是在回答"当前几个 decision 恰好能不能查到"。

因此实现刻意**不是** `{r.mapping_candidate_id: r for r in records}`（last-wins），
也不是 `if cid not in index`（first-wins）：两者都会静默产出一个看起来正常的索引。

唯一性针对**整个 calibration batch version 的候选全集**，而不是每个文件各自唯一——
跨 batch1 / batch2 的重复同样致命。

## unknown ≠ pending

    pending   batch 里存在，但 completed snapshot 没覆盖它
    unknown   decision 引用了 batch 根本不存在的 candidate

两种完全不同的状态。`require_*` 因此不返回 `None`：返回 `None` 会把错误一路推到下游，
而下游最可能的处理是"跳过"——那正是 unknown 被降级成 pending 的路径。

## 三条不做

    group / file ownership 判定                属摄入语义层（design §6.5:789-800）
    annotation / 业务校验                      属 graft 之后
    validate_mapping_candidate_binding 接线    属 `#68`

最后一条尤其克制：本模块手里有 candidate ID，很容易顺手把绑定校验接进来，那会造成
「PR4 路径有 binding、其他 `CalibrationRecord` 路径没有」，反而让 `#68` 的职责变模糊。
本模块只把 `mapping_candidate_id` 当作已从 authoritative batch wire 恢复出的
**opaque lookup key**。

## 诊断

只给结构位置（`batch1` / `records[1]` / `decisions[3]`），不回显 candidate ID、
persona ID 或角色名。
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from ..schema import CalibrationRecord
from ...wire_decode import WireDecodeError
from .batch_reader import PrivateBatchRead


@dataclass(frozen=True)
class AuthoritativeCandidateEntry:
    """一个候选的权威批次条目。

    三个字段一个都不能少：`calibration_record` 是机器事实本体，`batch_id` 与
    `selection_group` 是它在批次里的位置——后两者正是 `batch_reader` 特意保住、
    摄入层随后要用的关系。
    """

    batch_id: str
    selection_group: str
    calibration_record: CalibrationRecord


def build_candidate_authority_index(
    *batches: PrivateBatchRead,
) -> Mapping[str, AuthoritativeCandidateEntry]:
    """两个已解析批次 → 唯一 candidate authority index。

    返回只读映射：authority 一旦建立就是事实，不是可变缓存。
    """
    index: dict[str, AuthoritativeCandidateEntry] = {}
    seen_at: dict[str, str] = {}

    for parsed in batches:
        if type(parsed) is not PrivateBatchRead:
            raise WireDecodeError(
                "candidate authority index 只接受已解析的私有批次，"
                f"实得 {type(parsed).__name__}"
            )
        for position, envelope in enumerate(parsed.envelopes):
            candidate_id = envelope.calibration_record.mapping_candidate_id
            located = f"{parsed.batch_id}.records[{position}]"
            if candidate_id in index:
                # 只报两个结构位置，不回显 ID —— 定位靠位置，不靠标识。
                raise WireDecodeError(
                    "目标私有批次存在重复 mapping_candidate_id，无法建立唯一 candidate "
                    f"authority：首次出现于 {seen_at[candidate_id]}，再次出现于 {located}"
                )
            index[candidate_id] = AuthoritativeCandidateEntry(
                batch_id=parsed.batch_id,
                selection_group=envelope.selection_group,
                calibration_record=envelope.calibration_record,
            )
            seen_at[candidate_id] = located

    return MappingProxyType(index)


def require_authoritative_candidate(
    index: Mapping[str, AuthoritativeCandidateEntry], candidate_id: str, *, where: str,
) -> AuthoritativeCandidateEntry:
    """按 candidate ID 取唯一权威条目；未绑定即 fail closed。

    **不返回 `None`。** 见模块 docstring 中 unknown ≠ pending 的那一节。
    """
    entry = index.get(candidate_id)
    if entry is None:
        # 措辞刻意指向"未绑定到候选全集"，不使用任何暗示它只是尚未覆盖的说法。
        raise WireDecodeError(
            f"{where}.mapping_candidate_id 未绑定到目标私有批次的候选全集"
        )
    return entry
