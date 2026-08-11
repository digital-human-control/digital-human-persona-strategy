"""公开 manifest 的产物合同（`#37` §3 / §4，`#24` PR3 RED-2C-1）。

## 冻结产物，不冻结函数名

本文件断言的是 manifest **payload 的结构与取值来源**。builder 叫什么名字不是合同。

## 唯一事实源

`batch_files`、`private_batch_bundle_sha256`、`calibration_batch_version`、
`batch_bundle_digest_version` 全部**投影**自 2B 已冻结的 `BundleIdentity`；七组
`candidate_id_digest` 全部投影自 2A 按原始有序 selected IDs 算出的结果。

    CalibrationCoreBuild → 2A 有序 selected IDs → candidate_id_digest_v1 → 冻结值
                         → 2B 最终字节 → BundleIdentity → 冻结值
                                                            ↓
                                                    2C 只做投影

`#37` §3.1 点名禁止「从其他隐含状态另拼一份 entries」。同理，manifest 不得为了生成
自己又独立跑一遍 selection/digest 算法——那会产生「私有装配算法 A / 公开 manifest
算法 B」，当前数据上碰巧一致，规则一变就分叉。

## 隐私常量按常量校验

`contains_source_text` 用 `is False` 而不是 `not value`：后者会把 `0`、`""`、`None`、
空列表一并放过，而这个字段是隐私边界声明，取值必须是布尔假本身（`#37` §3.2）。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    SELECTION_GROUP_ORDER,
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    build_bundle_identity_v1,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    PRIVATE_PAYLOAD_LOCATION_V1,
    build_public_manifest_v1,
)

from tests.evaluation.characterbench.calibration import frozen_key_orders as F
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)

#: A1 运行的外部事实。manifest 是纯内存装配，这些值由 orchestrator（2E）负责取得并
#: 传入；builder 自己不读文件、不猜。
PIPELINE_METADATA = {
    "input_sha256": "0" * 64,
    "layer1_rule_version": "4.1",
    "mapping_pipeline_version": "4.17",
    "mapping_eligibility_version": "a3_in_v1",
    "mapping_eligibility_record_schema_version": "a1_mapping_eligibility_v0.1",
    "mapping_risk_schema_version": "a3_mc_v0.1",
}

ANNOTATION_STATE_FIELDS = {
    "annotation_state_schema_version", "annotation_state_version",
    "source_decision_artifact", "source_decision_counts",
    "source_annotation_complete", "human_confirmed", "rejected",
    "unsupported", "pending", "covers_full_batch", "covered_candidate_count",
}


@pytest.fixture
def assembled(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    payloads = build_private_batch_payloads_v1(build)
    bundle = build_bundle_identity_v1(
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )
    return build, payloads, bundle


@pytest.fixture
def manifest(assembled):
    build, payloads, bundle = assembled
    return build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)


def walk_keys(node):
    """递归收集全部 dict 键。"""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from walk_keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk_keys(item)


def walk_values(node):
    """递归收集全部字符串**值**。

    刻意不收键：`selected_unique_persona_count` 这个合法字段名里含 `persona_`，把键
    一起扫会让下面的泄漏断言在一个正确的产物上转红——那是假阳性，不是发现。
    """
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from walk_values(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk_values(item)


# ---------------------------------------------------------------- 顶层 22 键

def test_top_level_key_order_is_frozen(manifest):
    assert list(manifest) == F.PUBLIC_MANIFEST_KEYS


def test_top_level_has_exactly_twenty_two_keys(manifest):
    """比逐个点名缺失字段更强：多一个或少一个都会红。"""
    assert len(manifest) == 22


def test_schema_and_batch_versions(manifest, assembled):
    _, _, bundle = assembled
    assert manifest["calibration_schema_version"] == "a3_mc_calibration_v0.2"
    assert manifest["calibration_batch_version"] == "a3_mc_batch_v0.1"


def test_pipeline_metadata_is_passed_through_verbatim(manifest):
    for key, value in PIPELINE_METADATA.items():
        assert manifest[key] == value


def test_frozen_algorithm_version_names(manifest):
    assert manifest["selection_algorithm_version"] == "semantic_group_round_robin_v1"
    assert manifest["candidate_id_digest_version"] == "candidate_id_digest_v1"
    assert manifest["artifact_serialization_version"] == "calibration_artifact_json_bytes_v1"
    assert manifest["batch_bundle_digest_version"] == "batch_bundle_digest_v1"


def test_github_issues(manifest):
    assert manifest["github_issues"] == [24]


# ---------------------------------------------------------------- batch_files 是投影

def test_batch_files_project_the_frozen_bundle_identity(manifest, assembled):
    """逐字段等于 `BundleIdentity.batch_files`，不得另算 SHA/count。

    `#37` §3.1：另拼一份 entries 会让 manifest 展示的内容与实际参与摘要的输入分叉，
    而消费方无从发现。
    """
    _, _, bundle = assembled
    assert manifest["batch_files"] == [
        {
            "path": identity.path,
            "sha256": identity.sha256,
            "record_count": identity.record_count,
        }
        for identity in bundle.batch_files
    ]


def test_batch_file_entry_key_order_is_frozen(manifest):
    for entry in manifest["batch_files"]:
        assert list(entry) == F.BATCH_FILE_ENTRY_KEYS


def test_bundle_sha_comes_from_the_frozen_identity(manifest, assembled):
    _, _, bundle = assembled
    assert manifest["private_batch_bundle_sha256"] == bundle.private_batch_bundle_sha256


def test_total_count_agrees_with_the_identity_and_the_groups(manifest, assembled):
    _, _, bundle = assembled
    assert manifest["total_count"] == bundle.total_candidate_count
    assert manifest["total_count"] == sum(
        group["selected_count"] for group in manifest["selection_groups"].values()
    )


# ---------------------------------------------------------------- selection_groups

def test_selection_groups_is_an_object_keyed_by_group_name(manifest):
    assert isinstance(manifest["selection_groups"], dict)
    assert list(manifest["selection_groups"]) == list(SELECTION_GROUP_ORDER)


def test_each_group_has_the_nine_frozen_fields_in_order(manifest):
    for group in manifest["selection_groups"].values():
        assert list(group) == F.SELECTION_GROUP_KEYS


def test_group_batch_attribution(manifest):
    groups = manifest["selection_groups"]
    assert groups["batch1_context_dependent"]["batch"] == "batch1"
    for name in SELECTION_GROUP_ORDER[1:]:
        assert groups[name]["batch"] == "batch2", name


def test_candidate_digest_projects_the_2a_result(manifest, assembled):
    """七组摘要投影自 2A 按**原始有序 selected IDs** 算出的结果，不在这里重跑。"""
    _, payloads, _ = assembled
    for name, group in manifest["selection_groups"].items():
        assert group["candidate_id_digest"] == payloads.group_candidate_digests[name]


def test_candidate_digest_is_a_single_aggregate_string(manifest):
    """每组只能是一个聚合 SHA，不得出现 ID 列表或 per-ID 哈希。"""
    for group in manifest["selection_groups"].values():
        digest = group["candidate_id_digest"]
        assert type(digest) is str
        assert len(digest) == 64 and set(digest) <= set("0123456789abcdef")


def test_group_stats_agree_with_the_build(manifest, assembled):
    build, _, _ = assembled
    for group in build.selection_groups:
        published = manifest["selection_groups"][group.name]
        assert published["population_count"] == group.population_count
        assert published["selected_count"] == group.selected_count
        assert published["diversity_key"] == group.diversity_key
        assert published["target_rule"] == group.target_rule
        assert published["semantic_group_count"] == group.semantic_group_count
        assert published["second_round_used"] is group.second_round_used


# ---------------------------------------------------------------- 隐私

def test_contains_source_text_is_literally_false(manifest):
    """`is False`，不是 `not value`——后者会把 0/""/None/[] 一并放过。"""
    assert manifest["contains_source_text"] is False


def test_private_payload_location_is_the_frozen_constant(manifest):
    assert manifest["private_payload_location"] == "data/characterbench/calibration/"
    assert PRIVATE_PAYLOAD_LOCATION_V1 == "data/characterbench/calibration/"


def test_no_candidate_id_appears_anywhere(manifest):
    """公开 manifest 只发布聚合摘要——整份产物里不得出现任何 candidate ID。"""
    for text in walk_values(manifest):
        assert "cand:" not in text
        assert "persona_" not in text


@pytest.mark.parametrize("field", sorted(ANNOTATION_STATE_FIELDS))
def test_no_annotation_state_field_anywhere(manifest, field):
    """标注状态属于 preview.0 / PR4，不进 manifest——递归查，不只查顶层。"""
    assert field not in set(walk_keys(manifest))


# ---------------------------------------------------------------- occurrence 分布

def test_occurrence_count_distribution_uses_numeric_key_order(assembled):
    """assembly 层再验一次数值键序，用 10/2 这组能区分三种算法的合成分布。

    真实的 `{1: …, 2: …}` 上数值序、字符串序、首次出现序**三者同解**（`#37` §6.2），
    所以在真实数据上这条合同不可证伪。这里的 fixture 让三者互不相同：

        数值升序    ["2", "10"]   ← 合同
        字符串序    ["10", "2"]   ← 必须不同
        首次出现序  由构造顺序决定 ← 用「10 先出现」证明它不决定输出

    前面 primitive 层已经测过键序函数；这一条测的是 **manifest assembler 真的用了
    数值序**，而不是自己就地 `Counter` 一把。

    **在 build/payloads/bundle 都已冻结之后**才改 `occurrence_count`：这个字段同时受
    `CalibrationRecord` 的「occurrence_count == len(source_occurrences)」不变量约束，
    在建记录之前改会撞上那条真实校验（实测 `2 != 1`）。分布是从 context 派生的，改在
    装配之后既不动记录，也精确测到了本条想测的派生逻辑。
    """
    build, payloads, bundle = assembled
    for index, candidate in enumerate(build.context.all_candidates):
        candidate.occurrence_count = 10 if index < 3 else 2   # 10 先出现

    manifest = build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)

    distribution = manifest["occurrence_count_distribution"]
    assert list(distribution) == ["2", "10"]
    assert sorted(distribution) == ["10", "2"], "前提：字符串序确实不同，否则本条空转"
    assert manifest["max_occurrence_count"] == 10


def test_distribution_keys_are_strings_and_counts_are_ints(manifest):
    for key, value in manifest["occurrence_count_distribution"].items():
        assert type(key) is str
        assert type(value) is int


# ---------------------------------------------------------------- 投影 vs 重算
#
# 上面两条「等于 2A/2B 的值」在**重算**实现下也会通过：重算用的是同一套算法，当前
# 数据上必然得到同一个值。实测——把 manifest 里的 candidate digest 改成就地
# `sha256("\n".join(sorted(ids)))` 之后，585 条全绿。
#
# 所以要证明「投影」，必须喂一个**重算不可能复现**的哨兵值。这两条测的正是
# 「manifest 发布的是它收到的冻结值，而不是自己又算了一遍」。

def test_group_digest_is_published_verbatim_not_recomputed(assembled):
    """七组摘要必须原样发布收到的值。

    哨兵值刻意不是任何 ID 集合的真实 SHA——重算实现无论用什么算法都产不出它。
    """
    build, payloads, bundle = assembled
    sentinels = {
        group.name: f"{index:064x}" for index, group in enumerate(build.selection_groups)
    }
    tampered = payloads._replace(group_candidate_digests=sentinels)

    manifest = build_public_manifest_v1(build, tampered, bundle, PIPELINE_METADATA)

    for name, group in manifest["selection_groups"].items():
        assert group["candidate_id_digest"] == sentinels[name]


def test_batch_files_and_bundle_sha_are_published_verbatim_not_recomputed(assembled):
    """`batch_files` 与 bundle 摘要同理：发布的是 identity 里的值，不是重新 hash。

    没有这一条，一个「从最终字节重新算一遍 SHA」的实现会全绿——它当前必然算出同一个
    值，但那意味着 manifest 与 identity 是两个独立事实源。
    """
    import dataclasses

    build, payloads, bundle = assembled
    sentinel_files = tuple(
        dataclasses.replace(identity, sha256=f"{index:064x}")
        for index, identity in enumerate(bundle.batch_files)
    )
    tampered = dataclasses.replace(
        bundle,
        batch_files=sentinel_files,
        private_batch_bundle_sha256="f" * 64,
    )

    manifest = build_public_manifest_v1(build, payloads, tampered, PIPELINE_METADATA)

    assert [entry["sha256"] for entry in manifest["batch_files"]] == [
        identity.sha256 for identity in sentinel_files
    ]
    assert manifest["private_batch_bundle_sha256"] == "f" * 64
