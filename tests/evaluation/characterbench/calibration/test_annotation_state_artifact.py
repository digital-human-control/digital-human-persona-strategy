"""preview.N / final 产物（`#24` PR4 RED-4I）。

## 这一档实现的是已冻结的规则，不是新设计

    `#37` §5      10 个顶层键与键序（`PREVIEW0_KEYS_V1`，生产已有）
    `#37` §5.1    `source_decision_artifact` 的四键（合同有、生产此前没有）
    `#37` §5.2    四条强制不变量
    design §7.2   preview.N 递增、`-final` 唯一、已发布产物不覆盖

因此本档的正确做法是 **import 既有 authority**，而不是照着合同再抄一份。
`test_the_name_template_agrees_with_the_pr3_constant` 把 PR4 的命名模板与 PR3 的
`ANNOTATION_PREVIEW0_LOGICAL_NAME` 绑在一起——两套命名一旦分叉，那条转红。

## 没有字节身份就不许产出

`source_decision_artifact.sha256` 是 decision **文件的字节 SHA**，只有 4G 能重算。
经 4F 直接摄入的 snapshot 该字段为 `None`，builder 在这里 fail closed。于是
「未经字节级摄入的路径不得产出公开冻结产物」成为一条可执行性质，而不是一句约定。

## final 由状态决定，不由调用方传参决定

否则调用方可以造出 `pending > 0` 却叫 `final` 的产物。四者在合法状态下一致：

    final ⇔ pending == 0 ⇔ covers_full_batch ⇔ source_annotation_complete
"""
from __future__ import annotations

import inspect
import json

import pytest

from evaluation.characterbench.calibration.io.annotation_state import (
    ANNOTATION_STATE_NAME_TEMPLATE_V1,
    SOURCE_DECISION_ARTIFACT_KEYS_V1,
    annotation_state_label_v1,
    annotation_state_logical_name_v1,
    assert_annotation_state_schema_v1,
    build_annotation_state_v1,
)
from evaluation.characterbench.calibration.io.decision_snapshot import (
    ingest_completed_decision_artifact,
    ingest_completed_decision_snapshot,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    ANNOTATION_STATE_SCHEMA_VERSION_V1,
)
from evaluation.characterbench.calibration.io.ingestion import IngestionConsistencyError
from evaluation.characterbench.calibration.io.prepare_release import (
    ANNOTATION_PREVIEW0_LOGICAL_NAME,
)
from evaluation.characterbench.calibration.io.privacy_gate import (
    PREVIEW0_KEYS_V1,
    SOURCE_DECISION_COUNTS_KEYS_V1,
    assert_annotation_preview0_schema_v1,
    assert_no_privacy_sentinels_v1,
    assert_no_structural_leak_v1,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    calibration_artifact_json_bytes_v1,
)

from tests.evaluation.characterbench.calibration import frozen_key_orders as F
from tests.evaluation.characterbench.calibration.test_artifact_ingestion import (  # noqa: F401
    artifact,
    batch_bytes,
    first_record,
    total,
)
from tests.evaluation.characterbench.calibration.test_decision_graft_ingestion import (
    confirmed,
    entry,
)


@pytest.fixture
def partial(batch_bytes, first_record, total):
    """一条 decision，批次还剩很多 pending —— preview.N 的常态。"""
    decision = artifact(
        batch_bytes, [entry(first_record.mapping_candidate_id, confirmed(first_record))],
        covered=1, total=total,
    )
    return ingest_completed_decision_artifact(
        decision, batch1_bytes=batch_bytes[0], batch2_bytes=batch_bytes[1], where="probe",
    ), decision


@pytest.fixture
def completed(batch_bytes, total):
    """整批覆盖 → final 的合法前提。"""
    from evaluation.characterbench.calibration.io.batch_reader import (
        read_private_calibration_batch,
    )

    records = [
        envelope.calibration_record
        for raw in batch_bytes
        for envelope in read_private_calibration_batch(raw).envelopes
    ]
    decision = artifact(
        batch_bytes,
        [entry(record.mapping_candidate_id, confirmed(record)) for record in records],
        covered=len(records), total=total, full=True,
    )
    return ingest_completed_decision_artifact(
        decision, batch1_bytes=batch_bytes[0], batch2_bytes=batch_bytes[1], where="probe",
    ), decision


def build(snapshot, sequence=1):
    return build_annotation_state_v1(snapshot, sequence=sequence, where="probe")


# ---------------------------------------------------------------------------
# 命名：与 PR3 同一套，且由状态决定
# ---------------------------------------------------------------------------

def test_the_name_template_agrees_with_the_pr3_constant():
    """PR4 的模板代入 `preview.0` 必须逐字等于 PR3 冻结的常量。

    两套命名一旦分叉，同一目录里会同时出现两种文件名形态，而 design §7.2 的
    「当前状态以最新一份为准」立刻失去可判定性。
    """
    assert ANNOTATION_STATE_NAME_TEMPLATE_V1.format(label="preview.0") == (
        ANNOTATION_PREVIEW0_LOGICAL_NAME
    )


@pytest.mark.parametrize("sequence,expected", [(1, "preview.1"), (2, "preview.2"), (17, "preview.17")])
def test_an_incomplete_state_is_named_by_its_ingestion_sequence(sequence, expected):
    assert annotation_state_label_v1(False, sequence, where="probe") == expected


def test_a_complete_state_is_named_final_regardless_of_sequence():
    """`-final` 按 design §7.2 唯一，不带序号。"""
    assert annotation_state_label_v1(True, 5, where="probe") == "final"


def test_the_label_is_decided_by_state_not_by_a_caller_flag():
    """签名里没有 `final=` —— 否则调用方能造出 pending > 0 却叫 final 的产物。"""
    parameters = set(inspect.signature(annotation_state_label_v1).parameters)
    assert parameters == {"complete", "sequence", "where"}
    assert "final" not in parameters


@pytest.mark.parametrize("bad", [0, -1, 1.0, True, "1", None])
def test_preview_sequence_starts_at_one(bad):
    """`preview.0` 属 PR3 的 t=0 状态，PR4 的摄入序号从 1 起。"""
    with pytest.raises(IngestionConsistencyError):
        annotation_state_label_v1(False, bad, where="probe")


@pytest.mark.parametrize("bad", ["preview.0", "preview", "preview.-1", "FINAL", "final.1", ""])
def test_only_frozen_labels_produce_a_file_name(bad):
    with pytest.raises(IngestionConsistencyError):
        annotation_state_logical_name_v1(bad)


def test_the_logical_name_has_no_path_component(partial):
    state = build(partial[0])
    name = annotation_state_logical_name_v1(state["annotation_state_version"])
    assert "/" not in name and "\\" not in name


# ---------------------------------------------------------------------------
# 字节身份：没有就不许产出
# ---------------------------------------------------------------------------

def test_a_snapshot_without_byte_identity_cannot_produce_an_artifact(batch_bytes, total):
    """**本档最重要的安全性质。**

    经 4F 直接摄入（从已解析 payload 开始）的 snapshot 拿不到 decision 文件的字节 SHA，
    因此不得产出公开冻结产物。
    """
    from evaluation.characterbench.calibration.io.batch_reader import (
        read_private_calibration_batch,
    )

    payload = json.loads(artifact(batch_bytes, [], covered=0, total=total).decode("utf-8"))
    snapshot = ingest_completed_decision_snapshot(
        payload,
        private_batches=tuple(read_private_calibration_batch(raw) for raw in batch_bytes),
        where="probe",
    )
    assert snapshot.decision_artifact_sha256 is None
    with pytest.raises(IngestionConsistencyError) as excinfo:
        build(snapshot)
    assert "字节身份" in str(excinfo.value)


def test_the_sha256_is_the_decision_file_bytes(partial):
    """投影的是 decision **文件字节**的 SHA，不是 bundle SHA，也不是重新序列化的结果。"""
    import hashlib

    snapshot, decision_bytes = partial
    state = build(snapshot)
    expected = hashlib.sha256(decision_bytes).hexdigest()
    assert state["source_decision_artifact"]["sha256"] == expected
    assert state["source_decision_artifact"]["sha256"] != state["private_batch_bundle_sha256"]


# ---------------------------------------------------------------------------
# version authority：sentinel 终于落地
# ---------------------------------------------------------------------------

def test_the_decision_schema_version_is_projected_through_to_the_artifact(
    batch_bytes, first_record, total, monkeypatch,
):
    """**sentinel 从已验证 payload 一路到产物。**

        validated payload.decision_schema_version = sentinel
                ↓ IngestedDecisionSnapshot
                ↓ preview.N.source_decision_artifact
            仍然是 sentinel

    写死模块常量的实现在这条上红。这正是 4F 的 E4F-9 当时说"真正应该落地的地方"。
    """
    from evaluation.characterbench.calibration.io import decision_artifact as module

    sentinel = "a3_mc_completed_decisions_vSENTINEL"
    monkeypatch.setattr(module, "DECISION_SCHEMA_VERSION_V1", sentinel)
    decision = artifact(
        batch_bytes, [entry(first_record.mapping_candidate_id, confirmed(first_record))],
        covered=1, total=total, decision_schema_version=sentinel,
    )
    snapshot = ingest_completed_decision_artifact(
        decision, batch1_bytes=batch_bytes[0], batch2_bytes=batch_bytes[1], where="probe",
    )
    assert build(snapshot)["source_decision_artifact"]["decision_schema_version"] == sentinel


@pytest.mark.parametrize("field", [
    "calibration_batch_version", "private_batch_bundle_sha256", "batch_bundle_digest_version",
])
def test_binding_fields_are_projected_from_the_snapshot(partial, field):
    """三个 binding 字段投影自 snapshot，不重新找常量、不重新计算。"""
    snapshot, _ = partial
    assert build(snapshot)[field] == getattr(snapshot, field)


def test_the_batch_version_is_projected_not_hardcoded(make_candidate, monkeypatch):
    """**注入 E4I-2b 逼出来的。**

    上一条参数化里 `calibration_batch_version` 那一项抓不到"写死常量"的实现——夹具里的
    真实值恰好**等于**那个常量，两种实现观测上完全一致（two-implementations-agree）。

    把批次版本整条链换成 sentinel：真实 writer 产出带 sentinel 的批次字节，
    decision 文件声明同一个 sentinel，4A 绑定照常通过。写死 `v0.1` 的实现在这里红。
    批次版本递增到 `v0.2` 是 design §7.2 明写会发生的事，这不是假想输入。
    """
    from evaluation.characterbench.calibration.io import serialize_batches as sb
    from evaluation.characterbench.calibration.build_calibration_set import (
        build_calibration_core,
    )
    from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
        patch_context,
        synthetic_context,
    )

    sentinel = "a3_mc_batch_vSENTINEL"
    monkeypatch.setattr(sb, "CALIBRATION_BATCH_VERSION_V1", sentinel)
    patch_context(monkeypatch, synthetic_context(make_candidate))
    payloads = sb.build_private_batch_payloads_v1(build_calibration_core([]))
    raws = (
        sb.calibration_artifact_json_bytes_v1(payloads.batch1),
        sb.calibration_artifact_json_bytes_v1(payloads.batch2),
    )
    assert json.loads(raws[0].decode("utf-8"))["calibration_batch_version"] == sentinel

    total_count = sum(
        json.loads(raw.decode("utf-8"))["record_count"] for raw in raws
    )
    decision = artifact(
        raws, [], covered=0, total=total_count, calibration_batch_version=sentinel,
    )
    snapshot = ingest_completed_decision_artifact(
        decision, batch1_bytes=raws[0], batch2_bytes=raws[1], where="probe",
    )
    assert build(snapshot)["calibration_batch_version"] == sentinel


# ---------------------------------------------------------------------------
# payload 形状与不变量
# ---------------------------------------------------------------------------

def test_the_top_level_key_order_is_the_frozen_one(partial):
    assert tuple(build(partial[0])) == PREVIEW0_KEYS_V1


def test_the_source_decision_artifact_key_order_is_frozen(partial):
    """`#87`：两条断言分别钉 builder 与 production constant，**期望值来自独立 oracle**。

    ## 为什么原来那份裸 tuple 不够

    改之前这里是「生产输出 == 生产常量」加一份**本地**字面量。三处协调改动
    （常量 + builder + 本地字面量）可以让全量保持绿，而
    `frozen_key_orders.SOURCE_DECISION_ARTIFACT_KEYS` 仍是旧序——两条链各自闭合、
    互相分叉，谁都没红。这不是假设：`#87` 上实测过一次，全量 `2605 passed`。

    ## 两条为什么都要留

        production output   == F.oracle     钉 builder；builder 绕开生产常量自己拼字典
                                            也会红
        production constant == F.oracle     钉常量本身；它是 schema gate 的接受条件

    只留后者挡不住一个不读常量的 builder；只留前者则常量漂了而 builder 恰好仍对时
    不会红。两条覆盖的是不同漂移面。

    期望值一律取自 `frozen_key_orders`——它在 `tests/` 下、是**独立**的 literal
    authority。**不要反过来让它 import 生产常量**，那会把独立对照退化成同源自证，
    正是 `frozen_key_orders.py` 自己 docstring 明确要避免的写法。
    """
    state = build(partial[0])
    assert tuple(state["source_decision_artifact"]) == tuple(F.SOURCE_DECISION_ARTIFACT_KEYS)
    assert SOURCE_DECISION_ARTIFACT_KEYS_V1 == tuple(F.SOURCE_DECISION_ARTIFACT_KEYS)


def test_the_counts_key_order_is_frozen(partial):
    assert tuple(build(partial[0])["source_decision_counts"]) == SOURCE_DECISION_COUNTS_KEYS_V1


def test_a_partial_state_is_a_preview(partial):
    state = build(partial[0], sequence=1)
    assert state["annotation_state_version"] == "preview.1"
    assert state["source_annotation_complete"] is False
    assert state["source_decision_artifact"]["covers_full_batch"] is False
    assert state["source_decision_counts"]["pending"] > 0


def test_a_complete_state_is_final(completed):
    state = build(completed[0], sequence=9)
    assert state["annotation_state_version"] == "final"
    assert state["source_annotation_complete"] is True
    assert state["source_decision_artifact"]["covers_full_batch"] is True
    assert state["source_decision_counts"]["pending"] == 0


def test_the_four_conditions_agree_on_a_final_state(completed):
    """final ⇔ pending == 0 ⇔ covers_full_batch ⇔ source_annotation_complete。"""
    state = build(completed[0])
    conditions = {
        state["annotation_state_version"] == "final",
        state["source_decision_counts"]["pending"] == 0,
        state["source_decision_artifact"]["covers_full_batch"],
        state["source_annotation_complete"],
    }
    assert conditions == {True}


def test_the_counts_sum_to_the_whole_batch(partial):
    state = build(partial[0])
    assert sum(state["source_decision_counts"].values()) == state["batch_total_candidate_count"]


def test_the_state_carries_no_timestamp(partial):
    """`#37` §5.1：同一输入重复生成必须保持相同字节。"""
    text = json.dumps(build(partial[0]), ensure_ascii=False)
    for banned in ("generated_at", "updated_at", "review_timestamp", "timestamp"):
        assert banned not in text


def test_the_same_snapshot_produces_identical_bytes(partial):
    snapshot, _ = partial
    assert calibration_artifact_json_bytes_v1(
        build(snapshot)
    ) == calibration_artifact_json_bytes_v1(build(snapshot))


def test_covers_full_batch_stays_nested_and_never_reaches_the_top_level(partial):
    """`#37` §5.1：顶层描述整批状态，`covers_full_batch` 描述单份输入文件的覆盖范围。"""
    state = build(partial[0])
    assert "covers_full_batch" not in state
    assert "covered_candidate_count" not in state
    assert "covers_full_batch" in state["source_decision_artifact"]


# ---------------------------------------------------------------------------
# schema 门禁
# ---------------------------------------------------------------------------

def test_the_built_state_passes_its_own_schema_gate(partial, completed):
    for snapshot, _ in (partial, completed):
        assert_annotation_state_schema_v1(build(snapshot), where="probe") is None


def test_a_final_state_with_pending_is_rejected(partial):
    """E4I-3 的行为面：`pending > 0` 不得叫 final。"""
    state = build(partial[0])
    state["annotation_state_version"] = "final"
    with pytest.raises(IngestionConsistencyError) as excinfo:
        assert_annotation_state_schema_v1(state, where="probe")
    assert "final" in str(excinfo.value)


def test_a_complete_state_written_as_preview_is_rejected(completed):
    """E4I-4 的行为面：完成状态不得继续写成 preview.N。"""
    state = build(completed[0])
    state["annotation_state_version"] = "preview.3"
    with pytest.raises(IngestionConsistencyError):
        assert_annotation_state_schema_v1(state, where="probe")


def test_preview_zero_is_rejected_by_the_pr4_gate(partial):
    """`preview.0` 属 PR3；PR4 的门禁必须拒绝它，两档各守各的。"""
    state = build(partial[0])
    state["annotation_state_version"] = "preview.0"
    with pytest.raises(IngestionConsistencyError):
        assert_annotation_state_schema_v1(state, where="probe")


def test_a_null_source_decision_artifact_is_rejected(partial):
    state = build(partial[0])
    state["source_decision_artifact"] = None
    with pytest.raises(IngestionConsistencyError):
        assert_annotation_state_schema_v1(state, where="probe")


def test_a_reordered_source_decision_artifact_is_rejected(partial):
    state = build(partial[0])
    state["source_decision_artifact"] = dict(
        reversed(list(state["source_decision_artifact"].items()))
    )
    with pytest.raises(IngestionConsistencyError):
        assert_annotation_state_schema_v1(state, where="probe")


def test_a_counts_sum_mismatch_is_rejected(partial):
    state = build(partial[0])
    state["batch_total_candidate_count"] += 1
    with pytest.raises(IngestionConsistencyError):
        assert_annotation_state_schema_v1(state, where="probe")


def test_a_completion_flag_disagreeing_with_pending_is_rejected(partial):
    state = build(partial[0])
    state["source_annotation_complete"] = True
    with pytest.raises(IngestionConsistencyError):
        assert_annotation_state_schema_v1(state, where="probe")


# ---------------------------------------------------------------------------
# PR3 回归与既有门禁复用
# ---------------------------------------------------------------------------

def test_the_pr3_preview0_gate_still_rejects_pr4_states(partial):
    """PR4 的产物不该被 PR3 的 preview.0 门禁接受——两档断言相反的两点。"""
    with pytest.raises(ValueError):
        assert_annotation_preview0_schema_v1(build(partial[0]))


def test_the_pr4_state_passes_the_existing_privacy_gates(partial):
    """复用 PR3 已有的结构泄漏与哨兵门禁，不另造一套。"""
    state = build(partial[0])
    assert assert_no_structural_leak_v1(state) is None
    assert assert_no_privacy_sentinels_v1(calibration_artifact_json_bytes_v1(state)) is None


def test_the_schema_version_constant_is_shared_with_pr3(partial):
    assert build(partial[0])["annotation_state_schema_version"] == (
        ANNOTATION_STATE_SCHEMA_VERSION_V1
    )


# ---------------------------------------------------------------------------
# 输入面
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [None, {}, "snapshot", 3])
def test_only_an_ingested_snapshot_is_accepted(bad):
    with pytest.raises(IngestionConsistencyError):
        build_annotation_state_v1(bad, sequence=1, where="probe")


def test_the_builder_takes_no_raw_inputs():
    """不收 raw decisions、不收 parsed records、不收 manifest —— 那些都能绕开 4G。"""
    assert set(inspect.signature(build_annotation_state_v1).parameters) == {
        "snapshot", "sequence", "where",
    }
