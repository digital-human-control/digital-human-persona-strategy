"""Phase 1.5 单轮 Persona consistency detector。

模块只消费候选回复的字段并返回 persona 信号内容；公共候选类型与
``RuntimeSignal`` 外壳仍由跨组合同拥有。
"""
from __future__ import annotations

import hashlib
from typing import Protocol

from persona_schema import PersonaConstraints

from persona_consistency.models import (
    ConstraintEvaluationUnavailable,
    EvaluationReasonCode,
    FindingCode,
    PersonaConsistencyPayload,
    PersonaSignalInputError,
    PersonaSnapshotRef,
    SUPPORTED_CONSTRAINT_TYPES,
)
from persona_consistency.status import (
    disposition_for,
    validate_evaluation_reason_codes,
)


class _ConflictEvaluator(Protocol):
    """Evaluator port：只判断单条 constraint 是否与候选文本冲突。"""

    def evaluate_conflict(self, *, candidate_text: str, constraint: object) -> bool:
        ...


# 这是 type -> schema 字段 / finding 的映射，不是顺序 authority。遍历处始终对
# constraint_type 字符串显式排序。刻意不依赖映射插入顺序或 schema 字段顺序。
_CONSTRAINT_RULES = {
    "value_boundary": ("value_boundaries", FindingCode.VALUE_BOUNDARY_CONFLICT),
    "relationship": (
        "relationships",
        FindingCode.CONFIRMED_RELATION_CONTRADICTION,
    ),
    "identity_fact": (
        "identity_facts",
        FindingCode.IDENTITY_FACT_CONTRADICTION,
    ),
}

assert frozenset(_CONSTRAINT_RULES) == SUPPORTED_CONSTRAINT_TYPES


def _candidate_binding(
    *, candidate_reply_id: str, reply_text_sha256: str, attempt_index: int
) -> dict:
    """从 CandidateReply 同源字段物化合同 §1.4 的 binding。"""
    return {
        "candidate_reply_id": candidate_reply_id,
        "reply_text_sha256": reply_text_sha256,
        "attempt_index": attempt_index,
    }


def _signal(
    *,
    candidate_binding: dict,
    status: str,
    reason_codes: tuple[EvaluationReasonCode, ...],
    payload: dict,
) -> dict:
    validated_reasons = validate_evaluation_reason_codes(status, reason_codes)
    signal = {
        "candidate_binding": candidate_binding,
        "evaluation_status": status,
        "evaluation_reason_codes": [code.value for code in validated_reasons],
        "payload": payload,
    }
    disposition = disposition_for(status, tuple(payload.get("finding_codes", ())))
    if disposition is not None:
        signal["arbitration_disposition"] = disposition
    return signal


def _non_completed_signal(
    *,
    candidate_binding: dict,
    status: str,
    reason_code: EvaluationReasonCode,
) -> dict:
    return _signal(
        candidate_binding=candidate_binding,
        status=status,
        reason_codes=(reason_code,),
        payload={},
    )


def detect_persona_consistency(
    *,
    candidate_reply_id: str,
    candidate_text: str,
    reply_text_sha256: str,
    attempt_index: int,
    persona_constraints: PersonaConstraints | None,
    persona_snapshot_ref: PersonaSnapshotRef | None,
    evaluator: _ConflictEvaluator,
) -> dict:
    """评估一条候选回复与当前 Persona snapshot 的一致性。"""
    actual_sha256 = hashlib.sha256(candidate_text.encode("utf-8")).hexdigest()
    if actual_sha256 != reply_text_sha256:
        raise PersonaSignalInputError(
            "candidate_text 的 sha256 与 reply_text_sha256 不一致"
        )

    binding = _candidate_binding(
        candidate_reply_id=candidate_reply_id,
        reply_text_sha256=reply_text_sha256,
        attempt_index=attempt_index,
    )

    try:
        if persona_constraints is None or persona_snapshot_ref is None:
            return _non_completed_signal(
                candidate_binding=binding,
                status="not_evaluable",
                reason_code=EvaluationReasonCode.SNAPSHOT_UNAVAILABLE,
            )

        if persona_constraints.schema_version != persona_snapshot_ref.schema_version:
            return _non_completed_signal(
                candidate_binding=binding,
                status="not_evaluable",
                reason_code=EvaluationReasonCode.SNAPSHOT_SCHEMA_MISMATCH,
            )

        applicable_types = [
            constraint_type
            for constraint_type in sorted(_CONSTRAINT_RULES)
            if getattr(
                persona_constraints,
                _CONSTRAINT_RULES[constraint_type][0],
            )
        ]

        if not applicable_types:
            payload = PersonaConsistencyPayload(
                finding_codes=(),
                constraint_ids=(),
                persona_snapshot_ref=persona_snapshot_ref,
                evaluated_constraint_types=(),
            )
            return _signal(
                candidate_binding=binding,
                status="not_applicable",
                reason_codes=(
                    EvaluationReasonCode.NO_APPLICABLE_CONSTRAINT_IN_SNAPSHOT,
                ),
                payload=payload.to_dict(),
            )

        finding_codes: list[FindingCode] = []
        constraint_ids: list[str] = []
        for constraint_type in applicable_types:
            group_name, finding_code = _CONSTRAINT_RULES[constraint_type]
            type_has_conflict = False
            for constraint in getattr(persona_constraints, group_name):
                conflict = evaluator.evaluate_conflict(
                    candidate_text=candidate_text,
                    constraint=constraint,
                )
                # bool 是 port 的全部输出空间。即使 evaluator 返回的 FindingCode
                # 本身是真值，checker 也不得采信；finding 词表映射归 checker。
                if type(conflict) is not bool:
                    raise TypeError("evaluator port 必须返回 bool")
                if conflict:
                    type_has_conflict = True
                    constraint_ids.append(constraint.constraint_id)
            if type_has_conflict:
                finding_codes.append(finding_code)

        payload = PersonaConsistencyPayload(
            finding_codes=tuple(finding_codes),
            constraint_ids=tuple(constraint_ids),
            persona_snapshot_ref=persona_snapshot_ref,
            evaluated_constraint_types=tuple(applicable_types),
        )
        return _signal(
            candidate_binding=binding,
            status="completed",
            reason_codes=(),
            payload=payload.to_dict(),
        )
    except ConstraintEvaluationUnavailable:
        # 承重不变量：任一 applicable type 未完成，整体就不是
        # completed。再结合非 completed 时 payload = {}，可知
        # evaluated_constraint_types 不是进度字段：它只可能是 [] 或完整的
        # applicable 集合，永远无法表达部分覆盖。
        return _non_completed_signal(
            candidate_binding=binding,
            status="not_evaluable",
            reason_code=EvaluationReasonCode.EVALUATOR_UNAVAILABLE,
        )
    except Exception:
        return _non_completed_signal(
            candidate_binding=binding,
            status="failed",
            reason_code=EvaluationReasonCode.INTERNAL_ERROR,
        )
