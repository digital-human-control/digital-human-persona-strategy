# A3-L1.5 设计文档：LLM 关系归属结构化预标注

## 状态

- 接口数据结构与确定性校验器已经编码并有测试覆盖：`evaluation/characterbench/mapping/layer1_5_types.py`；
- 真实模型调用、prompt 正文、API 接入和批量运行脚本尚未实现；
- 本阶段属于 **A3 离线 P 资产建设链**，不进入实时对话流程；
- 输出只能是 `llm_proposed`，必须经过 #10 A3-L2 人工确认后才可能进入 P snapshot。

## 1. 为什么需要 A3-L1.5

A3-L1 是纯规则实现，适合处理可由词面模式稳定识别的候选。真实数据反复验证表明，以下问题不是继续扩关键词表可以可靠解决的：

- 跨分句共指；
- 省略主语；
- 多人物、多关系长句；
- 关系 owner 不明确；
- persona 同名或实体归属冲突。

A3-L1.5 的目标是：

> 利用 LLM 对复杂关系归属做结构化预标注，降低 A3-L2 人工确认成本，但不替代人工真值。

## 2. 明确不做什么

A3-L1.5 不做以下事情：

- 不直接生成或修改正式 persona YAML；
- 不修改 A3-L1 的 `mapping_candidate_id`、`mapping_status` 或候选原文；
- 不修改 #24 生成的 `mapping_risk_tier`；
- 不根据 annotation score 或 benchmark 标签选择样本；
- 不处理数据质量和角色分类审核；
- 不执行 A5 target constraint linking；
- 不在 `run_layer1.py` 主流程中同步调用模型；
- 不进入在线候选回复生成、检测或重生成链路。

A3-L1.5 读取 A3-L1 产物，单独输出版本化 proposal 文件，不覆盖原始 candidates。

## 3. 状态机

```text
A3-L1 规则候选             A3-L1.5（可选离线辅助）       A3-L2（人工）
      │                              │                         │
      ├─ auto_mapped ────────────────┼─────────────────────────┤
      │                              │                         │
      └─ needs_review ──可选────────► llm_proposed ──确认────► human_confirmed
                                     │             └─否决────► rejected
                                     └─ abstain ──────────────► pending / 人工直接判断
                                                               │
                                                   schema 不支持► unsupported
```

规则：

- `llm_proposed` 不是 `mapping_status` 的替代值；
- 一条候选可以同时保留 `mapping_status=needs_review` 和 LLM proposal；
- `llm_proposed` 不得未经人工变成 `human_confirmed`；
- 人工可以跳过 A3-L1.5，直接在 A3-L2 判断原始候选。

## 4. 调用范围：按 mapping risk 选择，不按 benchmark 标签选择

A3-L1.5 不对全部候选运行模型。样本选择使用 #24 定义的 `mapping_risk_tier` 和 `mapping_risk_flags`。

### 优先处理

1. **MR0 中的关系归属风险**
   - `context_dependent == true`
   - `persona_resolution_pending == true`
   - 重点判断共指、省略主语和 owner 归属
2. **MR1 relationship needs_review**
   - 关系类型已有候选，但 owner、target 或 status 仍需确认

### 选择性处理

- MR2 unknown：只有存在明确实体/关系线索时才进入预标注；纯长尾背景描述不强行包装成 relationship；
- MR3/MR4：根据人工成本和首批效果分层抽样。

### 不作为调用依据

以下字段不参与 A3-L1.5 调度：

- `source_annotation_score`
- `source_semantic_support_review_pending`
- benchmark 正负类标签
- A5 target constraint 状态

这些字段分别属于 A2/A6 数据质量链或 A5 benchmark 链。

### 与 auto_mapped 审计池的关系

风险等级与发布审计池正交。

未来可能出现：

```text
mapping_status = auto_mapped
persona_resolution_pending = true
mapping_risk_tier = MR0
```

这种候选可以进入 A3-L1.5/A3-L2 关系归属确认，但仍必须保留在完整 `auto_mapped_audit_pool` 中。A3-L1.5 不得通过风险分层缩小 `verify_release_csv.py` 的审计范围。

## 5. 输入契约：必须提供完整事实

调用前按 `persona_id + source_fact_text` 去重。同一条完整 profile fact 可能生成多个候选，应一次性提供给模型，避免把已经切碎的 segment 单独判断。

示例：

```json
{
  "persona_id": "persona_丰兰息_xxxxxx",
  "persona_name": "丰兰息",
  "source_fact_text": "在他的生活中，最为重要的人是他的妻子风惜云，也是他的挚爱，她的大哥是风写月，父亲是风行涛",
  "mapping_risk_tier": "MR0",
  "mapping_risk_flags": ["context_dependent"],
  "rule_candidates": [
    {
      "mapping_candidate_id": "cand:...",
      "relation": "spouse",
      "subject": "风惜云",
      "mapping_status": "auto_mapped"
    },
    {
      "mapping_candidate_id": "cand:...",
      "relation": "sibling",
      "subject": "风写月",
      "mapping_status": "needs_review",
      "context_dependent": true
    },
    {
      "mapping_candidate_id": "cand:...",
      "relation": "parent",
      "subject": "风行涛",
      "mapping_status": "needs_review",
      "context_dependent": true
    }
  ],
  "allowed_relation_types": ["spouse", "parent", "child", "sibling"],
  "allowed_relation_status": ["current", "former", "unknown"]
}
```

`allowed_relation_types` 和 `allowed_relation_status` 必须直接来自 `persona_schema` 枚举，不能由 prompt 单独维护另一份词表。

## 6. 输出契约：输出实体归属，不直接输出正式 P 约束

示例：

```json
{
  "entities": [
    {"entity_id": "E0", "name": "丰兰息", "role": "persona"},
    {"entity_id": "E1", "name": "风惜云", "role": "other"},
    {"entity_id": "E2", "name": "风写月", "role": "other"},
    {"entity_id": "E3", "name": "风行涛", "role": "other"}
  ],
  "relations": [
    {
      "owner_entity_id": "E0",
      "relation": "spouse",
      "target_entity_id": "E1",
      "status": "current",
      "evidence_span": "他的妻子风惜云"
    },
    {
      "owner_entity_id": "E1",
      "relation": "sibling",
      "target_entity_id": "E2",
      "status": "current",
      "evidence_span": "她的大哥是风写月"
    },
    {
      "owner_entity_id": "E1",
      "relation": "parent",
      "target_entity_id": "E3",
      "status": "current",
      "evidence_span": "父亲是风行涛"
    }
  ],
  "unresolved_references": [],
  "abstain_reason": null
}
```

只有 owner 对应 `role=persona` 的 relation 才能生成 `llm_proposed` 候选。识别到但属于其他实体的关系必须保留在结构化结果中用于解释，但不得写入目标 persona 的候选约束。

`abstain_reason` 非空时，整条 fact 不生成 proposal，保留给人工判断。

## 7. 强制校验

真实校验逻辑以 `layer1_5_types.py` 和对应测试为准，文档不维护第二份伪代码。

当前至少校验：

- `evidence_span` 非空且是 `source_fact_text` 的精确子串；
- relation/status 属于 persona schema 枚举；
- entities 中恰好一个 `role=persona`；
- entity ID 唯一；
- owner/target 引用必须存在；
- `abstain_reason` 为非空字符串时 relations 必须为空；
- 空字符串 `abstain_reason` 非法。

校验失败的模型输出不得进入 proposal 文件，只能记录错误并转人工。

## 8. Provenance

每次调用必须记录：

```json
{
  "layer1_5_task_id": "l15:persona_id:source_fact_hash12",
  "source_candidate_ids": ["cand:..."],
  "mapping_risk_tier": "MR0",
  "llm_review": {
    "model_provider": "...",
    "model_name": "...",
    "model_version": "...",
    "prompt_version": "a3_layer15_v0.1",
    "input_hash": "sha256(...) ",
    "raw_model_output": {},
    "parsed_decision": {},
    "validation_passed": true,
    "review_timestamp": "...",
    "decision_source": "llm_proposed"
  }
}
```

`layer1_5_task_id` 标识一次完整 fact 判断任务；`source_candidate_ids` 连接 A3-L1 候选、LLM proposal 和 A3-L2 人工结论。

## 9. Extractor + Verifier 可选增强

首版只实现 Extractor。完成第一批 MR0 关系归属样本评估后，再决定是否增加 Verifier。

Verifier 仅检查：

- owner/target 是否错配；
- evidence 是否可回指；
- relation 是否越权；
- 输出是否与 schema 冲突。

Extractor 与 Verifier 不一致时转人工，不自动选择其中一个结果。

## 10. 与 A3-L2 和 A5 的边界

```text
A3-L1 candidates
       ↓
A3-MC mapping risk
       ↓
A3-L1.5 llm_proposed（可选）
       ↓
A3-L2 human_confirmed / rejected / unsupported
       ↓
P snapshot
       ↓
A5-Target / B2-SIGNAL
```

A5 只能消费 A3-L2 已发布的 P snapshot。A3-L1.5 不读取 A5 标签，也不为 benchmark 直接生成 target constraint。

## 11. 小模型或蒸馏

当前不创建蒸馏实现任务。

只有在以下条件之一成立后再评估：

- 已积累跨多个 persona、多个关系归属模式的高质量 `human_confirmed` 数据；
- LLM 离线预标注成本或延迟成为可观测瓶颈。

未来训练数据必须保留 raw output、parsed output、input hash 和人工最终结论。潜在方案可以是窄任务的实体归属分类模型，不预设必须蒸馏生成式 LLM。

## 12. 当前可实施范围

当前已经完成：

- `EntityRef`、`RelationProposal`、`Layer15Input`、`Layer15Output` 数据结构；
- `validate_llm_output()` 纯代码校验；
- 对应单元测试。

#23 后续需要实现：

- 独立离线 runner；
- prompt 与模型适配器；
- 版本化 `layer1_5_proposals.json`；
- MR0 关系归属样本离线评估报告。

不在本阶段实现：在线调用、API key 管理、运行时依赖、自动进入 P snapshot。