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

## 明确延期：逐约束 lineage

`#10` 要求「每条进入 P 的约束必须保留 evidence 和完整来源链」，但 `PersonaConstraints`
没有逐约束的 `mapping_candidate_id` / evidence 字段。本刀只完成确定性编译，
**不声称 per-constraint provenance 已完成**。`source_domain` 因此保持 `None`：往里塞
CharacterBench 的原始 domain 等于顺手替 lineage 做了一半决定。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.schema import AnnotationDecision
from persona_schema.loader import serialize_persona_yaml_v1
from persona_schema.models import SCHEMA_VERSION, PersonaConstraints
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

SCOPE = ReleaseScope(
    persona_ids=frozenset({PERSONA_A, PERSONA_B}),
    constraint_types=frozenset({"identity_fact"}),
)
VERSIONS = {PERSONA_A: "1.0.0", PERSONA_B: "2.3.1"}


def _record(persona_id, suffix, *, subtype="background", value="合成取值"):
    return calibration_record(
        persona_id, suffix,
        confirmed_annotation(subtype=subtype, value=value),
    )


TWO_PERSONAS = [
    _record(PERSONA_A, "0000000000000001", subtype="background", value="合成取值甲"),
    _record(PERSONA_A, "0000000000000002", subtype="experience", value="合成取值乙"),
    _record(PERSONA_B, "0000000000000003", subtype="personality", value="合成取值丙"),
]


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
    assert public == {"compile_persona_snapshot", "CompiledPersonas"}


def test_裸records不被接受():
    with pytest.raises(PersonaSnapshotContractError):
        compile_persona_snapshot(
            tuple(TWO_PERSONAS), release_scope=SCOPE, persona_versions=VERSIONS,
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


def test_同一persona内出现重复约束时失败而不是去重():
    """自动去重会静默丢掉一条人工结论，且无法判定丢的是哪条。"""
    records = [
        _record(PERSONA_A, "0000000000000001", subtype="background", value="同一取值"),
        _record(PERSONA_A, "0000000000000002", subtype="background", value="同一取值"),
    ]
    with pytest.raises(PersonaSnapshotContractError):
        _compile(records, versions={PERSONA_A: "1.0.0"})


# ---------------------------------------------------------------------------
# 计数是派生的
# ---------------------------------------------------------------------------

def test_计数由内容派生不接受自由参数():
    compiled = _compile()
    assert compiled.included_personas == tuple(sorted([PERSONA_A, PERSONA_B]))
    assert compiled.included_constraint_types == ("identity_fact",)
    assert compiled.included_constraint_count == 3
    assert compiled.included_source_candidate_count == 3
    assert set(CompiledPersonas.__dataclass_fields__) == {
        "personas", "source_candidate_count",
    }


# ---------------------------------------------------------------------------
# 确定性矩阵
# ---------------------------------------------------------------------------

def _bytes_of(compiled):
    return tuple(serialize_persona_yaml_v1(p) for p in compiled.personas)


def test_记录正序倒序产出同一字节():
    assert _bytes_of(_compile(TWO_PERSONAS)) == _bytes_of(
        _compile(list(reversed(TWO_PERSONAS)))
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
