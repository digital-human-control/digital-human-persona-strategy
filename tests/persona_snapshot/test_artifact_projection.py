"""进仓库/PR 的 manifest 投影：白名单构造，不是「复制后删几个字段」（`#10` Phase 1）。

## 为什么必须是构造

`persona_snapshot_manifest` 里同时住着可公开的版本号/计数，和 `AGENTS.md` §3 明令禁止
进仓库的东西（`persona_id` 明文、逐条 ID 列表）。「复制后删几个字段」在 manifest 长出
新字段时会把它**合法**带出去——删除白名单对新字段是沉默的。

## 每个冻结键都必须被分类

白名单 ∪ 排除登记 = `MANIFEST_KEYS_V1`，双向精确相等。少了这条，新增一个字段既不在
白名单也不在排除表时不会有任何东西报错，而「没被分类」读起来跟「已确认可公开」一样。

## 具名执行者

`AGENTS.md` §3 是一条声明。声明没有执行者时，下游任何一个合规的白名单都会把嵌套正文
带出去——这在本仓库已经有过实例。所以边界由这一个函数承担，并由反证证明删掉它会转红。
"""

from __future__ import annotations

import json

import pytest

from persona_snapshot.artifact_projection import (
    ARTIFACT_EXCLUDED_REASONS,
    ARTIFACT_SAFE_MANIFEST_KEYS,
    project_persona_snapshot_manifest_for_artifact,
)
from persona_snapshot.manifest import MANIFEST_KEYS_V1
from persona_snapshot.member_index import PersonaSnapshotContractError

PERSONA_A = "persona_synthetic_island_meteorologist"
PERSONA_B = "persona_synthetic_harbor_radio_operator"

MANIFEST = {
    "persona_snapshot_manifest_version": "persona_snapshot_manifest_v1",
    "persona_snapshot_version": "0.1.0-preview.1",
    "persona_snapshot_release_stage": "preview",
    "persona_schema_version": "0.1.0",
    "persona_compiler_version": "persona_compiler_v0.1.0",
    "persona_snapshot_serialization_version": "persona_snapshot_bytes_v1",
    "persona_yaml_bytes_version": "persona_yaml_bytes_v1",
    "canonical_member_index_version": "canonical_member_index_v1",
    "persona_snapshot_artifact_sha256": "0" * 64,
    "source_layer1_release_manifest": {
        "sha256": None, "unavailable_reason": "PRODUCER_NOT_IMPLEMENTED",
    },
    "source_calibration_manifest": {
        "sha256": None, "unavailable_reason": "PRODUCER_NOT_IMPLEMENTED",
    },
    "source_private_batch_bundle_sha256": "e" * 64,
    "source_completed_decisions_sha256": "f" * 64,
    "source_annotation_complete": False,
    "source_decision_counts": {
        "human_confirmed": 5, "rejected": 3, "unsupported": 1, "pending": 7,
    },
    "excluded_by_reason_counts": {
        "outside_release_scope": 0, "rejected": 3, "unsupported": 1, "pending": 7,
    },
    "release_scope": {
        "persona_ids": [PERSONA_B, PERSONA_A], "constraint_types": ["identity_fact"],
    },
    "included_personas": [PERSONA_B, PERSONA_A],
    "included_constraint_types": ["identity_fact"],
    "included_constraint_count": 5,
    "included_source_candidate_count": 5,
}


def test_每个冻结键都被分类():
    """白名单 ∪ 排除登记 = 冻结键集合，双向精确相等。"""
    assert set(ARTIFACT_SAFE_MANIFEST_KEYS) | set(ARTIFACT_EXCLUDED_REASONS) == set(
        MANIFEST_KEYS_V1
    )
    assert set(ARTIFACT_SAFE_MANIFEST_KEYS) & set(ARTIFACT_EXCLUDED_REASONS) == set()


def test_每条排除都带理由():
    assert all(
        isinstance(reason, str) and reason
        for reason in ARTIFACT_EXCLUDED_REASONS.values()
    )


def test_输出键集合与键序冻结():
    projected = project_persona_snapshot_manifest_for_artifact(MANIFEST)
    assert tuple(projected) == ARTIFACT_SAFE_MANIFEST_KEYS


def test_persona身份不出现在产物里():
    """具名执行者的实测：整段 JSON 里搜不到任何 persona_id。"""
    projected = project_persona_snapshot_manifest_for_artifact(MANIFEST)
    dumped = json.dumps(projected, ensure_ascii=False)
    assert PERSONA_A not in dumped
    assert PERSONA_B not in dumped
    assert "included_personas" not in projected
    assert "release_scope" not in projected


def test_版本与计数保留():
    projected = project_persona_snapshot_manifest_for_artifact(MANIFEST)
    assert projected["persona_snapshot_artifact_sha256"] == "0" * 64
    assert projected["source_decision_counts"] == MANIFEST["source_decision_counts"]
    assert projected["excluded_by_reason_counts"] == MANIFEST["excluded_by_reason_counts"]
    assert projected["included_constraint_count"] == 5


def test_来源引用保留():
    """单个 bundle / manifest 的**聚合**摘要，不是逐条哈希；去掉它公开产物就无法追溯来源。"""
    projected = project_persona_snapshot_manifest_for_artifact(MANIFEST)
    assert projected["source_private_batch_bundle_sha256"] == "e" * 64
    assert projected["source_completed_decisions_sha256"] == "f" * 64
    assert projected["source_calibration_manifest"]["unavailable_reason"] == (
        "PRODUCER_NOT_IMPLEMENTED"
    )


def test_未登记的顶层键fail_closed():
    payload = dict(MANIFEST)
    payload["constraint_ids"] = [f"{PERSONA_A}:identity_fact:background:0a1b2c3d4e5f"]
    with pytest.raises(PersonaSnapshotContractError):
        project_persona_snapshot_manifest_for_artifact(payload)


def test_缺少冻结键fail_closed():
    payload = dict(MANIFEST)
    del payload["persona_snapshot_version"]
    with pytest.raises(PersonaSnapshotContractError):
        project_persona_snapshot_manifest_for_artifact(payload)


@pytest.mark.parametrize(
    "field",
    ["source_layer1_release_manifest", "source_calibration_manifest"],
)
def test_来源引用里的未登记键fail_closed(field):
    payload = dict(MANIFEST)
    payload[field] = dict(payload[field])
    payload[field]["persona_id"] = PERSONA_A
    with pytest.raises(PersonaSnapshotContractError):
        project_persona_snapshot_manifest_for_artifact(payload)


@pytest.mark.parametrize(
    "field", ["source_decision_counts", "excluded_by_reason_counts"],
)
def test_计数里的未登记键fail_closed(field):
    payload = dict(MANIFEST)
    payload[field] = dict(payload[field])
    payload[field][PERSONA_A] = 1
    with pytest.raises(PersonaSnapshotContractError):
        project_persona_snapshot_manifest_for_artifact(payload)


def test_投影不共享嵌套对象():
    """返回的是新对象；调用方改动投影结果不得回写到原 manifest。"""
    projected = project_persona_snapshot_manifest_for_artifact(MANIFEST)
    projected["source_decision_counts"]["pending"] = 999
    assert MANIFEST["source_decision_counts"]["pending"] == 7
