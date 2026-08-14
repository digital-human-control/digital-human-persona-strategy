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

import re
from typing import Mapping, TYPE_CHECKING

from ..schema import AnnotationDecision
from .decision_coverage import SnapshotCoverage
from .ingestion import IngestionConsistencyError
from .generate_manifest import ANNOTATION_STATE_SCHEMA_VERSION_V1
from .privacy_gate import PREVIEW0_KEYS_V1, SOURCE_DECISION_COUNTS_KEYS_V1

if TYPE_CHECKING:                       # 仅类型标注，避免与 decision_snapshot 形成模块级环
    from .decision_snapshot import IngestedDecisionSnapshot

#: `#37` §5：描述「四类 artifact 如何变成 bytes」，由序列化合同提供，不属 bundle identity。
ARTIFACT_SERIALIZATION_VERSION_V1 = "calibration_artifact_json_bytes_v1"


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


# ---------------------------------------------------------------------------
# RED-4I：preview.N / final 产物
# ---------------------------------------------------------------------------

#: `#37` §5.1 冻结的 `source_decision_artifact` 四键**有序**元组（preview.1 起非 null）。
#:
#: 合同正文列了它，生产侧此前没有——与 `BATCH_WRAPPER_KEYS`、`SELECTION_GROUP_BATCH`
#: 同一处境。键序进最终字节（`sort_keys=False`），因此是有序元组而不是集合。
SOURCE_DECISION_ARTIFACT_KEYS_V1 = (
    "decision_schema_version", "sha256", "covers_full_batch", "covered_candidate_count",
)

#: 产物文件名模板。**文件名跟随批次版本，不跟随 schema 版本**（`#37` §3）。
#: 与 PR3 的 `ANNOTATION_PREVIEW0_LOGICAL_NAME` 的绑定由测试钉住：本模板代入
#: `preview.0` 必须逐字等于那个冻结常量，否则 PR3 与 PR4 会写出两套命名。
ANNOTATION_STATE_NAME_TEMPLATE_V1 = "calibration_annotation_v0.1-{label}.json"

_PREVIEW_LABEL_RE = re.compile(r"\Apreview\.[1-9][0-9]*\Z")
_FINAL_LABEL = "final"
_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")


def annotation_state_label_v1(complete: bool, sequence: int, *, where: str) -> str:
    """已验证的完成状态 + 摄入序号 → `annotation_state_version` 标签。

    **标签由状态决定，不由调用方传 `final=True` 决定。** 否则调用方可以造出
    `pending > 0` 却叫 `final` 的产物——而 `#37` §5.2 与 design §7.2 都把
    `-final` 的产生条件冻结为 `pending == 0`。

    `sequence` 只在未完成时进入名字：`-final` 按 §7.2 唯一，不带序号。
    序号本身不由本函数推断——纯函数不扫目录；防碰撞由 writer 既有的 `open("xb")`
    独占创建承担（`#37` §9），本档不另造一套 overwrite policy。
    """
    if type(complete) is not bool:
        raise IngestionConsistencyError(
            f"{where} 的完成状态必须是布尔本身，不接受 0/1"
        )
    if complete:
        return _FINAL_LABEL
    if type(sequence) is not int or sequence < 1:
        raise IngestionConsistencyError(
            f"{where}.sequence 必须是 >= 1 的整数：preview.0 属 PR3 的 t=0 状态，"
            "PR4 的摄入序号从 1 起"
        )
    return f"preview.{sequence}"


def annotation_state_logical_name_v1(label: str) -> str:
    """标签 → 逻辑文件名。不做任何路径拼接（`#37` §1.4:160 的实测教训）。"""
    if label != _FINAL_LABEL and not _PREVIEW_LABEL_RE.fullmatch(label):
        raise IngestionConsistencyError(
            "annotation_state_version 只能是 final 或 preview.N（N >= 1）"
        )
    return ANNOTATION_STATE_NAME_TEMPLATE_V1.format(label=label)


def build_annotation_state_v1(
    snapshot: "IngestedDecisionSnapshot", *, sequence: int, where: str,
) -> dict:
    """已验证的摄入结果 → preview.N / final 的 payload（纯内存）。

    ## 输入只有 snapshot

    不收 raw decisions、不收 parsed records、不收 manifest——那些都能绕开 4G。
    四个 binding / version 字段全部**投影**自 snapshot 里已验证的值，不重新找常量、
    不重新计算。

    ## 没有字节身份就不许产出

    `source_decision_artifact.sha256` 是 decision 文件的字节 SHA，只有 4G 能重算。
    经 4F 直接摄入的 snapshot 该字段为 `None`，在这里 fail closed——**未经字节级
    摄入的路径不得产出公开冻结产物**。

    ## 不含时间戳

    `#37` §5.1：否则同一输入重复生成不会保持相同字节。
    """
    from .decision_snapshot import IngestedDecisionSnapshot

    if type(snapshot) is not IngestedDecisionSnapshot:
        raise IngestionConsistencyError(
            f"{where} 必须收 IngestedDecisionSnapshot，实得 {type(snapshot).__name__}"
        )
    if snapshot.decision_artifact_sha256 is None:
        raise IngestionConsistencyError(
            f"{where} 的 snapshot 不带 decision artifact 的字节身份：annotation state "
            "产物必须记录来源文件的 sha256，因此只能由字节级摄入入口产出"
        )
    if not _SHA256_RE.fullmatch(snapshot.decision_artifact_sha256):
        raise IngestionConsistencyError(
            f"{where}.source_decision_artifact.sha256 必须是 64 位小写十六进制"
        )

    coverage = snapshot.coverage
    complete = derive_annotation_completion(coverage, where=where)
    counts = project_source_decision_counts(coverage, where=where)
    assert_counts_projection_is_faithful(counts, coverage, where=where)

    state = {
        "annotation_state_schema_version": ANNOTATION_STATE_SCHEMA_VERSION_V1,
        "annotation_state_version": annotation_state_label_v1(
            complete, sequence, where=where,
        ),
        "calibration_batch_version": snapshot.calibration_batch_version,
        "artifact_serialization_version": ARTIFACT_SERIALIZATION_VERSION_V1,
        "batch_bundle_digest_version": snapshot.batch_bundle_digest_version,
        "private_batch_bundle_sha256": snapshot.private_batch_bundle_sha256,
        "batch_total_candidate_count": coverage.batch_total_candidate_count,
        "source_decision_artifact": {
            "decision_schema_version": snapshot.decision_schema_version,
            "sha256": snapshot.decision_artifact_sha256,
            "covers_full_batch": coverage.covers_full_batch,
            "covered_candidate_count": coverage.covered_candidate_count,
        },
        "source_decision_counts": counts,
        "source_annotation_complete": complete,
    }
    if tuple(state) != PREVIEW0_KEYS_V1:
        raise IngestionConsistencyError(
            f"{where} 的顶层键序不符合 `#37` §5 冻结的字节合同"
        )
    return state


def assert_annotation_state_schema_v1(state: object, *, where: str) -> None:
    """preview.N / final 的精确递归 schema（`#37` §5 / §5.2）。

    与 PR3 的 `assert_annotation_preview0_schema_v1` **并列**，不替换它：
    那一条断言 `annotation_state_version == "preview.0"` 且
    `source_decision_artifact is None`，正是本档必须相反的两点。
    共享的是键序常量，不是断言函数。
    """
    if type(state) is not dict:
        raise IngestionConsistencyError(
            f"{where} 必须是 JSON object，实得 {type(state).__name__}"
        )
    if tuple(state) != PREVIEW0_KEYS_V1:
        raise IngestionConsistencyError(f"{where} 的顶层键序或键集合不符合冻结合同")

    label = state["annotation_state_version"]
    if label != _FINAL_LABEL and not _PREVIEW_LABEL_RE.fullmatch(str(label)):
        raise IngestionConsistencyError(
            f"{where}.annotation_state_version 只能是 final 或 preview.N（N >= 1）；"
            "preview.0 属 PR3 的 t=0 状态"
        )

    artifact = state["source_decision_artifact"]
    if type(artifact) is not dict:
        raise IngestionConsistencyError(
            f"{where}.source_decision_artifact 自 preview.1 起必须是对象，不得为 null"
        )
    if tuple(artifact) != SOURCE_DECISION_ARTIFACT_KEYS_V1:
        raise IngestionConsistencyError(
            f"{where}.source_decision_artifact 的键序或键集合不符合冻结合同"
        )
    if not _SHA256_RE.fullmatch(str(artifact["sha256"])):
        raise IngestionConsistencyError(
            f"{where}.source_decision_artifact.sha256 必须是 64 位小写十六进制"
        )
    if type(artifact["covers_full_batch"]) is not bool:
        raise IngestionConsistencyError(
            f"{where}.source_decision_artifact.covers_full_batch 必须是布尔本身"
        )

    counts = state["source_decision_counts"]
    if type(counts) is not dict or tuple(counts) != SOURCE_DECISION_COUNTS_KEYS_V1:
        raise IngestionConsistencyError(
            f"{where}.source_decision_counts 的键序或键集合不符合冻结合同"
        )
    for key, value in counts.items():
        if type(value) is not int:
            raise IngestionConsistencyError(
                f"{where}.source_decision_counts[{key}] 必须是 int（bool 明确排除）"
            )
    if sum(counts.values()) != state["batch_total_candidate_count"]:
        raise IngestionConsistencyError(
            f"{where} 的四项计数之和必须等于 batch_total_candidate_count："
            "未被覆盖的候选继续计为 pending"
        )

    complete = state["source_annotation_complete"]
    if type(complete) is not bool:
        raise IngestionConsistencyError(
            f"{where}.source_annotation_complete 必须是布尔本身"
        )
    if complete is not (counts["pending"] == 0):
        raise IngestionConsistencyError(
            f"{where}.source_annotation_complete 必须等于 pending == 0（`#37` §5.2）"
        )
    # `-final` 的产生条件由 §7.2 与 §5.2 共同冻结：两条都要，不是二选一。
    if (label == _FINAL_LABEL) is not complete:
        raise IngestionConsistencyError(
            f"{where}: final 只能在 source_annotation_complete 为真时产生，"
            "且完成状态不得继续写成 preview.N"
        )
    if label == _FINAL_LABEL and artifact["covers_full_batch"] is not True:
        raise IngestionConsistencyError(
            f"{where}: final 还要求来源 decision 文件的 covers_full_batch 为真"
            "（design §7.2）"
        )
