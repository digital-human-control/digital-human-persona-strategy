# CharacterBench bot_test 与 human_test 差异诊断：数据构成效应与 persona 身份模型瓶颈

> **状态：讨论稿，非规范性合同。**
>
> 本文记录 2026-07-31 在指定代码版本和输入条件下的聚合诊断结果，用于讨论数据构成、人物身份粒度与后续处理路线。第 8、9 节的方案取舍与推荐尚未冻结；在正式 PR 合并前，不作为生产规则、发布门禁或跨数据源泛化结论。
>
> **用途：** 团队讨论数据集处理方向时的共同事实底稿；后续 `[P1][A3-ID]` Issue 的「背景与实证」部分。诊断与决策材料，不是实施方案。
>
> **数据边界：** 本文只出现聚合计数与占比，不含任何真实角色名、`persona_id`、`mapping_candidate_id` 或来源正文。

**日期：** 2026-07-31　　**测量环境：** 项目 uv 环境 CPython 3.13.5，`dev-persona@0e659d6`

---

## 1. 讨论问题

`attribute_consistency_human_test.json` 跑当前 A3-L1 流程后，两个总体指标与冻结基线 `attribute_consistency_bot_test.json` 差异显著：

- `auto_mapped` 从 34 降至 1
- MR0 占比从 4.8% 升至 29.8%

**要回答的是：这两项差异各自来自映射规则退化、数据构成变化，还是人物身份模型分辨率不足？**

三者的修复方向完全相反。误判会让团队把精力投在调整置信度阈值或放宽 MR0 判据上，而证据显示那里并非问题所在。

## 2. 两份数据的来源构成

两份文件都是 250 条记录、字段结构基本一致（human_test 多 `reference_response` 与 `response_usage`）。差异在于内部来源构成。

| | bot_test | human_test |
| --- | --- | --- |
| 记录数 | 250 | 250 |
| `data_source` 种类 | **6 种混合** | **1 种** |
| 构成 | `online_data` 81<br>`slot_data` 60<br>`prototype_interaction_data` 57<br>`characterdial_data` 36<br>`charactereval_data` 8<br>`knowledge_acc_interactive_data` 8 | `benchmark_attribute_slot_data` 250 |
| 唯一角色名 | 240 | 189 |
| 角色重叠 | 两份共有 **28** 个角色名（bot 独有 212，human 独有 161） |
| `character_profile` 长度中位数 | 199 | 209 |

**这不是同一 benchmark 的两个随机划分。** bot_test 是六个子语料的混合体，human_test 是单一 slot 类子语料。`character_profile` 长度分布相近，说明差异不在文本体量。

## 3. 总体结果对比

| 指标 | bot_test | human_test |
| --- | --- | --- |
| 候选数 | 1899 | 1322 |
| `auto_mapped` | 34 | **1** |
| `needs_review` | 1865 | 1321 |
| MR0 | 92（4.8%） | **394（29.8%）** |
| MR1 | 247 | 59 |
| MR2 | 994 | 457 |
| MR3 | 472 | 328 |
| MR4 | 60 | 84 |
| MR5 | 34 | **0** |

`MR5` 恒等于 `auto_mapped`（MR5 就是自动映射层），两者同步归零是同一现象。

> **数据来源说明：** bot_test 各项为本次直接运行 `prepare_risk_calibrated_candidates()` 实测；human_test 各项取自项目负责人已产出的 `layer1_candidates.csv`（1322 行，1,096,411 字节）。两者跑的是同一份已合并代码。

## 4. bot_test 内部子源对照（关键证据）

把 bot_test 按 `data_source` 切分，各子源单独跑同一套规则：

| data_source | records | candidates | auto_mapped | auto% |
| --- | ---: | ---: | ---: | ---: |
| `online_data.json` | 81 | 395 | 10 | 2.5% |
| `slot_data.json` | 60 | 383 | **0** | **0.0%** |
| `prototype_interaction_data.json` | 57 | 488 | 5 | 1.0% |
| `characterdial_data.json` | 36 | 378 | **19** | 5.0% |
| `charactereval_data.json` | 8 | 266 | 2 | 0.8% |
| `knowledge_acc_interactive_data.json` | 8 | 39 | 0 | 0.0% |

**bot_test 的 34 条自动映射，19 条来自 `characterdial`、10 条来自 `online`，两者合计 85%。** 而 human_test 是纯 slot 类，**不含这两种来源**。

更直接的是：**bot_test 自己的 `slot_data` 子集，`auto_mapped` 已经是 0。**

> **方法学限制：** 本表中的 MR0 相关数字不适合跨子源比较，因为 `persona_resolution_pending` 是**全语料范围**的同名冲突判定——把 250 条切成 60 条单独跑，会人为减少同名碰撞。因此第 5 节的 MR0 拆解一律使用整语料结果。

## 5. MR0 的 flag 拆解

MR0 由两个 flag 触发。按互斥口径统计（同时携带两个 flag 的单列）：

| | bot_test | human_test |
| --- | ---: | ---: |
| 仅 `context_dependent` | 57 | **20** |
| 仅 `persona_resolution_pending` | 34 | **371** |
| 两者兼有 | 1 | 3 |
| **MR0 合计** | **92** | **394** |

按「携带该 flag 的条数」口径（含兼有，与 README 一致）：

| | bot_test | human_test |
| --- | ---: | ---: |
| `context_dependent` | 58 | 23 |
| `persona_resolution_pending` | 35 | 374 |

**MR0 的暴涨有 94% 来自 `persona_resolution_pending`（371/394）。**

`context_dependent`——真正判断「这句话是否依赖上下文」的文本判据——绝对数**下降了**（57 → 20）。

## 6. 同名率与 profile 差异

`persona_resolution_pending` 由同名冲突触发。两份数据的同名结构：

| | bot_test | human_test |
| --- | ---: | ---: |
| 唯一角色名 | 240 / 250 | **189 / 250** |
| 存在同名的角色数 | 10 | **50** |
| 涉及同名的记录数 | 20（**8%**） | **111（44%）** |
| 同名但 `character_profile` 不同的例数 | 6 | **38** |

被暴露的假设是身份生成规则本身：

```python
persona_id = _slugify_persona_id(character_name)     # 人物身份 == 角色名
```

在 bot_test 上只有 8% 的记录同名，这个假设看不出问题。在 human_test 上 44% 的记录与他人同名、38 例同名却 profile 不同——两个不同的人物被折叠成同一个 `persona_id`，系统只能标记 `persona_resolution_pending`。

**这 371 条不是误报。** 系统在如实报告「我无法判定这是不是同一个人」。判定逻辑工作正常，是身份粒度不足。

## 7. 诊断结论

**结论口径：当前证据不支持「A3-L1 映射规则与上下文判据在 human_test 上发生整体退化」这一判断。** 观察到的两项总体差异，可以分别由数据源构成变化和人物身份模型分辨率不足解释。

| 现象 | 归因 | 依据 |
| --- | --- | --- |
| `auto_mapped` 34 → 1 | **数据构成效应** | bot_test 的自动映射 85% 来自 human_test 完全不含的两类来源；bot_test 自身 slot 子集的 `auto_mapped` 已经是 0 |
| MR0 4.8% → 29.8% | **人物身份模型分辨率不足** | 94% 的增量来自 `persona_resolution_pending`；同名记录占比 8% → 44%，同名不同 profile 6 → 38 |
| `context_dependent` 57 → 20 | 无退化迹象 | 绝对数下降，方向与「判据失效」相反 |

**因此当前证据不支持调整映射置信度阈值或放宽 MR0 判据。** 那样做会掩盖身份分辨率问题，并使 `#9` 已冻结的 bot_test 结果失去可比性。

**本结论的证据强度边界：** 这是两个数据源上的各一次观测。它足以排除「整体规则退化」这一解释，但**不足以支持「规则具有良好跨源泛化能力」**这一正面结论——后者需要更多独立数据源才能成立。

## 8. 三个处理方向

### A. 按数据源分别定基线

不改代码。每个数据源各自评估风险池分布与抽样可行性。

- 优点：零改动，不触动任何冻结产物
- 代价：A3-MC 的七组设计只对混合源成立；`auto_control` 组（要求从 `auto_mapped` 池抽 10 条）在 slot 类源上永远构造不出来
- 影响范围：无

### B. 升级 persona 身份算法

身份键从 `character_name` 改为 `character_name + profile 指纹`，同名不同 profile 判为不同人物。

- 优点：直接消除 371 条中的大部分，是根因修复
- 代价：**破坏性升级**。`persona_id` 改变 → `mapping_candidate_id` 改变 → `#9` 的冻结审计记录失效 → `#24` 的批次身份变化 → 已产生的 decision 需要 reconciliation
- 影响范围：`#9`、`#24`、`#10` 全链

### C. 由 `#23` 的建议层承接同名消歧

```
同名角色 + profile 差异
  → LLM 生成「同一人物 / 不同人物」建议
  → 只进入 llm_proposed
  → 人工确认
  → PR4 或后续身份 reconciliation 消费
```

- 优点：371 条本质是「判断这两个是不是同一个人」，正是 LLM 强于规则之处；`#23` 已有「只产建议、不进正式库」的分层，不需新建治理机制
- 约束：**LLM 不得直接修改 `persona_id`，也不得自动解除 `persona_resolution_pending`**
- 影响范围：`#23` 的输入范围扩展

## 9. 建议与影响范围

**推荐 A + C；B 延后到多数据源统一身份体系的大版本。**

理由：A 立即可用且零风险，C 复用已有的「LLM 建议 / 人工确认」分层且与二期大模型规划直接衔接。B 是根因修复但会一次性推翻三条已冻结的产物链，在当前一期没有对应的收益。

**对进行中工作的影响：**

| 工作项 | 是否受影响 |
| --- | --- |
| bot_test 的 PR3 字节序列化合同 | **不受影响**。该合同的全部固定数字绑定 bot_test 的 `input_sha256` |
| `#24` A3-MC 的 149 条批次 | **不受影响**。基于 bot_test，身份模型未变 |
| `#9` 的冻结审计记录 | **不受影响**（前提是不实施方案 B） |
| PR3 的适用范围声明 | 需要补入：固定数字只绑定 bot_test；换数据源必须重新评估抽样可行性并发布新的 `calibration_batch_version`；某组构造不出时应先判定输入适用范围与身份模型，不得默认归因于抽样器缺陷 |

**human_test 的 1322 / 1 / 0 / 394 不写入 bot_test 的批次 manifest**，它们是本诊断与后续 `[P1][A3-ID]` Issue 的实证材料。

---

## 附：测量复现方式

全部数字可由项目 uv 环境复现，需要本地 `data/` 原始数据：

```bash
# 第 2、6 节：来源构成与同名结构 —— 读 data/characterbench/raw/*.json
# 第 3、5 节 bot_test 部分、第 4 节：
#   prepare_risk_calibrated_candidates(all_processed_records.json)
#   按 data_source 分组后分别调用
# 第 3、5 节 human_test 部分：读已产出的 layer1_candidates.csv
```

复现时注意两点：`persona_resolution_pending` 是全语料判定，切分子源会低估；`layer1_candidates.csv` 含明文角色名与来源正文，不得进入公开仓库。
