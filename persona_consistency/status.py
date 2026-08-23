"""`#15` Phase 1 的状态语义与 disposition 规则。

`evaluation_status` 与 `arbitration_disposition` 属于**共享外壳**，其 authority 是
`docs/cross_group_json_interface_v0.1.md` §9，不是本模块。下面两个常量是对 §9 的**引用**，
不是第二份定义；`tests/persona_consistency/test_signal_contract.py` 用独立 oracle 从合同
正文里把取值读出来交叉绑定，文档一改这里就红。
"""
from __future__ import annotations

from persona_consistency.models import (
    EvaluationReasonCode,
    PersonaSignalContractError,
)

# 引自合同 §9，顺序与正文一致。
EVALUATION_STATUS_VALUES: tuple[str, ...] = (
    "completed",
    "not_applicable",
    "not_evaluable",
    "failed",
)

ARBITRATION_DISPOSITION_VALUES: tuple[str, ...] = ("clear", "observe", "block")

_REASON_STATUS = {
    EvaluationReasonCode.NO_APPLICABLE_CONSTRAINT_IN_SNAPSHOT: "not_applicable",
    EvaluationReasonCode.SNAPSHOT_UNAVAILABLE: "not_evaluable",
    EvaluationReasonCode.SNAPSHOT_SCHEMA_MISMATCH: "not_evaluable",
    EvaluationReasonCode.EVALUATOR_UNAVAILABLE: "not_evaluable",
    EvaluationReasonCode.INTERNAL_ERROR: "failed",
}


def validate_evaluation_reason_codes(
    status: str, reason_codes: tuple[EvaluationReasonCode, ...]
) -> tuple[EvaluationReasonCode, ...]:
    """验证 reason-code 封闭性及其与 evaluation status 的映射。"""
    if status not in EVALUATION_STATUS_VALUES:
        raise PersonaSignalContractError(f"未知 evaluation_status: {status!r}")

    validated = tuple(reason_codes)
    for code in validated:
        if not isinstance(code, EvaluationReasonCode):
            raise PersonaSignalContractError(
                f"evaluation_reason_codes 含封闭词表之外的取值: {code!r}"
            )
        if _REASON_STATUS[code] != status:
            raise PersonaSignalContractError(
                f"reason code {code.value!r} 不适用于状态 {status!r}"
            )

    if status == "completed":
        if validated:
            raise PersonaSignalContractError("completed 只能携带空 reason-code 序列")
    elif not validated:
        raise PersonaSignalContractError(
            f"{status!r} 必须携带至少一个已登记 reason code"
        )

    return validated


def disposition_for(status: str, finding_codes: tuple) -> str | None:
    """一期的 disposition 规则。

    只有 `completed` 才有 disposition（§9：只允许在 completed 时存在），其余状态返回
    `None`，表示**该字段不出现**——不是出现一个空值。二者对 Arbiter 不是同一件事。

    一期只产生 `clear` 与 `block`：中间档 `observe` 需要一个已校准的阈值，而阈值校准是
    阶段二的对象。这里刻意不写 observe 分支，而不是写一个永远为假的条件——留一条不可达
    分支，读代码的人会以为它某天会走到。
    """
    if status != "completed":
        return None
    return "block" if finding_codes else "clear"
