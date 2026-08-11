"""最终字节 → BatchFileIdentity → BundleIdentity（`#37` §1.4 / §8，`#24` PR3 RED-2B）。

## 这一档只证明一句话

**BundleIdentity 描述的是实际将被写出的两个文件的最终字节，而不是旁路统计对这两个
文件的推测。** 权威链固定为：

    2A batch payload
      ↓ calibration_artifact_json_bytes_v1
    final batch bytes
      ├─ sha256(final bytes)                 → file sha
      └─ json.loads(final bytes)
           ├─ decoded["record_count"]
           └─ len(decoded["records"])        → 两者必须相等
                ↓
         BatchFileIdentity × 2
                ↓ batch_bundle_digest_payload_v1
         sha256(payload)                     → private_batch_bundle_sha256

`json.loads()` **只用于交叉核对计数**，绝不能「decode → reserialize → hash」——那样
刚冻结的 artifact byte 合同就被绕掉了，文件身份会从字节身份降级成语义 JSON 身份。

## seam 不接收 sha256 与 record_count

两者都能从 bytes 自己推出。让调用方传进来等于主动制造第二事实源，而这个第二事实源
恰好就是本档要防的东西。

## 不测 Python 类型

不写 `type(x) is BundleIdentity`。实现用 frozen dataclass，但测试目标是**字段值与
不可变行为**，不是把某个 Python 类升级成外部合同。

## set 边界不在这里重复

那条属于 2A 的 selection-group → digest 投影边界。2B 收的是最终 batch bytes，不应该
再碰 candidate collection。
"""
from __future__ import annotations

import hashlib

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    BATCH_BUNDLE_PATHS_V1,
    batch_bundle_digest_payload_v1,
    build_bundle_identity_v1,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)


@pytest.fixture
def final_bytes(make_candidate, monkeypatch):
    """走完整生产路径产出两份最终字节，不手工拼 JSON。"""
    patch_context(monkeypatch, synthetic_context(make_candidate))
    payloads = build_private_batch_payloads_v1(build_calibration_core([]))
    return (
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )


@pytest.fixture
def bundle(final_bytes):
    return build_bundle_identity_v1(*final_bytes)


# ---------------------------------------------------------------- happy path

def test_two_file_identities_in_batch1_batch2_order(bundle):
    assert [identity.path for identity in bundle.batch_files] == list(BATCH_BUNDLE_PATHS_V1)


def test_file_sha_is_the_sha_of_the_final_bytes(bundle, final_bytes):
    """SHA 直接算传入的最终字节，不经过任何 decode/reserialize。"""
    for identity, raw in zip(bundle.batch_files, final_bytes):
        assert identity.sha256 == hashlib.sha256(raw).hexdigest()


def test_record_counts_match_the_actual_records(bundle, final_bytes):
    import json

    for identity, raw in zip(bundle.batch_files, final_bytes):
        decoded = json.loads(raw.decode("utf-8"))
        assert identity.record_count == len(decoded["records"])


def test_bundle_sha_is_the_sha_of_the_digest_payload(bundle):
    entries = [
        {
            "path": identity.path,
            "sha256": identity.sha256,
            "record_count": identity.record_count,
        }
        for identity in bundle.batch_files
    ]
    expected = hashlib.sha256(batch_bundle_digest_payload_v1(entries)).hexdigest()
    assert bundle.private_batch_bundle_sha256 == expected


def test_total_candidate_count_is_the_sum_of_file_counts(bundle):
    assert bundle.total_candidate_count == sum(
        identity.record_count for identity in bundle.batch_files
    )


def test_seam_takes_only_bytes(final_bytes):
    """seam 不接收 sha256 或 record_count——它们能从 bytes 推出，传进来就是第二事实源。"""
    import inspect

    parameters = inspect.signature(build_bundle_identity_v1).parameters
    assert len(parameters) == 2
    for name in parameters:
        assert "sha" not in name and "count" not in name, name
