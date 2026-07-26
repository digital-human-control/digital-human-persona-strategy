from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate

GroupKey = Callable[[MappingCandidate], str]


@dataclass(frozen=True)
class SamplingResult:
    selected: tuple[MappingCandidate, ...]
    semantic_group_count: int
    second_round_used: bool

    @property
    def selected_unique_persona_count(self) -> int:
        return len({candidate.persona_id for candidate in self.selected})


def _group_candidates(
    candidates: Iterable[MappingCandidate], *, group_key: GroupKey
) -> dict[str, list[MappingCandidate]]:
    grouped: dict[str, list[MappingCandidate]] = {}
    seen_ids: set[str] = set()
    for candidate in candidates:
        candidate_id = candidate.mapping_candidate_id
        if not candidate_id:
            raise ValueError("候选缺少 mapping_candidate_id")
        if candidate_id in seen_ids:
            raise ValueError(f"候选池存在重复 mapping_candidate_id: {candidate_id}")
        seen_ids.add(candidate_id)
        key = group_key(candidate)
        if not isinstance(key, str) or not key:
            raise ValueError("多样性键必须是非空字符串")
        grouped.setdefault(key, []).append(candidate)
    for group in grouped.values():
        group.sort(key=lambda c: c.mapping_candidate_id)
    return {key: grouped[key] for key in sorted(grouped)}


def _first_round(grouped: dict[str, list[MappingCandidate]]) -> list[MappingCandidate]:
    selected: list[MappingCandidate] = []
    used_persona_ids: set[str] = set()
    for key in sorted(grouped):
        remaining = grouped[key]
        chosen_index = next(
            (
                index for index, candidate in enumerate(remaining)
                if candidate.persona_id not in used_persona_ids
            ),
            0,
        )
        candidate = remaining.pop(chosen_index)
        selected.append(candidate)
        used_persona_ids.add(candidate.persona_id)
    return selected


def _fill_to_target(
    grouped: dict[str, list[MappingCandidate]],
    selected: list[MappingCandidate],
    *,
    target_total: int,
) -> None:
    while len(selected) < target_total:
        ordered_keys = sorted(
            (key for key, remaining in grouped.items() if remaining),
            key=lambda key: (-len(grouped[key]), key),
        )
        if not ordered_keys:
            raise ValueError("候选池耗尽，无法达到目标条数")
        for key in ordered_keys:
            if len(selected) >= target_total:
                break
            selected.append(grouped[key].pop(0))


def _sample(
    candidates: Iterable[MappingCandidate],
    *,
    group_key: GroupKey,
    target_total: int,
    minimum_per_group: int,
) -> SamplingResult:
    grouped = _group_candidates(candidates, group_key=group_key)
    if not grouped:
        if target_total == 0:
            return SamplingResult((), 0, False)
        raise ValueError("空候选池无法满足显式目标条数")
    if target_total < len(grouped):
        raise ValueError("target_total 不能小于语义组数")
    # two_per_group()内部推导target_total（group_count*2），调用方从未传过
    # 这个值。如果先报"target_total 不能大于候选池大小"，暴露的是调用方
    # 根本没表达过的约束，也看不出到底是哪个语义组数量不够；先报每组数量
    # 不足，才是调用方能采取行动的具体诊断，所以这个检查必须排在聚合大小
    # 检查之前。
    undersized = [key for key, group in grouped.items() if len(group) < minimum_per_group]
    if undersized:
        raise ValueError(f"语义组 {undersized} 每组至少需要 {minimum_per_group} 条候选")
    pool_size = sum(len(group) for group in grouped.values())
    if target_total > pool_size:
        raise ValueError("target_total 不能大于候选池大小")
    selected = _first_round(grouped)
    second_round_used = target_total > len(selected)
    _fill_to_target(grouped, selected, target_total=target_total)
    return SamplingResult(tuple(selected), len(grouped), second_round_used)


def one_per_group(
    candidates: Iterable[MappingCandidate], *, group_key: GroupKey
) -> SamplingResult:
    candidate_list = list(candidates)
    group_count = len(_group_candidates(candidate_list, group_key=group_key))
    return _sample(
        candidate_list,
        group_key=group_key,
        target_total=group_count,
        minimum_per_group=1,
    )


def two_per_group(
    candidates: Iterable[MappingCandidate], *, group_key: GroupKey
) -> SamplingResult:
    candidate_list = list(candidates)
    group_count = len(_group_candidates(candidate_list, group_key=group_key))
    return _sample(
        candidate_list,
        group_key=group_key,
        target_total=group_count * 2,
        minimum_per_group=2,
    )


def one_per_group_then_fill_to(
    candidates: Iterable[MappingCandidate],
    *,
    group_key: GroupKey,
    target_total: int,
) -> SamplingResult:
    return _sample(
        list(candidates),
        group_key=group_key,
        target_total=target_total,
        minimum_per_group=1,
    )
