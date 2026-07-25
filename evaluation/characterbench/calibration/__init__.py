"""A3-MC 人工校准的内存内核心。"""

from .schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
    RuleOutput,
    source_occurrence_to_dict,
)
from .validation import (
    CalibrationValidationError,
    require_valid_calibration_record,
    validate_calibration_record,
)

__all__ = [
    "AnnotationDecision",
    "CalibrationRecord",
    "CorrectedConstraint",
    "EvidenceAnnotation",
    "HumanAnnotation",
    "OwnerAnnotation",
    "RuleOutput",
    "source_occurrence_to_dict",
    "CalibrationValidationError",
    "require_valid_calibration_record",
    "validate_calibration_record",
]
