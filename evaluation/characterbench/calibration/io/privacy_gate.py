"""公开产物的隐私门禁（`#37` §10）。

## 这是 verifier，不是 producer

本模块**独立重建**「允许公开的聚合投影」并与实际产物做精确相等比较。这里的重复计算
是**有意的安全冗余**，与 `#37` §3.1 禁止 manifest builder 自己重算摘要不是一回事：

    manifest builder   消费已冻结结果，不建立第二事实源
    privacy verifier   独立重建允许公开的投影，审计 builder 是否越界

producer 重算 = 制造第二事实源；verifier 重算 = 它存在的理由。

## allowlist，不是黑名单

`#37` §10.1 要的是每种产物的**精确递归 schema**。黑名单的完整性永远无法证明；
allowlist 下多出任何一个键都会被拒，包括当前想不到的新字段。

## 精确键比对，不用子串

`selected_unique_persona_count` 是合法键且含 `persona_`。改成 `"persona" in key` 会在
一个**正确**的产物上误判泄漏——这个假阳性在 2C-1 里真实发生过。

## 不 re-export

内部 validator，留在 `calibration/io/`，不进 `calibration.__init__`。测试直接测私有
helper 是有意的：每层门禁都要能独立证伪，不能靠上一层先失败来宣称自己也覆盖了。
"""
from __future__ import annotations

import re
from typing import Any

from ..build_calibration_set import SELECTION_GROUP_ORDER

SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")

PUBLIC_MANIFEST_KEYS_V1 = (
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
)

BATCH_FILE_ENTRY_KEYS_V1 = ("path", "sha256", "record_count")

SELECTION_GROUP_KEYS_V1 = (
    "batch", "diversity_key", "target_rule", "population_count",
    "semantic_group_count", "selected_count", "selected_unique_persona_count",
    "second_round_used", "candidate_id_digest",
)

#: `#37` §4：合法取值仅限这五种。`one_per_group_then_fill_to(N)` 带参数，单独用正则。
TARGET_RULES_V1 = frozenset({"all", "all_remaining_mr0", "one_per_group", "two_per_group"})
FILL_TO_RE = re.compile(r"one_per_group_then_fill_to\(\d+\)")

PREVIEW0_KEYS_V1 = (
    "annotation_state_schema_version", "annotation_state_version",
    "calibration_batch_version", "artifact_serialization_version",
    "batch_bundle_digest_version", "private_batch_bundle_sha256",
    "batch_total_candidate_count",
    "source_decision_artifact", "source_decision_counts",
    "source_annotation_complete",
)

SOURCE_DECISION_COUNTS_KEYS_V1 = ("human_confirmed", "rejected", "unsupported", "pending")

PRIVATE_PAYLOAD_LOCATION_V1 = "data/characterbench/calibration/"


def _require_exact_keys(payload: Any, expected: tuple[str, ...], where: str) -> None:
    """键集合与**顺序**都必须精确相等。

    顺序也是 schema：`calibration_artifact_json_bytes_v1` 用 `sort_keys=False`，重排会
    改变最终字节。`dict` 相等比较忽略键序，挡不住这件事。
    """
    if type(payload) is not dict:
        raise ValueError(f"{where} 必须是 dict，实得 {type(payload).__name__}")
    if tuple(payload) != expected:
        extra = sorted(set(payload) - set(expected))
        missing = sorted(set(expected) - set(payload))
        raise ValueError(
            f"{where} 的键不符合冻结 schema（多 {len(extra)} 少 {len(missing)}，"
            f"或顺序不符）: 多={extra} 少={missing}"
        )


def _require_sha256(value: Any, where: str) -> None:
    if type(value) is not str or not SHA256_HEX_RE.fullmatch(value):
        raise ValueError(f"{where} 必须是 64 位小写十六进制单值")


def assert_public_manifest_schema_v1(manifest: Any) -> None:
    """公开 batch manifest 的精确递归 schema（`#37` §10.1）。"""
    _require_exact_keys(manifest, PUBLIC_MANIFEST_KEYS_V1, "公开 manifest 顶层")

    if type(manifest["batch_files"]) is not list or len(manifest["batch_files"]) != 2:
        raise ValueError("batch_files 必须是恰好 2 项的 list")
    for index, entry in enumerate(manifest["batch_files"]):
        _require_exact_keys(entry, BATCH_FILE_ENTRY_KEYS_V1, f"batch_files[{index}]")
        _require_sha256(entry["sha256"], f"batch_files[{index}].sha256")
        if type(entry["record_count"]) is not int:
            raise ValueError(f"batch_files[{index}].record_count 必须是 int")

    _require_sha256(manifest["private_batch_bundle_sha256"], "private_batch_bundle_sha256")

    groups = manifest["selection_groups"]
    if type(groups) is not dict or tuple(groups) != SELECTION_GROUP_ORDER:
        raise ValueError("selection_groups 必须是冻结七组，且按冻结顺序")
    for name, group in groups.items():
        _require_exact_keys(group, SELECTION_GROUP_KEYS_V1, f"selection_group[{name}]")
        if group["batch"] not in ("batch1", "batch2"):
            raise ValueError(f"selection_group[{name}].batch 取值非法")
        rule = group["target_rule"]
        if rule not in TARGET_RULES_V1 and not FILL_TO_RE.fullmatch(str(rule)):
            raise ValueError(f"selection_group[{name}].target_rule 不在冻结枚举中")
        # 单值聚合摘要。list 在这里必须炸——那是「公开逐条 digest」的退化形态。
        _require_sha256(group["candidate_id_digest"], f"selection_group[{name}].candidate_id_digest")

    distribution = manifest["occurrence_count_distribution"]
    if type(distribution) is not dict:
        raise ValueError("occurrence_count_distribution 必须是 dict")
    for key, value in distribution.items():
        # 动态数字字符串键是本 schema 唯一的键集合特例（`#37` §6.2）。
        if type(key) is not str or not key.isdigit() or type(value) is not int:
            raise ValueError("occurrence_count_distribution 只允许数字字符串键与 int 值")

    if manifest["contains_source_text"] is not False:
        raise ValueError("contains_source_text 必须是布尔假本身，不接受 0/''/None")
    if manifest["private_payload_location"] != PRIVATE_PAYLOAD_LOCATION_V1:
        raise ValueError("private_payload_location 必须等于冻结常量")


def assert_annotation_preview0_schema_v1(preview: Any) -> None:
    """annotation preview.0 的精确递归 schema（`#37` §10.1 / §5）。"""
    _require_exact_keys(preview, PREVIEW0_KEYS_V1, "preview.0 顶层")

    if preview["annotation_state_version"] != "preview.0":
        raise ValueError("annotation_state_version 必须是 preview.0")
    if preview["source_decision_artifact"] is not None:
        raise ValueError("preview.0 的 source_decision_artifact 必须是 null，不能是 {}")

    _require_exact_keys(
        preview["source_decision_counts"], SOURCE_DECISION_COUNTS_KEYS_V1,
        "source_decision_counts",
    )
    for key, value in preview["source_decision_counts"].items():
        if type(value) is not int:
            raise ValueError(f"source_decision_counts[{key}] 必须是 int（bool 明确排除）")

    _require_sha256(preview["private_batch_bundle_sha256"], "private_batch_bundle_sha256")
    if type(preview["batch_total_candidate_count"]) is not int:
        raise ValueError("batch_total_candidate_count 必须是 int")
    if preview["source_annotation_complete"] is not (
        preview["source_decision_counts"]["pending"] == 0
    ):
        raise ValueError("source_annotation_complete 必须等于 pending == 0")


# ---------------------------------------------------------------------------
# §10.2 隐私哨兵（第二道门）
# ---------------------------------------------------------------------------

#: `#37` §10.2 的五类哨兵，互不相似。名称 → 值。
#:
#: **只承诺原样泄漏。** `.lower()`、截断、拆成多段、base64/hex 编码都能绕过——这正是
#: 合同把它定为**第二道**门而不是唯一一道门的原因。不要为了「更安全」在这里加大小写
#: 折叠或编码探测：那会让本层与 §10.3 的结构扫描混成一个威胁模型，并引入合法内容的
#: 假阳性（`selected_unique_persona_count`、`candidate_id_digest` 都含敏感词）。
PRIVACY_SENTINELS_V1 = {
    "candidate_id": "cand:persona_LEAK_CHARACTER_deadbe:0123456789abcdef",
    "persona_id": "persona_LEAK_PERSONA",
    "character_name": "LEAK_CHARACTER_NAME",
    "source_fact_text": "LEAK_SOURCE_FACT_TEXT",
    "record_uid": "LEAK_RECORD_UID",
}


def assert_no_privacy_sentinels_v1(final_bytes: bytes) -> None:
    """最终 UTF-8 字节中不得原样出现五类哨兵（`#37` §10.2）。

    **只收字节，且只做子串包含。** 不 `json.loads`、不重序列化——重序列化会把「实际将被
    写出的那串字节」换成另一串，本层就不再是在检查真正落盘的东西。

    子串而非相等：`"selected=cand:persona_… (group=batch2_mr1)"` 这类拼接产生的诊断
    是最常见的泄漏形态，只比较完整值会全部漏过。

    只报**类别与数量**，不回显命中的正文——哨兵在合成环境里无害，但同一条消息在真实
    环境下会带着真实 ID 进日志。
    """
    if type(final_bytes) is not bytes:
        raise TypeError(
            f"哨兵门禁只接收最终字节，实得 {type(final_bytes).__name__}"
            "（静默 encode 会让调用方喂进未定稿的中间形态）"
        )

    hits = sorted(
        name
        for name, sentinel in PRIVACY_SENTINELS_V1.items()
        if sentinel.encode("utf-8") in final_bytes
    )
    if hits:
        raise ValueError(f"公开产物字节中出现隐私哨兵，命中 {len(hits)} 类: {hits}")


# ---------------------------------------------------------------------------
# §10.3 结构递归扫描（第三道门）
# ---------------------------------------------------------------------------

#: candidate ID 的形状。**用 `search` 而不是 `fullmatch`**：`"selected=cand:persona_…"`
#: 这类拼接子串会被 `fullmatch` 放过，而拼接正是诊断信息最常见的产生方式。
CANDIDATE_ID_SHAPE_RE = re.compile(r"cand:persona_[\w一-鿿]*_[0-9a-f]{6}:[0-9a-f]{16}")

#: `#37` §10.3 的禁止键名，**含单数形式**——单数是最容易漏的那一半。
FORBIDDEN_PUBLIC_KEYS_V1 = frozenset({
    "mapping_candidate_id", "candidate_id", "candidate_ids", "candidate_hashes",
    "persona_id", "persona_ids", "character_name", "character_names",
    "source_fact_text", "raw_fact_text", "source_occurrences", "evidence",
    "record_uid", "record_uids",
})

#: 表面含 `candidate_id` 字样却合法的公开字段。它的**值**只能是单个聚合摘要。
AGGREGATE_DIGEST_KEY = "candidate_id_digest"


def _scan_node(node: object, path: str) -> None:
    if isinstance(node, str):
        if CANDIDATE_ID_SHAPE_RE.search(node):
            # 只报位置与类别，不回显命中的串——它就是要防止外泄的那个东西。
            raise ValueError(f"{path} 出现 candidate ID 形状的字符串")
        return
    if isinstance(node, dict):
        for key, value in node.items():
            # 键与值都要扫：candidate ID 完全可以被当作对象键使用。
            _scan_node(key, f"{path}.<key>")
            if key in FORBIDDEN_PUBLIC_KEYS_V1:
                raise ValueError(f"{path} 出现禁止键名: {key}")
            if key == AGGREGATE_DIGEST_KEY and isinstance(value, (list, tuple, dict, set)):
                # **只拒集合/逐条结构。** 值是不是合法 SHA 由 §10.1 的 schema 门禁管；
                # 在这里再写一份 SHA validator 会让两处各自漂移。初版写成
                # `not isinstance(value, str)` 越界拒掉了 int，实测撞红
                # test_legal_lookalike_keys_pass[candidate_id_digest]。
                raise ValueError(
                    f"{path}.{AGGREGATE_DIGEST_KEY} 必须是单个聚合摘要，"
                    f"不得是 {type(value).__name__} 这类逐条结构"
                )
            _scan_node(value, f"{path}.{key}")
        return
    if isinstance(node, (list, tuple)):
        for index, item in enumerate(node):
            _scan_node(item, f"{path}[{index}]")
        return
    # int / bool / None 等 JSON 标量：直接安全返回。**不做 str(node) 再正则**——
    # 字符串化会把某个对象 repr 里的内部字段当成公开内容扫描，既不稳定又扩大输入域。


def assert_no_structural_leak_v1(public_object: object) -> None:
    """公开对象的任意位置都不得出现结构性敏感信息（`#37` §10.3）。

    收 **decoded 对象**而不是最终字节：字节层的原样哨兵是第二道门（§10.2）的职责，
    本层管的是「即使不是哨兵，也不能出现的结构」。

    三件事：
    - 任意位置（dict 键、dict 值、list/tuple 元素、任意深度）不得有 candidate ID 形状的
      字符串。尤其**不得出现由 ID 形状字符串构成的 list**——那是「公开 candidate_ids
      列表」这个已被否决设计的退化形态，哨兵抓不到它（那时是真 ID 而非哨兵）。
    - 禁止键名按**精确键名**匹配，不按子串。`selected_unique_persona_count`、
      `candidate_id_digest` 都是合法键且含敏感词，子串匹配会杀掉真实 manifest。
    - `candidate_id_digest` 的值必须是单值，不得退化成逐条 digest 集合。
    """
    _scan_node(public_object, "public")


# ---------------------------------------------------------------------------
# §10.3 末：独立允许聚合投影（最强的一道门）
# ---------------------------------------------------------------------------
#
# **verifier 独立重算，与「producer 不得重算」不冲突。**
#
#     producer 重算   = 制造第二事实源
#     verifier 重算   = 它存在的理由
#
# 因此下面这段装配逻辑是**另写的一份**，不复用 generate_manifest 的任何 helper：复用
# 会让 producer 与 verifier 一起漂移，这道门就退化成一句同义反复。允许共用的只有已被
# 独立证伪过的低层原语与冻结常量。


def _independent_allowed_projection(build, bundle, pipeline_metadata) -> dict[str, Any]:
    """从上游 authority 重新构造允许公开的聚合对象。

    **不接收 actual manifest**：`{k: actual[k] for k in allowed}` 只是过滤器，不是审计。
    """
    from ..candidate_identity import candidate_id_digest_v1  # 已独立证伪的原语

    candidates = build.context.all_candidates
    counts: dict[int, int] = {}
    for candidate in candidates:
        counts[candidate.occurrence_count] = counts.get(candidate.occurrence_count, 0) + 1
    # 数值升序。verifier 若在这里写成字符串序，真实的 {1, 2} 上仍会与 producer 假一致
    # ——这正是合成 2/10 分布存在的理由。
    distribution = {str(key): counts[key] for key in sorted(counts)}

    return {
        "calibration_schema_version": "a3_mc_calibration_v0.2",
        "calibration_batch_version": bundle.calibration_batch_version,
        "github_issues": [24],
        **{name: pipeline_metadata[name] for name in PIPELINE_METADATA_FIELDS_V1},
        "selection_algorithm_version": "semantic_group_round_robin_v1",
        "candidate_id_digest_version": "candidate_id_digest_v1",
        "artifact_serialization_version": "calibration_artifact_json_bytes_v1",
        "batch_bundle_digest_version": bundle.batch_bundle_digest_version,
        "all_mr0_count": len([c for c in candidates if c.mapping_risk_tier == "MR0"]),
        "total_count": bundle.total_candidate_count,
        "batch_files": [
            {"path": f.path, "sha256": f.sha256, "record_count": f.record_count}
            for f in bundle.batch_files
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
                # 从私有 selected sequence **独立重算**，不取 producer 的结果。
                "candidate_id_digest": candidate_id_digest_v1(group.candidate_ids),
            }
            for group in build.selection_groups
        },
        "occurrence_count_distribution": distribution,
        "max_occurrence_count": max(counts) if counts else 0,
        "contains_source_text": False,
        "private_payload_location": PRIVATE_PAYLOAD_LOCATION_V1,
    }


PIPELINE_METADATA_FIELDS_V1 = (
    "input_sha256", "layer1_rule_version", "mapping_pipeline_version",
    "mapping_eligibility_version", "mapping_eligibility_record_schema_version",
    "mapping_risk_schema_version",
)


def _first_mismatch(actual: Any, expected: Any, path: str) -> str | None:
    """返回第一处不一致的**字段路径**。

    只报路径，**不回显值**——回显 actual/expected 会让这道门自己变成泄漏通道。
    """
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return f"{path}（类型不符）"
        if list(actual) != list(expected):
            extra = [k for k in actual if k not in expected]
            missing = [k for k in expected if k not in actual]
            return f"{path}（键集合或顺序不符：多 {len(extra)} 少 {len(missing)}）"
        for key in expected:
            found = _first_mismatch(actual[key], expected[key], f"{path}.{key}")
            if found:
                return found
        return None
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return f"{path}（长度不符）"
        for index, item in enumerate(expected):
            found = _first_mismatch(actual[index], item, f"{path}[{index}]")
            if found:
                return found
        return None
    if type(actual) is not type(expected) or actual != expected:
        return path
    return None


def assert_manifest_equals_allowed_projection_v1(
    manifest: Any, build: Any, bundle: Any, pipeline_metadata: Any
) -> None:
    """公开 manifest 必须**精确等于**独立重建的允许聚合投影（`#37` §10.3 末）。

    这是四层里最强的一道：前三层管「结构合法、格式合法、没有敏感结构」，本层管
    「每一个值都必须来自唯一允许的来源」。`selected_count` 改成另一个合法整数、
    `candidate_id_digest` 换成另一个合法 SHA——前三层全绿，只有这里能红。

    它不依赖黑名单的完整性：多一个合法字段、少一个合法字段同样不等。
    """
    expected = _independent_allowed_projection(build, bundle, pipeline_metadata)
    mismatch = _first_mismatch(manifest, expected, "manifest")
    if mismatch:
        raise ValueError(f"公开 manifest 与允许聚合投影不一致，首个不符字段: {mismatch}")
