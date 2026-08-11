import ast
import dataclasses
import inspect
from dataclasses import replace

import pytest

from evaluation.characterbench.calibration import build_calibration_set as build_module
from evaluation.characterbench.calibration.build_calibration_set import (
    SELECTION_GROUP_ORDER,
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
    build_calibration_core,
)
from evaluation.characterbench.calibration.sampling import SamplingResult
from evaluation.characterbench.calibration.schema import (
    validate_mapping_candidate_binding,
)
from evaluation.characterbench.calibration.validation import validate_calibration_record
from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext,
    auto_mapped_audit_pool,
)
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence

from tests.evaluation.characterbench.calibration.candidate_identity_fixtures import (
    make_candidate_identity,
)


def identity(label, ordinal=1):
    """返回可直接展开进 `make_candidate` 的一对绑定字段。

    `#37` §7.3 的绑定层要求「ID 内嵌的 persona == 记录顶层 persona」。这里一次性产出
    两者，调用点不可能拼出两份不一致的 authority——用手写 fixture 去测绑定层，等于让
    测试自己制造被测缺陷。

    `label` 决定 persona 身份，`ordinal` 决定同 persona 内的词法序（固定 16 位，词法序
    == 数值序）。迁移时 label 取自原 fixture 的 persona_id，ordinal 取自原 ID 在同
    persona 内的词法排名——这样 persona 的**区分结构**与组内**选中顺序**都不变。
    """
    persona_id, candidate_id = make_candidate_identity(label, ordinal)
    return {"candidate_id": candidate_id, "persona_id": persona_id}


def cid(label, ordinal=1):
    """只要 ID 时用，仍由 `identity()` 同一套拼法产出。"""
    return identity(label, ordinal)["candidate_id"]


# 一条候选在 _dedup() 聚合之前的两个来源快照。两条的 record_uid 与
# mapping_confidence 都与候选自身的扁平字段不同（候选是 uid_001 + 0.6），
# mapping_status / context_dependent 也刻意与聚合后的代表值不一致——保守聚合
# 会把代表候选压到整组最差值，单来源快照必须保留聚合前的原样。
# 夹具里其余候选都用 make_candidate 的默认分支，也就是"从候选自己派生出的唯一
# 一条 occurrence"，于是「记录里的 occurrences」与「拿聚合后的候选重新派生一条」
# 在数值上完全相同，两种缺陷（聚合后重新快照、截断成一条）都无法与正确实现
# 区分。至少要有这一条多来源候选，两者才会当场对不上。
_PRE_AGGREGATION_OCCURRENCES = (
    SourceOccurrence(
        record_uid="uid_multi_a",
        source_domain="身份背景",
        annotation_score=2,
        semantic_support_review_pending=False,
        source_fact_text="他的妈妈是李红",
        segment_index=0,
        raw_fact_text="他的妈妈是李红",
        mapping_method="content_keyword_match",
        mapping_confidence=0.45,
        mapping_status="needs_review",
        context_dependent=True,
    ),
    SourceOccurrence(
        record_uid="uid_multi_b",
        source_domain="家庭背景",
        annotation_score=4,
        semantic_support_review_pending=False,
        source_fact_text="妈妈是李红",
        segment_index=1,
        raw_fact_text="妈妈是李红",
        mapping_method="content_keyword_match",
        mapping_confidence=0.85,
        mapping_status="auto_mapped",
        context_dependent=False,
    ),
)


def synthetic_context(make_candidate, reverse=False):
    candidates = [
        make_candidate(
            **identity("context"),
            mapping_risk_tier="MR0",
            mapping_risk_flags=["context_dependent"],
            context_dependent=True,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
            source_occurrences=list(_PRE_AGGREGATION_OCCURRENCES),
        ),
        make_candidate(
            **identity("collision", 2),
            mapping_risk_tier="MR0",
            mapping_risk_flags=["persona_resolution_pending"],
            persona_resolution_pending=True,
        ),
        # 同时带两个 MR0 flag 的候选。上游 mapping_risk_tier() 对这种候选会把两条
        # reason 拼起来返回，真实数据里这个形状是预期存在的。没有它，builder 里
        # batch2 core 的 `and not c.context_dependent` 这半个条件删掉之后两组依然
        # 不重叠、全套仍全绿——而紧邻那半个条件的生产注释写的正是"少了它，两组
        # 不得重叠当场违约"。它必须归 batch1（全部 context_dependent），不进
        # batch2 core。
        make_candidate(
            **identity("collision", 1),
            mapping_risk_tier="MR0",
            mapping_risk_flags=["persona_resolution_pending", "context_dependent"],
            persona_resolution_pending=True,
            context_dependent=True,
        ),
        make_candidate(
            **identity("mr1_a"),
            mapping_risk_tier="MR1",
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
        ),
        make_candidate(
            **identity("mr1_b"),
            mapping_risk_tier="MR1",
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="sibling",
            status="current",
            subject="乙",
            value=None,
        ),
        make_candidate(**identity("shared", 1), source_domain="domain_a", mapping_risk_tier="MR2", constraint_type_candidate="unknown", subtype_candidate=None, value=None),
        make_candidate(**identity("shared", 2), source_domain="domain_b", mapping_risk_tier="MR2", constraint_type_candidate="unknown", subtype_candidate=None, value=None),
        make_candidate(**identity("shared", 3), mapping_risk_tier="MR3", subtype_candidate="background"),
        make_candidate(**identity("shared", 4), mapping_risk_tier="MR3", subtype_candidate="background"),
        # 第三条 background 不会被选中（two_per_group 只要 4 条），它的作用是让
        # MR3 层的池子大小 5 与选中条数 4 不相等。其余六个组都恰好"池子多大就选
        # 多少"，把 population_count 写成抽样后的大小在它们身上一点差别都看不出，
        # 而 population_count 正是覆盖率的分母，PR3 会把它冻进 manifest 基线。
        make_candidate(**identity("shared", 5), mapping_risk_tier="MR3", subtype_candidate="background"),
        make_candidate(**identity("shared", 6), mapping_risk_tier="MR3", subtype_candidate="interest"),
        make_candidate(**identity("shared", 7), mapping_risk_tier="MR3", subtype_candidate="interest"),
    ]
    for index in range(1, 7):
        candidates.append(make_candidate(
            **identity(f"mr4_a_{index}"),
            source_domain="domain_a",
            mapping_risk_tier="MR4",
            constraint_type_candidate="value_boundary",
            subtype_candidate=None,
            value=None,
            topic="topic",
            preferred_position="position",
        ))
    for index in range(1, 5):
        candidates.append(make_candidate(
            **identity(f"mr4_b_{index}"),
            source_domain="domain_b",
            mapping_risk_tier="MR4",
            constraint_type_candidate="value_boundary",
            subtype_candidate=None,
            value=None,
            topic="topic",
            preferred_position="position",
        ))
    candidates.extend([
        make_candidate(
            **identity("auto_a"),
            mapping_risk_tier="MR5",
            mapping_status="auto_mapped",
            mapping_confidence=0.9,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
        ),
        make_candidate(
            **identity("auto_b"),
            mapping_risk_tier="MR5",
            mapping_status="auto_mapped",
            mapping_confidence=0.9,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="sibling",
            status="current",
            subject="乙",
            value=None,
        ),
        make_candidate(
            **identity("auto_mr0"),
            mapping_risk_tier="MR0",
            mapping_status="auto_mapped",
            mapping_confidence=0.9,
            mapping_risk_flags=["context_dependent"],
            context_dependent=True,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="friend",
            status="current",
            subject="丙",
            value=None,
        ),
    ])
    if reverse:
        candidates.reverse()
    grouped = {}
    for candidate in candidates:
        grouped.setdefault(candidate.persona_id, []).append(candidate)
    return MappingRunContext(grouped, candidates, {}, {"persona_collision"}, (), {})


def patch_context(monkeypatch, context):
    monkeypatch.setattr(
        "evaluation.characterbench.calibration.build_calibration_set.prepare_risk_calibrated_candidates",
        lambda records: context,
    )


def test_every_synthetic_candidate_satisfies_the_id_contract(make_candidate):
    """迁移后的夹具必须**真的**过两层校验（`#37` §7.3），不只是长得像。

    没有这一条，本文件的 ID 只是「看起来合法」：下一个人加一条 `cand:mr5:x` 不会有任何
    人发现，直到 PR3 assembly 在真实运行时炸掉。绑定层同时覆盖形状与「ID 内嵌 persona
    == 记录顶层 persona」——后者正是 `identity()` 一次产出两个字段所要保证的。
    """
    context = synthetic_context(make_candidate)
    assert context.all_candidates, "非空守卫：候选为空时下面的循环一次都不执行"
    for candidate in context.all_candidates:
        validate_mapping_candidate_binding(
            candidate.mapping_candidate_id, candidate.persona_id
        )


def test_build_creates_exactly_seven_groups_in_fixed_order(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert isinstance(build, CalibrationCoreBuild)
    assert tuple(group.name for group in build.selection_groups) == SELECTION_GROUP_ORDER


def test_mr0_is_fully_covered_once(make_candidate, monkeypatch):
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    build = build_calibration_core([])
    all_mr0 = {c.mapping_candidate_id for c in context.all_candidates if c.mapping_risk_tier == "MR0"}
    batch1 = set(build.group("batch1_context_dependent").candidate_ids)
    batch2_core = set(build.group("batch2_persona_resolution_pending").candidate_ids)
    assert batch1 | batch2_core == all_mr0
    assert not (batch1 & batch2_core)


# 七个组除 candidates 之外的全部元数据，逐个字面量写死。这些字段 PR3 会原样冻进
# manifest 基线，一旦冻错，事后改正看起来就像回归——所以必须在这里就钉住数值，
# 而不是从被测对象上读回来自比自。
# 两个全覆盖组的 None / False 同样要钉：diversity_key 与 semantic_group_count 对
# 全覆盖组是 None 而不是 0 或 ""，生产注释专门解释过这件事（"确实按某个键分了组、
# 但一个组都没有"的空 MR2 层用的才是 0，两者在 manifest 里必须分得开）。
_EXPECTED_GROUP_METADATA = {
    # 组名: (diversity_key, target_rule, population_count, semantic_group_count,
    #        second_round_used, selected_unique_persona_count)
    "batch1_context_dependent": (None, "all", 3, None, False, 3),
    "batch2_persona_resolution_pending": (None, "all_remaining_mr0", 1, None, False, 1),
    "batch2_mr1": ("relation", "one_per_group", 2, 2, False, 2),
    # MR2/MR3 两个组的候选共用同一个 persona_id，所以 unique persona 数刻意小于
    # selected_count：把 selected_unique_persona_count 写成 len(candidates) 只能
    # 在这两组身上露馅。
    "batch2_mr2": ("source_domain", "one_per_group", 2, 2, False, 1),
    "batch2_mr3": ("subtype_candidate", "two_per_group", 5, 2, True, 1),
    "batch2_mr4": ("source_domain", "one_per_group_then_fill_to(10)", 10, 2, True, 10),
    "auto_control": ("relation", "one_per_group", 2, 2, False, 2),
}


def test_selection_rules_and_mr4_budget(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert build.group("batch2_mr1").selected_count == 2
    assert build.group("batch2_mr2").selected_count == 2
    assert build.group("batch2_mr3").selected_count == 4
    assert build.group("batch2_mr3").second_round_used is True
    assert build.group("batch2_mr4").selected_count == 10
    assert build.group("batch2_mr4").second_round_used is True
    assert build.group("auto_control").selected_count == 2

    assert tuple(_EXPECTED_GROUP_METADATA) == SELECTION_GROUP_ORDER
    for group in build.selection_groups:
        actual = (
            group.diversity_key,
            group.target_rule,
            group.population_count,
            group.semantic_group_count,
            group.second_round_used,
            group.selected_unique_persona_count,
        )
        assert actual == _EXPECTED_GROUP_METADATA[group.name], group.name


def test_auto_control_excludes_mr0_auto_candidate(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert set(build.group("auto_control").candidate_ids) == {
        cid("auto_a"), cid("auto_b"),
    }


def test_groups_are_pairwise_disjoint(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    seen = set()
    for group in build.selection_groups:
        assert not (seen & set(group.candidate_ids))
        seen |= set(group.candidate_ids)
    # 非空守卫：所有组都空时上面每一轮都在拿空集求交，断言恒真而什么都没证明。
    assert seen


def test_records_are_pending_and_order_is_deterministic(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate, reverse=False))
    forward = build_calibration_core([])
    patch_context(monkeypatch, synthetic_context(make_candidate, reverse=True))
    backward = build_calibration_core([])
    # 非空守卫：all() 对空序列恒真，记录一条都没建时下面两条断言全都白过。
    assert forward.all_records
    assert all(r.annotation.decision.value == "pending" for r in forward.all_records)
    assert [r.mapping_candidate_id for r in forward.all_records] == [
        r.mapping_candidate_id for r in backward.all_records
    ]


def test_invariant_checker_rejects_cross_group_duplicate(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    # brief 原文取的是 selection_groups[:2]，也就是两个 MR0 组——那一对会先撞上
    # 更靠前的"两个 MR0 组不得重叠"分支，抛出的消息里没有"两两不重叠"，测试必然
    # 失败（brief 的实现跑不过 brief 自己的这条测试，已实测确认）。这里要钉的是
    # 通用的第 6 条分支，所以换成两个普通抽样组：前五条不变量全部通过，恰好撞上它。
    first, second = build.selection_groups[2:4]
    corrupted = replace(
        build,
        selection_groups=(
            *build.selection_groups[:2],
            first,
            replace(second, candidates=second.candidates + (first.candidates[0],)),
            *build.selection_groups[4:],
        ),
    )
    with pytest.raises(AssertionError, match="两两不重叠"):
        assert_calibration_core_invariants(corrupted)


def test_empty_optional_mr2_layer_produces_empty_group(make_candidate, monkeypatch):
    context = synthetic_context(make_candidate)
    context.all_candidates[:] = [c for c in context.all_candidates if c.mapping_risk_tier != "MR2"]
    context.grouped_candidates.clear()
    for candidate in context.all_candidates:
        context.grouped_candidates.setdefault(candidate.persona_id, []).append(candidate)
    patch_context(monkeypatch, context)
    group = build_calibration_core([]).group("batch2_mr2")
    assert (group.population_count, group.semantic_group_count, group.selected_count) == (0, 0, 0)


def test_mr4_population_below_explicit_budget_is_error(make_candidate, monkeypatch):
    context = synthetic_context(make_candidate)
    mr4_seen = 0
    kept = []
    for candidate in context.all_candidates:
        if candidate.mapping_risk_tier == "MR4":
            mr4_seen += 1
            if mr4_seen > 9:
                continue
        kept.append(candidate)
    context.all_candidates[:] = kept
    context.grouped_candidates.clear()
    for candidate in kept:
        context.grouped_candidates.setdefault(candidate.persona_id, []).append(candidate)
    patch_context(monkeypatch, context)
    with pytest.raises(ValueError, match="不能大于候选池"):
        build_calibration_core([])


def test_record_count_is_derived_from_input_not_from_a_fixed_constant(make_candidate, monkeypatch):
    # 早先这条测试是拿真实固定输入的条数做反向断言（assert 总数 != 那个数）。
    # 那等于仍然把真实数据的数字带进了 PR2——它属于 PR3 的固定输入验收，在本层
    # 不应该被赋予任何含义，"不等于它"也是一种含义。所以那个字面量在本 PR 的
    # 生产代码和测试里都不再出现。
    #
    # 改成结构断言：产出条数必须由输入现算出来，测试里不出现任何写死的条数。
    # 两条断言各管一件事——
    #   1) 两个全覆盖组之和必须等于输入里的 MR0 总数：这一条是从 context 算的，
    #      builder 里一旦出现任何写死的目标条数，立刻不成立。
    #   2) 总数与两批切分必须与七个组对得上：这一条钉的是 all_records / batch1 /
    #      batch2 三个视图之间的接线没有漏组或重复计数。
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    build = build_calibration_core([])

    mr0_population = sum(1 for c in context.all_candidates if c.mapping_risk_tier == "MR0")
    assert mr0_population > 0
    assert (
        build.group("batch1_context_dependent").selected_count
        + build.group("batch2_persona_resolution_pending").selected_count
    ) == mr0_population

    expected_total = sum(group.selected_count for group in build.selection_groups)
    assert len(build.all_records) == expected_total
    assert len(build.batch1_records) + len(build.batch2_records) == expected_total
    assert len(build.batch1_records) == build.group("batch1_context_dependent").selected_count


# ---------------------------------------------------------------------------
# 项目负责人在 brief 之外追加的要求（Addition A-G）。
# ---------------------------------------------------------------------------


def legit_build(make_candidate, monkeypatch):
    # Addition A 的共享底座：先拿一份完全合法的 build，再用 dataclasses.replace()
    # 只破坏目标那一条不变量。不复用 synthetic_context() 之外的夹具，是为了让
    # "唯一的差异就是这条被破坏的不变量"这件事在每个测试里都成立。
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


# ---- Addition A：不变量检查器的 9 条分支逐条钉住 ------------------------------
# 为什么值得为一个"生产代码结尾会自己调用"的函数再写 9 个测试：
# build_calibration_core() 末尾确实调用了 assert_calibration_core_invariants()，
# 所以 builder 判反谓词会被抓——那是不变量在保护生产代码。但不变量自身没有任何
# 测试保护：把其中 8 条 raise 整条删掉，全套依旧全绿。一层随时可能被静默删掉的
# 保护不算保护，因此每条分支都必须有一个"删掉它就变红"的直接测试。
# 分支是顺序执行的，所以每个 corrupted build 都要构造成"前面几条都通过、
# 恰好撞上目标那一条"，match 串也只取该分支独有的文字。


def test_invariant_rejects_selection_groups_out_of_frozen_order(make_candidate, monkeypatch):
    # 第 1 条。组顺序不是排版偏好：记录顺序、batch1/batch2 的切分、PR3 要冻的
    # manifest 基线全都从它派生，顺序一变产物就换了一份。
    build = legit_build(make_candidate, monkeypatch)
    corrupted = replace(build, selection_groups=tuple(reversed(build.selection_groups)))
    with pytest.raises(AssertionError, match="冻结合同"):
        assert_calibration_core_invariants(corrupted)


def test_invariant_rejects_batch1_missing_a_context_dependent_candidate(make_candidate, monkeypatch):
    # 第 2 条。batch1 是"全覆盖"而不是"抽样"，少一条就等于有一条代词指代不明的
    # 候选永远不会被人看到，却仍会随规则产物发布。
    build = legit_build(make_candidate, monkeypatch)
    batch1 = build.group("batch1_context_dependent")
    corrupted = replace(build, selection_groups=(
        replace(batch1, candidates=batch1.candidates[:1]),
        *build.selection_groups[1:],
    ))
    with pytest.raises(AssertionError, match="batch1 必须等于全部 context_dependent"):
        assert_calibration_core_invariants(corrupted)


def test_invariant_rejects_incomplete_mr0_coverage(make_candidate, monkeypatch):
    # 第 3 条。把 batch2 core 清空：batch1 仍等于全部 context_dependent（第 2 条
    # 通过），但两组的并集不再覆盖全部 MR0，于是恰好撞上这一条。
    build = legit_build(make_candidate, monkeypatch)
    core = build.group("batch2_persona_resolution_pending")
    corrupted = replace(build, selection_groups=(
        build.selection_groups[0],
        replace(core, candidates=()),
        *build.selection_groups[2:],
    ))
    with pytest.raises(AssertionError, match="两个 MR0 组必须覆盖全部 MR0"):
        assert_calibration_core_invariants(corrupted)


def test_invariant_rejects_overlapping_mr0_groups(make_candidate, monkeypatch):
    # 第 4 条。把 batch1 的一条候选**追加**进 batch2 core（而不是搬过去）：
    # 并集依然等于全部 MR0（第 3 条通过），但两组开始重叠——这正是"同一条候选
    # 被排两次人工工时"的形态。
    build = legit_build(make_candidate, monkeypatch)
    batch1 = build.group("batch1_context_dependent")
    core = build.group("batch2_persona_resolution_pending")
    corrupted = replace(build, selection_groups=(
        batch1,
        replace(core, candidates=core.candidates + (batch1.candidates[0],)),
        *build.selection_groups[2:],
    ))
    with pytest.raises(AssertionError, match="两个 MR0 组不得重叠"):
        assert_calibration_core_invariants(corrupted)


def test_invariant_rejects_batch2_core_diverging_from_pending_minus_context(make_candidate, monkeypatch):
    # 第 5 条。这一条在"当前上游口径"下无法只靠改分组触发：第 2/3/4 条一旦全部
    # 通过，就已经推出 batch2_core == all_mr0 - context_ids，而现在
    # persona_resolution_pending 恒蕴含 MR0，于是它必然等于 pending - context。
    # 也就是说这条不变量真正防的是**上游口径漂移**：哪天定级规则变成
    # "pending 不再一定落 MR0"，前四条会全部通过而这一条会立刻报警。
    # 因此这里破坏的是 context 而不是分组——造一条 pending 但不属于 MR0 的候选，
    # 模拟那次漂移。注意必须新建 MappingRunContext，不能就地改原 context：
    # 上游 docstring 写明 grouped_candidates 与 all_candidates 存的是同一批对象。
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    build = build_calibration_core([])
    drifted = make_candidate(
        **identity("drift"),
        mapping_risk_tier="MR1",
        persona_resolution_pending=True,
    )
    corrupted = replace(build, context=MappingRunContext(
        dict(context.grouped_candidates),
        [*context.all_candidates, drifted],
        {},
        set(),
        (),
        {},
    ))
    with pytest.raises(AssertionError, match="Batch 2 core 必须等于 pending - context"):
        assert_calibration_core_invariants(corrupted)


# 第 6 条（全部 selection group 两两不重叠）由 brief 自带的
# test_invariant_checker_rejects_cross_group_duplicate 钉住，不重复写。


def test_invariant_rejects_auto_control_candidate_outside_audit_pool(make_candidate, monkeypatch):
    # 第 7 条。塞一条 context 里根本不存在的候选进 auto_control：它不与任何组
    # 重叠（第 6 条通过），但不在 audit pool 里——这正是"auto pool 不是从
    # auto_mapped_audit_pool() 推导出来的"会留下的痕迹。
    build = legit_build(make_candidate, monkeypatch)
    outsider = make_candidate(
        **identity("outsider"),
        mapping_risk_tier="MR3",
    )
    auto_control = build.group("auto_control")
    corrupted = replace(build, selection_groups=(
        *build.selection_groups[:-1],
        replace(auto_control, candidates=auto_control.candidates + (outsider,)),
    ))
    with pytest.raises(AssertionError, match="auto_control 必须来自完整 audit pool"):
        assert_calibration_core_invariants(corrupted)


def test_invariant_rejects_auto_control_population_smaller_than_the_audit_pool(
    make_candidate, monkeypatch
):
    # 第 7 条的后半段。上面那条子集式只拒绝"多选了池子外的候选"，选少了、
    # 甚至一条都不选它都放行（空集是任何集合的子集）——而 auto pool 推导错的
    # 实际形态几乎全是子集：把已经按等级预筛过的列表喂给审计 helper，池子就
    # 少了一截，选出来的仍然是合法子集。这里只把 population_count 减 1，
    # 分组成员一个字没动，撞的正是那条基数检查。
    build = legit_build(make_candidate, monkeypatch)
    auto_control = build.group("auto_control")
    corrupted = replace(build, selection_groups=(
        *build.selection_groups[:-1],
        replace(auto_control, population_count=auto_control.population_count - 1),
    ))
    with pytest.raises(AssertionError, match="auto_control 的候选池必须等于完整 audit pool"):
        assert_calibration_core_invariants(corrupted)


def test_invariant_rejects_record_order_diverging_from_group_order(make_candidate, monkeypatch):
    # 第 8 条。只翻转 batch2 记录顺序，分组一个字没动：前七条全部通过，撞的正是
    # "记录顺序必须与 selection group 顺序一致"。标注人按批次文件顺序作业，
    # 顺序漂移会让 PR3 的字节级基线每次重跑都不同。
    build = legit_build(make_candidate, monkeypatch)
    corrupted = replace(build, batch2_records=tuple(reversed(build.batch2_records)))
    with pytest.raises(AssertionError, match="记录顺序必须与 selection group 顺序一致"):
        assert_calibration_core_invariants(corrupted)


def test_invariant_rejects_duplicate_candidate_ids_inside_one_group(make_candidate, monkeypatch):
    # 第 9 条。第 6 条只比较**组间**交集，组内重复它看不见；这里把 batch1 的第一条
    # 候选和它对应的记录同时再追加一份，于是集合视角下一切正常（第 2/6 条通过）、
    # 记录与分组仍逐位对齐（第 8 条通过），只剩这一条能抓到。
    build = legit_build(make_candidate, monkeypatch)
    batch1 = build.group("batch1_context_dependent")
    corrupted = replace(
        build,
        selection_groups=(
            replace(batch1, candidates=batch1.candidates + (batch1.candidates[0],)),
            *build.selection_groups[1:],
        ),
        batch1_records=build.batch1_records + (build.batch1_records[0],),
    )
    with pytest.raises(AssertionError, match="校准记录 candidate ID 不得重复"):
        assert_calibration_core_invariants(corrupted)


def test_builder_self_checks_the_build_it_returns(make_candidate, monkeypatch):
    # 上面那一整组分支测试全都直接调 assert_calibration_core_invariants()，
    # 没有一条能证明 build_calibration_core() 真的会调用它。把 builder 结尾那行
    # 自检删掉，全套依旧全绿——这正是 Addition A 对每条分支说的"能被静默删掉的
    # 保护不算保护"，只是高了一层，而且一次绕过全部十条。
    # 用 spy 而不是"构造非法输入看它抛错"：分组规则写错时产出的仍是一份结构
    # 完好的校准集，只有 builder 主动自检才拦得住，这里要钉的就是"它确实自检了"
    # 这件事本身。
    patch_context(monkeypatch, synthetic_context(make_candidate))
    checked = []
    monkeypatch.setattr(
        build_module, "assert_calibration_core_invariants", checked.append
    )
    build = build_calibration_core([])
    # 恰好一次，且检查的必须是最终返回的那份 build——检查一份中间结果再返回
    # 另一份，等于没检查。
    assert len(checked) == 1
    assert checked[0] is build


def test_group_lookup_rejects_duplicate_group_names(make_candidate, monkeypatch):
    # group() 里那条"重名或不存在就报错"的守卫在公开路径上不可达：第 1 条不变量
    # 已经强制七个组名逐字等于 SELECTION_GROUP_ORDER。但 group() 是 PR3 消费方的
    # 公开入口，那边会拿手工拼的 CalibrationCoreBuild 来查组，没有任何不变量先跑
    # 过。沿用 Task 4 对 _fill_to_target 那条不可达守卫的裁决：保留守卫，直接调用
    # 私有路径钉住它。退化成"取第一个匹配"时，重名分组里的另一份从此不受任何
    # 检查，而调用方完全看不出来。
    build = legit_build(make_candidate, monkeypatch)
    first = build.selection_groups[0]
    duplicated = replace(build, selection_groups=(*build.selection_groups, first))
    with pytest.raises(KeyError, match="不唯一或不存在"):
        duplicated.group(first.name)
    with pytest.raises(KeyError, match="不唯一或不存在"):
        build.group("no_such_group")


# ---- Addition B：source_occurrences 未在建记录时丢失 --------------------------


def test_records_keep_the_source_occurrences_of_their_candidate(make_candidate, monkeypatch):
    # source_occurrences 是 PR1 定的内存专属字段，to_dict() 刻意不含它，所以
    # builder 一旦丢掉，任何序列化产物都看不出来，而下游 evidence 校验会失去
    # 唯一的回指目标。
    # ⚠ 绝不能写成 record_candidate == original_candidate 这类整对象比较：
    # MappingCandidate.source_occurrences 声明为 compare=False + repr=False
    # （layer1_mapper.py），整对象 == 完全看不见这个字段，清空它断言照样全绿，
    # 失败输出里也不会显示它。必须显式把字段取出来比。
    # 选"比 SourceOccurrence 对象本身"而不是"比 occurrence_id() 序列"：
    # occurrence_id 只由 5 个来源身份字段派生，比它只能证明来源身份没串，
    # 证明不了 mapping_confidence/context_dependent 这些聚合前快照没被改写；
    # SourceOccurrence 是未关闭任何字段比较的 frozen dataclass，== 覆盖全部 11 个。
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    build = build_calibration_core([])
    originals = {c.mapping_candidate_id: c for c in context.all_candidates}
    assert build.all_records
    for record in build.all_records:
        original = originals[record.mapping_candidate_id]
        assert record.source_occurrences == tuple(
            sorted(original.source_occurrences, key=lambda o: o.sort_key())
        )
    # 夹具守卫，也是这条测试能不能成立的前提。原先这里写的是
    # `assert record.source_occurrences`，那一条永远不可能失败——
    # CalibrationRecord.__post_init__ 对空 occurrences 直接抛 ValueError，
    # 记录根本构造不出来。真正需要守的是另一件事：夹具里必须存在一条带多个
    # occurrence 的候选（见 _PRE_AGGREGATION_OCCURRENCES）。如果全部候选都只带
    # 一条"从自己派生"的快照，那么"聚合之后拿候选重新派生一条"和"截断成第一条"
    # 都会产出与正确实现完全相同的值，上面的逐条比较就退化成恒真。
    assert any(len(record.source_occurrences) > 1 for record in build.all_records)


# ---- Addition C：逐条记录核对 batch / sampling_reason / ID / 人工字段 ---------

# 组名到 batch 的冻结映射。刻意在测试里另写一份而不是读 group.batch：记录的
# batch 是从组的 batch 派生的，只断言 record.batch == group.batch 时，把某个
# batch2 组的标签整个改成 "batch1" 两边会一起变，等于没断言。
_EXPECTED_GROUP_BATCH = {
    "batch1_context_dependent": "batch1",
    "batch2_persona_resolution_pending": "batch2",
    "batch2_mr1": "batch2",
    "batch2_mr2": "batch2",
    "batch2_mr3": "batch2",
    "batch2_mr4": "batch2",
    "auto_control": "batch2",
}

# 七条抽样理由的字面量，同样另抄一份而不是从生产模块 import _SAMPLING_REASONS。
# 理由不是内部实现细节：按生产注释，它是"标注人只看单条记录时判断这条为什么在
# 这批里"的唯一依据，而且 PR3 会把它冻进 manifest 基线。从生产 dict 读回来比，
# 钉住的只是"记录的理由确实来自这个 dict"这条接线；把两条理由对调、把
# fill_to(10) 写成 fill_to(20)、把 batch1 标成另一个 flag 名，两边一起变，
# 断言全绿而标注人拿到的是一句错话。
_EXPECTED_SAMPLING_REASON = {
    "batch1_context_dependent": "context_dependent 全覆盖",
    "batch2_persona_resolution_pending": "persona_resolution_pending 剩余全覆盖",
    "batch2_mr1": "MR1 relation one_per_group",
    "batch2_mr2": "MR2 source_domain one_per_group",
    "batch2_mr3": "MR3 subtype_candidate two_per_group",
    "batch2_mr4": "MR4 source_domain one_per_group_then_fill_to(10)",
    "auto_control": "auto_mapped relation one_per_group",
}


def test_every_record_matches_its_group_position_and_metadata(make_candidate, monkeypatch):
    build = legit_build(make_candidate, monkeypatch)
    assert build.all_records
    cursor = iter(build.all_records)
    for group in build.selection_groups:
        assert group.batch == _EXPECTED_GROUP_BATCH[group.name]
        # 非空守卫：某个组被清空时它那一轮的逐条断言一条都不会执行。
        assert group.candidate_ids
        for expected_id in group.candidate_ids:
            record = next(cursor)
            assert record.mapping_candidate_id == expected_id
            assert record.batch == group.batch
            assert record.sampling_reason == _EXPECTED_SAMPLING_REASON[group.name]
            annotation = record.annotation
            assert annotation.decision.value == "pending"
            # 人工字段按 dataclasses.fields() 枚举而不是逐个写死：将来往
            # HumanAnnotation 加字段时，新字段会自动落进这条断言，不会出现
            # "冻结模板里多了一个没人检查是不是 null 的键"。
            assert all(
                getattr(annotation, field.name) is None
                for field in dataclasses.fields(annotation)
                if field.name != "decision"
            )
    assert next(cursor, None) is None
    # 守的是上面那张对照表自己：dict 只保证键互不相同，七条理由**文本**互不相同
    # 没有任何语法层面的保证。一旦表里两条理由被写成同一句，上面的逐条断言就
    # 分不出"每组一句"和"全体一句"，而后者正是 _records_for_group() 把
    # sampling_reason 换成固定字符串的形态。
    assert tuple(_EXPECTED_SAMPLING_REASON) == SELECTION_GROUP_ORDER
    assert len(set(_EXPECTED_SAMPLING_REASON.values())) == len(SELECTION_GROUP_ORDER)


def test_batch1_and_batch2_record_streams_carry_their_own_batch_label(make_candidate, monkeypatch):
    # 与上一条互补：上一条按组核对标签，这一条按记录流核对。batch1_records 与
    # batch2_records 是 PR3 要分别落盘的两个批次，混进一条标签不符的记录会让
    # "文件名说的批次"和"记录里写的批次"对不上。
    build = legit_build(make_candidate, monkeypatch)
    assert build.batch1_records
    assert build.batch2_records
    assert all(record.batch == "batch1" for record in build.batch1_records)
    assert all(record.batch == "batch2" for record in build.batch2_records)


def test_every_built_record_passes_the_validator(make_candidate, monkeypatch):
    # schema → validation → sampling → build 这条链原本断成两半：
    # validate_calibration_record() 没有任何生产消费方，也从没有测试把 builder
    # 真正产出的记录喂进去过。校验器验的是"人工标注做完之后这条记录合不合法"，
    # 而 builder 产出的是这条链的起点——起点就不合法的话，标注人拿到的模板本身
    # 是坏的，而这件事要到标注做完、PR3 回读时才会暴露。
    build = legit_build(make_candidate, monkeypatch)
    # 非空守卫：records 为空时下面的 all() 恒真，什么都没验证。
    assert build.all_records
    assert all(validate_calibration_record(record) == [] for record in build.all_records)


def test_two_unique_persona_count_implementations_agree(make_candidate, monkeypatch):
    # selected_unique_persona_count 有两份实现：SamplingResult 从 selected 算，
    # SelectionGroup 从 candidates 算，来源不同、写法各自独立，而 SamplingResult
    # 那一份在生产代码里没有任何消费方。两份都要留着（全覆盖组根本没有
    # SamplingResult），但它们必须始终给出同一个数——PR3 会把这个数冻进 manifest，
    # 两份实现漂移就意味着同一个字段有两个都"看起来对"的候选值。
    build = legit_build(make_candidate, monkeypatch)
    checked = 0
    for group in build.selection_groups:
        if group.semantic_group_count is None:
            # 全覆盖组不经过抽样器，没有对应的 SamplingResult 可比。
            continue
        mirror = SamplingResult(
            group.candidates, group.semantic_group_count, group.second_round_used
        )
        assert mirror.selected_unique_persona_count == group.selected_unique_persona_count, group.name
        checked += 1
    # 非空守卫，外加一条更强的：至少有一个组的 unique persona 数**小于**选中条数。
    # 七组里若全都恰好相等，把任何一份实现写成 len(selected) 都和正确实现无法区分。
    assert checked == 5
    assert any(
        group.selected_unique_persona_count < group.selected_count
        for group in build.selection_groups
        if group.semantic_group_count is not None
    )


# ---- Addition D：调用链的动态与静态双重钉子 ----------------------------------


def test_prepare_is_called_exactly_once_with_the_caller_records(make_candidate, monkeypatch):
    # 只调一次不是性能考量：prepare_risk_calibrated_candidates() 每次调用都会
    # 产出**一批全新的候选对象**，第二次调用得到的候选与第一次不是同一批，
    # 混用会让分组视图和记录指向两套对象，而所有基于 ID 的断言都发现不了。
    context = synthetic_context(make_candidate)
    seen_records = []

    def spy(records):
        seen_records.append(records)
        return context

    monkeypatch.setattr(
        "evaluation.characterbench.calibration.build_calibration_set."
        "prepare_risk_calibrated_candidates",
        spy,
    )
    caller_records = [{"processing_metadata": {"record_uid": "uid_spy"}}]
    build_calibration_core(caller_records)
    assert len(seen_records) == 1
    assert seen_records[0] is caller_records


def test_builder_source_never_reads_the_upstream_audit_sampling_flag():
    # 源码级检查，因为行为测试在这里天然无效：上游
    # prepare_risk_calibrated_candidates() 的 docstring 写明，直接调用它拿到的
    # 候选身上那个审计抽样标记恒为 False——builder 一旦拿它筛审计样本，会静默
    # 得到空集，不抛错、不缺字段，任何断言都不会红。
    # 断言查的是原始源码文本，所以生产模块连注释里都不出现这个字段名，这是刻意的。
    assert "audit_sample_selected" not in inspect.getsource(build_module)


def _calls_in(function):
    # 走 AST 而不是子串匹配。子串匹配在这里实测会被自己的注释满足：builder 里
    # 那行 `# ...写在 _auto_control_pool() 里` 就包含 "_auto_control_pool("，
    # 于是把 auto_pool 整个改成按等级筛的列表推导，子串检查照样通过（已实测）。
    tree = ast.parse(inspect.getsource(function))
    return {
        node.func.id for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }


def test_auto_pool_is_derived_from_the_audit_pool_helper_not_from_a_risk_tier():
    # 上游 auto_mapped_audit_pool() 的 docstring 写明它刻意与风险等级正交——
    # auto_mapped 且 persona_resolution_pending 的候选会落进 MR0，但它依然必须进
    # 审计池。按最低风险等级反推审计池，在 builder 的合成夹具上恰好选出同样的
    # 两条候选，行为完全一致（结构性原因见 _auto_control_pool 的注释），所以
    # 这一层源码级检查是唯一的防线。
    # 检查 helper 的函数体而不是整个模块：整模块检查形同虚设——
    # "auto_mapped_audit_pool" 这个名字被不变量检查器自己那一处调用满足了，
    # builder 里改成按等级筛也照样通过，静态检查从不校验调用位置。
    assert "auto_mapped_audit_pool" in _calls_in(build_module._auto_control_pool)

    # 再钉调用位置与实参：helper 写对了但 builder 绕开它另写一份，或者喂给它的
    # 不是完整候选列表而是某个已经按等级预筛过的池子，上一条都抓不到。第二种
    # 尤其隐蔽——审计范围静默缩水，选出来的仍然是合法子集，行为断言全部通过。
    assignments = [
        node for node in ast.walk(ast.parse(inspect.getsource(build_calibration_core)))
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "auto_pool" for t in node.targets)
    ]
    assert len(assignments) == 1
    derivation = assignments[0].value
    assert isinstance(derivation, ast.Call)
    assert isinstance(derivation.func, ast.Name)
    assert derivation.func.id == "_auto_control_pool"
    # 第一个实参必须是那个"全部候选"的局部名，不能是任何列表推导或分层池子。
    assert isinstance(derivation.args[0], ast.Name)
    assert derivation.args[0].id == "candidates"

    # 等级字面量的禁令留在**整模块**范围，不跟着上面收窄：按等级筛的写法既可能
    # 写进 helper，也可能写在 builder 里，只查一处等于把另一处放行。
    source = inspect.getsource(build_module)
    assert '"MR5"' not in source and "'MR5'" not in source


def test_auto_control_pool_keeps_auto_mapped_off_tier_candidates(make_candidate):
    # 直接单测这个 helper，而不是靠 builder 的合成夹具：按当前上游定级口径
    # auto_mapped 必然落在最低风险等级（除非命中 MR0），因此"审计池 - MR0"与
    # "最低风险等级集合"在任何自洽输入上都恒等，改按等级筛在 builder 层面
    # 测不出任何差别。能把两种写法分开的只有下面这条 off-tier 候选，而它一旦
    # 进 builder 的夹具就会同时落进自己的等级组和 auto_control，撞上第 6 条
    # 不变量。
    # 刻意测一个当前上游产不出来的形状，和第 5 条不变量的理由一致：那一条防的
    # 也是上游口径漂移。哪天定级规则改成"高置信度自动映射不再一定落最低等级"，
    # 按等级筛的写法会静默把这类候选漏出审计门禁，而这条测试会立刻报警。
    off_tier = make_candidate(
        **identity("probe_off_tier"),
        mapping_risk_tier="MR3",
        mapping_status="auto_mapped",
    )
    lowest_tier = make_candidate(
        **identity("probe_lowest_tier"),
        mapping_risk_tier="MR5",
        mapping_status="auto_mapped",
    )
    blocking = make_candidate(
        **identity("probe_blocking"),
        mapping_risk_tier="MR0",
        mapping_status="auto_mapped",
        persona_resolution_pending=True,
    )
    manual = make_candidate(
        **identity("probe_manual"),
        mapping_risk_tier="MR3",
        mapping_status="needs_review",
    )

    pool = build_module._auto_control_pool(
        [off_tier, lowest_tier, blocking, manual], {blocking.mapping_candidate_id}
    )

    # off_tier 必须留下（审计范围按 mapping_status 定，不按等级），blocking 必须
    # 被排除（已被两个全覆盖组拿走），manual 从来就不在审计池里。
    assert [c.mapping_candidate_id for c in pool] == [
        cid("probe_off_tier"), cid("probe_lowest_tier"),
    ]


# ---- Addition E：auto_control 的子集关系（合同形式，而非字面量集合） ----------


def test_auto_control_is_within_audit_pool_minus_all_mr0(make_candidate, monkeypatch):
    # brief 的 test_auto_control_excludes_mr0_auto_candidate 断言的是写死的
    # 字面量集合，夹具一改就失效；真正的合同是这条关系式。audit_pool_ids 由测试
    # 自己调 auto_mapped_audit_pool() 得到，不从 build 里读——从 build 里读等于
    # 拿被测对象证明自己。
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    build = build_calibration_core([])
    audit_pool_ids = {
        c.mapping_candidate_id for c in auto_mapped_audit_pool(context.all_candidates)
    }
    all_mr0_ids = {
        c.mapping_candidate_id for c in context.all_candidates
        if c.mapping_risk_tier == "MR0"
    }
    auto_control_ids = set(build.group("auto_control").candidate_ids)
    assert auto_control_ids <= audit_pool_ids - all_mr0_ids
    # 子集关系在空集上恒真，所以必须同时证明两边都不是平凡的：auto_control 真的
    # 选到了候选，且 audit pool 里真的存在一条被 MR0 差集剔掉的 auto_mapped 候选。
    assert auto_control_ids
    assert audit_pool_ids & all_mr0_ids


# ---- Addition F：builder 对调用方的 context 只读 ------------------------------


def test_builder_does_not_mutate_the_caller_context(make_candidate, monkeypatch, snapshot_fields):
    # MappingRunContext 的 docstring 明确写着 grouped_candidates 与 all_candidates
    # 存的是**同一批对象不是拷贝**，run() 会原地标记、原地排序，因此"一个 context
    # 只应该喂给一个消费方"。builder 必须严格只读，否则同一个 context 再喂给
    # run() 时，run() 拿到的已经不是它以为的那份状态。
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    ids_before = [id(c) for c in context.all_candidates]
    fields_before = snapshot_fields(context.all_candidates)
    grouped_before = {pid: len(cs) for pid, cs in context.grouped_candidates.items()}

    build_calibration_core([])

    # id() 序列而不是集合：重排和增删都要抓，只比集合会放过就地 sort()。
    assert [id(c) for c in context.all_candidates] == ids_before
    assert snapshot_fields(context.all_candidates) == fields_before
    assert {pid: len(cs) for pid, cs in context.grouped_candidates.items()} == grouped_before


# ---- Addition G：无写盘边界 ---------------------------------------------------
#
# 这里原本有一份只查 build_calibration_set 一个模块的接口级门禁，已整体搬到
# tests/evaluation/characterbench/calibration/test_calibration_boundary.py。
# 搬走而不是两处并存：门禁只有"没有例外"才有价值，两份同名检查必然各自漂移，
# 而漏掉的那个模块正好就是能写盘的那个——实测旧版只覆盖五个模块里的一个，
# 另外四个随便加一行 Path(p).write_text() 全套仍然全绿。
