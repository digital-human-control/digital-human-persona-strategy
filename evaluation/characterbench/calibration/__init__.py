"""A3-MC 人工校准的内存内核心。"""

from .build_calibration_set import (
    SELECTION_GROUP_ORDER,
    CalibrationCoreBuild,
    SelectionGroup,
    assert_calibration_core_invariants,
    build_calibration_core,
)
from .sampling import (
    SamplingResult,
    one_per_group,
    one_per_group_then_fill_to,
    two_per_group,
)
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
    "SamplingResult",
    "one_per_group",
    "one_per_group_then_fill_to",
    "two_per_group",
    "SELECTION_GROUP_ORDER",
    "CalibrationCoreBuild",
    "SelectionGroup",
    "assert_calibration_core_invariants",
    "build_calibration_core",
]
