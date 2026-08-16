from __future__ import annotations

from typing import Optional

from persona_schema import IdentitySubtype
from evaluation.characterbench.mapping.layer1_5_types import (
    ALLOWED_RELATION_STATUS,
    ALLOWED_RELATION_TYPES,
)
from .schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
)


class CalibrationValidationError(ValueError):
    """人工校准记录没有满足冻结 schema。"""


def _nonblank(value: Optional[str]) -> bool:
    return bool(value and value.strip())


def _validate_corrected_constraint(corrected: CorrectedConstraint) -> list[str]:
    problems: list[str] = []
    if corrected.constraint_type not in {"identity_fact", "relationship", "value_boundary"}:
        return ["corrected_constraint.constraint_type 非法"]
    if corrected.constraint_type == "identity_fact":
        if corrected.subtype not in {item.value for item in IdentitySubtype}:
            problems.append("identity_fact.subtype 不在枚举内")
        if not _nonblank(corrected.value):
            problems.append("identity_fact.value 不能为空")
        if any(v is not None for v in (
            corrected.relation, corrected.status, corrected.subject,
            corrected.topic, corrected.preferred_position,
        )):
            problems.append("identity_fact 不得填写其他类型字段")
    elif corrected.constraint_type == "relationship":
        if corrected.relation not in ALLOWED_RELATION_TYPES:
            problems.append("relationship.relation 不在枚举内")
        if corrected.status not in ALLOWED_RELATION_STATUS:
            problems.append("relationship.status 不在枚举内")
        if not _nonblank(corrected.subject):
            problems.append("relationship.subject 不能为空")
        if any(v is not None for v in (
            corrected.subtype, corrected.value, corrected.topic,
            corrected.preferred_position,
        )):
            problems.append("relationship 不得填写其他类型字段")
    else:
        if not _nonblank(corrected.topic):
            problems.append("value_boundary.topic 不能为空")
        if not _nonblank(corrected.preferred_position):
            problems.append("value_boundary.preferred_position 不能为空")
        if any(v is not None for v in (
            corrected.subtype, corrected.relation, corrected.status,
            corrected.subject, corrected.value,
        )):
            problems.append("value_boundary 不得填写其他类型字段")
    return problems


def _validate_evidence(record: CalibrationRecord, evidence: EvidenceAnnotation) -> list[str]:
    occurrence_by_id = {o.occurrence_id(): o for o in record.source_occurrences}
    if len(occurrence_by_id) != len(record.source_occurrences):
        # 冗余防御：validate_calibration_record 已经在最前面做过同样的去重
        # 断言并提前 return，走公开入口时永远到不了这一行。保留它是为了
        # 任何绕过公开入口、直接调用 _validate_evidence 的代码，遇到重复
        # occurrence_id 时也不会退化成"取第一条匹配"——删掉这里不会改变
        # 当前对外行为，但会让这个内部函数脱离外层保护时不再安全。
        return ["当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"]
    occurrence = occurrence_by_id.get(evidence.occurrence_id)
    if occurrence is None:
        return ["evidence.occurrence_id 不属于当前候选"]
    # 必须先判"非空"再判"是子串"：空字符串是任何字符串的子串，
    # `"" in text` 恒为 True。如果子串检查排在前面（或非空检查被删掉），
    # 空 evidence_span 会静默通过子串校验，看起来验证过了、实际什么都
    # 没验证。layer1_5_types.py 对同一个坑有相同注释，这里保持一致。
    if not evidence.evidence_span.strip():
        return ["evidence.evidence_span 不能为空"]
    if evidence.evidence_span not in occurrence.source_fact_text:
        return ["evidence.evidence_span 必须是来源原文的精确子串"]
    return []


def _required_review_fields(annotation: HumanAnnotation) -> list[str]:
    problems: list[str] = []
    if annotation.owner is None:
        problems.append("owner 必填")
    if annotation.evidence is None:
        problems.append("evidence 必填")
    if not _nonblank(annotation.reviewer):
        problems.append("reviewer 必填")
    if not _nonblank(annotation.review_timestamp):
        problems.append("review_timestamp 必填")
    return problems


def validate_calibration_record(record: CalibrationRecord) -> list[str]:
    # 去重断言必须排在任何按 occurrence_id 查找之前：如果先查找、查到就用，
    # 遇到重复 id 时会悄悄退化成"取第一条匹配"，这个选择依赖 occurrences
    # 列表的输入顺序，而顺序从来不是稳定语义——一个被错误绑定的 evidence
    # 会污染下游所有基于它的比较。所以这里必须先让重复 id 直接失败，
    # 而不是留一个隐式的、看似合理的兜底。
    ids = [o.occurrence_id() for o in record.source_occurrences]
    if len(ids) != len(set(ids)):
        return ["当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"]

    annotation = record.annotation
    if annotation.decision is AnnotationDecision.PENDING:
        fields = (
            annotation.matches_rule_output, annotation.owner,
            annotation.corrected_constraint, annotation.evidence,
            annotation.reviewer, annotation.review_timestamp, annotation.note,
        )
        return [] if all(v is None for v in fields) else ["pending 时全部人工字段必须为 null"]

    problems = _required_review_fields(annotation)
    if annotation.evidence is not None:
        problems.extend(_validate_evidence(record, annotation.evidence))

    if annotation.decision is AnnotationDecision.HUMAN_CONFIRMED:
        if annotation.owner is not None and annotation.owner.role != "persona":
            # human_confirmed 要求 owner.role == persona：owner 是别的实体，
            # 说明这条 constraint 根本不属于当前 persona，那种情况定义上就该
            # 是 rejected。放行成 confirmed 会把别的角色的事实混进这个
            # persona 的 constraint 集合。
            problems.append("human_confirmed 时 owner.role 必须是 persona")
        if annotation.corrected_constraint is None:
            problems.append("human_confirmed 时 corrected_constraint 必填")
        else:
            problems.extend(_validate_corrected_constraint(annotation.corrected_constraint))
        if not isinstance(annotation.matches_rule_output, bool):
            problems.append("human_confirmed 时 matches_rule_output 必须是布尔值")
        elif annotation.corrected_constraint is not None:
            expected = record.rule_output.semantic_tuple() == annotation.corrected_constraint.semantic_tuple()
            if annotation.matches_rule_output != expected:
                problems.append("matches_rule_output 与语义字段比较结果不一致")
    elif annotation.decision in {AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED}:
        if annotation.corrected_constraint is not None:
            problems.append(f"{annotation.decision.value} 时 corrected_constraint 必须为 null")
        if annotation.matches_rule_output is not None:
            problems.append(f"{annotation.decision.value} 时 matches_rule_output 必须为 null")
    else:
        # 有两种到达方式，诊断必须同时对两者成立：
        #
        #   1. `AnnotationDecision` 将来加了成员，却忘了在本函数里补分支。现有四个
        #      成员已被穷举（PENDING 在上面提前 return，其余三个由前两个分支覆盖），
        #      所以加成员时这条兜底是唯一还会说话的地方。删掉它的版本会把一条**完全
        #      没被校验过**的记录当成合法记录放行——那正是最不该静默通过的形态。
        #      理由与 _validate_evidence 的去重防御、sampling._fill_to_target 的
        #      候选池耗尽守卫一致；不为了覆盖率删它，也不构造假枚举成员去够它。
        #
        #   2. `decision` 根本不是 `AnnotationDecision`。类型注解在运行时不生效，
        #      `HumanAnnotation` 没有 `__post_init__`，`CalibrationRecord.__post_init__`
        #      也不看 annotation，所以 `dataclasses.replace(annotation, decision=<任意
        #      对象>)` 能被正常构造、通过 core 不变量，一路到达这里。（此处原注释写的
        #      「公开路径到不了这里」是假事实，实测可达。）
        #
        # 因此**只报类型名，不回显值**（`#68` 数据边界：诊断只报字段名与类型名）。
        # 情形 2 的值是调用方提供的任意对象，`{...!r}` 会把它原样拼进
        # CalibrationValidationError；`#68` B2-D 之后 release 路径逐条调用本 validator，
        # 这条异常因此是产物边界上的生产可达诊断，不能带值。
        #
        # 类型名本身已经分开了两种情形：`AnnotationDecision` = 情形 1（忘了补分支），
        # 其他任何类型 = 情形 2（decision 压根不是枚举）。
        problems.append(
            f"decision 未被任何校验分支覆盖，实得类型 {type(annotation.decision).__name__}"
        )
    return problems


def require_valid_calibration_record(record: CalibrationRecord) -> None:
    problems = validate_calibration_record(record)
    if problems:
        raise CalibrationValidationError("\n".join(problems))
