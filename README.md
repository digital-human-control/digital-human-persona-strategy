# 人设一致性与对话策略管理

本项目用于研发数字人的人设一致性控制、对话策略管理以及大模型统一调用能力。

项目由两个业务小组共同开发：

- 人设一致性组：负责人设约束资产、单轮一致性检测和漂移监测；
- 对话策略组：负责对话状态分析、策略选择和策略执行信号；
- 公共编排层：由两个小组共同维护信号合同、最终动作仲裁和运行编排；
- 大模型接口：由两个小组共同维护；
- 黄宁：负责跨模块协调以及 `main` 分支的最终审核与合并。

> 当前已经完成共享人设约束契约 `persona_schema v0.1`、CharacterBench A1 数据预处理基线、A3-L1 确定性规则映射和 A3-L1.5 数据契约。真实模型调用、P snapshot 正式发布、在线一致性检测和公共编排仍按 GitHub Issue 分阶段实现。

## 一、目录架构

```text
digital-human-persona-strategy/
├─ README.md
├─ LICENSE
├─ requirements.txt
├─ .gitignore
├─ pipeline.py                      # 在线模块组合入口（待实现）
│
├─ persona_schema/                  # B1：共享人设约束契约 v0.1
│  ├─ __init__.py
│  ├─ id_generator.py
│  ├─ loader.py
│  └─ models.py
│
├─ personas/                        # 版本化人设文件和示例
│  ├─ README.md
│  └─ examples/
│     └─ persona_synthetic_island_meteorologist.yaml
│
├─ evaluation/                      # 离线评测与数据建设
│  ├─ __init__.py
│  └─ characterbench/
│     ├─ README.md
│     ├─ preprocessing/             # A1：数据预处理与审核任务生成
│     ├─ mapping/                   # A3-L1 / A3-L1.5
│     ├─ audits/                    # 版本化规则审计与 manifest
│     └─ artifacts/                 # P snapshot / benchmark 发布说明
│
├─ persona_consistency/             # B2：人设一致性在线模块
│  ├─ __init__.py
│  ├─ checker.py
│  ├─ models.py
│  └─ config.yaml
│
├─ dialogue_strategy/               # 对话策略在线模块
│  ├─ __init__.py
│  ├─ manager.py
│  ├─ models.py
│  └─ config.yaml
│
├─ llm_clients/                     # 大模型统一调用接口
│  ├─ __init__.py
│  ├─ base.py
│  ├─ aliyun.py
│  └─ tencent.py
│
├─ tests/
│  ├─ persona_schema/
│  └─ evaluation/characterbench/
│     ├─ preprocessing/
│     └─ mapping/
│
└─ docs/
   ├─ architecture.md
   ├─ persona_schema_v0.1.md
   └─ characterbench/
      └─ layer1_5_design.md
```

## 二、核心架构

完整一期/二期边界见 [`docs/architecture.md`](docs/architecture.md)。

### 在线模块关系

```text
用户输入
   ↓
对话策略与约束装配
   ↓
商用大模型
   ↓
候选回复
   ↓
PersonaConsistencySignal + StrategyExecutionSignal
   ↓
FinalActionArbiter
   ↓
DialogueOrchestrator
```

`persona_consistency` 和 `dialogue_strategy` 不直接互相依赖。两个模块通过公共信号合同接入最终动作仲裁，组合调用由公共编排层负责。

### 共享人设约束

`persona_schema` 是在线人设一致性模块、对话策略模块与 CharacterBench 离线流程共同使用的契约。当前 v0.1 包含：

- 身份事实：`identity_facts`
- 人物关系：`relationships`
- 价值边界：`value_boundaries`
- 禁止事项结构：`prohibited_items`
- 语言风格结构：`language_style`

其中 `prohibited_items` 和部分 `language_style` 当前只保证 schema 结构，不代表 CharacterBench A3-L1 已能可靠映射出正式约束。无法可靠映射的维度必须显式标记 unsupported，不能伪造 P 内容。

约束 ID 由角色、约束类型、子类型和规范化内容确定性生成。详细定义见 [`docs/persona_schema_v0.1.md`](docs/persona_schema_v0.1.md)。

## 三、CharacterBench 离线链

CharacterBench 数据流程不进入在线对话调用链。

```text
A1 数据预处理与审核任务生成
  ├─→ A2 / A6：数据质量与角色分类审核
  └─→ A3-L1：确定性规则候选
             ↓
          A3-MC：映射风险校准
             ↓
          A3-L1.5：LLM 关系归属预标注（可选离线辅助）
             ↓
          A3-L2：人工确认并发布 P snapshot
             ↓
       ┌─────┴─────────┐
       ↓               ↓
 A5-Target         B2-SIGNAL
       ↓
 A5-Bench
```

### A1 输入与产物

原始输入和可重建数据只保存在本地：

```text
data/characterbench/raw/attribute_consistency_bot_test.json
data/characterbench/processed/all_processed_records.json
data/characterbench/processed/manifest.json
```

整个 `/data/` 目录由 `.gitignore` 忽略，不提交仓库。

**固定输入的身份与统计不在本文档里复述。** 唯一权威是 `evaluation/characterbench/audits/` 下**版本号最大**的那份 `layer1_v4_<N>/manifest.json`，其中 `input_file` 给出产物路径、`input_sha256` 给出身份，`input_records` / `total_candidates` / `auto_mapped` / `needs_review` 给出当前统计。

> 这里原先内联的是 `#39` **之前**的 SHA 与字节数。输入身份在 `#39` 变了，而这份副本没人记得改——它作为「当前固定输入」一直摆到 `#6B-2`。任何被复制到文档里的身份值都会变成这样一份无人维护的镜像，所以现在一份都不留。`tests/evaluation/characterbench/test_a1_identity_authority.py` 会在退役身份重新出现在文档里时转红。

A1 完成 decision 外置或跨平台换行修复后，如输出字节或候选数量发生变化，必须重新生成 manifest 和所有下游统计，不能继续沿用旧哈希验收。

### A3-L1 当前结果

当前固定输入下：

```text
mapping_candidates = 1899
auto_mapped = 34
needs_review = 1865
```

审计记录保存在：

[`evaluation/characterbench/audits/layer1_v4_14/`](evaluation/characterbench/audits/layer1_v4_14/)

4.15 流水线的发布 manifest 单独放在 [`evaluation/characterbench/audits/layer1_v4_15/`](evaluation/characterbench/audits/layer1_v4_15/)，通过 `reused_audit_artifact` 加 SHA-256 引用上面那份审计记录——#24 未改动规则层和 candidate ID，34 条记录无需重新生成。

完整运行方法见：

- [`evaluation/characterbench/README.md`](evaluation/characterbench/README.md)
- [`evaluation/characterbench/mapping/README.md`](evaluation/characterbench/mapping/README.md)

### 风险等级与发布审计

#24 已将旧 `review_priority/review_reason` 迁移为纯映射风险字段（旧字段已删除）：

```text
mapping_risk_tier     MR0-MR5
mapping_risk_reason
mapping_risk_flags
```

MR0-MR5 只描述映射风险，不定义发布审计池。发布审计池始终是全部 `mapping_status == auto_mapped` 候选，避免 `auto_mapped + persona_resolution_pending → MR0` 时漏出审计门禁。

当前固定输入下的分布：

```text
MR0=92  MR1=247  MR2=994  MR3=472  MR4=60  MR5=34
MR0 拆分：persona_resolution_pending=35  context_dependent=58  both=1
```

MR0 是本轮唯一的发布阻塞项，也是 #24 第二阶段两批人工校准集的划分依据。**该校准集尚未构建，#24 不能因为本轮合并而关闭。**

等级口径与正交性说明见
[`evaluation/characterbench/mapping/README.md`](evaluation/characterbench/mapping/README.md)。

### 已知换行问题

Windows 本地重跑旧 A1 基线时可能生成 CRLF，而当前冻结输入使用 LF。内容一致但 SHA-256 不同。#6 完成前，不应用本地重生成哈希覆盖当前 manifest；#6 完成后必须按新产物统一重跑下游统计。

## 四、分支说明

| 分支 | 作用 | 管理人 |
| --- | --- | --- |
| `main` | 稳定主分支，只保存经过审核的代码 | 总负责人 |
| `dev-persona` | 人设一致性组集成分支 | 人设一致性负责人 |
| `dev-dialogue` | 对话策略组集成分支 | 对话策略负责人 |
| `dev-llm` | 大模型接口集成分支 | 两组共同维护 |

实际功能开发必须从对应集成分支创建临时分支，不直接修改长期分支。

| 分支格式 | 用途 |
| --- | --- |
| `feature/persona-*` | 人设一致性功能 |
| `feature/dialogue-*` | 对话策略功能 |
| `feature/llm-*` | 大模型接口 |
| `feature/characterbench-*` | CharacterBench 离线流程 |
| `fix/persona-*` | 人设一致性修复 |
| `fix/dialogue-*` | 对话策略修复 |
| `fix/llm-*` | 大模型接口修复 |
| `docs/*` | 文档 |
| `chore/*` | 工程配置 |

## 五、人员分工

| 人员 | 负责内容 |
| --- | --- |
| 黄宁 | 整体技术方向、跨组协调、`main` 最终审核与合并、人设工程设计与验收 |
| 家乐 | CharacterBench 数据处理、审核任务和 A 线产物执行 |
| 静远 | 对话策略组接口与 `dev-dialogue` 维护 |
| 代阳 | 对话策略功能开发、测试与文档 |

## 六、开发流程

### 人设一致性组

```text
创建或认领 Issue
      ↓
从 dev-persona 创建功能分支
      ↓
开发、测试并提交
      ↓
功能分支 → dev-persona PR
      ↓
组内审核并合入 dev-persona
      ↓
dev-persona → main 集成 PR
      ↓
总负责人审核并合入 main
```

### 对话策略组

```text
创建或认领 Issue
      ↓
从 dev-dialogue 创建功能分支
      ↓
开发、测试并提交
      ↓
功能分支 → dev-dialogue PR
      ↓
组内审核并合入 dev-dialogue
      ↓
dev-dialogue → main 集成 PR
      ↓
总负责人审核并合入 main
```

### GitHub Project 状态

```text
本周任务 → 进行中 → 组内审核 → 待合并 main → 已完成
```

只有合入 `main` 才标记“已完成”。已进入 `dev-persona` 或 `dev-dialogue` 但尚未合入 `main` 的任务应保持 open，并标记为“待合并 main”。

## 七、基本 Git 操作

```bash
git clone https://github.com/digital-human-control/digital-human-persona-strategy.git
cd digital-human-persona-strategy
git fetch origin
git switch dev-persona
git pull origin dev-persona
git switch -c feature/persona-example
```

提交：

```bash
git status
git add <files>
git commit -m "feat: describe change"
git push -u origin feature/persona-example
```

合并后删除本地临时分支：

```bash
git switch dev-persona
git pull origin dev-persona
git branch -d feature/persona-example
```

## 八、提交与 PR 规范

常用提交前缀：

```text
feat:
fix:
docs:
test:
refactor:
chore:
```

PR 必须包含：

- 变更摘要；
- 对应 Issue；
- 测试命令与结果；
- 数据/契约变化说明；
- 版本、输入 SHA-256 和发布产物变化；
- 是否影响另一业务组。

跨组共享契约、公共编排或根目录公共文件修改，需要两个业务组共同审核。