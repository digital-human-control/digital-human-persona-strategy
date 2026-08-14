"""completed snapshot 的语义组合入口（`#24` PR4 RED-4F）。

## 这一档能声称什么

    给定**已读取**的目标私有批次与 completed-decision JSON payload，存在唯一生产语义
    入口，完成 schema → terminal → authority lookup → ownership → annotation graft →
    业务校验 → coverage 重算 → artifact 声明一致性验证。

## 不能声称什么

**`completed_decisions` artifact 已完成端到端可信摄入。** 还缺：

    原始 decision bytes
    4A raw-byte bundle identity
    4B batch reader
        → 4F

那是后续的 4G。本档入口的命名刻意是 `..._snapshot` 而不是 `..._artifact`，
就是为了让这个区别在调用点可见。

## 输入是 parsed batches，不是已建好的 index

让调用方传 index，「4C 是否真的走过」就重新变成调用方的责任，单一入口欠账没有减少。
入口自己建索引，4C 的接线才真正被本档承担。

## `calibration_batch_version` 的比对在这里，不在 RED-1

RED-1 的 docstring 写明该字段**刻意不与模块常量比对**：「目标批次由摄入层与批次比对」
（design §6.5:760）。本档是第一个同时握有 artifact 与 parsed batches 的位置，
那笔显式推迟到期了。少了它，一份声明 `v0.2` 的 decision 文件可以摄入 `v0.1` 的批次。

## 声明值的 authority 关系

    artifact 声明 ──验证过的声明──┐
                                  ├─ equality gate
    batch / decision 事实 ─重算──┘

三条都不行：忽略声明只返回派生值；用声明值驱动派生；从未经顶层校验的裸 dict 再读一次。
"""
from __future__ import annotations

import dataclasses
import inspect

import pytest

from evaluation.characterbench.calibration.io import (
    candidate_authority,
    decision_artifact,
    decision_coverage,
    decision_snapshot,
)
from evaluation.characterbench.calibration.io.batch_reader import PrivateBatchRead
from evaluation.characterbench.calibration.io.decision_coverage import SnapshotCoverage
from evaluation.characterbench.calibration.io.decision_snapshot import (
    IngestedDecisionSnapshot,
    ingest_completed_decision_snapshot,
)
from evaluation.characterbench.calibration.io.ingestion import IngestionConsistencyError
from evaluation.characterbench.calibration.schema import AnnotationDecision, HumanAnnotation
from evaluation.characterbench.calibration.validation import CalibrationValidationError
from evaluation.characterbench.wire_decode import WireDecodeError

from tests.evaluation.characterbench.calibration.test_candidate_authority_index import (
    CID_A,
    CID_B,
    CID_C,
    CID_MISSING,
    batch,
    record,
)
from tests.evaluation.characterbench.calibration.test_decision_artifact_schema import (
    canonical_payload,
)
from tests.evaluation.characterbench.calibration.test_decision_graft_ingestion import (
    confirmed,
    entry,
)


@pytest.fixture
def records():
    return record(CID_A), record(CID_B, batch="batch2"), record(CID_C, batch="batch2")


@pytest.fixture
def batches(records):
    rec_a, rec_b, rec_c = records
    return (
        batch("batch1", [("batch1_context_dependent", rec_a)]),
        batch("batch2", [("batch2_mr1", rec_b), ("batch2_mr2", rec_c)]),
    )


def payload(decisions, *, covered, total, full, **overrides):
    base = canonical_payload(
        decisions=decisions,
        covered_candidate_count=covered,
        batch_total_candidate_count=total,
        covers_full_batch=full,
    )
    base.update(overrides)
    return base


@pytest.fixture
def one_decision(records):
    """一条 decision 覆盖 3 条批次候选中的 1 条——阶段性摄入的常态。"""
    return payload([entry(CID_A, confirmed(records[0]))], covered=1, total=3, full=False)


def ingest(payload_, batches_):
    return ingest_completed_decision_snapshot(
        payload_, private_batches=batches_, where="probe",
    )


# ---------------------------------------------------------------------------
# 正向
# ---------------------------------------------------------------------------

def test_a_partial_snapshot_is_ingested(one_decision, batches):
    snapshot = ingest(one_decision, batches)
    assert type(snapshot) is IngestedDecisionSnapshot
    assert len(snapshot.records) == 1
    assert snapshot.records[0].annotation.decision is AnnotationDecision.HUMAN_CONFIRMED
    assert snapshot.coverage.covered_candidate_count == 1
    assert snapshot.coverage.pending_count == 2
    assert snapshot.coverage.covers_full_batch is False


def test_a_full_snapshot_is_ingested(records, batches):
    full = payload(
        [entry(CID_A, confirmed(records[0])),
         entry(CID_B, confirmed(records[1])),
         entry(CID_C, confirmed(records[2]))],
        covered=3, total=3, full=True,
    )
    snapshot = ingest(full, batches)
    assert snapshot.coverage.covers_full_batch is True
    assert snapshot.coverage.pending_count == 0
    assert snapshot.coverage.source_decision_counts[
        AnnotationDecision.PENDING.value
    ] == 0


def test_an_empty_snapshot_is_legal(batches):
    """阶段性摄入的边界：一条都还没审。"""
    snapshot = ingest(payload([], covered=0, total=3, full=False), batches)
    assert snapshot.records == ()
    assert snapshot.coverage.pending_count == 3


# ---------------------------------------------------------------------------
# 结果对象：不制造平行 authority
# ---------------------------------------------------------------------------

def test_the_result_shape_is_frozen():
    assert {f.name for f in dataclasses.fields(IngestedDecisionSnapshot)} == {
        "decision_schema_version", "calibration_batch_version",
        "private_batch_bundle_sha256", "batch_bundle_digest_version",
        "records", "coverage",
        # RED-4I 新增：decision artifact 的字节身份。只有 4G 能重算它，4F 这条入口
        # 从已解析 payload 开始，结构上拿不到——annotation state 产物据此拒绝由
        # 非字节级路径产出（见 test_annotation_state_artifact.py）。
        "decision_artifact_sha256",
    }


def test_the_result_does_not_restate_any_coverage_field():
    """`snapshot.covers_full_batch` 与 `snapshot.coverage.covers_full_batch` 不得并存。

    同一个生产事实存两份，调用方随后要回答「该信哪一个」——而两者漂移时没有任何东西
    会报错。coverage 结果对象直接嵌进来，不手抄。
    """
    snapshot_fields = {f.name for f in dataclasses.fields(IngestedDecisionSnapshot)}
    coverage_fields = {f.name for f in dataclasses.fields(SnapshotCoverage)}
    assert snapshot_fields & coverage_fields == set()


def test_metadata_is_projected_from_the_validated_payload(one_decision, batches):
    snapshot = ingest(one_decision, batches)
    for field in ("decision_schema_version", "calibration_batch_version",
                  "private_batch_bundle_sha256", "batch_bundle_digest_version"):
        assert getattr(snapshot, field) == one_decision[field]


def test_the_schema_version_is_projected_not_hardcoded(one_decision, batches, monkeypatch):
    """**sentinel authority test。**

    把模块常量与 payload 同时换成 sentinel：顶层校验照常通过，结果必须携带 sentinel。
    写死字面量的实现会返回旧值——这正是后续 `preview.N` / `final` 投影
    `source_decision_artifact` 时必须依赖的性质。
    """
    sentinel = "a3_mc_completed_decisions_vSENTINEL"
    monkeypatch.setattr(decision_artifact, "DECISION_SCHEMA_VERSION_V1", sentinel)
    one_decision["decision_schema_version"] = sentinel
    assert ingest(one_decision, batches).decision_schema_version == sentinel


# ---------------------------------------------------------------------------
# 接线：三个 4E 叶子 helper 必须真的在生产路径上
# ---------------------------------------------------------------------------

def test_derive_snapshot_coverage_is_wired(one_decision, batches, monkeypatch):
    calls = []
    real = decision_snapshot.derive_snapshot_coverage

    def spy(**kwargs):
        calls.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(decision_snapshot, "derive_snapshot_coverage", spy)
    ingest(one_decision, batches)
    assert len(calls) == 1
    assert calls[0]["batch_candidate_ids"] == frozenset({CID_A, CID_B, CID_C})


def test_the_result_carries_the_recomputed_object_itself(one_decision, batches, monkeypatch):
    """结果里的 coverage 必须**就是** `derive_snapshot_coverage` 的返回对象。

    这条是注入 E4F-8 逼出来的：把三个字段改成从 payload 的声明值重建后，全部用例照样
    绿——因为等式门禁刚刚证明了两者相等，"返回声明值"与"返回重算值"观测上完全等价。
    对象同一性是唯一能把它们分开的判据，而它守的是真正的合同：**结果携带的是重算事实，
    不是重新包装过的声明**。
    """
    produced = []
    real = decision_snapshot.derive_snapshot_coverage

    def spy(**kwargs):
        result = real(**kwargs)
        produced.append(result)
        return result

    monkeypatch.setattr(decision_snapshot, "derive_snapshot_coverage", spy)
    snapshot = ingest(one_decision, batches)
    assert snapshot.coverage is produced[0]


def test_counts_consistency_is_wired(one_decision, batches, monkeypatch):
    calls = []
    real = decision_snapshot.assert_snapshot_counts_consistent

    def spy(coverage, *, where):
        calls.append(coverage)
        return real(coverage, where=where)

    monkeypatch.setattr(decision_snapshot, "assert_snapshot_counts_consistent", spy)
    ingest(one_decision, batches)
    assert len(calls) == 1


def test_declaration_matching_is_wired(one_decision, batches, monkeypatch):
    calls = []
    real = decision_snapshot.assert_declared_coverage_matches

    def spy(declared, coverage, *, where):
        calls.append(declared)
        return real(declared, coverage, where=where)

    monkeypatch.setattr(decision_snapshot, "assert_declared_coverage_matches", spy)
    ingest(one_decision, batches)
    assert len(calls) == 1


@pytest.mark.parametrize("field,wrong", [
    ("covered_candidate_count", 2),
    ("batch_total_candidate_count", 4),
    ("covers_full_batch", True),
])
def test_a_false_declaration_fails_even_when_recomputation_is_correct(
    records, batches, field, wrong,
):
    """**最干净的一条 production wiring proof。**

    重算完全正确，只有 artifact 的声明是假的。没有接上比对的实现会绿——而那正是
    「文件里的三个数字完全不设防」的形态。
    """
    bad = payload([entry(CID_A, confirmed(records[0]))], covered=1, total=3, full=False)
    bad[field] = wrong
    with pytest.raises(IngestionConsistencyError) as excinfo:
        ingest(bad, batches)
    assert field in str(excinfo.value)


# ---------------------------------------------------------------------------
# 接线：上游各档在组合入口上的行为面
# ---------------------------------------------------------------------------

def test_an_unknown_top_level_key_is_rejected(one_decision, batches):
    """RED-1 接线。"""
    one_decision["unexpected_key"] = 1
    with pytest.raises(ValueError):
        ingest(one_decision, batches)


def test_a_missing_top_level_key_is_rejected(one_decision, batches):
    del one_decision["covers_full_batch"]
    with pytest.raises(ValueError):
        ingest(one_decision, batches)


def test_a_pending_decision_is_rejected_by_the_terminal_gate(records, batches):
    """RED-3 接线：格式良好的 `pending` 是最可能出现的真实错误文件。

    **必须断言是 terminal gate 拒的，不能只断言"报了个含 pending 的错"。** 注入 E4F-4
    暴露过这条的初版缺陷：绕过 4D 摄入后，counts 交叉核对会因为覆盖数对不上而报错，
    而它的措辞里恰好也有 `pending` 一词——测试于是为了错误的理由通过。
    与 E1-17 / E4D1P0-6 同一族。

    terminal gate 抛的是**裸** `ValueError`；摄入层语义失败抛的是它的子类
    `IngestionConsistencyError`。类型是这两者之间最硬的判别。
    """
    bad = payload([entry(CID_A, HumanAnnotation.pending())], covered=1, total=3, full=False)
    with pytest.raises(ValueError) as excinfo:
        ingest(bad, batches)
    assert type(excinfo.value) is ValueError
    assert not isinstance(excinfo.value, IngestionConsistencyError)
    message = str(excinfo.value)
    assert "终态" in message
    assert AnnotationDecision.PENDING.value in message


def test_a_duplicate_batch_candidate_is_rejected(records):
    """4C 接线：批次里出现重复候选，索引根本建不起来。

    与任何 decision 无关——错误实现若用 `{cid: entry}` 自己建索引（last-wins），
    这条会绿。
    """
    duplicated = (
        batch("batch1", [("batch1_context_dependent", records[0]),
                         ("batch1_context_dependent", records[0])]),
        batch("batch2", []),
    )
    with pytest.raises(WireDecodeError):
        ingest(payload([], covered=0, total=1, full=False), duplicated)


def test_an_unknown_decision_candidate_is_rejected(records, batches):
    """4C 接线的另一面：decision 引用批次里不存在的候选。"""
    bad = payload(
        [entry(CID_MISSING, confirmed(records[0]))], covered=1, total=3, full=False,
    )
    with pytest.raises(WireDecodeError):
        ingest(bad, batches)


def test_an_ownership_mismatch_is_rejected(records):
    """4D-1 接线：组被放进错误的私有批次文件。"""
    misplaced = (
        batch("batch1", [("batch2_mr1", records[0])]),
        batch("batch2", []),
    )
    with pytest.raises(IngestionConsistencyError):
        ingest(payload([], covered=0, total=1, full=False), misplaced)


def test_a_business_invalid_decision_is_rejected(records, batches):
    """4D-2 接线：terminal 合法、graft 成功，业务校验拒绝。"""
    from evaluation.characterbench.calibration.schema import OwnerAnnotation

    bad = payload(
        [entry(CID_A, confirmed(records[0], owner=OwnerAnnotation("other", "另一个实体")))],
        covered=1, total=3, full=False,
    )
    with pytest.raises(CalibrationValidationError):
        ingest(bad, batches)


def test_a_duplicate_decision_is_rejected(records, batches):
    """4E 接线：同一候选两条 decision。"""
    bad = payload(
        [entry(CID_A, confirmed(records[0])), entry(CID_A, confirmed(records[0]))],
        covered=1, total=3, full=False,
    )
    with pytest.raises(IngestionConsistencyError):
        ingest(bad, batches)


def test_the_authority_index_builder_is_wired(one_decision, batches, monkeypatch):
    calls = []
    real = decision_snapshot.build_candidate_authority_index

    def spy(*parsed):
        calls.append(len(parsed))
        return real(*parsed)

    monkeypatch.setattr(decision_snapshot, "build_candidate_authority_index", spy)
    ingest(one_decision, batches)
    assert calls == [2]


# ---------------------------------------------------------------------------
# calibration_batch_version：RED-1 显式推迟到本档
# ---------------------------------------------------------------------------

def test_an_artifact_targeting_another_batch_version_is_rejected(one_decision, batches):
    """一份声明其他批次版本的 decision 文件不得摄入当前批次。

    RED-1 刻意不拦这个字段（那样未来新批次版本会在错误的位置被拒），design §6.5:760
    把它交给摄入层。本档是第一个同时握有两边的位置。
    """
    one_decision["calibration_batch_version"] = "a3_mc_batch_v0.2"
    with pytest.raises(IngestionConsistencyError) as excinfo:
        ingest(one_decision, batches)
    assert "calibration_batch_version" in str(excinfo.value)


def test_two_batches_declaring_different_versions_are_rejected(records, one_decision):
    """两个私有批次文件自己就不是同一批次版本。"""
    mixed = (
        batch("batch1", [("batch1_context_dependent", records[0])]),
        dataclasses.replace(
            batch("batch2", [("batch2_mr1", records[1])]),
            calibration_batch_version="a3_mc_batch_v0.2",
        ),
    )
    with pytest.raises(IngestionConsistencyError):
        ingest(one_decision, mixed)


# ---------------------------------------------------------------------------
# 输入面
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [b"{}", "completed_decisions.json", None, []])
def test_the_payload_must_be_a_decoded_object(bad, batches):
    """不收 raw bytes、路径、manifest——那些属 4G。"""
    with pytest.raises((ValueError, TypeError)):
        ingest(bad, batches)


@pytest.mark.parametrize("bad", [b"{}", "batch1.json", None, {"records": []}])
def test_private_batches_must_be_parsed_reads(bad, one_decision):
    with pytest.raises((IngestionConsistencyError, WireDecodeError, TypeError)):
        ingest(one_decision, (bad,))


def test_the_entry_takes_no_previous_snapshot(one_decision, batches):
    """签名里可以有 4G 传入的字节身份，但**不得**有上一份 snapshot。"""
    parameters = set(inspect.signature(ingest_completed_decision_snapshot).parameters)
    assert parameters == {
        "payload", "private_batches", "where", "decision_artifact_sha256",
    }
    assert not {"previous", "previous_snapshot", "prior"} & parameters


# ---------------------------------------------------------------------------
# 过严正向控制
# ---------------------------------------------------------------------------

def test_the_bundle_sha256_is_not_cryptographically_verified_here(one_decision, batches):
    """**4A 的边界。**

    本档手里**没有** raw batch bytes，因此没有能力证明 `private_batch_bundle_sha256`
    真的对应所供批次字节。它只保留形状已验证的声明，真正的绑定由 4G 接 4A。

    这条声明的 SHA 与任何真实字节都不对应，摄入必须照常成功——顺手在这里"验证"
    它，只能验证成一个假的东西。
    """
    one_decision["private_batch_bundle_sha256"] = "b" * 64
    snapshot = ingest(one_decision, batches)
    assert snapshot.private_batch_bundle_sha256 == "b" * 64


def test_no_cross_snapshot_state_is_kept(records, batches, one_decision):
    """先摄入 3 条覆盖，再摄入 1 条覆盖——后者必须照常成功。

    LIMITATION-PR4-SNAPSHOT-MONOTONICITY：当前 schema 没有 previous artifact /
    chain authority，本档不得假装能证明快照单调递增。
    """
    ingest(payload(
        [entry(CID_A, confirmed(records[0])),
         entry(CID_B, confirmed(records[1])),
         entry(CID_C, confirmed(records[2]))],
        covered=3, total=3, full=True,
    ), batches)
    assert ingest(one_decision, batches).coverage.covered_candidate_count == 1


def test_no_files_are_written(one_decision, batches, tmp_path, monkeypatch):
    """纯内存：本档不落盘、不读盘。"""
    monkeypatch.chdir(tmp_path)
    ingest(one_decision, batches)
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# 模块边界
# ---------------------------------------------------------------------------

def test_the_module_reuses_production_authorities_rather_than_restating_them():
    """组合入口只 import 既有 authority，不自己实现任何一档的判断。"""
    for name, module in (
        ("build_candidate_authority_index", candidate_authority),
        ("derive_snapshot_coverage", decision_coverage),
        ("assert_snapshot_counts_consistent", decision_coverage),
        ("assert_declared_coverage_matches", decision_coverage),
    ):
        assert getattr(decision_snapshot, name) is getattr(module, name)
