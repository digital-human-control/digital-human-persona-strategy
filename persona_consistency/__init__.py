"""人设一致性信号（`#15` B2-SIGNAL）。"""
from persona_consistency.artifact_projection import (
    project_persona_signal_payload_for_artifact,
)
from persona_consistency.checker import detect_persona_consistency
from persona_consistency.status import (
    ARBITRATION_DISPOSITION_VALUES,
    EVALUATION_STATUS_VALUES,
    disposition_for,
    validate_evaluation_reason_codes,
)
from persona_consistency.models import (
    ConstraintEvaluationUnavailable,
    EvaluationReasonCode,
    FindingCode,
    PersonaConsistencyPayload,
    PersonaSignalContractError,
    PersonaSignalInputError,
    PersonaSnapshotRef,
)

__all__ = [
    "ARBITRATION_DISPOSITION_VALUES",
    "ConstraintEvaluationUnavailable",
    "EVALUATION_STATUS_VALUES",
    "EvaluationReasonCode",
    "FindingCode",
    "PersonaConsistencyPayload",
    "PersonaSignalContractError",
    "PersonaSignalInputError",
    "PersonaSnapshotRef",
    "detect_persona_consistency",
    "disposition_for",
    "project_persona_signal_payload_for_artifact",
    "validate_evaluation_reason_codes",
]
