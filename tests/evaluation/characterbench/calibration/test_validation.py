import dataclasses
from dataclasses import replace

import pytest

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
    require_valid_calibration_record,
    validate_calibration_record,
)


def pending_record(make_candidate, **candidate_kwargs):
    return CalibrationRecord.pending_from_candidate(
        make_candidate(**candidate_kwargs), batch="batch1", sampling_reason="测试"
    )


def completed_annotation(record, decision, owner_role="persona", corrected=None, matches=None):
    # evidence 锚在 source_fact_text 而不是 raw_fact_text：校验器比对的就是
    # source_fact_text（raw 是清洗前的原文，真实数据里两者不同）。夹具里两者
    # 相等时这个选择看不出差别，见 test_evidence_span_must_come_from_source_text。
    occurrence = record.source_occurrences[0]
    return HumanAnnotation(
        decision,
        matches,
        OwnerAnnotation(owner_role, record.character_name),
        corrected,
        EvidenceAnnotation(occurrence.occurrence_id(), occurrence.source_fact_text),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )


def test_pending_record_is_valid(make_candidate):
    assert validate_calibration_record(pending_record(make_candidate)) == []


# 七个人工字段各配一个"非 null 就该被拒"的值。原来只覆盖了 note 一个，
# 于是一条 pending 记录带着上一轮遗留的 owner / evidence / reviewer /
# review_timestamp / matches_rule_output 也照样被当成"从没人碰过"。
_PENDING_FIELD_CASES = {
    "matches_rule_output": lambda record: True,
    "owner": lambda record: OwnerAnnotation("persona", record.character_name),
    "corrected_constraint": lambda record: CorrectedConstraint(
        "identity_fact", "personality", None, None, None, "性格开朗", None, None
    ),
    "evidence": lambda record: EvidenceAnnotation(
        record.source_occurrences[0].occurrence_id(),
        record.source_occurrences[0].source_fact_text,
    ),
    "reviewer": lambda record: "reviewer_a",
    "review_timestamp": lambda record: "2026-08-01T10:30:00+08:00",
    "note": lambda record: "不应填写",
}


@pytest.mark.parametrize("field_name", sorted(_PENDING_FIELD_CASES))
def test_pending_rejects_any_non_null_human_field(make_candidate, field_name):
    record = pending_record(make_candidate)
    value = _PENDING_FIELD_CASES[field_name](record)
    invalid = replace(record, annotation=replace(record.annotation, **{field_name: value}))
    assert any("全部人工字段必须为 null" in p for p in validate_calibration_record(invalid))


def test_pending_case_table_covers_every_human_field():
    # 守的是上面那张表自己：HumanAnnotation 加一个字段而表没跟着加，新字段就会
    # 悄悄回到"没人检查它是不是 null"的状态。
    assert {
        field.name for field in dataclasses.fields(HumanAnnotation)
    } - {"decision"} == set(_PENDING_FIELD_CASES)


@pytest.mark.parametrize(
    ("candidate_kwargs", "corrected"),
    [
        (
            {},
            CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None),
        ),
        (
            {
                "constraint_type_candidate": "relationship",
                "subtype_candidate": None,
                "relation": "sibling",
                "status": "current",
                "subject": "虚构角色乙",
                "value": None,
                "raw_fact_text": "大哥是虚构角色乙",
                "source_fact_text": "大哥是虚构角色乙",
            },
            CorrectedConstraint("relationship", None, "sibling", "current", "虚构角色乙", None, None, None),
        ),
        (
            {
                "constraint_type_candidate": "value_boundary",
                "subtype_candidate": None,
                "value": None,
                "topic": "承诺",
                "preferred_position": "重视承诺",
                "raw_fact_text": "他重视承诺",
                "source_fact_text": "他重视承诺",
            },
            CorrectedConstraint("value_boundary", None, None, None, None, None, "承诺", "重视承诺"),
        ),
    ],
)
def test_human_confirmed_accepts_three_constraint_types(make_candidate, candidate_kwargs, corrected):
    record = pending_record(make_candidate, **candidate_kwargs)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=True
    )
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


def test_human_confirmed_requires_persona_owner(make_candidate):
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None)
    annotation = completed_annotation(
        record,
        AnnotationDecision.HUMAN_CONFIRMED,
        owner_role="other",
        corrected=corrected,
        matches=True,
    )
    assert any("owner.role 必须是 persona" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_human_confirmed_requires_corrected_constraint(make_candidate):
    # 去掉这条必填要求之后，紧跟着的 `elif corrected is not None` 会连语义比对
    # 一起跳过：一条 human_confirmed 记录可以既没有订正结果、也没有任何人检查过
    # matches_rule_output 说得对不对。而"人工订正后的 constraint"正是整个校准集
    # 最有价值的产出，它不能是可选的。
    record = pending_record(make_candidate)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=None, matches=True
    )
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("corrected_constraint 必填" in p for p in problems)


def test_matches_rule_output_must_be_a_real_bool(make_candidate):
    # 用 1 而不是字符串："必须是布尔值"这条检查若被放松成 `is None`，1 会溜到
    # 下面的语义比对里，而 1 == True 在 Python 里成立，比对也一起通过——
    # 于是整条记录零问题返回。corrected 刻意与 rule_output 语义完全一致，
    # 就是为了让 expected 恰好是 True，把这条放松的后果暴露成"全绿"。
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint(
        "identity_fact", "personality", None, None, None, "性格开朗", None, None
    )
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=1
    )
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("必须是布尔值" in p for p in problems)


def test_matches_rule_output_must_equal_semantic_comparison(make_candidate):
    record = pending_record(
        make_candidate,
        constraint_type_candidate="relationship",
        subtype_candidate=None,
        relation="parent",
        status="current",
        subject="李红",
        value=None,
        raw_fact_text="妈妈是李红",
        source_fact_text="妈妈是李红",
    )
    corrected = CorrectedConstraint("relationship", None, "sibling", "current", "李红", None, None, None)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=True
    )
    assert any("matches_rule_output" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_human_confirmed_accepts_legitimate_divergence(make_candidate):
    # 与上面的 test_matches_rule_output_must_equal_semantic_comparison 是一对：
    # 同一个候选/corrected组合（rule_output是parent，人工订正成sibling），
    # 复用同一份已经证明"真实存在语义分歧"的fixture。上面那个测试断言
    # matches=True时被拒绝；这个测试断言matches=False（如实记录分歧）时
    # 必须放行——这是标注员记录"规则输出错了"这一最有价值场景的合法路径，
    # 不能被误判成非法。
    record = pending_record(
        make_candidate,
        constraint_type_candidate="relationship",
        subtype_candidate=None,
        relation="parent",
        status="current",
        subject="李红",
        value=None,
        raw_fact_text="妈妈是李红",
        source_fact_text="妈妈是李红",
    )
    corrected = CorrectedConstraint("relationship", None, "sibling", "current", "李红", None, None, None)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


@pytest.mark.parametrize("decision", [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED])
def test_rejected_and_unsupported_require_review_fields(make_candidate, decision):
    record = pending_record(make_candidate)
    annotation = HumanAnnotation(decision, None, None, None, None, None, None, None)
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("owner 必填" in p for p in problems)
    assert any("evidence 必填" in p for p in problems)
    assert any("reviewer 必填" in p for p in problems)
    assert any("review_timestamp 必填" in p for p in problems)


@pytest.mark.parametrize("blank", ["", " ", "   ", "\t", "\n"])
@pytest.mark.parametrize("field_name", ["reviewer", "review_timestamp"])
def test_reviewer_and_timestamp_reject_whitespace_only(make_candidate, field_name, blank):
    # _nonblank() 去掉 .strip() 之后全套仍然全绿：署名栏填几个空格就算签过字，
    # 时间戳填一个 tab 就算记过时间。空白串在这里不是理论边界，是复制粘贴的
    # 常见残留。
    record = pending_record(make_candidate)
    annotation = replace(
        completed_annotation(record, AnnotationDecision.REJECTED, owner_role="other"),
        **{field_name: blank},
    )
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any(f"{field_name} 必填" in p for p in problems)


@pytest.mark.parametrize("decision", [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED])
def test_rejected_and_unsupported_fully_valid_record_is_valid(make_candidate, decision):
    # rejected/unsupported是最常被人工使用的状态之一（"这条事实不属于这个
    # persona"），必须有一个正例证明合法字段组合真的能通过校验，而不是只
    # 验证了各种非法组合会被拒绝。
    record = pending_record(make_candidate)
    annotation = completed_annotation(record, decision, owner_role="other")
    # 钉住合法的null组合，防止completed_annotation默认值被悄悄改动后，
    # 这个测试还在断言[]却已经不是在验证同一件事。
    assert annotation.corrected_constraint is None
    assert annotation.matches_rule_output is None
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


@pytest.mark.parametrize("decision", [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED])
def test_rejected_and_unsupported_forbid_corrected_constraint_and_matches(make_candidate, decision):
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None)
    annotation = completed_annotation(
        record, decision, corrected=corrected, matches=False
    )
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("corrected_constraint 必须为 null" in p for p in problems)
    assert any("matches_rule_output 必须为 null" in p for p in problems)


def test_duplicate_occurrence_id_fails_without_first_match_fallback(make_candidate):
    # CalibrationRecord.__post_init__ 现在也拒重复 occurrence_id，所以这条记录
    # 已经**构造不出来**了，必须绕过构造器才能测到 validator 这一层。
    #
    # 为什么两层都要留：构造器守的是"坏记录进不了内存"，validator 守的是
    # "evidence 定位不得退化成取第一条"。两者的触发时机不同——构造器在批次载入时
    # 就炸，validator 在标注校验时炸；而 validator 也可能被喂入并非由本进程构造的
    # 记录。删掉任何一层，另一层都不会变红，所以必须各自钉住。
    occurrence = make_candidate().source_occurrences[0]
    record = pending_record(make_candidate)
    object.__setattr__(record, "source_occurrences", (occurrence, occurrence))

    problems = validate_calibration_record(record)
    assert problems == [
        "当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"
    ]


def test_constructor_rejects_duplicate_occurrence_id_before_validation(make_candidate):
    # 上面那条要靠 object.__setattr__ 才能造出坏记录，本身就是构造器已经拦住的
    # 证明——但那是间接证明，构造器守卫删掉后上面那条仍然全绿。这条直接钉住。
    occurrence = make_candidate().source_occurrences[0]
    with pytest.raises(ValueError, match="occurrence_id"):
        pending_record(make_candidate, source_occurrences=[occurrence, occurrence])


def test_evidence_must_belong_to_current_candidate(make_candidate):
    record = pending_record(make_candidate)
    foreign = make_candidate(
        source_record_uid="uid_foreign",
        source_fact_text="外部原文",
        raw_fact_text="外部原文",
    ).source_occurrences[0]
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(foreign.occurrence_id(), "外部原文"),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert any("不属于当前候选" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def _record_with_distinct_raw_and_source(make_candidate):
    # 其余每个夹具都让 raw_fact_text == source_fact_text，于是"证据锚在哪一个
    # 字段上"完全不可观测。生产里两者必然不同（raw 是清洗前的原文），锚错字段
    # 的后果是标注人在清洗后的文本里根本找不到自己引用的那句话。
    return pending_record(
        make_candidate,
        source_fact_text="妈妈是李红",
        raw_fact_text="妈妈是李红（清洗前残留）",
    )


def test_evidence_span_must_come_from_source_text(make_candidate):
    record = _record_with_distinct_raw_and_source(make_candidate)
    occurrence = record.source_occurrences[0]
    assert occurrence.raw_fact_text != occurrence.source_fact_text
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(occurrence.occurrence_id(), "妈妈是李红"),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


def test_evidence_span_only_present_in_raw_text_is_rejected(make_candidate):
    # 与上一条成对：只出现在 raw_fact_text 里的片段必须被拒。把校验器里的
    # source_fact_text 换成 raw_fact_text，上一条依然全绿（"妈妈是李红"同时是
    # 两者的子串），只有这一条会红。
    record = _record_with_distinct_raw_and_source(make_candidate)
    occurrence = record.source_occurrences[0]
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(occurrence.occurrence_id(), "清洗前残留"),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert any(
        "精确子串" in p
        for p in validate_calibration_record(replace(record, annotation=annotation))
    )


@pytest.mark.parametrize(("span", "fragment"), [("", "不能为空"), ("不存在的证据", "精确子串")])
def test_evidence_span_is_nonempty_exact_substring(make_candidate, span, fragment):
    record = pending_record(make_candidate)
    occurrence = record.source_occurrences[0]
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(occurrence.occurrence_id(), span),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


@pytest.mark.parametrize(
    ("corrected", "fragment"),
    [
        (CorrectedConstraint("identity_fact", "bad", None, None, None, "值", None, None), "subtype"),
        (CorrectedConstraint("relationship", None, "bad", "current", "某人", None, None, None), "relation"),
        (CorrectedConstraint("relationship", None, "friend", "bad", "某人", None, None, None), "status"),
        (CorrectedConstraint("value_boundary", None, None, None, None, None, "", "立场"), "topic"),
        # 三个类型各自的"必填内容不能为空"。原来只有 value_boundary.topic 有空串
        # 用例，另外三条删掉全套仍然全绿——那意味着一条订正结果可以只有类型标签
        # 而没有任何内容。空白串与空串一起覆盖：_nonblank() 去掉 .strip() 时只有
        # 空白串那一半会红。
        (CorrectedConstraint("identity_fact", "personality", None, None, None, "", None, None), "identity_fact.value"),
        (CorrectedConstraint("identity_fact", "personality", None, None, None, "   ", None, None), "identity_fact.value"),
        (CorrectedConstraint("relationship", None, "friend", "current", "", None, None, None), "relationship.subject"),
        (CorrectedConstraint("relationship", None, "friend", "current", "   ", None, None, None), "relationship.subject"),
        (CorrectedConstraint("value_boundary", None, None, None, None, None, "   ", "立场"), "value_boundary.topic"),
        (CorrectedConstraint("value_boundary", None, None, None, None, None, "承诺", ""), "value_boundary.preferred_position"),
        (CorrectedConstraint("value_boundary", None, None, None, None, None, "承诺", "   "), "value_boundary.preferred_position"),
    ],
)
def test_corrected_constraint_rejects_invalid_shape(make_candidate, corrected, fragment):
    record = pending_record(make_candidate)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_corrected_constraint_rejects_unknown_type(make_candidate):
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint("unknown_type", None, None, None, None, None, None, None)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert any(
        "constraint_type 非法" in p
        for p in validate_calibration_record(replace(record, annotation=annotation))
    )


# 每个类型都必须逐个字段列全，而不是各挑一个代表：原来每个类型只试了一个越界
# 字段，剩下的 3-4 个从 `any(...)` 元组里删掉都不会被发现。跨类型字段混填的
# 后果是一条订正结果同时声称自己是两种 constraint，下游按 constraint_type 分派
# 时会静默丢掉另一半。
_IDENTITY_BASE = ("identity_fact", "personality", None, None, None, "性格开朗", None, None)
_RELATIONSHIP_BASE = ("relationship", None, "sibling", "current", "某人", None, None, None)
_VALUE_BOUNDARY_BASE = ("value_boundary", None, None, None, None, None, "承诺", "重视承诺")
_FIELD_ORDER = (
    "constraint_type", "subtype", "relation", "status",
    "subject", "value", "topic", "preferred_position",
)


def _with_field(base, field_name, value):
    values = list(base)
    values[_FIELD_ORDER.index(field_name)] = value
    return CorrectedConstraint(*values)


@pytest.mark.parametrize(
    ("base", "field_name", "value", "fragment"),
    [
        (_IDENTITY_BASE, "relation", "sibling", "identity_fact 不得填写其他类型字段"),
        (_IDENTITY_BASE, "status", "current", "identity_fact 不得填写其他类型字段"),
        (_IDENTITY_BASE, "subject", "某人", "identity_fact 不得填写其他类型字段"),
        (_IDENTITY_BASE, "topic", "承诺", "identity_fact 不得填写其他类型字段"),
        (_IDENTITY_BASE, "preferred_position", "重视承诺", "identity_fact 不得填写其他类型字段"),
        (_RELATIONSHIP_BASE, "subtype", "personality", "relationship 不得填写其他类型字段"),
        (_RELATIONSHIP_BASE, "value", "性格开朗", "relationship 不得填写其他类型字段"),
        (_RELATIONSHIP_BASE, "topic", "承诺", "relationship 不得填写其他类型字段"),
        (_RELATIONSHIP_BASE, "preferred_position", "重视承诺", "relationship 不得填写其他类型字段"),
        (_VALUE_BOUNDARY_BASE, "subtype", "personality", "value_boundary 不得填写其他类型字段"),
        (_VALUE_BOUNDARY_BASE, "relation", "sibling", "value_boundary 不得填写其他类型字段"),
        (_VALUE_BOUNDARY_BASE, "status", "current", "value_boundary 不得填写其他类型字段"),
        (_VALUE_BOUNDARY_BASE, "subject", "某人", "value_boundary 不得填写其他类型字段"),
        (_VALUE_BOUNDARY_BASE, "value", "性格开朗", "value_boundary 不得填写其他类型字段"),
    ],
)
def test_corrected_constraint_rejects_cross_type_field(
    make_candidate, base, field_name, value, fragment
):
    record = pending_record(make_candidate)
    corrected = _with_field(base, field_name, value)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_require_valid_raises_joined_problems(make_candidate):
    record = pending_record(make_candidate)
    invalid = replace(record, annotation=replace(record.annotation, note="不应填写"))
    with pytest.raises(CalibrationValidationError, match="pending"):
        require_valid_calibration_record(invalid)


# ---------------------------------------------------------------------------
# 兜底分支「decision 未被任何校验分支覆盖」：可达性 + 诊断不回显值（`#68` 数据边界）
# ---------------------------------------------------------------------------

_ECHO_SENTINEL = "LEAK-SENTINEL-decision-value"


class _ReprEchoProbe:
    """`repr()` 与 `str()` 都吐出 sentinel 的探针。

    比直接塞一个字符串更有判别性：字符串版只能证明「这一个值没被打印」，而任何
    对值调用 `repr()` / `str()` / f-string 插值的实现，都会被本探针抓到——它证明的是
    诊断**根本没有读取值**，而不是恰好这次读到的东西不敏感。
    """

    def __repr__(self) -> str:  # pragma: no cover - 只在断言失败时才会被真正打印
        return _ECHO_SENTINEL

    __str__ = __repr__


def _decision_replaced(make_candidate, decision):
    """除 `decision` 外一切合法的记录——**判别性输入**。

    刻意不用 pending 记录改 decision：那样 `_required_review_fields()` 会顺手报出
    owner / evidence / reviewer / review_timestamp 四条无关 problem，兜底分支被整条
    删掉时异常照样抛出，「未知 decision 被静默放行」就变得无法证伪。这里让兜底分支
    成为唯一可能的失败原因。
    """
    record = pending_record(make_candidate)
    return replace(record, annotation=completed_annotation(record, decision))


def test_a_non_enum_decision_survives_construction_and_is_the_sole_problem(make_candidate):
    """本组用例的**可证伪前提**：非枚举 decision 能被正常构造，且只触发兜底分支。

    构造侧不需要 `object.__setattr__` 之类的低层篡改——类型注解运行时不生效，
    `HumanAnnotation` 也没有 `__post_init__`。这条不成立时（比如将来加了 exact-enum
    构造检查），兜底分支就不再可达，下面几条会退化成什么都没测；届时本条先转红，
    提示重新判定，而不是让它们静默空跑。

    `len(problems) == 1` 同时钉住判别性：兜底分支被删掉时这条立刻转红，
    而不是被别的必填检查遮蔽。
    """
    record = _decision_replaced(make_candidate, _ECHO_SENTINEL)

    assert record.annotation.decision == _ECHO_SENTINEL
    assert not isinstance(record.annotation.decision, AnnotationDecision)
    assert "__post_init__" not in HumanAnnotation.__dict__
    assert len(validate_calibration_record(record)) == 1


@pytest.mark.parametrize("decision", [_ECHO_SENTINEL, _ReprEchoProbe()])
def test_unknown_decision_is_rejected_without_echoing_the_value(make_candidate, decision):
    problems = validate_calibration_record(_decision_replaced(make_candidate, decision))

    assert any("未被任何校验分支覆盖" in p for p in problems), "兜底分支没有报告问题"
    assert not any(_ECHO_SENTINEL in p for p in problems), "诊断回显了 decision 的值"
    assert any(type(decision).__name__ in p for p in problems), "诊断没有报出类型名"


@pytest.mark.parametrize("decision", [_ECHO_SENTINEL, _ReprEchoProbe()])
def test_the_raised_exception_does_not_carry_the_decision_value(make_candidate, decision):
    """异常是这条诊断真正外泄的载体：`#68` B2-D 之后 release 路径会把它抛到产物边界。"""
    with pytest.raises(CalibrationValidationError) as excinfo:
        require_valid_calibration_record(_decision_replaced(make_candidate, decision))

    assert _ECHO_SENTINEL not in str(excinfo.value)
    assert not any(_ECHO_SENTINEL in str(arg) for arg in excinfo.value.args)
