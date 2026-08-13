"""completed-decision terminal-state gate（PR4 合同 §3.4，`#24` PR4 RED-3）。

## 本档只证一件事

同一个 `HumanAnnotation`，在三个域里的命运不同：

    PR2 / CalibrationRecord 域        pending → PASS   （批次初始态，合法）
    PR4 / entry wire 域               pending → PASS   （wire 形状合法，RED-2 已证）
    PR4 / completed-decision 语义域   pending → FAIL   （本档）
    三种终态                          → PASS           （本档）

四层关系各自独立证明，才说明这是 artifact domain 分层，而不是"pending 到处非法"，
也不是 entry parser 的副作用。

## R3-6：顺序证明不用 mock

最重要的一条。只写 `pytest.raises(ValueError)` 证明不了顺序——下面这个**错误**实现
同样能满足它：

    record.annotation = pending_annotation
    if validate_calibration_record(record):
        raise ValueError(...)

它靠 PR2 validator 间接失败。当前格式良好的 pending 恰好不会让 PR2 红，所以这个错误
实现今天是"绿"的；等有人把字段补成别的形状，它又会通过。

证法：**用一个 PR2 明确接受的 pending 证明本 gate 仍然拒绝它。**

    validate_calibration_record(pending_record) == []      ← 同一个测试里直接断言
    assert_completed_decision_terminal_state_v1(...)  raises

两条并置，本 gate 就不可能是 PR2 validator 的转发——PR2 接受的东西它拒绝了。
不需要 mock，不需要 sentinel 注入。

反向同样钉一条：一个 **PR2 会拒绝**的 `human_confirmed`（人工字段全空）必须**通过**
本 gate。两个方向合起来证明两层判据互不包含。

## 本层不做 PR2 的工作

三种终态的正向用例只证明"gate 不错误拒绝它们"，构造的是最小对象。
`evidence_span` 是否真为 `source_fact_text` 子串、`owner.role` 是否 persona、
`corrected_constraint` 是否合法、`reviewer` / `review_timestamp` 是否必填——全部属
PR2 validator 与后续嫁接档。在这里重测一遍，本文件就变成 `validate_calibration_record()`
的平行测试集，而平行测试集会各自漂移。

## candidate ID 无法从本 gate 泄漏

gate 只收 `annotation`，不收 entry，因此 `mapping_candidate_id` **在结构上**进不了
诊断——这比"写一条测试断言它没出现"更强。`evidence_span` / `reviewer` / `note`
确实在 annotation 里，那几个由用例钉。
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
    HumanAnnotation,
)
from evaluation.characterbench.calibration.validation import validate_calibration_record
from evaluation.characterbench.calibration.io.decision_artifact import (
    COMPLETED_DECISION_TERMINAL_STATES_V1,
    assert_completed_decision_terminal_state_v1,
)

LEAK_CANARY = "LEAK_CANARY_9f2c"
WHERE = "decisions[0]"


def annotation_dict(decision: str, **overrides):
    """最小 annotation dict。

    只有 `decision` 一个字段对本 gate 有意义，其余保持 `pending()` 的全 null 形态——
    刻意**不**构造一个 PR2 完整合法的 `human_confirmed`：本档不证 PR2 语义。
    """
    payload = HumanAnnotation.pending().to_dict()
    payload["decision"] = decision
    payload.update(overrides)
    return payload


def pending_record(make_candidate) -> CalibrationRecord:
    return CalibrationRecord.pending_from_candidate(
        make_candidate(), batch="batch1", sampling_reason="batch1_context_dependent",
    )


# ---------------------------------------------------------------------------
# R3-1 / R3-2：域分层的两半
# ---------------------------------------------------------------------------

def test_r3_1_pending_is_still_legal_in_the_pr2_domain(make_candidate):
    """PR2 四态模型不收窄，`pending` 是批次初始态。

    与 `test_validation.py::test_pending_record_is_valid` 有意重复：那边证明 PR2 域的
    性质，这边是域分层配对证明的上半段。谁哪天收窄了 PR2 的枚举，这里会一起红，
    而"分层"这个说法也就不再成立。
    """
    assert validate_calibration_record(pending_record(make_candidate)) == []


def test_r3_2_pending_is_rejected_in_the_completed_decision_domain():
    with pytest.raises(ValueError) as excinfo:
        assert_completed_decision_terminal_state_v1(annotation_dict("pending"), WHERE)
    message = str(excinfo.value)
    assert "decisions[0].annotation.decision" in message
    # 诊断必须点明是**域**问题，不是"annotation 非法"。
    assert "pending" in message
    assert "human_confirmed" in message


# ---------------------------------------------------------------------------
# R3-3 / R3-4 / R3-5：三种终态正向控制
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "decision", ["human_confirmed", "rejected", "unsupported"],
)
def test_r3_3_to_5_terminal_states_pass_the_gate(decision):
    """只证 gate 不错误拒绝这三个状态。不在这里验证 PR2 的字段矩阵。"""
    assert assert_completed_decision_terminal_state_v1(
        annotation_dict(decision), WHERE
    ) is None


# ---------------------------------------------------------------------------
# R3-6：顺序证明（本档核心）
# ---------------------------------------------------------------------------

def test_r3_6_a_pending_that_pr2_accepts_is_still_rejected_here(make_candidate):
    """本 gate 不可能是 PR2 validator 的转发：PR2 接受的这个对象，它拒绝。

    `validation.py:113-119` 对 `decision is PENDING` 且七个人工字段全为 null 的记录
    **提前 return []**——下游一行都不执行。因此"喂给 PR2 validator 看它红不红"这种
    实现在这个输入上是绿的，而本 gate 必须红。
    """
    record = pending_record(make_candidate)
    assert validate_calibration_record(record) == []          # PR2：接受

    with pytest.raises(ValueError):                            # PR4：拒绝
        assert_completed_decision_terminal_state_v1(record.annotation.to_dict(), WHERE)


def test_r3_6_a_terminal_state_that_pr2_rejects_still_passes_this_gate(make_candidate):
    """反向：两层判据互不包含。

    `human_confirmed` 且人工字段全空——PR2 必然拒绝（owner / evidence / reviewer /
    review_timestamp 必填），而本 gate 必须放行：它只管状态属不属于 completed 域，
    字段矩阵是 PR2 的职责。谁把 PR2 的判据抄进本 gate，这条就红。
    """
    empty_confirmed = HumanAnnotation(
        AnnotationDecision.HUMAN_CONFIRMED, None, None, None, None, None, None, None,
    )
    record = dataclasses.replace(pending_record(make_candidate), annotation=empty_confirmed)
    assert validate_calibration_record(record) != []           # PR2：拒绝

    assert assert_completed_decision_terminal_state_v1(         # PR4 gate：放行
        empty_confirmed.to_dict(), WHERE
    ) is None


# ---------------------------------------------------------------------------
# 终态集合的 authority
# ---------------------------------------------------------------------------

def test_terminal_states_are_enum_members_not_bare_strings():
    """「有哪些 AnnotationDecision」是 PR2 的事实；「哪些能进 completed artifact」
    是 PR4 的事实。两个不同的事实，不构成重复 authority——但 PR4 这一份必须由 PR2
    的枚举成员构成，不得复制一套裸字符串。

    裸字符串那份会在 PR2 改枚举值时静默失配，而失配表现为"所有输入都被拒"，
    很容易被误读成"输入文件有问题"。
    """
    assert all(
        isinstance(state, AnnotationDecision)
        for state in COMPLETED_DECISION_TERMINAL_STATES_V1
    )


def test_terminal_states_are_exactly_the_three_completed_ones():
    assert COMPLETED_DECISION_TERMINAL_STATES_V1 == frozenset({
        AnnotationDecision.HUMAN_CONFIRMED,
        AnnotationDecision.REJECTED,
        AnnotationDecision.UNSUPPORTED,
    })
    assert AnnotationDecision.PENDING not in COMPLETED_DECISION_TERMINAL_STATES_V1


def test_pending_is_the_only_annotation_decision_outside_the_completed_domain():
    """当前 PR2 四态与 PR4 三态的差集恰好是 `pending`。

    这条只记录当前关系；「显式枚举 vs 减法推导」的区分由下面那条测试承担。
    """
    assert set(AnnotationDecision) - COMPLETED_DECISION_TERMINAL_STATES_V1 == {
        AnnotationDecision.PENDING
    }


def test_the_terminal_set_is_an_explicit_enumeration_not_a_derivation():
    """终态集合必须是**显式列出的三个成员**，不得写成 `set(AnnotationDecision) - {PENDING}`。

    这条是注入 E3-4b 逼出来的，并且是**结构门禁而非行为门禁**——理由要写清楚：

    减法推导与显式枚举的行为差别只在 PR2 新增成员时显现。上面那条
    `test_a_hypothetical_fifth_decision_state_fails_closed` 用 monkeypatch 抓不到它，
    因为 `COMPLETED_DECISION_TERMINAL_STATES_V1` 在 **import 时**就由真实枚举算完了，
    monkeypatch 只换掉模块看到的枚举引用，换不掉那个已经冻结的 frozenset。要构造区分
    就得 `importlib.reload`，而 reload 会让其他模块持有的旧对象引用失配，污染整个套件。

    所以按既有做法（`test_module_does_not_restate_frozen_version_literals` 同类）改用
    AST 结构门禁：它钉的不是措辞，是**推导形式**——而推导形式在这里有真实行为后果，
    只是今天无法安全地跑出来。
    """
    import ast
    import inspect

    from evaluation.characterbench.calibration.io import decision_artifact

    tree = ast.parse(inspect.getsource(decision_artifact))
    assignment = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name)
            and target.id == "COMPLETED_DECISION_TERMINAL_STATES_V1"
            for target in node.targets
        )
    )

    assert isinstance(assignment.value, ast.Call)
    assert isinstance(assignment.value.func, ast.Name)
    assert assignment.value.func.id == "frozenset"
    assert len(assignment.value.args) == 1

    literal = assignment.value.args[0]
    assert isinstance(literal, ast.Set), "必须是显式集合字面量，不是集合运算或推导式"
    assert len(literal.elts) == 3

    for element in literal.elts:
        # 每个元素必须是 AnnotationDecision.<NAME>，不是裸字符串。
        assert isinstance(element, ast.Attribute)
        assert isinstance(element.value, ast.Name)
        assert element.value.id == "AnnotationDecision"


def test_a_hypothetical_fifth_decision_state_fails_closed(monkeypatch):
    """PR2 将来新增枚举成员时，本 gate 必须**拒绝**它，而不是静默放行。

    这条是注入 E3-4 逼出来的。E3-4 把集合成员判定换成裸 `raw == "pending"` 字符串
    比较，全部 155 条测试照样绿——因为 `AnnotationDecision(raw)` 那一步已经对未知
    取值 fail closed，集合判定唯一剩下的职责就是拒 `pending`，而当前四态下

        decision not in TERMINAL   ⟺   decision is PENDING   ⟺   raw == "pending"

    三种写法同解。差别只在第五个成员出现时显现：新成员能被枚举解析成功，然后
    裸字符串比较放行它，集合判定拒绝它。**新状态从未被判断过是否属于"已完成审核"，
    默认必须拒。**

    用 monkeypatch 把模块看到的枚举换成一个多一个成员的版本来构造这个区分——它忠实
    模拟了"PR2 加了一个状态"：新成员同样不在冻结的
    `COMPLETED_DECISION_TERMINAL_STATES_V1` 里。
    """
    import enum

    from evaluation.characterbench.calibration.io import decision_artifact

    class ExtendedDecision(str, enum.Enum):
        HUMAN_CONFIRMED = "human_confirmed"
        REJECTED = "rejected"
        UNSUPPORTED = "unsupported"
        PENDING = "pending"
        DISPUTED = "disputed"          # PR2 将来可能新增的第五态

    monkeypatch.setattr(decision_artifact, "AnnotationDecision", ExtendedDecision)

    # 前四态行为不变——证明 monkeypatch 本身没有改变既有语义。
    assert assert_completed_decision_terminal_state_v1(
        annotation_dict("human_confirmed"), WHERE
    ) is None
    with pytest.raises(ValueError):
        assert_completed_decision_terminal_state_v1(annotation_dict("pending"), WHERE)

    # 第五态：能解析成功，但不在允许集合里 —— 必须拒。
    with pytest.raises(ValueError):
        assert_completed_decision_terminal_state_v1(annotation_dict("disputed"), WHERE)


# ---------------------------------------------------------------------------
# fail closed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value", ["approved", "confirmed", "HUMAN_CONFIRMED", "Pending", "", "human confirmed"],
)
def test_an_unrecognised_decision_value_fails_closed(value):
    """不认识的取值一律拒绝，不猜、不折叠大小写。

    这同时覆盖"PR2 将来新增枚举成员"的情形：新成员不在允许集合里，走同一条拒绝路径。
    """
    with pytest.raises(ValueError) as excinfo:
        assert_completed_decision_terminal_state_v1(annotation_dict(value), WHERE)
    assert "decisions[0].annotation.decision" in str(excinfo.value)


def test_missing_decision_key_fails_closed():
    payload = annotation_dict("human_confirmed")
    del payload["decision"]
    with pytest.raises(ValueError, match="decision"):
        assert_completed_decision_terminal_state_v1(payload, WHERE)


@pytest.mark.parametrize("value", [None, 1, [], {}, True])
def test_non_string_decision_fails_closed(value):
    with pytest.raises(ValueError, match="decision"):
        assert_completed_decision_terminal_state_v1(annotation_dict(value), WHERE)


@pytest.mark.parametrize("value", [None, 1, "x", [], ()])
def test_non_object_annotation_fails_closed(value):
    with pytest.raises(ValueError):
        assert_completed_decision_terminal_state_v1(value, WHERE)


def test_entry_index_appears_in_the_diagnostic():
    with pytest.raises(ValueError) as excinfo:
        assert_completed_decision_terminal_state_v1(
            annotation_dict("pending"), "decisions[3]"
        )
    assert "decisions[3].annotation.decision" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 数据边界
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field", ["evidence", "reviewer", "note", "review_timestamp"])
def test_diagnostics_never_echo_annotation_values(field):
    """`evidence_span` / `reviewer` / `note` 都在 annotation 里，都不得进诊断。

    `mapping_candidate_id` 不在此列——本 gate 只收 annotation，不收 entry，
    候选 ID 在结构上就到不了这里。
    """
    payload = annotation_dict("pending", **{field: LEAK_CANARY})
    with pytest.raises(ValueError) as excinfo:
        assert_completed_decision_terminal_state_v1(payload, WHERE)
    assert LEAK_CANARY not in str(excinfo.value)
    assert LEAK_CANARY not in repr(excinfo.value)


def test_the_gate_signature_cannot_see_the_candidate_id():
    """结构性保证：gate 的入参里根本没有 entry，因此 ID 泄漏不是"没写出来"而是"传不进来"。"""
    import inspect

    parameters = inspect.signature(assert_completed_decision_terminal_state_v1).parameters
    assert list(parameters) == ["annotation", "where"]
