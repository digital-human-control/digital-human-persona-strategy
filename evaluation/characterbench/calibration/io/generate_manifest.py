"""公开 manifest 的装配（`#37` §3 / §4）。

## 这个模块只做投影

`batch_files`、`private_batch_bundle_sha256` 与两个版本字段来自 2B 冻结的
`BundleIdentity`；七组 `candidate_id_digest` 来自 2A 按**原始有序 selected IDs** 算出
的结果。**这里不重算任何身份**：

    CalibrationCoreBuild → 2A 有序 selected IDs → candidate_id_digest_v1 → 冻结值
                         → 2B 最终字节            → BundleIdentity        → 冻结值
                                                                            ↓
                                                                     本模块只投影

`#37` §3.1 点名禁止「从其他隐含状态另拼一份 entries」——那会让 manifest 展示的内容与
实际参与摘要的输入分叉，而消费方无从发现。同一条原则也适用于 selection/digest：为了
生成 manifest 再跑一遍算法，就是「私有装配算法 A / 公开 manifest 算法 B」，当前数据上
碰巧一致，规则一变就分叉。

## 纯内存

不读文件、不写盘。`input_sha256` 等 A1 运行的外部事实由调用方传入——去哪里取是
orchestrator 的职责，不是本模块的。
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from ..build_calibration_set import CalibrationCoreBuild
from .serialize_batches import BundleIdentity, PrivateBatchPayloads

CALIBRATION_SCHEMA_VERSION_V1 = "a3_mc_calibration_v0.2"

#: 声明「原文在哪里、不在这里」。不是可有可无的说明文字（`#37` §3.2）。
PRIVATE_PAYLOAD_LOCATION_V1 = "data/characterbench/calibration/"

SELECTION_ALGORITHM_VERSION_V1 = "semantic_group_round_robin_v1"

#: 调用方必须提供的 A1 外部事实，顺序即 manifest 中的顺序。
PIPELINE_METADATA_FIELDS = (
    "input_sha256",
    "layer1_rule_version",
    "mapping_pipeline_version",
    "mapping_eligibility_version",
    "mapping_eligibility_record_schema_version",
    "mapping_risk_schema_version",
)


def _occurrence_count_distribution(candidates) -> dict[str, int]:
    """`{occurrence_count: 候选数}`，键是**按整数值升序**的数字字符串。

    `sort_keys=False` 下顺序取决于插入顺序，而 `Counter` 直接迭代给的是**首次出现
    顺序**。三种算法在真实的 `{1: …, 2: …}` 上恰好同解，所以这条只能靠合成分布证明
    （`#37` §6.2）。
    """
    counts = Counter(candidate.occurrence_count for candidate in candidates)
    return {str(key): counts[key] for key in sorted(counts)}


def build_public_manifest_v1(
    build: CalibrationCoreBuild,
    payloads: PrivateBatchPayloads,
    bundle: BundleIdentity,
    pipeline_metadata: Mapping[str, str],
) -> dict[str, Any]:
    """装配公开 manifest（纯内存 payload）。

    键的写入顺序**就是** `#37` §6.2 的 `PUBLIC_MANIFEST_KEYS`——
    `calibration_artifact_json_bytes_v1` 用 `sort_keys=False`，这里的字面量顺序直接
    决定最终文件字节。
    """
    if type(build) is not CalibrationCoreBuild:
        raise TypeError(f"必须收完整 CalibrationCoreBuild，实得 {type(build).__name__}")

    missing = [name for name in PIPELINE_METADATA_FIELDS if name not in pipeline_metadata]
    if missing:
        raise ValueError(f"缺少 A1 运行元数据字段: {missing}")

    candidates = build.context.all_candidates
    distribution = _occurrence_count_distribution(candidates)

    return {
        "calibration_schema_version": CALIBRATION_SCHEMA_VERSION_V1,
        # 投影 identity，**不读模块常量**：常量会让「两份私有字节其实是另一个
        # 版本」这种分叉在公开产物上完全看不出来（`#37` §8 的 binding 要求）。
        "calibration_batch_version": bundle.calibration_batch_version,
        "github_issues": [24],
        "input_sha256": pipeline_metadata["input_sha256"],
        "layer1_rule_version": pipeline_metadata["layer1_rule_version"],
        "mapping_pipeline_version": pipeline_metadata["mapping_pipeline_version"],
        "mapping_eligibility_version": pipeline_metadata["mapping_eligibility_version"],
        "mapping_eligibility_record_schema_version": pipeline_metadata[
            "mapping_eligibility_record_schema_version"
        ],
        "mapping_risk_schema_version": pipeline_metadata["mapping_risk_schema_version"],
        "selection_algorithm_version": SELECTION_ALGORITHM_VERSION_V1,
        "candidate_id_digest_version": "candidate_id_digest_v1",
        "artifact_serialization_version": "calibration_artifact_json_bytes_v1",
        "batch_bundle_digest_version": bundle.batch_bundle_digest_version,
        "all_mr0_count": sum(
            1 for candidate in candidates if candidate.mapping_risk_tier == "MR0"
        ),
        "total_count": bundle.total_candidate_count,
        # 投影 2B 的 file identity，不另算 SHA/count。
        "batch_files": [
            {
                "path": identity.path,
                "sha256": identity.sha256,
                "record_count": identity.record_count,
            }
            for identity in bundle.batch_files
        ],
        "private_batch_bundle_sha256": bundle.private_batch_bundle_sha256,
        "selection_groups": {
            group.name: {
                "batch": group.batch,
                "diversity_key": group.diversity_key,
                "target_rule": group.target_rule,
                "population_count": group.population_count,
                "semantic_group_count": group.semantic_group_count,
                "selected_count": group.selected_count,
                "selected_unique_persona_count": group.selected_unique_persona_count,
                "second_round_used": group.second_round_used,
                # 投影 2A 的结果，不在这里重跑摘要。
                "candidate_id_digest": payloads.group_candidate_digests[group.name],
            }
            for group in build.selection_groups
        },
        "occurrence_count_distribution": distribution,
        "max_occurrence_count": max(int(key) for key in distribution) if distribution else 0,
        "contains_source_text": False,
        "private_payload_location": PRIVATE_PAYLOAD_LOCATION_V1,
    }


# ---------------------------------------------------------------------------
# §5 annotation preview.0
# ---------------------------------------------------------------------------

ANNOTATION_STATE_SCHEMA_VERSION_V1 = "a3_mc_annotation_state_v0.1"


def build_annotation_preview0_v1(bundle: BundleIdentity) -> dict[str, Any]:
    """冻结的 `BundleIdentity` → annotation preview.0 payload（纯内存）。

    **输入只有 identity。** preview.0 在 PR3 时刻的业务状态完全确定：尚未摄入任何人工
    决策，四态里三个恒为 0，`pending` 等于批次总数。收 build / payloads / manifest 只会
    多出可分叉的事实源，而 `#37` §5.2 恰恰要求这三个 binding 字段与公开 manifest
    **完全一致**。

    `source_annotation_complete` 按 `#37` §5.2 的**通用不变量**派生
    （`complete == (pending == 0)`），不是硬编码 `False`。

    **`batch_total_candidate_count == 0` 是未冻结缺口。** 那时通用不变量给出 `true`，而
    §5 的 preview.0 schema 示例写死 `false`，两条只在 `total > 0` 时一致。这里不替合同
    挑边：派生写法在全部合法非空输入上同时满足两条，真实批次必然非空。要定义空批次
    语义需要先改 `#37`，不是在这里顺手裁。

    `covers_full_batch` / `covered_candidate_count` **不进顶层**（`#37` §5.1）：它们描述的
    是某个 `completed_decisions.json` 的覆盖范围，属于**输入 decision 文件的属性**；
    annotation state 是整批的公共状态快照，天然统计全部候选。也正因为 preview.0 没有
    来源文件，`source_decision_artifact` 是 `None` 而**不是** `{}`——空对象等于声称
    「有来源、只是内容空」，那是合同要消灭的中间状态。

    不含任何时间戳（`#37` §5.1）：否则同一输入重复生成不会保持相同字节。
    """
    total = bundle.total_candidate_count
    counts = {
        "human_confirmed": 0,
        "rejected": 0,
        "unsupported": 0,
        "pending": total,
    }
    return {
        "annotation_state_schema_version": ANNOTATION_STATE_SCHEMA_VERSION_V1,
        "annotation_state_version": "preview.0",
        "calibration_batch_version": bundle.calibration_batch_version,
        # artifact_serialization_version 不属于 bundle identity domain：它描述「四类
        # artifact 如何变成 bytes」，由序列化合同自己提供。
        "artifact_serialization_version": "calibration_artifact_json_bytes_v1",
        "batch_bundle_digest_version": bundle.batch_bundle_digest_version,
        "private_batch_bundle_sha256": bundle.private_batch_bundle_sha256,
        "batch_total_candidate_count": total,
        "source_decision_artifact": None,
        "source_decision_counts": counts,
        "source_annotation_complete": counts["pending"] == 0,
    }
