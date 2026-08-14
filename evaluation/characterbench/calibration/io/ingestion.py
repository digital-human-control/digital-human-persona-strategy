"""摄入层的三方 batch 一致性（`#24` PR4 §4，RED-4D-1）。

## 三份信息

    F  PrivateBatchRead.batch_id          组被放进了哪个文件
    A  SELECTION_GROUP_BATCH[group]       组**应当**属于哪个文件（生产 authority）
    R  CalibrationRecord.batch            记录自报属于哪个批次

batch_reader 只忠实恢复，candidate_authority 只保存 metadata——两者的正向控制各自证明
了「我不判这件事」。摄入层是第一个同时握有三份信息、因而第一个**有资格**判的位置。

三种错误来源完全不同，因此分开钉：

    组放错文件            A ≠ F
    record 自报写错       R ≠ F
    authority 被改错      A 与另外两者不一致

## `R == A` 存在，但结构上不可能单独触发

`A == F` ∧ `R == F` 蕴含 `R == A`——没有任何输入能让第三条单独变红。它照样写在这里，
理由与 `batch_reader` 保留 `record_count` 重复校验相同：**三条构成一个三角，任意删掉
一条，剩下两条仍能兜住。** 去重优化时不要以"数学冗余"为由删它。

对应的测试只能证明这条比较在源码里，证明不了它有独立判别力；验收记录里它是**接线
证据，不是性质证据**。

## 不照抄 design §6.5:806-818 的伪码

    allowed = BATCH1_GROUPS if batch_payload["batch_id"] == "batch1" else BATCH2_GROUPS

`batch_id` 若是 `batch3`，走 else 分支被**静默当成 batch2**。直接查
`SELECTION_GROUP_BATCH[group]` 再比等号没有这个隐式默认；而且伪码那两个集合会成为
第二份 authority，与 builder 之间没有任何东西把它们绑住（RED-4D1-P0 的起因）。

## 本模块在 `io/` 的理由

不是因为需要 `json` 或文件系统——本档是纯内存判断。是因为它的输入类型
`AuthoritativeCandidateEntry` 住在 `io/`，而 core 不得反向依赖本子包。
（`io/__init__.py` 写明进本子包要有真实理由，这条就是它。）

## 四条不做

    annotation 解析 / graft            属 4D-2
    validate_calibration_record        属 4D-2，且必须在 graft **之后**
    counts / covers_full_batch         属后续档
    validate_mapping_candidate_binding 属 `#68`

## 诊断

已知组名可以回显——它已被证明属于冻结的七个之一，是 schema。**未知组名不行**：那个
字符串没有这层保证，一份被污染的批次完全可以把角色名写进 `selection_group`。
候选 ID、persona、角色名一律不回显。
"""
from __future__ import annotations

from typing import Mapping

from ..build_calibration_set import SELECTION_GROUP_BATCH
from .candidate_authority import AuthoritativeCandidateEntry


class IngestionConsistencyError(ValueError):
    """摄入层语义一致性失败。

    刻意**不是** `WireDecodeError` 的子类：那一族表示"这份字节不是合法 wire"，
    本族表示"wire 完全合法，但三份信息互相矛盾"。两者混成一类时，分层红绿就无法判定
    某次失败该记在哪一层账上——`#37` §14 反复栽在这件事上。
    """


def assert_group_batch_consistency(
    index: Mapping[str, AuthoritativeCandidateEntry], *, where: str,
) -> None:
    """authority index 里每条 envelope 的三方 batch 归属必须一致。

    不返回"清洗过的"索引：返回新对象会制造第二个 authority，调用方随后要回答
    「该信哪一个」。通过即原索引可用。
    """
    if not isinstance(index, Mapping):
        raise IngestionConsistencyError(
            f"{where} 必须是 candidate authority index，实得 {type(index).__name__}"
        )

    for entry in index.values():
        if type(entry) is not AuthoritativeCandidateEntry:
            raise IngestionConsistencyError(
                f"{where} 的索引值必须是 AuthoritativeCandidateEntry，"
                f"实得 {type(entry).__name__}"
            )

        group = entry.selection_group
        located = f"{where}.{entry.batch_id}"
        if group not in SELECTION_GROUP_BATCH:
            # 不回显那个值：未知组名不是 schema，是文件里的任意数据。
            raise IngestionConsistencyError(
                f"{located} 存在一条 envelope，其 selection_group 不属于冻结的"
                " selection group 全集，无法判定它应当在哪个私有批次"
            )

        expected = SELECTION_GROUP_BATCH[group]
        declared = entry.calibration_record.batch
        if expected != entry.batch_id:
            raise IngestionConsistencyError(
                f"{located} 里的 selection_group={group} 按冻结归属属于 {expected}，"
                "组被放进了错误的私有批次文件"
            )
        if declared != entry.batch_id:
            raise IngestionConsistencyError(
                f"{located} 里 selection_group={group} 的一条记录自报 batch={declared}，"
                "与所在私有批次文件不一致"
            )
        # 数学上被上面两条蕴含，永远不会单独触发。保留见模块 docstring：
        # 三角少一条边，就不再能兜住另一条被误删的检查。
        if declared != expected:
            raise IngestionConsistencyError(
                f"{located} 里 selection_group={group} 的一条记录自报 batch={declared}，"
                f"与该组的冻结归属 {expected} 不一致"
            )
