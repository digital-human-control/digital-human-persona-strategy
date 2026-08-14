"""三份原始字节 → 可信摄入的最终入口（`#24` PR4 RED-4G）。

## 与 4F 的区别就是信任边界

    4F   已解析 payload + 已读取批次 → 语义摄入
    4G   三份**原始字节** → 强制经过 4A 字节绑定 + 4B 严格重建 + 4F 语义摄入

因此本档最承重的两条**不是**「各档都被调用了」，而是：

    E4G-9   4F 不得在 4A 之前被调用
    E4G-10  4A 失败后，4B / 4F 一次都不得被调用

**未经密码学绑定的批次字节，不得进入语义 authority 路径。** 这是 4G 与此前所有组合层
真正不同的地方——前面各档的顺序问题只影响诊断质量，这里影响的是信任来源。

## 夹具用真实 writer 产出的字节

`build_private_batch_payloads_v1` → `calibration_artifact_json_bytes_v1`，
不手搓最小合法批次。本档是全链第一次真正的合成端到端，用手搓字节会让
「reader 能读真实 writer 的产出」这件事重新变成假设。

## 仍然不能声称的事

    能   decision artifact ↔ **所供**私有批次字节，内容绑定成立
    不能 所供批次字节就是外部正式发布、未经整体替换的 authentic release

攻击者同时替换批次字节与 decision 里的摘要时，本地 4G 完全自洽。
外部 release authority 属 `#32`（`LIMITATION-PR4-BATCH-RELEASE-AUTHENTICITY`）。
收口措辞只能是 **supplied-batch content binding verified**。
"""
from __future__ import annotations

import inspect
import json
import pathlib

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import decision_snapshot
from evaluation.characterbench.calibration.io.batch_reader import (
    read_private_calibration_batch,
)
from evaluation.characterbench.calibration.io.decision_snapshot import (
    DecisionArtifactError,
    IngestedDecisionSnapshot,
    ingest_completed_decision_artifact,
)
from evaluation.characterbench.calibration.io.ingestion import IngestionConsistencyError
from evaluation.characterbench.calibration.io.serialize_batches import (
    CALIBRATION_BATCH_VERSION_V1,
    build_bundle_identity_v1,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    OwnerAnnotation,
)
from evaluation.characterbench.calibration.validation import CalibrationValidationError
from evaluation.characterbench.wire_decode import WireDecodeError

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_decision_artifact_schema import (
    canonical_payload,
)
from tests.evaluation.characterbench.calibration.test_decision_graft_ingestion import (
    confirmed,
    entry,
)


@pytest.fixture
def batch_bytes(make_candidate, monkeypatch):
    """真实 builder → 真实 writer → 两份最终字节。"""
    patch_context(monkeypatch, synthetic_context(make_candidate))
    payloads = build_private_batch_payloads_v1(build_calibration_core([]))
    return (
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )


@pytest.fixture
def total(batch_bytes):
    return sum(read_private_calibration_batch(raw).record_count for raw in batch_bytes)


@pytest.fixture
def first_record(batch_bytes):
    return read_private_calibration_batch(batch_bytes[0]).envelopes[0].calibration_record


def artifact(batch_bytes, decisions, *, covered, total, full=False, **overrides) -> bytes:
    payload = canonical_payload(
        decisions=decisions,
        calibration_batch_version=CALIBRATION_BATCH_VERSION_V1,
        private_batch_bundle_sha256=build_bundle_identity_v1(
            *batch_bytes
        ).private_batch_bundle_sha256,
        covered_candidate_count=covered,
        batch_total_candidate_count=total,
        covers_full_batch=full,
    )
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def ingest(decision_bytes, batch_bytes):
    return ingest_completed_decision_artifact(
        decision_bytes,
        batch1_bytes=batch_bytes[0], batch2_bytes=batch_bytes[1], where="probe",
    )


@pytest.fixture
def one_decision(batch_bytes, first_record, total):
    return artifact(
        batch_bytes, [entry(first_record.mapping_candidate_id, confirmed(first_record))],
        covered=1, total=total,
    )


# ---------------------------------------------------------------------------
# 正向：全链
# ---------------------------------------------------------------------------

def test_the_full_chain_ingests_a_partial_snapshot(one_decision, batch_bytes, total):
    snapshot = ingest(one_decision, batch_bytes)
    assert type(snapshot) is IngestedDecisionSnapshot
    assert len(snapshot.records) == 1
    assert snapshot.records[0].annotation.decision is AnnotationDecision.HUMAN_CONFIRMED
    assert snapshot.coverage.covered_candidate_count == 1
    assert snapshot.coverage.batch_total_candidate_count == total
    assert snapshot.coverage.pending_count == total - 1


def test_an_empty_snapshot_over_real_bytes_is_legal(batch_bytes, total):
    snapshot = ingest(artifact(batch_bytes, [], covered=0, total=total), batch_bytes)
    assert snapshot.records == ()
    assert snapshot.coverage.pending_count == total


def test_the_result_is_the_object_returned_by_the_semantic_entry(
    one_decision, batch_bytes, monkeypatch,
):
    """4G 不得重建结果——唯一业务结果 authority 仍是 4F 的返回对象。"""
    produced = []
    real = decision_snapshot.ingest_completed_decision_snapshot

    def spy(payload, *, private_batches, where):
        result = real(payload, private_batches=private_batches, where=where)
        produced.append(result)
        return result

    monkeypatch.setattr(decision_snapshot, "ingest_completed_decision_snapshot", spy)
    assert ingest(one_decision, batch_bytes) is produced[0]


# ---------------------------------------------------------------------------
# 字节边界：薄，且不转述原始异常
# ---------------------------------------------------------------------------

def test_invalid_utf8_decision_bytes_fail_closed(batch_bytes):
    with pytest.raises(DecisionArtifactError):
        ingest(b"\xff\xfe not utf-8", batch_bytes)


def test_invalid_json_decision_bytes_fail_closed(batch_bytes):
    with pytest.raises(DecisionArtifactError):
        ingest(b"{not json", batch_bytes)


@pytest.mark.parametrize("bad", [b"\xff\xfe\x00", b'{"a": '])
def test_byte_boundary_failures_do_not_relay_the_core_message(bad, batch_bytes):
    """codec / JSON parser 的原始消息带偏移、行列与字节片段。

    decision 文件正文含 `evidence_span`——真实来源原文的精确子串。转述即泄漏。
    与 4B-3 对批次字节的边界政策相同。
    """
    with pytest.raises(DecisionArtifactError) as excinfo:
        ingest(bad, batch_bytes)
    message = str(excinfo.value)
    for fragment in ("line ", "column ", "char ", "byte", "0x", "position"):
        assert fragment not in message
    assert excinfo.value.__cause__ is None
    assert "probe" in message


def test_the_byte_boundary_is_not_a_second_schema_authority(batch_bytes, total):
    """字节边界只做 decode + json.loads，schema 仍归 RED-1。

    一份合法 JSON 但顶层键不对的 artifact，必须由 RED-1 的错误类型拒绝，
    而不是被字节边界顺手拦下。
    """
    bad = json.dumps({"decisions": []}).encode("utf-8")
    with pytest.raises(ValueError) as excinfo:
        ingest(bad, batch_bytes)
    assert not isinstance(excinfo.value, DecisionArtifactError)


# ---------------------------------------------------------------------------
# 4A 字节绑定：本档的核心
# ---------------------------------------------------------------------------

def test_a_semantically_identical_but_byte_different_batch_is_rejected(
    batch_bytes, first_record, total,
):
    """**最直接的一条 raw-byte binding 证明。**

    只把 batch1 重新序列化成带缩进的等价 JSON：`json.loads` 后对象完全相同，
    字节不同。摄入必须失败——若实现用 `sha256(json.dumps(json.loads(raw)))`，
    这条会绿，而那正是把文件身份降级成语义 JSON 身份。
    """
    decision = artifact(
        batch_bytes, [entry(first_record.mapping_candidate_id, confirmed(first_record))],
        covered=1, total=total,
    )
    reserialized = json.dumps(
        json.loads(batch_bytes[0].decode("utf-8")), ensure_ascii=False, indent=2,
    ).encode("utf-8")
    assert json.loads(reserialized) == json.loads(batch_bytes[0])
    assert reserialized != batch_bytes[0]

    with pytest.raises(ValueError):
        ingest(decision, (reserialized, batch_bytes[1]))


def test_a_false_declared_bundle_sha_is_rejected(batch_bytes, total):
    decision = artifact(
        batch_bytes, [], covered=0, total=total,
        private_batch_bundle_sha256="c" * 64,
    )
    with pytest.raises(ValueError) as excinfo:
        ingest(decision, batch_bytes)
    assert "private_batch_bundle_sha256" in str(excinfo.value)


def test_swapping_the_two_batches_is_rejected(batch_bytes, total):
    """路径标签按位置进摘要，交换两份字节会得到不同的 bundle SHA。"""
    decision = artifact(batch_bytes, [], covered=0, total=total)
    with pytest.raises(ValueError):
        ingest(decision, (batch_bytes[1], batch_bytes[0]))


def test_a_declared_batch_version_mismatch_is_rejected_at_the_identity_layer(
    batch_bytes, total,
):
    """4A 与 4F 各有一次 batch version 比对，两者**都要留**。

        4A   decision 声明 ↔ 所供 raw bytes 的绑定
        4F   decision 声明 ↔ 已解析批次域的一致性

    同一个事实在两个信任边界承担不同职责，与 `record_count` 的有意重复同族。
    本档因为 4A 先跑，这条由身份层拒绝——不能因此认为 4F 那条可以删。
    """
    decision = artifact(
        batch_bytes, [], covered=0, total=total,
        calibration_batch_version="a3_mc_batch_v0.2",
    )
    with pytest.raises(ValueError) as excinfo:
        ingest(decision, batch_bytes)
    assert "calibration_batch_version" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 顺序与 fail-stop：4G 与此前所有组合层真正不同的地方
# ---------------------------------------------------------------------------

def spy_chain(monkeypatch):
    """记录四档在生产路径上的调用顺序。"""
    order = []
    for name in ("assert_decision_artifact_top_level_schema_v1", "verify_bundle_binding_v1",
                 "read_private_calibration_batch", "ingest_completed_decision_snapshot"):
        real = getattr(decision_snapshot, name)

        def make(tag, func):
            def spy(*args, **kwargs):
                order.append(tag)
                return func(*args, **kwargs)
            return spy

        monkeypatch.setattr(decision_snapshot, name, make(name, real))
    return order


def test_the_production_call_order_is_frozen(one_decision, batch_bytes, monkeypatch):
    """schema < 4A binding < 4B reader < 4F semantic ingestion。

    **顶层 schema 出现两次，这是有意的。** 4G 必须先校验才能取到"已验证的声明"喂给
    4A，而 4A 又必须先于 4B；4F 自己也是公开入口，不能依赖调用方替它校验过。
    两处都不可删——与 `record_count` 的有意重复同族。删掉 4G 那次，4A 就会消费未经
    校验的裸 dict；删掉 4F 那次，直接调用 4F 的路径就失去顶层校验。
    """
    order = spy_chain(monkeypatch)
    ingest(one_decision, batch_bytes)
    assert order == [
        "assert_decision_artifact_top_level_schema_v1",     # 4G：为 4A 准备已验证声明
        "verify_bundle_binding_v1",
        "read_private_calibration_batch",
        "read_private_calibration_batch",
        "ingest_completed_decision_snapshot",
        "assert_decision_artifact_top_level_schema_v1",     # 4F：它自己也是公开入口
    ]


def test_the_schema_check_precedes_the_binding(one_decision, batch_bytes, monkeypatch):
    """把上一条里承重的那半句单独钉出来：**第一次 schema 校验严格早于 4A**。

    上一条整串相等，任何一处改动都会红，定位不到是哪条合同被违反。这条只管一件事——
    4A 消费的必须是已验证的声明，而不是裸 dict 里随手取的值。
    """
    order = spy_chain(monkeypatch)
    ingest(one_decision, batch_bytes)
    assert order.index("assert_decision_artifact_top_level_schema_v1") < order.index(
        "verify_bundle_binding_v1"
    )


def test_nothing_downstream_runs_after_a_binding_failure(batch_bytes, total, monkeypatch):
    """**fail-stop。**

    绑定失败后 reader 与语义摄入一次都不得被调用——未经绑定的批次字节不得进入语义
    authority 路径。只断言"最终抛异常"不够：先解析再补检查的实现同样会抛。
    """
    order = spy_chain(monkeypatch)
    decision = artifact(
        batch_bytes, [], covered=0, total=total, private_batch_bundle_sha256="d" * 64,
    )
    with pytest.raises(ValueError):
        ingest(decision, batch_bytes)
    assert order == [
        "assert_decision_artifact_top_level_schema_v1", "verify_bundle_binding_v1",
    ]


def test_nothing_downstream_runs_after_a_schema_failure(batch_bytes, monkeypatch):
    order = spy_chain(monkeypatch)
    with pytest.raises(ValueError):
        ingest(json.dumps({"decisions": []}).encode("utf-8"), batch_bytes)
    assert order == ["assert_decision_artifact_top_level_schema_v1"]


def test_the_binding_consumes_the_validated_declaration(one_decision, batch_bytes, monkeypatch):
    """4A 收到的声明值必须来自**已通过顶层校验**的 artifact。

    4A 不是「顺手也替 RED-1 验一下 SHA 格式」的替代入口。
    """
    seen = []
    real = decision_snapshot.verify_bundle_binding_v1

    def spy(**kwargs):
        seen.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(decision_snapshot, "verify_bundle_binding_v1", spy)
    ingest(one_decision, batch_bytes)
    declared = json.loads(one_decision.decode("utf-8"))
    assert seen[0]["declared_bundle_sha256"] == declared["private_batch_bundle_sha256"]
    assert seen[0]["declared_batch_version"] == declared["calibration_batch_version"]


def test_the_strict_reader_is_wired(one_decision, batch_bytes, monkeypatch):
    """4B 接线：不得自己 `json.loads` 批次字节再手工造 records。"""
    calls = []
    real = decision_snapshot.read_private_calibration_batch

    def spy(raw, **kwargs):
        calls.append(raw)
        return real(raw, **kwargs)

    monkeypatch.setattr(decision_snapshot, "read_private_calibration_batch", spy)
    ingest(one_decision, batch_bytes)
    assert calls == [batch_bytes[0], batch_bytes[1]]


# ---------------------------------------------------------------------------
# 4F 语义层仍然承重：4G 不是"只验 SHA 的包装器"
# ---------------------------------------------------------------------------

def test_a_business_invalid_decision_is_rejected_even_when_the_bytes_bind(
    batch_bytes, first_record, total,
):
    """三份字节全部合法、4A PASS、4B PASS，业务语义非法必须转红。"""
    bad = artifact(
        batch_bytes,
        [entry(first_record.mapping_candidate_id,
               confirmed(first_record, owner=OwnerAnnotation("other", "另一个实体")))],
        covered=1, total=total,
    )
    with pytest.raises(CalibrationValidationError):
        ingest(bad, batch_bytes)


def test_a_false_coverage_declaration_is_rejected_even_when_the_bytes_bind(
    batch_bytes, first_record, total,
):
    bad = artifact(
        batch_bytes, [entry(first_record.mapping_candidate_id, confirmed(first_record))],
        covered=2, total=total,
    )
    with pytest.raises(IngestionConsistencyError) as excinfo:
        ingest(bad, batch_bytes)
    assert "covered_candidate_count" in str(excinfo.value)


def test_a_duplicate_decision_is_rejected_even_when_the_bytes_bind(
    batch_bytes, first_record, total,
):
    bad = artifact(
        batch_bytes,
        [entry(first_record.mapping_candidate_id, confirmed(first_record))] * 2,
        covered=1, total=total,
    )
    with pytest.raises(IngestionConsistencyError):
        ingest(bad, batch_bytes)


# ---------------------------------------------------------------------------
# 签名合同：不留旁路
# ---------------------------------------------------------------------------

def test_the_signature_admits_no_bypass():
    """不收 `Path`、不收已解析批次、不收 authority index。

    多一个旁路参数，「字节绑定」就变成外层可选调用——4G 存在的唯一理由随之消失。
    """
    signature = inspect.signature(ingest_completed_decision_artifact)
    assert set(signature.parameters) == {
        "decision_bytes", "batch1_bytes", "batch2_bytes", "where",
    }
    positional = [
        name for name, p in signature.parameters.items()
        if p.kind is p.POSITIONAL_OR_KEYWORD
    ]
    assert positional == ["decision_bytes"]


@pytest.mark.parametrize("bad", ["decision.json", pathlib.Path("decision.json"), None, {}])
def test_non_bytes_inputs_fail_closed(bad, batch_bytes):
    with pytest.raises((DecisionArtifactError, TypeError)):
        ingest(bad, batch_bytes)


@pytest.mark.parametrize("position", [0, 1])
def test_non_bytes_batches_fail_closed(position, one_decision, batch_bytes):
    supplied = list(batch_bytes)
    supplied[position] = pathlib.Path("batch.json")
    with pytest.raises(WireDecodeError):
        ingest(one_decision, tuple(supplied))


# ---------------------------------------------------------------------------
# 边界：仍然不能声称 release authenticity
# ---------------------------------------------------------------------------

def test_a_consistently_replaced_bundle_still_passes(batch_bytes, total):
    """**`LIMITATION-PR4-BATCH-RELEASE-AUTHENTICITY` 的可执行形式。**

    把 batch1 的字节改掉（合法但不同），再把 decision 里的摘要改成新字节的摘要——
    4G 完全自洽地通过。这不是缺陷，是本档能力的准确边界：

        能   decision ↔ **所供**批次字节，内容绑定成立
        不能 所供字节就是外部正式发布、未经整体替换的 authentic release

    收口措辞只能是 supplied-batch content binding verified，外部 release authority 属 `#32`。
    把这条写成测试，是为了让将来任何"升级措辞"的改动必须先面对它。
    """
    replaced = json.dumps(
        json.loads(batch_bytes[0].decode("utf-8")), ensure_ascii=False, indent=4,
    ).encode("utf-8")
    swapped = (replaced, batch_bytes[1])
    decision = artifact(swapped, [], covered=0, total=total)
    assert ingest(decision, swapped).coverage.covered_candidate_count == 0
