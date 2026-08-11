"""最强的一道门：公开 manifest 必须精确等于独立重建的允许聚合投影（`#37` §10.3 末，
`#24` PR3 RED-2D-4）。

## 它抓的是前三层都解决不了的那一类

    2D-1  结构必须长成允许的 schema
    2D-2  最终 bytes 不得原样带五类哨兵
    2D-3  任意 key/value/list 不得出现结构性敏感信息
    2D-4  即使结构与格式全合法，**每一个值也必须来自唯一允许的聚合投影**   ← 本文件

`selected_count` 改成另一个合法 int、`candidate_id_digest` 换成另一个合法 64 位小写
十六进制——前三层全绿，只有这一层能红。

## verifier 独立重算，与「producer 不得重算」不冲突

    producer 重算   = 制造第二事实源
    verifier 重算   = 它存在的理由

因此本层**不复用 producer 的装配 helper**。允许复用的只有已被独立证伪过的低层原语与
冻结常量（`candidate_id_digest_v1`、`SELECTION_GROUP_ORDER`、版本常量）；「怎么从 build
投影成公开 manifest」这段装配逻辑必须另写一份，否则 producer 与 verifier 会一起漂移。

## expected 不得以 actual 为输入

`expected = {k: actual[k] for k in allowed}` 只是过滤器，不是审计。expected 的每个业务值
都必须来自上游 authority。

## 只验 manifest

preview.0 允许承载的信息极少，2D-1 加 2C-2/2C-3 已经把它压死；真正需要「从私有侧独立
复算公开聚合」的只有 manifest。
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    SELECTION_GROUP_ORDER,
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    build_public_manifest_v1,
)
from evaluation.characterbench.calibration.io.privacy_gate import (
    assert_manifest_equals_allowed_projection_v1,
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


@pytest.fixture
def scene(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    payloads = build_private_batch_payloads_v1(build)
    bundle = build_bundle_identity_v1(
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )
    manifest = build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)
    return build, bundle, manifest


def check(scene, manifest=None, bundle=None, metadata=None):
    build, real_bundle, real_manifest = scene
    return assert_manifest_equals_allowed_projection_v1(
        manifest if manifest is not None else real_manifest,
        build,
        bundle if bundle is not None else real_bundle,
        metadata if metadata is not None else PIPELINE_METADATA,
    )


def with_group(manifest, name, **overrides):
    groups = dict(manifest["selection_groups"])
    groups[name] = {**groups[name], **overrides}
    return {**manifest, "selection_groups": groups}


# ---------------------------------------------------------------- happy path

def test_the_real_manifest_matches_the_independent_projection(scene):
    assert check(scene) is None


# ---------------------------------------------------------------- 合法但错误的值

def test_selected_count_off_by_one_is_rejected(scene):
    """值仍是合法 int，前三层全绿——只有精确相等能抓。"""
    _, _, manifest = scene
    tampered = with_group(manifest, "batch2_mr3", selected_count=manifest[
        "selection_groups"]["batch2_mr3"]["selected_count"] + 1)
    with pytest.raises(ValueError, match="selected_count"):
        check(scene, manifest=tampered)


def test_another_legal_digest_is_rejected(scene):
    """换成另一个格式完全合法的 64 位小写十六进制。"""
    _, _, manifest = scene
    tampered = with_group(manifest, "batch2_mr1", candidate_id_digest="a" * 64)
    with pytest.raises(ValueError, match="candidate_id_digest"):
        check(scene, manifest=tampered)


def test_wrong_batch_attribution_is_rejected(scene):
    """`auto_control` 属于 batch2；改成 batch1 时字段与取值都合法。"""
    _, _, manifest = scene
    tampered = with_group(manifest, "auto_control", batch="batch1")
    with pytest.raises(ValueError, match="auto_control"):
        check(scene, manifest=tampered)


def test_flipped_second_round_used_is_rejected(scene):
    _, _, manifest = scene
    current = manifest["selection_groups"]["batch2_mr4"]["second_round_used"]
    tampered = with_group(manifest, "batch2_mr4", second_round_used=not current)
    with pytest.raises(ValueError, match="second_round_used"):
        check(scene, manifest=tampered)


def test_another_legal_file_sha_is_rejected(scene):
    _, _, manifest = scene
    files = [dict(entry) for entry in manifest["batch_files"]]
    files[0]["sha256"] = "b" * 64
    with pytest.raises(ValueError, match="batch_files"):
        check(scene, manifest={**manifest, "batch_files": files})


def test_another_legal_total_count_is_rejected(scene):
    _, _, manifest = scene
    with pytest.raises(ValueError, match="total_count"):
        check(scene, manifest={**manifest, "total_count": manifest["total_count"] + 1})


def test_another_legal_distribution_is_rejected(scene):
    _, _, manifest = scene
    tampered = {**manifest, "occurrence_count_distribution": {"1": 99, "2": 1}}
    with pytest.raises(ValueError, match="occurrence_count_distribution"):
        check(scene, manifest=tampered)


# ---------------------------------------------------------------- 精确相等本身有牙齿

def test_a_missing_legal_field_is_rejected(scene):
    """2D-1 也能抓这条；留在这里是为了证明 exact equality 本身有牙齿。

    刻意**不先跑 2D-1**——split-layer 纪律：每道门各自证明自己。
    """
    _, _, manifest = scene
    trimmed = {k: v for k, v in manifest.items() if k != "max_occurrence_count"}
    with pytest.raises(ValueError):
        check(scene, manifest=trimmed)


def test_an_apparently_harmless_extra_field_is_rejected(scene):
    _, _, manifest = scene
    with pytest.raises(ValueError):
        check(scene, manifest={**manifest, "note": "harmless"})


# ---------------------------------------------------------------- 来源分叉

def test_projection_takes_file_identity_from_the_bundle_not_a_bypass(scene):
    """哨兵 identity：SHA 与 count 都是合法值，但与任何旁路推算出的值不同。

    若 verifier 自己从别处重拼 file entries，它算出的 expected 会与哨兵 bundle 不符，
    而 actual manifest（由同一个哨兵 bundle 产出）却是对的——于是这条会**误报**。
    它证明的是 verifier 自己也没有制造第二事实源。
    """
    build, bundle, _ = scene
    sentinel_files = tuple(
        dataclasses.replace(identity, sha256=f"{index:064x}")
        for index, identity in enumerate(bundle.batch_files)
    )
    sentinel = dataclasses.replace(
        bundle, batch_files=sentinel_files, private_batch_bundle_sha256="7" * 64
    )
    payloads = build_private_batch_payloads_v1(build)
    manifest = build_public_manifest_v1(build, payloads, sentinel, PIPELINE_METADATA)

    assert check((build, sentinel, manifest), bundle=sentinel) is None


def test_pipeline_metadata_authority_is_the_argument_not_the_context(scene):
    """`input_sha256` 只能来自显式传入的 metadata。"""
    build, bundle, _ = scene
    other = {**PIPELINE_METADATA, "input_sha256": "c" * 64}
    payloads = build_private_batch_payloads_v1(build)
    manifest = build_public_manifest_v1(build, payloads, bundle, other)

    assert check((build, bundle, manifest), metadata=other) is None
    with pytest.raises(ValueError, match="input_sha256"):
        check((build, bundle, manifest), metadata=PIPELINE_METADATA)


# ---------------------------------------------------------------- 分布键序（独立复算侧）

def test_verifier_orders_distribution_keys_numerically(make_candidate, monkeypatch):
    """verifier **自己**也必须按数值序，不能只靠 producer 正确。

    真实的 `{1: …, 2: …}` 上数值序与字符串序同解，两边即使一个数值序一个字符串序也会
    假一致。这里用 2/10 让二者可区分。
    """
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    payloads = build_private_batch_payloads_v1(build)
    bundle = build_bundle_identity_v1(
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )
    for index, candidate in enumerate(build.context.all_candidates):
        candidate.occurrence_count = 10 if index < 3 else 2

    manifest = build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)
    assert list(manifest["occurrence_count_distribution"]) == ["2", "10"]
    assert assert_manifest_equals_allowed_projection_v1(
        manifest, build, bundle, PIPELINE_METADATA
    ) is None

    lexical = {**manifest, "occurrence_count_distribution": {"10": 3, "2": 22}}
    with pytest.raises(ValueError, match="occurrence_count_distribution"):
        assert_manifest_equals_allowed_projection_v1(
            lexical, build, bundle, PIPELINE_METADATA
        )


# ---------------------------------------------------------------- 诊断不得成为泄漏通道

def test_mismatch_diagnostics_do_not_dump_the_objects(scene):
    """只报字段路径，不 dump actual/expected——否则 verifier 自己变成泄漏通道。"""
    _, _, manifest = scene
    tampered = with_group(manifest, "batch2_mr1", candidate_id_digest="a" * 64)
    with pytest.raises(ValueError) as excinfo:
        check(scene, manifest=tampered)
    message = str(excinfo.value)
    assert "cand:" not in message
    assert manifest["selection_groups"]["batch2_mr1"]["candidate_id_digest"] not in message
    assert len(message) < 300, "诊断应是一条字段路径，不是整个对象"


def test_verifier_does_not_call_the_producer(scene, monkeypatch):
    """verifier 的**独立性**必须自己被证明。

    实测：把 `_independent_allowed_projection` 换成直接调用 `build_public_manifest_v1`
    之后，上面全部 14 条仍然全绿——那时这道门退化成 `producer == producer` 的同义反复，
    什么都不审计。所有值相等的断言都无法发现这件事，因为两边本来就是同一个函数。

    唯一能抓住它的是「producer 入口调用即炸」：verifier 独立重建时不该碰它们。
    """
    from evaluation.characterbench.calibration.io import generate_manifest, serialize_batches

    def explode(*args, **kwargs):
        raise AssertionError("verifier 调用了 producer，投影不再独立")

    monkeypatch.setattr(generate_manifest, "build_public_manifest_v1", explode)
    monkeypatch.setattr(serialize_batches, "build_private_batch_payloads_v1", explode)

    assert check(scene) is None
