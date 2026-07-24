# 人设一致性与对话策略管理

本项目用于研发数字人的人设一致性控制、对话策略管理以及大模型统一调用能力。

项目由两个业务小组共同开发：

- 人设一致性组：负责人设一致性检测与控制。
- 对话策略组：负责对话状态分析与策略选择。
- 大模型接口：由两个小组共同维护。
- 黄宁：负责跨模块协调以及 `main` 分支的最终审核与合并。

> 当前已完成共享人设约束契约 `persona_schema v0.1`，并加入
> CharacterBench A3 Layer1 离线映射、测试和版本化审计元数据。在线检测与
> 对话策略能力将继续按 GitHub Issue 分阶段实现。

## 一、目录架构

```text
digital-human-persona-strategy/
├─ README.md
├─ LICENSE
├─ requirements.txt                 # Python 依赖列表
├─ .gitignore
├─ pipeline.py                      # 在线模块的组合入口
│
├─ persona_schema/                  # 人设约束共享契约 v0.1
│  ├─ __init__.py
│  ├─ id_generator.py               # 确定性约束 ID
│  ├─ loader.py                     # 严格 YAML 读写
│  └─ models.py                     # 五类约束数据模型
│
├─ personas/                        # 版本化人设文件和示例
│  ├─ README.md
│  └─ examples/
│     └─ persona_bai_zhantang.yaml
│
├─ evaluation/                      # 离线评测与数据建设
│  ├─ __init__.py
│  └─ characterbench/
│     ├─ __init__.py
│     ├─ README.md
│     ├─ preprocessing/             # A1.5 原始数据清洗流水线
│     │  ├─ characterbench_pipeline.py
│     │  ├─ legacy_rules.py
│     │  └─ regression_check.py
│     ├─ mapping/                   # A3 Layer1 映射代码
│     ├─ audits/
│     │  └─ layer1_v4_14/           # 版本化审计与 manifest
│     └─ artifacts/
│        └─ README.md               # 正式快照管理说明
│
├─ persona_consistency/             # 人设一致性在线模块
│  ├─ __init__.py
│  ├─ checker.py                    # 人设一致性检查入口
│  ├─ models.py                     # 模块数据结构
│  └─ config.yaml                   # 模块配置
│
├─ dialogue_strategy/               # 对话策略在线模块
│  ├─ __init__.py
│  ├─ manager.py                    # 对话策略管理和选择入口
│  ├─ models.py                     # 模块数据结构
│  └─ config.yaml                   # 模块配置
│
├─ llm_clients/                     # 大模型统一调用接口
│  ├─ __init__.py
│  ├─ base.py
│  ├─ aliyun.py
│  └─ tencent.py
│
├─ tests/                           # 单元测试和回归测试
│  ├─ persona_schema/
│  │  └─ test_persona_schema.py
│  └─ evaluation/
│     └─ characterbench/
│        ├─ preprocessing/
│        │  └─ test_pipeline_regression.py
│        └─ mapping/
│           ├─ test_layer1_5_types.py
│           ├─ test_layer1_mapper.py
│           ├─ test_run_layer1_determinism.py
│           └─ test_verify_release_csv.py
│
└─ docs/                            # 架构设计、技术方案和项目说明
   ├─ architecture.md
   ├─ persona_schema_v0.1.md
   └─ characterbench/
      └─ layer1_5_design.md
```

### 模块依赖关系

```text
pipeline.py
├── persona_consistency ──→ llm_clients
└── dialogue_strategy ────→ llm_clients
```

原则上，`persona_consistency` 和 `dialogue_strategy` 不直接互相依赖。需要组合调用时，由 `pipeline.py` 负责协调。

### 共享人设约束

`persona_schema` 是在线人设一致性模块、对话策略模块与离线
CharacterBench 数据流程共同使用的契约。当前 v0.1 包含：

- 身份事实（`identity_facts`）
- 人物关系（`relationships`）
- 价值边界（`value_boundaries`）
- 禁止事项（`prohibited_items`）
- 语言风格（`language_style`）

约束 ID 由角色、约束类型、子类型和规范化内容确定性生成。详细定义见
[`docs/persona_schema_v0.1.md`](docs/persona_schema_v0.1.md)。

### CharacterBench 离线流程

CharacterBench 清洗、映射、人工审核和发布校验位于
`evaluation/characterbench/`，不进入在线对话调用链。

`preprocessing/`（A1.5 基线）把原始 CharacterBench 测试文件清洗成 A3
Layer1 的输入；`mapping/` 在此基础上做 A3 Layer1 规则映射。原始输入和处理后
的输出都只保存在本地：

```text
data/characterbench/raw/attribute_consistency_bot_test.json   # 清洗前，preprocessing 的输入
data/characterbench/processed/all_processed_records.json      # 清洗后，mapping 的输入
data/characterbench/processed/manifest.json
```

整个 `/data/` 目录由 `.gitignore` 忽略，不提交到仓库。当前 v1 数据：

- 记录数：250
- 文件大小：4,425,537 字节
- SHA-256：`e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f`
- 用途：Issue #9（A3 Layer1 自动映射）的输入与发布校验

审计记录与输入哈希、映射版本绑定，保存在
[`evaluation/characterbench/audits/layer1_v4_14/`](evaluation/characterbench/audits/layer1_v4_14/)。
完整使用方法见
[`evaluation/characterbench/README.md`](evaluation/characterbench/README.md)。

**已知问题（换行符）**：在 Windows 本地重新运行
`evaluation/characterbench/preprocessing/characterbench_pipeline.py` 生成
`all_processed_records.json` 时，输出换行符是 CRLF，而仓库里已冻结的版本是
LF——两者内容逐字节一致，但 SHA-256 不同。本地重新生成数据后，不要用本地
哈希覆盖 `data/characterbench/processed/manifest.json` 或审计文件里已冻结的
SHA-256，应始终以仓库中已发布的版本为准。

## 二、分支说明

项目保留一个稳定分支和三个小组集成分支：

| 分支           | 作用                             | 管理人           |
| -------------- | -------------------------------- | ---------------- |
| `main`         | 稳定主分支，只保存经过审核的代码 | 总负责人         |
| `dev-persona`  | 人设一致性组的集成分支           | 人设一致性负责人 |
| `dev-dialogue` | 对话策略组的集成分支             | 对话策略负责人   |
| `dev-llm`      | 大模型接口的集成分支             | 两组共同维护     |

### 临时开发分支

实际功能开发必须在临时分支上进行，不直接修改长期分支。

| 分支格式             | 用途                           |
| -------------------- | ------------------------------ |
| `feature/persona-*`  | 人设一致性功能开发             |
| `feature/dialogue-*` | 对话策略功能开发               |
| `feature/llm-*`      | 大模型接口开发                 |
| `feature/characterbench-*` | CharacterBench 离线评测开发 |
| `fix/persona-*`      | 修复人设一致性模块问题         |
| `fix/dialogue-*`     | 修复对话策略模块问题           |
| `fix/llm-*`          | 修复大模型接口问题             |
| `docs/*`             | 修改文档                       |
| `chore/*`            | 工程配置、目录结构等非业务修改 |

示例：

```text
feature/persona-consistency-check
feature/dialogue-strategy-selector
feature/llm-aliyun-client
feature/characterbench-layer1-mapping
fix/llm-request-timeout
docs/update-readme
```

分支名称统一使用英文小写，多个单词之间使用连字符。

## 三、人员分工

请将下表中的角色名称替换为实际成员姓名。

| 人员 |                           负责内容                           |
| :--: | :----------------------------------------------------------: |
| 黄宁 | 确定整体技术方向；协调两个小组；审核模块级 PR；将 `dev-persona` 和 `dev-dialogue` 合并到 `main` |
| 黄宁 | 审核本组 PR；维护 `dev-persona`；提交人设模块到 `main` 的 PR |
| 家乐 | 开发人设一致性功能；补充测试和文档；向 `dev-persona` 提交 PR |
| 静远 | 审核本组 PR；维护 `dev-dialogue`；提交对话策略模块到 `main` 的 PR |
| 代阳 | 开发对话策略功能；补充测试和文档；向 `dev-dialogue` 提交 PR  |

## 四、开发流程

### 人设一致性开发流程

```text
创建或认领任务
      ↓
从 dev-persona 创建功能分支
      ↓
开发、测试并提交代码
      ↓
创建 PR：功能分支 → dev-persona
      ↓
人设一致性负责人审核
      ↓
合并到 dev-persona
      ↓
创建 PR：dev-persona → main
      ↓
总负责人审核并合并
```

### 对话策略开发流程

```text
创建或认领任务
      ↓
从 dev-dialogue 创建功能分支
      ↓
开发、测试并提交代码
      ↓
创建 PR：功能分支 → dev-dialogue
      ↓
对话策略负责人审核
      ↓
合并到 dev-dialogue
      ↓
创建 PR：dev-dialogue → main
      ↓
总负责人审核并合并
```

### GitHub Project 状态

任务在看板中的状态建议按照以下流程更新：

```text
本周任务 → 进行中 → 组内审核 → 待合并 main → 已完成
```

| 状态        | 含义                                 |
| ----------- | ------------------------------------ |
| 本周任务    | 已进入本周计划，但尚未开始           |
| 进行中      | 已认领并开始开发                     |
| 组内审核    | 已提交第一级 PR，等待项目负责人审核  |
| 待合并 main | 已进入小组开发分支，等待总负责人审核 |
| 已完成      | 已合并到 `main`                      |

## 五、Git 操作命令

### 1. 首次克隆仓库

```bash
git clone https://github.com/digital-human-control/digital-human-persona-strategy.git
cd digital-human-persona-strategy
```

查看所有分支：

```bash
git branch -a
```

### 2. 人设一致性组开始开发

先同步小组开发分支：

```bash
git switch dev-persona
git pull origin dev-persona
```

创建功能分支：

```bash
git switch -c feature/persona-consistency-check
```

开发完成后提交：

```bash
git status
git add .
git commit -m "feat(persona): add consistency checker"
git push -u origin feature/persona-consistency-check
```

然后在 GitHub 创建 PR：

```text
feature/persona-consistency-check → dev-persona
```

### 3. 对话策略组开始开发

```bash
git switch dev-dialogue
git pull origin dev-dialogue
git switch -c feature/dialogue-strategy-selector
```

开发完成后提交：

```bash
git status
git add .
git commit -m "feat(dialogue): add strategy selector"
git push -u origin feature/dialogue-strategy-selector
```

然后在 GitHub 创建 PR：

```text
feature/dialogue-strategy-selector → dev-dialogue
```

### 4. 合并后清理临时分支

PR 合并后更新本地开发分支：

```bash
git switch dev-persona
git pull origin dev-persona
```

删除本地功能分支：

```bash
git branch -d feature/persona-consistency-check
```

如果远程分支没有在 GitHub 中自动删除：

```bash
git push origin --delete feature/persona-consistency-check
```

### 5. 开发分支合并到 main

该操作由对应负责人发起，由总负责人审核。

发起 PR：

```text
dev-persona → main
```

或者：

```text
dev-dialogue → main
```

总负责人合并后，各小组需要及时同步最新的 `main`。

同步人设一致性开发分支：

```bash
git switch main
git pull origin main

git switch dev-persona
git pull origin dev-persona
git merge main
git push origin dev-persona
```

同步对话策略开发分支：

```bash
git switch main
git pull origin main

git switch dev-dialogue
git pull origin dev-dialogue
git merge main
git push origin dev-dialogue
```

如果同步时发生冲突，应先解决冲突并完成测试，再推送开发分支。

## 六、提交信息规范

提交信息格式：

```text
<类型>(<模块>): <简短说明>
```

### 类型

| 类型       | 用途                 |
| ---------- | -------------------- |
| `feat`     | 新增功能             |
| `fix`      | 修复问题             |
| `docs`     | 修改文档             |
| `test`     | 新增或修改测试       |
| `refactor` | 重构代码             |
| `chore`    | 工程、配置或目录调整 |

### 模块

```text
persona
dialogue
llm
pipeline
schema
characterbench
```

示例：

```text
feat(persona): add consistency checker
feat(dialogue): add strategy selector
feat(llm): add aliyun model client
fix(pipeline): handle empty dialogue context
feat(characterbench): add deterministic Layer1 mapping
chore(characterbench): add Layer1 audit manifest
docs: update development workflow
```
