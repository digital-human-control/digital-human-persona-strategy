# 数字人人设一致性与对话策略管理架构

## 一、项目定位

本项目在商用大模型与数字人表现层之间增加一个可控中间层，实现：

- 人设一致性约束；
- 对话策略管理；
- 多信号统一编排；
- 离线评测与持续优化。

核心原则：

> 大模型负责生成候选内容，控制层负责判断候选内容是否符合角色约束和交互策略。

## 二、一期架构

```mermaid
flowchart TB
    U[用户输入]
    P[共享人设画像 / 约束库]
    DSG[对话策略管理组\n策略选择与约束装配]
    LLM[商用大模型生成]
    Q[候选回复]
    PCG[人设一致性组\nPersonaConsistencySignal]
    A[FinalActionArbiter]
    O[DialogueOrchestrator]

    U --> DSG
    P --> DSG
    DSG --> LLM
    LLM --> Q
    Q --> PCG
    PCG --> A
    DSG --> A
    A --> O
```

一期范围：

- A1-A7：CharacterBench 数据建设、人设约束库建设；
- B2-SIGNAL：单轮人设一致性检测；
- PUB-0：公共信号合同设计。

不包含：

- 完整在线编排实现；
- 多轮漂移监测；
- 小模型蒸馏；
- 自动策略优化闭环。

## 三、二期扩展

```mermaid
flowchart TB
    I[意图/情绪识别小模型]
    T[大模型教师兜底]
    D[策略选择]
    M[长期记忆检索]
    C[约束装配]
    L[大模型生成]
    Q[候选回复]
    PC[人设一致性检测]
    SD[策略执行检测]
    FA[最终动作仲裁]

    I --> D
    I --> T
    T --> D
    D --> C
    M --> C
    C --> L
    L --> Q
    Q --> PC
    Q --> SD
    PC --> FA
    SD --> FA
```

二期新增：

- 意图/情绪识别模型；
- 长期记忆；
- 策略执行检测；
- 多尺度人设漂移监测；
- 离线迭代闭环。

## 四、模块边界

### 人设一致性组

负责：

- Persona schema；
- P snapshot；
- PersonaConsistencySignal。

不负责：

- 安全检测；
- 对话策略选择。

### 对话策略组

负责：

- 意图/情绪分析；
- 策略选择；
- StrategyExecutionSignal。

### 公共编排层

负责：

- signal 聚合；
- regenerate_once；
- fallback；
- 输出动作决策。

## 五、离线与在线隔离

CharacterBench 数据处理、A3 映射、人工校准属于离线链路。

在线链路只读取冻结后的 P snapshot，不直接调用 CharacterBench 流程。
