import copy
import dataclasses

import pytest

from evaluation.characterbench.calibration.sampling import (
    _fill_to_target,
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
    # 这个池子是唯一一个selected_unique_persona_count != len(selected)的地方：
    # a1和b1共用persona_1，所以选了2条却只覆盖1个persona。它是manifest字段，
    # 只在两值相等的池子上断言等于没断言——把body换成len(self.selected)照样绿。
    assert result.selected_unique_persona_count == 1


def test_two_per_group_selects_two_each(make_candidate):
    result = two_per_group([
        make_candidate(candidate_id="cand:p1", relation="parent"),
        make_candidate(candidate_id="cand:p2", relation="parent"),
        make_candidate(candidate_id="cand:s1", relation="sibling"),
        make_candidate(candidate_id="cand:s2", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:p1", "cand:s1", "cand:p2", "cand:s2"]
    assert len(result.selected) == 4
    assert result.second_round_used is True
    # semantic_group_count必须在它和len(selected)不相等的池子上钉住：这里选了
    # 4条但只有2个语义组。唯一另一处断言（test_one_per_group_covers_every_group）
    # 两值都是2，把它写成len(selected)也不会红。
    assert result.semantic_group_count == 2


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
    assert len(result.selected) == 5
    assert result.semantic_group_count == 3


def test_fill_needs_multiple_passes_over_the_groups(make_candidate):
    # _fill_to_target()的while是多轮的：一轮for只能给每个非空组各补1条，
    # 组间数量越悬殊，需要的轮数越多。现有池子都一轮就填满，把while换成if
    # 全套仍绿，抽样却会静默少给记录、且不报错。这里5/2/2的池子要跑4轮，
    # 换成if只会返回6条。
    # 这不是构造出来的形态，正是Task 5里MR4的真实形状：
    # one_per_group_then_fill_to(mr4_pool, target_total=10)，池子是
    # 6条domain_a + 4条domain_b，需要5轮；换成if会返回4条记录且不报任何错。
    candidates = [
        *[make_candidate(candidate_id=f"cand:a{i}", relation="a") for i in range(1, 6)],
        *[make_candidate(candidate_id=f"cand:b{i}", relation="b") for i in range(1, 3)],
        *[make_candidate(candidate_id=f"cand:c{i}", relation="c") for i in range(1, 3)],
    ]
    result = one_per_group_then_fill_to(
        candidates, group_key=lambda c: c.relation, target_total=9
    )
    assert ids(result) == [
        "cand:a1", "cand:b1", "cand:c1",
        "cand:a2", "cand:b2", "cand:c2",
        "cand:a3", "cand:a4", "cand:a5",
    ]
    assert len(result.selected) == 9


def test_fill_to_target_raises_instead_of_looping_forever(make_candidate):
    # 直接调私有helper是刻意的：_sample()在进入_fill_to_target()之前已经校验过
    # target_total <= pool_size，三个公开入口都构造不出"分组全空但还没填满"的
    # 状态。但这个守卫不是死代码——它是那个while唯一的终止条件，删掉之后
    # 循环会永远空转而不是抛错。上一条测试刚把多轮while变成了被钉住的行为，
    # 就更不能让它唯一的出口失去保护。没有公开路径的分支只能从私有入口钉。
    grouped = {"a": [make_candidate(candidate_id="cand:a1", relation="a")]}
    with pytest.raises(ValueError, match="候选池耗尽"):
        _fill_to_target(grouped, [], target_total=5)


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


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (
            lambda cs: one_per_group(cs, group_key=lambda c: c.relation),
            ["cand:a1", "cand:b2"],
        ),
        (
            lambda cs: two_per_group(cs, group_key=lambda c: c.relation),
            ["cand:a1", "cand:b2", "cand:a2", "cand:b1"],
        ),
        (
            lambda cs: one_per_group_then_fill_to(
                cs, group_key=lambda c: c.relation, target_total=3
            ),
            ["cand:a1", "cand:b2", "cand:a2"],
        ),
    ],
    ids=["one_per_group", "two_per_group", "one_per_group_then_fill_to"],
)
def test_used_persona_ids_reset_between_calls(make_candidate, call, expected):
    # used_persona_ids必须每次调用重建。每组放两条且persona交叉，这样
    # 第二次调用时若沿用上一次的已用集合，两组都会退回索引0，选出的
    # 第二条会从cand:b2变成cand:b1——单候选组的池子看不出这个区别。
    # 三个公开入口都要覆盖：泄漏点在_first_round()里，而三个入口都会走到它，
    # 只钉one_per_group等于只保护了三分之一的调用面。
    # 必须钉绝对期望而不是"两次调用相等"——模块级集合从第2次调用起就稳定了，
    # "相等"在泄漏下同样成立。
    candidates = [
        make_candidate(candidate_id="cand:a1", persona_id="persona_1", relation="a"),
        make_candidate(candidate_id="cand:a2", persona_id="persona_2", relation="a"),
        make_candidate(candidate_id="cand:b1", persona_id="persona_1", relation="b"),
        make_candidate(candidate_id="cand:b2", persona_id="persona_2", relation="b"),
    ]
    first = call(candidates)
    second = call(candidates)
    assert ids(first) == expected
    assert ids(second) == expected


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


def test_missing_candidate_id_is_rejected(make_candidate):
    # 不是防御式编程：MappingCandidate.mapping_candidate_id默认就是""，只有
    # _dedup()才会填上。任何绕过dedup直接构造候选喂进来的调用方（Task 5的
    # 分组代码就在这个位置）都会命中空ID，而空ID在seen_ids里只会撞一次，
    # 之后所有候选都被当成"重复"，报出的是完全误导人的诊断。
    with pytest.raises(ValueError, match="缺少 mapping_candidate_id"):
        one_per_group([make_candidate(candidate_id="", relation="a")], group_key=lambda c: c.relation)


def test_empty_group_key_is_rejected(make_candidate):
    with pytest.raises(ValueError, match="非空字符串"):
        one_per_group([make_candidate(relation=None)], group_key=lambda c: c.relation)


def test_non_string_group_key_is_rejected(make_candidate):
    # 上一条只走了`not key`那一半（relation=None）。isinstance(key, str)这一半
    # 单独删掉全套仍绿，GroupKey声明的str契约就被悄悄放宽成"任何真值"——
    # 非字符串键能一路走到sorted()，只在键类型不可比时才炸，且炸在无关的位置。
    with pytest.raises(ValueError, match="非空字符串"):
        one_per_group([make_candidate(candidate_id="cand:a1")], group_key=lambda c: 1)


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


# 非对称、非恒等、非反转的置换，覆盖_second_round_pool()全部9个位置。
# 两处共用：任意排列不变性测试，以及入参list不被重排的测试——后者尤其
# 依赖"传进去的顺序本来就不是排好序的"，见下方说明。
_SCRAMBLED_ORDER = (6, 2, 8, 0, 5, 3, 1, 7, 4)

# 三个公开入口，供输入不可变的两组测试共用。它们内部路径不同
# （one_per_group/two_per_group会额外多调一次_group_candidates来算
# group_count），所以入参不可变必须逐个入口证明，不能只测一个。
_PUBLIC_CALLS = [
    lambda candidates: one_per_group(candidates, group_key=lambda c: c.relation),
    lambda candidates: two_per_group(candidates, group_key=lambda c: c.relation),
    lambda candidates: one_per_group_then_fill_to(
        candidates, group_key=lambda c: c.relation, target_total=5
    ),
]
_PUBLIC_CALL_IDS = ["one_per_group", "two_per_group", "one_per_group_then_fill_to"]


@pytest.mark.parametrize("call", _PUBLIC_CALLS, ids=_PUBLIC_CALL_IDS)
def test_caller_list_is_not_reordered_or_drained(make_candidate, call):
    # Addition A-1：防的是"抽样器就地pop/sort调用方传入的list"这类最容易犯、
    # 又最不容易被现有断言发现的缺陷——brief里的测试只看返回值selected，
    # 从不检查candidates这个入参列表本身有没有被打乱或掏空。用能触发第二轮的
    # 候选池：_first_round()和_fill_to_target()都会执行，如果实现是就地
    # remaining.pop(...)操作调用方传入的原始list（而不是_group_candidates
    # 内部另建的分组list），这里就会失败。
    # 入参必须打乱后再快照id()序列：_second_round_pool()本身就是按
    # mapping_candidate_id升序返回的，直接用它做入参，实现里就地
    # candidates.sort(key=...)是个不动点，什么都测不出来——而就地sort恰恰是
    # 确定性抽样器最可能误伤调用方list的写法（比按分组list多写一行还省事）。
    candidates = [_second_round_pool(make_candidate)[i] for i in _SCRAMBLED_ORDER]
    ids_before = [id(c) for c in candidates]
    call(candidates)
    assert [id(c) for c in candidates] == ids_before


def _snapshot_fields(candidates):
    # 必须深拷贝：getattr()对list字段（mapping_risk_flags/source_record_uids/
    # source_domains/source_fact_texts/segment_indices/source_annotation_scores/
    # source_occurrences）拿到的是同一个对象引用，浅快照下before里的list和
    # after里的list是同一个，就地append/clear之后两边一起变，
    # `before == after`永远成立——等于把这组测试整体废掉。
    # 这是本模块最该保护的属性（确定性抽样最容易出的不是排序错误，
    # 而是入参对象被偷偷改写），其中source_occurrences是PR1的内存内字段，
    # 必须原样活着传到Task 5的builder，被清空也不会有任何序列化产物暴露出来。
    return [
        {
            f.name: copy.deepcopy(getattr(candidate, f.name))
            for f in dataclasses.fields(candidate)
        }
        for candidate in candidates
    ]


@pytest.mark.parametrize("call", _PUBLIC_CALLS, ids=_PUBLIC_CALL_IDS)
def test_candidates_are_not_mutated(make_candidate, call):
    # Addition A-2：只证明"入参列表没被重排/掏空"（A-1）还不够——候选对象
    # 本身也可能被就地改写（比如误把_first_round()选出的candidate字段
    # 顺手改掉）。逐字段深快照覆盖三个公开入口，因为它们内部走的是不同路径
    # （one_per_group/two_per_group额外多了一次_group_candidates调用来算
    # group_count）。深拷贝的理由见_snapshot_fields()。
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
    scrambled_order = [candidates[i] for i in _SCRAMBLED_ORDER]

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
    # 出现"的记录，不是抽样应该看的信号。这里真正能抓到的泄漏形态是
    # segment_index被当成**主排序键**（比如_group_candidates()组内排序写成
    # key=(c.segment_index, c.mapping_candidate_id)），那样校准集会不知不觉
    # 依赖"事实恰好排在文档第几段"这种和语义质量无关的偶然属性。
    # 注意不是"误把它当tie-break"：现有排序键的首位是唯一的
    # mapping_candidate_id，排在它后面的任何决胜位都永远轮不到执行，
    # 行为上是惰性的，任何测试都不可能观测到——写成那样等于宣称了一份
    # 不存在的覆盖。两个候选池除了segment_index，其余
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

    # 钉绝对期望而不只是"两个池子结果一致"：一致只说明两边被同样地影响了，
    # 排序键同时依赖segment_index和别的东西时仍可能一起偏。
    expected = ["cand:a1", "cand:b1", "cand:a2", "cand:b2"]
    assert ids(two_per_group(pool_low, group_key=lambda c: c.relation)) == expected
    assert ids(two_per_group(pool_high, group_key=lambda c: c.relation)) == expected
