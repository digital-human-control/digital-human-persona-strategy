"""#15 Phase 1.5 单轮 detector 的可执行合同。

所有 persona、constraint、candidate 及文本均为显式 synthetic 值；本测试不读
``data/``，也不携带任何真实逐条 ID 或正文。
"""
from __future__ import annotations

import hashlib
import inspect
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pytest

import persona_consistency as pc
from persona_schema import (
    IdentityFact,
    IdentitySubtype,
    PersonaConstraints,
    ProhibitedItem,
    RelationType,
    Relationship,
    ValueBoundary,
)


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CONTRACT_DOC = REPO_ROOT / "docs" / "cross_group_json_interface_v0.1.md"
SYNTHETIC_PERSONA_ID = "persona_synthetic_orbit_cartographer"
SYNTHETIC_CANDIDATE_ID = "candidate_reply_synthetic_001"
SYNTHETIC_CANDIDATE_TEXT = "synthetic candidate reply about a quiet orbital station"
SYNTHETIC_REPLY_SHA256 = hashlib.sha256(
    SYNTHETIC_CANDIDATE_TEXT.encode("utf-8")
).hexdigest()


def build_snapshot_ref(*, schema_version: str = "0.1.0") -> pc.PersonaSnapshotRef:
    return pc.PersonaSnapshotRef(
        persona_id=SYNTHETIC_PERSONA_ID,
        schema_version=schema_version,
        release_stage="preview",
        snapshot_manifest_sha256="1" * 64,
    )


def build_identity_fact() -> IdentityFact:
    return IdentityFact.create(
        SYNTHETIC_PERSONA_ID,
        IdentitySubtype.BACKGROUND,
        "synthetic identity: maps orbital weather",
    )


def build_relationship() -> Relationship:
    return Relationship.create(
        SYNTHETIC_PERSONA_ID,
        subject="synthetic station archivist",
        relation=RelationType.COLLEAGUE,
        value="synthetic relation: trusted mapping colleague",
    )


def build_value_boundary() -> ValueBoundary:
    return ValueBoundary.create(
        SYNTHETIC_PERSONA_ID,
        topic="synthetic topic: sharing unverified star charts",
        preferred_position="synthetic position: label uncertainty first",
    )


def build_persona(*constraint_types: str, include_unsupported: bool = False):
    kwargs = {
        "identity_facts": (),
        "relationships": (),
        "value_boundaries": (),
        "prohibited_items": (),
    }
    if "identity_fact" in constraint_types:
        kwargs["identity_facts"] = (build_identity_fact(),)
    if "relationship" in constraint_types:
        kwargs["relationships"] = (build_relationship(),)
    if "value_boundary" in constraint_types:
        kwargs["value_boundaries"] = (build_value_boundary(),)
    if include_unsupported:
        kwargs["prohibited_items"] = (
            ProhibitedItem.create(
                SYNTHETIC_PERSONA_ID,
                scenario="synthetic scenario: uncertain chart",
                prohibited_behavior="synthetic prohibited behavior: invent coordinates",
                fallback_action="synthetic fallback: state that coordinates are unavailable",
            ),
        )
    return PersonaConstraints(persona_id=SYNTHETIC_PERSONA_ID, **kwargs)


def constraint_for(persona: PersonaConstraints, constraint_type: str):
    return {
        "identity_fact": persona.identity_facts,
        "relationship": persona.relationships,
        "value_boundary": persona.value_boundaries,
    }[constraint_type][0]


class InMemoryConflictEvaluator:
    """只返回每条 constraint 是否冲突的 deterministic port double。"""

    def __init__(
        self,
        *,
        conflicting_ids: tuple[str, ...] = (),
        unavailable_types: tuple[str, ...] = (),
        exploding_types: tuple[str, ...] = (),
    ):
        self.conflicting_ids = frozenset(conflicting_ids)
        self.unavailable_types = frozenset(unavailable_types)
        self.exploding_types = frozenset(exploding_types)
        self.calls: list[str] = []

    def evaluate_conflict(self, *, candidate_text: str, constraint) -> bool:
        assert candidate_text == SYNTHETIC_CANDIDATE_TEXT
        constraint_type = constraint.to_dict()["constraint_type"]
        self.calls.append(constraint_type)
        if constraint_type in self.unavailable_types:
            raise pc.ConstraintEvaluationUnavailable(
                f"synthetic evaluator unavailable for {constraint_type}"
            )
        if constraint_type in self.exploding_types:
            raise RuntimeError(f"synthetic internal failure for {constraint_type}")
        return constraint.constraint_id in self.conflicting_ids


class FindingCodeReturningEvaluator:
    """故意违反 port：返回 finding code，验证 checker 不采信。"""

    def evaluate_conflict(self, *, candidate_text: str, constraint):
        return pc.FindingCode.VALUE_BOUNDARY_CONFLICT


_DEFAULT_SNAPSHOT = object()


def detect(
    persona,
    evaluator,
    *,
    snapshot_ref=_DEFAULT_SNAPSHOT,
    candidate_text: str = SYNTHETIC_CANDIDATE_TEXT,
    reply_text_sha256: str = SYNTHETIC_REPLY_SHA256,
):
    if snapshot_ref is _DEFAULT_SNAPSHOT:
        snapshot_ref = build_snapshot_ref()
    return pc.detect_persona_consistency(
        candidate_reply_id=SYNTHETIC_CANDIDATE_ID,
        candidate_text=candidate_text,
        reply_text_sha256=reply_text_sha256,
        attempt_index=0,
        persona_constraints=persona,
        persona_snapshot_ref=snapshot_ref,
        evaluator=evaluator,
    )


def _json_object_keys_in_contract_section(heading: str) -> set[str]:
    """独立 oracle：从指定合同小节的 JSON fence 解析键集合。

    这与既有按行读 enum 的 oracle 不同：结构键必须先用 JSON parser
    物化，文档一旦增删§1.4 字段，生产绑定即刻转红。
    """
    text = CONTRACT_DOC.read_text(encoding="utf-8")
    section_start = text.index(heading)
    following = text[section_start + len(heading) :]
    next_heading = re.search(r"^### ", following, flags=re.MULTILINE)
    section = following[: next_heading.start()] if next_heading else following
    match = re.search(r"```json\s*(\{.*?\})\s*```", section, flags=re.DOTALL)
    if match is None:
        raise AssertionError(f"合同小节 {heading!r} 中找不到 JSON code fence")
    return set(json.loads(match.group(1)))


def test_detector_has_only_the_declared_fields_and_no_independent_binding_input():
    """candidate_binding 只能从同源字段派生，不存在双 authority 入参。"""
    signature = inspect.signature(pc.detect_persona_consistency)

    assert set(signature.parameters) == {
        "candidate_reply_id",
        "candidate_text",
        "reply_text_sha256",
        "attempt_index",
        "persona_constraints",
        "persona_snapshot_ref",
        "evaluator",
    }
    assert "candidate_binding" not in signature.parameters
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY
        for parameter in signature.parameters.values()
    )


def test_materialized_candidate_binding_keys_match_contract_section_1_4():
    """生产键集合与合并合同§1.4 的 JSON 源独立交叉绑定。"""
    signal = detect(build_persona(), InMemoryConflictEvaluator())

    assert set(signal["candidate_binding"]) == _json_object_keys_in_contract_section(
        "### 1.4 候选回复绑定 `CandidateBinding`"
    )
    assert signal["candidate_binding"] == {
        "candidate_reply_id": SYNTHETIC_CANDIDATE_ID,
        "reply_text_sha256": SYNTHETIC_REPLY_SHA256,
        "attempt_index": 0,
    }


def test_candidate_text_hash_mismatch_is_an_input_error_before_evaluation():
    evaluator = InMemoryConflictEvaluator()
    persona = build_persona("identity_fact")

    with pytest.raises(pc.PersonaSignalInputError):
        detect(persona, evaluator, reply_text_sha256="f" * 64)

    assert evaluator.calls == []


def test_no_supported_constraint_is_not_applicable_even_with_unsupported_groups():
    evaluator = InMemoryConflictEvaluator()

    signal = detect(build_persona(include_unsupported=True), evaluator)

    assert signal == {
        "candidate_binding": {
            "candidate_reply_id": SYNTHETIC_CANDIDATE_ID,
            "reply_text_sha256": SYNTHETIC_REPLY_SHA256,
            "attempt_index": 0,
        },
        "evaluation_status": "not_applicable",
        "evaluation_reason_codes": ["NO_APPLICABLE_CONSTRAINT_IN_SNAPSHOT"],
        "payload": {
            "finding_codes": [],
            "constraint_ids": [],
            "persona_snapshot_ref": build_snapshot_ref().to_dict(),
            "evaluated_constraint_types": [],
        },
    }
    assert evaluator.calls == []


def test_all_applicable_types_complete_clear_in_string_sort_order():
    """当前 i/r/v 字符串序恰好等于 schema 声明序，故只钉住结果。"""
    persona = build_persona("value_boundary", "relationship", "identity_fact")
    evaluator = InMemoryConflictEvaluator()

    signal = detect(persona, evaluator)

    assert signal["evaluation_status"] == "completed"
    assert signal["evaluation_reason_codes"] == []
    assert signal["arbitration_disposition"] == "clear"
    assert signal["payload"]["finding_codes"] == []
    assert signal["payload"]["constraint_ids"] == []
    assert signal["payload"]["evaluated_constraint_types"] == [
        "identity_fact",
        "relationship",
        "value_boundary",
    ]
    assert evaluator.calls == ["identity_fact", "relationship", "value_boundary"]


@pytest.mark.parametrize(
    ("constraint_type", "expected_finding"),
    [
        ("identity_fact", "IDENTITY_FACT_CONTRADICTION"),
        ("relationship", "CONFIRMED_RELATION_CONTRADICTION"),
        ("value_boundary", "VALUE_BOUNDARY_CONFLICT"),
    ],
)
def test_each_supported_capability_is_reachable_with_checker_owned_finding_mapping(
    constraint_type: str, expected_finding: str
):
    persona = build_persona(constraint_type)
    constraint = constraint_for(persona, constraint_type)
    evaluator = InMemoryConflictEvaluator(conflicting_ids=(constraint.constraint_id,))

    signal = detect(persona, evaluator)

    assert signal["evaluation_status"] == "completed"
    assert signal["evaluation_reason_codes"] == []
    assert signal["arbitration_disposition"] == "block"
    assert signal["payload"]["finding_codes"] == [expected_finding]
    assert signal["payload"]["constraint_ids"] == [constraint.constraint_id]
    assert signal["payload"]["evaluated_constraint_types"] == [constraint_type]


def test_partial_success_plus_unavailable_type_never_returns_partial_completed():
    """承重回归：一类成功后另一类不可评估，必须整体弃权。"""
    persona = build_persona("identity_fact", "relationship")
    evaluator = InMemoryConflictEvaluator(unavailable_types=("relationship",))

    signal = detect(persona, evaluator)

    assert signal == {
        "candidate_binding": {
            "candidate_reply_id": SYNTHETIC_CANDIDATE_ID,
            "reply_text_sha256": SYNTHETIC_REPLY_SHA256,
            "attempt_index": 0,
        },
        "evaluation_status": "not_evaluable",
        "evaluation_reason_codes": ["EVALUATOR_UNAVAILABLE"],
        "payload": {},
    }
    assert evaluator.calls == ["identity_fact", "relationship"]


def test_evaluator_unavailable_is_not_evaluable():
    signal = detect(
        build_persona("value_boundary"),
        InMemoryConflictEvaluator(unavailable_types=("value_boundary",)),
    )

    assert signal["evaluation_status"] == "not_evaluable"
    assert signal["evaluation_reason_codes"] == ["EVALUATOR_UNAVAILABLE"]
    assert signal["payload"] == {}
    assert "arbitration_disposition" not in signal


@pytest.mark.parametrize(
    ("persona", "snapshot_ref"),
    [
        (None, build_snapshot_ref()),
        (build_persona("identity_fact"), None),
    ],
)
def test_missing_snapshot_side_is_not_evaluable(persona, snapshot_ref):
    signal = detect(
        persona,
        InMemoryConflictEvaluator(),
        snapshot_ref=snapshot_ref,
    )

    assert signal["evaluation_status"] == "not_evaluable"
    assert signal["evaluation_reason_codes"] == ["SNAPSHOT_UNAVAILABLE"]
    assert signal["payload"] == {}
    assert "arbitration_disposition" not in signal


def test_snapshot_schema_mismatch_is_not_evaluable():
    signal = detect(
        build_persona("identity_fact"),
        InMemoryConflictEvaluator(),
        snapshot_ref=build_snapshot_ref(schema_version="9.9.9-synthetic"),
    )

    assert signal["evaluation_status"] == "not_evaluable"
    assert signal["evaluation_reason_codes"] == ["SNAPSHOT_SCHEMA_MISMATCH"]
    assert signal["payload"] == {}


def test_unexpected_evaluator_exception_is_failed_without_payload():
    signal = detect(
        build_persona("relationship"),
        InMemoryConflictEvaluator(exploding_types=("relationship",)),
    )

    assert signal["evaluation_status"] == "failed"
    assert signal["evaluation_reason_codes"] == ["INTERNAL_ERROR"]
    assert signal["payload"] == {}
    assert "arbitration_disposition" not in signal


def test_evaluator_cannot_return_and_select_a_finding_code():
    """FindingCode 即使是真值也不是 bool，checker 必须拒绝这种 port 越权。"""
    signal = detect(build_persona("identity_fact"), FindingCodeReturningEvaluator())

    assert signal["evaluation_status"] == "failed"
    assert signal["evaluation_reason_codes"] == ["INTERNAL_ERROR"]
    assert signal["payload"] == {}


def test_empty_finding_codes_cannot_determine_evaluation_status():
    completed = detect(
        build_persona("identity_fact"),
        InMemoryConflictEvaluator(),
    )
    not_applicable = detect(build_persona(), InMemoryConflictEvaluator())

    assert completed["payload"]["finding_codes"] == []
    assert not_applicable["payload"]["finding_codes"] == []
    assert completed["evaluation_status"] == "completed"
    assert not_applicable["evaluation_status"] == "not_applicable"


def test_detector_never_produces_observe():
    persona = build_persona("identity_fact")
    constraint = persona.identity_facts[0]
    signals = [
        detect(persona, InMemoryConflictEvaluator()),
        detect(
            persona,
            InMemoryConflictEvaluator(conflicting_ids=(constraint.constraint_id,)),
        ),
        detect(build_persona(), InMemoryConflictEvaluator()),
    ]

    assert "observe" not in {
        signal.get("arbitration_disposition") for signal in signals
    }
