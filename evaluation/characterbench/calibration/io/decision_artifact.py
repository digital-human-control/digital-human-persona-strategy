"""`completed_decisions.json` 的顶层 exact schema（PR4 合同 §2）。

## 只管顶层形状

`decisions[]` 的**元素**由后续层校验（合同 §3），跨字段一致性
（`covered_candidate_count` 是否等于实际唯一 ID 数、`covers_full_batch` 是否等于集合
相等）需要私有批次在手，属摄入层（合同 §5）。本模块拿不到批次，也不该拿。

## 键序不是 schema

与 PR3 的 `privacy_gate._require_exact_keys` **相反**：那边连键序一起管，因为公开产物
用 `sort_keys=False`，重排会改变最终字节。这里是**输入**，由本仓库之外的人工标注流程
产生，对它强制键序既无法执行也无意义（合同 §2.1）。

所以用 `frozenset` 而不是有序 tuple——数据结构本身就说明了这个判据。

身份仍是字节身份：`source_decision_artifact.sha256` 取原始 `read_bytes()`，重排键序
确实会改变 SHA。那是正确行为，与本层不校验键序不冲突。

## 两个版本字段，两种 authority

    decision_schema_version        与本模块常量精确比对   parser capability
    batch_bundle_digest_version    与冻结常量精确比对     parser capability（摘要算法）
    calibration_batch_version      只校验形状             目标批次由摄入层与**批次**比对

第三个刻意不与常量比对：design §6.5:760 要求它与实际批次比对。若本层也拿模块常量拦
一道，未来新批次版本会在这里被错误拒掉，而真正该报错的地方（与批次不匹配）永远走不到。

`BATCH_BUNDLE_DIGEST_VERSION_V1` 从 `serialize_batches` import，不复述字面量——复述
一遍就是第二事实源，两处各自漂移后失配会被误读成「输入文件版本不对」。
`CALIBRATION_BATCH_VERSION_V1` 干脆不 import：本层不与它比对，import 进来只会让人
以为比对过。

## 诊断只报键名与类型名，不报值

decision 文件携带 `evidence.evidence_span`——真实 CharacterBench 原文的精确子串。
任何错误消息回显值都是泄漏。类型名（`str` / `list`）不是值。

**已知残留：未知顶层键的键名会被回显。** 键名是 schema 而不是内容，这与 PR3
`_require_exact_keys` 的既有约定一致；生产入口另有 `diagnostic_boundary` 兜底净化。
若日后要求更严，改的是这一条约定，不是本模块单独例外。
"""
from __future__ import annotations

import re
from typing import Any

from ..schema import AnnotationDecision
from .serialize_batches import BATCH_BUNDLE_DIGEST_VERSION_V1

#: 本模块**就是**这个版本的权威：它回答「当前 PR4 能理解哪一版 wire schema」。
#: 输入文件声明的版本与它精确比对，不相等一律 fail closed。
DECISION_SCHEMA_VERSION_V1 = "a3_mc_completed_decisions_v0.1"

#: 八个顶层键：七个 metadata / binding / version 字段 **加上** `decisions` 本身。
#: `decisions` 必须在这个集合里，否则 `payload.get("decisions", [])` 会把「文件根本
#: 没有 decisions 键」解释成「合法的 0 条累计快照」。
DECISION_ARTIFACT_TOP_LEVEL_KEYS_V1 = frozenset({
    "decision_schema_version",
    "calibration_batch_version",
    "private_batch_bundle_sha256",
    "batch_bundle_digest_version",
    "covers_full_batch",
    "covered_candidate_count",
    "batch_total_candidate_count",
    "decisions",
})

#: `decisions[]` 元素恰好两个键。
#:
#: entry 的 authority 只有「哪个候选」+「人怎么判的」。机器事实（`rule_output` /
#: `source_occurrences` / `persona_id` / …）一律**拒绝而非忽略**——由这一条 exact-key
#: 判据统一拒掉，没有专属分支：专属分支不改变接受/拒绝行为，只改变措辞。
#:
#: 忽略的后果不是少校验一点，而是核心边界消失：一份携带被篡改机器事实的文件会
#: "看起来被接受了"，且 `evidence_span` 对着被篡改的副本做子串校验必然通过。
DECISION_ENTRY_KEYS_V1 = frozenset({"mapping_candidate_id", "annotation"})

#: 允许进入 completed decision artifact 的三种终态。
#:
#: **两个不同的事实，不是重复 authority：**
#:
#:     「有哪些 AnnotationDecision」        PR2 的枚举（`schema.AnnotationDecision`）
#:     「哪些能进 completed artifact」      PR4 的域判据（本常量）
#:
#: 因此由 PR2 的枚举成员构成，不复制一套裸字符串——裸字符串那份会在 PR2 改枚举值时
#: 静默失配，而失配表现为"所有输入都被拒"，很容易被误读成输入文件有问题。
#:
#: **显式枚举，不写成 `set(AnnotationDecision) - {PENDING}`。** 两种写法在当前四态下
#: 同解，差别只在 PR2 新增第五个成员时显现：显式枚举 fail closed（新成员不在允许集合
#: 里），减法推导会静默放行一个从未被判断过是否属于"已完成审核"的状态。
COMPLETED_DECISION_TERMINAL_STATES_V1 = frozenset({
    AnnotationDecision.HUMAN_CONFIRMED,
    AnnotationDecision.REJECTED,
    AnnotationDecision.UNSUPPORTED,
})

_TERMINAL_STATE_NAMES = ", ".join(
    sorted(state.value for state in COMPLETED_DECISION_TERMINAL_STATES_V1)
)

_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")


def _require_str(value: Any, where: str) -> None:
    if type(value) is not str:
        raise ValueError(f"{where} 必须是 str，实得 {type(value).__name__}")
    if not value:
        raise ValueError(f"{where} 不能是空字符串")


def _require_int(value: Any, where: str, *, minimum: int) -> None:
    """`bool` 明确排除。

    `isinstance(True, int)` 是 `True`——用 `isinstance` 写的版本会放行 `True` / `False`，
    而 `False` 在数值上等于 0，只检查 `>= 0` 的实现会把它当成合法计数。用 `type()`
    恒等判定才能挡住。
    """
    if type(value) is not int:
        raise ValueError(f"{where} 必须是 int（bool 明确排除），实得 {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{where} 必须 >= {minimum}")


def assert_decision_artifact_top_level_schema_v1(payload: Any) -> None:
    """校验 `completed_decisions.json` 的顶层形状。通过则返回 `None`，否则抛 `ValueError`。"""
    if type(payload) is not dict:
        raise ValueError(
            f"completed_decisions.json 顶层必须是 JSON object，实得 {type(payload).__name__}"
        )

    actual = set(payload)
    missing = sorted(DECISION_ARTIFACT_TOP_LEVEL_KEYS_V1 - actual)
    extra = sorted(actual - DECISION_ARTIFACT_TOP_LEVEL_KEYS_V1)
    if missing or extra:
        raise ValueError(
            f"completed_decisions.json 顶层键不符合冻结 schema：缺={missing} 多={extra}"
        )

    _require_str(payload["decision_schema_version"], "decision_schema_version")
    if payload["decision_schema_version"] != DECISION_SCHEMA_VERSION_V1:
        raise ValueError(
            "decision_schema_version 不是本实现支持的版本；未知版本一律 fail closed，"
            "不得按当前版本尝试解析（未来 v0.2 走显式 version dispatch）"
        )

    # 只校验形状。与目标批次的比对在摄入层（design §6.5:760）。
    _require_str(payload["calibration_batch_version"], "calibration_batch_version")

    _require_str(payload["batch_bundle_digest_version"], "batch_bundle_digest_version")
    if payload["batch_bundle_digest_version"] != BATCH_BUNDLE_DIGEST_VERSION_V1:
        raise ValueError("batch_bundle_digest_version 不是本实现支持的摘要算法版本")

    bundle_sha = payload["private_batch_bundle_sha256"]
    if type(bundle_sha) is not str or not _SHA256_HEX_RE.fullmatch(bundle_sha):
        raise ValueError("private_batch_bundle_sha256 必须是 64 位小写十六进制单值")

    covers_full_batch = payload["covers_full_batch"]
    if covers_full_batch is not True and covers_full_batch is not False:
        raise ValueError(
            "covers_full_batch 必须是布尔本身，不接受 0/1/'true'/None，"
            f"实得 {type(covers_full_batch).__name__}"
        )

    _require_int(payload["covered_candidate_count"], "covered_candidate_count", minimum=0)
    # 总数为 0 的批次不存在；covered 可以是 0（还没人审），total 不行。
    _require_int(payload["batch_total_candidate_count"], "batch_total_candidate_count", minimum=1)

    if type(payload["decisions"]) is not list:
        raise ValueError(
            f"decisions 必须是 list，实得 {type(payload['decisions']).__name__}"
        )


def assert_decision_entry_wire_v1(entry: Any, where: str) -> None:
    """`decisions[]` 单个元素的 exact wire（合同 §3.1）。

    **只管 wire 形状。** `annotation` 内部结构、`annotation.decision` 的取值、
    `mapping_candidate_id` 的格式、跨 entry 的重复——四者都不在本层：

        annotation 内部 8 键        属嫁接档；这里复制一遍就是第二份 PR2 schema
        annotation.decision 取值    属 terminal-state gate
        mapping_candidate_id 格式   属 binding 档
        duplicate candidate ID      属集合/覆盖档（design §6.5:775）

    尤其：**格式良好的 `pending` 在本层必须通过**。它的 wire 形状完全合法，被拒是
    terminal-state gate 的职责。本层顺手拒了，那一档就只能靠这里"顺便失败"，
    两档证据不再独立。
    """
    if type(entry) is not dict:
        raise ValueError(f"{where} 必须是 JSON object，实得 {type(entry).__name__}")

    actual = set(entry)
    missing = sorted(DECISION_ENTRY_KEYS_V1 - actual)
    extra = sorted(actual - DECISION_ENTRY_KEYS_V1)
    if missing or extra:
        raise ValueError(
            f"{where} 的键不符合冻结 wire：缺={missing} 多={extra}。"
            "decision entry 只含 mapping_candidate_id + annotation；机器事实的权威是"
            "私有批次，携带副本一律拒绝，不忽略"
        )

    _require_str(entry["mapping_candidate_id"], f"{where}.mapping_candidate_id")

    if type(entry["annotation"]) is not dict:
        raise ValueError(
            f"{where}.annotation 必须是 JSON object，"
            f"实得 {type(entry['annotation']).__name__}"
        )


def assert_completed_decision_terminal_state_v1(annotation: Any, where: str) -> None:
    """`completed_decisions.json` 的 decision 只允许三种**已完成审核**的终态（合同 §3.4）。

    ## 这道门禁是承重的，不是补强

    `validation.py:113-119` 对 `decision is PENDING` 且七个人工字段全为 null 的记录
    **提前 `return []`**——PR2 的下游判据一行都不执行。也就是说格式良好的 `pending`
    会完整通过 PR2 校验且不产生任何问题。

    而"七个字段全 null"正是 `HumanAnnotation.pending()` 的输出，也正是有人从 PR3 批次
    模板导出、只填了一部分条目时留下的形态。因此**没有这道独立门禁，最可能出现的真实
    错误文件会被静默接受**：那些 candidate 计入 `covered`，而实际上没有任何人看过它们
    ——design §6.5:784 点名为最危险的一种。

    所以本函数**不得**实现成"喂给 `validate_calibration_record` 看它红不红"：那个实现
    在这个输入上是绿的。

    ## 只收 annotation，不收 entry

    `mapping_candidate_id` 在结构上进不了本函数，因此候选 ID 无法从这里的诊断泄漏。
    这比"写一条测试断言它没出现"更强。

    ## 只读 `decision` 一个字段

    annotation 的其余七个字段属 PR2 validator 与后续嫁接档。本层读 `decision` 不算
    "校验 annotation 内部结构"——那是这道门禁唯一关心的字段。
    """
    if type(annotation) is not dict:
        raise ValueError(
            f"{where}.annotation 必须是 JSON object，实得 {type(annotation).__name__}"
        )
    if "decision" not in annotation:
        raise ValueError(f"{where}.annotation.decision 缺失")

    raw = annotation["decision"]
    if type(raw) is not str:
        raise ValueError(
            f"{where}.annotation.decision 必须是 str，实得 {type(raw).__name__}"
        )

    # 不认识的取值一律拒绝：不猜、不折叠大小写。PR2 将来新增枚举成员时走的也是这条
    # 路径——新成员不在 COMPLETED_DECISION_TERMINAL_STATES_V1 里，fail closed。
    try:
        decision = AnnotationDecision(raw)
    except ValueError:
        raise ValueError(
            f"{where}.annotation.decision 不是已知的 decision 取值；"
            f"completed decision 只接受终态：{_TERMINAL_STATE_NAMES}"
        ) from None

    if decision not in COMPLETED_DECISION_TERMINAL_STATES_V1:
        raise ValueError(
            f"{where}.annotation.decision 必须为已完成审核的终态："
            f"{_TERMINAL_STATE_NAMES}；"
            f"{AnnotationDecision.PENDING.value} 只允许出现在 CalibrationRecord / "
            "HumanAnnotation 初始状态域，不得显式写入 completed_decisions.json。"
            "未覆盖的 candidate 由摄入层按「批次集合 − 覆盖集合」之差派生为 "
            f"{AnnotationDecision.PENDING.value}"
        )


def assert_decision_entries_wire_v1(decisions: Any) -> None:
    """遍历 `decisions[]`，逐条套用 entry wire。

    下标进诊断：一份几十条的文件报错后必须能定位到条目。
    """
    if type(decisions) is not list:
        raise ValueError(f"decisions 必须是 list，实得 {type(decisions).__name__}")
    for index, entry in enumerate(decisions):
        assert_decision_entry_wire_v1(entry, f"decisions[{index}]")
