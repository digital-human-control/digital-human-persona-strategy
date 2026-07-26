import dataclasses

import pytest

from evaluation.characterbench.calibration.sampling import (
    one_per_group,
    one_per_group_then_fill_to,
    two_per_group,
)


def ids(result):
    return [candidate.mapping_candidate_id for candidate in result.selected]


def test_one_per_group_covers_every_group(make_candidate):
    result = one_per_group([
        make_candidate(candidate_id="cand:a:2", relation="parent"),
        make_candidate(candidate_id="cand:a:1", relation="parent"),
        make_candidate(candidate_id="cand:b:1", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:a:1", "cand:b:1"]
    assert result.semantic_group_count == 2
    assert result.second_round_used is False


def test_first_round_prefers_unused_persona(make_candidate):
    result = one_per_group([
        make_candidate(candidate_id="cand:01", persona_id="persona_shared", relation="parent"),
        make_candidate(candidate_id="cand:02", persona_id="persona_shared", relation="sibling"),
        make_candidate(candidate_id="cand:03", persona_id="persona_unique", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:01", "cand:03"]


def test_group_coverage_wins_over_persona_uniqueness(make_candidate):
    # 组覆盖优先于persona唯一：b组唯一的候选persona已被a组占用，此时必须
    # 回退到索引0把它选进来，而不是跳过整个语义组。这里a组故意留了更多
    # 剩余候选，一旦第一轮跳过b组，第二轮会按剩余数降序改从a组补人，
    # 结果里b组彻底消失——这正是要钉住的失败形态。
    result = one_per_group([
        make_candidate(candidate_id="cand:a1", persona_id="persona_1", relation="parent"),
        make_candidate(candidate_id="cand:a2", persona_id="persona_2", relation="parent"),
        make_candidate(candidate_id="cand:a3", persona_id="persona_3", relation="parent"),
        make_candidate(candidate_id="cand:b1", persona_id="persona_1", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:a1", "cand:b1"]


def test_two_per_group_selects_two_each(make_candidate):
    result = two_per_group([
        make_candidate(candidate_id="cand:p1", relation="parent"),
        make_candidate(candidate_id="cand:p2", relation="parent"),
        make_candidate(candidate_id="cand:s1", relation="sibling"),
        make_candidate(candidate_id="cand:s2", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:p1", "cand:s1", "cand:p2", "cand:s2"]
    assert result.second_round_used is True


def test_second_round_uses_remaining_count_then_group_key(make_candidate):
    candidates = [
        *[make_candidate(candidate_id=f"cand:a{i}", relation="a") for i in range(1, 5)],
        *[make_candidate(candidate_id=f"cand:b{i}", relation="b") for i in range(1, 3)],
        *[make_candidate(candidate_id=f"cand:c{i}", relation="c") for i in range(1, 4)],
    ]
    result = one_per_group_then_fill_to(
        candidates, group_key=lambda c: c.relation, target_total=5
    )
    assert ids(result) == ["cand:a1", "cand:b1", "cand:c1", "cand:a2", "cand:c2"]


def test_input_reversal_is_identical(make_candidate):
    candidates = [
        make_candidate(candidate_id="cand:a2", relation="a"),
        make_candidate(candidate_id="cand:a1", relation="a"),
        make_candidate(candidate_id="cand:b2", relation="b"),
        make_candidate(candidate_id="cand:b1", relation="b"),
    ]
    assert ids(two_per_group(candidates, group_key=lambda c: c.relation)) == ids(
        two_per_group(list(reversed(candidates)), group_key=lambda c: c.relation)
    )


def test_used_persona_ids_reset_between_calls(make_candidate):
    # used_persona_ids必须每次调用重建。每组放两条且persona交叉，这样
    # 第二次调用时若沿用上一次的已用集合，两组都会退回索引0，选出的
    # 第二条会从cand:b2变成cand:b1——单候选组的池子看不出这个区别。
    candidates = [
        make_candidate(candidate_id="cand:a1", persona_id="persona_1", relation="a"),
        make_candidate(candidate_id="cand:a2", persona_id="persona_2", relation="a"),
        make_candidate(candidate_id="cand:b1", persona_id="persona_1", relation="b"),
        make_candidate(candidate_id="cand:b2", persona_id="persona_2", relation="b"),
    ]
    first = one_per_group(candidates, group_key=lambda c: c.relation)
    second = one_per_group(candidates, group_key=lambda c: c.relation)
    assert ids(first) == ["cand:a1", "cand:b2"]
    assert ids(second) == ids(first)


def test_empty_one_and_two_per_group_are_valid_empty_results():
    assert one_per_group([], group_key=lambda c: c.relation).selected == ()
    assert two_per_group([], group_key=lambda c: c.relation).selected == ()


def test_explicit_positive_budget_rejects_empty_pool():
    with pytest.raises(ValueError, match="显式目标"):
        one_per_group_then_fill_to([], group_key=lambda c: c.relation, target_total=10)


def test_duplicate_candidate_ids_are_rejected(make_candidate):
    with pytest.raises(ValueError, match="重复 mapping_candidate_id"):
        one_per_group([
            make_candidate(candidate_id="cand:dup", relation="a"),
            make_candidate(candidate_id="cand:dup", relation="b"),
        ], group_key=lambda c: c.relation)


def test_empty_group_key_is_rejected(make_candidate):
    with pytest.raises(ValueError, match="非空字符串"):
        one_per_group([make_candidate(relation=None)], group_key=lambda c: c.relation)


def test_two_per_group_requires_two_candidates_in_every_group(make_candidate):
    with pytest.raises(ValueError, match="至少需要 2 条"):
        two_per_group([
            make_candidate(candidate_id="cand:a1", relation="a"),
            make_candidate(candidate_id="cand:b1", relation="b"),
            make_candidate(candidate_id="cand:b2", relation="b"),
        ], group_key=lambda c: c.relation)


def test_fill_budget_bounds_are_rejected(make_candidate):
    candidates = [
        make_candidate(candidate_id="cand:a", relation="a"),
        make_candidate(candidate_id="cand:b", relation="b"),
    ]
    with pytest.raises(ValueError, match="不能小于语义组数"):
        one_per_group_then_fill_to(candidates, group_key=lambda c: c.relation, target_total=1)
    with pytest.raises(ValueError, match="不能大于候选池"):
        one_per_group_then_fill_to(candidates, group_key=lambda c: c.relation, target_total=3)


# ---------------------------------------------------------------------------
# 项目负责人在 brief 之外追加的要求（Addition A/B/C）。
# ---------------------------------------------------------------------------


def _second_round_pool(make_candidate):
    # 与test_second_round_uses_remaining_count_then_group_key同构：3个语义组、
    # 组内数量不等（4/2/3），target_total=5必然触发第二轮。用它做mutation/
    # 不变性测试的共享底座，这样"确实跑到了第二轮"这件事不用每个测试重新论证。
    return [
        *[make_candidate(candidate_id=f"cand:a{i}", relation="a") for i in range(1, 5)],
        *[make_candidate(candidate_id=f"cand:b{i}", relation="b") for i in range(1, 3)],
        *[make_candidate(candidate_id=f"cand:c{i}", relation="c") for i in range(1, 4)],
    ]


def test_caller_list_is_not_reordered_or_drained(make_candidate):
    # Addition A-1：防的是"抽样器就地pop/sort调用方传入的list"这类最容易犯、
    # 又最不容易被现有断言发现的缺陷——brief里的测试只看返回值selected，
    # 从不检查candidates这个入参列表本身有没有被打乱或掏空。用能触发第二轮的
    # 候选池：_first_round()和_fill_to_target()都会执行，如果实现是就地
    # remaining.pop(...)操作调用方传入的原始list（而不是_group_candidates
    # 内部另建的分组list），这里就会失败。
    candidates = _second_round_pool(make_candidate)
    ids_before = [id(c) for c in candidates]
    one_per_group_then_fill_to(candidates, group_key=lambda c: c.relation, target_total=5)
    assert [id(c) for c in candidates] == ids_before


def _snapshot_fields(candidates):
    return [
        {f.name: getattr(candidate, f.name) for f in dataclasses.fields(candidate)}
        for candidate in candidates
    ]


@pytest.mark.parametrize(
    "call",
    [
        lambda candidates: one_per_group(candidates, group_key=lambda c: c.relation),
        lambda candidates: two_per_group(candidates, group_key=lambda c: c.relation),
        lambda candidates: one_per_group_then_fill_to(
            candidates, group_key=lambda c: c.relation, target_total=5
        ),
    ],
    ids=["one_per_group", "two_per_group", "one_per_group_then_fill_to"],
)
def test_candidates_are_not_mutated(make_candidate, call):
    # Addition A-2：只证明"入参列表没被重排/掏空"（A-1）还不够——候选对象
    # 本身也可能被就地改写（比如误把_first_round()选出的candidate字段
    # 顺手改掉）。逐字段快照（不用dataclasses.asdict，因为它会递归展开
    # source_occurrences，比较行为不直观）覆盖三个公开入口，因为它们内部
    # 走的是不同路径（one_per_group/two_per_group额外多了一次
    # _group_candidates调用来算group_count）。
    candidates = _second_round_pool(make_candidate)
    before = _snapshot_fields(candidates)
    call(candidates)
    after = _snapshot_fields(candidates)
    assert before == after


def test_arbitrary_permutation_is_identical(make_candidate):
    # Addition B：brief只测了整体反转（test_input_reversal_is_identical），
    # 反转是排序里最容易"侥幸"通过的一种置换——很多错误的排序键在完全对称的
    # 反转输入下也能撞对结果。这里额外手写一个非对称的置换（不是反转，也不是
    # 恒等），覆盖全部9个候选，用来证明结果真的只取决于候选内容而不是输入位置。
    # 刻意不用random.shuffle：那样会把不确定性重新带回测试本身。
    candidates = _second_round_pool(make_candidate)
    scrambled_order = [candidates[i] for i in (6, 2, 8, 0, 5, 3, 1, 7, 4)]

    original_ids = ids(one_per_group_then_fill_to(
        candidates, group_key=lambda c: c.relation, target_total=5
    ))
    reversed_ids = ids(one_per_group_then_fill_to(
        list(reversed(candidates)), group_key=lambda c: c.relation, target_total=5
    ))
    scrambled_ids = ids(one_per_group_then_fill_to(
        scrambled_order, group_key=lambda c: c.relation, target_total=5
    ))

    expected = ["cand:a1", "cand:b1", "cand:c1", "cand:a2", "cand:c2"]
    assert original_ids == expected
    assert reversed_ids == expected
    assert scrambled_ids == expected


def test_segment_index_does_not_affect_selection(make_candidate):
    # Addition C：segment_index是来源在原文里的位置，是"这条事实在文档哪里
    # 出现"的记录，不是抽样应该看的信号。如果排序键不小心带上了segment_index
    # （比如误把它当tie-break），校准集会不知不觉依赖"事实恰好排在文档第几段"
    # 这种和语义质量无关的偶然属性。两个候选池除了segment_index，其余
    # （candidate_id/persona_id/relation）逐一相同。
    def build(segment_indices):
        return [
            make_candidate(candidate_id="cand:a1", relation="a", segment_index=segment_indices[0]),
            make_candidate(candidate_id="cand:a2", relation="a", segment_index=segment_indices[1]),
            make_candidate(candidate_id="cand:b1", relation="b", segment_index=segment_indices[2]),
            make_candidate(candidate_id="cand:b2", relation="b", segment_index=segment_indices[3]),
        ]

    pool_low = build([0, 1, 2, 3])
    pool_high = build([9, 5, 7, 1])

    assert ids(two_per_group(pool_low, group_key=lambda c: c.relation)) == ids(
        two_per_group(pool_high, group_key=lambda c: c.relation)
    )
