"""#15 Phase 1.5 evaluation reason-code 封闭合同。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pytest

import persona_consistency as pc


EXPECTED_REASON_STATUS = {
    "NO_APPLICABLE_CONSTRAINT_IN_SNAPSHOT": "not_applicable",
    "SNAPSHOT_UNAVAILABLE": "not_evaluable",
    "SNAPSHOT_SCHEMA_MISMATCH": "not_evaluable",
    "EVALUATOR_UNAVAILABLE": "not_evaluable",
    "INTERNAL_ERROR": "failed",
}


def test_evaluation_reason_code_vocabulary_is_exactly_five_values():
    assert {code.value for code in pc.EvaluationReasonCode} == set(
        EXPECTED_REASON_STATUS
    )
    assert "CANDIDATE_BINDING_MISMATCH" not in {
        code.value for code in pc.EvaluationReasonCode
    }


@pytest.mark.parametrize(
    ("reason_value", "expected_status"), EXPECTED_REASON_STATUS.items()
)
def test_named_reason_code_validator_enforces_each_status_mapping(
    reason_value: str, expected_status: str
):
    code = pc.EvaluationReasonCode(reason_value)

    assert pc.validate_evaluation_reason_codes(expected_status, (code,)) == (code,)

    wrong_status = "failed" if expected_status != "failed" else "not_evaluable"
    with pytest.raises(pc.PersonaSignalContractError):
        pc.validate_evaluation_reason_codes(wrong_status, (code,))


def test_named_reason_code_validator_rejects_an_out_of_vocabulary_value():
    with pytest.raises(pc.PersonaSignalContractError):
        pc.validate_evaluation_reason_codes(
            "not_evaluable", ("SYNTHETIC_REASON_OUTSIDE_CONTRACT",)
        )


def test_completed_status_accepts_only_an_empty_reason_code_sequence():
    assert pc.validate_evaluation_reason_codes("completed", ()) == ()

    with pytest.raises(pc.PersonaSignalContractError):
        pc.validate_evaluation_reason_codes(
            "completed", (pc.EvaluationReasonCode.EVALUATOR_UNAVAILABLE,)
        )
