# 人设一致性与对话策略管理

本项目用于研发数字人的人设一致性控制、对话策略管理以及大模型统一调用能力。

项目由两个业务小组共同开发：

- 人设一致性组：负责人设约束资产、单轮一致性检测和漂移监测；
- 对话策略组：负责对话状态分析、策略选择和策略执行信号；
- 公共编排层：由两个小组共同维护信号合同、最终动作仲裁和运行编排；
- 大模型接口：由两个小组共同维护；
- 黄宁：负责跨模块协调以及 `main` 分支的最终审核与合并。

> 当前已经完成共享人设约束契约 `persona_schema v0.1`、CharacterBench A1 数据预处理基线、A3-L1 确定性规则映射、A3-L1.5 数据契约，以及 A3-MC 映射风险分层与人工校准集的**内存构建核心**。真实模型调用、P snapshot 正式发布、在线一致性检测和公共编排仍按 GitHub Issue 分阶段实现。
>
> A3-MC（`#24`）第二阶段的批次落盘、公开 manifest 与人工标注尚未开始，详见[第三节](#三characterbench-离线链)。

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
│     ├─ calibration/               # A3-MC：人工校准集内存核心（不写盘）
│     │  ├─ schema.py               #   标注数据合同与 pending 记录构造
│     │  ├─ validation.py           #   四态标注矩阵与 evidence 校验
│     │  ├─ sampling.py             #   确定性语义组轮转（无随机种子）
│     │  └─ build_calibration_set.py#   七个 selection group 的内存构建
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
│     ├─ mapping/
│     └─ calibration/               # 含 test_calibration_boundary.py：无写盘边界门禁
│
└─ docs/
   ├─ architecture.md
   ├─ persona_schema_v0.1.md
   ├─ cross_group_json_interface_v0.1.md   # 跨组运行时 JSON 接口合同
   └─ characterbench/
      ├─ layer1_5_design.md
      └─ a3_mc_calibration_design.md   # A3-MC 校准集设计与冻结合同
```

## 二、核心架构

完整一期/二期边界见 [`docs/architecture.md`](docs/architecture.md)。

各组之间实际交换的 JSON 形状——公共结构、逐阶段对象、谁产生谁消费——见
[`docs/cross_group_json_interface_v0.1.md`](docs/cross_group_json_interface_v0.1.md)。
那份只定义接口，不定义 Issue 拆分与实现排期。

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

**未来若 A1 输出字节、候选集合或候选数量实际发生变化，必须重新生成 manifest 与受影响的下游统计；不得继续沿用旧身份或旧数量验收。** 这是一条常驻规则，不绑定任何一次具体改动。

### A3-L1 当前结果

**统计值、当前发布版本与被复用的审计版本，同样不在本文档里复述**，理由与上一节相同。

当前统计（`total_candidates` / `auto_mapped` / `needs_review`）、当前发布 manifest，以及它经 `reused_audit_artifact` / `reused_audit_artifact_sha256` 引用的那份 auto_mapped 审计记录，**一律以 `evaluation/characterbench/audits/` 下按正式 authority 规则解析出的最高 `layer1_v4_<N>/manifest.json` 为准**。

> **这里刻意不给一段「找最高版本」的示例命令。** 解析规则已有唯一实现（`tests/evaluation/characterbench/release_manifest_authority.py`，`#6B-2`）；在 README 里再写一份，会变成第二套实现——和它要取代的那份数字镜像是同一个毛病，只是换了形态。

> 本节原先内联的是 `1899 / 34 / 1865`，并把发布 manifest 固定写成 `layer1_v4_15`。前者是 `#39` **之前**的分布，后者在 v4.17 发布后就指错了。**统计值、版本号与路径都会以同一种方式陈旧**，所以一份都不留。

规则层未随发布版本变化：`layer1_rule_version` 保持 `4.1`，`dedup_key` / candidate ID / `mapping_status` 均未改动，因此被复用的那份审计记录逐条继续有效，无需重新生成。**具体是哪一份、多少条，读权威 manifest。**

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

分布同样只由权威 manifest 给出，见其 `mapping_risk_tier_counts`（MR0–MR5）与 `mapping_risk_flag_counts`（`persona_resolution_pending` / `context_dependent` / `both`）。

> 这里原先内联的 `MR1=247 MR2=994 MR3=472` 也是 `#39` 之前的值，与上一节同批清理。

MR0 是本轮唯一的发布阻塞项，也是 #24 第二阶段两批人工校准集的划分依据。**该校准集尚未构建，#24 不能因为本轮合并而关闭。**

等级口径与正交性说明见
[`evaluation/characterbench/mapping/README.md`](evaluation/characterbench/mapping/README.md)。

### A3-MC 人工校准集当前进度

设计与冻结合同见 [`docs/characterbench/a3_mc_calibration_design.md`](docs/characterbench/a3_mc_calibration_design.md)。第二阶段拆成四个 PR：

| | 范围 | 状态 |
| --- | --- | --- |
| PR1 (`#28`) | `SourceOccurrence` 来源快照与共享映射链 | 已合并 |
| PR2 (`#29`) | 标注数据合同、四态校验、确定性抽样、七组内存构建 | 已合并 |
| PR3 (`#65`) | 私有批次序列化、公开 manifest、固定输入 149 条验收、字节级确定性 | 已合并进 `dev-persona`（`formal review submissions = 0`，见 `#24` 治理记录）；§14 技术验收合并时记录 58/58 PASS，`2026-08-14` 重审后 55 PASS / 3 FAIL（`#67`），`2026-08-15` `#68` B2-A（PR `#72`）合并后第 30 项凭新证据恢复 PASS（56 PASS / 2 FAIL），同日 B2-B（PR `#75`）合并后第 31 项凭新证据恢复 PASS（57 PASS / 1 FAIL），同日 B2-C（PR `#79`）合并后第 33 项凭新证据恢复 PASS，当前 **58 PASS / 0 FAIL**；恢复时命题同时收紧（第 30 项收紧为 release-boundary exact-int closure，第 31 项收紧为构造与 `replace()` 路径级，第 33 项收紧为构造边界与 current-state / release 边界两条，不声称任意构造后内存状态始终合法）。**`58 / 0` 是 PR3 §14 这 58 条的状态，不是 `#68` 的生命周期状态，两者互不蕴含**——B2-D（`require_valid_calibration_record()` 的 release 接线）不属于这 58 条、不进计数，已于 `2026-08-16` 由 PR `#82`（merge commit `da272d1`）完成；同轮前置 PR `#83`（merge commit `9629203`）修掉了因该接线首次变为 release 可达的一处 validator value-echo 诊断。`#68` 的开闭取决于它自己的验收清单 |
| PR4 (`#70`) | 人工决策摄入、字节级 bundle 绑定与严格批次重建、coverage / decision-set 语义、annotation state 产出 | 已合并进 `dev-persona`（`formal review submissions = 0`，同上）；终点为已验证的 artifact **bytes**，filesystem publication 接线登记为 integration debt |

**PR2 阶段只有内存核心；PR3 已新增 `calibration/io/` 持久化适配层。** 真实 `batch1.json` / `batch2.json` 仍只生成在 gitignored `/data/` 受控环境，不进入公开仓库。核心的无写盘边界由 `tests/evaluation/characterbench/calibration/test_calibration_boundary.py` 强制：

```text
calibration/*.py     纯内存 core，不得出现写盘调用，也不得依赖 calibration.io
calibration/io/      持久化适配层，已由 PR3 创建；唯一获准的 Python 子包
```

方向只允许 `calibration.io → core`。`io/` 是**唯一**获准存在的 Python 子包——否则任何人都能新建 `storage/writer.py` 把写盘藏进非递归 glob 之外。

固定输入下的目标批次为 149 条（Batch 1 = 58，Batch 2 = 91），分七个 selection group。**该数字是 PR3 的验收基线，不在 PR2 生产逻辑中硬编码**——它是输入身份、风险分布与抽样算法共同产生的实测值，三者任一变化都必须重新实测。

#### 数据边界

`mapping_candidate_id` 形如 `cand:persona_<角色名>_<6位sha1>:<16位摘要>`，**明文包含角色名**。因此公开 manifest 不保存 candidate ID 列表，也不保存逐条哈希，只保存**聚合**摘要、计数与版本号。批次正文含逐字原文，只留在本地 gitignore 的 `data/` 下。

代价要说清楚：去掉 ID 列表后，「七组两两不相交」不再能从公开 manifest 自证，它下沉为 builder 内部断言和持有私有批次一侧的回归测试。

### 行尾与字节确定性：三条责任线，不要混为一谈

```text
#31   仓库文本文件的 checkout / commit 行尾      .gitattributes 统一为 LF
#35   运行时 JSON serializer 的落盘字节合同       已解决
#6    A1 serializer 与 canonical 证据边界         已解决
```

**`#31` 管的是 Git，不是运行时。** `.gitattributes` 约束 Git 对仓库源文件的 checkout / commit 行尾规范化，**不约束 Python 运行时以文本模式写出的文件**——两者是不同的东西，`#31` 不能代 `#35` 或 `#6` 勾选。

**`#35` 已解决。** `run_layer1.py` 曾用 `Path.write_text()`（文本模式）写三个 JSON 产物，Windows 把 `\n` 翻成 `\r\n` 而 Linux 不翻，同一份 payload 因平台不同得到不同字节与 SHA-256。现由 `evaluation/characterbench/artifact_io.py` 的 `characterbench_pipeline_json_bytes_v1` 统一落盘，并由 `tests/evaluation/characterbench/test_artifact_io_gate.py` 的静态门禁防止写法回退。

**`#6` 已解决。** A1 侧使用同一个序列化合同；canonical 全量数据的端到端复验只能在持有本地 `data/` 的环境进行，CI 上相关 integration 以 `skipif` + reason 显式跳过，**不用 `--ignore` 把它们从 CI 视野里抹掉**。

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