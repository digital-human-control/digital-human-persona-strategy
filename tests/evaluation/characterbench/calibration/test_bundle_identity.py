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


# ---------------------------------------------------------------- 行为合同（RED-2B-2）
#
# 下面这些红的性质与上面那批不同：seam 已经存在且 happy path 已绿，它们失败是因为
# **行为不对**，不是因为符号不存在。


@pytest.fixture
def payloads(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_private_batch_payloads_v1(build_calibration_core([]))


def test_declared_count_must_equal_actual_records(payloads):
    """`decoded["record_count"] != len(decoded["records"])` 必须立即失败。

    没有这一条，一个写错的 wrapper——`{"record_count": 58, "records": [...57 条...]}`
    ——仍会被合法写进 bundle identity，而那个数字要进公开 manifest 当承诺。

    这也是「identity 的 count 必须来自通过一致性检查后的实际 records 数，不能从旁路
    取值」的唯一可证伪点：检查在时两者恒等，谁也看不出用的是哪一个。
    """
    broken = dict(payloads.batch1)
    broken["records"] = broken["records"][:-1]          # 少一条，但 record_count 不改
    assert broken["record_count"] != len(broken["records"])

    with pytest.raises(ValueError, match="record_count"):
        build_bundle_identity_v1(
            calibration_artifact_json_bytes_v1(broken),
            calibration_artifact_json_bytes_v1(payloads.batch2),
        )


def test_declared_count_mismatch_is_checked_on_both_files(payloads):
    """两个文件都要查，不是只查第一个。"""
    broken = dict(payloads.batch2)
    broken["records"] = broken["records"][:-1]

    with pytest.raises(ValueError, match="record_count"):
        build_bundle_identity_v1(
            calibration_artifact_json_bytes_v1(payloads.batch1),
            calibration_artifact_json_bytes_v1(broken),
        )


def test_count_mismatch_error_does_not_echo_record_content(payloads):
    """异常消息只报类别与数量，不复述记录正文——它含 candidate ID 与角色 slug。"""
    broken = dict(payloads.batch1)
    broken["records"] = broken["records"][:-1]

    with pytest.raises(ValueError) as excinfo:
        build_bundle_identity_v1(
            calibration_artifact_json_bytes_v1(broken),
            calibration_artifact_json_bytes_v1(payloads.batch2),
        )
    message = str(excinfo.value)
    assert "cand:" not in message
    assert "persona_" not in message


# ---- 字节身份 ≠ 语义 JSON 身份 -----------------------------------------------

def test_file_identity_binds_bytes_not_decoded_json(payloads):
    """同一份 JSON、不同字节 → file sha 与 bundle sha 都必须不同。

    真实生产路径只会喂 canonical bytes，所以这个 synthetic case 存在的唯一目的是证明
    2B **没有**偷偷把字节合同降级成语义 JSON 合同——若实现写成
    `sha256(json.dumps(json.loads(raw), ...))`，两者会算出同一个 sha。
    """
    import json

    canonical = calibration_artifact_json_bytes_v1(payloads.batch1)
    same_json_other_bytes = (
        json.dumps(payloads.batch1, ensure_ascii=False, indent=4) + "\n"
    ).encode("utf-8")

    assert same_json_other_bytes != canonical, "前提：字节确实不同"
    assert json.loads(same_json_other_bytes) == json.loads(canonical), "前提：语义相同"

    batch2 = calibration_artifact_json_bytes_v1(payloads.batch2)
    first = build_bundle_identity_v1(canonical, batch2)
    second = build_bundle_identity_v1(same_json_other_bytes, batch2)

    assert first.batch_files[0].sha256 != second.batch_files[0].sha256
    assert first.private_batch_bundle_sha256 != second.private_batch_bundle_sha256
    assert first.batch_files[0].record_count == second.batch_files[0].record_count, (
        "两者计数相同——所以上面两条不等只可能来自字节，不可能来自计数"
    )


def test_swapping_the_two_files_changes_the_bundle_sha(payloads):
    """位置即身份：batch1/batch2 的字节互换后 bundle 摘要必须变。"""
    first_bytes = calibration_artifact_json_bytes_v1(payloads.batch1)
    second_bytes = calibration_artifact_json_bytes_v1(payloads.batch2)

    forward = build_bundle_identity_v1(first_bytes, second_bytes)
    swapped = build_bundle_identity_v1(second_bytes, first_bytes)
    assert forward.private_batch_bundle_sha256 != swapped.private_batch_bundle_sha256


# ---- 深不可变 ----------------------------------------------------------------

def test_bundle_top_level_fields_cannot_be_reassigned(bundle):
    with pytest.raises(Exception):
        bundle.total_candidate_count = 999
    with pytest.raises(Exception):
        bundle.private_batch_bundle_sha256 = "0" * 64


def test_batch_files_cannot_be_appended_or_replaced(bundle):
    with pytest.raises(AttributeError):
        bundle.batch_files.append(bundle.batch_files[0])
    with pytest.raises(Exception):
        bundle.batch_files = ()


def test_inner_file_identity_cannot_be_mutated(bundle):
    """深不可变：顶层冻住但内层可改，等于身份仍然可以被就地改写。"""
    with pytest.raises(Exception):
        bundle.batch_files[0].sha256 = "0" * 64
    with pytest.raises(Exception):
        bundle.batch_files[0].record_count = 0


def test_identity_survives_a_mutation_attempt_unchanged(bundle, final_bytes):
    """尝试改写之后值必须原封不动——只断言"抛异常"挡不住"先改再抛"。"""
    before = (
        bundle.batch_files[0].sha256,
        bundle.batch_files[0].record_count,
        bundle.private_batch_bundle_sha256,
        bundle.total_candidate_count,
    )
    for attempt in (
        lambda: setattr(bundle, "total_candidate_count", 999),
        lambda: setattr(bundle.batch_files[0], "sha256", "0" * 64),
    ):
        with pytest.raises(Exception):
            attempt()

    assert (
        bundle.batch_files[0].sha256,
        bundle.batch_files[0].record_count,
        bundle.private_batch_bundle_sha256,
        bundle.total_candidate_count,
    ) == before
    assert bundle.batch_files[0].sha256 == hashlib.sha256(final_bytes[0]).hexdigest()
