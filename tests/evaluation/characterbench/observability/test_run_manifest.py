"""`run_manifest_v1` 的 envelope 校验（#42 一阶段）。

## 为什么顶层 schema 不含任何阶段字段

第一版草案把 `mapping_eligible` / `mapping_candidates` 直接写在顶层 `gates` 里。
那样 run manifest 从第一天起就只适用于 A3——每加一个阶段都要改顶层 schema。

改成通用 envelope + `stage_summary.payload`：顶层 12 个字段所有阶段统一，
阶段自己定义 `schema_id` / `schema_version` / `payload`。下面有一条测试专门
钉住「顶层不得出现阶段专属字段」。

## 错误必须是稳定 error_code

排障工具自己的报错如果是自由文本，第一件被破坏的就是可自动化。所有拒绝
路径都带 `error_code`，测试断言的是 code 不是消息文本。
"""
from __future__ import annotations

import copy

import pytest

from evaluation.characterbench.observability.run_manifest import (
    RUN_MANIFEST_VERSION,
    RunManifestError,
    validate_run_manifest,
)


def _valid() -> dict:
    """一份最小合法 manifest。合成占位符，刻意不仿真真实 ID 形状。"""
    return {
        "run_manifest_version": RUN_MANIFEST_VERSION,
        "run_id": "synthetic-run-a",
        "stage": "a3_layer1",
        "status": "success",
        "code": {"git_commit": "0123456789abcdef", "dirty": False},
        "contracts": {"mapping_pipeline_version": "4.17"},
        "inputs": [
            {"artifact_type": "synthetic_input", "sha256": "a" * 64, "record_count": 250}
        ],
        "outputs": [
            {"artifact_type": "synthetic_output", "sha256": "b" * 64, "record_count": 1882}
        ],
        "stage_summary": {
            "schema_id": "a3_layer1_run_summary",
            "schema_version": "v1",
            "payload": {"eligible": 241, "ineligible": 9},
        },
        "parent_run_ids": [],
        "warnings": [],
        "errors": [],
    }


def test_minimal_valid_manifest_passes():
    validate_run_manifest(_valid())


def test_rejects_non_object():
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest([1, 2, 3])
    assert e.value.error_code == "manifest_not_object"


@pytest.mark.parametrize("field", [
    "run_manifest_version", "run_id", "stage", "status", "code", "contracts",
    "inputs", "outputs", "stage_summary", "parent_run_ids", "warnings", "errors",
])
def test_rejects_missing_required_top_level_field(field):
    """12 个顶层字段全部必填。逐个删，逐个必须红——只测其中一两个的话，
    将来有人删掉别的字段不会被发现。"""
    m = _valid()
    del m[field]
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "missing_required_field"
    assert e.value.path == f"$.{field}"


def test_rejects_unsupported_schema_version():
    m = _valid()
    m["run_manifest_version"] = "pipeline_run_v99"
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "unsupported_manifest_version"


@pytest.mark.parametrize("bad", [1, 0, "true", "false", None, [], "yes"])
def test_dirty_must_be_strict_bool(bad):
    """`dirty` 必须是严格布尔。

    这条不是洁癖：`dirty` 决定一次运行能否作为 release evidence。写成 `1`
    或 `"false"` 时，任何 `if dirty:` 判断都会给出错误答案——`"false"` 是
    真值。宁可拒绝，也不静默接受一个会把脏运行认成干净运行的值。
    """
    m = _valid()
    m["code"]["dirty"] = bad
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "dirty_not_bool"


def test_accepts_both_bool_values():
    for v in (True, False):
        m = _valid()
        m["code"]["dirty"] = v
        validate_run_manifest(m)


@pytest.mark.parametrize("bad", ["", "xyz", "A" * 64, "a" * 63, "a" * 65, 123])
def test_rejects_malformed_sha256(bad):
    """64 位小写十六进制。大写会让同一份字节产出两种字符串表示，
    比较器就要开始做大小写归一化——那是把问题推给下游。"""
    m = _valid()
    m["inputs"][0]["sha256"] = bad
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "malformed_sha256"


def test_stage_summary_requires_schema_id_and_version_and_payload():
    for missing in ("schema_id", "schema_version", "payload"):
        m = _valid()
        del m["stage_summary"][missing]
        with pytest.raises(RunManifestError) as e:
            validate_run_manifest(m)
        assert e.value.error_code == "missing_required_field"
        assert e.value.path == f"$.stage_summary.{missing}"


def test_top_level_must_not_carry_stage_specific_fields():
    """顶层不得出现阶段专属字段。

    草案曾把 `gates.mapping_eligible` 直接放在顶层。这条钉住那个错误不会
    回来：阶段数据一律走 stage_summary.payload，否则每加一个阶段都要动
    顶层 schema。
    """
    m = _valid()
    m["gates"] = {"mapping_eligible": 241}
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "unknown_top_level_field"
    assert e.value.path == "$.gates"


def test_status_must_be_from_fixed_set():
    m = _valid()
    m["status"] = "kinda_worked"
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "invalid_status"


def test_validation_does_not_mutate_input():
    """校验器不得改写传进来的对象。比较器会把同一份 manifest 用于后续比对，
    校验顺手补默认值会让「两份 manifest 相同」的判断依赖调用顺序。"""
    m = _valid()
    before = copy.deepcopy(m)
    validate_run_manifest(m)
    assert m == before
