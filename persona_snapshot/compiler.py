"""Persona Compiler：已选记录 → `PersonaConstraints`（`#10` Phase 1）。

## 唯一公开入口收 snapshot，不收裸 records

`select_compilable_records()` 的价值不只是过滤：它同时强制入口必须是经过 ingestion 业务
校验的 `IngestedDecisionSnapshot`，并且只放行 `human_confirmed`。若再公开一个
`compile_records(records)`，调用方就能自己拼一个 `tuple[CalibrationRecord]` 绕过去，
`rejected` / `pending` 重新有机会进入 compiler。因此本模块只有一个公开函数，
挑选与编译之间没有可被绕开的缝。

## constraint_id 是结果，不是输入

`persona_schema` 已经拥有完整 authority：`IdentityFact.create()` → `expected_constraint_id()`
→ `generate_constraint_id()`，而 `PersonaConstraints.validate()` 会按当前内容**重算**一次
并比对（同时覆盖重复 ID 与 persona 前缀）。所以本模块只挑语义字段，既不生成 ID，也不
自己再查一遍重复——那会变成同一条规则的第二个实现。

## `persona_version` 由调用方给

`PersonaConstraints.persona_version` 参与 `to_dict()`，因而参与产物字节。靠 dataclass
默认值 `"1.0.0"` 混过去，等于让产物身份取决于谁都没决定过的缺省值；写成
`persona_version = persona_snapshot_version`，则把「单 persona 内容版本」与「整批 snapshot
发布版本」重新压成一根轴。两者都不做：调用方显式给出，键集合必须与被选中的 persona
集合精确相等。

## 一期只做 identity_fact

被选中却不属于一期类型的记录**报错**，不静默跳过：静默跳过会让 manifest 上的计数与
release_scope 声称的范围对不上，而两边各自看起来都合理。

## 逐约束 lineage 是独立的内存投影

`#115` Stage 1 将每条入选 candidate 的 reviewer / timestamp / evidence 投影为
lineage edge。每条 candidate 仍先独立经过 `IdentityFact.create()`，只有得到 exact
same `constraint_id` 时才归并为一个约束和 N 条 edge。lineage 不进
`PersonaConstraints` / `source_domain`，也不进 persona YAML 字节或 snapshot 摘要。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping

from persona_schema.models import IdentityFact, IdentitySubtype, PersonaConstraints

from .eligibility import ReleaseScope, effective_constraint_type, select_compilable_records
from .member_index import PersonaSnapshotContractError

if TYPE_CHECKING:  # pragma: no cover
    from evaluation.characterbench.calibration.io.decision_snapshot import (
        IngestedDecisionSnapshot,
    )
    from evaluation.characterbench.calibration.schema import CalibrationRecord

#: 一期编译的 constraint type。加第二个必须是一次显式的合同变更。
_PHASE1_CONSTRAINT_TYPES = frozenset({"identity_fact"})


@dataclass(frozen=True)
class LineageEdge:
    """decision snapshot 中一条人工确认来源的内存投影。"""

    mapping_candidate_id: str
    reviewer: str
    review_timestamp: str
    evidence_occurrence_id: str
    evidence_span: str


@dataclass(frozen=True)
class ConstraintLineage:
    """一个 exact `constraint_id` 对应的非空、确定排序来源集。"""

    constraint_id: str
    edges: tuple[LineageEdge, ...]

    def __post_init__(self) -> None:
        if not self.edges:
            raise PersonaSnapshotContractError("ConstraintLineage.edges 不得为空")
        candidate_ids = [edge.mapping_candidate_id for edge in self.edges]
        if candidate_ids != sorted(candidate_ids):
            raise PersonaSnapshotContractError(
                "ConstraintLineage.edges 必须按 mapping_candidate_id 升序"
            )


@dataclass(frozen=True)
class CompiledPersonas:
    """编译结果的内存载体。

    计数是**派生**属性，不是可传入的自由参数——重新放一套「为了方便」的计数字段，
    就是下一轮漂移源。范围、摘要、发布身份分别属 eligibility / member index / manifest，
    这里一律不复制。
    """

    personas: tuple[PersonaConstraints, ...]
    lineage: tuple[ConstraintLineage, ...]

    def __post_init__(self) -> None:
        if not self.personas:
            raise PersonaSnapshotContractError("空快照不得发布")
        ids = [persona.persona_id for persona in self.personas]
        if len(set(ids)) != len(ids):
            raise PersonaSnapshotContractError("同一批里 persona_id 重复")
        if ids != sorted(ids):
            raise PersonaSnapshotContractError(
                "personas 必须按 persona_id 升序：顺序属产物身份的一部分，"
                "由本载体守住，下游不再各自重排"
            )
        if not self.lineage:
            raise PersonaSnapshotContractError("lineage 不得为空")
        lineage_ids = [item.constraint_id for item in self.lineage]
        if lineage_ids != sorted(lineage_ids):
            raise PersonaSnapshotContractError(
                "lineage 必须按 constraint_id 升序"
            )
        if len(lineage_ids) != len(set(lineage_ids)):
            raise PersonaSnapshotContractError("lineage 中 constraint_id 重复")

        persona_constraint_ids = {
            constraint.constraint_id
            for persona in self.personas
            for group in persona.all_groups().values()
            for constraint in group
        }
        lineage_constraint_ids = set(lineage_ids)
        if lineage_constraint_ids != persona_constraint_ids:
            raise PersonaSnapshotContractError(
                "lineage 与 personas 的 constraint_id 集合必须双向相等；"
                f"lineage 缺少 {len(persona_constraint_ids - lineage_constraint_ids)} 条，"
                f"多出 {len(lineage_constraint_ids - persona_constraint_ids)} 条"
            )

    @property
    def included_personas(self) -> tuple[str, ...]:
        return tuple(persona.persona_id for persona in self.personas)

    @property
    def included_constraint_types(self) -> tuple[str, ...]:
        types = {
            constraint.to_dict()["constraint_type"]
            for persona in self.personas
            for group in persona.all_groups().values()
            for constraint in group
        }
        return tuple(sorted(types))

    @property
    def included_constraint_count(self) -> int:
        return sum(
            len(group)
            for persona in self.personas
            for group in persona.all_groups().values()
        )

    @property
    def included_source_candidate_count(self) -> int:
        return sum(len(item.edges) for item in self.lineage)


def _assert_versions(persona_ids: set[str], persona_versions: Mapping[str, str]) -> None:
    if not isinstance(persona_versions, Mapping):
        raise PersonaSnapshotContractError("persona_versions 必须是映射")
    declared = set(persona_versions)
    if declared != persona_ids:
        raise PersonaSnapshotContractError(
            f"persona_versions 的键集合必须与被选中的 persona 精确相等；"
            f"缺少 {len(persona_ids - declared)} 个，多出 {len(declared - persona_ids)} 个"
        )
    for persona_id, version in persona_versions.items():
        if not isinstance(version, str) or not version.strip():
            raise PersonaSnapshotContractError(
                f"persona_version 必须是非空字符串，某个 persona 实得 {version!r}"
            )


def _identity_fact(record, persona_id: str) -> IdentityFact:
    corrected = record.annotation.corrected_constraint
    try:
        subtype = IdentitySubtype(corrected.subtype)
    except ValueError:
        raise PersonaSnapshotContractError(
            f"identity_fact 的 subtype 不属于 {[s.value for s in IdentitySubtype]}，"
            f"实得 {corrected.subtype!r}"
        ) from None
    # source_domain 保持 None：lineage 是独立内存投影，见模块 docstring。
    return IdentityFact.create(persona_id=persona_id, subtype=subtype, value=corrected.value)


def _lineage_edge(record: "CalibrationRecord") -> LineageEdge:
    annotation = record.annotation
    evidence = annotation.evidence
    if (
        evidence is None
        or annotation.reviewer is None
        or annotation.review_timestamp is None
    ):
        raise PersonaSnapshotContractError(
            "human_confirmed 记录缺少 reviewer / review_timestamp / evidence；"
            "decision snapshot 没有经过 ingestion 业务校验"
        )
    return LineageEdge(
        mapping_candidate_id=record.mapping_candidate_id,
        reviewer=annotation.reviewer,
        review_timestamp=annotation.review_timestamp,
        evidence_occurrence_id=evidence.occurrence_id,
        evidence_span=evidence.evidence_span,
    )


def _compile_selected_records(
    selected: tuple["CalibrationRecord", ...],
    *,
    persona_versions: Mapping[str, str],
) -> CompiledPersonas:
    """私有 builder：为 T8a 暴露绕过 eligibility 排序的可证伪接缝。"""
    grouped: dict[str, list["CalibrationRecord"]] = {}
    for record in selected:
        constraint_type = effective_constraint_type(record)
        if constraint_type not in _PHASE1_CONSTRAINT_TYPES:
            raise PersonaSnapshotContractError(
                f"被选中的记录 constraint_type={constraint_type!r} 不属于一期范围 "
                f"{sorted(_PHASE1_CONSTRAINT_TYPES)}。静默跳过会让 manifest 上的计数与"
                "release_scope 声称的范围对不上，而两边各自看起来都合理"
            )
        grouped.setdefault(record.persona_id, []).append(record)

    _assert_versions(set(grouped), persona_versions)

    personas = []
    lineage = []
    # grouped 的插入序来自候选层的 mapping_candidate_id 排序，不拥有任一输出序的
    # authority。这里仅收集；循环结束后由两条载体合同分别定义 canonical order。
    for persona_id in grouped:
        facts_by_constraint_id: dict[str, IdentityFact] = {}
        edges_by_constraint_id: dict[str, list[LineageEdge]] = {}

        for record in grouped[persona_id]:
            # 每条 candidate 必须独立走 schema authority；不在这里预判语义相等。
            fact = _identity_fact(record, persona_id)
            facts_by_constraint_id.setdefault(fact.constraint_id, fact)
            edges_by_constraint_id.setdefault(fact.constraint_id, []).append(
                _lineage_edge(record)
            )

        constraint_ids = sorted(facts_by_constraint_id)
        facts = tuple(facts_by_constraint_id[constraint_id] for constraint_id in constraint_ids)
        for constraint_id in constraint_ids:
            lineage.append(
                ConstraintLineage(
                    constraint_id=constraint_id,
                    edges=tuple(
                        sorted(
                            edges_by_constraint_id[constraint_id],
                            key=lambda edge: edge.mapping_candidate_id,
                        )
                    ),
                )
            )

        persona = PersonaConstraints(
            persona_id=persona_id,
            persona_version=persona_versions[persona_id],
            identity_facts=facts,
        )
        # 归并发生在 schema 构造之前，但不得绕过现有 duplicate-ID 守卫。
        problems = persona.validate()
        if problems:
            raise PersonaSnapshotContractError(
                f"编译出的 persona 未通过 persona_schema 校验：{'；'.join(problems)}"
            )
        personas.append(persona)

    ordered_personas = tuple(sorted(personas, key=lambda persona: persona.persona_id))
    ordered_lineage = tuple(sorted(lineage, key=lambda item: item.constraint_id))
    return CompiledPersonas(personas=ordered_personas, lineage=ordered_lineage)


def compile_persona_snapshot(
    snapshot: "IngestedDecisionSnapshot",
    *,
    release_scope: ReleaseScope,
    persona_versions: Mapping[str, str],
) -> CompiledPersonas:
    """唯一公开入口。挑选 → 编译 → 逐个 persona 过 schema 自己的校验。"""
    selected = select_compilable_records(snapshot, release_scope=release_scope)
    if not selected:
        raise PersonaSnapshotContractError(
            "本轮没有任何可编译记录：空快照不得发布"
        )
    return _compile_selected_records(
        selected,
        persona_versions=persona_versions,
    )
