# A3-MC 人工校准集设计（Issue #24 第二阶段）

> **配套文档：** 本文冻结「产出什么内容」。字节级的「产出什么字节」——五份序列化与摘要合同、私有 wrapper / envelope、writer 生命周期、公开产物隐私门禁、版本递增矩阵、PR3 合并前门禁清单——冻结在 [`a3_mc_pr3_serialization_contract.md`](a3_mc_pr3_serialization_contract.md)。两份文档不得分叉，冲突时以本文为准。

## 1. 范围与阶段边界

`#24` 分两个阶段，第二阶段再拆为四个 PR：

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 第一阶段 | 映射风险 schema（MR0-MR5）与发布审计池解耦 | PR #27，已合并 |
| 第二阶段 | 两批人工校准集 | 本文，拆为 PR1–PR4 |

第二阶段的 PR 划分：

| PR | 内容 | 分支 |
| --- | --- | --- |
| PR1 | `SourceOccurrence` 来源快照结构与共享映射链 | PR #28，`feature/issue-24-pr1-source-occurrence` |
| PR2 | 校准集核心：分层抽样、不变量断言、`pending` 模板 | PR #29，`feature/issue-24-pr2-calibration-core` |
| PR3 | 私有批次序列化、公开 manifest、真实固定输入下的 149 条验收 | 已实现，PR `#65` 评审中 |
| PR4 | `completed_decisions.json` 摄入（阶段性与最终两种状态） | 待开 |

**PR1/PR2 只使用构造数据。** 真实固定输入的条数（149 及其分解）在 PR3 之前不进入任何生产代码或测试——包括「不等于某个数」这类反向断言，那同样是在赋予它意义。第 2 节的固定数据基线是 **PR3 的验收基线**，不是 PR1/PR2 的。

本文只覆盖第二阶段。

本阶段**不改动** A3-L1 的抽取规则、`dedup_key()`、`mapping_candidate_id` 生成规则、`mapping_status` 判定，也不改动 `layer1_candidates.json` / `.csv` 的字段契约。

### 1.1 `#24` 的关闭条件

**代码合并不是关闭条件。** builder 的初始输出是一批 `decision="pending"` 的空模板，合并实现 PR 只意味着「能生成校准集」，不意味着「校准完成」。

`#24` 仅在以下条件**全部**满足后关闭：

1. PR1–PR4 全部合入；
2. 固定输入生成 Batch 1 / Batch 2；
3. 全部记录完成审核，不再存在 `pending`；
4. `completed_decisions.json` 通过 schema 与集合完整性校验，覆盖集合**严格等于**该批次版本的候选全集（见 6.5）；
5. 批次 manifest 的计数、版本与聚合摘要和私有结果一致；
6. 存在 `calibration_annotation_v0.1-final.json`，其 `source_annotation_complete = true`、`source_decision_counts.pending = 0`，且 `source_decision_artifact.covers_full_batch = true`、`source_decision_artifact.covered_candidate_count = 149`（见 7.2）。

第 5 条**不再包含逐条 candidate ID 比对**——公开 manifest 不保存 ID 列表，见第 7 节。第 4 条的集合相等校验因此只能在持有私有批次的一侧执行。

这两个字段由 **PR3 在批次生成时刻产出初始值**，此后每次摄入产出**新的一份**状态产物，不覆盖旧的——产物命名与冻结规则见 7.2。

```json
{
  "source_annotation_complete": false,
  "source_decision_counts": {
    "human_confirmed": 0, "rejected": 0, "unsupported": 0, "pending": 149
  }
}
```

字段名带 `source_` 前缀，是因为这两项统计的是**本批校准来源**的标注状态，而不是下游 P 快照的标注状态。#10 的 manifest 里有形状相同、语义不同的字段，不加前缀两者会在跨 Issue 讨论中被当成同一个东西。

`source_annotation_complete` 是**派生值，不得硬编码**：

```python
assert sum(source_decision_counts.values()) == total_count
assert source_annotation_complete == (source_decision_counts["pending"] == 0)
```

decision 统计不暴露 CharacterBench 原文。

**`source_decision_counts` 描述的是所绑定批次全集的当前决策状态，不是「decision 文件里已有几条记录」。** 未被任何 decision 文件覆盖的候选**继续计为 `pending`**，因此 `sum(...)` 恒等于批次总条数，而不是等于已摄入条数。初始值里的 `149` 就是这条规则的直接结果：批次刚生成、一条都还没审，全部 149 条都是 `pending`（149 = 当前固定输入下的 `total_count`，见第 2 节）。

阶段性摄入 58 条、其中 40 条 `human_confirmed`、10 条 `rejected`、8 条 `unsupported` 时，剩余 91 条仍计为 `pending`：

```json
{
  "human_confirmed": 40, "rejected": 10, "unsupported": 8, "pending": 91
}
```

把这两个字段读成「已摄入记录的统计」会让 `sum(...) == total_count` 与阶段性摄入直接冲突：前者要求 149，后者只有 58。**完整批次覆盖由 decision 文件的 `decisions.covers_full_batch` 单独表达，不由计数之和表达**，见 6.5。

**`covers_full_batch` 与 `covered_candidate_count` 是 `completed_decisions.json` 的字段，不是 annotation 状态产物的顶层字段。** annotation 状态产物只在嵌套的 `source_decision_artifact` 中镜像它们，用来记录「本次状态由哪一份 decision 文件推进」。annotation 顶层描述的是**整批**的当前状态，把某一份输入文件的覆盖范围提到顶层会让两种语义共用一个名字——批次总是 149 条，而单份 decision 文件可以只覆盖 58 条。字节级归属见序列化合同 §5。

## 2. 固定数据基线

**本节全部数字是 PR3 的验收基线，不是 PR1/PR2 的。** PR1/PR2 只使用构造数据，这些数字不进入它们的生产代码或测试（见 1 节）。

本文全部数量绑定以下输入：

```text
input_sha256   = 08044c9c956d6bf8e193a06ae469406e2858e72501be1fc40827a49465c6d3a1
input_records  = 250
mapping_eligible_records = 241
candidates     = 1882
auto_mapped    = 34
needs_review   = 1848

MR0=92  MR1=244  MR2=983  MR3=469  MR4=60  MR5=34
persona_resolution_pending = 35
context_dependent          = 58
两者同时                    = 1
35 + 58 - 1 = 92 = MR0
```

输入字节、规则输出或候选数量变化后，必须重新统计并更新 manifest，**不得沿用上述数字直接验收**。

## 3. 校准集构成

```text
Batch 1  context_dependent 全覆盖                       58
Batch 2  persona_resolution_pending 剩余（35 - 交集 1） 34
         MR1  分层抽样                                 17
         MR2  分层抽样                                 10
         MR3  分层抽样                                 10
         MR4  分层抽样                                 10
         auto_mapped 对照                              10
──────────────────────────────────────────────────────────
合计                                                  149
```

Batch 1 + Batch 2 的 MR0 部分合计 58 + 34 = 92，**必须等于全部 MR0**。

Batch 1 同时作为 `#23` A3-L1.5 的主要人工评估集。`#23` 所需的附加字段以 **sidecar** 形式记录在批次之外，不写回批次正文——时序见 6.6。

### 3.1 分层多样性键

每层的 MR 定义已经固定了部分字段，再拿那个字段做多样性没有意义。各层改用自己真正会变化的维度，取值分布经固定输入实测：

**抽样目标写成规则，不写成固定条数。** 各层的条数是规则作用在当前固定输入上的**结果**，不是 builder 里的常量——否则输入或规则一变，builder 会在最需要重跑校准集的时刻炸掉。

| 层 | 多样性键 | 抽样规则 | 实测取值数 | 最大组占比 | 当前输入下的条数 |
| --- | --- | --- | --- | --- | --- |
| MR1 | `relation` | `one_per_group` | 17 | 23.5% | 17 |
| MR2 | `source_domain` | `one_per_group` | 10 | 50.2% | 10 |
| MR3 | `subtype_candidate` | `two_per_group` | 5 | 39.2% | 10 |
| MR4 | `source_domain` | `one_per_group_then_fill_to(10)` | 7 | 41.7% | 10 |
| auto 对照 | `relation` | `one_per_group` | 10 | 32.4% | 10 |

**MR1 用 `one_per_group` 而不是固定 10 条**：该层有 17 种 relation，取 10 条时无论按字典序还是哈希序，都必然任意丢掉 7 种关系。全覆盖同时消除了「17 种里选哪 10 种」这条额外规则。合计 149 条仍在原工作量估计的 120-150 区间内。

**MR4 是唯一带显式预算的层**：它只有 7 个 domain 组，`one_per_group` 只能给出 7 条，低于该层期望的样本量，因此补到 10。这个 `10` 是该层的抽样预算，不是数据派生量。其余各层没有任何条数常量。

`17 / 10 / 10 / 10 / 10` 写进绑定 input SHA 的 manifest，**不写进 builder**。

### 3.2 抽样算法

两级结构：**语义维度做分组键并轮转，persona 唯一性作为第一轮的软约束**。

不使用形如 `(persona_id, relation)` 的平面复合键——`persona_id` 是高基数字段，会把组数撑到接近候选数，轮转下来语义维度的覆盖退化成任意结果。

**优先级：语义组覆盖 > persona 多样性 > `mapping_candidate_id` 字典序。**

第一轮，按组的规范化键字典序轮转：

```python
for group in groups:
    candidate = first candidate in group whose persona_id is unused
    if candidate is None:
        candidate = first remaining candidate in group   # 组覆盖优先于 persona 多样性
    select(candidate)
```

组内候选一律按 `mapping_candidate_id` 字典序排列。**不能为了 persona 不重复而让某个语义组完全没有代表样本。**

第二轮，第一轮覆盖完所有组后仍未达标时进入，组排序改为：

```python
group_order = sorted(
    groups,
    key=lambda g: (-len(g.remaining_candidates), canonical_group_key(g)),
)
```

按组内剩余候选数降序，让额外名额优先落到规模较大的组，而不是因为中文 domain 名字字典序靠前就多拿名额。

当前固定输入下只有两层需要第二轮：MR3（`two_per_group`，5 组各补 1）和 MR4（7 组补到 10，额外 3 条落在 `身份背景` 25 / `社会关系` 11 / `观点` 10 三个最大组）。

**全过程确定性，不使用随机种子。** 正序/倒序输入必须产出完全相同的批次。

### 3.3 抽样不变量

**`used_persona_ids` 每层重置。** persona 多样性在每个 selection group 内独立计算。MR1 抽过某个 persona 不得阻止 MR2 再抽它——否则先处理的层会悄悄限制后处理的层，且结果依赖层的处理顺序。

**所有 selection group 两两不重叠。** 不只是 Batch 1 与 Batch 2 MR0 core，下列七组必须 pairwise disjoint：

```text
batch1_context_dependent
batch2_persona_resolution_pending
batch2_mr1  batch2_mr2  batch2_mr3  batch2_mr4
auto_control
```

**auto 对照从完整审计池出发，但排除已进入 MR0 core 的 ID。**

```python
auto_control_pool = {c.mapping_candidate_id for c in auto_mapped_audit_pool} - all_mr0_ids
```

仍然从完整 `auto_mapped_audit_pool` 定义，**不是用 MR5 定义审计范围**——只是避免未来出现 `auto_mapped + MR0` 时，同一候选既作为风险核心样本、又作为正常对照重复出现。当前真实数据该交集为 0，现有 149 条不受影响。

### 3.4 明确不使用的维度

| 维度 | 排除理由 |
| --- | --- |
| `source_annotation_score` | `#24` 非目标明确写了「不根据 annotation score 选择映射样本」 |
| `source_semantic_support_review_pending` | 分布 94.8% 偏斜，且属于 A2/A6 链 |
| `occurrence_count` | 96.7% 偏斜，几乎退化 |
| MR2 的 `mapping_method` / `mapping_confidence` | 实测均为常量（`fallback_default` / `0.3`） |
| MR4 的 `topic` / `mapping_method` / `mapping_confidence` | 实测均为常量 |
| 复合键 | 10 条左右的样本量下会制造过多稀疏组合，轮转只能碰到排序靠前的组 |

### 3.5 MR4 的数据分布记录

当前固定输入 SHA 下，MR4 实际表现为**同质的 value_boundary / 未分类志向或观点候选池**：60 条全部 `constraint_type_candidate == "value_boundary"`，`topic` 全部为「未分类志向/观点」，`mapping_method` 与 `mapping_confidence` 均为常量。

**该现象是当前数据分布，不是 MR4 的结构性定义。** 输入或规则变化后需重新统计。

人工标注这一层时应重点判断：

- 是否确实属于价值边界；
- 能否归入更具体的 topic；
- 实际上是否只是普通的身份、兴趣或经历事实；
- 是否应标记 `unsupported`，而不是强行构造 value boundary。

## 4. `source_occurrences`

### 4.1 问题

`_dedup()` 目前把同一逻辑候选的多个来源分别聚合成五个独立的 set + sorted 列表：

```text
source_record_uids  source_domains  source_fact_texts
segment_indices     source_annotation_scores
```

能看出「有哪些值」，但看不出**哪个 record_uid 对应哪个 source_fact_text、对应哪个 segment_index、对应哪个 context_dependent 状态**。人工判断 owner 时这个对应关系是必需的。

固定输入下有 79 条候选受影响。

### 4.2 决定：内存字段，不进主产物

实测数据：

```text
occurrence 数分布   {1: 1803, 2: 79}     最大值 2
occurrence 总条数   1961
五个扁平列表可由 source_occurrences 完全推导   True（1882 条零不一致）

candidates.json  当前 3,310,230 B
                 全量加字段后 4,771,587 B  (+44%)
```

**1803/1882 = 95.8% 的候选只有一个 occurrence**，其 `source_occurrences` 会是单元素数组，逐字重复顶层已有字段。为一个消费方让主产物涨 44%、其中绝大部分是冗余复制，不划算。

> 膨胀值的测量口径：把 `{"occurrence_id": ..., **canonical_payload()}`（12 字段）
> 逐条挂到 `layer1_candidates.json` 的每一行后重新序列化，4.17 下复算为 **+44%**。
>
> 旧版记录的 **+33%** 未保存完整测量脚本与载荷口径，**无法逐字节复现**；候选数从
> 1899 降至 1882 不足以解释这 11 个百分点的差异。因此旧值仅作为历史记录保留，
> 不再作为当前基线，也不对差异成因下结论。口径连同数字一并写出，下次复算才能对上。

因此：**`source_occurrences` 只存在于 `MappingCandidate` 的内存对象中，不进入 `to_dict()`，不进入 A3-L1 主产物。**

后果：

- `layer1_candidates.json` / `.csv` 契约不变；
- v4.17 manifest、34 条冻结审计记录、已有 SHA 全部不需要重算；
- 发布门禁不受影响（`_verify_auto_mapped_against_audit()` 只读 `mapping_candidate_id` 和 `mapping_status`）；
- 校准 builder 在内存中获得完整来源对应关系。

**`source_occurrences` 是 A3-MC 校准构建阶段的内部数据合同，不是 A3-L1 的文件合同。**

同时明确排除「只对 `occurrence_count > 1` 的候选填充」这一变体：它制造条件式 schema，消费方必须区分「空数组表示单来源、去看顶层字段」和「有值」两种情况，省下的 32% 不值这个坑。

### 4.3 四个实现约束

**约束 1：必须在保守聚合之前捕获。**

`_dedup()` 中先从原始 group 成员构造 occurrence 快照，再修改 representative：

```python
occurrences = sorted(
    [SourceOccurrence.from_candidate(c) for c in group],
    key=lambda x: (x.record_uid, x.segment_index, x.raw_fact_text),
)
representative = min(group, key=lambda c: c.source_record_uid)
representative.source_occurrences = occurrences
# 之后才执行 confidence / status / context_dependent 的保守聚合
```

否则 representative 被降级后再捕获，会把聚合后的值错误地写回单来源记录。

**约束 2：`to_dict()` 必须显式排除。**

当前序列化是 `d = dict(self.__dict__)`，新增字段会自动进入产物。必须：

```python
def to_dict(self) -> dict[str, Any]:
    d = dict(self.__dict__)
    d.pop("source_occurrences", None)
    ...
    return d
```

字段声明为：

```python
source_occurrences: list[SourceOccurrence] = field(
    default_factory=list, repr=False, compare=False,
)
```

`repr=False` / `compare=False` 只表达它是内部辅助属性，真正阻止序列化仍依赖 `pop()`。

**约束 3：不参与候选身份。**

`source_occurrences` 不得参与 `dedup_key()`、`mapping_candidate_id`、`mapping_status`、`mapping_risk_tier`、任何排序键。它只是来源追溯信息，不是逻辑约束内容。

**约束 4：builder 必须重新运行映射链，且必须复用同一份编排代码。**

校准 builder 的输入是 A1 固定输入，不是 `layer1_candidates.json`：

```text
A1 records → map_dataset() → persona 冲突标记 → apply_mapping_risk()
           → 读取内存 source_occurrences → 构建 Batch 1 / Batch 2
```

**不得在 builder 中复制一份 `run_layer1.py` 的 persona 冲突逻辑。** 抽出共享函数，见 5.4。

### 4.4 字段结构

11 项：

```json
{
  "record_uid": "3cf5c04087ca",
  "source_domain": "身份背景",
  "annotation_score": 4,
  "semantic_support_review_pending": false,
  "source_fact_text": "拆分前的完整原文",
  "segment_index": 0,
  "raw_fact_text": "这一段拆分后的文本",
  "mapping_method": "content_keyword_match",
  "mapping_confidence": 0.75,
  "mapping_status": "needs_review",
  "context_dependent": false
}
```

`mapping_confidence`、`mapping_status`、`context_dependent` 三项是**聚合前的单来源值**，这是该字段最主要的价值：`_dedup()` 的保守聚合会把合并候选降级到最差来源的水平，但结论里看不出是哪个来源拖的。有了这三项，标注人能直接定位「这条候选降级成 needs_review 是因为来源 B 是跨分句指代」。

`mapping_method` 无条件加入，不留「有差异才加」的条件分支：`mapping_status` 和 `mapping_confidence` 的来源解释离不开 method；当前即使各来源无差异，规则变化后也可能出现；它只存在于内存和私有校准正文，不影响主产物体积或 SHA。现在加入比以后升级私有 schema 便宜。

`semantic_support_review_pending` 同理：`_dedup()` 对它执行 `any(...)` 聚合，不在 occurrence 里保留就无法判断是哪个来源触发的 pending。

`annotation_score` 与 `semantic_support_review_pending` **只用于来源展示与追溯，不参与校准样本选择**，因此不违反 `#24` 非目标。

不加入 `mapping_reason`：上述字段已足以解释哪个来源导致保守降级，过长的 reason 只会增加批次正文噪声。

#### 派生属性：`occurrence_id`

**字段仍然是 11 个。** `occurrence_id` 是从其中五个字段派生出来的属性，不计为第 12 个来源字段，因此不进 `canonical_payload()`——把它放进去会让排序键依赖自身子集的哈希。

```python
occurrence_id = "occ:" + sha256(canonical_json({
    record_uid, source_domain, source_fact_text, segment_index, raw_fact_text
}))
```

身份载荷**只含来源事实本身**，排除全部映射判断字段（`mapping_method`、`mapping_confidence`、`mapping_status`、`context_dependent`、`annotation_score`、`semantic_support_review_pending`）。理由：evidence 回指的是「哪一条来源文本」，不是「当时用了什么映射方法」；规则版本变化不该让已经完成的人工标注失效。

用完整 SHA-256 不截短——这个 ID 会写进人工标注结果长期保存，截短带来的碰撞风险没有任何收益可以抵消。

**唯一性的作用域是单个候选的 `source_occurrences` 列表**，不是全局。固定输入下实测：候选内零重复；全局 1978 条中 1971 个唯一，差额来自 5 组跨候选共享的来源身份（同一段原文同时支撑多个不同约束，候选 ID 不同但来源确实是同一条）。这是数据的正常性质，不是缺陷。

排序键 `sort_key()` 相应改为四元组 `(record_uid, segment_index, raw_fact_text, canonical_json)`：前三项保持人类可读的自然顺序，末项作决胜位保证全序。**不直接拿 canonical JSON 单独当键**——JSON 里 `segment_index` 是数字字面量，整串做字符串比较时 `"10" < "9"`，而真实数据 `segment_index` 最大到 21，顺序会被打乱。

### 4.5 升级到独立产物文件的触发条件

出现以下**任一**需求时，才新增 `layer1_source_occurrences.json`（按 candidate_id 索引，实测 1.09 MB）：

- A3-L2 不再与 mapping builder 同进程运行；
- 标注平台需要单独读取来源明细；
- 需要在不同机器之间复现校准任务；
- 需要从已冻结的 A3-L1 产物重建校准集，而不重新运行映射；
- 出现第二个正式消费方需要来源对应关系。

在此之前不修改主 JSON/CSV 契约，也不弃用五个扁平列表。

## 5. 文件布局

### 5.1 进入公开仓库

```text
evaluation/characterbench/mapping/
├── source_occurrence.py         # SourceOccurrence（新增）
├── layer1_mapper.py             # MappingCandidate 增加 source_occurrences 字段
└── run_layer1.py                # 抽出共享映射链，见 5.4

evaluation/characterbench/calibration/       # 根目录 = 纯内存 core
├── README.md                    # 标注协议、各层判断要点、MR4 分布说明
├── __init__.py                  # 只导出 core API
├── schema.py                    # CalibrationRecord / HumanAnnotation / AnnotationDecision
├── validation.py                # annotation 与 evidence 校验
├── sampling.py                  # 确定性抽样规则
├── build_calibration_set.py     # builder
├── io/                          # 持久化适配层（PR3/PR4 才创建）
│   ├── serialize_batches.py     # PR3：私有批次序列化
│   ├── generate_manifest.py     # PR3：公开批次 manifest 与 preview.0
│   └── ingest_decisions.py      # PR4：读 decision，校验后产出新状态产物
└── manifests/                   # 不含原文的公开产物，冻结规则见 7.2
    ├── calibration_batch_v0.1.json
    └── calibration_annotation_v0.1-*.json
```

配套测试：`tests/evaluation/characterbench/calibration/`。

**根目录与 `io/` 的划分是合同，不是习惯。** 无写盘门禁按 `calibration/*.py` **非递归**枚举模块：根目录新增的任何模块都自动进入门禁，`io/` 子包则天然在门禁之外。因此「这个模块能不能写盘」由它放在哪里决定，不由谁记得改测试名单决定。

**`io/` 是唯一获准利用这条边界的 Python 子包。** 非递归 glob 排除的不只是 `io/`，而是**所有**子包——没有这条限制，任何人都可以新建 `storage/writer.py` 把 `open()` 与 `json.dump()` 藏进去，再由根目录模块一行调用。这条已用真实文件探针实测过，两个时间点的结果必须分清：

- **补上子包断言之前**：放入 `storage/writer.py` 与根目录 `bridge.py` 后，旧门禁 41 passed **全绿**——这是当时的缺陷，不是预期行为。
- **补上之后**：同一探针稳定由 `test_core_has_only_allowed_python_subpackages` 判失败；删除探针后回到全绿。

因此另有一条门禁断言 `calibration/` 下含 Python 文件的子包集合是 `{"io"}` 的子集，新增子包必须先修改本合同。

`io/` 在 PR3 之前**不创建**。空目录占位没有价值，而提前建包会让「PR2 不写盘」这条边界看起来已经被突破。

### 5.2 不进入公开仓库

```text
data/characterbench/calibration/
├── batch1.json
├── batch2.json
└── completed_decisions.json
```

由现有 `/data/` 忽略规则保护。

**理由**：CharacterBench 官方页面提供数据、使用流程和论文引用方式，但未见明确的数据再分发许可条款；其链接的 Hugging Face 页面目前是 CharacterJudge 模型页并提示缺少 YAML 元数据，不能据此推定数据允许再次公开分发。在拿到明确许可或作者授权前，含 CharacterBench 逐字文本的衍生校准集不应提交到公开仓库。这不是断定侵权，而是现有材料不足以支持「可以公开再分发」的判断。

具体不进入公开仓库的内容：`source_fact_text`、`raw_fact_text`、CharacterBench 原始 profile、带逐字证据片段的批次正文、已填写的人工标注正文。

### 5.3 模块依赖方向

`SourceOccurrence` **必须放在 `mapping/` 下，不能放在 `calibration/schema.py`**。该字段要加到 `mapping.layer1_mapper.MappingCandidate` 上，如果从 `calibration.schema` 导入，依赖方向会变成：

```text
A3-L1 mapping  →  A3-MC calibration        （与阶段顺序相反，且易产生循环依赖）
```

正确方向：

```text
calibration.schema  →  mapping.source_occurrence        允许
mapping.*           →  calibration.*                     禁止
```

包内还有第二条方向约束，与上面这条同等强制：

```text
calibration.io  →  calibration core（根目录模块）        允许
calibration core →  calibration.io                       禁止
```

**只靠「门禁不扫 `io/`」挡不住反向依赖。** core 里写 `from .io.serialize_batches import write_batches` 时，写盘代码不在被扫描的文件里，AST 黑名单只看到一次普通 import。所以依赖方向由独立的门禁强制。

该门禁**不按源码形状枚举写法**——`node.module` 保留的是相对形状而非模块身份，同一个目标可以写成 `.io`、`..calibration.io` 或 `...characterbench.calibration.io`，逐条枚举必然留缺口（前三种曾只抓到第一种）。实现改为用 `importlib.util.resolve_name` 把每个 `ImportFrom` 以 `calibration` 包为锚点解析成**绝对模块名**，再用单一谓词判断是否落在 `calibration.io` 下；`from . import io` 这种 `node.module` 为 `None` 的写法靠把 `names` 里的名字接到解析基名后覆盖。

**导入门禁之外还有一条属性链门禁。** `from .. import calibration` 解析到的是 `evaluation.characterbench`，不指向 `io`，随后 `calibration.io.persist(records)` 是属性访问而非导入节点——四层门禁全过。这条同样用真实文件探针实测过：**补上属性链门禁之前** 51 passed 全绿（缺陷），**补上之后**由 `test_core_module_does_not_depend_on_io_subpackage` 判失败，删除探针后回到全绿。因此 core 禁止把 `calibration` 包自身绑定成本地名，且 `ast.Attribute` 链会被逐段还原后判断。**还原走 AST，不做源码子串匹配**：子串检查会被注释和无关调用满足，这条分支上已因此产生过两次假绿。

根包 `__init__.py` **只导出 core API**。`serialize_batches` / `generate_manifest` / `ingest_decisions` 不得从根包重新导出，调用方必须显式写 `from evaluation.characterbench.calibration.io.serialize_batches import ...`——否则写盘能力会伪装成 calibration 的普通核心能力，调用方看不出自己碰了文件系统。

`io/` 内部仍分职责，且**不得重复实现 core 已有的判断**：schema 校验、集合完整性、decision 状态矩阵一律调用 core 的纯函数。I/O 层复制一份校验逻辑，就等于给同一条规则留了两个会各自漂移的实现。

### 5.4 共享映射链

`run_layer1.run()` 和 calibration builder 都需要「映射 → persona 冲突标记 → 风险定级」这条链。**不得各写一份。** 抽出：

```python
@dataclass
class MappingRunContext:
    grouped_candidates: dict[str, list[MappingCandidate]]
    all_candidates: list[MappingCandidate]
    collision_report: dict
    pending_persona_ids: set[str]


def prepare_risk_calibrated_candidates(records: list[dict]) -> MappingRunContext:
    ...
```

两个调用方都走这个函数。否则 persona 冲突阈值或传播方式一调整，很容易出现：

```text
run_layer1 的 MR0 集合  ≠  calibration builder 的 MR0 集合
```

而这种不一致不会被任何现有检查发现。

该函数**只重构编排**，不修改 A3-L1 的抽取规则或候选 ID，仍符合本阶段非目标。

## 6. 标注记录结构

每条记录把**规则输出**与**人工判断**分开存放，不允许混写——标注人的结论必须能与机器的猜测区分。

```json
{
  "mapping_candidate_id": "cand:persona_xxx_ab12cd:0125de090bd85212",
  "batch": "batch1",
  "sampling_reason": "context_dependent 全覆盖",
  "persona_id": "persona_xxx_ab12cd",
  "character_name": "角色名",
  "mapping_risk_tier": "MR0",
  "mapping_risk_flags": ["context_dependent"],

  "rule_output": {
    "constraint_type_candidate": "relationship",
    "subtype_candidate": null,
    "relation": "parent",
    "status": "current",
    "subject": "李红",
    "value": null,
    "topic": null,
    "preferred_position": null,
    "mapping_method": "content_keyword_match",
    "mapping_confidence": 0.6,
    "mapping_status": "needs_review",
    "occurrence_count": 1
  },

  "source_occurrences": [ /* 见 4.4 */ ],

  "annotation": {
    "decision": "pending",
    "matches_rule_output": null,

    "owner": {
      "role": null,
      "entity_name": null
    },

    "corrected_constraint": {
      "constraint_type": null,
      "subtype": null,
      "relation": null,
      "status": null,
      "subject": null,
      "value": null,
      "topic": null,
      "preferred_position": null
    },

    "evidence": {
      "occurrence_id": null,
      "evidence_span": null
    },

    "reviewer": null,
    "review_timestamp": null,
    "note": null
  }
}
```

builder 生成的是空模板（全部 `pending`），标注结果回写到 `completed_decisions.json`。

### 6.1 `decision` 语义

保留四个枚举名，但重新定义——原定义无法表达一种常见情况：**规则输出错误，但人工能给出一个正确且 schema 支持的映射**。例如规则给 `relationship / parent`，人工判断实际是 `relationship / sibling`。按原定义只能标 `rejected`，结果只知道机器错了，不知道正确答案是什么，这条记录对后续评估毫无价值。

| decision | 含义 |
| --- | --- |
| `human_confirmed` | 人工确认存在一个可进入 P 候选流程的正确约束 |
| `rejected` | 当前事实不支持目标 persona 的有效约束 |
| `unsupported` | 原文含有效信息，但当前 persona schema 无法表达 |
| `pending` | 尚未审核 |

`matches_rule_output` 表示人工结论是否与 `rule_output` 完全一致：

```text
规则完全正确           →  human_confirmed + matches_rule_output = true
规则错误但能修正       →  human_confirmed + matches_rule_output = false
owner 实际属于别人，
当前 persona 不应产生约束  →  rejected
```

### 6.2 owner 与 corrected_constraint 的语义对齐

`owner` 不能是无类型单值。**`owner.role` 沿用 A3-L1.5 的 `persona | other` 语义**（见 `layer1_5_types.EntityRef.role`）。A3-L1.5 已经用 `role` + `owner_entity_id` + `target_entity_id` 表达关系归属；人工校准必须保持相同语义，否则两边结果无法比对，Batch 1 作为 `#23` 人工评估集的价值就没了。

- `role = "persona"`：该约束属于当前 persona 本人；
- `role = "other"`：owner 是文本中的另一个实体；
- `entity_name`：owner 的名字，供人工阅读，不做 entity_id 解析——A3-MC 阶段没有实体消解流程。

`corrected_constraint` 的 `relation` / `status` 取值必须落在 `layer1_5_types.ALLOWED_RELATION_TYPES` / `ALLOWED_RELATION_STATUS` 内，且要能表达三类结果：

```text
identity_fact    subtype + value
relationship     relation + status + subject
value_boundary   topic + preferred_position
```

### 6.3 字段状态矩阵

每种 decision 下所有人工字段的状态全部冻结，不留解释空间：

| decision | `owner` | `evidence` | `corrected_constraint` | `matches_rule_output` | `reviewer` / `review_timestamp` |
| --- | --- | --- | --- | --- | --- |
| `pending` | `null` | `null` | `null` | `null` | `null` |
| `human_confirmed` | 必填，`role` 必须为 `persona` | 必填 | 必填并通过 schema 校验 | `true` / `false` | 必填 |
| `rejected` | 必填 | 必填 | `null` | `null` | 必填 |
| `unsupported` | 必填 | 必填 | `null` | `null` | 必填 |

**「空」一律指整个字段为 `null`，不是「保留一个所有子字段均为 `null` 的对象」。**

```json
"corrected_constraint": null          // 正确
"corrected_constraint": {"constraint_type": null, "…": null}   // 错误
```

后者会产生「对象存在，所以可能已经填过」的误判，校验和统计都要多一层判断。`owner` 与 `evidence` 同理。

第 6 节的模板里这三个字段展开写出子字段，只是为了说明结构；builder 生成 `pending` 记录时它们的值就是 `null`。

**builder 实际写出的 `pending` 记录长这样**，实现时照此固定，不留解释空间：

```json
"annotation": {
  "decision": "pending",
  "matches_rule_output": null,
  "owner": null,
  "corrected_constraint": null,
  "evidence": null,
  "reviewer": null,
  "review_timestamp": null,
  "note": null
}
```

审核后 `human_confirmed`（规则给了 `parent`，人工判定实为 `sibling`）：

```json
"annotation": {
  "decision": "human_confirmed",
  "matches_rule_output": false,
  "owner": {"role": "persona", "entity_name": "合成乙"},
  "corrected_constraint": {
    "constraint_type": "relationship",
    "subtype": null,
    "relation": "sibling",
    "status": "current",
    "subject": "合成丙",
    "value": null,
    "topic": null,
    "preferred_position": null
  },
  "evidence": {
    "occurrence_id": "occ:9f2c1a…（64 位 sha256）",
    "evidence_span": "大哥是合成丙"
  },
  "reviewer": "jiale",
  "review_timestamp": "2026-08-01T10:30:00+08:00",
  "note": null
}
```

审核后 `rejected`（owner 实为文本中的另一个实体）：

```json
"annotation": {
  "decision": "rejected",
  "matches_rule_output": null,
  "owner": {"role": "other", "entity_name": "合成丁"},
  "corrected_constraint": null,
  "evidence": {
    "occurrence_id": "occ:4b7e03…（64 位 sha256）",
    "evidence_span": "父亲是合成丁"
  },
  "reviewer": "jiale",
  "review_timestamp": "2026-08-01T10:31:00+08:00",
  "note": "该分句主语承接前句的其他实体，不是当前 persona"
}
```

注意 `corrected_constraint` 在 `human_confirmed` 下是**完整对象**、在 `rejected` 下是 `null`——不存在 `{}` 这种中间状态。`{}` 既不是「空」也不是「已填」，会让 validator 多一条分支，是本节要消除的歧义本身。`unsupported` 的形状与 `rejected` 相同，仅 `owner.role` 通常为 `persona`。

**`human_confirmed` 时 `owner.role` 必须是 `persona`。** 如果 owner 是别的实体，这条约束就不属于当前 persona，按定义应该是 `rejected` 而不是 `human_confirmed`。

`rejected` 的 `owner.role` 两种取值都合法：

- `role = "other"`：owner 属于文本中的其他实体（跨分句指代的典型情况）；
- `role = "persona"`：原文确实指向当前 persona，但无法形成有效约束。

`unsupported` 通常是 `role = "persona"`——信息确实属于当前角色，只是现有 schema 无法表达。

### 6.4 evidence 的校验规则

`evidence` 通过 `occurrence_id` 唯一回指到**当前候选**的一条 `source_occurrence`。索引只在该候选的 `source_occurrences` 内建立：

```python
occurrence_by_id = {o.occurrence_id(): o for o in source_occurrences}

assert len(occurrence_by_id) == len(source_occurrences)   # 候选内身份唯一，否则 fail-fast
assert evidence.occurrence_id in occurrence_by_id
assert evidence.evidence_span.strip()                     # 非空
assert evidence.evidence_span in occurrence_by_id[
    evidence.occurrence_id
].source_fact_text                                        # 精确子串
```

第一条断言最重要：一旦同一候选内出现重复的 `occurrence_id`，直接报错，**不允许退化成「取第一条」**。

后两条与 `layer1_5_types.validate_llm_output()` 对 `evidence_span` 的检查完全一致——空字符串是任何字符串的子串，所以必须单独拒空，否则 `"" in text` 会悄悄放过。同一个谓词因此可以同时校验人工标注和模型输出，两边结果可直接比对。

#### 明确禁止

- **不得按 `(record_uid, segment_index)` 定位。** 该二元组不保证唯一：同一 record 的两条不同 `source_fact_text` 可能在相同 `segment_index` 产出相同片段。
- **不得要求 `occurrence_id` 全局唯一。** 作用域只到单个候选的 `source_occurrences`。跨候选共享身份是数据的正常性质（固定输入下 5 组、12 条候选），把它当错误会误杀合法数据。
- **不得在找不到唯一项时取第一条。** 那会把本该 fail-fast 的来源歧义变成静默选择，且选择结果可能受输入顺序影响；人工 evidence 一旦错绑来源，后续校准、A3-L1.5 对比和结论追溯全部失真。
- **`evidence` 不得重复保存 `record_uid` 或 `segment_index`。** 这两项已经存在于被指向的 `source_occurrence` 里，在 evidence 中再存一份只会制造可能不一致的第二份定位信息。需要时从 `occurrence_by_id[evidence.occurrence_id]` 读。

### 6.5 `completed_decisions.json` 的批次绑定与阶段性覆盖

标注结果回写到 `completed_decisions.json`，由 **PR4** 摄入。该文件**必须在顶层绑定它所针对的批次**：

| 字段 | 含义 |
| --- | --- |
| `decision_schema_version` | 本文件声称自己遵循的 wire schema 版本 |
| `calibration_batch_version` | 所针对的批次版本 |
| `private_batch_bundle_sha256` | 该批次**私有 bundle** 的聚合摘要，定义见下 |
| `batch_bundle_digest_version` | 产生上述摘要的算法版本 |
| `covers_full_batch` | 是否覆盖整批 |
| `covered_candidate_count` | 本文件实际覆盖的唯一 candidate 数 |
| `batch_total_candidate_count` | 该批次的总条数 |

> **本表由六字段改为七字段（`2026-08-13`）。** 新增的是 `decision_schema_version`。
> [`#37`](a3_mc_pr3_serialization_contract.md) §5.1 早已要求 `preview.N` 的
> `source_decision_artifact` 暴露该字段，而本表原先没有它——PR4 便只能凭实现硬填
> `"a3_mc_completed_decisions_v0.1"`，该字段将在任何输入下都报同一个值，无法证明
> **本次实际摄入的文件是什么 schema**。这是 PR4 开工前发现的既有合同缺口修正，
> 不是 PR4 实现自行选择 schema。完整 authority chain 见
> [`a3_mc_pr4_decision_ingestion_contract.md`](a3_mc_pr4_decision_ingestion_contract.md) §1。

**没有这七个字段，一份 decision 文件无法证明自己是针对哪一批产生的。** 批次重生成后 candidate ID 可能整体变化，一份不带批次绑定的 decision 文件会静默地被套用到错误的批次上——每条 ID 都匹配不上，或者更糟，部分匹配上了。

#### 绑定对象是私有 bundle，不是公开 manifest

私有批次**由两个文件组成**（`data/characterbench/calibration/batch1.json` 与 `batch2.json`，见 5.2），因此不存在「该批次的那个 SHA」这种单数说法。「批次的 SHA」必须先定义成什么的摘要，否则 PR3 生成、PR4 摄入、`#23` sidecar 三处会各自选一个理解。

`batch_bundle_digest_v1` 定义（写进 decision 文件与 annotation 状态产物，随算法变更递增）：

```python
entries = [
    {"path": "batch1.json", "sha256": "…", "record_count": 58},
    {"path": "batch2.json", "sha256": "…", "record_count": 91},
]
payload = canonical_json(sorted(entries, key=lambda e: e["path"]))
private_batch_bundle_sha256 = sha256(payload.encode("utf-8")).hexdigest()
```

按 `path` 排序，摘要与文件枚举顺序无关；任一文件的任一字节变化都会改变该文件的 `sha256`，进而改变 bundle 摘要。

三条边界：

- **`completed_decisions.json` 不进 bundle。** 它是标注的产出，不是批次的组成部分。把它算进去会形成自引用：摄入一次就改变了它自己所绑定的摘要，此后任何摄入都失配。
- **公开的 `calibration_batch_v0.1.json` 不进 bundle，也不复用这个字段。** 它自身的 SHA 由 `#32` 的 `release_index.json` 或 detached sidecar 记录（见 7.2）。私有 bundle 摘要与公开 manifest 摘要是两个对象的两个值，共用一个字段名只会让「校验通过」失去含义。
- **摘要针对的是字节，不是记录数。** `record_count` 写进条目只为可读与交叉核对，不承担识别作用——它相同而内容不同的文件，`sha256` 仍然不同。

摄入时的校验：

```python
assert decisions.calibration_batch_version == batch.calibration_batch_version
assert decisions.batch_bundle_digest_version == "batch_bundle_digest_v1"
assert decisions.private_batch_bundle_sha256 == bundle_digest(batch.files)

decision_ids = [entry.mapping_candidate_id for entry in decisions.decisions]
decision_id_set = set(decision_ids)

# 私有批次的 records[] 是 envelope，不是裸 CalibrationRecord，必须穿过一层。
# 禁止按连续片段切分，也禁止解析 sampling_reason —— 组归属只能读稳定的
# selection_group 字段。
batch_id_set = {
    item["calibration_record"]["mapping_candidate_id"]
    for item in batch_payload["records"]
}

assert len(decision_ids) == len(decision_id_set)   # 同一 candidate 不得出现两条 decision
assert decision_id_set <= batch_id_set             # 不得混入其他批次的 candidate

assert decisions.covered_candidate_count == len(decision_id_set)
assert decisions.batch_total_candidate_count == len(batch_id_set)

assert decisions.covers_full_batch == (decision_id_set == batch_id_set)
```

> **数组键名订正（`2026-08-13`）：`decisions`，不是 `records`。** 本节原先写作
> `decisions.records`，与 `#24` 正文 JSON 示例的 `"decisions": []` 冲突，全仓各一处。
> 裁定保留 `decisions`：decision entry 只含 `mapping_candidate_id` + `annotation`，
> **不复制整条 `CalibrationRecord`**。若沿用 `records[]` 并携带 `rule_output` /
> `source_occurrences`，就会与私有批次形成两份机器事实且无法判定信谁；更危险的是
> `evidence_span` 对着被篡改的副本做子串校验必然通过——副本可以自己证明自己合法。
> 仓库内不存在任何 `completed_decisions.json`，无向后兼容成本，**不兼容两种键名**。
> 详见 [`a3_mc_pr4_decision_ingestion_contract.md`](a3_mc_pr4_decision_ingestion_contract.md) §0.1 / §3。

**覆盖必须按 ID 集合判定，不能只比数量。** 只比数量时，下面三种错误文件都会通过：把同一条 candidate 重复 149 次；混入其他批次的 candidate；漏掉一条正确 candidate 再用一条错误 candidate 补足数量。第三种最危险——它数量正确、`covers_full_batch` 为真、`pending` 归零，一路走到「最终完成」，而实际上有一条候选从未被人看过。

同时校验 envelope 的组归属与所在文件一致：

```python
BATCH1_GROUPS = {"batch1_context_dependent"}
BATCH2_GROUPS = {
    "batch2_persona_resolution_pending", "batch2_mr1", "batch2_mr2",
    "batch2_mr3", "batch2_mr4", "auto_control",
}

allowed = BATCH1_GROUPS if batch_payload["batch_id"] == "batch1" else BATCH2_GROUPS
assert all(item["selection_group"] in allowed for item in batch_payload["records"])
assert all(
    item["calibration_record"]["batch"] == batch_payload["batch_id"]
    for item in batch_payload["records"]
)
```

私有批次的完整 wrapper / envelope 结构见 [`a3_mc_pr3_serialization_contract.md`](a3_mc_pr3_serialization_contract.md) 第 2 章。

这组断言需要**私有批次在手**（candidate ID 集合不在公开 manifest 里，见 7.0），因此它属于 PR4 的摄入路径和持有私有批次的回归测试，不是公开可复算的检查。

**阶段性摄入是合法状态，不是错误。** `decisions.covers_full_batch = false` 时摄入照常成功，`source_annotation_complete` 保持 `false`；只有 `decisions.covers_full_batch = true` 且 `source_decision_counts.pending` 归零，才允许 `source_annotation_complete = true`。此处的 `covers_full_batch` **始终指 `completed_decisions.json` 的字段**，不是 annotation 顶层字段——annotation 产物只在 `source_decision_artifact` 里镜像它（见 7.2）。原设计只描述了「149 条全部审核完成后统一校验」这一条路径，实际标注会分多次进行，那条路径下中途没有任何可校验的中间状态。

#### decision 状态的两个适用域（`2026-08-13` 补正）

`#24` 的验收清单写「决策状态允许 `human_confirmed` / `rejected` / `unsupported` /
`pending`」，而同一 Issue 又把 `completed_decisions.json` 的 `completed` 定义为
「文件内每条记录都已完成审核」。两句话适用于**不同的域**，原文未区分：

```text
CalibrationRecord / HumanAnnotation 域（内存与私有批次）
    human_confirmed / rejected / unsupported / pending        ← 四态

           │ 人工完成审核后写入
           ▼

completed_decisions.json 的 decisions[] 域（摄入输入）
    human_confirmed / rejected / unsupported                  ← 仅三种终态
```

`pending` **不得显式写入** `completed_decisions.json`。未覆盖 candidate 由 PR4 按
「批次 candidate 集合 − `decisions[]` 覆盖集合」之差派生为 `pending`——这已经是
阶段性摄入的表达方式，不需要第二种。

**这不改变 PR2 的模型：`AnnotationDecision` 四个成员一个不删。** 批次初始记录必须
能表达 `pending`（`HumanAnnotation.pending()` 与冻结的 8 键 wire shape 都需要它）。

该分层同时消掉一个畸形状态：若允许 `pending` 进入文件，就可能出现
`covers_full_batch = true`（集合确实覆盖整批）而 `source_annotation_complete = false`
（存在未审条目）——「集合说全覆盖、decision 自己又说尚未审核」。分层之后
`covers_full_batch` 与 `source_annotation_complete` 恒等，见
[`a3_mc_pr4_decision_ingestion_contract.md`](a3_mc_pr4_decision_ingestion_contract.md) §5.5。

> **门禁必须独立。** 实测 `validation.py:113-119` 对 `decision is PENDING` 且七个
> 人工字段全为 `null` 的记录**提前 return `[]`**，即格式良好的 `pending` 会完整
> 通过 PR2 校验。因此摄入侧不能依赖"喂给现有 validator 会失败"，必须有自己的
> terminal-decision 断言与诊断，否则最可能出现的真实错误文件（从批次模板导出、
> 只填了一部分）会被静默接受。

### 6.6 `human_confirmed` 由谁产生

`human_confirmed` **由本 Issue 的人工审核产生**，写入 `completed_decisions.json`，经 **PR4** 摄入后成为下游可用的确认结果。

**`#10`（A3-L2）不重复标注。** 它消费 PR4 摄入后的确认结果，只有 `human_confirmed` 的约束才进入 P 候选流程。#10 不得自行把未确认的约束当作已确认——否则「规则改了」和「人的判断变了」在事后无法区分，而这正是校准集存在的意义。

与 `#23`（A3-L1.5 人工评估）的时序：

```text
PR3  生成私有批次 + 批次 manifest + preview.0（全部 pending）
  ↓
sidecar  #23 在批次之外记录 L1.5 评估所需的附加字段
  ↓
人工审核  产生 completed_decisions.json
  ↓
PR4  摄入，产出新的 preview.N（或 final），human_confirmed 对下游可用
```

`#23` 的 sidecar **不写回批次正文**。批次一旦生成即冻结，任何写回都会改变 `batch1.json` / `batch2.json` 的字节，从而让 `private_batch_bundle_sha256` 失效，进而让所有已产生的 decision 文件失配。sidecar 自身也按 `calibration_batch_version` + `private_batch_bundle_sha256` 绑定批次，绑定方式与 decision 文件一致。

## 7. 公开 manifest

`manifests/calibration_batch_v0.1.json`：

```json
{
  "calibration_schema_version": "a3_mc_calibration_v0.2",
  "calibration_batch_version": "a3_mc_batch_v0.1",

  "github_issues": [24],

  "input_sha256": "08044c9c...d3a1",
  "layer1_rule_version": "4.1",
  "mapping_pipeline_version": "4.17",
  "mapping_eligibility_version": "a3_in_v1",
  "mapping_eligibility_record_schema_version": "a1_mapping_eligibility_v0.1",
  "mapping_risk_schema_version": "a3_mc_v0.1",

  "selection_algorithm_version": "semantic_group_round_robin_v1",
  "candidate_id_digest_version": "candidate_id_digest_v1",
  "artifact_serialization_version": "calibration_artifact_json_bytes_v1",
  "batch_bundle_digest_version": "batch_bundle_digest_v1",

  "all_mr0_count": 92,
  "total_count": 149,

  "batch_files": [
    {"path": "batch1.json", "sha256": "<64 位小写十六进制>", "record_count": 58},
    {"path": "batch2.json", "sha256": "<64 位小写十六进制>", "record_count": 91}
  ],

  "private_batch_bundle_sha256": "<64 位小写十六进制>",

  "selection_groups": { /* 见下方统一结构，七组字段完全一致 */ },

  "occurrence_count_distribution": {"1": 1803, "2": 79},
  "max_occurrence_count": 2,

  "contains_source_text": false,
  "private_payload_location": "data/characterbench/calibration/"
}
```

按 selection group 而不是按 batch 组织，是因为只给出 batch 级统计时，无法从公开 manifest 判断 Batch 2 的构成里哪些来自 persona resolution core、哪些来自 MR1-MR4、哪些来自 auto control。按组组织后，公开 manifest 自身就能验证：选择规则、每层规模、组覆盖、persona 多样性、是否进入第二轮。

**`calibration_schema_version` 从 `a3_mc_calibration_v0.1` 升到 `v0.2`。** 本轮新增了必填的批次 wrapper、record envelope、`batch_files`、bundle 摘要与更严格的 schema 语义（精确类型、flags 规范序列、candidate ID 格式校验），必填字段集合已经改变，继续冒用 `v0.1` 会让消费方无法区分两种结构。**原有字段一项未删**——这是加法，不是替换。

`calibration_batch_version` 仍从 `a3_mc_batch_v0.1` 开始：第一份真实批次尚未生成。文件名保持 `calibration_batch_v0.1.json`，因为**文件名跟随批次版本，不跟随 schema 版本**。

`batch_files[]` 的三个字段正好就是 `batch_bundle_digest_v1` 的输入，实现时不得从其他隐含状态另拼一份 entries——否则 manifest 展示的内容与实际参与摘要的输入会分叉。

字节级算法（`calibration_artifact_json_bytes_v1`、`batch_bundle_digest_v1`、`candidate_id_digest_v1` 的完整定义与版本递增矩阵）见 [`a3_mc_pr3_serialization_contract.md`](a3_mc_pr3_serialization_contract.md)。

### 7.0 公开 manifest 不保存 candidate ID 列表

**公开 manifest 不含完整 candidate ID 列表，也不含逐 candidate 哈希。** 每组只给出计数和一个**聚合摘要**。

原设计给每个 selection group 存 `candidate_ids: ["cand:...", ...]`，理由是「公开 manifest 自身就能与私有批次逐条比对」。这个理由不成立：

- CharacterBench 候选集对任何拿到原始数据的人都是可枚举的。公开一组 candidate ID，等于公开「这些具体条目被选进了人工校准集」——**成员关系本身就是要保护的信息**，而不只是原文。
- 换成逐 candidate 哈希没有任何改善：持有完整候选集的人可以对每个 ID 逐一求哈希再做匹配，防护强度为零。
- **candidate ID 本身就含角色名明文。** `_slugify_persona_id()` 只做去空白和非字词字符替换，中日韩字符在白名单内，角色名逐字保留在 `persona_id` 里，而 `mapping_candidate_id` 是 `cand:{persona_id}:{digest}`：

  ```text
  cand:persona_EXAMPLE_aaaaaa:0000000000000000
  cand:persona_SAMPLE_bbbbbb:1111111111111111
  ```

  因此公开这批 candidate ID **等于公开 CharacterBench 的角色名单**，与 5.2 的许可判断直接冲突。这一条不需要「对方持有原始数据」这个前提，前两条需要——所以它是三条里门槛最低、最先生效的。也不能靠改 ID 方案绕开：那会让 34 条冻结审计记录和整个 v4.17 基线失效，是明确的非目标。

**聚合摘要**则不同：它是对整组 ID 集合的一次哈希，要匹配就必须先猜中完整子集，组合空间上不可行；而持有私有批次的人可以直接重算并比对，完整性验证能力不受影响。

`candidate_id_digest_v1` 定义（算法名；写进 manifest 顶层的**字段名**是 `candidate_id_digest`，**版本字段**是 `candidate_id_digest_version`，三者不是一回事）：

```python
def candidate_id_digest_v1(candidate_ids: Collection[str]) -> str:
    payload = "\n".join(sorted(candidate_ids))          # 码位升序，与插入顺序无关
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
```

> **本节代码只定义「已通过合法输入校验的 candidate ID 集合」上的摘要变换，不定义合法输入域。**
> 完整输入域、重复拒绝与 candidate ID shape validation 以
> [`a3_mc_pr3_serialization_contract.md`](a3_mc_pr3_serialization_contract.md) §1.3 为准：
>
> ```text
> candidate IDs 唯一（拒绝重复，不静默去重）
>   → 每个 ID 通过 parse_mapping_candidate_id()
>   → Unicode 码位排序
>   → "\n".join(...)
>   → UTF-8
>   → SHA-256
> ```
>
> **不得把本节简写解读为「接受任意字符串 iterable」。** 缺形状校验时存在已实测的真实碰撞：
> `["a", "b"]` 与 `["a\nb"]` 的 payload 都是 `b"a\nb"`，摘要完全相同。合法输入域不是可省略的
> 实现细节，它是摘要正确性的前提。签名用 `Collection[str]` 而非 `AbstractSet[str]`，正是为了
> 让重复输入能被拒绝而不是被调用方悄悄 `set()` 掉。

**代价要说清楚：** 去掉 ID 列表后，「七组两两不相交」这条不变量**不再能从公开 manifest 自证**。它下沉为 builder 内部断言（第 8 节）和持有私有批次的回归测试。这是隐私边界带来的真实损失，不要假装公开 manifest 仍然具备该能力。

### 7.1 selection group 的统一结构

**七组的字段集合完全一致，不适用的字段显式写 `null`，不得省略。** 省略字段会让消费方无法区分「不适用」和「忘了写」。

| 字段 | 含义 |
| --- | --- |
| `batch` | 该组属于哪一批（`batch1` / `batch2`） |
| `diversity_key` | 多样性键的**字段名**；全量组为 `null` |
| `target_rule` | `all` / `all_remaining_mr0` / `one_per_group` / `two_per_group` / `one_per_group_then_fill_to(N)` |
| `population_count` | 该层候选总数（抽样前） |
| `semantic_group_count` | 语义组数；全量组为 `null` |
| `selected_count` | 实际选中条数 |
| `selected_unique_persona_count` | 选中候选覆盖的不同 persona 数 |
| `second_round_used` | 是否进入第二轮补齐 |
| `candidate_id_digest` | 该组 candidate ID 集合的聚合摘要（见 7.0），**不是 ID 列表** |

**`batch` 是本轮新增的第九个字段。** 加它的唯一理由是 `auto_control`：它属于 Batch 2（builder 中显式设为 `"batch2"`），但组名没有 `batch2_` 前缀，而私有文件的 `batch_id` 对公开 manifest 的消费方不可见。没有这个字段，公开消费方**无法判断 `auto_control` 的批次归属**。不改已合并的组名（`SELECTION_GROUP_ORDER` 是冻结名单），也不把七组嵌进 batch 对象，加一个字段是代价最小的修法。

当前固定输入下的完整实测值。原先标注「运行时」的四项已由 `build_calibration_core()` 实跑填实，不再留占位：

| group | batch | diversity_key | target_rule | population | groups | selected | unique_persona | 2nd round |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `batch1_context_dependent` | `batch1` | `null` | `all` | 58 | `null` | 58 | **29** | false |
| `batch2_persona_resolution_pending` | `batch2` | `null` | `all_remaining_mr0` | 34 | `null` | 34 | **3** | false |
| `batch2_mr1` | `batch2` | `relation` | `one_per_group` | 244 | 17 | 17 | **17** | false |
| `batch2_mr2` | `batch2` | `source_domain` | `one_per_group` | 983 | 10 | 10 | **10** | false |
| `batch2_mr3` | `batch2` | `subtype_candidate` | `two_per_group` | 469 | 5 | 10 | **5** | true |
| `batch2_mr4` | `batch2` | `source_domain` | `one_per_group_then_fill_to(10)` | 60 | 7 | 10 | **10** | true |
| `auto_control` | `batch2` | `relation` | `one_per_group` | 34 | 10 | 10 | **8** | false |

七个键的插入顺序即 `SELECTION_GROUP_ORDER`，`selected_count` 合计 149（batch1 = 58，batch2 = 91）。

> **适用范围声明（固定数字只绑定 bot_test）**
>
> 上表中的 92、58、34、149、七组 population / selected / unique-persona 统计以及 `auto_control = 10`，**仅绑定 `attribute_consistency_bot_test.json` 经当前预处理后形成的、具有上述 `input_sha256` 的固定输入**。它们不是 CharacterBench 任意文件或任意子源的通用产出保证。
>
> 更换输入文件、数据源或 dataset version 后，**必须重新执行风险统计和抽样可行性评估，并发布新的 `calibration_batch_version`**；不得沿用本批次的七组数量。
>
> **某组无法构造时，应先判断数据构成和合同适用范围是否变化，不得默认归因于抽样器缺陷。** 七组设计对混合来源成立，不等于对任意单一子源都能构造出全部七组。

完整写法，以 MR4 为例：

```json
"batch2_mr4": {
  "batch": "batch2",
  "diversity_key": "source_domain",
  "target_rule": "one_per_group_then_fill_to(10)",
  "population_count": 60,
  "semantic_group_count": 7,
  "selected_count": 10,
  "selected_unique_persona_count": 10,
  "second_round_used": true,
  "candidate_id_digest": "3f2a…（64 位十六进制）"
}
```

全量组以 batch1 为例：

```json
"batch1_context_dependent": {
  "batch": "batch1",
  "diversity_key": null,
  "target_rule": "all",
  "population_count": 58,
  "semantic_group_count": null,
  "selected_count": 58,
  "selected_unique_persona_count": 29,
  "second_round_used": false,
  "candidate_id_digest": "9c81…（64 位十六进制）"
}
```

**`selection_groups` 保持对象、以组名为键，不改成数组。** 改数组后组名会同时存在于数组元素的字段和文档描述两处，产生双重事实源——「对象键是 `auto_control`、内部字段却写成别的值」正是这类结构最典型的失败。`sort_keys=False` 下七个对象键的插入顺序直接按 `SELECTION_GROUP_ORDER` 冻结，数组能提供的顺序保证它同样具备。

`auto_control` 的 `population_count` 是**排除 MR0 core 之后**的池子大小（见 3.3），当前实测为 34——因为当前 `auto_mapped ∩ MR0 = 0`，与完整审计池同值。

**`batch2_persona_resolution_pending` 的 34 条只来自 3 个 persona。** 这不是抽样问题——`persona_resolution_pending` 源于角色同名冲突，少数角色会带来大量候选。标注这一组时实际是在裁决 **3 组同名冲突**，一旦某组判定为「应合并」或「应拆分」，该 persona 下的全部候选会同时定性。README 应提示标注人按 persona 分组处理，而不是逐条独立判断。

**公开 manifest 不得加入**：完整 candidate ID 列表、逐 candidate 哈希、evidence span、原文摘要、人物关系内容、任何可还原原文的拼接字段。`diversity_key` 记录的是**字段名**（如 `"relation"`），不是取值——取值分布如 `身份背景 / 社会关系` 属于 CharacterBench 的 domain 词表，不进公开 manifest。

该边界与 `#32`（发布 manifest 哈希自动生成与一致性门禁）冻结的隐私边界一致，两处不得分叉。

### 7.2 批次 manifest 冻结，标注状态另出产物

**批次 manifest 与私有批次 bundle 均为冻结产物。** annotation 状态产物通过 `calibration_batch_version` 和 `private_batch_bundle_sha256` 绑定**私有批次**；公开 manifest 自身的 SHA 由 `#32` 的外部载体记录（`release_index.json` 或 detached sidecar），不复用同一个字段。

两者生成后都不原地覆盖。就地改写公开 manifest 会一次性造成四个后果：原 SHA 失效；已发布的历史状态被无声覆盖；外部 release index 或 detached sidecar 无法判断记录的 SHA 对应哪一次状态；58 条完成、92 条完成、149 条完成这些中间状态全部不可追溯。改写私有批次则直接使 `private_batch_bundle_sha256` 失效，让已产生的全部 decision 文件失配。

因此把「批次构成」和「标注进度」拆成两类产物：

```text
manifests/
├── calibration_batch_v0.1.json                   # PR3 生成后冻结，SHA 永不变化
├── calibration_annotation_v0.1-preview.0.json    # PR3 生成，全部 pending 的 t=0 状态
├── calibration_annotation_v0.1-preview.1.json    # PR4 第一次摄入
├── calibration_annotation_v0.1-preview.2.json    # PR4 第二次摄入
└── calibration_annotation_v0.1-final.json        # source_decision_artifact.covers_full_batch=true
                                                  # 且 source_decision_counts.pending=0
```

规则：

- **批次 manifest 不含任何标注状态字段**，只描述选择结构（第 7 节全部内容）。把语义会随时间变化的字段放进一个声称冻结的产物，正是本节要消除的缺陷本身。
- **annotation 状态产物顶层只保存 `source_annotation_complete` 与 `source_decision_counts`**，每份顶层携带 `calibration_batch_version` 与 `private_batch_bundle_sha256` 与私有批次绑定，绑定方式与 `completed_decisions.json` 完全一致（见 6.5）。
- **`covers_full_batch` 与 `covered_candidate_count` 属于 `completed_decisions.json`**（见 6.5 的七字段绑定表），在 annotation 状态产物里**只以嵌套的 `source_decision_artifact` 形式镜像**，preview.0 该字段为 `null`（尚未摄入任何 decision）。两者不得提到 annotation 顶层：顶层描述整批状态（恒为 149 条），`covers_full_batch` 描述单份输入文件的覆盖范围（可以只有 58 条），共用一个顶层名字会让这两种语义无法区分。字节级 schema 与键序见 [`a3_mc_pr3_serialization_contract.md`](a3_mc_pr3_serialization_contract.md) 第 5 章。
- **每次摄入产出新的一份，不修改任何已存在的一份。** 已发布的 preview 与批次 manifest 一样是冻结产物。
- **当前状态一律以最新一份 annotation 状态产物为准**，批次 manifest 不表达标注进度，不存在「读到旧数字」的歧义。
- **`-final` 唯一**，且只能在 `source_decision_artifact.covers_full_batch = true` 且 `source_decision_counts.pending == 0` 时产生。
- 批次内容若需变化（重新抽样、输入更新），**递增批次版本号到 `v0.2`，不覆盖 `v0.1`**。
- 每一份产物的 SHA 由外部载体记录，见 `#32`——产物自身不保存自己的哈希。

`#23` 的 sidecar 同样不写回批次正文，理由相同（见 6.6）。

## 8. Builder 的不变量断言

builder 内部**只断言结构不变量**，不写死具体数字——否则 A1 输入或规则一变，builder 会炸在最需要重跑校准集的时刻：

```python
assert batch1_ids == context_dependent_ids
assert batch1_mr0_ids | batch2_mr0_ids == all_mr0_ids
assert not (batch1_mr0_ids & batch2_mr0_ids)
assert batch2_mr0_ids == persona_resolution_pending_ids - context_dependent_ids

# 全部七个 selection group 两两不重叠。
# 断言对象是 builder 内存中的选择结果，不是公开 manifest——manifest 只留
# 聚合摘要（见 7.0），无法从外部复算这条不变量。
for a, b in itertools.combinations(selection_groups.values(), 2):
    assert not (a.candidate_ids & b.candidate_ids)

# auto 对照从完整审计池出发，排除 MR0 core
assert auto_control_ids <= ({c.mapping_candidate_id for c in audit_pool} - all_mr0_ids)

# one_per_group 的层必须全覆盖语义组
assert {group_key(c) for c in mr1_sample} == set(mr1_groups)
```

固定数字只写进绑定 input SHA 的 manifest，并在固定数据集回归测试中验证：

```python
assert input_sha256 == EXPECTED_INPUT_SHA256
assert counts == {
    "all_mr0": 92, "context_dependent": 58,
    "persona_resolution_pending": 35, "both": 1,
    "batch1": 58, "batch2_mr0": 34,
}
```

这样输入更新后：builder 仍能正常工作，固定基线测试提示 manifest 需要更新，合法的数据变化不会被误判为算法错误。

## 9. 测试要求

| # | 测试 |
| --- | --- |
| 1 | `source_occurrences` 在保守聚合前捕获单来源状态 |
| 2 | occurrence 排序与输入顺序无关 |
| 3 | 正序/倒序输入产生相同的校准批次 |
| 4 | 五个现有扁平列表可由 `source_occurrences` 投影得到 |
| 5 | 多来源候选能够定位导致降级的具体来源 |
| 6 | `MappingCandidate.to_dict()` 不包含 `source_occurrences` |
| 7 | `layer1_candidates.json` / `.csv` 字段集合不变 |
| 8 | `candidate_id` 与 `dedup_key()` 不变 |
| 9 | 固定输入下主产物仍与 v4.17 基线一致 |
| 10 | 每层抽样覆盖全部语义组（MR1 全 17 种 relation、MR2 全 10 个 domain、auto 全 10 种 relation） |
| 11 | 语义组内 persona 全被占用时仍出样本（组覆盖优先于 persona 多样性） |
| 12 | 第二轮补齐按组内剩余数降序，不按键字典序 |
| 13 | batch1 ∪ batch2 覆盖全部 MR0 且两批不相交 |
| 14 | 公开 manifest 不含任何原文字段，也不含 candidate ID 列表或逐 candidate 哈希 |
| 15 | 所有 selection group 的 candidate ID 两两不重叠（对 builder 内存结果断言） |
| 16 | auto control 来自完整 audit pool，但不重复已进入 MR0 core 的候选 |
| 17 | 四种 decision 的字段状态约束（`corrected_constraint` 必填/必空、`matches_rule_output` 仅 `human_confirmed` 非空） |
| 18 | `corrected_constraint` 能表达 identity_fact / relationship / value_boundary 三类结果 |
| 19 | `run_layer1` 与 calibration builder 使用同一共享映射链，得到完全相同的 MR 集合 |
| 20 | manifest 各 selection group 的计数与 `candidate_id_digest` 可由私有 batch 复算得出，逐项一致 |
| 21 | `used_persona_ids` 每层重置——同一 persona 可以在不同层各被抽中一次 |
| 22 | `evidence_span` 校验与 `layer1_5_types.validate_llm_output()` 同规则（非空、精确子串） |
| 23 | 七个 selection group 的字段集合完全一致，不适用项为 `null` 而非缺失 |
| 24 | `sum(source_decision_counts.values()) == total_count`，且 `source_annotation_complete == (pending == 0)`——派生而非硬编码 |
| 25 | `evidence.occurrence_id` 在当前候选的 `source_occurrences` 中唯一命中；候选内出现重复 `occurrence_id` 时直接 fail-fast，不存在「取第一条」兜底 |
| 26 | `candidate_id_digest` 与 ID 插入顺序无关，且任一 ID 变动都会使摘要改变 |
| 27 | `completed_decisions.json` 的 `calibration_batch_version` / `private_batch_bundle_sha256` 与目标批次不符时摄入必须失败 |
| 28 | `decisions.covers_full_batch = false` 的阶段性摄入成功，且 `source_annotation_complete` 保持 `false`，未覆盖候选计为 `pending`；该值只镜像进 `source_decision_artifact`，annotation 顶层不得出现 |
| 29 | `decisions.covered_candidate_count` 与实际唯一 candidate 数不符时摄入必须失败 |
| 30 | decision 文件中同一 `mapping_candidate_id` 出现两次时摄入必须失败 |
| 31 | decision 文件混入不属于该批次的 `mapping_candidate_id` 时摄入必须失败 |
| 32 | 条数等于批次总数、但 ID 集合不等于批次全集时摄入必须失败（漏一条 + 补一条错的） |
| 33 | PR4 摄入后批次 manifest 字节不变（SHA 不变），标注状态写入新的 annotation 产物 |
| 34 | 任意修改 `batch1.json` 或 `batch2.json`，`private_batch_bundle_sha256` 均必须变化，且旧 decision 文件摄入必须失败 |
| 35 | `private_batch_bundle_sha256` 与 bundle 内文件的枚举顺序无关 |

第 4 条把已实测的「1882 条零不一致」固化为通用单元测试：

```python
assert sorted({o.record_uid for o in occ}) == c.source_record_uids
assert sorted({o.source_domain for o in occ}) == c.source_domains
assert sorted({o.annotation_score for o in occ if o.annotation_score is not None}) == c.source_annotation_scores
assert sorted({o.source_fact_text for o in occ if o.source_fact_text}) == c.source_fact_texts
assert sorted({o.segment_index for o in occ}) == c.segment_indices
```

## 10. 非目标

- 不根据 annotation score 选择映射样本；
- 不完成正式 P 快照发布（属 `#10` A3-L2）——`#10` 消费 PR4 摄入后的 `human_confirmed`，不重复标注（见 6.6）；
- 不修改 A3-L1 的 constraint 抽取规则或 candidate ID 规则；
- 不修改 `layer1_candidates.json` / `.csv` 字段契约；
- 不弃用五个扁平来源列表；
- 不新增 `layer1_source_occurrences.json`（触发条件见 4.5）；
- 不做实体消解：`owner.entity_name` 是给人读的名字，不解析成 entity_id；
- 不处理 A3-L1 已有产物的跨平台字节确定性（属 `#35`），也不处理 manifest 哈希自动生成及一致性门禁（属 `#32`，排在 PR3 冻结产物合同之后）。

  **原文「跨平台 LF 已由 `#31` 完成」是错误的，已删除。** `#31` 只改了 `.gitattributes`、`.gitignore` 和 `pr-path-check.yml`，约束的是 **Git 对仓库源文件**的 checkout / commit 行尾规范化；它不约束 **Python 运行时以文本模式写出的文件**。

  三条责任线各管各的，这才是本段要保留的东西：

  ```text
  #31    Git 对仓库源文件的 checkout / commit 行尾规范化
  #35    A3-L1 运行时 JSON 产物的落盘字节         characterbench_pipeline_json_bytes_v1
  本轮    A3-MC 校准产物的落盘字节                calibration_artifact_json_bytes_v1
  ```

  **`#35` 已解决（历史时态）：** A3-L1 曾因 `run_layer1.py` 用 `Path.write_text()` 产生平台相关字节——Windows 把 `\n` 翻成 `\r\n`、Linux 不翻，同一 payload 跨平台字节不同。该问题已由 `#35` 修复并于 2026-08-05 关闭，当前经 `evaluation/characterbench/artifact_io.py` 的 `write_characterbench_pipeline_json_v1` 落盘。**本段保留责任边界，不再描述已不存在的实现状态。**

  A3-MC 自身的产物字节确定性由本 Issue 的 `calibration_artifact_json_bytes_v1` 负责，与 `#35` 的 A3-L1 序列化器**版本独立、实现不共用**：A3-L1 产物已有冻结的发布审计记录，两者合并会一次性改变两条链的字节。详见 [`a3_mc_pr3_serialization_contract.md`](a3_mc_pr3_serialization_contract.md) 第 13 章。
