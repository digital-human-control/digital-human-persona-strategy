import ast
import copy
import dataclasses
import inspect
from dataclasses import replace

import pytest

from evaluation.characterbench.calibration import build_calibration_set as build_module
from evaluation.characterbench.calibration.build_calibration_set import (
    _SAMPLING_REASONS,
    SELECTION_GROUP_ORDER,
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
    build_calibration_core,
)
from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext,
    auto_mapped_audit_pool,
)


def synthetic_context(make_candidate, reverse=False):
    candidates = [
        make_candidate(
            candidate_id="cand:mr0:context",
            persona_id="persona_context",
            mapping_risk_tier="MR0",
            mapping_risk_flags=["context_dependent"],
            context_dependent=True,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
        ),
        make_candidate(
            candidate_id="cand:mr0:persona",
            persona_id="persona_collision",
            mapping_risk_tier="MR0",
            mapping_risk_flags=["persona_resolution_pending"],
            persona_resolution_pending=True,
        ),
        make_candidate(
            candidate_id="cand:mr1:parent",
            persona_id="persona_mr1_a",
            mapping_risk_tier="MR1",
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
        ),
        make_candidate(
            candidate_id="cand:mr1:sibling",
            persona_id="persona_mr1_b",
            mapping_risk_tier="MR1",
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="sibling",
            status="current",
            subject="乙",
            value=None,
        ),
        make_candidate(candidate_id="cand:mr2:a", source_domain="domain_a", mapping_risk_tier="MR2", constraint_type_candidate="unknown", subtype_candidate=None, value=None),
        make_candidate(candidate_id="cand:mr2:b", source_domain="domain_b", mapping_risk_tier="MR2", constraint_type_candidate="unknown", subtype_candidate=None, value=None),
        make_candidate(candidate_id="cand:mr3:bg1", mapping_risk_tier="MR3", subtype_candidate="background"),
        make_candidate(candidate_id="cand:mr3:bg2", mapping_risk_tier="MR3", subtype_candidate="background"),
        make_candidate(candidate_id="cand:mr3:int1", mapping_risk_tier="MR3", subtype_candidate="interest"),
        make_candidate(candidate_id="cand:mr3:int2", mapping_risk_tier="MR3", subtype_candidate="interest"),
    ]
    for index in range(1, 7):
        candidates.append(make_candidate(
            candidate_id=f"cand:mr4:a{index}",
            persona_id=f"persona_mr4_a_{index}",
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
            candidate_id=f"cand:mr4:b{index}",
            persona_id=f"persona_mr4_b_{index}",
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
            candidate_id="cand:auto:parent",
            persona_id="persona_auto_a",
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
            candidate_id="cand:auto:sibling",
            persona_id="persona_auto_b",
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
            candidate_id="cand:auto:mr0",
            persona_id="persona_auto_mr0",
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
    return MappingRunContext(grouped, candidates, {}, {"persona_collision"})


def patch_context(monkeypatch, context):
    monkeypatch.setattr(
        "evaluation.characterbench.calibration.build_calibration_set.prepare_risk_calibrated_candidates",
        lambda records: context,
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


def test_auto_control_excludes_mr0_auto_candidate(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert set(build.group("auto_control").candidate_ids) == {
        "cand:auto:parent", "cand:auto:sibling"
    }


def test_groups_are_pairwise_disjoint(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    seen = set()
    for group in build.selection_groups:
        assert not (seen & set(group.candidate_ids))
        seen |= set(group.candidate_ids)


def test_records_are_pending_and_order_is_deterministic(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate, reverse=False))
    forward = build_calibration_core([])
    patch_context(monkeypatch, synthetic_context(make_candidate, reverse=True))
    backward = build_calibration_core([])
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


def test_production_builder_does_not_require_real_fixed_counts(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert len(build.all_records) != 149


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
        candidate_id="cand:drift:pending_not_mr0",
        persona_id="persona_drift",
        mapping_risk_tier="MR1",
        persona_resolution_pending=True,
    )
    corrupted = replace(build, context=MappingRunContext(
        dict(context.grouped_candidates),
        [*context.all_candidates, drifted],
        {},
        set(),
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
        candidate_id="cand:outside:audit_pool",
        persona_id="persona_outsider",
        mapping_risk_tier="MR3",
    )
    auto_control = build.group("auto_control")
    corrupted = replace(build, selection_groups=(
        *build.selection_groups[:-1],
        replace(auto_control, candidates=auto_control.candidates + (outsider,)),
    ))
    with pytest.raises(AssertionError, match="auto_control 必须来自完整 audit pool"):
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
    for record in build.all_records:
        original = originals[record.mapping_candidate_id]
        assert record.source_occurrences
        assert record.source_occurrences == tuple(
            sorted(original.source_occurrences, key=lambda o: o.sort_key())
        )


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


def test_every_record_matches_its_group_position_and_metadata(make_candidate, monkeypatch):
    build = legit_build(make_candidate, monkeypatch)
    cursor = iter(build.all_records)
    for group in build.selection_groups:
        assert group.batch == _EXPECTED_GROUP_BATCH[group.name]
        for expected_id in group.candidate_ids:
            record = next(cursor)
            assert record.mapping_candidate_id == expected_id
            assert record.batch == group.batch
            assert record.sampling_reason == _SAMPLING_REASONS[group.name]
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
    # 七条抽样理由必须互不相同：否则把 _records_for_group() 里的
    # sampling_reason 换成一个固定字符串，上面的逐条断言也可能整体一致。
    reasons = [_SAMPLING_REASONS[group.name] for group in build.selection_groups]
    assert len(set(reasons)) == len(SELECTION_GROUP_ORDER)


def test_batch1_and_batch2_record_streams_carry_their_own_batch_label(make_candidate, monkeypatch):
    # 与上一条互补：上一条按组核对标签，这一条按记录流核对。batch1_records 与
    # batch2_records 是 PR3 要分别落盘的两个批次，混进一条标签不符的记录会让
    # "文件名说的批次"和"记录里写的批次"对不上。
    build = legit_build(make_candidate, monkeypatch)
    assert build.batch1_records
    assert build.batch2_records
    assert all(record.batch == "batch1" for record in build.batch1_records)
    assert all(record.batch == "batch2" for record in build.batch2_records)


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


def test_auto_pool_is_derived_from_the_audit_pool_helper_not_from_a_risk_tier():
    # 同样只能靠源码级检查：上游 auto_mapped_audit_pool() 的 docstring 写明它
    # 刻意与风险等级正交——auto_mapped 且 persona_resolution_pending 的候选会落进
    # MR0，但它依然必须进审计池。用最低风险等级字面量反推审计池，在本夹具里
    # 恰好选出同样的两条候选，行为完全一致；只有在真实数据里那类候选出现时才会
    # 悄悄漏出门禁，那时已经太晚。
    source = inspect.getsource(build_module)
    assert "auto_mapped_audit_pool(" in source
    assert '"MR5"' not in source and "'MR5'" not in source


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


def _snapshot_fields(candidates):
    # 必须深拷贝，理由与 test_sampling.py 的同名 helper 一致：getattr() 对
    # list 字段拿到的是同一个对象引用，浅快照下 before 里的 list 和 after 里的
    # list 是同一个，就地 append/clear 之后两边一起变，before == after 恒成立。
    return [
        {
            field.name: copy.deepcopy(getattr(candidate, field.name))
            for field in dataclasses.fields(candidate)
        }
        for candidate in candidates
    ]


def test_builder_does_not_mutate_the_caller_context(make_candidate, monkeypatch):
    # MappingRunContext 的 docstring 明确写着 grouped_candidates 与 all_candidates
    # 存的是**同一批对象不是拷贝**，run() 会原地标记、原地排序，因此"一个 context
    # 只应该喂给一个消费方"。builder 必须严格只读，否则同一个 context 再喂给
    # run() 时，run() 拿到的已经不是它以为的那份状态。
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    ids_before = [id(c) for c in context.all_candidates]
    fields_before = _snapshot_fields(context.all_candidates)
    grouped_before = {pid: len(cs) for pid, cs in context.grouped_candidates.items()}

    build_calibration_core([])

    # id() 序列而不是集合：重排和增删都要抓，只比集合会放过就地 sort()。
    assert [id(c) for c in context.all_candidates] == ids_before
    assert _snapshot_fields(context.all_candidates) == fields_before
    assert {pid: len(cs) for pid, cs in context.grouped_candidates.items()} == grouped_before


# ---- Addition G：无写盘边界（接口级，AST 黑名单之外的第二层） -----------------

_FORBIDDEN_IMPORT_ROOTS = {"pathlib", "os", "shutil", "tempfile"}
_FORBIDDEN_CALL_NAMES = {"open", "write", "write_text", "write_bytes", "touch", "mkdir"}
_FORBIDDEN_PARAM_TOKENS = ("path", "dir", "file", "out")


def test_builder_module_declares_no_filesystem_capability():
    # PR2 不产出任何文件——批次文件、manifest、字节级产物全部属于 PR3。
    # Step 5 的 AST 黑名单负责抓常见写盘写法，这条接口级检查负责防止换一种写法
    # 绕过：没有文件系统模块、没有写入调用、公开入口不接收输出路径参数，
    # 三条同时成立时，"这个模块能写盘"就不再有可用的入口。
    tree = ast.parse(inspect.getsource(build_module))
    imported_roots = set()
    called_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_roots.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                called_names.add(func.attr)
            elif isinstance(func, ast.Name):
                called_names.add(func.id)
    assert not (imported_roots & _FORBIDDEN_IMPORT_ROOTS)
    assert not (called_names & _FORBIDDEN_CALL_NAMES)

    for function in (build_calibration_core, assert_calibration_core_invariants):
        for parameter_name in inspect.signature(function).parameters:
            assert not any(
                token in parameter_name.lower() for token in _FORBIDDEN_PARAM_TOKENS
            )
