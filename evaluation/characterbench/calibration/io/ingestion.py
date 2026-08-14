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

import dataclasses
from typing import Any, Mapping

from ..build_calibration_set import SELECTION_GROUP_BATCH
from ..schema import CalibrationRecord, HumanAnnotation
from ..validation import CalibrationValidationError, validate_calibration_record
from .candidate_authority import (
    AuthoritativeCandidateEntry,
    require_authoritative_candidate,
)
from .decision_artifact import (
    assert_completed_decision_terminal_state_v1,
    assert_decision_entries_wire_v1,
)
from .decision_coverage import assert_unique_decision_candidates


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


def ingest_completed_decisions(
    decisions: Any,
    index: Mapping[str, AuthoritativeCandidateEntry],
    *,
    where: str,
) -> tuple[CalibrationRecord, ...]:
    """completed decision 逐条嫁接到 authoritative record 上，再跑 PR2 业务校验。

        decision entry
              ↓  terminal-state gate（RED-3）
              ↓  require_authoritative_candidate（4C）
              ↓  dataclasses.replace(record, annotation=...)
              ↓  validate_calibration_record（PR2）
        validated grafted record

    ## `dataclasses.replace` 不是为了省代码

    它在语法层面表达权限边界：**authoritative record 是底，唯一允许变化的是
    `annotation`**。手工 `CalibrationRecord(mapping_candidate_id=..., ...)` 重建同一条
    记录，语法上就给了 decision 提供每一个字段的机会，reviewer 也再看不出哪些字段
    本该不可变。

    ## 一致性检查在循环外，且在任何 graft 之前

    两个理由：

        它不得依赖 decision annotation —— graft 之后再查就说不清查的是哪一版
        它是**批次全集**的性质 —— 按 entry 逐条查时，没有 decision 引用的那条记录
                                  组放错了也照样通过，与 4C 拒绝 duplicate 的理由同源

    ## graft 之后才校验，是承重的

    `validation.py:113-119` 对 `pending` 且七字段全 null 的记录提前 `return []`，而
    私有批次里的记录正是这个形态。所以「校验 authoritative record」的实现**在任何输入
    上都不会报错**。顺序错了不会有任何症状，只会让 PR2 状态矩阵一次都没跑。

    ## 三条不做

        coverage / counts / covers_full_batch    下一档
        decisions[] 内重复 candidate ID          覆盖档（design §6.5:775）
        validate_mapping_candidate_binding       `#68`
    """
    assert_decision_entries_wire_v1(decisions)
    # 唯一性排在任何 graft 之前：重复若走到 graft，两条冲突结论会各产出一条记录，
    # 而下游再也分不清哪一条代表这个候选。RED-4E 收口的正是这条 4D-2 显式推迟的判断。
    assert_unique_decision_candidates(
        [entry["mapping_candidate_id"] for entry in decisions], where=where,
    )
    assert_group_batch_consistency(index, where=where)

    grafted: list[CalibrationRecord] = []
    for position, entry in enumerate(decisions):
        located = f"{where}.decisions[{position}]"

        # 先判终态：`pending` 与未知取值在此止步，不消耗 lookup，也不进 graft。
        assert_completed_decision_terminal_state_v1(entry["annotation"], located)
        annotation = HumanAnnotation.from_dict(
            entry["annotation"], where=f"{located}.annotation",
        )

        authoritative = require_authoritative_candidate(
            index, entry["mapping_candidate_id"], where=located,
        )
        record = dataclasses.replace(
            authoritative.calibration_record, annotation=annotation,
        )

        problems = validate_calibration_record(record)
        if problems:
            # validator 的问题串是固定措辞，不含字段取值，可以原样转述；位置由本层补。
            raise CalibrationValidationError(
                f"{located} 嫁接后的记录未通过 PR2 业务校验：" + "；".join(problems)
            )
        grafted.append(record)

    return tuple(grafted)
