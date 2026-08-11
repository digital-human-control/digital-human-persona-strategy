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
from .serialize_batches import (
    CALIBRATION_BATCH_VERSION_V1,
    BundleIdentity,
    PrivateBatchPayloads,
)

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
        "calibration_batch_version": CALIBRATION_BATCH_VERSION_V1,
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
        "batch_bundle_digest_version": "batch_bundle_digest_v1",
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
