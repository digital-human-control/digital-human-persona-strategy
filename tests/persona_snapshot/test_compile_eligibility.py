"""人工真值门：`#10` 冻结的**编译器不变量**，逐条由测试证明。

`#10` 正文原话——「这五行必须是 Persona Compiler 的验收条件，由测试逐条证明，而不是
写在文档里靠人遵守。『靠人遵守的规则』在这个仓库已经有过反例。」

```
human_confirmed  →  eligible_for_compile
rejected         →  never included
unsupported      →  never included
pending          →  never included
llm_proposed     →  never included unless later becomes human_confirmed
```

## 第五行在类型层面就不可表示

`AnnotationDecision` 只有四个成员，没有 `llm_proposed`——`#23` 的 LLM 预标注不是一种
decision。因此第五行不是「被处理掉了」，是**构造不出来**。这里用一个伪造取值证明
白名单（`== HUMAN_CONFIRMED`）对任何未知取值都排除，而不是黑名单（`not in {...}`）。

## 计数投影自 coverage，不从 records 重数

`SnapshotCoverage.source_decision_counts` 是 4E 的重算值，覆盖**整个批次**；而
`snapshot.records` 只是这一份 decision 文件覆盖到的部分。从 records 重数会得到一个
更小的、看起来同样合理的分母。同一个生产事实存两份时，漂移不会有任何东西报错。
"""

from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.io.decision_coverage import SnapshotCoverage
from evaluation.characterbench.calibration.io.decision_snapshot import (
    IngestedDecisionSnapshot,
)
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
)
from persona_snapshot.eligibility import (
    COMPILE_ELIGIBLE_DECISIONS,
    EXCLUDED_BY_REASON_KEYS,
    ReleaseScope,
    effective_constraint_type,
    excluded_by_reason_counts,
    select_compilable_records,
)
from persona_snapshot.member_index import PersonaSnapshotContractError
from tests.evaluation.characterbench.calibration.test_calibration_record_wire import (
    make_occurrence,
    make_record,
)

SYNTHETIC_PERSONA = "persona_wire_0000aa"
SCOPE = ReleaseScope(
    persona_ids=frozenset({SYNTHETIC_PERSONA}),
    constraint_types=frozenset({"identity_fact"}),
)


def _confirmed(constraint_type: str = "identity_fact") -> HumanAnnotation:
    occurrence = make_occurrence()
    return HumanAnnotation(
        decision=AnnotationDecision.HUMAN_CONFIRMED,
        matches_rule_output=False,
        owner=OwnerAnnotation(role="persona", entity_name="合成实体"),
        corrected_constraint=CorrectedConstraint(
            constraint_type=constraint_type, subtype="background", relation=None,
            status=None, subject=None, value="合成取值", topic=None,
            preferred_position=None,
        ),
        evidence=EvidenceAnnotation(
            occurrence_id=occurrence.occurrence_id(), evidence_span="合成片段",
        ),
        reviewer="synthetic_reviewer",
        review_timestamp="2026-08-22T00:00:00Z",
        note=None,
    )


def _plain(decision: AnnotationDecision) -> HumanAnnotation:
    return HumanAnnotation(
        decision=decision, matches_rule_output=None, owner=None,
        corrected_constraint=None, evidence=None, reviewer="synthetic_reviewer",
        review_timestamp="2026-08-22T00:00:00Z", note=None,
    )


def _snapshot(records, counts=None) -> IngestedDecisionSnapshot:
    records = tuple(records)
    counts = counts or {
        "human_confirmed": sum(
            r.annotation.decision is AnnotationDecision.HUMAN_CONFIRMED for r in records
        ),
        "rejected": sum(
            r.annotation.decision is AnnotationDecision.REJECTED for r in records
        ),
        "unsupported": sum(
            r.annotation.decision is AnnotationDecision.UNSUPPORTED for r in records
        ),
        "pending": sum(
            r.annotation.decision is AnnotationDecision.PENDING for r in records
        ),
    }
    return IngestedDecisionSnapshot(
        decision_schema_version="1.0.0",
        calibration_batch_version="batch_v1",
        private_batch_bundle_sha256="e" * 64,
        batch_bundle_digest_version="v1",
        records=records,
        coverage=SnapshotCoverage(
            covered_candidate_count=len(records),
            batch_total_candidate_count=sum(counts.values()),
            pending_count=counts.get("pending", 0),
            covers_full_batch=True,
            source_decision_counts=counts,
        ),
        decision_artifact_sha256="f" * 64,
    )


def _record(candidate_suffix: str, annotation: HumanAnnotation):
    return make_record(
        mapping_candidate_id=f"cand:{SYNTHETIC_PERSONA}:{candidate_suffix}",
        annotation=annotation,
    )


# ---------------------------------------------------------------------------
# 五行不变量
# ---------------------------------------------------------------------------

def test_human_confirmed进入编译():
    snapshot = _snapshot([_record("0123456789abcdef", _confirmed())])
    assert len(select_compilable_records(snapshot, release_scope=SCOPE)) == 1


@pytest.mark.parametrize(
    "decision",
    [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED, AnnotationDecision.PENDING],
)
def test_非human_confirmed一律不进编译(decision):
    snapshot = _snapshot([_record("0123456789abcdef", _plain(decision))])
    assert select_compilable_records(snapshot, release_scope=SCOPE) == ()


def test_决策词表恰好四个取值():
    """加第五个成员必须让这道门重新裁决，不得默认放行。"""
    assert {d.value for d in AnnotationDecision} == {
        "human_confirmed", "rejected", "unsupported", "pending",
    }


def test_门是白名单而不是黑名单():
    """未知取值必须被排除。黑名单写法（not in {三个}）会把它放行。"""
    assert COMPILE_ELIGIBLE_DECISIONS == frozenset({AnnotationDecision.HUMAN_CONFIRMED})

    class _Fake:
        decision = "llm_proposed"

    class _FakeRecord:
        annotation = _Fake()
        persona_id = SYNTHETIC_PERSONA
        mapping_candidate_id = f"cand:{SYNTHETIC_PERSONA}:0123456789abcdef"

    snapshot = _snapshot([_record("0123456789abcdef", _confirmed())])
    object.__setattr__(snapshot, "records", (_FakeRecord(),))
    assert select_compilable_records(snapshot, release_scope=SCOPE) == ()


# ---------------------------------------------------------------------------
# 只接受已验证的载体
# ---------------------------------------------------------------------------

def test_裸records元组不被接受():
    """`validate_calibration_record` 只在 ingestion 的 graft 之后跑过一次；
    绕开 IngestedDecisionSnapshot 就等于绕开那次业务校验。"""
    with pytest.raises(PersonaSnapshotContractError):
        select_compilable_records(
            (_record("0123456789abcdef", _confirmed()),), release_scope=SCOPE,
        )


# ---------------------------------------------------------------------------
# release_scope
# ---------------------------------------------------------------------------

def test_scope之外的human_confirmed被排除():
    snapshot = _snapshot([_record("0123456789abcdef", _confirmed("relationship"))])
    assert select_compilable_records(snapshot, release_scope=SCOPE) == ()


def test_constraint_type取人工更正而不是规则候选():
    """`rule_output.constraint_type_candidate` 是规则的猜测；人工更正才是真值。
    读错那一个，被人工改过类型的约束会按规则的类型进 scope 判定。"""
    record = _record("0123456789abcdef", _confirmed("relationship"))
    assert record.rule_output.constraint_type_candidate == "identity_fact"
    assert effective_constraint_type(record) == "relationship"


def test_选取结果按候选ID确定排序():
    records = [
        _record("0123456789abcdef", _confirmed()),
        _record("00112233445566aa", _confirmed()),
    ]
    forward = select_compilable_records(_snapshot(records), release_scope=SCOPE)
    backward = select_compilable_records(
        _snapshot(list(reversed(records))), release_scope=SCOPE,
    )
    assert [r.mapping_candidate_id for r in forward] == [
        r.mapping_candidate_id for r in backward
    ]
    assert forward[0].mapping_candidate_id < forward[1].mapping_candidate_id


# ---------------------------------------------------------------------------
# excluded_by_reason_counts
# ---------------------------------------------------------------------------

def test_排除原因键序冻结():
    assert EXCLUDED_BY_REASON_KEYS == (
        "outside_release_scope", "rejected", "unsupported", "pending",
    )


def test_三种决策按decision分桶_scope只影响human_confirmed():
    records = [
        _record("0123456789abcdef", _confirmed()),                    # 进
        _record("00112233445566aa", _confirmed("relationship")),      # 出界
        _record("00112233445566bb", _plain(AnnotationDecision.REJECTED)),
        _record("00112233445566cc", _plain(AnnotationDecision.PENDING)),
    ]
    snapshot = _snapshot(records)
    counts = excluded_by_reason_counts(snapshot, release_scope=SCOPE)
    assert counts == {
        "outside_release_scope": 1, "rejected": 1, "unsupported": 0, "pending": 1,
    }
    assert tuple(counts) == EXCLUDED_BY_REASON_KEYS


def test_计数守恒():
    """included + sum(excluded) 必须等于上游全集。任何一条被重复计入或漏计都会红。"""
    records = [
        _record("0123456789abcdef", _confirmed()),
        _record("00112233445566aa", _confirmed("relationship")),
        _record("00112233445566bb", _plain(AnnotationDecision.UNSUPPORTED)),
    ]
    snapshot = _snapshot(records)
    included = len(select_compilable_records(snapshot, release_scope=SCOPE))
    excluded = excluded_by_reason_counts(snapshot, release_scope=SCOPE)
    assert included + sum(excluded.values()) == snapshot.coverage.batch_total_candidate_count


def test_计数投影自coverage而不是从records重数():
    """coverage 覆盖整个批次；records 只是本次 decision 文件覆盖到的部分。
    从 records 重数会得到一个更小、但看起来同样合理的分母。"""
    records = [_record("0123456789abcdef", _confirmed())]
    snapshot = _snapshot(
        records,
        counts={"human_confirmed": 1, "rejected": 4, "unsupported": 2, "pending": 9},
    )
    counts = excluded_by_reason_counts(snapshot, release_scope=SCOPE)
    assert (counts["rejected"], counts["unsupported"], counts["pending"]) == (4, 2, 9)


def test_coverage缺冻结键时fail_closed():
    records = [_record("0123456789abcdef", _confirmed())]
    snapshot = _snapshot(records, counts={"human_confirmed": 1, "rejected": 0})
    with pytest.raises(PersonaSnapshotContractError):
        excluded_by_reason_counts(snapshot, release_scope=SCOPE)


def test_scope为空时fail_closed():
    """空 scope 会让 preview 变成一个合法外观的空快照。"""
    with pytest.raises(PersonaSnapshotContractError):
        ReleaseScope(persona_ids=frozenset(), constraint_types=frozenset({"identity_fact"}))
