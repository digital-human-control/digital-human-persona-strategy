# CharacterBench bot_test 与 human_test 差异诊断：数据构成效应与 persona 身份模型瓶颈

> **状态：讨论稿，非规范性合同。**
>
> 本文记录 2026-07-31 在指定代码版本和输入条件下的聚合诊断结果，用于讨论数据构成、人物身份粒度与后续处理路线。第 8、9 节的方案取舍与推荐尚未冻结；在正式 PR 合并前，不作为生产规则、发布门禁或跨数据源泛化结论。
>
> **用途：** 团队讨论数据集处理方向时的共同事实底稿；后续 `[P1][A3-ID]` Issue 的「背景与实证」部分。诊断与决策材料，不是实施方案。
>
> **数据边界：** 本文只出现聚合计数与占比，不含任何真实角色名、`persona_id`、`mapping_candidate_id` 或来源正文。
>
> ---
>
> ⚠️ **本文第 3、5、7、9 节涉及 human_test 的 A3 数字已被撤回，第 6、7 节的部分结论已被降级。见第 10 节「订正与撤回」。**
>
> 第 1—9 节的正文与数字**一律保持首次提交时的原样**，不做就地修改。保留错误原文是刻意的：订正的价值在于能看出「当时依据什么下了什么判断」，就地改数字会把这条线索抹掉，也会让本文失去作为证据的资格。**阅读第 3、5、7、9 节前请先读第 10 节。**

**日期：** 2026-07-31　　**测量环境：** 项目 uv 环境 CPython 3.13.5，`dev-persona@0e659d6`
**订正：** 2026-07-31 第二次提交，追加第 10 节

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

> ⚠️ **本节 human_test 列已整列撤回，见第 10.1 / 10.2 节。bot_test 列已复测确认无误。**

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

> ⚠️ **本节 human_test 列已整列撤回，见第 10.1 / 10.2 节。**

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

> ℹ️ **本节数字直接读 `data/characterbench/raw/*.json`，不经过 A1 或 A3，因此不受第 10 节撤回影响，继续有效。但基于它们的归因结论已降级，见第 10.5 节。**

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

> ⚠️ **本节三行归因中，前两行依赖已撤回的 human_test A3 数字，已降级为待复核；第三行同样撤回。见第 10.5 节。**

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

> ⚠️ **本节影响表中「PR3 字节序列化合同不受影响」一行已被推翻，见第 10.6 节。**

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

## 10. 订正与撤回（2026-07-31 第二次提交）

首次提交后对本文数字做了独立复测，并与 codex 交叉核对。结果推翻了本文若干结论，其中一条推翻的是**做出这些测量本身的合法性**。

第 1—9 节保持原样未改。本节逐条列出撤回、更正与降级。

### 10.1 human_test 的 A3 数字不可复现

用同一份代码重跑，与第 3、5 节所载数字不符：

| 指标 | 本文原载 | 复测实得 |
| --- | ---: | ---: |
| 候选数 | 1322 | **1393** |
| MR0 | 394 | **429** |
| MR1 | 59 | **63** |
| MR2 | 457 | **471** |
| MR3 | 328 | **344** |
| MR4 | 84 | **86** |

同一次复测中 bot_test 逐格重现（1899 / 34 / 92 / 247 / 994 / 472 / 60 / 34），说明**复测方法本身没有问题**，差异是真的。

因此第 3 节脚注中的「两者跑的是同一份已合并代码」**已被证伪**。原 human 数字取自一份先前产出的 `layer1_candidates.csv`，该文件由与本文测量环境不同的代码版本生成。

### 10.2 更根本的撤回：这些数字本就不该存在

复测过程中发现了比数值偏差严重得多的问题。

A1 的字段抽取写死了 bot 结构（`legacy_rules.py:222` 一带）：

```python
answer = output.get("answer") or ""
```

human_test 侧实测：

| | bot_test | human_test |
| --- | --- | --- |
| `answer` 空值率 | 0% | **100%（250/250）** |
| A1 质量门禁 | pass 213 / review 28 / exclude 9 | **exclude 250**，全部 `missing_reference_answer` |

也就是说：**A1 已经把 human_test 的全部 250 条判为不可用。** 而 `map_dataset()` 从不读 `quality_status`，250 条照单全收，照常产出一份看起来完全正常的候选集与 MR 分布。

**第 3、5 节的 human 列，是在 A1 判定为不可用的记录上跑出来的产物。** 它们不是「偏差 5% 的数字」，而是不应被生产的数字。

因此本节**不给出订正后的 human_test A3 基线**。给出一份「更正确的表」会重犯同一个错误——在 A1 拒绝的记录上继续生产 A3 结果。这条 A1→A3 接口断口已单独立项为 `#39`（`[P0][BUG][A3-IN]`），在它落地前，human_test 不应有 A3 数字。

上面 10.1 的复测值仅用于证明原数字不可复现，**不作为任何基线**。

### 10.3 更正：human_test 的数据不是不可用

本文第 1 节把 human_test 的表现描述为数据本身的差异效应。这个框架不准确。

加一个最小 shim 把参考答案指向 `messages.reference` 后，A1 对同一份 human_test 实测：

**244 pass / 6 review / 0 exclude，零 hard error。**

所以 A1 判定的不是「这份数据不可用」，而是「这份数据不符合 bot adapter 的结构假设」。**缺的是 adapter，不是数据。**

这也把问题的性质改变了：从「换数据源后指标退化多少」变成「A1 缺少除 attribute-bot 之外任何子集的 adapter，且缺失时不失败、只静默产出假阳性结果」。

### 10.4 更正：`query` 字段并未取错

复测中我一度判断 A1 的 `query` 也取错了字段。这一判断**是错的**，在此更正：

实测 `messages.response == dialogue[-1].utterance`，**250/250 完全一致**。`query` 走的是兜底路径而非预期路径，但**取到的内容是正确的**。

并且 A3 的映射规则根本不读 `query` / `answer`，所以即使这两个字段有问题，也无法由此直接推出第 3、5 节数字的成因。10.2 的撤回理由是 A1→A3 门禁断口，与字段内容无关。

### 10.5 降级：第 6 节数字保留，第 7 节归因降级

**保留（直接测量，不经 A1/A3）：**

- 第 2 节的来源构成、第 6 节的同名结构（唯一角色名 240 vs 189、同名记录占比 8% vs 44%、同名不同 profile 6 例 vs 38 例）——这些读原始文件得出，不受撤回影响。
- 第 4 节 bot_test 内部子源对照，**包括 `slot_data` 子集 `auto_mapped` 已经是 0** 这一条。它完全在 bot_test 内部测得，不依赖 human_test 任何数字，是本文中强度最高的一条证据，继续有效。

**降级：**

- 第 7 节「MR0 增量 94% 来自 `persona_resolution_pending`（371/394）」——分子分母均来自已撤回的表，**整条撤回**。
- 第 7 节「`context_dependent` 57 → 20，无退化迹象」——同样来自已撤回的表，**整条撤回**。
- 第 6 节末「371 条不是误报，是身份粒度不足」——**降级为压力信号**。同名结构的巨大差异（8% → 44%）是实测的，它确实说明 `persona_id = 角色名` 这个假设在单一 slot 类语料上会承受远高于 bot_test 的压力；但「压力具体折算成多少条 `persona_resolution_pending`」这个量化归因依赖已撤回的数字，不再成立。

第 7 节的总结论（「当前证据不支持映射规则整体退化」）**方向仍然站得住**，但支撑它的两条量化依据已有一条撤回、一条降级，且 10.2 表明该结论所基于的整轮 human 测量在方法上不成立。**应视为待复核，不得引用。**

### 10.6 第 9 节影响表订正

原表「bot_test 的 PR3 字节序列化合同 —— **不受影响**」**已被推翻**。

PR3（`#37`）冻结的通用序列化规则确实不受影响，但它同时冻结了一组固定统计值，而这些值依赖 A3 的输入集合。`#39` 的 `mapping_eligibility` 门禁生效后实测：

| 值 | 现状 | `#39` 门禁后 |
| --- | ---: | ---: |
| `mapping_candidates` | 1899 | 1882 |
| `needs_review` | 1865 | 1848 |
| MR1 | 247 | 244 |
| MR2 | 994 | 983 |
| MR3 | 472 | 469 |
| `occurrence_count_distribution["1"]` | 1820 | 1803 |

**不变：** `auto_mapped=34`、MR0=92、MR4=60、MR5=34、`occurrence_count_distribution["2"]=79`、校准集 149 条（58+91）的选中身份与顺序、七组 `candidate_id_digest`、两个 private batch 文件字节、`private_batch_bundle_sha256`。

MR0 不变是关键：A3-MC 两批人工校准集正好按 MR0 划分，所以批次身份与字节不受影响。

`#9` 的冻结审计记录经逐条比对确认可原样复用（34 条 candidate ID 集合完全相等，逐字段 payload 差异 0）。

### 10.7 本节未改变的部分

第 8 节的 A / B / C 三条路线与第 9 节的 A+C 推荐**未做修改**，仍是未冻结的讨论材料。10.3 揭示的 adapter 缺失问题会改变这三条路线的权重（B 的必要性下降，「先补 adapter」成为前置项），但路线取舍留待团队讨论，本次不在讨论稿中单方面改写。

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

**第 10 节补充（2026-07-31）：** 上面第 3、5 节 human_test 部分的复现方式（「读已产出的 `layer1_candidates.csv`」）**已随 10.1 一并失效**——那份 CSV 由与本文测量环境不同的代码版本生成，读它复现不出本文数字，也复现不出复测数字。

第 10 节各项的复现方式：

```bash
# 10.1  human_test 复测：对 human 原始文件跑 A1 再跑
#       prepare_risk_calibrated_candidates()，不要读任何已存在的 CSV
# 10.2  A1 门禁：统计 processing_metadata.quality_assessment.quality_status
#       （注意字段在 processing_metadata 下，不在记录顶层）
# 10.3  shim 复测：把参考答案改指向 messages.reference 后重跑 A1
# 10.4  query 核对：逐条比对 messages.response 与 dialogue[-1].utterance
# 10.6  门禁影响：按 quality_status in ("pass","review") 过滤记录后
#       再调 prepare_risk_calibrated_candidates()，与未过滤结果逐字段对比
```

复现 10.6 时有一个已踩过的坑：`quality_status` 位于 `processing_metadata.quality_assessment` 下。写成记录顶层会取到 250 个 `None`，过滤后记录集为空，而逐字段比对脚本仍会在空集合上打印「完全相同」——**空集合上的假命题**。比对前必须断言两侧非空。
