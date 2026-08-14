"""snapshot coverage 与 decision-set 语义（`#24` PR4 RED-4E）。

## 为什么必须是纯集合函数

在合成好的摄入管线里，唯一性门禁保证 `covered_ids` 无重复，unknown-candidate 门禁保证
`covered_ids ⊆ batch_ids`。两者一起 **蕴含** `len(covered) == len(batch) ⟺ covered == batch`
——也就是说在端到端路径上，「集合判等」与「数量判等」是等价的，注入后不会有任何用例转红。

所以 coverage 必须做成**对任意集合成立的纯函数**，在它自己那一层，
`covered={A,C}` / `batch={A,B}` 是完全合法的输入，两种写法给出不同答案。

    判别力存在于单元层，不在集成层。

这条与 RED-4D-1 第三条等式是同一族问题，处理方式相同：能证伪就证伪，不能证伪的
如实记成 structural evidence。

## 三对必须独立计算、事后交叉核对的量

    covers_full_batch   covered_ids == batch_ids
    pending_count       len(batch_ids - covered_ids)
    invariant           covers_full_batch == (pending_count == 0)

**不得**把 `covers_full_batch` 实现成 `pending_count == 0`：判别输入是
`covered ⊋ batch`（`{A,B,C}` vs `{A,B}`）——pending 为 0，但集合不等，
必须给 `False`（design §6.5:790 冻结为集合相等）。那正是「混入其他批次的 candidate」。

## pending 用集合差，不用减法

裁定给的是 `batch_total - len(covered_ids)`。在 `covered ⊆ batch` 时两者恒等，但纯函数层
`covered={A,C}` / `batch={A,B}` 时减法给 0（错，B 没人看过），集合差给 1。
`test_pending_uses_set_difference_not_subtraction` 钉住这个差别。

## 两个层级完全不同的 pending

    AnnotationDecision.PENDING   annotation 的初始状态（批次域）
    pending_count                未出现在 snapshot 里的批次候选（覆盖域）

`completed_decisions.json` 的 `decisions[]` 已被 RED-3 冻结为只含三种终态，
所以覆盖域的 pending **只能派生**，不可能从 decision 枚举里数出来。

## 声明值 ≠ 事实

`covers_full_batch` / `covered_candidate_count` / `batch_total_candidate_count` 是
artifact 里的**声明值**（RED-1 的 8 键之一）。design §6.5:787-791 要求重算后与声明值比对。
重算过程不得读取声明值，否则那三个数字完全不设防。

## 本档不做

    跨 snapshot monotonicity   LIMITATION-PR4-SNAPSHOT-MONOTONICITY，schema 无 chain authority
    source_annotation_complete 属 annotation 产物（design §7.2）
    preview.N / final          产物命名与冻结规则
"""
from __future__ import annotations

import inspect

import pytest

from evaluation.characterbench.calibration.io import decision_coverage, ingestion
from evaluation.characterbench.calibration.io.candidate_authority import (
    build_candidate_authority_index,
)
from evaluation.characterbench.calibration.io.decision_coverage import (
    SnapshotCoverage,
    assert_declared_coverage_matches,
    assert_snapshot_counts_consistent,
    assert_unique_decision_candidates,
    derive_snapshot_coverage,
)
from evaluation.characterbench.calibration.io.ingestion import (
    IngestionConsistencyError,
    ingest_completed_decisions,
)
from evaluation.characterbench.calibration.schema import AnnotationDecision

from tests.evaluation.characterbench.calibration.test_candidate_authority_index import (
    CID_A,
    CID_B,
    CID_C,
    batch,
    record,
)
from tests.evaluation.characterbench.calibration.test_decision_graft_ingestion import (
    confirmed,
    entry,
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
# 唯一性：duplicate 必须 fail closed
# ---------------------------------------------------------------------------

def test_unique_ids_pass_and_return_the_covered_set():
    assert assert_unique_decision_candidates([CID_A, CID_B], where="probe") == frozenset(
        {CID_A, CID_B}
    )


def test_a_duplicate_decision_is_rejected():
    with pytest.raises(IngestionConsistencyError):
        assert_unique_decision_candidates([CID_A, CID_B, CID_A], where="probe")


def test_a_duplicate_is_resolved_by_neither_first_wins_nor_last_wins():
    """两条 decision 指向同一 candidate 时，**没有一条是对的**。

    `first-wins` / `last-wins` / "两条都摄入"三种处理都会静默产出一个看起来正常的结果：
    前两者丢掉一条人工结论，后者让 `covered_candidate_count` 虚高。
    """
    with pytest.raises(IngestionConsistencyError):
        assert_unique_decision_candidates([CID_A, CID_A], where="probe")


def test_the_duplicate_diagnostic_reports_positions_not_identifiers():
    with pytest.raises(IngestionConsistencyError) as excinfo:
        assert_unique_decision_candidates([CID_A, CID_B, CID_A], where="probe")
    message = str(excinfo.value)
    assert CID_A not in message
    assert "persona_auth_00aa01" not in message
    assert "decisions[0]" in message and "decisions[2]" in message


def test_an_empty_decision_list_is_legal():
    """阶段性摄入：0 条是合法状态（design §6.5:825）。"""
    assert assert_unique_decision_candidates([], where="probe") == frozenset()


# ---------------------------------------------------------------------------
# 唯一性接线：4D-2 刻意推迟的那条，本档收口
# ---------------------------------------------------------------------------

def test_the_uniqueness_gate_is_wired_into_ingestion(monkeypatch):
    calls = []
    real = ingestion.assert_unique_decision_candidates

    def spy(candidate_ids, *, where):
        calls.append(len(candidate_ids))
        return real(candidate_ids, where=where)

    monkeypatch.setattr(ingestion, "assert_unique_decision_candidates", spy)
    rec = record(CID_A)
    index = build_candidate_authority_index(
        batch("batch1", [("batch1_context_dependent", rec)]), batch("batch2", []),
    )
    ingest_completed_decisions([entry(CID_A, confirmed(rec))], index, where="probe")
    assert calls == [1]


def test_duplicate_decisions_no_longer_reach_the_graft():
    """**4D-2 的 `test_duplicate_decisions_are_not_rejected_here` 在本档翻转。**

    那条测试的 docstring 写明冻结的是「4D-2 不负责」，不是「这件事不需要做」。
    现在负责的一档到了，重复必须在任何 graft 之前 fail closed。
    """
    rec = record(CID_A)
    index = build_candidate_authority_index(
        batch("batch1", [("batch1_context_dependent", rec)]), batch("batch2", []),
    )
    with pytest.raises(IngestionConsistencyError):
        ingest_completed_decisions(
            [entry(CID_A, confirmed(rec)), entry(CID_A, confirmed(rec))],
            index, where="probe",
        )


# ---------------------------------------------------------------------------
# covered_candidate_count：权威是唯一 ID 集合
# ---------------------------------------------------------------------------

def test_covered_count_comes_from_the_unique_id_set_not_the_decision_list():
    """三条 decision、两个唯一候选 → 计数必须是 2。

    在管线里唯一性门禁会先拦下这种输入，所以这条只在纯函数层可构造——**判别力就在这里**。
    """
    result = coverage({CID_A, CID_B}, {CID_A, CID_B}, [HC, HC, REJ])
    assert result.covered_candidate_count == 2


def test_batch_total_comes_from_the_batch_id_set():
    result = coverage({CID_A}, {CID_A, CID_B, CID_C})
    assert result.batch_total_candidate_count == 3


# ---------------------------------------------------------------------------
# covers_full_batch：集合相等，不是数量相等
# ---------------------------------------------------------------------------

def test_full_coverage_is_true_when_the_sets_are_equal():
    assert coverage({CID_A, CID_B}, {CID_A, CID_B}).covers_full_batch is True


def test_partial_coverage_is_false():
    assert coverage({CID_A}, {CID_A, CID_B}).covers_full_batch is False


def test_equal_counts_with_different_sets_is_not_full_coverage():
    """**本档最承重的一条。**

    `covered={A,C}` / `batch={A,B}`：数量同为 2，集合不等。只比数量的实现给 `True`，
    而真相是 B 从来没有人看过——design §6.5:802 点名的第三种错误文件。
    """
    result = coverage({CID_A, CID_C}, {CID_A, CID_B}, [HC, HC])
    assert result.covers_full_batch is False


def test_a_superset_is_not_full_coverage():
    """`covered ⊋ batch`：混入了其他批次的 candidate。

    这条同时是 `covers_full_batch = (pending == 0)` 的判别输入——那种实现给 `True`。
    """
    result = coverage({CID_A, CID_B, CID_C}, {CID_A, CID_B}, [HC, HC, HC])
    assert result.pending_count == 0
    assert result.covers_full_batch is False


def test_an_empty_batch_is_trivially_covered():
    assert coverage(set(), set(), []).covers_full_batch is True


# ---------------------------------------------------------------------------
# pending：派生，且用集合差
# ---------------------------------------------------------------------------

def test_pending_is_the_uncovered_part_of_the_batch():
    assert coverage({CID_A}, {CID_A, CID_B, CID_C}).pending_count == 2


def test_pending_uses_set_difference_not_subtraction():
    """`covered={A,C}` / `batch={A,B}`。

        batch_total - len(covered) = 0    错：B 没人看过
        len(batch - covered)       = 1    对

    两者在 `covered ⊆ batch` 时恒等，所以只有纯函数层能分开它们。
    """
    assert coverage({CID_A, CID_C}, {CID_A, CID_B}, [HC, HC]).pending_count == 1


def test_pending_is_not_counted_from_the_decision_enum():
    """覆盖域的 pending 与 annotation 域的 `PENDING` 是两回事。

    `decisions[]` 已被 RED-3 冻结为只含三种终态，因此从枚举里数 pending 恒为 0。
    这条输入全是终态、却必须有 2 条 pending。
    """
    result = coverage({CID_A}, {CID_A, CID_B, CID_C}, [REJ])
    assert AnnotationDecision.PENDING not in (REJ,)
    assert result.pending_count == 2


def test_the_derivation_takes_no_declared_value():
    """重算不得读 artifact 声明值——否则那三个数字完全不设防。"""
    parameters = set(inspect.signature(derive_snapshot_coverage).parameters)
    assert parameters == {"covered_ids", "batch_candidate_ids", "terminal_decisions"}


# ---------------------------------------------------------------------------
# 不变量：独立计算之后再断言，不互相实现
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "covered,batch_ids",
    [
        ({CID_A, CID_B}, {CID_A, CID_B}),
        ({CID_A}, {CID_A, CID_B}),
        (set(), {CID_A}),
        (set(), set()),
    ],
)
def test_the_invariant_holds_on_every_reachable_input(covered, batch_ids):
    """`covers_full_batch ⟺ pending == 0`，在 `covered ⊆ batch` 的输入上恒成立。

    断言不变量，而不是用它去**实现**任何一边——两边同时写错但仍相等时，
    只测一致性的写法完全看不出来。
    """
    result = coverage(covered, batch_ids)
    assert result.covers_full_batch == (result.pending_count == 0)


# ---------------------------------------------------------------------------
# source_decision_counts
# ---------------------------------------------------------------------------

def test_counts_cover_exactly_the_four_states():
    result = coverage({CID_A, CID_B}, {CID_A, CID_B, CID_C}, [HC, REJ])
    assert set(result.source_decision_counts) == {
        item.value for item in AnnotationDecision
    }
    assert len(result.source_decision_counts) == 4


def test_counts_come_from_the_terminal_decisions_plus_derived_pending():
    result = coverage(
        {CID_A, CID_B, CID_C}, {CID_A, CID_B, CID_C}, [HC, REJ, UNS],
    )
    assert result.source_decision_counts == {
        HC.value: 1, REJ.value: 1, UNS.value: 1, AnnotationDecision.PENDING.value: 0,
    }


def test_counts_describe_the_whole_batch_not_the_ingested_records():
    """design §6.5:66——未被任何 decision 覆盖的候选**继续计为 pending**。

    读成「已摄入记录的统计」会让 `sum == total` 与阶段性摄入直接冲突。
    """
    result = coverage({CID_A}, {CID_A, CID_B, CID_C}, [HC])
    assert result.source_decision_counts[AnnotationDecision.PENDING.value] == 2
    assert sum(result.source_decision_counts.values()) == 3


def test_the_counts_mapping_is_read_only():
    result = coverage({CID_A}, {CID_A})
    with pytest.raises(TypeError):
        result.source_decision_counts[HC.value] = 99


# ---------------------------------------------------------------------------
# 交叉核对：四项之和 == 批次总数
# ---------------------------------------------------------------------------

def test_consistent_counts_pass_the_cross_check():
    assert_snapshot_counts_consistent(
        coverage({CID_A, CID_B}, {CID_A, CID_B, CID_C}, [HC, REJ]), where="probe",
    )


def test_the_cross_check_rejects_a_sum_that_misses_the_batch_total():
    """`covered ⊋ batch` 时四项之和会超出批次总数——交叉核对必须抓住它。"""
    with pytest.raises(IngestionConsistencyError):
        assert_snapshot_counts_consistent(
            coverage({CID_A, CID_B, CID_C}, {CID_A, CID_B}, [HC, HC, HC]),
            where="probe",
        )


def test_the_cross_check_rejects_terminal_counts_that_disagree_with_covered():
    """三项终态之和必须等于覆盖数——每个被覆盖的候选恰好一条 decision。"""
    with pytest.raises(IngestionConsistencyError):
        assert_snapshot_counts_consistent(
            coverage({CID_A, CID_B}, {CID_A, CID_B}, [HC]), where="probe",
        )


# ---------------------------------------------------------------------------
# 声明值 ≠ 事实
# ---------------------------------------------------------------------------

def declared(**overrides):
    payload = {
        "covers_full_batch": True,
        "covered_candidate_count": 2,
        "batch_total_candidate_count": 2,
    }
    payload.update(overrides)
    return payload


def test_matching_declarations_pass():
    assert_declared_coverage_matches(
        declared(), coverage({CID_A, CID_B}, {CID_A, CID_B}), where="probe",
    )


@pytest.mark.parametrize("field", [
    "covers_full_batch", "covered_candidate_count", "batch_total_candidate_count",
])
def test_each_declared_field_is_compared_against_the_recomputation(field):
    """三个字段逐个比对——漏掉任何一个，那个数字就完全不设防。"""
    wrong = {"covers_full_batch": False, "covered_candidate_count": 99,
             "batch_total_candidate_count": 99}[field]
    with pytest.raises(IngestionConsistencyError):
        assert_declared_coverage_matches(
            declared(**{field: wrong}),
            coverage({CID_A, CID_B}, {CID_A, CID_B}), where="probe",
        )


def test_a_declared_bool_is_not_coerced():
    """`covered_candidate_count = True` 不得因 `True == 1` 而通过。"""
    with pytest.raises(IngestionConsistencyError):
        assert_declared_coverage_matches(
            declared(covered_candidate_count=True),
            coverage({CID_A}, {CID_A}), where="probe",
        )


def test_the_declared_diagnostic_reports_field_names_not_candidate_ids():
    with pytest.raises(IngestionConsistencyError) as excinfo:
        assert_declared_coverage_matches(
            declared(covered_candidate_count=99),
            coverage({CID_A, CID_B}, {CID_A, CID_B}), where="probe",
        )
    message = str(excinfo.value)
    assert "covered_candidate_count" in message
    assert CID_A not in message and CID_B not in message


# ---------------------------------------------------------------------------
# 职责边界的过严正向控制
# ---------------------------------------------------------------------------

def test_no_cross_snapshot_state_is_kept():
    """**LIMITATION-PR4-SNAPSHOT-MONOTONICITY 的过严控制。**

    先算一份覆盖 3 条的，再算一份只覆盖 1 条的——后者必须照常成功。当前 schema 没有
    previous artifact / chain authority，本档**不得**假装能证明快照单调递增。
    """
    coverage({CID_A, CID_B, CID_C}, {CID_A, CID_B, CID_C}, [HC, HC, HC])
    shrunk = coverage({CID_A}, {CID_A, CID_B, CID_C}, [HC])
    assert shrunk.covered_candidate_count == 1
    assert shrunk.pending_count == 2


def test_the_module_declares_no_previous_snapshot_parameter():
    """签名层面的同一条：没有任何入口接收上一份快照。"""
    for name in ("derive_snapshot_coverage", "assert_snapshot_counts_consistent",
                 "assert_declared_coverage_matches", "assert_unique_decision_candidates"):
        parameters = set(inspect.signature(getattr(decision_coverage, name)).parameters)
        assert not {"previous", "previous_snapshot", "prior"} & parameters


def test_source_annotation_complete_is_not_computed_here():
    """它属 annotation 产物（design §7.2），不属 decision snapshot。"""
    assert not hasattr(SnapshotCoverage, "source_annotation_complete")
    assert "source_annotation_complete" not in {
        field for field in SnapshotCoverage.__dataclass_fields__
    }
