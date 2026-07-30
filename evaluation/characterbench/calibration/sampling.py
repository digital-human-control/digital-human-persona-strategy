from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate

# group_key契约：必须是纯函数，且返回非空字符串。
# 纯函数不是风格偏好——one_per_group()/two_per_group()会先调一次
# _group_candidates()推导group_count，再在_sample()里对同一批候选调第二次。
# 带状态的键（按调用次数轮换、按已见过的候选改判等）会让两次分组结果不同，
# 推导出来的target_total于是对不上真正参与抽样的分组，调用方看到的是一个
# 无法解释的"target_total 不能小于语义组数"，而真正的原因在它自己的键里。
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
            # 这一条不只是"报告候选池耗尽"，它是外层while唯一的终止条件：
            # 所有分组都空了而len(selected)还没到target_total时，删掉它
            # while就会永远空转（内层for没有可迭代的key，selected不再增长）。
            # 三个公开入口都到不了这里——_sample()已经先校验过
            # target_total <= pool_size。正因为没有公开路径能触发它，
            # 钉住它只能直接调这个私有helper，见
            # test_fill_to_target_raises_instead_of_looping_forever。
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
    # 这个换序不会波及显式传target_total的one_per_group_then_fill_to：它的
    # minimum_per_group=1，而_group_candidates()只有在append候选时才会建出
    # 组键，任何存在的组都至少有1条候选，所以undersized可证恒为空——前置的
    # 这个检查对它永远不触发，"不能大于候选池大小"仍是它唯一会看到的预算
    # 诊断，换序不会把显式预算调用方的越界错误掩盖成每组数量不足。这也正是
    # 撤销换序（演练D5）只会红掉two_per_group那一个测试的原因。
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
