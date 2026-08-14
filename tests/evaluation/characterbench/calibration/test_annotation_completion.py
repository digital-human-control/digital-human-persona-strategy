"""annotation state 的语义投影（`#24` PR4 RED-4H）。

## completion 不是新发明的状态

`#37` §5.2 冻结：`source_annotation_complete == (source_decision_counts["pending"] == 0)`。
4E 已证明合法 snapshot 里 `pending == |batch − covered|`、
`covers_full_batch == (covered == batch)`。所以 completion 由重算状态得到，
既不相信外部声明，也不从 `covers_full_batch` 单链复制。

## 判别输入仍然是 `covered ⊋ batch`

`|batch − covered| == 0` 但集合不等：计数来源给 `True`，集合来源给 `False`。
管线里这种输入被 `assert_snapshot_counts_consistent` 挡在上游，但本层对任意 coverage
对象定义，因此交叉核对在单元层真的会触发——与 4E 保住判别力的做法相同。
"""
from __future__ import annotations

import inspect

import pytest

from evaluation.characterbench.calibration.io.annotation_state import (
    assert_counts_projection_is_faithful,
    derive_annotation_completion,
    project_source_decision_counts,
)
from evaluation.characterbench.calibration.io.decision_coverage import (
    SnapshotCoverage,
    derive_snapshot_coverage,
)
from evaluation.characterbench.calibration.io.ingestion import IngestionConsistencyError
from evaluation.characterbench.calibration.io.privacy_gate import (
    SOURCE_DECISION_COUNTS_KEYS_V1,
)
from evaluation.characterbench.calibration.schema import AnnotationDecision

from tests.evaluation.characterbench.calibration.test_candidate_authority_index import (
    CID_A,
    CID_B,
    CID_C,
)

HC = AnnotationDecision.HUMAN_CONFIRMED
REJ = AnnotationDecision.REJECTED
UNS = AnnotationDecision.UNSUPPORTED


def coverage(covered, batch_ids, decisions=None):
    return derive_snapshot_coverage(
        covered_ids=frozenset(covered),
        batch_candidate_ids=frozenset(batch_ids),
        terminal_decisions=tuple(decisions if decisions is not None else [HC] * len(covered)),
    )


# ---------------------------------------------------------------------------
# completion
# ---------------------------------------------------------------------------

def test_a_fully_covered_batch_is_complete():
    assert derive_annotation_completion(
        coverage({CID_A, CID_B}, {CID_A, CID_B}), where="probe",
    ) is True


def test_a_partially_covered_batch_is_not_complete():
    assert derive_annotation_completion(
        coverage({CID_A}, {CID_A, CID_B}), where="probe",
    ) is False


def test_an_untouched_batch_is_not_complete():
    assert derive_annotation_completion(
        coverage(set(), {CID_A, CID_B, CID_C}, []), where="probe",
    ) is False


def test_completion_comes_from_the_pending_count():
    """来源必须是计数，不是集合判等的复制。

    这条与下一条配对：单看任何一条都区分不出两种实现。
    """
    result = coverage({CID_A}, {CID_A, CID_B})
    assert result.source_decision_counts[AnnotationDecision.PENDING.value] == 1
    assert derive_annotation_completion(result, where="probe") is False


def test_a_superset_coverage_is_rejected_by_the_cross_check():
    """**本档唯一能把两种实现分开的输入。**

    `covered ⊋ batch`：`|batch − covered| == 0` 给 `True`，`covered == batch` 给 `False`。
    把 completion 实现成 `coverage.covers_full_batch` 的复制时，这条会安静地返回
    `False`，交叉核对一次都不跑。
    """
    superset = coverage({CID_A, CID_B, CID_C}, {CID_A, CID_B}, [HC, HC, HC])
    assert superset.pending_count == 0
    assert superset.covers_full_batch is False
    with pytest.raises(IngestionConsistencyError) as excinfo:
        derive_annotation_completion(superset, where="probe")
    assert "covers_full_batch" in str(excinfo.value)


def test_completion_takes_no_declared_value():
    """签名里没有 artifact，也没有上一份 annotation state。"""
    assert set(inspect.signature(derive_annotation_completion).parameters) == {
        "coverage", "where",
    }


def test_completion_returns_a_real_bool():
    """`#37` §5.2 的字节合同要求 JSON `true` / `false`，不接受 0 / 1。"""
    value = derive_annotation_completion(coverage({CID_A}, {CID_A}), where="probe")
    assert type(value) is bool


@pytest.mark.parametrize("bad", [None, {"pending": 0}, 0, True])
def test_only_a_recomputed_coverage_object_is_accepted(bad):
    with pytest.raises(IngestionConsistencyError):
        derive_annotation_completion(bad, where="probe")


# ---------------------------------------------------------------------------
# counts 投影
# ---------------------------------------------------------------------------

def test_the_projection_uses_the_frozen_key_order():
    projected = project_source_decision_counts(
        coverage({CID_A, CID_B}, {CID_A, CID_B, CID_C}, [HC, REJ]), where="probe",
    )
    assert tuple(projected) == SOURCE_DECISION_COUNTS_KEYS_V1


def test_the_projection_copies_the_recomputed_values():
    result = coverage(
        {CID_A, CID_B, CID_C}, {CID_A, CID_B, CID_C}, [HC, REJ, UNS],
    )
    assert project_source_decision_counts(result, where="probe") == {
        "human_confirmed": 1, "rejected": 1, "unsupported": 1, "pending": 0,
    }


def test_the_projection_carries_the_whole_batch_not_the_ingested_records():
    """design §6.5:66——未被覆盖的候选继续计为 `pending`，四项之和恒等于批次总条数。"""
    projected = project_source_decision_counts(
        coverage({CID_A}, {CID_A, CID_B, CID_C}, [HC]), where="probe",
    )
    assert projected["pending"] == 2
    assert sum(projected.values()) == 3


def test_the_projection_is_faithful_to_arbitrary_recomputed_values():
    """值必须逐个来自 coverage，不得由本层重新统计。

    构造一个计数与集合无关的 coverage 对象：任何"自己再数一遍"的实现都对不上。
    """
    fabricated = SnapshotCoverage(
        covered_candidate_count=2, batch_total_candidate_count=9, pending_count=7,
        covers_full_batch=False,
        source_decision_counts={
            "human_confirmed": 5, "rejected": 3, "unsupported": 1, "pending": 7,
        },
    )
    assert project_source_decision_counts(fabricated, where="probe") == {
        "human_confirmed": 5, "rejected": 3, "unsupported": 1, "pending": 7,
    }


def test_a_faithful_projection_passes_the_audit():
    result = coverage({CID_A}, {CID_A, CID_B}, [HC])
    assert_counts_projection_is_faithful(
        project_source_decision_counts(result, where="probe"), result, where="probe",
    )


def test_the_audit_catches_a_value_rewritten_after_projection():
    """builder 拿到映射之后仍有机会改写某一项——投影正确与"没被后续改写"是两件事。"""
    result = coverage({CID_A}, {CID_A, CID_B}, [HC])
    tampered = project_source_decision_counts(result, where="probe")
    tampered["pending"] = 0
    with pytest.raises(IngestionConsistencyError) as excinfo:
        assert_counts_projection_is_faithful(tampered, result, where="probe")
    assert "pending" in str(excinfo.value)


def test_the_audit_catches_a_reordered_mapping():
    result = coverage({CID_A}, {CID_A, CID_B}, [HC])
    reordered = dict(
        reversed(list(project_source_decision_counts(result, where="probe").items()))
    )
    with pytest.raises(IngestionConsistencyError) as excinfo:
        assert_counts_projection_is_faithful(reordered, result, where="probe")
    assert "键序" in str(excinfo.value)


def test_the_projection_does_not_restate_the_key_order():
    """键序只有一个 authority：`privacy_gate.SOURCE_DECISION_COUNTS_KEYS_V1`。"""
    import ast
    import pathlib

    from evaluation.characterbench.calibration.io import annotation_state

    source = pathlib.Path(annotation_state.__file__).read_text(encoding="utf-8")
    frozen = frozenset(SOURCE_DECISION_COUNTS_KEYS_V1)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
            elements = node.elts
        elif isinstance(node, ast.Dict):
            elements = [k for k in node.keys if k is not None]
        else:
            continue
        if elements and all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) for e in elements
        ):
            assert frozenset(e.value for e in elements) != frozen
