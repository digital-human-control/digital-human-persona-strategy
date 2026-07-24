# A3-L1 确定性规则映射（Issue #9，内部版本 4.1–4.14）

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

### 发布审计池与分层正交

审计池**不由 MR5 推导**，恒等于全部 `mapping_status == auto_mapped` 的候选（`run_layer1.auto_mapped_audit_pool()`）。`auto_mapped + persona_resolution_pending` 会落进 MR0，但仍必须留在审计池里，否则 `verify_release_csv.py` 的门禁会漏项。`audit_sample_selected` 只表示是否被随机抽中，不参与定级。

当前固定输入下的分布：

```text
MR0=92  MR1=247  MR2=994  MR3=472  MR4=60  MR5=34
审计池=34（等于全部 auto_mapped）
```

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

当前统计绑定：

```text
input_sha256 = e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f
input_records = 250
unique_personas = 240
mapping_candidates = 1899
auto_mapped = 34
needs_review = 1865
```

A1 输入或 A3-L1 规则变化后，必须重新生成统计和 manifest，不得沿用这些数量直接验收。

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