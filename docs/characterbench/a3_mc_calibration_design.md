# A3-MC 人工校准集设计（Issue #24 第二阶段）

## 1. 范围与阶段边界

`#24` 分两个阶段：

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 第一阶段 | 映射风险 schema（MR0-MR5）与发布审计池解耦 | PR #27，`feature/issue-24-mapping-risk-tier` |
| 第二阶段 | 两批人工校准集 | 本文，`feature/issue-24-calibration-set` |

本文只覆盖第二阶段。

本阶段**不改动** A3-L1 的抽取规则、`dedup_key()`、`mapping_candidate_id` 生成规则、`mapping_status` 判定，也不改动 `layer1_candidates.json` / `.csv` 的字段契约。

### 1.1 `#24` 的关闭条件

**代码合并不是关闭条件。** builder 的初始输出是 149 条 `decision="pending"` 的空模板，合并实现 PR 只意味着「能生成校准集」，不意味着「校准完成」。

`#24` 仅在以下条件**全部**满足后关闭：

1. builder、schema 和测试合入；
2. 固定输入生成 Batch 1 / Batch 2；
3. 149 条记录全部完成审核，不再存在 `pending`；
4. `completed_decisions.json` 通过 schema 与集合完整性校验；
5. 公开 manifest 的 candidate ID、计数和 decision 统计与私有结果一致。

公开 manifest 从 builder 生成时就带这两个字段，随标注进度更新。

builder 初始状态：

```json
{
  "annotation_complete": false,
  "decision_counts": {
    "human_confirmed": 0, "rejected": 0, "unsupported": 0, "pending": 149
  }
}
```

人工审核完成状态：`pending` 归零，其余三项由 `completed_decisions.json` 统计得出，三者之和等于 `total_count`。

两条不变量：

```python
assert sum(decision_counts.values()) == total_count
assert annotation_complete == (decision_counts["pending"] == 0)
```

decision 统计不暴露 CharacterBench 原文。

## 2. 固定数据基线

本文全部数量绑定以下输入：

```text
input_sha256   = e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f
input_records  = 250
candidates     = 1899
auto_mapped    = 34
needs_review   = 1865

MR0=92  MR1=247  MR2=994  MR3=472  MR4=60  MR5=34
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

Batch 1 同时作为 `#23` A3-L1.5 的主要人工评估集。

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
occurrence 数分布   {1: 1820, 2: 79}     最大值 2
occurrence 总条数   1978
五个扁平列表可由 source_occurrences 完全推导   True（1899 条零不一致）

candidates.json  当前 3,337,622 B
                 全量加字段后 4,424,281 B  (+33%)
```

**1820/1899 = 95.8% 的候选只有一个 occurrence**，其 `source_occurrences` 会是单元素数组，逐字重复顶层已有字段。为一个消费方让主产物涨 33%、其中绝大部分是冗余复制，不划算。

因此：**`source_occurrences` 只存在于 `MappingCandidate` 的内存对象中，不进入 `to_dict()`，不进入 A3-L1 主产物。**

后果：

- `layer1_candidates.json` / `.csv` 契约不变；
- v4.15 manifest、34 条冻结审计记录、已有 SHA 全部不需要重算；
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

排序键：`(record_uid, segment_index, raw_fact_text)`，保证与输入顺序无关。

`mapping_confidence`、`mapping_status`、`context_dependent` 三项是**聚合前的单来源值**，这是该字段最主要的价值：`_dedup()` 的保守聚合会把合并候选降级到最差来源的水平，但结论里看不出是哪个来源拖的。有了这三项，标注人能直接定位「这条候选降级成 needs_review 是因为来源 B 是跨分句指代」。

`mapping_method` 无条件加入，不留「有差异才加」的条件分支：`mapping_status` 和 `mapping_confidence` 的来源解释离不开 method；当前即使各来源无差异，规则变化后也可能出现；它只存在于内存和私有校准正文，不影响主产物体积或 SHA。现在加入比以后升级私有 schema 便宜。

`semantic_support_review_pending` 同理：`_dedup()` 对它执行 `any(...)` 聚合，不在 occurrence 里保留就无法判断是哪个来源触发的 pending。

`annotation_score` 与 `semantic_support_review_pending` **只用于来源展示与追溯，不参与校准样本选择**，因此不违反 `#24` 非目标。

不加入 `mapping_reason`：上述字段已足以解释哪个来源导致保守降级，过长的 reason 只会增加批次正文噪声。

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

evaluation/characterbench/calibration/
├── README.md                    # 标注协议、各层判断要点、MR4 分布说明
├── schema.py                    # CalibrationRecord / HumanAnnotation / AnnotationDecision
├── build_calibration_set.py     # builder
└── manifests/
    └── calibration_v0.1.json    # 不含原文的公开 manifest
```

配套测试：`tests/evaluation/characterbench/calibration/`。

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
      "record_uid": null,
      "segment_index": null,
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
  "owner": {"role": "persona", "entity_name": "风惜云"},
  "corrected_constraint": {
    "constraint_type": "relationship",
    "subtype": null,
    "relation": "sibling",
    "status": "current",
    "subject": "风写月",
    "value": null,
    "topic": null,
    "preferred_position": null
  },
  "evidence": {
    "record_uid": "3cf5c04087ca",
    "segment_index": 1,
    "evidence_span": "大哥是风写月"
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
  "owner": {"role": "other", "entity_name": "风行涛"},
  "corrected_constraint": null,
  "evidence": {
    "record_uid": "3cf5c04087ca",
    "segment_index": 1,
    "evidence_span": "父亲是风行涛"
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

`evidence` 三元组必须能唯一定位到一条 `source_occurrence`：

```python
assert evidence.record_uid
assert evidence.segment_index is not None
matched = [o for o in source_occurrences
           if o.record_uid == evidence.record_uid
           and o.segment_index == evidence.segment_index]
assert len(matched) == 1                                  # 唯一定位
assert evidence.evidence_span.strip()                     # 非空
assert evidence.evidence_span in matched[0].source_fact_text   # 精确子串
```

后两条与 `layer1_5_types.validate_llm_output()` 对 `evidence_span` 的检查完全一致——空字符串是任何字符串的子串，所以必须单独拒空，否则 `"" in text` 会悄悄放过。同一个谓词因此可以同时校验人工标注和模型输出，两边结果可直接比对。


## 7. 公开 manifest

`manifests/calibration_v0.1.json`：

```json
{
  "calibration_schema_version": "a3_mc_calibration_v0.1",
  "github_issues": [24],
  "input_sha256": "e24c9256...4899f",
  "layer1_rule_version": "4.1",
  "mapping_pipeline_version": "4.15",
  "mapping_risk_schema_version": "a3_mc_v0.1",

  "selection_algorithm_version": "semantic_group_round_robin_v1",
  "all_mr0_count": 92,
  "total_count": 149,

  "selection_groups": { /* 见下方统一结构，七组字段完全一致 */ },

  "occurrence_count_distribution": {"1": 1820, "2": 79},
  "max_occurrence_count": 2,

  "contains_source_text": false,
  "private_payload_location": "data/characterbench/calibration/"
}
```

按 selection group 而不是按 batch 保存 ID，是因为只存 `batch1_candidate_ids` / `batch2_candidate_ids` 时，无法从公开 manifest 判断 Batch 2 里某个 ID 属于 persona resolution core 还是 MR1-MR4 还是 auto control。按组保存后，公开 manifest 自身就能验证：选择规则、每层 ID、组覆盖、persona 多样性、是否进入第二轮、数量是否与私有批次一致。

### 7.1 selection group 的统一结构

**七组的字段集合完全一致，不适用的字段显式写 `null`，不得省略。** 省略字段会让消费方无法区分「不适用」和「忘了写」。

| 字段 | 含义 |
| --- | --- |
| `diversity_key` | 多样性键的**字段名**；全量组为 `null` |
| `target_rule` | `all` / `all_remaining_mr0` / `one_per_group` / `two_per_group` / `one_per_group_then_fill_to(N)` |
| `population_count` | 该层候选总数（抽样前） |
| `semantic_group_count` | 语义组数；全量组为 `null` |
| `selected_count` | 实际选中条数 |
| `selected_unique_persona_count` | 选中候选覆盖的不同 persona 数 |
| `second_round_used` | 是否进入第二轮补齐 |
| `candidate_ids` | 该组的 candidate ID 列表 |

当前固定输入下的实测值（`selected_unique_persona_count` 与 `second_round_used` 中标注「运行时」的项由 builder 实际运行填写，**不预设**）：

| group | diversity_key | target_rule | population | groups | selected | unique_persona | 2nd round |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `batch1_context_dependent` | `null` | `all` | 58 | `null` | 58 | **29** | false |
| `batch2_persona_resolution_pending` | `null` | `all_remaining_mr0` | 34 | `null` | 34 | **3** | false |
| `batch2_mr1` | `relation` | `one_per_group` | 247 | 17 | 17 | 运行时 | false |
| `batch2_mr2` | `source_domain` | `one_per_group` | 994 | 10 | 10 | 运行时 | false |
| `batch2_mr3` | `subtype_candidate` | `two_per_group` | 472 | 5 | 10 | 运行时 | true |
| `batch2_mr4` | `source_domain` | `one_per_group_then_fill_to(10)` | 60 | 7 | 10 | 运行时 | true |
| `auto_control` | `relation` | `one_per_group` | 34 | 10 | 10 | 运行时 | false |

完整写法，以 MR4 为例：

```json
"batch2_mr4": {
  "diversity_key": "source_domain",
  "target_rule": "one_per_group_then_fill_to(10)",
  "population_count": 60,
  "semantic_group_count": 7,
  "selected_count": 10,
  "selected_unique_persona_count": 10,
  "second_round_used": true,
  "candidate_ids": ["cand:..."]
}
```

全量组以 batch1 为例：

```json
"batch1_context_dependent": {
  "diversity_key": null,
  "target_rule": "all",
  "population_count": 58,
  "semantic_group_count": null,
  "selected_count": 58,
  "selected_unique_persona_count": 29,
  "second_round_used": false,
  "candidate_ids": ["cand:..."]
}
```

`auto_control` 的 `population_count` 是**排除 MR0 core 之后**的池子大小（见 3.3），当前实测为 34——因为当前 `auto_mapped ∩ MR0 = 0`，与完整审计池同值。

**`batch2_persona_resolution_pending` 的 34 条只来自 3 个 persona。** 这不是抽样问题——`persona_resolution_pending` 源于角色同名冲突，少数角色会带来大量候选。标注这一组时实际是在裁决 **3 组同名冲突**，一旦某组判定为「应合并」或「应拆分」，该 persona 下的全部候选会同时定性。README 应提示标注人按 persona 分组处理，而不是逐条独立判断。

**公开 manifest 可以记录 candidate ID，但不得加入**：evidence span、原文摘要、人物关系内容、任何可还原原文的拼接字段。`diversity_key` 记录的是**字段名**（如 `"relation"`），不是取值——取值分布如 `身份背景 / 社会关系` 属于 CharacterBench 的 domain 词表，不进公开 manifest。

## 8. Builder 的不变量断言

builder 内部**只断言结构不变量**，不写死具体数字——否则 A1 输入或规则一变，builder 会炸在最需要重跑校准集的时刻：

```python
assert batch1_ids == context_dependent_ids
assert batch1_mr0_ids | batch2_mr0_ids == all_mr0_ids
assert not (batch1_mr0_ids & batch2_mr0_ids)
assert batch2_mr0_ids == persona_resolution_pending_ids - context_dependent_ids

# 全部七个 selection group 两两不重叠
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
| 9 | 固定输入下主产物仍与 v4.15 基线一致 |
| 10 | 每层抽样覆盖全部语义组（MR1 全 17 种 relation、MR2 全 10 个 domain、auto 全 10 种 relation） |
| 11 | 语义组内 persona 全被占用时仍出样本（组覆盖优先于 persona 多样性） |
| 12 | 第二轮补齐按组内剩余数降序，不按键字典序 |
| 13 | batch1 ∪ batch2 覆盖全部 MR0 且两批不相交 |
| 14 | 公开 manifest 不含任何原文字段 |
| 15 | 所有 selection group 的 candidate ID 两两不重叠 |
| 16 | auto control 来自完整 audit pool，但不重复已进入 MR0 core 的候选 |
| 17 | 四种 decision 的字段状态约束（`corrected_constraint` 必填/必空、`matches_rule_output` 仅 `human_confirmed` 非空） |
| 18 | `corrected_constraint` 能表达 identity_fact / relationship / value_boundary 三类结果 |
| 19 | `run_layer1` 与 calibration builder 使用同一共享映射链，得到完全相同的 MR 集合 |
| 20 | manifest 各 selection group 的 ID、计数与私有 batch 完全一致 |
| 21 | `used_persona_ids` 每层重置——同一 persona 可以在不同层各被抽中一次 |
| 22 | `evidence_span` 校验与 `layer1_5_types.validate_llm_output()` 同规则（非空、精确子串） |
| 23 | 七个 selection group 的字段集合完全一致，不适用项为 `null` 而非缺失 |
| 24 | `sum(decision_counts.values()) == total_count`，且 `annotation_complete == (pending == 0)` |
| 25 | `evidence` 的 `(record_uid, segment_index)` 在 `source_occurrences` 中唯一命中 |

第 4 条把已实测的「1899 条零不一致」固化为通用单元测试：

```python
assert sorted({o.record_uid for o in occ}) == c.source_record_uids
assert sorted({o.source_domain for o in occ}) == c.source_domains
assert sorted({o.annotation_score for o in occ if o.annotation_score is not None}) == c.source_annotation_scores
assert sorted({o.source_fact_text for o in occ if o.source_fact_text}) == c.source_fact_texts
assert sorted({o.segment_index for o in occ}) == c.segment_indices
```

## 10. 非目标

- 不根据 annotation score 选择映射样本；
- 不完成正式 P 快照发布（属 `#10` A3-L2）；
- 不修改 A3-L1 的 constraint 抽取规则或 candidate ID 规则；
- 不修改 `layer1_candidates.json` / `.csv` 字段契约；
- 不弃用五个扁平来源列表；
- 不新增 `layer1_source_occurrences.json`（触发条件见 4.5）；
- 不做实体消解：`owner.entity_name` 是给人读的名字，不解析成 entity_id；
- 不处理跨平台 LF 与 manifest 自动生成（另行 CHORE，顺序为先 LF 后 SHA）。
