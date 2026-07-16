# 人设一致性与对话策略管理

本项目用于研发数字人的人设一致性控制、对话策略管理以及大模型统一调用能力。

项目由两个业务小组共同开发：

- 人设一致性组：负责人设一致性检测与控制。
- 对话策略组：负责对话状态分析与策略选择。
- 大模型接口：由两个小组共同维护。
- 黄宁：负责跨模块协调以及 `main` 分支的最终审核与合并。

> 当前项目处于初始化阶段，具体接口和运行方式将随功能开发持续完善。

## 一、目录架构

```text
digital-human-persona-strategy/
├─ README.md
├─ LICENSE
├─ requirements.txt					# Python 依赖列表
├─ .gitignore
├─ pipeline.py						# 组合人设一致性、对话策略和大模型接口的统一入口
│
├─ persona_consistency/				# 黄宁：人设一致性
│  ├─ __init__.py				   
│  ├─ checker.py				   # 人设一致性检查的主要入口	
│  ├─ models.py					   # 人设一致性模块使用的数据结构
│  └─ config.yaml				   # 人设一致性模块配置
│
├─ dialogue_strategy/				# 静远：对话策略管理
│  ├─ __init__.py
│  ├─ manager.py				   # 对话策略管理和策略选择入口
│  ├─ models.py					   # 对话策略模块使用的数据结构
│  └─ config.yaml·				   # 对话策略模块配置
│
├─ llm_clients/						# 两组共同维护
│  ├─ __init__.py
│  ├─ base.py					   # 大模型客户端统一接口
│  ├─ aliyun.py				
│  └─ tencent.py
│
├─ tests/							# 单元测试和回归测试
│  └─ .gitkeep
│
└─ docs/							# 架构设计、技术方案和项目说明
   └─ architecture.md
```

### 模块依赖关系

```text
pipeline.py
├── persona_consistency ──→ llm_clients
└── dialogue_strategy ────→ llm_clients
```

原则上，`persona_consistency` 和 `dialogue_strategy` 不直接互相依赖。需要组合调用时，由 `pipeline.py` 负责协调。

## 二、分支说明

项目保留三个长期分支：

| 分支           | 作用                             | 管理人           |
| -------------- | -------------------------------- | ---------------- |
| `main`         | 稳定主分支，只保存经过审核的代码 | 总负责人         |
| `dev-persona`  | 人设一致性组的集成分支           | 人设一致性负责人 |
| `dev-dialogue` | 对话策略组的集成分支             | 对话策略负责人   |

### 临时开发分支

实际功能开发必须在临时分支上进行，不直接修改三个长期分支。

| 分支格式             | 用途                           |
| -------------------- | ------------------------------ |
| `feature/persona-*`  | 人设一致性功能开发             |
| `feature/dialogue-*` | 对话策略功能开发               |
| `feature/llm-*`      | 大模型接口开发                 |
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
```

示例：

```text
feat(persona): add consistency checker
feat(dialogue): add strategy selector
feat(llm): add aliyun model client
fix(pipeline): handle empty dialogue context
docs: update development workflow
```