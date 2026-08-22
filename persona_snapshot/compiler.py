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

## 逐约束 lineage 明确延期

`#10` 要求「每条进入 P 的约束必须保留 evidence 和完整来源链」，但 `PersonaConstraints`
没有逐约束的 `mapping_candidate_id` / evidence 字段。本模块只完成确定性编译，
**不声称 per-constraint provenance 已完成**；`source_domain` 保持 `None`，因为往里塞
CharacterBench 原始 domain 等于顺手替 lineage 做了一半决定。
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

#: 一期编译的 constraint type。加第二个必须是一次显式的合同变更。
_PHASE1_CONSTRAINT_TYPES = frozenset({"identity_fact"})


@dataclass(frozen=True)
class CompiledPersonas:
    """编译结果的内存载体。

    计数是**派生**属性，不是可传入的自由参数——重新放一套「为了方便」的计数字段，
    就是下一轮漂移源。范围、摘要、发布身份分别属 eligibility / member index / manifest，
    这里一律不复制。
    """

    personas: tuple[PersonaConstraints, ...]
    source_candidate_count: int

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
        if not isinstance(self.source_candidate_count, int) or (
            self.source_candidate_count <= 0
        ):
            raise PersonaSnapshotContractError("source_candidate_count 必须是正整数")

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
        return self.source_candidate_count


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
    # source_domain 保持 None：逐约束 lineage 明确延期，见模块 docstring。
    return IdentityFact.create(persona_id=persona_id, subtype=subtype, value=corrected.value)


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

    grouped: dict[str, list] = {}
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
    # 不在这里再排一次：`select_compilable_records()` 按 `mapping_candidate_id` 排序，
    # 而候选 ID 以 `cand:{persona_id}:` 开头，分组的插入顺序因此已经是 persona_id 升序。
    # 真正**执行**这条顺序的是 `CompiledPersonas.__post_init__`——上游顺序若变，
    # 那里会直接拒绝，而不是在这里静默重排把变化盖掉。
    for persona_id in grouped:
        facts = tuple(
            sorted(
                (_identity_fact(record, persona_id) for record in grouped[persona_id]),
                key=lambda fact: fact.constraint_id,
            )
        )
        persona = PersonaConstraints(
            persona_id=persona_id,
            persona_version=persona_versions[persona_id],
            identity_facts=facts,
        )
        # 重复 ID / persona 前缀 / 内容与 ID 一致性都由这一次调用回答。
        # 在这里另写一遍，就是同一条规则的第二个实现。
        problems = persona.validate()
        if problems:
            raise PersonaSnapshotContractError(
                f"编译出的 persona 未通过 persona_schema 校验：{'；'.join(problems)}"
            )
        personas.append(persona)

    return CompiledPersonas(
        personas=tuple(personas), source_candidate_count=len(selected),
    )
