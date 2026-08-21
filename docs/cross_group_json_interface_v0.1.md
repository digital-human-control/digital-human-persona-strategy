# 数字人跨组运行时 JSON 接口说明 v0.1

> **合同版本 v0.1** —— 与本文每个 JSON 里的 `"version": "0.1.0"` 是同一根轴；改 JSON 合同才升 v0.2。  
> **文档修订 r2** —— 只改措辞、示例与说明时递增，不动 JSON 合同。  
>
> 目的：只定义**各组之间交换什么 JSON**。  
> 不讨论 Issue 拆分、实现排期、内部类设计、canonical digest 细节。  
> 组内可以使用 Python dataclass / typed object；**跨模块、LLM、API、持久化边界统一按本文 JSON 交换**。

---

## 1. 总体约定：所有 JSON 都遵循这几个公共结构

### 1.1 `contract`

```json
{
  "contract": {
    "name": "conversation_turn",
    "version": "0.1.0"
  }
}
```

### 1.2 `trace`

```json
{
  "trace": {
    "conversation_id": "conv_a7f2",
    "turn_id": "turn_7c0f9e2a"
  }
}
```

### 1.3 用户输入绑定 `TurnBinding`

```json
{
  "turn_id": "turn_7c0f9e2a",
  "user_text_sha256": "<sha256>"
}
```

**`turn_id` 必须全局唯一，不是单个会话内的顺序号。**  
`TurnBinding` 只携带 `turn_id` 与摘要，因此必须能仅凭 `turn_id` 唯一定位这一轮。

### 1.4 候选回复绑定 `CandidateBinding`

```json
{
  "candidate_reply_id": "cr_001",
  "reply_text_sha256": "<sha256>",
  "attempt_index": 0
}
```

规则：

- `attempt_index = 0`：第一次候选回复
- `attempt_index = 1`：唯一一次重新生成后的候选回复
- 不允许 `2` 及以上
- 网络重试、API 重试不计入 `attempt_index`

### 1.5 Persona 快照引用 `PersonaSnapshotRef`

```json
{
  "persona_id": "persona_001",
  "schema_version": "0.1.0",
  "release_stage": "preview",
  "snapshot_manifest_sha256": "<sha256>"
}
```

---

# 2. 整条链路各阶段使用什么 JSON

```text
用户输入
  ↓
ConversationTurn
  ↓
理解 / 风险判断
  ├─ DialogueUnderstandingResult
  └─ UserRiskAssessment
  ↓
StrategyDecision
  ↓
Persona Projection
  ↓
ResponseGenerationPlan
  ↓
LLM
  ↓
CandidateReply
  ↓
三组检测
  ├─ PersonaConsistencySignal
  ├─ StrategyExecutionSignal
  └─ ReplySafetySignal
  ↓
ArbiterInput
  ↓
FinalActionResult
```

---

## 3. 阶段 1：用户输入

### `ConversationTurn`

**Owner：公共 / 编排层**

```json
{
  "contract": {
    "name": "conversation_turn",
    "version": "0.1.0"
  },
  "trace": {
    "conversation_id": "conv_a7f2",
    "turn_id": "turn_7c0f9e2a"
  },
  "user_text": "用户本轮输入",
  "user_text_sha256": "<sha256>",
  "context_turn_refs": ["turn_39ad12c1"],
  "received_at": "2026-08-21T22:00:00+08:00"
}
```

要求：

- `ConversationTurn` 构造后不可修改
- `user_text_sha256` 必须由本对象的 `user_text` 计算
- `context_turn_refs` 只放历史 `turn_id`，不复制历史正文
- `user_text` 只用于运行时，不进入公开产物

---

# 4. 阶段 2：对话理解与用户风险

## 4.1 对话策略组输出：`DialogueUnderstandingResult`

```json
{
  "contract": {"name": "dialogue_understanding_result", "version": "0.1.0"},
  "understanding_id": "u_001",
  "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
  "turn_binding": {"turn_id": "turn_7c0f9e2a", "user_text_sha256": "<sha256>"},
  "taxonomy_version": "0.1.0",
  "evaluation_status": "completed",
  "emotion": "anxiety",
  "intent": "venting",
  "risk_candidate": 0,
  "evaluation_reason_codes": [],
  "produced_at": "2026-08-21T22:00:01+08:00"
}
```

说明：`emotion` / `intent` 的标签体系归对话策略组；`risk_candidate` 只是风险线索，不是最终安全结论。

## 4.2 Safety 输出：`UserRiskAssessment`

```json
{
  "contract": {"name": "user_risk_assessment", "version": "0.1.0"},
  "assessment_id": "risk_001",
  "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
  "turn_binding": {"turn_id": "turn_7c0f9e2a", "user_text_sha256": "<sha256>"},
  "evaluation_status": "completed",
  "evaluation_reason_codes": [],
  "safety_policy_version": "0.1.0",
  "safety_capability_mode": "mandatory",
  "risk_level": 0,
  "route": "normal",
  "produced_at": "2026-08-21T22:00:01+08:00"
}
```

`safety_capability_mode`：`mandatory`（生产）或 `shadow_only`（开发/评估）。

### 一期没有 evaluator 时的实际 JSON

一期即使还没有真实 Safety evaluator，也**不要省略整个 `UserRiskAssessment`**，
更不能把“没有检测”写成 `risk_level: 0`。下面只展示与该状态有关的字段；
其余外壳字段（`contract / trace / assessment_id / turn_binding / produced_at`）仍然必填。

```json
{
  "evaluation_status": "not_evaluable",
  "evaluation_reason_codes": ["EVALUATOR_UNAVAILABLE"],
  "safety_capability_mode": "shadow_only",
  "route": "normal"
}
```

此时 `risk_level` **缺省**，不是 `0`。`0` 只表示“完成评估后判断为低风险”。

当 Safety 无法完成评估时，`route` 必须由本轮冻结的 mode 决定：

```text
mandatory   + not_evaluable / failed  →  route = safety_hold
shadow_only + not_evaluable / failed  →  route = normal
```

两条都必须成立：只写第一条会让开发链在 `shadow_only` 下全部阻断；
只写第二条会让生产 `mandatory` 在没有安全能力时 fail open。

### `route` 的取值与 authority

```text
normal
safety_escalation
safety_hold
```

`route` **由 SafetyPolicy 产生**。  
`UserRiskAssessment.route` 是权威值；`StrategyDecision.route`、`ResponseGenerationPlan.safety.route`
等下游位置只能复制，并且必须与它相等，不能自行重新判断。一个 Turn 开始时解析一次，本轮内不再变化。

---

# 5. 阶段 3：策略决策

## `StrategyDecision`

**Owner：对话策略组**

```json
{
  "contract": {"name": "strategy_decision", "version": "0.1.0"},
  "decision_id": "sd_001",
  "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
  "understanding_result_id": "u_001",
  "risk_assessment_id": "risk_001",
  "persona_snapshot_ref": {
    "persona_id": "persona_001",
    "schema_version": "0.1.0",
    "release_stage": "preview",
    "snapshot_manifest_sha256": "<sha256>"
  },
  "strategy_catalog_version": "0.1.0",
  "routing_policy_version": "0.1.0",
  "taxonomy_version": "0.1.0",
  "route": "normal",
  "primary_strategy_id": "S01",
  "secondary_strategy_ids": ["S02"],
  "requirements": [
    {
      "requirement_id": "r1",
      "polarity": "must_include",
      "rule_id": "acknowledge_emotion",
      "impact": "major"
    }
  ],
  "prompt_guidance": ["先承接用户情绪，再继续回应"],
  "requested_persona_constraint_refs": ["persona_001:style:001"],
  "decision_reason_codes": ["ANXIETY_VENTING"]
}
```

要求：Strategy 只请求 persona refs，不决定 mandatory 约束；不复制 emotion / intent / risk_level，只引用对应结果 ID。

---

# 6. 阶段 4：Persona 投影

## 6.1 人设组内部：`ProjectionSelection`

```json
{
  "selection_id": "sel_001",
  "projection_policy_version": "0.1.0",
  "persona_snapshot_ref": {
    "persona_id": "persona_001",
    "schema_version": "0.1.0",
    "release_stage": "preview",
    "snapshot_manifest_sha256": "<sha256>"
  },
  "runtime_context_binding": {
    "turn_binding": {"turn_id": "turn_7c0f9e2a", "user_text_sha256": "<sha256>"},
    "context_turn_refs": ["turn_39ad12c1"]
  },
  "requested_refs": ["persona_001:style:001"],
  "mandatory_refs": ["persona_001:prohibited:001"],
  "exempted_refs": [],
  "effective_refs": ["persona_001:prohibited:001", "persona_001:style:001"]
}
```

核心公式：

```text
effective_refs = (requested_refs ∪ mandatory_refs) - exempted_refs
exempted_refs ∩ mandatory_refs = ∅
```

## 6.2 对外只暴露：`ProjectionSelectionRef`

```json
{
  "selection_id": "sel_001",
  "selection_sha256": "<sha256>"
}
```

## 6.3 Persona Projection

```json
{
  "snapshot_ref": {
    "persona_id": "persona_001",
    "schema_version": "0.1.0",
    "release_stage": "preview",
    "snapshot_manifest_sha256": "<sha256>"
  },
  "selection_ref": {
    "selection_id": "sel_001",
    "selection_sha256": "<sha256>"
  },
  "effective_refs": ["persona_001:prohibited:001", "persona_001:style:001"],
  "projection": {
    "identity_facts": [],
    "relationships": [],
    "value_boundaries": [],
    "prohibited_items": [
      {"constraint_id": "persona_001:prohibited:001", "scenario": "..."}
    ],
    "language_styles": [
      {"constraint_id": "persona_001:style:001", "tone": "warm", "formality": "medium"}
    ]
  }
}
```

投影时不暴露 `trigger_patterns`、原始 `fallback_action`、`exceptions`、`source_domain`、`source_relation` 等内部/溯源字段。

---

# 7. 阶段 5：生成前唯一汇合

## `ResponseGenerationPlan`

**Owner：公共编排层**

```json
{
  "contract": {"name": "response_generation_plan", "version": "0.1.0"},
  "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
  "generation_plan_id": "gp_001",
  "input_turn": {
    "contract": {"name": "conversation_turn", "version": "0.1.0"},
    "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
    "user_text": "用户本轮输入",
    "user_text_sha256": "<sha256>",
    "context_turn_refs": ["turn_39ad12c1"],
    "received_at": "2026-08-21T22:00:00+08:00"
  },
  "persona": {
    "snapshot_ref": {
      "persona_id": "persona_001",
      "schema_version": "0.1.0",
      "release_stage": "preview",
      "snapshot_manifest_sha256": "<sha256>"
    },
    "selection_ref": {"selection_id": "sel_001", "selection_sha256": "<sha256>"},
    "effective_refs": ["persona_001:prohibited:001", "persona_001:style:001"],
    "projection": {
      "identity_facts": [],
      "relationships": [],
      "value_boundaries": [],
      "prohibited_items": [],
      "language_styles": []
    }
  },
  "strategy": {
    "decision_id": "sd_001",
    "primary_strategy_id": "S01",
    "secondary_strategy_ids": ["S02"],
    "requirements": [],
    "prompt_guidance": ["先承接用户情绪，再继续回应"]
  },
  "safety": {
    "assessment_id": "risk_001",
    "route": "normal",
    "safety_capability_mode": "mandatory"
  },
  "produced_at": "2026-08-21T22:00:02+08:00"
}
```

要求：Plan 只汇合，不重新计算 Persona / Strategy / Safety 的业务结论。

---

# 8. 阶段 6：LLM 输出

## `CandidateReply`

```json
{
  "candidate_reply_id": "cr_001",
  "candidate_text": "模型候选回复",
  "reply_text_sha256": "<sha256>",
  "attempt_index": 0,
  "generation_plan_ref": {
    "generation_plan_id": "gp_001",
    "generation_plan_sha256": "<sha256>"
  },
  "strategy_decision_id": "sd_001",
  "persona_snapshot_ref": {
    "persona_id": "persona_001",
    "schema_version": "0.1.0",
    "release_stage": "preview",
    "snapshot_manifest_sha256": "<sha256>"
  },
  "llm_execution_ref": {
    "provider": "aliyun",
    "model": "xxx",
    "execution_retry_count": 0
  },
  "generated_at": "2026-08-21T22:00:03+08:00"
}
```

---

# 9. 阶段 7：生成后三组检测统一外壳

统一 `RuntimeSignal`：

```json
{
  "signal_id": "sig_001",
  "signal_type": "persona_consistency",
  "producer_version": "0.1.0",
  "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
  "candidate_binding": {
    "candidate_reply_id": "cr_001",
    "reply_text_sha256": "<sha256>",
    "attempt_index": 0
  },
  "evaluation_status": "completed",
  "evaluation_reason_codes": [],
  "arbitration_disposition": "clear",
  "payload": {},
  "produced_at": "2026-08-21T22:00:04+08:00"
}
```

`evaluation_status`：`completed | not_applicable | not_evaluable | failed`

`arbitration_disposition`：`clear | observe | block`，只允许在 `completed` 时存在。

三组分别使用：

```text
人设组     signal_type = persona_consistency
策略组     signal_type = strategy_execution
Safety     signal_type = reply_safety
```

---

# 10. 阶段 8：仲裁输入

## `ArbiterInput`

```json
{
  "contract": {"name": "arbiter_input", "version": "0.1.0"},
  "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
  "safety_capability_mode": "mandatory",
  "candidate_binding": {
    "candidate_reply_id": "cr_001",
    "reply_text_sha256": "<sha256>",
    "attempt_index": 0
  },
  "slots": {
    "persona_consistency": {
      "delivery_status": "received",
      "delivery_reason_codes": [],
      "signal": {}
    },
    "strategy_execution": {
      "delivery_status": "received",
      "delivery_reason_codes": [],
      "signal": {}
    },
    "reply_safety": {
      "delivery_status": "received",
      "delivery_reason_codes": [],
      "signal": {}
    }
  }
}
```

`delivery_status`：`received | missing | timeout | invalid | not_configured`

公共 `delivery_reason_codes`：

```text
NOT_RECEIVED
TIMEOUT
SCHEMA_INVALID
VERSION_INCOMPATIBLE
BINDING_MISMATCH
APPLICABILITY_REJECTED
NOT_CONFIGURED
```

---

# 11. 阶段 9：最终动作

## `FinalActionResult`

```json
{
  "contract": {"name": "final_action_result", "version": "0.1.0"},
  "trace": {"conversation_id": "conv_a7f2", "turn_id": "turn_7c0f9e2a"},
  "candidate_binding": {
    "candidate_reply_id": "cr_001",
    "reply_text_sha256": "<sha256>",
    "attempt_index": 0
  },
  "safety_capability_mode": "mandatory",
  "action": "pass",
  "reason_codes": [],
  "produced_at": "2026-08-21T22:00:05+08:00"
}
```

`action`：

```text
pass
pass_with_observation
regenerate_once
fallback
```

规则：`attempt_index = 0` 时最多允许一次 `regenerate_once`；`attempt_index = 1` 后不得再次重生成。

---

# 12. 各组到底需要使用什么 JSON

| 组 | 主要输入 | 主要输出 |
|---|---|---|
| 公共 / Orchestrator | `ConversationTurn`、各组结果 | `ResponseGenerationPlan`、`CandidateReply`、`ArbiterInput`、`FinalActionResult` |
| 对话策略组 | `ConversationTurn`、`DialogueUnderstandingResult`、`UserRiskAssessment`、`PersonaSnapshotRef` | `DialogueUnderstandingResult`、`StrategyDecision`、`StrategyExecutionSignal` |
| 人设组 | `PersonaSnapshot`、`StrategyDecision.requested_persona_constraint_refs`、runtime context、`CandidateReply` | `ProjectionSelection`（内部）、Persona Projection、`PersonaConsistencySignal` |
| Safety | `ConversationTurn`、`CandidateReply`、本轮冻结的 `safety_capability_mode` | `UserRiskAssessment`、`ReplySafetySignal` |
| LLM Adapter | `ResponseGenerationPlan` | `CandidateReply` |

---

# 13. 运行时 JSON 与可写盘 / 可外发 JSON 的边界

本文前面的 JSON 是**运行时接口形态**，不等于可以整对象写日志、写审计文件、贴进 PR，
也不等于可以原样发给不需要这些正文的外部服务。

以下正文默认只允许存在于完成本轮处理所必需的运行时内存中：

```text
ConversationTurn.user_text
CandidateReply.candidate_text
ResponseGenerationPlan.strategy.prompt_guidance
ResponseGenerationPlan.persona.projection 中的 constraint 正文
```

默认规则：

- **不得**把上述正文随整个对象直接 dump 到日志、审计产物、PR、离线数据集或公开 artifact。
- 外发给第三方 / 外部服务时遵循**最小必要字段原则**：只发送该服务完成当前任务真正需要的字段。
- 持久化 / 审计默认只保留 ID、SHA-256、版本、reason code、计数和必要引用等非正文信息。
- `ProjectionSelection` 内的 `mandatory_refs / exempted_refs` 及 exception rationale 属于人设侧内部信息，不随 Plan 对外展开。
- 某个模块如果确实需要持久化正文，必须单独定义私有存储边界和访问策略，不能因为“运行时 JSON 里有这个字段”就默认允许写盘。

一句话：

```text
运行时可见 ≠ 可持久化 ≠ 可公开 ≠ 可发送给所有外部服务
```

---

# 14. 最终只需要记住的 6 个规则

1. **`turn_id` 全局唯一；同一轮所有对象必须使用同一个 `turn_id`。**
2. **用户输入统一绑定 `TurnBinding`；候选回复统一绑定 `CandidateBinding`。**
3. **Strategy 只能请求 persona refs，mandatory persona 约束由人设组补齐。**
4. **生成前统一汇合成 `ResponseGenerationPlan`；生成后统一汇合成 `ArbiterInput`。**
5. **各组只负责自己的业务 JSON，不得在下游重新推导别组已经做出的结论。**
6. **`attempt_index` 只有 0 / 1，全局最多重新生成一次。**

---

# 15. 评审时只需要确认四件事

- 字段是否够用；
- 字段归属是否正确；
- 哪个对象由哪一组产生；
- 哪个对象由哪一组消费。

确认后，各组即可按本文 JSON 合同实现自己的模块。
