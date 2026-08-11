"""`#37` §6.2 冻结的 17 组键序常量（`#24` PR3）。

## 为什么必须是字面量

`calibration_artifact_json_bytes_v1` 用 `sort_keys=False`，因此**每一层的键顺序都是
schema 的一部分**，直接进最终字节。`#37` §6.1 明确要求期望值是字面量列表，
**不得从被测对象动态生成**：

    # 被替换掉的自指写法（原 test_schema.py）
    assert list(payload) == ["occurrence_id", *occurrence.canonical_payload().keys()]

生产代码与期望值从同一个 `canonical_payload()` 取序，内部重排时两边一起变、测试仍绿——
它只钉住了 `occurrence_id` 排在第一位。同理，整字典相等断言也不冻结顺序：Python 字典
相等比较忽略键序。

## 本文件不是测试，是测试支持模块

没有 `test_` 前缀，pytest 不收集。断言在 `test_frozen_key_orders.py`。

## 17 组的分工

    1-8    PR2 已有类型的序列化输出       —— 现在就能断言
    9-16   PR3 新产物                     —— 随 RED-2 的装配层落地
    17     PR4 用（preview.0 中该字段为 null），`#37` 适用范围含 PR4，一并冻结

> **这些值取自 `#37` §6.2，不是从当前代码导出的。** 落地前已用 `f58ed1d` 的真实序列化
> 输出逐组核对过 1-8 组：dataclass 字段序与 `to_dict()` 实际输出**均逐项相符**。
> 若将来某组转红，先判断是合同变了还是代码漂移了，**不要顺手把常量改成代码的当前输出**
> ——那正是自指写法的翻版。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 1-8：PR2 已有类型

SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS = [
    "record_uid", "source_domain", "annotation_score",
    "semantic_support_review_pending", "source_fact_text", "segment_index",
    "raw_fact_text", "mapping_method", "mapping_confidence", "mapping_status",
    "context_dependent",
]                                                                        # 11

# `occurrence_id` 是**派生属性**，不在 canonical_payload 里（它不参与 dedup_key、
# mapping_candidate_id 或风险定级），但要作为普通字段写进私有批次供 evidence 回指。
SOURCE_OCCURRENCE_TO_DICT_KEYS = [
    "occurrence_id", *SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS,
]                                                                        # 12

CALIBRATION_RECORD_KEYS = [
    "mapping_candidate_id", "batch", "sampling_reason", "persona_id",
    "character_name", "mapping_risk_tier", "mapping_risk_flags",
    "rule_output", "source_occurrences", "annotation",
]                                                                        # 10

RULE_OUTPUT_KEYS = [
    "constraint_type_candidate", "subtype_candidate", "relation", "status",
    "subject", "value", "topic", "preferred_position", "mapping_method",
    "mapping_confidence", "mapping_status", "occurrence_count",
]                                                                        # 12

HUMAN_ANNOTATION_KEYS = [
    "decision", "matches_rule_output", "owner", "corrected_constraint",
    "evidence", "reviewer", "review_timestamp", "note",
]                                                                        # 8

OWNER_ANNOTATION_KEYS = ["role", "entity_name"]                          # 2

CORRECTED_CONSTRAINT_KEYS = [
    "constraint_type", "subtype", "relation", "status",
    "subject", "value", "topic", "preferred_position",
]                                                                        # 8

EVIDENCE_ANNOTATION_KEYS = ["occurrence_id", "evidence_span"]            # 2

# ---------------------------------------------------------------- 9-16：PR3 新产物

BATCH_WRAPPER_KEYS = [
    "calibration_batch_version", "batch_id", "record_count", "records",
]                                                                        # 4

RECORD_ENVELOPE_KEYS = ["selection_group", "calibration_record"]         # 2

BATCH_FILE_ENTRY_KEYS = ["path", "sha256", "record_count"]               # 3

SELECTION_GROUP_KEYS = [
    "batch", "diversity_key", "target_rule", "population_count",
    "semantic_group_count", "selected_count", "selected_unique_persona_count",
    "second_round_used", "candidate_id_digest",
]                                                                        # 9

PUBLIC_MANIFEST_KEYS = [
    "calibration_schema_version", "calibration_batch_version",
    "github_issues",
    "input_sha256", "layer1_rule_version", "mapping_pipeline_version",
    "mapping_eligibility_version", "mapping_eligibility_record_schema_version",
    "mapping_risk_schema_version",
    "selection_algorithm_version", "candidate_id_digest_version",
    "artifact_serialization_version", "batch_bundle_digest_version",
    "all_mr0_count", "total_count",
    "batch_files", "private_batch_bundle_sha256", "selection_groups",
    "occurrence_count_distribution", "max_occurrence_count",
    "contains_source_text", "private_payload_location",
]                                                                        # 22

ANNOTATION_STATE_PREVIEW0_KEYS = [
    "annotation_state_schema_version", "annotation_state_version",
    "calibration_batch_version", "artifact_serialization_version",
    "batch_bundle_digest_version", "private_batch_bundle_sha256",
    "batch_total_candidate_count",
    "source_decision_artifact", "source_decision_counts",
    "source_annotation_complete",
]                                                                        # 10

SOURCE_DECISION_COUNTS_KEYS = [
    "human_confirmed", "rejected", "unsupported", "pending",
]                                                                        # 4

# ---------------------------------------------------------------- 17：PR4 用

SOURCE_DECISION_ARTIFACT_KEYS = [
    "decision_schema_version", "sha256",
    "covers_full_batch", "covered_candidate_count",
]                                                                        # 4


# ---------------------------------------------------------------- 特例：动态键集合

def occurrence_count_distribution_keys(counts) -> list[str]:
    """`occurrence_count_distribution` 的期望键序：**按整数值升序**的数字字符串。

    这一组不能写成静态常量——键集合随输入的 `max_occurrence_count` 变化。但**顺序仍是
    合同**，必须断言，不能只断言键集合。

    `#37` §6.2 单列它的理由：键是**数字字符串**，`sort_keys=False` 下顺序取决于插入
    顺序。从 `Counter` 直接迭代得到的是**首次出现顺序**，不是数值升序——三种算法在
    当前固定输入的 `{1: 1803, 2: 79}` 上**恰好同解**，因此该缺陷在真实数据上不可见：

        数值升序      ["1", "2"]
        字符串序      ["1", "2"]
        首次出现序    ["1", "2"]

    合成 fixture 必须构造出三者互不相同的分布才有鉴别力，例如同时含 10 与 2：

        数值升序      ["2", "10"]      ← 合同要求
        字符串序      ["10", "2"]      ← 必须转红
        首次出现序    取决于构造顺序   ← 用反转输入证明它不能决定输出

    参数 `counts` 是 `{occurrence_count: 候选数}` 形态的映射；只读键。
    """
    return [str(k) for k in sorted(int(k) for k in counts)]


# ---------------------------------------------------------------- 自检用清单

#: 名称 → (常量, 文档记载的项数)。`test_frozen_key_orders.py` 用它做三件事：
#: 逐组核对项数、核对组内无重复、核对本文件确实冻结了 `#37` §6.2 的全部 17 组。
#: 写成显式清单而不是 `globals()` 扫描——后者会把将来新增的辅助变量一起卷进来，
#: 让「17 组」这个数字随手一改就失守，而它正是 `#37` §14 门禁清单点名的数字。
FROZEN_KEY_ORDERS = {
    "SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS": (SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS, 11),
    "SOURCE_OCCURRENCE_TO_DICT_KEYS": (SOURCE_OCCURRENCE_TO_DICT_KEYS, 12),
    "CALIBRATION_RECORD_KEYS": (CALIBRATION_RECORD_KEYS, 10),
    "RULE_OUTPUT_KEYS": (RULE_OUTPUT_KEYS, 12),
    "HUMAN_ANNOTATION_KEYS": (HUMAN_ANNOTATION_KEYS, 8),
    "OWNER_ANNOTATION_KEYS": (OWNER_ANNOTATION_KEYS, 2),
    "CORRECTED_CONSTRAINT_KEYS": (CORRECTED_CONSTRAINT_KEYS, 8),
    "EVIDENCE_ANNOTATION_KEYS": (EVIDENCE_ANNOTATION_KEYS, 2),
    "BATCH_WRAPPER_KEYS": (BATCH_WRAPPER_KEYS, 4),
    "RECORD_ENVELOPE_KEYS": (RECORD_ENVELOPE_KEYS, 2),
    "BATCH_FILE_ENTRY_KEYS": (BATCH_FILE_ENTRY_KEYS, 3),
    "SELECTION_GROUP_KEYS": (SELECTION_GROUP_KEYS, 9),
    "PUBLIC_MANIFEST_KEYS": (PUBLIC_MANIFEST_KEYS, 22),
    "ANNOTATION_STATE_PREVIEW0_KEYS": (ANNOTATION_STATE_PREVIEW0_KEYS, 10),
    "SOURCE_DECISION_COUNTS_KEYS": (SOURCE_DECISION_COUNTS_KEYS, 4),
    "SOURCE_DECISION_ARTIFACT_KEYS": (SOURCE_DECISION_ARTIFACT_KEYS, 4),
}

#: 第 17 组是 `occurrence_count_distribution_keys()`——它是函数不是常量，因此不在
#: 上面的映射里，而 `#37` §14 说的是「6.2 的 **17 组**键序常量」。这个 +1 显式写出来，
#: 免得有人数 `FROZEN_KEY_ORDERS` 得到 16 就以为漏了一组。
DYNAMIC_KEY_ORDER_GROUPS = 1
TOTAL_FROZEN_KEY_ORDER_GROUPS = len(FROZEN_KEY_ORDERS) + DYNAMIC_KEY_ORDER_GROUPS   # 17
