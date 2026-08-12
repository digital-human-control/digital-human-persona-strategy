"""annotation preview.0 的产物合同（`#37` §5，`#24` PR3 RED-2C-2）。

## 输入只有冻结的 BundleIdentity

不收 `build`、不收 `payloads`、不收 manifest。preview.0 在 PR3 时刻的业务状态是完全
确定的：四态里三个恒为 0，`pending` 等于批次总数，来源 decision 文件尚不存在。多一个
输入就多一个可能分叉的事实源。

## 哨兵覆盖到哪里，说清楚

`private_batch_bundle_sha256` 与 `batch_total_candidate_count` 来自 identity，所以用
**重算不可能复现**的哨兵值证明它们是投影而不是重算（这条准则来自 2C-1 的实测教训：
「等于真实值」在重算实现下同样成立）。

`calibration_batch_version` 与 `batch_bundle_digest_version` 目前来自模块常量，与
manifest 共用同一个常量——那是同一个事实源，不是第二个，但也因此无法用哨兵证明。
`#37` §2.2 要求「两文件的 `calibration_batch_version` 完全相同」，那条检查属于
`build_bundle_identity_v1`（版本就在 wrapper 字节里），当前 2B 未实现；补上之后
identity 才能携带版本，哨兵才覆盖得全。**这是 2B 的合同漏项，单独一档补，不在这里
顺手改上一层。**

## 空批次是未冻结缺口

`#37` §5.2 的两条在 `batch_total_candidate_count == 0` 时互相矛盾：

    通用不变量   source_annotation_complete == (pending == 0)   → true
    schema 示例  "source_annotation_complete": false            → false

两者只在 `total > 0` 时一致。**本文件不测 total == 0**，也不让实现挑一边——那等于让一个
边界 fixture 替合同定义新语义。实现按通用不变量派生，因此在全部合法非空输入上两条都
成立。真实 PR3 批次必然非空，主路径不受影响。
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    build_annotation_preview0_v1,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    build_bundle_identity_v1,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)

from tests.evaluation.characterbench.calibration import frozen_key_orders as F
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)


@pytest.fixture
def bundle(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    payloads = build_private_batch_payloads_v1(build_calibration_core([]))
    return build_bundle_identity_v1(
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )


@pytest.fixture
def sentinel_bundle(bundle):
    """合法但明显 synthetic 的 identity。

    `"7" * 64` 不是任何真实字节的 SHA，13 不是任何真实批次的规模——硬编码 149、从
    manifest 读值、从 batch payload 重算，四种走样都会在这里露出来。
    """
    return dataclasses.replace(
        bundle, private_batch_bundle_sha256="7" * 64, total_candidate_count=13
    )


@pytest.fixture
def preview(bundle):
    return build_annotation_preview0_v1(bundle)


# ---------------------------------------------------------------- 键序

def test_top_level_key_order_is_frozen(preview):
    assert list(preview) == F.ANNOTATION_STATE_PREVIEW0_KEYS


def test_top_level_has_exactly_ten_keys(preview):
    assert len(preview) == 10


def test_source_decision_counts_key_order_is_frozen(preview):
    assert list(preview["source_decision_counts"]) == F.SOURCE_DECISION_COUNTS_KEYS


def test_source_decision_counts_has_exactly_four_keys(preview):
    """`#37` §5.2：四个键必须完整，不多不少。"""
    assert len(preview["source_decision_counts"]) == 4


# ---------------------------------------------------------------- 固定 schema 常量

def test_schema_and_state_versions(preview):
    assert preview["annotation_state_schema_version"] == "a3_mc_annotation_state_v0.1"
    assert preview["annotation_state_version"] == "preview.0"


def test_serialization_and_digest_version_constants(preview):
    assert preview["artifact_serialization_version"] == "calibration_artifact_json_bytes_v1"
    assert preview["batch_bundle_digest_version"] == "batch_bundle_digest_v1"
    assert preview["calibration_batch_version"] == "a3_mc_batch_v0.1"


def test_no_timestamp_field(preview):
    """`#37` §5.1：任何时间戳都会让同一输入重复生成不再保持相同字节。"""
    for banned in ("generated_at", "updated_at", "review_timestamp", "timestamp"):
        assert banned not in preview


# ---------------------------------------------------------------- t=0 状态

def test_source_decision_artifact_is_none(preview):
    """PR3 尚未摄入任何人工决策，没有合法来源 decision 文件。"""
    assert preview["source_decision_artifact"] is None


def test_source_decision_artifact_is_not_an_empty_object(preview):
    """`{}` 正是合同要消灭的「看起来存在、其实没来源」的中间状态。

    `is None` 已经排除 `{}`，但单独钉一条：空 dict 是最容易被「顺手补个占位」写出来的
    形态，失败信息应该直接说清楚它不合法，而不是只报 `None != {}`。
    """
    assert preview["source_decision_artifact"] != {}
    assert not isinstance(preview["source_decision_artifact"], dict)


def test_covers_full_batch_is_absent_from_the_top_level(preview):
    """`#37` §5.1：它描述的是 decision 文件的覆盖范围，属于**输入文件的属性**。

    annotation state 是整批的公共状态快照，天然统计全部候选；把 decision 文件的覆盖
    语义复制到顶层就是两个不同层次的概念混在一处。
    """
    assert "covers_full_batch" not in preview
    assert "covered_candidate_count" not in preview


def test_three_states_are_zero(preview):
    counts = preview["source_decision_counts"]
    assert counts["human_confirmed"] == 0
    assert counts["rejected"] == 0
    assert counts["unsupported"] == 0


def test_counts_are_real_ints_not_bools(preview):
    for value in preview["source_decision_counts"].values():
        assert type(value) is int


def test_source_annotation_complete_is_false(preview):
    """`#37` §5.2：`complete == (pending == 0)`；非空批次上 pending > 0，故为 false。

    注意**不是**硬编码 `False`——实现按通用不变量派生，见下一条。
    """
    assert preview["source_annotation_complete"] is False


def test_complete_flag_follows_the_general_invariant(preview):
    counts = preview["source_decision_counts"]
    assert preview["source_annotation_complete"] is (counts["pending"] == 0)


def test_counts_sum_to_the_batch_total(preview):
    """`#37` §5.2：四态之和 == `batch_total_candidate_count`。"""
    assert sum(preview["source_decision_counts"].values()) == preview[
        "batch_total_candidate_count"
    ]


# ---------------------------------------------------------------- identity 投影（哨兵）

def test_total_and_pending_project_the_identity(sentinel_bundle):
    """哨兵：total 13 必须一路透传到 `pending`。

    同时抓四种走样——硬编码 149、从 manifest 读值、从 batch payload 重算、以及沿用
    生产常量。真实值相等的断言抓不住其中任何一种。
    """
    preview = build_annotation_preview0_v1(sentinel_bundle)
    assert preview["batch_total_candidate_count"] == 13
    assert preview["source_decision_counts"]["pending"] == 13
    assert sum(preview["source_decision_counts"].values()) == 13
    assert preview["source_annotation_complete"] is False


def test_bundle_sha_projects_the_identity(sentinel_bundle):
    preview = build_annotation_preview0_v1(sentinel_bundle)
    assert preview["private_batch_bundle_sha256"] == "7" * 64


def test_real_identity_values_are_projected_too(preview, bundle):
    """哨兵之外再钉真实值，证明哨兵路径不是唯一被支持的路径。"""
    assert preview["private_batch_bundle_sha256"] == bundle.private_batch_bundle_sha256
    assert preview["batch_total_candidate_count"] == bundle.total_candidate_count


def test_preview_does_not_read_the_batch_payload(sentinel_bundle):
    """输入只有 identity：哨兵 identity 与任何真实 payload 都对不上，仍必须能产出。

    若实现偷偷去读 payload 或 manifest，这里会因为拿不到那些输入而失败。
    """
    assert build_annotation_preview0_v1(sentinel_bundle)["batch_total_candidate_count"] == 13
