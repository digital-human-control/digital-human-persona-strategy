"""Persona Compiler：已选记录 → `PersonaConstraints`（`#10` Phase 1，只做 identity_fact）。

## 唯一公开入口收 snapshot，不收裸 records

`select_compilable_records()` 的价值不只是过滤：它同时强制入口必须是经过 ingestion 业务
校验的 `IngestedDecisionSnapshot`，并且只放行 `human_confirmed`。若公开一个
`compile_records(records)`，调用方就能自己拼一个 `tuple[CalibrationRecord]` 绕过去，
`rejected` / `pending` 重新有机会进入 compiler。

## constraint_id 是结果，不是输入

`persona_schema` 已经拥有完整 authority：`IdentityFact.create()` → `expected_constraint_id()`
→ `generate_constraint_id()`，而 `PersonaConstraints.validate()` 会按当前内容**重算**一次
并比对。compiler 只负责挑语义字段，因此它**不得** import `generate_constraint_id`——
本文件带一条静态守卫钉住这一点。

## 跨平台字节不在这里测

`persona_yaml_bytes_v1`（UTF-8 无 BOM / 只有 LF / 恰好一个尾随 LF / PyYAML 6.0.3 钉死）
属 `persona_schema` 的 authority，`tests/persona_schema/test_persona_yaml_bytes.py` 已经
覆盖。这里只证明 compiler 的产物**经由**那个 serializer，不复制一套规则过来。

## 逐约束 lineage 留在编译结果内存载体

`#115` Stage 1 把每条入选 candidate 确定投影为 lineage edge，并在
`IdentityFact.create()` 给出 exact same `constraint_id` 时做 N:1 归并。lineage 不进
`PersonaConstraints` / `source_domain`，也不进 persona YAML 字节或 snapshot 摘要；这里分别
验证内容身份与来源身份两条轴。
"""

from __future__ import annotations

import ast
import inspect
from dataclasses import replace
from itertools import permutations
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.schema import AnnotationDecision
from persona_schema.loader import serialize_persona_yaml_v1
from persona_schema.models import (
    SCHEMA_VERSION,
    IdentityFact,
    IdentitySubtype,
    PersonaConstraints,
)
from persona_snapshot import compiler as compiler_module
from persona_snapshot.compiler import CompiledPersonas, compile_persona_snapshot
from persona_snapshot.eligibility import ReleaseScope
from persona_snapshot.member_index import (
    PersonaSnapshotContractError,
    persona_snapshot_artifact_sha256,
)
from tests.persona_snapshot.conftest import (
    calibration_record,
    confirmed_annotation,
    ingested_snapshot,
    plain_annotation,
)

PERSONA_A = "persona_synthetic_island_0a1b2c"
PERSONA_B = "persona_synthetic_harbor_0d4e5f"

PREFIX_PERSONA_A = "persona_synthetic_a_000001"
PREFIX_PERSONA_B = "persona_synthetic_a_0000010b_0b0b0b"
PREFIX_PERSONAS = (PREFIX_PERSONA_A, PREFIX_PERSONA_B)

SCOPE = ReleaseScope(
    persona_ids=frozenset({PERSONA_A, PERSONA_B}),
    constraint_types=frozenset({"identity_fact"}),
)
VERSIONS = {PERSONA_A: "1.0.0", PERSONA_B: "2.3.1"}


def _record(
    persona_id, suffix, *, subtype="background", value="合成取值",
    **annotation_overrides,
):
    return calibration_record(
        persona_id, suffix,
        confirmed_annotation(
            subtype=subtype, value=value, **annotation_overrides,
        ),
    )


TWO_PERSONAS = [
    _record(PERSONA_A, "0000000000000001", subtype="background", value="合成取值甲"),
    _record(PERSONA_A, "0000000000000002", subtype="experience", value="合成取值乙"),
    _record(PERSONA_B, "0000000000000003", subtype="personality", value="合成取值丙"),
]

PREFIX_COLLISION_RECORDS = [
    _record(
        PREFIX_PERSONA_A,
        "0000000000000011",
        subtype="background",
        value="合成前缀取值甲",
    ),
    _record(
        PREFIX_PERSONA_B,
        "0000000000000012",
        subtype="experience",
        value="合成前缀取值乙",
    ),
]
PREFIX_SCOPE = ReleaseScope(
    persona_ids=frozenset(PREFIX_PERSONAS),
    constraint_types=frozenset({"identity_fact"}),
)
PREFIX_VERSIONS = {persona_id: "1.0.0" for persona_id in PREFIX_PERSONAS}


def _compile(records=None, *, scope=SCOPE, versions=None):
    return compile_persona_snapshot(
        ingested_snapshot(records if records is not None else TWO_PERSONAS),
        release_scope=scope,
        persona_versions=versions if versions is not None else VERSIONS,
    )


def _members(compiled: CompiledPersonas):
    import hashlib

    return tuple(
        {
            "path": f"{p.persona_id}.yaml",
            "sha256": hashlib.sha256(serialize_persona_yaml_v1(p)).hexdigest(),
        }
        for p in compiled.personas
    )


def _assert_prefix_collision_orders_diverge():
    persona_order = sorted(PREFIX_PERSONAS)
    lineage_persona_order = sorted(
        PREFIX_PERSONAS,
        key=lambda persona_id: f"{persona_id}:",
    )
    assert persona_order != lineage_persona_order, (
        "夹具失效：persona_id 序与 constraint_id 的 persona 前缀序不再分叉"
    )
    return persona_order, lineage_persona_order


# ---------------------------------------------------------------------------
# 入口边界
# ---------------------------------------------------------------------------

def test_公开入口只有一个且收snapshot():
    """`_compile_selected_records` 可以存在，但不得成为第二个公开入口。"""
    public = {
        name for name in vars(compiler_module)
        if not name.startswith("_") and callable(getattr(compiler_module, name))
        and getattr(getattr(compiler_module, name), "__module__", "")
        == compiler_module.__name__
    }
    assert public == {
        "compile_persona_snapshot",
        "CompiledPersonas",
        "ConstraintLineage",
        "LineageEdge",
    }


def test_裸records不被接受():
    with pytest.raises(PersonaSnapshotContractError):
        compile_persona_snapshot(
            tuple(TWO_PERSONAS), release_scope=SCOPE, persona_versions=VERSIONS,
        )


def test_compile签名不接evidence且lineage只投影snapshot():
    """T12：evidence 只来自 decision snapshot，不开第二个人工入口。"""
    assert tuple(inspect.signature(compile_persona_snapshot).parameters) == (
        "snapshot", "release_scope", "persona_versions",
    )
    record = _record(
        PERSONA_A, "0000000000000001", evidence_span="合成投影证据",
    )
    compiled = _compile([record], versions={PERSONA_A: "1.0.0"})
    assert compiled.lineage[0].edges[0].evidence_span == "合成投影证据"


@pytest.mark.parametrize(
    "missing_field",
    ["reviewer", "review_timestamp", "evidence"],
)
def test_lineage来源缺少人工确认可追溯字段时fail_closed(missing_field):
    """这里守人工确认可追溯性，不是 candidate identity。

    后者由 `CalibrationRecord.__post_init__` 与 binding 校验在 schema 层守，
    compiler 不重复守。
    """
    annotation = replace(confirmed_annotation(), **{missing_field: None})
    record = calibration_record(
        PERSONA_A,
        "0000000000000001",
        annotation,
    )

    with pytest.raises(
        PersonaSnapshotContractError,
        match="缺少 reviewer / review_timestamp / evidence",
    ):
        compile_persona_snapshot(
            ingested_snapshot([record]),
            release_scope=ReleaseScope(
                persona_ids=frozenset({PERSONA_A}),
                constraint_types=frozenset({"identity_fact"}),
            ),
            persona_versions={PERSONA_A: "1.0.0"},
        )


def test_非human_confirmed不进编译():
    records = list(TWO_PERSONAS) + [
        calibration_record(
            PERSONA_A, "0000000000000009",
            plain_annotation(AnnotationDecision.PENDING),
        )
    ]
    compiled = _compile(records)
    assert compiled.included_constraint_count == 3


# ---------------------------------------------------------------------------
# persona_version：调用方给，compiler 不推导
# ---------------------------------------------------------------------------

def test_persona_version落进产物且与snapshot版本无关():
    compiled = _compile()
    versions = {p.persona_id: p.persona_version for p in compiled.personas}
    assert versions == VERSIONS
    assert b"persona_version: 2.3.1" in serialize_persona_yaml_v1(
        next(p for p in compiled.personas if p.persona_id == PERSONA_B)
    )


def test_默认值不被使用():
    """dataclass 默认 `1.0.0` 混过去，等于让产物身份取决于谁都没决定过的缺省值。"""
    compiled = _compile(versions={PERSONA_A: "0.4.2", PERSONA_B: "0.4.3"})
    assert {p.persona_version for p in compiled.personas} == {"0.4.2", "0.4.3"}
    assert PersonaConstraints(persona_id=PERSONA_A).persona_version == "1.0.0"


def test_缺少某个persona的版本fail_closed():
    with pytest.raises(PersonaSnapshotContractError):
        _compile(versions={PERSONA_A: "1.0.0"})


def test_多给一个persona的版本fail_closed():
    with pytest.raises(PersonaSnapshotContractError):
        _compile(versions={**VERSIONS, "persona_synthetic_unused_9f8e7d": "1.0.0"})


@pytest.mark.parametrize("bad", ["", None, 1])
def test_版本取值非法fail_closed(bad):
    with pytest.raises(PersonaSnapshotContractError):
        _compile(versions={**VERSIONS, PERSONA_A: bad})


# ---------------------------------------------------------------------------
# constraint_id 与 schema authority
# ---------------------------------------------------------------------------

def test_constraint_id由persona_schema生成并与内容一致():
    for persona in _compile().personas:
        for fact in persona.identity_facts:
            assert fact.constraint_id == fact.expected_constraint_id(persona.persona_id)


def test_每个persona的validate都为空():
    assert all(p.validate() == [] for p in _compile().personas)


def test_PersonaConstraints的duplicate_id规则保持不变():
    """T9：Stage 1 不修改 schema；直接构造的重复 ID 仍 fail closed。"""
    fact = IdentityFact.create(
        persona_id=PERSONA_A,
        subtype=IdentitySubtype.BACKGROUND,
        value="合成重复取值",
    )
    persona = PersonaConstraints(
        persona_id=PERSONA_A,
        identity_facts=(fact, fact),
    )
    assert any("重复的 constraint_id" in problem for problem in persona.validate())


def test_compiler不import_constraint_id生成器():
    """静态守卫：以后不会有人为了「方便」在 compiler 里复制一遍 payload 规则。"""
    tree = ast.parse(Path(compiler_module.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    assert "generate_constraint_id" not in names
    assert "expected_constraint_id" not in names


def test_source_domain保持为空():
    """逐约束 lineage 明确延期；不往已冻结的 schema 里顺手塞半个决定。"""
    assert all(
        fact.source_domain is None
        for persona in _compile().personas
        for fact in persona.identity_facts
    )


def test_schema版本取自persona_schema():
    assert all(p.schema_version == SCHEMA_VERSION for p in _compile().personas)


# ---------------------------------------------------------------------------
# 类型范围
# ---------------------------------------------------------------------------

def test_一期之外的类型报错而不是静默跳过():
    scope = ReleaseScope(
        persona_ids=frozenset({PERSONA_A}),
        constraint_types=frozenset({"identity_fact", "relationship"}),
    )
    records = [
        _record(PERSONA_A, "0000000000000001"),
        calibration_record(
            PERSONA_A, "0000000000000002",
            confirmed_annotation(constraint_type="relationship", subtype=None),
        ),
    ]
    with pytest.raises(PersonaSnapshotContractError):
        _compile(records, scope=scope, versions={PERSONA_A: "1.0.0"})


@pytest.mark.parametrize("bad", [None, "not_a_subtype"])
def test_identity_fact的subtype非法fail_closed(bad):
    records = [_record(PERSONA_A, "0000000000000001", subtype=bad)]
    with pytest.raises(PersonaSnapshotContractError):
        _compile(records, versions={PERSONA_A: "1.0.0"})


def test_同一persona内重复确认归并为一个约束和两条edge():
    """T1：旧理由已不成立：约束去重时两条人工结论都以 edge 存活。"""
    records = [
        _record(PERSONA_A, "0000000000000001", subtype="background", value="同一取值"),
        _record(PERSONA_A, "0000000000000002", subtype="background", value="同一取值"),
    ]
    compiled = _compile(records, versions={PERSONA_A: "1.0.0"})

    assert len(compiled.personas[0].identity_facts) == 1
    assert len(compiled.lineage) == 1
    assert [edge.mapping_candidate_id for edge in compiled.lineage[0].edges] == [
        record.mapping_candidate_id for record in records
    ]


def test_同subtype不同value永不归并():
    """T2：只有 exact same constraint_id 才归并。"""
    records = [
        _record(PERSONA_A, "0000000000000001", value="合成取值甲"),
        _record(PERSONA_A, "0000000000000002", value="合成取值乙"),
    ]
    compiled = _compile(records, versions={PERSONA_A: "1.0.0"})

    assert len(compiled.personas[0].identity_facts) == 2
    assert len(compiled.lineage) == 2
    assert [len(item.edges) for item in compiled.lineage] == [1, 1]


def test_不同subtype相同value永不归并():
    """T3：subtype 参与 persona_schema 的身份生成，不得忽略。"""
    records = [
        _record(
            PERSONA_A, "0000000000000001", subtype="background", value="同一取值",
        ),
        _record(
            PERSONA_A, "0000000000000002", subtype="experience", value="同一取值",
        ),
    ]
    compiled = _compile(records, versions={PERSONA_A: "1.0.0"})

    assert len(compiled.personas[0].identity_facts) == 2
    assert len(compiled.lineage) == 2
    assert [len(item.edges) for item in compiled.lineage] == [1, 1]


def test_归并后若schema仍报duplicate_id则compiler_fail_closed(monkeypatch):
    """T10：先归并不等于可以绕过 PersonaConstraints.validate()。"""
    records = [
        _record(PERSONA_A, "0000000000000001", value="合成重复取值"),
        _record(PERSONA_A, "0000000000000002", value="合成重复取值"),
    ]
    original_validate = PersonaConstraints.validate
    validated = []

    def report_post_merge_duplicate(persona):
        validated.append(persona)
        problems = original_validate(persona)
        if len(persona.identity_facts) == 1:
            problems.append("重复的 constraint_id: synthetic post-merge guard")
        return problems

    monkeypatch.setattr(PersonaConstraints, "validate", report_post_merge_duplicate)
    with pytest.raises(PersonaSnapshotContractError, match="重复的 constraint_id"):
        _compile(records, versions={PERSONA_A: "1.0.0"})

    assert len(validated) == 1
    assert len(validated[0].identity_facts) == 1


# ---------------------------------------------------------------------------
# 计数是派生的
# ---------------------------------------------------------------------------

def test_计数由内容派生不接受自由参数():
    """T5：候选数只能从 lineage edges 求和。"""
    compiled = _compile()
    with pytest.raises(TypeError):
        CompiledPersonas(
            personas=compiled.personas,
            source_candidate_count=compiled.included_source_candidate_count,
        )

    assert compiled.included_personas == tuple(sorted([PERSONA_A, PERSONA_B]))
    assert compiled.included_constraint_types == ("identity_fact",)
    assert compiled.included_constraint_count == 3
    assert compiled.included_source_candidate_count == 3
    assert compiled.included_source_candidate_count == sum(
        len(item.edges) for item in compiled.lineage
    )
    assert set(CompiledPersonas.__dataclass_fields__) == {"personas", "lineage"}


def test_空lineage或空edges替代旧自由计数的正整数守卫():
    """T5 等价否定：删掉旧计数错误分支后仍然 fail closed。"""
    compiled = _compile()
    with pytest.raises(PersonaSnapshotContractError, match="lineage 不得为空"):
        CompiledPersonas(personas=compiled.personas, lineage=())
    with pytest.raises(PersonaSnapshotContractError, match="edges 不得为空"):
        compiler_module.ConstraintLineage(
            constraint_id=compiled.personas[0].identity_facts[0].constraint_id,
            edges=(),
        )


def test_重复确认后约束数小于来源候选数():
    """T4：两个既有计数的差值就是重复确认数。"""
    records = [
        _record(PERSONA_A, "0000000000000001", value="合成重复取值"),
        _record(PERSONA_A, "0000000000000002", value="合成重复取值"),
    ]
    compiled = _compile(records, versions={PERSONA_A: "1.0.0"})

    assert compiled.included_constraint_count == 1
    assert compiled.included_source_candidate_count == 2
    assert compiled.included_constraint_count < compiled.included_source_candidate_count


@pytest.mark.parametrize("mutation", ["lineage_missing", "lineage_extra"])
def test_lineage与personas的constraint_id集合必须双向相等(mutation):
    """T6：lineage 少一条或多一条都必须 fail closed。"""
    compiled = _compile()
    if mutation == "lineage_missing":
        broken_lineage = compiled.lineage[1:]
    else:
        extra = compiler_module.ConstraintLineage(
            constraint_id=f"{PERSONA_A}:identity_fact:synthetic_extra",
            edges=(compiled.lineage[0].edges[0],),
        )
        broken_lineage = tuple(
            sorted((*compiled.lineage, extra), key=lambda item: item.constraint_id)
        )

    with pytest.raises(PersonaSnapshotContractError, match="constraint_id 集合"):
        replace(compiled, lineage=broken_lineage)


def test_lineage逐约束投影完整decision来源字段():
    """T13：每个 constraint 都能解析回 candidate / reviewer / evidence。"""
    record = _record(
        PERSONA_A,
        "0000000000000001",
        reviewer="synthetic_reviewer_alpha",
        review_timestamp="2026-08-23T12:34:56Z",
        evidence_span="合成可定位证据",
    )
    compiled = _compile([record], versions={PERSONA_A: "1.0.0"})
    edge = compiled.lineage[0].edges[0]

    assert compiled.lineage[0].constraint_id == (
        compiled.personas[0].identity_facts[0].constraint_id
    )
    assert edge.mapping_candidate_id == record.mapping_candidate_id
    assert edge.reviewer == record.annotation.reviewer
    assert edge.review_timestamp == record.annotation.review_timestamp
    assert edge.evidence_occurrence_id == record.annotation.evidence.occurrence_id
    assert edge.evidence_span == record.annotation.evidence.evidence_span


# ---------------------------------------------------------------------------
# 确定性矩阵
# ---------------------------------------------------------------------------

def test_前缀碰撞经生产入口编译成功():
    expected_persona_order, _ = _assert_prefix_collision_orders_diverge()

    compiled = _compile(
        PREFIX_COLLISION_RECORDS,
        scope=PREFIX_SCOPE,
        versions=PREFIX_VERSIONS,
    )

    assert list(compiled.included_personas) == expected_persona_order


def test_前缀碰撞的persona与lineage分别遵守独立顺序并通过载体检查():
    expected_persona_order, expected_lineage_persona_order = (
        _assert_prefix_collision_orders_diverge()
    )
    selected = tuple(
        sorted(PREFIX_COLLISION_RECORDS, key=lambda record: record.persona_id)
    )
    assert [record.persona_id for record in selected] == expected_persona_order

    compiled = compiler_module._compile_selected_records(
        selected,
        persona_versions=PREFIX_VERSIONS,
    )
    persona_order = [persona.persona_id for persona in compiled.personas]
    lineage_ids = [item.constraint_id for item in compiled.lineage]
    lineage_persona_order = [
        constraint_id.split(":", 1)[0] for constraint_id in lineage_ids
    ]

    assert persona_order != lineage_persona_order
    assert persona_order == expected_persona_order
    assert lineage_ids == sorted(lineage_ids)
    assert lineage_persona_order == expected_lineage_persona_order
    assert CompiledPersonas(
        personas=compiled.personas,
        lineage=compiled.lineage,
    ) == compiled


def test_普通多persona的两条canonical_order各自升序():
    compiled = _compile()
    persona_ids = [persona.persona_id for persona in compiled.personas]
    lineage_ids = [item.constraint_id for item in compiled.lineage]

    assert persona_ids == sorted(persona_ids)
    assert lineage_ids == sorted(lineage_ids)


def _bytes_of(compiled):
    return tuple(serialize_persona_yaml_v1(p) for p in compiled.personas)


def test_记录正序倒序产出同一字节():
    assert _bytes_of(_compile(TWO_PERSONAS)) == _bytes_of(
        _compile(list(reversed(TWO_PERSONAS)))
    )


def test_前缀碰撞候选全排列不改变两序字节或产物摘要():
    expected_persona_order, expected_lineage_persona_order = (
        _assert_prefix_collision_orders_diverge()
    )
    compiled_variants = [
        _compile(records, scope=PREFIX_SCOPE, versions=PREFIX_VERSIONS)
        for records in permutations(PREFIX_COLLISION_RECORDS)
    ]
    baseline = compiled_variants[0]
    baseline_persona_order = [persona.persona_id for persona in baseline.personas]
    baseline_lineage_order = [item.constraint_id for item in baseline.lineage]
    baseline_lineage_personas = [
        constraint_id.split(":", 1)[0] for constraint_id in baseline_lineage_order
    ]
    baseline_bytes = _bytes_of(baseline)
    baseline_sha256 = persona_snapshot_artifact_sha256(_members(baseline))

    assert baseline_persona_order == expected_persona_order
    assert baseline_lineage_personas == expected_lineage_persona_order
    assert all(
        [persona.persona_id for persona in compiled.personas] == baseline_persona_order
        for compiled in compiled_variants
    )
    assert all(
        [item.constraint_id for item in compiled.lineage] == baseline_lineage_order
        for compiled in compiled_variants
    )
    assert all(_bytes_of(compiled) == baseline_bytes for compiled in compiled_variants)
    assert all(
        persona_snapshot_artifact_sha256(_members(compiled)) == baseline_sha256
        for compiled in compiled_variants
    )


def test_同persona内约束按constraint_id排序而不是按候选顺序():
    """夹具刻意让两种顺序不同。

    `select_compilable_records()` 已经按 `mapping_candidate_id` 排过序，所以「输入正倒序
    产出相同字节」对**两种**排序都成立——它区分不了 compiler 到底按哪个排。
    这条断言先证明两种顺序确实不同，再要求结果是 constraint_id 顺序。
    """
    records = [
        _record(PERSONA_A, "0000000000000001", subtype="interest", value="丙"),
        _record(PERSONA_A, "0000000000000002", subtype="background", value="甲"),
        _record(PERSONA_A, "0000000000000003", subtype="experience", value="乙"),
    ]
    compiled = _compile(records, versions={PERSONA_A: "1.0.0"})
    ids = [f.constraint_id for f in compiled.personas[0].identity_facts]

    by_candidate = [f.subtype.value for f in compiled.personas[0].identity_facts]
    assert by_candidate != ["interest", "background", "experience"], (
        "夹具失效：候选顺序与 constraint_id 顺序恰好相同，这条断言区分不了两者"
    )
    assert ids == sorted(ids)


def test_lineage与edge各自按冻结键升序并拒绝乱序载体():
    """T7：正向产物与载体 fail-closed 守卫同时承重。"""
    records = [
        _record(PERSONA_A, "0000000000000003", value="合成重复取值"),
        _record(PERSONA_A, "0000000000000001", subtype="interest", value="合成取值甲"),
        _record(PERSONA_A, "0000000000000002", value="合成重复取值"),
    ]
    compiled = _compile(records, versions={PERSONA_A: "1.0.0"})

    lineage_ids = [item.constraint_id for item in compiled.lineage]
    assert lineage_ids == sorted(lineage_ids)
    assert all(
        [edge.mapping_candidate_id for edge in item.edges]
        == sorted(edge.mapping_candidate_id for edge in item.edges)
        for item in compiled.lineage
    )

    assert len(compiled.lineage) > 1, "夹具失效：无法构造乱序 lineage"
    with pytest.raises(
        PersonaSnapshotContractError, match="lineage 必须按 constraint_id 升序",
    ):
        replace(compiled, lineage=tuple(reversed(compiled.lineage)))

    with_multiple_edges = next(item for item in compiled.lineage if len(item.edges) == 2)
    with pytest.raises(
        PersonaSnapshotContractError,
        match="edges 必须按 mapping_candidate_id 升序",
    ):
        compiler_module.ConstraintLineage(
            constraint_id=with_multiple_edges.constraint_id,
            edges=tuple(reversed(with_multiple_edges.edges)),
        )


def test_lineage_builder直接收乱序selected仍显式排序edge():
    """T8a：绕过 eligibility 的同键排序，直接验证 builder 接缝。"""
    selected = (
        _record(PERSONA_A, "0000000000000002", value="合成重复取值"),
        _record(PERSONA_A, "0000000000000001", value="合成重复取值"),
    )
    candidate_ids = [record.mapping_candidate_id for record in selected]
    assert candidate_ids != sorted(candidate_ids), "夹具失效：selected 已经有序"

    compiled = compiler_module._compile_selected_records(
        selected,
        persona_versions={PERSONA_A: "1.0.0"},
    )

    assert [edge.mapping_candidate_id for edge in compiled.lineage[0].edges] == sorted(
        candidate_ids
    )


def test_同persona内约束输入顺序变化产出同一字节():
    records = [
        _record(PERSONA_A, "0000000000000001", subtype="interest", value="丙"),
        _record(PERSONA_A, "0000000000000002", subtype="background", value="甲"),
        _record(PERSONA_A, "0000000000000003", subtype="experience", value="乙"),
    ]
    forward = _compile(records, versions={PERSONA_A: "1.0.0"})
    backward = _compile(list(reversed(records)), versions={PERSONA_A: "1.0.0"})
    assert _bytes_of(forward) == _bytes_of(backward)


def test_多persona输入顺序变化产出同一产物摘要():
    forward = persona_snapshot_artifact_sha256(_members(_compile(TWO_PERSONAS)))
    backward = persona_snapshot_artifact_sha256(
        _members(_compile(list(reversed(TWO_PERSONAS))))
    )
    assert forward == backward


def test_lineage变化不改变persona字节与snapshot摘要():
    """T11：来源身份与内容身份是两条独立的轴。"""
    baseline_record = _record(
        PERSONA_A,
        "0000000000000001",
        value="合成稳定取值",
    )
    reviewer_changed = _record(
        PERSONA_A,
        "0000000000000001",
        value="合成稳定取值",
        reviewer="synthetic_reviewer_beta",
    )
    timestamp_changed = _record(
        PERSONA_A,
        "0000000000000001",
        value="合成稳定取值",
        review_timestamp="2026-08-24T00:00:00Z",
    )
    second_source = _record(
        PERSONA_A,
        "0000000000000002",
        value="合成稳定取值",
        reviewer="synthetic_reviewer_gamma",
        review_timestamp="2026-08-25T00:00:00Z",
    )

    baseline = _compile([baseline_record], versions={PERSONA_A: "1.0.0"})
    variants = (
        _compile([reviewer_changed], versions={PERSONA_A: "1.0.0"}),
        _compile([timestamp_changed], versions={PERSONA_A: "1.0.0"}),
        _compile(
            [baseline_record, second_source],
            versions={PERSONA_A: "1.0.0"},
        ),
    )

    assert baseline.lineage != variants[0].lineage
    assert baseline.lineage != variants[1].lineage
    assert len(variants[2].lineage[0].edges) == 2
    assert all(_bytes_of(variant) == _bytes_of(baseline) for variant in variants)
    baseline_sha = persona_snapshot_artifact_sha256(_members(baseline))
    assert all(
        persona_snapshot_artifact_sha256(_members(variant)) == baseline_sha
        for variant in variants
    )


def test_重复编译完全一致():
    first, second = _compile(), _compile()
    assert [f.constraint_id for p in first.personas for f in p.identity_facts] == [
        f.constraint_id for p in second.personas for f in p.identity_facts
    ]
    assert _bytes_of(first) == _bytes_of(second)
    assert persona_snapshot_artifact_sha256(_members(first)) == (
        persona_snapshot_artifact_sha256(_members(second))
    )


def test_persona按id稳定排序():
    assert [p.persona_id for p in _compile().personas] == sorted([PERSONA_A, PERSONA_B])
