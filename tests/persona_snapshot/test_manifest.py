"""`persona_snapshot_manifest` preview payload（`#10` Phase 1）。

## 三类字段，来源不同，测试方式也不同

```
A  #10 自己拥有        版本常量、产物摘要、覆盖范围与计数
B  上游 authority 投影  persona_schema_version / source_* / decision counts
C  当前没有生产者       source_layer1_release_manifest / source_calibration_manifest
```

C 类**不伪造占位 SHA**，也不把字段删掉。删掉会让「这份 manifest 没有声称过来源」与
「来源不可用」变得不可区分；伪造则更糟。取而代之是一个二选一恰好成立的对象：

```
{"sha256": <64 hex>, "unavailable_reason": null}      来源可追溯
{"sha256": null, "unavailable_reason": <封闭词表>}     来源当前不存在，已登记
```

`#10` 正文对 rc1 的要求是「全部来源 manifest 可追溯」，对 preview 没有这条。因此
带 `unavailable_reason` 的 manifest 只允许是 `preview`——这把两个发布级别的差别
变成一条可执行的性质，而不是文档里的一句话。

## 版本是两根轴，不是一根

目录形状下产物字节由两件事共同决定：

```
persona_yaml_bytes_v1          每个成员文件的字节合同     #41 / #53
canonical_member_index_v1      成员清单 → 字节的聚合      #10 本轮
```

只记其中一个时，另一个升版本会静默改变 `persona_snapshot_artifact_sha256` 而 manifest
上的版本号纹丝不动。所以三个都记，并由测试钉住复合版本不得是任一子版本的别名。
"""

from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.io.decision_coverage import SnapshotCoverage
from evaluation.characterbench.calibration.io.decision_snapshot import (
    IngestedDecisionSnapshot,
)
from evaluation.characterbench.calibration.schema import AnnotationDecision
from persona_schema.loader import PERSONA_YAML_BYTES_VERSION
from persona_schema.models import (
    SCHEMA_VERSION,
    IdentityFact,
    IdentitySubtype,
    PersonaConstraints,
)
from persona_snapshot.eligibility import ReleaseScope
from persona_snapshot import manifest as manifest_module
from persona_snapshot.compiler import (
    CompiledPersonas,
    ConstraintLineage,
    LineageEdge,
    compile_persona_snapshot,
)
from persona_snapshot.manifest import (
    MANIFEST_KEYS_V1,
    PERSONA_SNAPSHOT_MANIFEST_VERSION,
    PERSONA_SNAPSHOT_RELEASE_STAGES,
    PERSONA_SNAPSHOT_SERIALIZATION_VERSION,
    PROVENANCE_UNAVAILABLE_REASONS,
    build_persona_snapshot_manifest_v1,
    unavailable_provenance,
)
from persona_snapshot.member_index import (
    CANONICAL_MEMBER_INDEX_VERSION,
    PersonaSnapshotContractError,
    persona_snapshot_artifact_sha256,
)
from tests.persona_snapshot.conftest import (
    calibration_record,
    confirmed_annotation,
    ingested_snapshot,
)

PERSONA_A = "persona_synthetic_island_0a1b2c"
PERSONA_B = "persona_synthetic_harbor_0d4e5f"

PREFIX_PERSONA_A = "persona_synthetic_a_000001"
PREFIX_PERSONA_B = "persona_synthetic_a_0000010b_0b0b0b"
PREFIX_PERSONAS = (PREFIX_PERSONA_A, PREFIX_PERSONA_B)


def _persona(persona_id: str, values, version: str = "1.0.0") -> PersonaConstraints:
    facts = tuple(
        sorted(
            (
                IdentityFact.create(
                    persona_id=persona_id,
                    subtype=IdentitySubtype.BACKGROUND,
                    value=value,
                )
                for value in values
            ),
            key=lambda fact: fact.constraint_id,
        )
    )
    return PersonaConstraints(
        persona_id=persona_id, persona_version=version, identity_facts=facts,
    )


def _lineage_for(personas, *, candidates: int):
    constraints = sorted(
        (
            (persona.persona_id, constraint)
            for persona in personas
            for group in persona.all_groups().values()
            for constraint in group
        ),
        key=lambda item: item[1].constraint_id,
    )
    if candidates < len(constraints):
        raise ValueError("合成来源数不得少于合成约束数")

    edges_by_constraint = {
        constraint.constraint_id: [] for _, constraint in constraints
    }
    source_rows = list(constraints)
    source_rows.extend(
        constraints[index % len(constraints)]
        for index in range(candidates - len(constraints))
    )
    for index, (persona_id, constraint) in enumerate(source_rows, start=1):
        edges_by_constraint[constraint.constraint_id].append(
            LineageEdge(
                mapping_candidate_id=f"cand:{persona_id}:{index:016x}",
                reviewer="synthetic_reviewer",
                review_timestamp="2026-08-22T00:00:00Z",
                evidence_occurrence_id=f"occ:{index:064x}",
                evidence_span="合成片段",
            )
        )
    return tuple(
        ConstraintLineage(
            constraint_id=constraint.constraint_id,
            edges=tuple(
                sorted(
                    edges_by_constraint[constraint.constraint_id],
                    key=lambda edge: edge.mapping_candidate_id,
                )
            ),
        )
        for _, constraint in constraints
    )


def _compiled(*, a_values=("甲", "乙", "丙"), b_values=("丁", "戊"), candidates=5):
    personas = tuple(
        sorted(
            [_persona(PERSONA_A, a_values), _persona(PERSONA_B, b_values)],
            key=lambda persona: persona.persona_id,
        )
    )
    return CompiledPersonas(
        personas=personas,
        lineage=_lineage_for(personas, candidates=candidates),
    )


MEMBERS = (
    {"path": f"{PERSONA_A}.yaml", "sha256": "a" * 64},
    {"path": f"{PERSONA_B}.yaml", "sha256": "b" * 64},
)

SCOPE = ReleaseScope(
    persona_ids=frozenset({PERSONA_A, PERSONA_B}),
    constraint_types=frozenset({"identity_fact"}),
)

COMPILED = _compiled()

COUNTS = {"human_confirmed": 5, "rejected": 3, "unsupported": 1, "pending": 7}


def _snapshot(*, artifact_sha256: str | None = "f" * 64) -> IngestedDecisionSnapshot:
    return IngestedDecisionSnapshot(
        decision_schema_version="1.0.0",
        calibration_batch_version="batch_v1",
        private_batch_bundle_sha256="e" * 64,
        batch_bundle_digest_version="v1",
        records=(),
        coverage=SnapshotCoverage(
            covered_candidate_count=9,
            batch_total_candidate_count=16,
            pending_count=7,
            covers_full_batch=False,
            source_decision_counts=COUNTS,
        ),
        decision_artifact_sha256=artifact_sha256,
    )


def _build(**overrides):
    payload = {
        "snapshot": _snapshot(),
        "release_scope": SCOPE,
        "compiled": COMPILED,
        "members": MEMBERS,
        "persona_snapshot_version": "0.1.0-preview.1",
        "excluded_by_reason_counts": {
            "outside_release_scope": 0, "rejected": 3, "unsupported": 1, "pending": 7,
        },
        "source_layer1_release_manifest": unavailable_provenance(
            "PRODUCER_NOT_IMPLEMENTED"
        ),
        "source_calibration_manifest": unavailable_provenance("PRODUCER_NOT_IMPLEMENTED"),
    }
    payload.update(overrides)
    snapshot = payload.pop("snapshot")
    return build_persona_snapshot_manifest_v1(snapshot, **payload)


# ---------------------------------------------------------------------------
# 键序与键集合
# ---------------------------------------------------------------------------

def test_顶层键序冻结():
    assert tuple(_build()) == MANIFEST_KEYS_V1


def test_键集合恰好等于冻结集合():
    """多一个键或少一个键都必须先改合同。"""
    assert set(_build()) == set(MANIFEST_KEYS_V1)
    assert len(MANIFEST_KEYS_V1) == len(set(MANIFEST_KEYS_V1))


# ---------------------------------------------------------------------------
# A 类：#10 自己拥有
# ---------------------------------------------------------------------------

def test_产物摘要复用同一个聚合算法():
    """manifest 不得自己再实现一遍摘要。"""
    assert _build()["persona_snapshot_artifact_sha256"] == persona_snapshot_artifact_sha256(
        MEMBERS
    )


def test_三个版本字段各自到位且复合版本不是别名():
    manifest = _build()
    assert manifest["persona_yaml_bytes_version"] == PERSONA_YAML_BYTES_VERSION
    assert manifest["canonical_member_index_version"] == CANONICAL_MEMBER_INDEX_VERSION
    assert manifest["persona_snapshot_serialization_version"] == (
        PERSONA_SNAPSHOT_SERIALIZATION_VERSION
    )
    assert PERSONA_SNAPSHOT_SERIALIZATION_VERSION not in {
        PERSONA_YAML_BYTES_VERSION, CANONICAL_MEMBER_INDEX_VERSION,
    }


@pytest.mark.parametrize(
    "field, symbol",
    [
        ("persona_schema_version", "SCHEMA_VERSION"),
        ("persona_yaml_bytes_version", "PERSONA_YAML_BYTES_VERSION"),
        ("canonical_member_index_version", "CANONICAL_MEMBER_INDEX_VERSION"),
    ],
)
def test_版本字段是投影而不是字面量(field, symbol, monkeypatch):
    """把上游常量换掉，manifest 必须跟着变。

    断言 `== 上游常量` 抓不到写死字面量——两者当前恰好相等。改上游值才能区分
    「投影」与「碰巧写对了同一个字符串」。
    """
    monkeypatch.setattr(manifest_module, symbol, "9.9.9-synthetic")
    assert _build()[field] == "9.9.9-synthetic"


def test_manifest自身版本与发布级别():
    manifest = _build()
    assert manifest["persona_snapshot_manifest_version"] == PERSONA_SNAPSHOT_MANIFEST_VERSION
    assert manifest["persona_snapshot_release_stage"] == "preview"
    assert PERSONA_SNAPSHOT_RELEASE_STAGES == ("preview", "rc1", "v1.0")


def test_发布级别词表之外fail_closed():
    """来源必须全部可追溯，否则会被 preview-only 那条先拦下——那样这条就通过得没有理由。"""
    with pytest.raises(PersonaSnapshotContractError):
        _build(
            release_stage="beta",
            source_layer1_release_manifest={"sha256": "1" * 64, "unavailable_reason": None},
            source_calibration_manifest={"sha256": "2" * 64, "unavailable_reason": None},
        )


def test_覆盖范围与成员按确定顺序投影():
    manifest = _build()
    assert manifest["included_personas"] == sorted([PERSONA_A, PERSONA_B])
    assert manifest["release_scope"] == {
        "persona_ids": sorted([PERSONA_A, PERSONA_B]),
        "constraint_types": ["identity_fact"],
    }


def test_manifest的included_personas投影前缀碰撞下的persona_id升序():
    expected_persona_order = sorted(PREFIX_PERSONAS)
    expected_lineage_persona_order = sorted(
        PREFIX_PERSONAS,
        key=lambda persona_id: f"{persona_id}:",
    )
    assert expected_persona_order != expected_lineage_persona_order, (
        "夹具失效：persona_id 序与 constraint_id 的 persona 前缀序不再分叉"
    )
    records = [
        calibration_record(
            PREFIX_PERSONA_A,
            "0000000000000011",
            confirmed_annotation(
                subtype="background",
                value="合成 manifest 前缀取值甲",
            ),
        ),
        calibration_record(
            PREFIX_PERSONA_B,
            "0000000000000012",
            confirmed_annotation(
                subtype="experience",
                value="合成 manifest 前缀取值乙",
            ),
        ),
    ]
    snapshot = ingested_snapshot(records)
    scope = ReleaseScope(
        persona_ids=frozenset(PREFIX_PERSONAS),
        constraint_types=frozenset({"identity_fact"}),
    )
    compiled = compile_persona_snapshot(
        snapshot,
        release_scope=scope,
        persona_versions={persona_id: "1.0.0" for persona_id in PREFIX_PERSONAS},
    )
    members = tuple(
        {"path": f"{persona_id}.yaml", "sha256": digit * 64}
        for persona_id, digit in zip(expected_persona_order, "12")
    )

    manifest = _build(
        snapshot=snapshot,
        release_scope=scope,
        compiled=compiled,
        members=members,
        excluded_by_reason_counts={
            "outside_release_scope": 0,
            "rejected": 0,
            "unsupported": 0,
            "pending": 0,
        },
    )

    assert manifest["included_personas"] == expected_persona_order


def test_约束数与候选数分开记():
    """N:1 时来源候选数可大于去重后约束数。"""
    manifest = _build(
        compiled=_compiled(
            a_values=("甲", "乙", "丙"), b_values=("丁", "戊"), candidates=7,
        )
    )
    assert manifest["included_constraint_count"] == 5
    assert manifest["included_source_candidate_count"] == 7


def test_成员数与persona数不一致时fail_closed():
    """目录形状下每个 persona 恰好一个 YAML 成员。"""
    with pytest.raises(PersonaSnapshotContractError):
        _build(members=MEMBERS[:1])


def test_空快照fail_closed():
    with pytest.raises(PersonaSnapshotContractError):
        CompiledPersonas(personas=(), lineage=())


def test_persona未按id升序时载体直接拒绝():
    """顺序属产物身份的一部分，由载体守住；manifest 逐字投影，不再重排。"""
    unsorted = tuple(
        reversed(
            sorted(
                [_persona(PERSONA_A, ("甲",)), _persona(PERSONA_B, ("乙",))],
                key=lambda persona: persona.persona_id,
            )
        )
    )
    with pytest.raises(PersonaSnapshotContractError):
        CompiledPersonas(
            personas=unsorted,
            lineage=_lineage_for(unsorted, candidates=2),
        )


# ---------------------------------------------------------------------------
# B 类：投影自上游 authority
# ---------------------------------------------------------------------------

def test_schema版本取自persona_schema的当前取值():
    assert _build()["persona_schema_version"] == SCHEMA_VERSION


def test_上游来源与计数逐项投影():
    manifest = _build()
    assert manifest["source_private_batch_bundle_sha256"] == "e" * 64
    assert manifest["source_completed_decisions_sha256"] == "f" * 64
    assert manifest["source_decision_counts"] == COUNTS
    assert manifest["source_annotation_complete"] is False


def test_没有字节身份时拒绝产出():
    """未经字节级摄入的路径不得产出公开冻结产物——与 annotation state 同一条。"""
    with pytest.raises(PersonaSnapshotContractError):
        _build(snapshot=_snapshot(artifact_sha256=None))


def test_标注完整时source_annotation_complete为真():
    snapshot = IngestedDecisionSnapshot(
        decision_schema_version="1.0.0", calibration_batch_version="batch_v1",
        private_batch_bundle_sha256="e" * 64, batch_bundle_digest_version="v1",
        records=(),
        coverage=SnapshotCoverage(
            covered_candidate_count=9, batch_total_candidate_count=9, pending_count=0,
            covers_full_batch=True,
            source_decision_counts={
                "human_confirmed": 5, "rejected": 3, "unsupported": 1, "pending": 0,
            },
        ),
        decision_artifact_sha256="f" * 64,
    )
    assert _build(
        snapshot=snapshot,
        excluded_by_reason_counts={
            "outside_release_scope": 0, "rejected": 3, "unsupported": 1, "pending": 0,
        },
    )["source_annotation_complete"] is True


# ---------------------------------------------------------------------------
# C 类：当前没有生产者
# ---------------------------------------------------------------------------

def test_不可用来源是二选一恰好成立的对象():
    manifest = _build()
    assert manifest["source_calibration_manifest"] == {
        "sha256": None, "unavailable_reason": "PRODUCER_NOT_IMPLEMENTED",
    }


def test_两者同时给出时fail_closed():
    with pytest.raises(PersonaSnapshotContractError):
        _build(
            source_calibration_manifest={
                "sha256": "c" * 64, "unavailable_reason": "PRODUCER_NOT_IMPLEMENTED",
            }
        )


def test_两者同时为空时fail_closed():
    with pytest.raises(PersonaSnapshotContractError):
        _build(source_calibration_manifest={"sha256": None, "unavailable_reason": None})


def test_不可用原因词表封闭():
    assert PROVENANCE_UNAVAILABLE_REASONS == ("PRODUCER_NOT_IMPLEMENTED",)
    with pytest.raises(PersonaSnapshotContractError):
        unavailable_provenance("BECAUSE_I_SAID_SO")


def test_来源可用时正常接受():
    manifest = _build(
        source_calibration_manifest={"sha256": "c" * 64, "unavailable_reason": None}
    )
    assert manifest["source_calibration_manifest"]["sha256"] == "c" * 64


def test_带不可用来源时只允许preview():
    """`#10` 对 rc1 的要求是「全部来源 manifest 可追溯」。"""
    with pytest.raises(PersonaSnapshotContractError):
        _build(release_stage="rc1")


def test_来源全部可用时rc1被接受():
    manifest = _build(
        release_stage="rc1",
        source_layer1_release_manifest={"sha256": "1" * 64, "unavailable_reason": None},
        source_calibration_manifest={"sha256": "2" * 64, "unavailable_reason": None},
    )
    assert manifest["persona_snapshot_release_stage"] == "rc1"


def test_排除计数键序被校验():
    with pytest.raises(PersonaSnapshotContractError):
        _build(excluded_by_reason_counts={"rejected": 3, "unsupported": 1, "pending": 7})
