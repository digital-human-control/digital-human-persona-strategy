"""manifest 与 preview.0 消费同一份冻结 identity（`#37` §8，`#24` PR3 RED-2C-3）。

## 三件不同的事

1. **三个 binding 字段来自 `BundleIdentity`**，不是各自读模块常量。
2. **两个 consumer 不重新进入 identity 计算链**——不调 `build_bundle_identity_v1`，
   不调 `batch_bundle_digest_payload_v1`。
3. **共享的是「值 authority」，不是同一个 Python 对象。** `#37` §8 明确：合同不要求
   两个消费者收到同一个实例，`is` 判等属于实现细节。

## 版本字段用「毒化 consumer 常量」，不用非法 sentinel

给 bundle 一个非法版本串（`a3_mc_batch_SENTINEL`）也能让测试转红，但那会要求生产对象
**接受非法状态**——将来若对版本合法值加严格校验，这种测试会反过来阻止收紧。

改成：identity 持**合法真实值**，把 consumer 模块里的对应常量 monkeypatch 成完全不同
的值。builder 若读常量就输出被毒化的值，若投影 identity 就输出真实值。这既能让当前
实现真正转红，又不要求任何非法状态存在。

## 不可证伪的部分先说清楚

`private_batch_bundle_sha256` 在合法 identity 域上，「投影」与「对 `batch_files` 精确
重算」输出恒等——黑盒断言区分不了。所以本文件证明的是**现有正式 API 不被重新调用**，
而不是「绝对没有任何重算」。真正的「整个 generation 只算一次」是调用计数性质，属于
2E orchestrator，那里才完全可观察。这与 `#37` §1.4 的 `ensure_ascii`、2B-3 的
`record_count` 取值来源属同一类合法输入域上的不可观察等价。
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import generate_manifest, serialize_batches
from evaluation.characterbench.calibration.io.generate_manifest import (
    build_annotation_preview0_v1,
    build_public_manifest_v1,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    build_bundle_identity_v1,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)

BINDING_FIELDS = (
    "calibration_batch_version",
    "batch_bundle_digest_version",
    "private_batch_bundle_sha256",
)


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
def poisoned_constants(monkeypatch):
    """把 consumer 模块里的两个版本常量换成完全不同的合法串。

    只毒化这两个。`annotation_state_schema_version`、`annotation_state_version`、
    `artifact_serialization_version` 本来就该由产物**自身**合同提供，不属于 bundle
    identity domain——把所有常量都设成陷阱会误伤它们。
    """
    # `raising=False`：投影实现下这两个名字**不该存在**于 consumer 模块（存在就意味着
    # 它还在读常量）。陷阱在名字缺席时无害，在有人把实现改回读常量时立刻咬住。
    monkeypatch.setattr(
        generate_manifest, "CALIBRATION_BATCH_VERSION_V1", "a3_mc_batch_v9.9",
        raising=False,
    )
    monkeypatch.setattr(
        generate_manifest, "BATCH_BUNDLE_DIGEST_VERSION_V1", "batch_bundle_digest_v9",
        raising=False,
    )


@pytest.fixture
def exploding_identity_api(monkeypatch):
    """identity 计算链的两个正式入口：调用即炸。

    patch 的是**定义处**而不是全局 `hashlib.sha256`——后者会把无关的哈希一起打掉，
    失败信息就不再只有一个含义。
    """
    def explode(*args, **kwargs):
        raise AssertionError("consumer 重新进入了 identity 计算链")

    monkeypatch.setattr(serialize_batches, "build_bundle_identity_v1", explode)
    monkeypatch.setattr(serialize_batches, "batch_bundle_digest_payload_v1", explode)


# ---------------------------------------------------------------- 来源证明（毒化常量）

def test_manifest_versions_come_from_the_identity_not_module_constants(
    assembled, poisoned_constants
):
    build, payloads, bundle = assembled
    manifest = build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)

    assert manifest["calibration_batch_version"] == bundle.calibration_batch_version
    assert manifest["batch_bundle_digest_version"] == bundle.batch_bundle_digest_version
    assert manifest["calibration_batch_version"] != "a3_mc_batch_v9.9"
    assert manifest["batch_bundle_digest_version"] != "batch_bundle_digest_v9"


def test_preview_versions_come_from_the_identity_not_module_constants(
    assembled, poisoned_constants
):
    _, _, bundle = assembled
    preview = build_annotation_preview0_v1(bundle)

    assert preview["calibration_batch_version"] == bundle.calibration_batch_version
    assert preview["batch_bundle_digest_version"] == bundle.batch_bundle_digest_version
    assert preview["calibration_batch_version"] != "a3_mc_batch_v9.9"
    assert preview["batch_bundle_digest_version"] != "batch_bundle_digest_v9"


def test_artifact_serialization_version_still_comes_from_its_own_contract(
    assembled, poisoned_constants
):
    """边界：这一项**不**属于 bundle identity domain，毒化不应影响它。

    没有这条，下一个人很容易把「binding 字段来自 identity」过度推广成「builder 不许读
    任何常量」，而 schema 版本、state 版本、序列化版本本来就该由产物自身合同提供。
    """
    build, payloads, bundle = assembled
    manifest = build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)
    preview = build_annotation_preview0_v1(bundle)

    assert manifest["artifact_serialization_version"] == "calibration_artifact_json_bytes_v1"
    assert preview["artifact_serialization_version"] == "calibration_artifact_json_bytes_v1"
    assert preview["annotation_state_version"] == "preview.0"
    assert not hasattr(bundle, "artifact_serialization_version")


def test_binding_values_track_a_synthetic_identity(assembled):
    """SHA 与 total 天然可以合法变化，直接用 synthetic identity 证明投影。"""
    build, payloads, bundle = assembled
    synthetic = dataclasses.replace(
        bundle, private_batch_bundle_sha256="7" * 64, total_candidate_count=13
    )

    manifest = build_public_manifest_v1(build, payloads, synthetic, PIPELINE_METADATA)
    preview = build_annotation_preview0_v1(synthetic)

    assert manifest["private_batch_bundle_sha256"] == "7" * 64
    assert manifest["total_count"] == 13
    assert preview["private_batch_bundle_sha256"] == "7" * 64
    assert preview["batch_total_candidate_count"] == 13
    assert preview["source_decision_counts"]["pending"] == 13


def test_a_legal_alternative_digest_version_is_carried_through(assembled):
    """用**合法的**下一版算法名，而不是畸形 sentinel——不要求生产对象接受非法状态。"""
    build, payloads, bundle = assembled
    future = dataclasses.replace(bundle, batch_bundle_digest_version="batch_bundle_digest_v2")

    assert build_public_manifest_v1(build, payloads, future, PIPELINE_METADATA)[
        "batch_bundle_digest_version"
    ] == "batch_bundle_digest_v2"
    assert build_annotation_preview0_v1(future)[
        "batch_bundle_digest_version"
    ] == "batch_bundle_digest_v2"


# ---------------------------------------------------------------- 不重新进入计算链

def test_manifest_does_not_re_enter_the_identity_chain(assembled, exploding_identity_api):
    build, payloads, bundle = assembled
    assert build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)


def test_preview_does_not_re_enter_the_identity_chain(assembled, exploding_identity_api):
    _, _, bundle = assembled
    assert build_annotation_preview0_v1(bundle)


def test_both_consumers_succeed_together_under_the_exploding_api(
    assembled, exploding_identity_api
):
    """一次 generation 里两个 consumer 依次构建，都不得触发那两个入口。"""
    build, payloads, bundle = assembled
    manifest = build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)
    preview = build_annotation_preview0_v1(bundle)
    assert manifest and preview


# ---------------------------------------------------------------- 跨 consumer 一致性

def test_manifest_and_preview_agree_on_every_binding_field(assembled):
    """交叉一致性。

    **它替代不了上面的来源证明**：两边同时错误地读同一个模块常量时，这一条照样全绿。
    保留它是因为它能抓住「只有一边被改坏」的情形。
    """
    build, payloads, bundle = assembled
    manifest = build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)
    preview = build_annotation_preview0_v1(bundle)

    for field in BINDING_FIELDS:
        assert manifest[field] == preview[field] == getattr(bundle, field), field


def test_neither_consumer_receives_the_other_artifact(assembled):
    """两个 builder 的调用链里都没有对方产物——preview 甚至不收 build/payloads。"""
    import inspect

    manifest_params = set(inspect.signature(build_public_manifest_v1).parameters)
    preview_params = set(inspect.signature(build_annotation_preview0_v1).parameters)

    assert not {"manifest", "preview", "preview0"} & manifest_params
    assert not {"manifest", "preview", "preview0"} & preview_params
    assert len(preview_params) == 1, "preview.0 只需要 identity"
