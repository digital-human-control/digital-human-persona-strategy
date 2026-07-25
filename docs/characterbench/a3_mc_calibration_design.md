# A3-MC 人工校准集设计（Issue #24 第二阶段）

## 1. 范围与阶段边界

`#24` 分两个阶段：

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 第一阶段 | 映射风险 schema（MR0-MR5）与发布审计池解耦 | PR #27，`feature/issue-24-mapping-risk-tier` |
| 第二阶段 | 两批人工校准集 | 本文，`feature/issue-24-calibration-set` |

本文只覆盖第二阶段。合并后 `#24` 才可关闭。

本阶段**不改动** A3-L1 的抽取规则、`dedup_key()`、`mapping_candidate_id` 生成规则、`mapping_status` 判定，也不改动 `layer1_candidates.json` / `.csv` 的字段契约。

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

| 层 | n | 多样性键 | 实测取值数 | 最大组占比 | 抽样目标 |
| --- | --- | --- | --- | --- | --- |
| MR1 | 247 | `relation` | 17 | 23.5% | 17 条，每种 relation 至少 1 条 |
| MR2 | 994 | `source_domain` | 10 | 50.2% | 10 条，10 个 domain 各 1 条 |
| MR3 | 472 | `subtype_candidate` | 5 | 39.2% | 10 条，5 个 subtype 各 2 条 |
| MR4 | 60 | `source_domain` | 7 | 41.7% | 10 条，7 个 domain 各 1 条后补 3 条 |
| auto 对照 | 34 | `relation` | 10 | 32.4% | 10 条，10 种 relation 各 1 条 |

**MR1 取 17 条而不是 10 条**：该层有 17 种 relation，取 10 条时无论按字典序还是哈希序，都必然任意丢掉 7 种关系。取满 17 条即可全覆盖，且不需要额外设计「17 种里选哪 10 种」的规则。合计 149 条仍在原工作量估计的 120-150 区间内。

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

当前固定输入下只有两层需要第二轮：MR3（5 组补到 10）和 MR4（7 组补到 10，额外 3 条）。

**全过程确定性，不使用随机种子。** 正序/倒序输入必须产出完全相同的批次。

### 3.3 明确不使用的维度

| 维度 | 排除理由 |
| --- | --- |
| `source_annotation_score` | `#24` 非目标明确写了「不根据 annotation score 选择映射样本」 |
| `source_semantic_support_review_pending` | 分布 94.8% 偏斜，且属于 A2/A6 链 |
| `occurrence_count` | 96.7% 偏斜，几乎退化 |
| MR2 的 `mapping_method` / `mapping_confidence` | 实测均为常量（`fallback_default` / `0.3`） |
| MR4 的 `topic` / `mapping_method` / `mapping_confidence` | 实测均为常量 |
| 复合键 | 10 条左右的样本量下会制造过多稀疏组合，轮转只能碰到排序靠前的组 |

### 3.4 MR4 的数据分布记录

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

**约束 4：builder 必须重新运行映射链。**

校准 builder 的输入是 A1 固定输入，不是 `layer1_candidates.json`：

```text
A1 records → map_dataset() → persona 冲突标记 → apply_mapping_risk()
           → 读取内存 source_occurrences → 构建 Batch 1 / Batch 2
```

### 4.4 字段结构

10 项：

```json
{
  "record_uid": "3cf5c04087ca",
  "source_domain": "身份背景",
  "annotation_score": 4,
  "semantic_support_review_pending": false,
  "source_fact_text": "拆分前的完整原文",
  "segment_index": 0,
  "raw_fact_text": "这一段拆分后的文本",
  "mapping_confidence": 0.75,
  "mapping_status": "needs_review",
  "context_dependent": false
}
```

排序键：`(record_uid, segment_index, raw_fact_text)`，保证与输入顺序无关。

`mapping_confidence`、`mapping_status`、`context_dependent` 三项是**聚合前的单来源值**，这是该字段最主要的价值：`_dedup()` 的保守聚合会把合并候选降级到最差来源的水平，但结论里看不出是哪个来源拖的。有了这三项，标注人能直接定位「这条候选降级成 needs_review 是因为来源 B 是跨分句指代」。

`semantic_support_review_pending` 同理：`_dedup()` 对它执行 `any(...)` 聚合，不在 occurrence 里保留就无法判断是哪个来源触发的 pending。

`annotation_score` 与 `semantic_support_review_pending` **只用于来源展示与追溯，不参与校准样本选择**，因此不违反 `#24` 非目标。

不加入 `mapping_reason`：`mapping_status` + `mapping_confidence` + `context_dependent` 已足以解释哪个来源导致保守降级，过长的 reason 会增加批次正文噪声。`mapping_method` 若真实多来源组中存在差异可以加入，否则继续用顶层值。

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
evaluation/characterbench/calibration/
├── README.md                    # 标注协议、各层判断要点、MR4 分布说明
├── schema.py                    # SourceOccurrence / 标注记录 / 决策枚举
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
    "owner": null,
    "constraint_type": null,
    "relation": null,
    "value": null,
    "evidence": null,
    "decision": "pending",
    "reviewer": null,
    "review_timestamp": null,
    "note": null
  }
}
```

`decision` 枚举：`human_confirmed` | `rejected` | `unsupported` | `pending`。

- `human_confirmed`：规则输出正确，可作为 P 约束候选；
- `rejected`：规则输出错误（owner 错、关系错、类型错）；
- `unsupported`：原文确实无法映射成当前 schema 支持的约束，不得强行构造；
- `pending`：尚未标注，builder 生成时的初始值。

builder 生成的是空模板（全部 `pending`），标注结果回写到 `completed_decisions.json`。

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

  "batch1_count": 58,
  "batch2_mr0_count": 34,
  "all_mr0_count": 92,
  "batch2_stratified_counts": {"MR1": 17, "MR2": 10, "MR3": 10, "MR4": 10},
  "auto_mapped_control_count": 10,
  "total_count": 149,

  "batch1_candidate_ids": ["cand:..."],
  "batch2_candidate_ids": ["cand:..."],

  "occurrence_count_distribution": {"1": 1820, "2": 79},
  "max_occurrence_count": 2,

  "contains_source_text": false,
  "private_payload_location": "data/characterbench/calibration/"
}
```

**公开 manifest 可以记录 candidate ID，但不得加入**：evidence span、原文摘要、人物关系内容、任何可还原原文的拼接字段。

## 8. Builder 的不变量断言

builder 内部**只断言结构不变量**，不写死具体数字——否则 A1 输入或规则一变，builder 会炸在最需要重跑校准集的时刻：

```python
assert batch1_ids == context_dependent_ids
assert batch1_mr0_ids | batch2_mr0_ids == all_mr0_ids
assert not (batch1_mr0_ids & batch2_mr0_ids)
assert batch2_mr0_ids == persona_resolution_pending_ids - context_dependent_ids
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
- 不处理跨平台 LF 与 manifest 自动生成（另行 CHORE，顺序为先 LF 后 SHA）。
