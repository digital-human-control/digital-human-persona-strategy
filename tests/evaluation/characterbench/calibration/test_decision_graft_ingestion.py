"""authoritative graft + PR2 业务校验（`#24` PR4 RED-4D-2）。

## 本档的核心验收句

    生产摄入路径必须先从 candidate authority index 获得唯一 authoritative record，
    **仅以 decision annotation 做 graft**，再对 graft 后记录运行现有
    `validate_calibration_record()`；任何机器事实与来源事实不得由 decision 提供或覆盖。

## 为什么 graft 的顺序是承重的

`validation.py:113-119` 对 `pending` 且七个人工字段全 null 的记录**提前 return []**。
私有批次里的记录正是这个形态。所以——

    validate(authoritative_record)   永远绿，什么都没验证
    validate(grafted_record)         才真的跑 PR2 状态矩阵

一个"先验证再嫁接"或"验证错对象"的实现，在任何输入上都不会报错，看起来完全正常。
因此这一条必须用 spy 钉住 validator **实际收到的对象**，不能只看最终返回值。

## decision 只拥有 annotation 权限

grounding authority 是私有批次：`_validate_evidence` 从 `record.source_occurrences`
查 occurrence、拿 `occurrence.source_fact_text` 做子串比对。若实现改成用 decision
自带的字段重建记录，decision 就能自带 occurrence 与原文——**副本可以自己证明自己合法**
（design §6.5:796-798 点名的那条路径）。`dataclasses.replace` 在语法层面就表达了这个
权限边界，配 `test_graft_changes_annotation_and_nothing_else` 逐字段钉死。

## 本档不做

    coverage / counts / covers_full_batch / source_annotation_complete   下一档
    decisions[] 内重复 candidate ID                                     覆盖档（design §6.5:775）
    validate_mapping_candidate_binding                                  `#68`

## 接线边界

本档证明三个调用接进了 `ingest_completed_decisions`；**不证明**它自己接进了字节级入口
——RED-1 顶层 schema、4A 绑定、4B reader 尚未串成单一入口，那是余下的接线欠账。
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration.io import ingestion
from evaluation.characterbench.calibration.io.candidate_authority import (
    build_candidate_authority_index,
)
from evaluation.characterbench.calibration.io.ingestion import (
    IngestionConsistencyError,
    ingest_completed_decisions,
)
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
)
from evaluation.characterbench.calibration.validation import (
    CalibrationValidationError,
    validate_calibration_record,
)
from evaluation.characterbench.wire_decode import WireDecodeError

from tests.evaluation.characterbench.calibration.test_candidate_authority_index import (
    CID_A,
    CID_B,
    CID_MISSING,
    batch,
    mismatched_binding_record,
    occurrence,
    record,
)


def confirmed(rec: CalibrationRecord, **overrides) -> HumanAnnotation:
    """一条**业务合法**的 `human_confirmed`，evidence 锚在该记录自己的 occurrence 上。

    `matches_rule_output` **派生**自两个语义元组的比较，不写死：PR2 要求它等于实际
    比较结果，而真实 builder 产出的记录里确实存在恰好相等的一条。
    """
    occ = rec.source_occurrences[0]
    corrected = CorrectedConstraint(
        "identity_fact", "personality", None, None, None, "性格开朗", None, None,
    )
    base = HumanAnnotation(
        AnnotationDecision.HUMAN_CONFIRMED,
        # 派生而不是写死 False：PR2 要求这个布尔值等于两个语义元组的实际比较结果，
        # 而真实 builder 产出的记录里确实存在 rule_output 恰好等于这条 corrected
        # constraint 的。写死会让本 helper 只对特定合成记录可用。
        rec.rule_output.semantic_tuple() == corrected.semantic_tuple(),
        OwnerAnnotation("persona", rec.character_name),
        corrected,
        EvidenceAnnotation(occ.occurrence_id(), occ.source_fact_text),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    return dataclasses.replace(base, **overrides)


def entry(candidate_id: str, annotation: HumanAnnotation) -> dict:
    """decision entry 的冻结 wire —— 两个键，一个字节的机器事实都不携带。"""
    return {"mapping_candidate_id": candidate_id, "annotation": annotation.to_dict()}


def index_with(*specs):
    return build_candidate_authority_index(*(batch(bid, pairs) for bid, pairs in specs))


@pytest.fixture
def authoritative():
    """一条 batch1 记录，annotation 为 `pending`（私有批次里的真实形态）。"""
    return record(CID_A)


@pytest.fixture
def index(authoritative):
    return index_with(
        ("batch1", [("batch1_context_dependent", authoritative)]),
        ("batch2", []),
    )


def ingest(decisions, index, **kwargs):
    return ingest_completed_decisions(decisions, index, where="probe", **kwargs)


# ---------------------------------------------------------------------------
# 承重 1：validator 看到的是 graft 后的记录，不是批次里那份 pending
# ---------------------------------------------------------------------------

def test_the_validator_receives_the_grafted_record_not_the_pending_one(
    authoritative, index, monkeypatch,
):
    """**本档最容易被假绿骗过的一条。**

    批次记录是 `pending`，PR2 对 `pending` 提前 `return []`。所以「验证 authoritative
    record」的实现在任何输入上都不报错。只看最终返回值区分不出来——必须 spy 到
    validator **实际收到的对象**。
    """
    seen = []
    real = ingestion.validate_calibration_record

    def spy(rec):
        seen.append(rec)
        return real(rec)

    monkeypatch.setattr(ingestion, "validate_calibration_record", spy)
    assert authoritative.annotation.decision is AnnotationDecision.PENDING

    ingest([entry(CID_A, confirmed(authoritative))], index)

    assert len(seen) == 1
    assert seen[0].annotation.decision is AnnotationDecision.HUMAN_CONFIRMED
    assert seen[0] is not authoritative


def test_a_pending_authoritative_record_alone_would_pass_the_validator(authoritative):
    """上一条的反证：批次里那份 `pending` 单独喂给 validator 是**绿的**。

    没有这条，「validator 收到 grafted」看起来只是个实现细节；有了它，才说明验证错
    对象在任何输入上都不会暴露。
    """
    assert validate_calibration_record(authoritative) == []


# ---------------------------------------------------------------------------
# 承重 2：evidence occurrence 的 authority 是批次，不是 decision
# ---------------------------------------------------------------------------

def test_a_foreign_occurrence_id_is_rejected_after_graft(authoritative, index):
    """形状合法、但不属于该 candidate 的 `occurrence_id`。

    terminal gate PASS → lookup PASS → graft PASS → **business validator FAIL**。
    四层各自的判断都对，只有最后一层有资格拒它——这正是分层的意义。

    foreign id 由另一条合成 occurrence 派生，因此"形状合法"是构造出来的而不是编的。
    """
    foreign = occurrence(record_uid="uid_b")
    foreign_id = foreign.occurrence_id()
    assert foreign_id not in {o.occurrence_id() for o in authoritative.source_occurrences}

    annotation = confirmed(
        authoritative,
        evidence=EvidenceAnnotation(foreign_id, authoritative.source_occurrences[0].source_fact_text),
    )
    with pytest.raises(CalibrationValidationError) as excinfo:
        ingest([entry(CID_A, annotation)], index)
    assert "occurrence_id 不属于当前候选" in str(excinfo.value)


def test_a_decision_cannot_supply_its_own_occurrence_to_ground_evidence(authoritative, index):
    """decision 携带机器事实副本必须在 wire 层就被拒，不是"被忽略"。

    若 entry 被允许多带一个 `source_occurrences`，evidence 就能对着自己带来的副本做
    子串校验——副本可以自己证明自己合法。
    """
    from evaluation.characterbench.calibration.schema import source_occurrence_to_dict

    smuggled = entry(CID_A, confirmed(authoritative))
    smuggled["source_occurrences"] = [source_occurrence_to_dict(occurrence(record_uid="uid_b"))]
    with pytest.raises(ValueError):
        ingest([smuggled], index)


# ---------------------------------------------------------------------------
# 承重 3：evidence_span 必须由 authoritative 来源原文支撑
# ---------------------------------------------------------------------------

def test_an_evidence_span_not_grounded_in_the_authoritative_source_text_is_rejected(
    authoritative, index,
):
    """decision 不能重新定义来源原文。

    span 本身非空、结构合法，只是不是 authoritative `source_fact_text` 的精确子串。
    """
    occ = authoritative.source_occurrences[0]
    ungrounded = "这段文字不在来源原文里"
    assert ungrounded not in occ.source_fact_text

    annotation = confirmed(
        authoritative, evidence=EvidenceAnnotation(occ.occurrence_id(), ungrounded),
    )
    with pytest.raises(CalibrationValidationError) as excinfo:
        ingest([entry(CID_A, annotation)], index)
    assert "精确子串" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 承重 4：terminal 合法 ≠ business 合法
# ---------------------------------------------------------------------------

def test_a_terminally_legal_but_business_invalid_decision_is_rejected(authoritative, index):
    """`human_confirmed` + `owner.role == "other"`。

    RED-3 的 terminal gate 只看 `decision` 一个字段，这条它必须放行；拒它的是 PR2
    的状态矩阵。两档的红必须各自独立，不能靠对方"顺便失败"。
    """
    annotation = confirmed(
        authoritative, owner=OwnerAnnotation("other", "另一个实体"),
    )
    from evaluation.characterbench.calibration.io.decision_artifact import (
        assert_completed_decision_terminal_state_v1,
    )
    assert_completed_decision_terminal_state_v1(annotation.to_dict(), "probe")   # 放行

    with pytest.raises(CalibrationValidationError) as excinfo:
        ingest([entry(CID_A, annotation)], index)
    assert "owner.role 必须是 persona" in str(excinfo.value)


def test_a_pending_decision_is_rejected_by_the_terminal_gate_before_lookup(index):
    """顺序证明：terminal gate 在 lookup **之前**。

    这条 decision 同时犯两个错——`pending` 且引用不存在的 candidate。若 lookup 排在
    前面，报的会是"未绑定到候选全集"。报错必须来自 terminal gate。
    """
    with pytest.raises(ValueError) as excinfo:
        ingest([entry(CID_MISSING, HumanAnnotation.pending())], index)
    message = str(excinfo.value)
    assert AnnotationDecision.PENDING.value in message
    assert "未绑定" not in message


# ---------------------------------------------------------------------------
# 承重 5：只替换 annotation，其余字段一个字节都不动
# ---------------------------------------------------------------------------

def test_graft_changes_annotation_and_nothing_else(authoritative, index):
    """**PR4 的核心 authority 原则：decision 只拥有 annotation 权限。**

    逐字段比对而不是抽查几个：`CalibrationRecord` 将来加字段时，抽查会让新字段悄悄
    回到"没人检查它有没有被 decision 覆盖"的状态。
    """
    annotation = confirmed(authoritative)
    (grafted,) = ingest([entry(CID_A, annotation)], index)

    changed = [
        field.name for field in dataclasses.fields(CalibrationRecord)
        if getattr(grafted, field.name) != getattr(authoritative, field.name)
    ]
    assert changed == ["annotation"]
    assert grafted.annotation == annotation


def test_the_field_sweep_covers_every_machine_fact(authoritative):
    """守上面那条 sweep 自己：这五个字段必须真的在 `CalibrationRecord` 里。

    否则 sweep 会在一个不含机器事实的空集合上通过。
    """
    names = {field.name for field in dataclasses.fields(CalibrationRecord)}
    assert {
        "persona_id", "batch", "rule_output", "source_occurrences", "mapping_candidate_id",
    } <= names
    assert "annotation" in names


def test_the_authoritative_record_is_not_mutated_in_place(authoritative, index):
    """索引里那份仍是 `pending`——就地改写会污染后续 decision 的 authority。"""
    ingest([entry(CID_A, confirmed(authoritative))], index)
    assert authoritative.annotation.decision is AnnotationDecision.PENDING
    assert index[CID_A].calibration_record.annotation.decision is AnnotationDecision.PENDING


# ---------------------------------------------------------------------------
# 接线：三个调用必须真的在生产路径上
# ---------------------------------------------------------------------------

def test_require_authoritative_candidate_is_wired(authoritative, index, monkeypatch):
    calls = []
    real = ingestion.require_authoritative_candidate

    def spy(idx, candidate_id, *, where):
        calls.append(where)
        return real(idx, candidate_id, where=where)

    monkeypatch.setattr(ingestion, "require_authoritative_candidate", spy)
    ingest([entry(CID_A, confirmed(authoritative))], index)
    assert len(calls) == 1


def test_an_unknown_candidate_fails_closed(authoritative, index):
    """上一条的行为面：4C 的 fail-closed 必须传导到摄入结果。"""
    with pytest.raises(WireDecodeError):
        ingest([entry(CID_MISSING, confirmed(authoritative))], index)


def test_group_batch_consistency_is_wired(authoritative, index, monkeypatch):
    calls = []
    real = ingestion.assert_group_batch_consistency

    def spy(idx, *, where):
        calls.append(where)
        return real(idx, where=where)

    monkeypatch.setattr(ingestion, "assert_group_batch_consistency", spy)
    ingest([entry(CID_A, confirmed(authoritative))], index)
    assert len(calls) == 1


def test_an_ownership_mismatch_blocks_the_whole_ingestion(authoritative):
    """行为面：组放错文件的批次不得摄入。"""
    bad = index_with(
        ("batch1", [("batch2_mr1", authoritative)]),
        ("batch2", []),
    )
    with pytest.raises(IngestionConsistencyError):
        ingest([entry(CID_A, confirmed(authoritative))], bad)


def test_an_unreferenced_ownership_mismatch_still_blocks_ingestion(authoritative):
    """**索引级检查与 entry 级检查的判别点。**

    放错文件的是 `CID_B`，而唯一那条 decision 引用的是 `CID_A`。按 entry 逐条检查的
    实现会绿——那正是 4C 对 duplicate 明确拒绝过的失败形态：没人引用不等于没问题。
    """
    bad = index_with(
        ("batch1", [("batch1_context_dependent", authoritative)]),
        ("batch2", [("batch1_context_dependent", record(CID_B, batch="batch2"))]),
    )
    with pytest.raises(IngestionConsistencyError):
        ingest([entry(CID_A, confirmed(authoritative))], bad)


def test_the_consistency_check_runs_before_any_graft(authoritative, monkeypatch):
    """一致性必须在 graft **之前**——它不得依赖 decision annotation。"""
    order = []
    real_consistency = ingestion.assert_group_batch_consistency
    real_validate = ingestion.validate_calibration_record

    def consistency_spy(idx, *, where):
        order.append("consistency")
        return real_consistency(idx, where=where)

    def validate_spy(rec):
        order.append("validate")
        return real_validate(rec)

    monkeypatch.setattr(ingestion, "assert_group_batch_consistency", consistency_spy)
    monkeypatch.setattr(ingestion, "validate_calibration_record", validate_spy)
    good = index_with(
        ("batch1", [("batch1_context_dependent", authoritative)]), ("batch2", []),
    )
    ingest([entry(CID_A, confirmed(authoritative))], good)
    assert order == ["consistency", "validate"]


def test_the_business_validator_is_wired(authoritative, index, monkeypatch):
    calls = []
    monkeypatch.setattr(
        ingestion, "validate_calibration_record", lambda rec: calls.append(rec) or [],
    )
    ingest([entry(CID_A, confirmed(authoritative))], index)
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# 正向与多条
# ---------------------------------------------------------------------------

def test_a_valid_decision_yields_one_validated_record(authoritative, index):
    result = ingest([entry(CID_A, confirmed(authoritative))], index)
    assert len(result) == 1
    assert type(result) is tuple
    assert validate_calibration_record(result[0]) == []


def test_every_terminal_state_is_accepted(authoritative, index):
    """三种终态都能摄入——`rejected` / `unsupported` 不填 corrected/matches。"""
    for decision in (AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED):
        annotation = confirmed(
            authoritative, decision=decision, corrected_constraint=None,
            matches_rule_output=None,
        )
        (grafted,) = ingest([entry(CID_A, annotation)], index)
        assert grafted.annotation.decision is decision


def test_an_empty_snapshot_is_legal(index):
    """阶段性摄入：0 条 decision 是合法状态，不是错误（design §6.5:825）。"""
    assert ingest([], index) == ()


def test_multiple_decisions_are_each_grafted_onto_their_own_authority():
    """两条 decision 各自嫁接到**自己**那条记录上，不得串位。"""
    rec_a, rec_b = record(CID_A), record(CID_B, batch="batch2")
    index = index_with(
        ("batch1", [("batch1_context_dependent", rec_a)]),
        ("batch2", [("batch2_mr1", rec_b)]),
    )
    result = ingest(
        [entry(CID_B, confirmed(rec_b)), entry(CID_A, confirmed(rec_a))], index,
    )
    assert [r.mapping_candidate_id for r in result] == [CID_B, CID_A]
    assert [r.batch for r in result] == ["batch2", "batch1"]


# ---------------------------------------------------------------------------
# 职责边界的过严正向控制
# ---------------------------------------------------------------------------

def test_no_coverage_or_counts_are_computed(authoritative, index):
    """输出只是一组记录——覆盖率与计数属下一档。

    现在就算，`covers_full_batch` 会在"累计快照"语义定死之前被固化成一个实现细节。
    """
    result = ingest([entry(CID_A, confirmed(authoritative))], index)
    assert type(result) is tuple
    assert all(type(item) is CalibrationRecord for item in result)


def test_binding_is_enforced_by_construction_not_by_this_layer(index):
    """**`#68` B2-C 后命题改变，因此重写而不是改绿。**

    原命题是「ID 内嵌 persona 与顶层 `persona_id` 不一致仍应摄入」。那是绑定校验尚未接线
    时给 PR4 划的职责边界——不许在这一层顺手补一道。B2-C 把校验接进
    `CalibrationRecord.__post_init__` 之后，这条命题不再成立，**也不应该成立**：graft 走
    `dataclasses.replace()`，会重跑 `__post_init__`，被篡改的绑定在**重建那一刻**就被中央
    门禁拒绝。

    本层依旧没有自己的绑定检查（那会制造第二个 authority）——拒绝来自构造门禁，不来自这里。
    因此这条断言的是**接线**：graft 路径确实经过构造门禁，且诊断不回显任何 persona 取值。
    """
    mismatched = mismatched_binding_record(CID_A, persona_id="persona_auth_00aa02")
    assert mismatched.mapping_candidate_id.split(":")[1] != mismatched.persona_id
    scoped = index_with(
        ("batch1", [("batch1_context_dependent", mismatched)]), ("batch2", []),
    )
    with pytest.raises(ValueError) as excinfo:
        ingest([entry(CID_A, confirmed(mismatched))], scoped)
    message = str(excinfo.value)
    assert "与记录顶层 persona_id 不一致" in message
    assert "persona_auth_00aa01" not in message
    assert "persona_auth_00aa02" not in message


def test_duplicate_decisions_are_rejected_before_any_graft(authoritative, index):
    """**RED-4E 收口了 4D-2 显式推迟的那条。**

    本档最初冻结的是「4D-2 不负责重复」，并写明那不等于「这件事不需要做」。负责的一档
    到了：唯一性门禁排在 wire 校验之后、任何 graft 之前，重复不得按先到/后到取舍，
    也不得两条都摄入——否则两条冲突结论各产出一条记录，下游再分不清哪条代表这个候选。

    保留在本文件，是因为它约束的是 `ingest_completed_decisions` 的行为；
    门禁本身的判别测试在 `test_snapshot_coverage.py`。
    """
    with pytest.raises(IngestionConsistencyError):
        ingest(
            [entry(CID_A, confirmed(authoritative)), entry(CID_A, confirmed(authoritative))],
            index,
        )


# ---------------------------------------------------------------------------
# 诊断
# ---------------------------------------------------------------------------

def test_diagnostics_never_echo_candidate_content_or_source_text(authoritative, index):
    """`evidence_span` 是真实 CharacterBench 原文的精确子串——回显即泄漏。"""
    occ = authoritative.source_occurrences[0]
    annotation = confirmed(
        authoritative,
        evidence=EvidenceAnnotation(occ.occurrence_id(), "这段文字不在来源原文里"),
    )
    with pytest.raises(CalibrationValidationError) as excinfo:
        ingest([entry(CID_A, annotation)], index)
    message = str(excinfo.value)
    assert CID_A not in message
    assert "这段文字不在来源原文里" not in message
    assert occ.source_fact_text not in message
    assert "合成角色" not in message


def test_the_failing_entry_position_is_reported(authoritative):
    """一份几十条的文件报错后必须能定位到条目——位置是结构，不是内容。

    两条 decision 必须指向**不同**候选：RED-4E 之后同一候选两条会先被唯一性门禁拦下，
    那样测到的就不是位置报告了。
    """
    other = record(CID_B, batch="batch2")
    scoped = index_with(
        ("batch1", [("batch1_context_dependent", authoritative)]),
        ("batch2", [("batch2_mr1", other)]),
    )
    annotation = confirmed(other, owner=OwnerAnnotation("other", "另一个实体"))
    with pytest.raises(CalibrationValidationError) as excinfo:
        ingest(
            [entry(CID_A, confirmed(authoritative)), entry(CID_B, annotation)], scoped,
        )
    assert "decisions[1]" in str(excinfo.value)


@pytest.mark.parametrize("bad", ["decisions", {"decisions": []}, None, 3])
def test_only_a_decisions_list_is_accepted(bad, index):
    with pytest.raises((ValueError, TypeError)):
        ingest(bad, index)
