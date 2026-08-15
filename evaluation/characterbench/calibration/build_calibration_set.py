from __future__ import annotations

import itertools
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Optional

from evaluation.characterbench.strict_int_invariants import (
    assert_exact_int_object_graph,
)
from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext,
    auto_mapped_audit_pool,
    prepare_risk_calibrated_candidates,
)
from .sampling import (
    SamplingResult,
    one_per_group,
    one_per_group_then_fill_to,
    two_per_group,
)
from .schema import CalibrationRecord, validate_mapping_candidate_binding

# 冻结的组名单与顺序，用途是被 assert_calibration_core_invariants() 第一条逐字
# 比对。注意它本身不派生任何东西：记录顺序来自 build_calibration_core() 里
# groups 那个字面量元组，batch1/batch2 的切分来自 groups[0] 与 groups[1:]。
# 所以"新增分层只往这里追加一个组名"不会多出一个组，只会让第一条不变量当场
# 报错——两处必须一起改，而这正是把名单冻在这里的意义：顺序一变，标注人拿到的
# 批次文件和 PR3 要冻的基线就换了一份，冻结名单负责让这件事必须是显式的。
SELECTION_GROUP_ORDER = (
    "batch1_context_dependent",
    "batch2_persona_resolution_pending",
    "batch2_mr1",
    "batch2_mr2",
    "batch2_mr3",
    "batch2_mr4",
    "auto_control",
)

#: 每个 selection group 属于哪个私有批次文件——**生产 authority**。
#:
#: 提升成常量的理由与 `BATCH_WRAPPER_KEYS` 同源：在此之前 batch 归属只是下面七个组
#: 构造点上的位置参数字面量，而 batch1 / batch2 的划分只存在于设计文档 §6.5 的伪码里。
#: 摄入层要做 group/file consistency，若自己再列一份集合，builder 一份、ingestion 一份，
#: 中间没有任何东西把两者绑住。
#:
#: **不能按组名前缀推导。** `auto_control` 属于 batch2，名字里却没有 `batch2_` 前缀；
#: 任何"按前缀切"的规则都会漏掉它。因此是显式映射而不是一条规则。
#:
#: 构造点的字面量刻意不动（与 4B3-P0 同一取舍：不为单一来源去重构已冻结路径），
#: 改为在 `assert_calibration_core_invariants()` 里做生产自检。
SELECTION_GROUP_BATCH = MappingProxyType({
    "batch1_context_dependent": "batch1",
    "batch2_persona_resolution_pending": "batch2",
    "batch2_mr1": "batch2",
    "batch2_mr2": "batch2",
    "batch2_mr3": "batch2",
    "batch2_mr4": "batch2",
    "auto_control": "batch2",
})

# 抽样理由按组名集中定义，而不是在建记录处就地写字符串：它会被逐条写进每条
# 校准记录，标注人只看单条记录时要能自己判断"这条为什么在这批里"。集中定义
# 只保证同组记录的理由必然一致——dict 保证的是键互不相同，七条理由**文本**
# 互不相同没有任何语法层面的保证，那件事只能由测试钉。理由文本本身也是合同的
# 一部分（PR3 会把它冻进 manifest 基线），所以测试里另抄了一份字面量对照，
# 从这里 import 过去比只能证明接线没断，证明不了内容没写错。
_SAMPLING_REASONS = {
    "batch1_context_dependent": "context_dependent 全覆盖",
    "batch2_persona_resolution_pending": "persona_resolution_pending 剩余全覆盖",
    "batch2_mr1": "MR1 relation one_per_group",
    "batch2_mr2": "MR2 source_domain one_per_group",
    "batch2_mr3": "MR3 subtype_candidate two_per_group",
    "batch2_mr4": "MR4 source_domain one_per_group_then_fill_to(10)",
    "auto_control": "auto_mapped relation one_per_group",
}


@dataclass(frozen=True)
class SelectionGroup:
    # diversity_key 和 semantic_group_count 对全覆盖组是 None 而不是 0 或 ""：
    # 全覆盖组根本没有"多样性键"这个概念，用 0 表达会和"确实按某个键分了组、
    # 但一个组都没有"（空 MR2 层）混成同一个值，而这两件事在 manifest 里必须
    # 分得开。
    name: str
    batch: str
    diversity_key: Optional[str]
    target_rule: str
    population_count: int
    semantic_group_count: Optional[int]
    candidates: tuple[MappingCandidate, ...]
    second_round_used: bool

    @property
    def candidate_ids(self) -> tuple[str, ...]:
        return tuple(c.mapping_candidate_id for c in self.candidates)

    @property
    def selected_count(self) -> int:
        return len(self.candidates)

    @property
    def selected_unique_persona_count(self) -> int:
        return len({c.persona_id for c in self.candidates})


@dataclass(frozen=True)
class CalibrationCoreBuild:
    # 保留 context 而不是只留下选出来的候选：不变量检查要拿"全部候选"当基准
    # 反过来验证分组（比如"两个 MR0 组必须覆盖全部 MR0"），只看被选中的部分
    # 永远证明不了"没漏"。
    context: MappingRunContext
    selection_groups: tuple[SelectionGroup, ...]
    batch1_records: tuple[CalibrationRecord, ...]
    batch2_records: tuple[CalibrationRecord, ...]

    def group(self, name: str) -> SelectionGroup:
        matches = [g for g in self.selection_groups if g.name == name]
        # 不用 next() 取第一个匹配：重名组是构建缺陷，静默返回第一个会让后续
        # 断言在一份"看起来正常"的分组上通过，而另一个同名组从此不受任何检查。
        # 走 build_calibration_core() 的公开路径永远到不了这条 raise——第一条
        # 不变量已经强制七个组名逐字等于 SELECTION_GROUP_ORDER，必然互不相同。
        # 保留它是因为 group() 是 PR3 消费方的公开入口，那边会拿手工拼出来的
        # CalibrationCoreBuild 来查组，没有任何不变量先跑过。既然公开路径不可达，
        # 钉它就只能直接构造重名 build，见 test_group_lookup_rejects_duplicate_group_names。
        if len(matches) != 1:
            raise KeyError(f"selection group 不唯一或不存在: {name}")
        return matches[0]

    @property
    def all_records(self) -> tuple[CalibrationRecord, ...]:
        return self.batch1_records + self.batch2_records


def _full_group(name: str, batch: str, target_rule: str, candidates: list[MappingCandidate]) -> SelectionGroup:
    # 全覆盖组也要排序：候选来自 context.all_candidates 的枚举顺序，而那个顺序
    # 取决于输入记录顺序。不排序的话同一批数据换个读取顺序就会产出另一份批次
    # 文件，PR3 的字节级基线永远对不上。
    ordered = tuple(sorted(candidates, key=lambda c: c.mapping_candidate_id))
    return SelectionGroup(name, batch, None, target_rule, len(candidates), None, ordered, False)


def _sampled_group(
    name: str,
    batch: str,
    diversity_key: str,
    target_rule: str,
    population: list[MappingCandidate],
    result: SamplingResult,
) -> SelectionGroup:
    # population_count 记的是抽样前的池子大小，不是 len(result.selected)：
    # "从多少条里选了多少条"是校准集覆盖率的分母，抽完就再也算不回来了。
    return SelectionGroup(
        name, batch, diversity_key, target_rule, len(population),
        result.semantic_group_count, result.selected, result.second_round_used,
    )


def _auto_control_pool(
    candidates: list[MappingCandidate], excluded_ids: set[str]
) -> list[MappingCandidate]:
    # auto pool 必须由上游的审计池 helper 推导，不能按风险等级反推：上游
    # docstring 写明审计池刻意与风险等级正交——auto_mapped 且归属未解决的候选
    # 会落进 MR0，但它依然是 auto_mapped，依然必须有审计记录。
    # 排除 MR0 是因为那部分已经被两个全覆盖组拿走了：auto_control 是"规则判对了
    # 吗"的对照组，重复收录既浪费人工工时，又直接违反七组两两不相交。
    # 这段推导单独抽成模块级 helper，而不是留在 builder 里：按当前上游口径
    # "审计池 - MR0"与"最低风险等级集合"在任何自洽输入上都恒等，改按等级筛在
    # builder 层面完全测不出来。唯一能把两种写法分开的输入是一条"auto_mapped、
    # 既不在最低等级也不在 MR0"的候选，而它一旦放进 builder 的合成夹具，就会
    # 同时落进自己的等级组和 auto_control，撞上七组两两不相交。抽出来直接单测
    # 才有地方喂这条候选，见 test_auto_control_pool_keeps_auto_mapped_off_tier_candidates。
    return [
        c for c in auto_mapped_audit_pool(candidates)
        if c.mapping_candidate_id not in excluded_ids
    ]


def _records_for_group(group: SelectionGroup) -> tuple[CalibrationRecord, ...]:
    # 严格按 group.candidates 的顺序建记录，且 batch/理由都从组上取：记录顺序
    # 与分组顺序一致是被不变量钉住的合同，在这里另起一套排序会当场违约。
    return tuple(
        CalibrationRecord.pending_from_candidate(
            candidate,
            batch=group.batch,
            sampling_reason=_SAMPLING_REASONS[group.name],
        )
        for candidate in group.candidates
    )


def build_calibration_core(records: list[dict[str, Any]]) -> CalibrationCoreBuild:
    # 只调一次共享链，之后全程复用同一批候选对象。再调一次会得到一批全新的
    # 候选对象，两批混用时所有基于 ID 的断言依然全绿，但记录和分组指向的却是
    # 两套对象。
    context = prepare_risk_calibrated_candidates(records)
    # 复制成本地 list：上游 docstring 写明 grouped_candidates 与 all_candidates
    # 存的是同一批对象不是拷贝，一个 context 只应喂给一个消费方。builder 对
    # 调用方的 context 严格只读，下面所有分组都建在新列表上。
    candidates = list(context.all_candidates)
    all_mr0_ids = {
        c.mapping_candidate_id for c in candidates if c.mapping_risk_tier == "MR0"
    }
    # 两个 MR0 组按 flag 划分而不是各自独立筛：batch1 拿走全部 context_dependent，
    # batch2 core 只拿"剩下的 pending"。两个 flag 会同时出现在同一条候选上，
    # 各自独立筛会让这类候选被排两次人工工时；而少了 `not context_dependent`
    # 这半个条件，"两组不得重叠"当场违约。
    batch1_pool = [c for c in candidates if c.context_dependent]
    batch2_mr0_pool = [
        c for c in candidates
        if c.persona_resolution_pending and not c.context_dependent
    ]
    mr1_pool = [c for c in candidates if c.mapping_risk_tier == "MR1"]
    mr2_pool = [c for c in candidates if c.mapping_risk_tier == "MR2"]
    mr3_pool = [c for c in candidates if c.mapping_risk_tier == "MR3"]
    mr4_pool = [c for c in candidates if c.mapping_risk_tier == "MR4"]
    # 推导规则与"为什么必须走 helper 而不是按风险等级反推"写在 _auto_control_pool()
    # 里。这里传的必须是完整的 candidates，不是上面任何一个已经按等级筛过的池子：
    # 审计池与风险等级正交，喂预筛过的列表会让审计范围静默缩水。
    auto_pool = _auto_control_pool(candidates, all_mr0_ids)

    groups = (
        _full_group("batch1_context_dependent", "batch1", "all", batch1_pool),
        _full_group(
            "batch2_persona_resolution_pending",
            "batch2",
            "all_remaining_mr0",
            batch2_mr0_pool,
        ),
        _sampled_group(
            "batch2_mr1", "batch2", "relation", "one_per_group", mr1_pool,
            one_per_group(mr1_pool, group_key=lambda c: c.relation),
        ),
        _sampled_group(
            "batch2_mr2", "batch2", "source_domain", "one_per_group", mr2_pool,
            one_per_group(mr2_pool, group_key=lambda c: c.source_domain),
        ),
        _sampled_group(
            "batch2_mr3", "batch2", "subtype_candidate", "two_per_group", mr3_pool,
            two_per_group(mr3_pool, group_key=lambda c: c.subtype_candidate),
        ),
        # MR4 是七组里唯一的显式预算。池子不足 10 条时抽样器直接报错而不是有
        # 多少给多少——这一层的价值就在于"固定 10 条"这个可比的基数，静默缩水
        # 会让 PR3 的基线看起来正常却少了对照量。
        _sampled_group(
            "batch2_mr4", "batch2", "source_domain",
            "one_per_group_then_fill_to(10)", mr4_pool,
            one_per_group_then_fill_to(
                mr4_pool, group_key=lambda c: c.source_domain, target_total=10
            ),
        ),
        _sampled_group(
            "auto_control", "batch2", "relation", "one_per_group", auto_pool,
            one_per_group(auto_pool, group_key=lambda c: c.relation),
        ),
    )
    build = CalibrationCoreBuild(
        context,
        groups,
        _records_for_group(groups[0]),
        tuple(record for group in groups[1:] for record in _records_for_group(group)),
    )
    # 构建完立刻自检，而不是把检查留给调用方：分组规则一处写错产出的仍是一份
    # 结构完好、能正常序列化的校准集，错误只会在人工标注做完之后才暴露出来。
    assert_calibration_core_invariants(build)
    return build


def _assert_group_batch_attribution(groups: tuple["SelectionGroup", ...]) -> None:
    """每个组的 `batch` 字段必须与 `SELECTION_GROUP_BATCH` 逐条一致。

    构造点的位置参数字面量与这份常量是同一事实的两个表示；本自检把它们绑在一起，
    否则常量只是一份**看起来**权威、实际没人验证的声明。摄入层的 group/file
    consistency 直接消费该常量，因此它必须先在生产侧被证明为真。
    """
    actual = {group.name: group.batch for group in groups}
    if actual != dict(SELECTION_GROUP_BATCH):
        # 只报组名，不报候选内容——组名是 schema。
        mismatched = sorted(
            name for name in set(actual) | set(SELECTION_GROUP_BATCH)
            if actual.get(name) != SELECTION_GROUP_BATCH.get(name)
        )
        raise AssertionError(f"selection group 的 batch 归属不符合冻结合同：{mismatched}")


def assert_calibration_core_invariants(build: CalibrationCoreBuild) -> None:
    # 这些检查按顺序执行，且刻意各自独立而不是合成一个大表达式：诊断消息要能
    # 直接指出是哪一条合同被违反，而不是只说"分组不对"。
    #
    # 严格整数排在最前：后面每一条都在拿这些值做比较或计数，`True == 1` 会让
    # 非法当前状态一路装成合法。放在这里而不是各个 dataclass 的 __post_init__，
    # 是因为 MappingCandidate 是 mutable 且 _dedup() 在构造之后回写
    # occurrence_count——构造瞬间合法证明不了产物装配时仍然合法（`#68` B2-2）。
    assert_exact_int_object_graph(build, where="calibration_core_build")
    if tuple(g.name for g in build.selection_groups) != SELECTION_GROUP_ORDER:
        raise AssertionError("selection group 顺序或集合不符合冻结合同")
    _assert_group_batch_attribution(build.selection_groups)
    # 基准取自 context 里的全部候选，不是取自被选中的候选：只看选中的部分
    # 永远证明不了"没漏"。
    candidates = build.context.all_candidates
    all_mr0_ids = {c.mapping_candidate_id for c in candidates if c.mapping_risk_tier == "MR0"}
    context_ids = {c.mapping_candidate_id for c in candidates if c.context_dependent}
    pending_ids = {c.mapping_candidate_id for c in candidates if c.persona_resolution_pending}
    batch1_ids = set(build.group("batch1_context_dependent").candidate_ids)
    batch2_core_ids = set(build.group("batch2_persona_resolution_pending").candidate_ids)
    if batch1_ids != context_ids:
        raise AssertionError("batch1 必须等于全部 context_dependent")
    if batch1_ids | batch2_core_ids != all_mr0_ids:
        raise AssertionError("两个 MR0 组必须覆盖全部 MR0")
    if batch1_ids & batch2_core_ids:
        raise AssertionError("两个 MR0 组不得重叠")
    # 前三条已经能推出 batch2 core == 全部 MR0 - context_dependent，在当前上游
    # 口径下这一条看似冗余。它防的是上游口径漂移：哪天定级规则变成"归属未解决
    # 不再一定落 MR0"，前三条会全部通过，只有这一条会报警。
    if batch2_core_ids != pending_ids - context_ids:
        raise AssertionError("Batch 2 core 必须等于 pending - context")
    for first, second in itertools.combinations(build.selection_groups, 2):
        overlap = set(first.candidate_ids) & set(second.candidate_ids)
        if overlap:
            raise AssertionError(
                f"全部 selection group 必须两两不重叠: {first.name}/{second.name}/{sorted(overlap)}"
            )
    # 用完整审计池重算一遍再比对，而不是信任 builder 算好的池子：拿 builder
    # 自己的中间结果当基准等于让被测代码给自己作证。
    # 下面两条分工不同，缺一不可。子集式只能拒绝"选进了池子外的候选"这一种形态
    # （超集），选少了它看不见，auto_control 整组为空时更是恒真——空集是任何集合
    # 的子集。而"auto pool 推导错了"实际产出的几乎全是子集：漏筛一类候选、把
    # 预筛过的列表喂给审计 helper，结果都是少而不是多。
    # 所以再钉一条候选池基数：population_count 记的是抽样前的池子大小，只要喂给
    # 审计 helper 的不是完整的 ctx.all_candidates，基数就当场对不上；空池的平凡
    # 通过也被这条一并堵住。
    audit_ids = {c.mapping_candidate_id for c in auto_mapped_audit_pool(candidates)}
    auto_control = build.group("auto_control")
    auto_ids = set(auto_control.candidate_ids)
    expected_pool = audit_ids - all_mr0_ids
    if not auto_ids <= expected_pool:
        raise AssertionError("auto_control 必须来自完整 audit pool 并排除 MR0")
    if auto_control.population_count != len(expected_pool):
        raise AssertionError("auto_control 的候选池必须等于完整 audit pool 减去 MR0")
    # 比的是有序列表而不是集合：标注人按批次文件顺序作业，顺序漂移会让 PR3 的
    # 字节级基线每次重跑都不同，而集合相等看不出顺序。
    record_ids = [r.mapping_candidate_id for r in build.all_records]
    group_ids = [cid for group in build.selection_groups for cid in group.candidate_ids]
    if record_ids != group_ids:
        raise AssertionError("记录顺序必须与 selection group 顺序一致")
    # 上面的两两不重叠只比较组间交集，组内重复它看不见——而组内重复同样会让
    # 同一条候选被标注两次，且两次结论可能相互矛盾。
    if len(record_ids) != len(set(record_ids)):
        raise AssertionError("校准记录 candidate ID 不得重复")
    _assert_record_candidate_bindings(build)


def _assert_record_candidate_bindings(build: CalibrationCoreBuild) -> None:
    """release boundary 上的 candidate identity binding 当前状态重检（`#68` B2-C）。

    与 `CalibrationRecord.__post_init__` 里那道**同源**：两边调用同一个
    `validate_mapping_candidate_binding()`，不复制 parse/regex/binding 算法——两套正则
    各自演化正是 `#37` §7.3 分层要防的事。

    构造门禁已经覆盖四条构造路径，为什么还要这一道：构造瞬间合法证明不了**产物装配时**
    仍然合法。`CalibrationRecord` 虽是 frozen 且生产侧零构造后回写（实测
    `evaluation/` 下 `__setattr__` 命中数为 0），但 `object.__setattr__` 仍可绕过，
    而 build 也可能由构造器之外的路径拼装。这一道回答的是当前状态，不是构造历史。

    异常类要与本层统一：本函数其余 11 处失败都抛 `AssertionError`，而 validator 抛
    `ValueError`（`mapping_candidate_id` 被换成非 str 时抛 `TypeError`——这正是
    `object.__setattr__` 篡改能产生的形态，所以两类都要接住，否则"core 不变量违反 ==
    AssertionError"在最需要它的那条路径上恰好不成立）。捕获后 `raise ... from exc`：
    原始消息只含字段名、类型名与段数，无取值，链上去不丢信息也不越界。

    诊断只报**序数定位**，不附 `mapping_candidate_id` / `persona_id` / 记录内容——
    ID 内嵌明文角色名，回显即越过 `#68` 冻结的数据边界。
    """
    for index, record in enumerate(build.all_records):
        try:
            validate_mapping_candidate_binding(
                record.mapping_candidate_id, record.persona_id,
            )
        except (ValueError, TypeError) as exc:
            raise AssertionError(
                f"CalibrationRecord[{index}] 的 candidate identity binding 不一致"
            ) from exc
