# AGENTS.md

本文件只保留在本仓库几乎每次任务都需要的约束。任务特定、低频或证据密集的流程放到 repo skills / references，按需读取，不把它们常驻在每次 Codex 会话的上下文里。

## 0. 优先级、授权与完成标准

- **用户对当前任务的明确指令优先于 repo skill 的一般流程。** skill 用来补充任务知识，不得把已明确授权的工作重新变成逐步审批流程。
- 用户提出“帮我做 / 修 / 改 / 检查 / 创建”等动作请求时，按执行任务理解。在当前任务范围内，直接完成必要的只读、可逆和可审阅操作，包括定位文件、读取相关上下文、编辑、运行适当检查以及创建可审阅的分支或 PR。
- 不要因为“可能有风险”而提前停住。只有当缺失信息会实质改变结果，或下一步属于破坏性 / 不可逆操作、生产发布、外部公开、最终 PR merge、依赖安装、仓库外访问、或保密数据外传时，才需要确认。确认前先完成所有已经授权、能够安全完成的准备工作，让用户审的是具体结果。
- 如果某个 `SKILL.md` 要求提前确认、导致任务停在计划或第一版、或与用户明确意图冲突，指出该 skill 和冲突规则；除本文件的硬边界外，按用户任务继续。
- 任务完成默认意味着：请求的改动已落地，进行了与改动风险相称的验证，并报告实际结果。不要在还有明确、已授权的收尾工作时只给计划、半成品或“可以继续”。

## 1. 工作范围与保密边界

- 默认只在当前仓库内工作；不要扫描整个磁盘、用户目录或无关目录。用户给出仓库外的明确路径时，才访问该范围。
- **对当前仓库的明确任务已经授权读取和批量搜索完成任务所需的相关文件。** 不需要在每次读文件、搜索多个相关文件或做可逆编辑前再次询问。仍然遵守最小必要范围，不做无目的全仓通读。
- 可以访问公开网页和公开技术文档来核对公共信息，但不得把仓库里的私有内容、原始数据或未公开材料上传到搜索、paste、gist、第三方 API 或其他外部服务。
- `data/` 是本地且 gitignored 的数据目录。CharacterBench 没有明确再分发许可；原始数据和逐条正文不得进入仓库，包括角色名、`persona_id`、`mapping_candidate_id`、`source_fact_text`、`raw_fact_text`、`record_uid`、逐条 ID / hash 列表。仓库里只允许版本号、计数、布尔状态和聚合摘要。
- CI 的干净 checkout 没有 `data/`。依赖这些数据的测试应当正常 skip 并说明原因；不要用 `--ignore` 或等价方式把它们从 CI 命令中隐藏掉。
- 不要把密钥、凭证、个人敏感信息或未公开研究材料写入日志、临时产物、提交、PR/Issue 正文或无关输出。

## 2. Python 运行环境

**只使用项目的 Windows CPython：`.venv/Scripts/python.exe`。** 这是可复现性边界，不是风格偏好。

```bash
# 仓库根目录
./.venv/Scripts/python.exe -m pytest ...

# 从 .worktrees/<name> 目录
../../.venv/Scripts/python.exe -m pytest ...
```

- 不用 `python` / `python3` / `py` / `uv run` 代替，不新建虚拟环境，也不为了让测试能跑而换解释器。
- 不顺手安装、升级或新增依赖。依赖变更必须属于任务的明确范围，并按项目的独立 issue / owner review 流程处理。
- Windows 解释器看不到 WSL 的 `/tmp`；临时脚本或测试产物放在仓库可见路径并在完成后清理。
- 如果 sandbox / WSL interop 阻止规定解释器运行，不要用其他解释器制造“通过”数字。如实报告该项动态验证不可用，并把只能由代码阅读得到的结论标成静态推断。

## 3. 测试与验证

pytest 仍使用仓库的环境参数：

```bash
PYTHONIOENCODING=utf-8 ./.venv/Scripts/python.exe -m pytest <targets> -q \
  --basetemp=.pytest_tmp -p no:cacheprovider
rm -rf .pytest_tmp
```

验证强度按改动范围和风险决定，而不是机械地对每个改动跑同一套流程：

1. 先运行直接覆盖改动行为的最小有意义检查或 targeted tests。
2. 修改 runtime 代码、共享 fixture / 测试基础设施、会广泛影响行为的配置，或经过快速检查仍无法界定影响范围时，在 PR ready 前运行完整 suite。
3. 纯文档、治理文本、workflow 文案或其他低影响可逆改动，只运行真正消费这些文件的测试、解析/路径/治理检查以及仓库要求的 CI；**不要仅因为“发生了修改”就默认本地重跑完整 pytest**。同时不要假设 Markdown 天然与测试无关——若测试或 fixture 会读取它，就运行对应测试。
4. 不为可逆、低影响、只是镜像实现细节的变更新增形式化测试。已有适当检查通过后，只有新改动、失败或未解决疑点才扩大或重复测试。
5. 测试证据只归属于实际执行时的 commit / checkout。记录实际 SHA；PR synthetic merge commit 的结果属于 merge-candidate evidence，不冒充 exact head 的实跑结果。
6. 任何“通过”都必须来自实际执行；未执行就写“未验证”，不要把推断写成实测。

## 4. Skills 与按需流程

- 不要求普通任务预读所有 skills、仓库地图或大段设计文档。只读取与当前任务直接相关的材料。
- skill 的 `description` 只负责窄范围触发；skill 被选中后，也只读取完成当前分支工作流需要的 reference。
- **跨分支 runtime promotion 或 governance synchronization**：使用 `.agents/skills/cross-branch-governance/SKILL.md`。普通代码、文档、CI 修复或一般 PR 不使用它。
- **配置 `/auto-mode-setup` 或同类自动审批工具**时，才读取 `docs/agent/auto-mode-hard-blocks.md`。不要把那份英文派生块常驻复制回本文件。

## 5. 报告纪律

- 区分“实测”和“推断”；测试、字节 identity、CI、生产 canary 等证据写清楚实际来源。
- 发现早先判断错误时直接更正，不为保持叙述一致而保留错误结论。
- 完成后简要列出实际修改的文件、关键验证结果和仍然存在的阻塞；不要输出与用户决策无关的长过程日志。

## 6. 提交、责任域与 merge

- 提交信息正文用中文说明**为什么**这样改，不复述 diff。
- 新增仓库根目录文件或新的公共顶层目录时，同步检查 `.github/workflows/pr-path-check.yml` 的路径分类，避免制造未分类路径。
- 具体路径归属以 `.github/CODEOWNERS` 为准：人设一致性由 `@hn666` 负责，对话策略由 `@Jy1-Xu` 负责；公共或跨工作线内容按 CODEOWNERS 共同确认。PR 作者身份和谁点击 Merge 不改变责任域。
- PR 在人工合并前应满足适用于该改动的 required checks / CI。不要把不相关的额外测试当作“更安全”的默认替代品。
- **自动化、CI 和 agent 不执行最终 PR merge。** 可以准备分支、提交、PR、检查和修复；最终合并由团队成员人工完成。
