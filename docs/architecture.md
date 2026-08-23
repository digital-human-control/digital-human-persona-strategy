# 数字人人设一致性与对话策略管理架构

## 一、项目定位

本项目在商用大模型与数字人表现层之间增加一个可控中间层，实现：

- 人设一致性约束；
- 对话策略管理；
- 多信号统一编排；
- 离线评测与持续优化。

核心原则：

> 大模型负责生成候选内容，控制层负责判断候选内容是否符合角色约束和交互策略。

## 二、离线 P 资产建设

CharacterBench 数据处理、A3 映射和人工校准属于离线链路。

```mermaid
flowchart TB
    R["CharacterBench 原始数据"]
    A1["A1 数据预处理<br/>审核任务生成 / apply-decisions"]
    A2["A2<br/>数据质量与角色分类人工校准"]
    A6["A6<br/>双 Prompt 审核与人工仲裁"]
    L1["A3-L1<br/>确定性规则候选"]
    MC["A3-MC<br/>映射风险校准"]
    L15["A3-L1.5<br/>LLM 关系归属预标注<br/>可选离线辅助"]
    L2["A3-L2<br/>人工确认"]
    P["P snapshot<br/>preview / rc1 / v1.0"]
    TGT["A5-Target<br/>目标约束关联"]
    B["A5-Bench<br/>离线 benchmark"]

    R --> A1
    A1 --> A2
    A1 --> A6
    A2 --> A6
    A6 -. "review decision file" .-> A1
    A1 --> L1
    L1 --> MC
    MC --> L15
    MC --> L2
    L15 --> L2
    L2 --> P
    P --> TGT
    A6 --> TGT
    TGT --> B
    A6 --> B
```

边界：

- A2 建立人工校准集，A6 基于校准协议执行双 Prompt 审核和人工仲裁；
- A6 输出的 decision file 回流 A1 的 `apply-decisions` 模式，生成审核后数据版本；
- A5-Target 和 A5-Bench 只消费已经解决数据质量与角色分类问题的记录；
- A3-L1.5 不进入实时对话链；
- `llm_proposed` 必须经过 A3-L2 人工确认；
- A5 只消费指定版本 P snapshot，不反向修改 P；
- P、target linking 和 benchmark 都按 preview / rc1 / v1.0 分阶段发布；
- 是否可消费由具体版本产物决定，不由上游 Issue 是否关闭决定。

## 三、一期在线架构

```mermaid
flowchart TB
    U["用户输入"]
    P["共享人设画像 / 约束库<br/>P snapshot"]
    DSG["对话策略管理组<br/>策略选择与约束装配"]
    LLM["商用大模型生成"]
    Q["候选回复"]
    PCG["人设一致性组<br/>PersonaConsistencySignal"]
    SEG["对话策略组<br/>StrategyExecutionSignal<br/>合同草案"]
    A["FinalActionArbiter"]
    O["DialogueOrchestrator<br/>接口预留"]

    U --> DSG
    P -.-> DSG
    DSG --> LLM
    LLM --> Q
    Q --> PCG
    P -.-> PCG
    Q --> SEG
    PCG --> A
    SEG --> A
    A --> O
```

图中的 P 虚线边表示共享只读注入：

- 对话策略组读取 P snapshot 进行策略约束装配；
- 人设一致性组读取同一版本 P snapshot，对候选回复进行约束核对；
- 两个业务组都不得在运行时修改 P snapshot。

### 一期任务范围

一期范围必须显式按 Issue 枚举，不使用 `A1-A7` 之类会误包含 A7 的区间写法。

#### 共享契约与 P 资产

- #8 B1：`persona_schema_v0.1` 最小共享契约；
- #6 A1：CharacterBench 预处理与审核溯源；
- #7 A2：数据质量与角色分类人工校准集；
- #9 A3-L1：确定性规则映射；
- #24 A3-MC：映射风险分层与人工校准；
- #10 A3-L2：P snapshot preview / rc1 / v1.0；
- #23 A3-L1.5：LLM 关系归属离线预标注，可选辅助，不作为 P 发布硬阻塞。

#### Benchmark 与离线评估

- #25 A4：CharacterBench 维度覆盖矩阵；
- #11 A6：双 Prompt 数据质量与角色分类审核；
- #22 A5-Target：目标约束关联；
- #12 A5-Bench：benchmark preview / rc1 / v1.0；
- #13 B3：embedding 弱基线离线评估。

#### 在线合同与最小闭环

- #15 B2-SIGNAL：单轮 `PersonaConsistencySignal` 合同与检测接口；
- 对话策略组：`StrategyExecutionSignal` 合同草案；
- #16 PUB-0：公共信号、FinalAction 和仲裁规则合同。

### 一期可以分阶段完成

- `persona_snapshot_preview` 可先用于接口联调；
- `target_linking_preview` 和 `benchmark_preview` 可先用于字段和检测链验证；
- B2-SIGNAL 的 schema/接口冻结不等待 benchmark rc1；
- B3 可在 benchmark preview 上先跑通，在 rc1/v1.0 上形成可复现实验；
- 正式阈值和指标评估在 benchmark rc1/v1.0 后完成。

### 一期不包含

- #14 A7 后续 CharacterBench 文件接入与扩展规划；
- #17 B5 多尺度人设漂移监测；
- 完整 DialogueOrchestrator 实现；
- 小模型蒸馏；
- 自动策略优化闭环；
- 安全模块内部实现。

## 四、公共信号与动作合同

### 输入信号

```text
PersonaConsistencySignal
StrategyExecutionSignal
SafetySignal（接口预留）
regeneration_count
```

### FinalAction

```text
pass
pass_with_observation
regenerate_once
fallback
```

### 冻结原则

- FinalActionArbiter 是纯函数；
- 同一输入产生确定性结果；
- 全局最多重生成一次；
- 已重生成一次且仍未通过时必须 fallback；
- Arbiter 不直接调用大模型；
- 信号自身评估状态（`completed` / `not_applicable` / `not_evaluable` / `failed`）与
  信号交付状态（`received` / `missing` / `timeout` / `invalid` / `not_configured`）
  **分层处理**，并分别定义确定性降级语义；两层状态不得互相冒充。具体状态取值、字段与
  reason codes 以 `docs/cross_group_json_interface_v0.1.md` 的 `RuntimeSignal` /
  `ArbiterInput` 合同为**唯一 authority**，本文件不复制其枚举权威；
- 安全信号只预留接口，安全模块由独立负责人实现。

PUB-0 只冻结合同。后续实现再分别创建 Arbiter、Orchestrator 和可观测性任务。

## 五、B2-SIGNAL 边界

### 一期检测范围

仅覆盖已有数据和 P snapshot 能稳定支撑的单轮冲突：

- 身份事实矛盾；
- 已确认关系事实矛盾；
- 明确价值边界冲突。

### 暂不纳入一期

- `prohibited_items`：当前只有 schema 结构，缺少稳定 A3 映射来源；
- 部分 `language_style`：缺少可靠冻结约束；
- 多轮和跨会话漂移；
- 策略执行质量；
- 安全风险。

B2-SIGNAL 分两个验收阶段：

1. P0：冻结信号 schema 和单轮接口；
2. 后续：在 benchmark preview / rc1 上完成离线评估和阈值校准。

## 六、二期扩展

```mermaid
flowchart TB
    P["共享人设画像 / 约束库<br/>P snapshot"]
    I["意图 / 情绪识别小模型"]
    TEACH["大模型教师 / 兜底"]
    D["策略选择"]
    M["长期记忆检索"]
    C["约束装配"]
    L["大模型生成"]
    Q["候选回复"]
    PC["人设一致性检测"]
    SD["策略执行检测"]
    FA["最终动作仲裁"]
    DR["多尺度漂移监测"]
    OFF["离线批次 / 版本评估"]

    I --> D
    I --> TEACH
    TEACH --> D
    D --> C
    M --> C
    P -.-> C
    C --> L
    L --> Q
    Q --> PC
    P -.-> PC
    Q --> SD
    PC --> FA
    SD --> FA
    PC --> DR
    P -.-> DR
    DR --> OFF
```

二期图中的 P 仍是共享只读资源：

- P → C：约束装配读取目标角色约束；
- P → PC：人设一致性检测读取同一版本 P snapshot；
- P → DR：漂移监测结合 persona snapshot version 判断累积偏离与版本变化。

二期新增：

- #14 A7：后续 CharacterBench 文件和新数据源接入规划；
- #17 B5：片段级、跨会话级和离线批次/版本漂移；
- 意图/情绪识别小模型与大模型教师/兜底；
- 更完整的长期记忆；
- 策略执行检测；
- 持续评测与离线迭代闭环。

## 七、模块职责

### 人设一致性组

负责：

- persona schema；
- P snapshot；
- PersonaConsistencySignal；
- B3 离线弱基线；
- 二期人设漂移指标与监测。

不负责：

- 安全检测；
- 对话策略选择；
- StrategyExecutionSignal。

### 对话策略组

负责：

- 意图/情绪分析；
- 策略选择；
- 策略约束装配；
- StrategyExecutionSignal。

### 公共编排层

负责：

- signal 聚合；
- FinalActionArbiter；
- 全局 regenerate_once 计数；
- fallback；
- DialogueOrchestrator 接口与后续实现。

## 八、命名约定

- `A1/A2/A3/A4/A5/A6/A7`：离线数据、P 资产和 benchmark 链；
- `B1/B2/B3/B5`：人设一致性工程与评测能力；
- `B4`：原计划中的公共仲裁/编排职责已并入 `PUB-0`，不再创建独立 B4 Issue；
- `PUB-*`：跨组公共合同和编排能力；
- `MR0-MR5`：A3 映射风险等级；
- P0/P1/P2：GitHub Issue 业务优先级，不得与 mapping risk 混用；
- `batch`：只用于离线批次/版本监测，不作为运行时层级名称。
