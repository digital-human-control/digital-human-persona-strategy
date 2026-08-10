# A3-L1 确定性规则映射（Issue #9 / #24）

```text
layer1_rule_version        4.1     规则层，自 4.1 起冻结
mapping_pipeline_version   4.15    流水线，#24 迁移风险字段后升到 4.15
mapping_risk_schema_version a3_mc_v0.1
```

三个版本号分开记，是因为 #24 只动了流水线和风险字段，**没有动规则层**——抽取规则、`dedup_key()`、candidate ID 和 `mapping_status` 都未变化，所以 v4.14 的 34 条审计记录不需要重新生成。把它们合成一个"版本 4.15"会让人误以为规则也升级了。

本目录把 A1 生成的 250 条 `all_processed_records.json` 按角色分组，映射成 `persona_schema` 候选约束，供 #24 A3-MC 风险校准和 #10 A3-L2 人工确认使用。

A3-L1 是纯规则、确定性离线阶段。当前规则层已经冻结；复杂关系归属问题不再通过继续增加词面规则解决，而转入 #23 A3-L1.5 或 A3-L2 人工判断。

## 当前状态

- A3-L1 规则、候选 ID 与确定性输出已经实现并测试；
- A3-L1.5 数据结构和确定性校验器已经编码；
- 真实模型调用、prompt 正文和 API 接入尚未实现；
- 旧 `review_priority/review_reason` 已由 #24 迁移为 `mapping_risk_tier` / `mapping_risk_reason` / `mapping_risk_flags`，旧字段已删除。

## 映射风险分层（MR0-MR5）

`mapping_risk_tier` 只描述映射归属的不确定程度。`source_annotation_score`（benchmark 严重性，属 A5 链）和 `source_semantic_support_review_pending`（数据质量疑点，属 A2/A6 链）保留为来源元数据，但**不参与定级**。

| 等级 | 口径 |
| --- | --- |
| `MR0` | 发布阻塞：`persona_resolution_pending` 或 `context_dependent`，归属未解决 |
| `MR1` | `needs_review` 的 relationship 候选 |
| `MR2` | `needs_review` 且 `constraint_type_candidate == unknown` |
| `MR3` | `needs_review` 的中置信度 `content_keyword_match` 命中 |
| `MR4` | 其余 `needs_review` |
| `MR5` | 未命中 MR0 的 `auto_mapped` |

MR0 优先于其余所有等级，且与 `mapping_status` 正交——`auto_mapped` 的候选同样可能是 MR0。

MR5 的判定是**显式**的 `mapping_status == "auto_mapped"`，不是"不是 needs_review 就算 MR5"。当前 `_status()` 只产出这两种状态，但状态枚举一旦扩展，兜底写法会把新状态静默定级成风险最低的一档并直接放进发布流程，所以非法状态一律 `raise ValueError`。

同理，`mapping_risk_tier` 的默认值是 `None` 而不是某个合法等级。定级依赖 persona 同名冲突这类跨 persona 信息，只能由 `apply_mapping_risk()` 在 `map_dataset()` 之后补齐；库调用方跳过这一步直接序列化时，产物必须表现为"没有定级"。`run_layer1` 在排序和写文件前调用 `validate_mapping_risk_assignment()` 做 fail-fast，排序权重也直接下标取值、不再 `.get()` 兜底。

### 发布审计池与分层正交

审计池**不由 MR5 推导**，恒等于全部 `mapping_status == auto_mapped` 的候选（`run_layer1.auto_mapped_audit_pool()`）。`auto_mapped + persona_resolution_pending` 会落进 MR0，但仍必须留在审计池里，否则 `verify_release_csv.py` 的门禁会漏项。`audit_sample_selected` 只表示是否被随机抽中，不参与定级。

当前固定输入下的分布：

```text
MR0=92  MR1=247  MR2=994  MR3=472  MR4=60  MR5=34
审计池=34（等于全部 auto_mapped）
```

MR0 由两种风险构成，`layer1_summary.json` 的 `mapping_risk_flag_counts` 给出拆分：

```text
persona_resolution_pending = 35
context_dependent          = 58
both                       = 1
35 + 58 - 1 = 92 = MR0
```

前两项各自是总数（都含交集那 1 条），不是互斥计数。#24 第二阶段的两批人工校准集正是按这两个 flag 划分，所以拆分数必须可核对，不能只留一个 MR0 合计。

当前固定输入下，`auto_mapped` 与 MR0 的交集为 **0**——没有任何真实候选同时命中两者。所以"MR0 的 auto_mapped 候选仍须进审计池"这条只有构造数据回归覆盖（见 `tests/.../test_verify_release_csv.py`），不能说成真实数据已验证。

## 用法

```bash
python -m evaluation.characterbench.mapping.run_layer1 \
  data/characterbench/processed/all_processed_records.json \
  layer1_output

python -m evaluation.characterbench.mapping.verify_release_csv \
  data/characterbench/processed/all_processed_records.json \
  --audit-file evaluation/characterbench/audits/layer1_v4_14/auto_mapped_audit.json
```

## 固定输入基线

**身份与统计的唯一权威是 `../audits/` 下版本号最大的 `layer1_v4_<N>/manifest.json`。** 本文档不复述它们——`input_sha256` 是身份，`input_records` / `total_candidates` / `auto_mapped` / `needs_review` 是统计。

> 这里原先内联的一组数（`input_sha256 = e24c9256…` / `mapping_candidates = 1899` / `needs_review = 1865`）绑定的是 **`layer1_v4.16`**，`#39` 起已被 `v4.17` 取代，却一直标着「当前统计绑定」。
>
> 其中 `unique_personas = 240` **没有**对应的 manifest 字段，它属于 `#6B-4` canonical rebaseline 时要重新实测的那批数字，本轮不凭推算填新值——那只会造出第二个错误镜像。

A1 输入或 A3-L1 规则变化后，必须重新生成统计和 manifest，不得沿用旧数量直接验收。

## A3-L1.5 接口校验

`layer1_5_types.py` 当前提供纯代码数据结构与校验，不包含模型调用。

已覆盖：

- 空 `evidence_span` 拒绝；
- `evidence_span` 必须是 `source_fact_text` 的精确子串；
- relation/status 必须来自 persona schema 枚举；
- persona entity 数量、entity ID 和引用完整性检查；
- `abstain_reason` 三态约束。

具体契约见：

- `docs/characterbench/layer1_5_design.md`
- `tests/evaluation/characterbench/mapping/test_layer1_5_types.py`

## auto_mapped 发布审计门禁

发布审计池独立定义为：

```text
auto_mapped_audit_pool = all candidates where mapping_status == auto_mapped
```

它与 #24 的 `mapping_risk_tier` 正交：

- MR0-MR5 只描述映射风险；
- MR5 不能代替 auto_mapped 审计池；
- 即使未来出现 `auto_mapped + persona_resolution_pending → MR0`，候选仍必须进入发布审计池；
- `verify_release_csv.py` 必须继续核对全部 auto_mapped 候选的审计记录。

当前 34 条 auto_mapped 候选与 34 条 approved 审计记录完全对应。审计结论属于规则/代码辅助审计，不等于 `human_confirmed`，不得直接作为正式 P 约束发布依据。

## 验证记录

当前冻结实现曾通过：

```text
python -m compileall -q .
python -m pytest tests/ persona_schema/ -q
python -m evaluation.characterbench.mapping.verify_release_csv <真实数据路径>
```

发布校验覆盖：

- CSV 列表字段可解析；
- 全量 auto_mapped 审计门禁；
- 正序/倒序输出字节级一致；
- 过时审计记录仅 warning，不隐藏当前缺失审计。

## 离线与在线边界

A3-L1 和 A3-L1.5 都属于离线 P 资产建设流程，不进入实时对话调用链：

```text
A1 输入
  ↓
A3-L1 规则候选
  ↓
A3-MC 风险校准
  ↓
A3-L1.5（可选离线预标注）
  ↓
A3-L2 人工确认
  ↓
P snapshot
```

在线模块只读取已发布的 P snapshot，不同步调用 A3-L1.5。

## 已冻结边界

- [x] 真实 250 条数据全量运行
- [x] 34 条 auto_mapped 候选完成版本化规则审计
- [x] 跨分句风险保守降级
- [x] 去重时风险保守聚合
- [x] 正序/倒序产物字节级一致
- [x] candidate ID 不受输入顺序影响
- [x] 发布校验覆盖全部 auto_mapped 候选

不再继续为语言变体扩充 A3-L1 规则。

## 明确不属于 A3-L1 的问题

- 语义共指、省略主体和复杂关系 owner：转 A3-L1.5/A3-L2；
- 多关系长句拆分：转 A3-L1.5/A3-L2；
- persona 同名冲突：进入 A3-MC 的 `persona_resolution_pending`；
- target constraint 关联：转 #22 A5-Target；
- benchmark 标签与 score 分层：转 #12 A5-Bench；
- 数据质量和角色分类：转 A2/A6；
- `prohibited_items`、`language_style` 等当前无法可靠映射的维度：显式标记 unsupported，不伪造约束；
- 失败运行原子替换：作为独立工程增强处理。