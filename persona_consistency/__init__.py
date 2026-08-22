"""人设一致性信号（`#15` B2-SIGNAL）。"""
from persona_consistency.artifact_projection import (
    project_persona_signal_payload_for_artifact,
)
from persona_consistency.status import (
    ARBITRATION_DISPOSITION_VALUES,
    EVALUATION_STATUS_VALUES,
    disposition_for,
)
from persona_consistency.models import (
    FindingCode,
    PersonaConsistencyPayload,
    PersonaSignalContractError,
    PersonaSnapshotRef,
)

__all__ = [
    "ARBITRATION_DISPOSITION_VALUES",
    "EVALUATION_STATUS_VALUES",
    "FindingCode",
    "PersonaConsistencyPayload",
    "PersonaSignalContractError",
    "PersonaSnapshotRef",
    "disposition_for",
    "project_persona_signal_payload_for_artifact",
]
