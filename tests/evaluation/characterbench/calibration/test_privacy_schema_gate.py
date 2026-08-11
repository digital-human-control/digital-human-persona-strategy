"""公开产物的精确递归 schema（`#37` §10.1，`#24` PR3 RED-2D-1）。

## allowlist，不是黑名单

`#37` §10.1 要的是**每种产物的精确递归 schema**，不是「禁止字段清单」。黑名单的完整性
永远无法证明；allowlist 下多出任何一个键都会红，包括一个当前想不到的新字段。

manifest 与 preview 是**两套独立 schema**——batch manifest 明确不得含 annotation 状态。

## 固定字符串字段校验枚举/常量，不只校验类型

`contains_source_text is False`（`0` 不行）；`private_payload_location` 等于固定相对
路径；组名精确等于冻结七组；`target_rule` / `diversity_key` 来自冻结枚举。

## 必须按 schema 精确匹配，不按子串

`selected_unique_persona_count` 是**合法**键，含 `persona_` 子串。2C-1 里我就是用子串
扫描把它误判成泄漏（在一个正确的产物上转红）。这里保留一条测试把它钉死，防止有人把
精确键比对改回 `"persona" in key`。
"""
from __future__ import annotations

import re

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    build_annotation_preview0_v1,
    build_public_manifest_v1,
)
from evaluation.characterbench.calibration.io.privacy_gate import (
    assert_annotation_preview0_schema_v1,
    assert_public_manifest_schema_v1,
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

#: 测试自己的一份模式，不 import 生产的那个常量——两边同源时注入会一起变。
SHA_LIKE = re.compile(r"[0-9a-f]{64}")


@pytest.fixture
def artifacts(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    payloads = build_private_batch_payloads_v1(build)
    bundle = build_bundle_identity_v1(
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )
    return (
        build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA),
        build_annotation_preview0_v1(bundle),
    )


# ---------------------------------------------------------------- happy path

def test_real_manifest_passes(artifacts):
    manifest, _ = artifacts
    assert assert_public_manifest_schema_v1(manifest) is None


def test_real_preview_passes(artifacts):
    _, preview = artifacts
    assert assert_annotation_preview0_schema_v1(preview) is None


def test_selected_unique_persona_count_is_a_legal_key(artifacts):
    """2C-1 的假阳性钉成测试：合法键含 `persona_` 子串，精确比对才不会误伤。

    有人把精确键比对改成 `"persona" in key` 时，本条会在**正确**产物上转红。
    """
    manifest, _ = artifacts
    for group in manifest["selection_groups"].values():
        assert "selected_unique_persona_count" in group
    assert assert_public_manifest_schema_v1(manifest) is None


# ---------------------------------------------------------------- manifest allowlist

def test_extra_top_level_key_is_rejected(artifacts):
    """allowlist：多出**任何**键都红，哪怕它本身无害。"""
    manifest, _ = artifacts
    with pytest.raises(ValueError, match="顶层"):
        assert_public_manifest_schema_v1({**manifest, "harmless_note": "ok"})


def test_missing_top_level_key_is_rejected(artifacts):
    manifest, _ = artifacts
    trimmed = {k: v for k, v in manifest.items() if k != "max_occurrence_count"}
    with pytest.raises(ValueError, match="顶层"):
        assert_public_manifest_schema_v1(trimmed)


def test_top_level_key_order_is_part_of_the_schema(artifacts):
    manifest, _ = artifacts
    reordered = {k: manifest[k] for k in reversed(list(manifest))}
    assert reordered == manifest, "键序不同但内容相同时 dict 仍然相等"
    with pytest.raises(ValueError, match="顶层"):
        assert_public_manifest_schema_v1(reordered)


def test_batch_file_entry_must_have_exactly_three_keys(artifacts):
    manifest, _ = artifacts
    tampered = {**manifest, "batch_files": [
        {**manifest["batch_files"][0], "note": 1}, manifest["batch_files"][1],
    ]}
    with pytest.raises(ValueError, match="batch_files"):
        assert_public_manifest_schema_v1(tampered)


def test_selection_group_must_have_exactly_nine_keys(artifacts):
    manifest, _ = artifacts
    groups = dict(manifest["selection_groups"])
    name = next(iter(groups))
    groups[name] = {**groups[name], "extra": 1}
    with pytest.raises(ValueError, match="selection_group"):
        assert_public_manifest_schema_v1({**manifest, "selection_groups": groups})


def test_unknown_selection_group_name_is_rejected(artifacts):
    manifest, _ = artifacts
    groups = dict(manifest["selection_groups"])
    groups["batch2_mr9"] = groups.pop("batch2_mr4")
    with pytest.raises(ValueError, match="selection_group"):
        assert_public_manifest_schema_v1({**manifest, "selection_groups": groups})


def test_unknown_target_rule_is_rejected(artifacts):
    """`#37` §10.1：固定字符串字段校验**枚举**，不只校验类型。"""
    manifest, _ = artifacts
    groups = dict(manifest["selection_groups"])
    name = next(iter(groups))
    groups[name] = {**groups[name], "target_rule": "whatever_i_like"}
    with pytest.raises(ValueError, match="target_rule"):
        assert_public_manifest_schema_v1({**manifest, "selection_groups": groups})


def test_contains_source_text_zero_is_rejected(artifacts):
    """`is False`，不是 `not value`——`0` 必须被拒。"""
    manifest, _ = artifacts
    with pytest.raises(ValueError, match="contains_source_text"):
        assert_public_manifest_schema_v1({**manifest, "contains_source_text": 0})


def test_private_payload_location_must_be_the_frozen_constant(artifacts):
    manifest, _ = artifacts
    with pytest.raises(ValueError, match="private_payload_location"):
        assert_public_manifest_schema_v1({**manifest, "private_payload_location": "data/"})


def test_candidate_digest_list_is_rejected(artifacts):
    """只能是整组聚合摘要**单值**，不能退化成逐条 digest 列表。

    这挡的是「回退到公开 candidate_ids 列表」那个已被否决的设计的变体。
    """
    manifest, _ = artifacts
    groups = dict(manifest["selection_groups"])
    name = next(iter(groups))
    groups[name] = {**groups[name], "candidate_id_digest": ["a" * 64]}
    with pytest.raises(ValueError, match="candidate_id_digest"):
        assert_public_manifest_schema_v1({**manifest, "selection_groups": groups})


def test_a_legal_single_digest_is_accepted(artifacts):
    """上一条的可证伪前提：单值合法 SHA 必须通过，否则那条红得没有意义。"""
    manifest, _ = artifacts
    groups = dict(manifest["selection_groups"])
    name = next(iter(groups))
    groups[name] = {**groups[name], "candidate_id_digest": "a" * 64}
    assert assert_public_manifest_schema_v1({**manifest, "selection_groups": groups}) is None


def test_distribution_dynamic_numeric_keys_are_the_documented_special_case(artifacts):
    manifest, _ = artifacts
    ok = {**manifest, "occurrence_count_distribution": {"1": 3, "2": 5, "10": 1}}
    assert assert_public_manifest_schema_v1(ok) is None

    with pytest.raises(ValueError, match="occurrence_count_distribution"):
        assert_public_manifest_schema_v1(
            {**manifest, "occurrence_count_distribution": {"one": 3}}
        )


# ---------------------------------------------------------------- preview allowlist

def test_preview_extra_key_is_rejected(artifacts):
    _, preview = artifacts
    with pytest.raises(ValueError, match="顶层"):
        assert_annotation_preview0_schema_v1({**preview, "note": 1})


def test_preview_rejects_manifest_only_fields(artifacts):
    """两套独立 schema：manifest 独有字段混进 preview 必须红。"""
    _, preview = artifacts
    with pytest.raises(ValueError, match="顶层"):
        assert_annotation_preview0_schema_v1({**preview, "selection_groups": {}})


def test_preview_counts_must_have_exactly_four_keys(artifacts):
    _, preview = artifacts
    counts = {**preview["source_decision_counts"], "skipped": 0}
    with pytest.raises(ValueError, match="source_decision_counts"):
        assert_annotation_preview0_schema_v1({**preview, "source_decision_counts": counts})


def test_preview0_requires_a_null_source_decision_artifact(artifacts):
    _, preview = artifacts
    with pytest.raises(ValueError, match="source_decision_artifact"):
        assert_annotation_preview0_schema_v1({**preview, "source_decision_artifact": {}})


def test_preview_rejects_an_unknown_state_version(artifacts):
    _, preview = artifacts
    with pytest.raises(ValueError, match="annotation_state_version"):
        assert_annotation_preview0_schema_v1({**preview, "annotation_state_version": "final"})


def test_manifest_gate_rejects_a_preview_and_vice_versa(artifacts):
    """两个 gate 不得互相接受对方的产物——否则「两套独立 schema」名存实亡。"""
    manifest, preview = artifacts
    with pytest.raises(ValueError):
        assert_public_manifest_schema_v1(preview)
    with pytest.raises(ValueError):
        assert_annotation_preview0_schema_v1(manifest)


@pytest.mark.parametrize(
    "field, embed",
    [
        pytest.param("private_batch_bundle_sha256", lambda s: f"selected={s}", id="bundle_prefix"),
        pytest.param("private_batch_bundle_sha256", lambda s: f"{s}\n", id="bundle_trailing_lf"),
    ],
)
def test_sha_fields_use_fullmatch_not_search(artifacts, field, embed):
    """合法 SHA **嵌在更长串里**必须被拒。

    初版夹具里没有任何这种值，于是把 `fullmatch` 改成 `search` 的注入**零失败**——
    两者在当前输入上同解。这与 `#37` §6.2 记的 `occurrence_count_distribution` 同类：
    夹具没有区分度时，门禁看起来有牙齿其实没有。

    `"selected=<sha>"` 正是 §10.3 点名的形态；尾随换行则是 `$` 与 `fullmatch` 的经典
    差别（`$` 在末尾换行**之前**匹配）。
    """
    manifest, _ = artifacts
    embedded = embed(manifest[field])
    assert SHA_LIKE.search(embedded), "前提：串内确实含一个合法 SHA"
    assert not SHA_LIKE.fullmatch(embedded), "前提：整体不是合法 SHA"

    with pytest.raises(ValueError, match=field):
        assert_public_manifest_schema_v1({**manifest, field: embedded})


def test_group_digest_also_uses_fullmatch(artifacts):
    manifest, _ = artifacts
    groups = dict(manifest["selection_groups"])
    name = next(iter(groups))
    groups[name] = {
        **groups[name],
        "candidate_id_digest": f"selected={groups[name]['candidate_id_digest']}",
    }
    with pytest.raises(ValueError, match="candidate_id_digest"):
        assert_public_manifest_schema_v1({**manifest, "selection_groups": groups})
