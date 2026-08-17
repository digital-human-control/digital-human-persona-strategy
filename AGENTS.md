# AGENTS.md

给在本仓库工作的编码 agent 的执行约定。Codex CLI 自动读取仓库根目录的 `AGENTS.md`；Claude Code 读 `CLAUDE.md`，其内容指向本文件。人类贡献者同样适用。

## 1. Python 解释器：只用项目 uv 环境

**一律使用 `.venv/Scripts/python.exe`。**

- 不使用 `python` / `python3` / `py` / `uv run`，不依赖 `PATH` 上碰到的解释器。
- 不新建虚拟环境，不下载或安装任何 Python，不 `pip install` / `uv add` / `uv pip install` 任何包。
- 依赖需要变动时先提 issue，不在实现 PR 里顺手装包。

这个 venv 是 **Windows CPython 3.13.5**，在 WSL 下通过 interop 调用：

```bash
# 正确
./.venv/Scripts/python.exe -m pytest ...
../../.venv/Scripts/python.exe -c "..."      # 从 .worktrees/<name> 下调用

# 错误
python -m pytest ...
uv run pytest ...
```

### 两个容易踩的坑

**WSL 的 `/tmp` 对这个解释器不可见。** 仓库根在 `/mnt/c/...` 下，Windows 与 WSL 两侧都能访问；但 `/tmp/...` 传给这个 Windows 解释器会被解释成 `C:\tmp\...`，报 `No such file or directory`。临时脚本要放在仓库目录内执行，跑完删除。

**沙箱可能拦住 WSL/Windows interop。** 典型报错：

```
<3>WSL (2 - ) ERROR: UtilBindVsockAnyPort:309: socket failed 1
```

遇到时**不要改用别的解释器代替**。用另一个 Python 跑出来的数字在这个仓库里不构成证据——版本、平台、标准库行为都可能不同，而本项目有大量结论依赖字节级和平台级行为。正确做法是如实报告「未取得动态验证」，并把结论标注为静态推断（例如「读标准库源码得出」）。**报告一个标注清楚的静态推断，远好于报告一个来路不明的实测数字。**

## 2. pytest 调用

每次都带 `--basetemp=.pytest_tmp -p no:cacheprovider`，跑完 `rm -rf .pytest_tmp`。需要看中文输出时前置 `PYTHONIOENCODING=utf-8`，否则终端里是乱码。

```bash
PYTHONIOENCODING=utf-8 ./.venv/Scripts/python.exe -m pytest tests/ persona_schema/ -q \
  --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

两个参数各治一件互不相干的事，都是环境问题，不要为此改代码：

| 参数 | 不带它会怎样 | 与 OneDrive 有关吗 |
| --- | --- | --- |
| `--basetemp=.pytest_tmp` | 默认 basetemp 是 `C:\Users\<user>\AppData\Local\Temp\pytest-of-<user>`，本机不可枚举，pytest 在 `os.scandir()` 处抛 `PermissionError: [WinError 5]`，所有使用 `tmp_path` 的测试集体 ERROR | **无关**。默认 temp 不在 OneDrive 下，也不是中文路径 |
| `-p no:cacheprovider` | 不报错，只是 `.pytest_cache/` 落进 OneDrive 同步的仓库目录 | 有关，但只是卫生要求 |

### 最终 head 必须跑全量

每个 PR 在进入最终合并判断前，必须在**最终待合并 head** 上实际运行仓库完整 pytest suite。

- 不得因为改动仅涉及 Markdown、workflow、配置文件或其他非 Python 文件而沿用上一轮全量结果。
- 不得因为生产代码字节未变而沿用上一轮全量结果。
- targeted tests、mutation / falsification、字节 golden、`compileall` 等都是**附加证据**，不能替代 full suite。
- dependency graph 只解释这条规则为什么必要，**不作为逐 PR 判断「这次能不能不跑」的程序**。本仓库已有测试直接或经 fixture 间接读取 `README` 与设计文档；靠扩展名或静态搜索判断测试依赖会漏边。
- 若因 §1 所述环境限制无法用规定解释器跑全量，如实登记「最终 head 未取得**本地**动态全量验证」，**不换解释器**，也不把旧 head 的结果记到当前 head 名下。本地失败只能证明本地没取得验证；另有 exact-head CI 时，不能由此推出该 head 完全没有动态验证。

**全量结果只归属于实际执行它的那个 commit。** final head 变化后，此前的全量结果不得直接记作新 head 的实测结果——即使 diff 看起来只改了文档，也要重新执行。

full suite 可以由符合 §1 的**本地执行**或 **CI** 提供，两者都算，但**不得互相冒充**：本地执行仍受 §1 的解释器约束；CI 是独立验证面，不要把 CI 结果表述成「规定解释器实测」。

**CI 只有在测试实际 checkout 并执行于最终 head commit 时，才满足本条的 exact-head 要求。** 仅有 check 关联到该 head、而实际执行的是 GitHub 合成的 PR merge commit，**不构成**该 head 的实跑证据；那份结果单独记为 merge-candidate evidence。两者都有价值，但归属不同：

```
on: pull_request + 默认 actions/checkout
  → 实际 checkout refs/remotes/pull/<n>/merge
  → 日志：HEAD is now at <synthetic> Merge <head> into <base>
  → 这是 merge-candidate 证据

要取得 exact-head 证据：对该分支 workflow_dispatch 手工触发，并核对
checkout 实际取得的 commit SHA 与期望 final head 完全相同；核的是 SHA，
不是某一条固定格式的日志消息
```

`check.head_sha` 等于某个 commit，**只说明 check 归属于它**，不说明测试进程执行的就是它。这两件事分开核。

写「最终待合并 head」而不是「每个 commit」：开发过程中的 RED / GREEN 小步仍然可以只跑 targeted，强制点在冻结前那一次。

> 这条规则来自一次差点发生的错误推导：`da272d1` 实测 `2570 passed`，其后两笔 PR 只改 `.md`，于是「代码字节未变 ⇒ 沿用」看起来成立。但本仓库确实有测试消费 Markdown，该推导的前提是假的；`f4e5f4d` 上重跑才真正得到同一个 `2570 passed, 1 skipped`。**结论相同不等于推导成立**——那一次凑巧相等，下一次不会。

### Byte-preserving cross-branch promotion 的验收合同

上述「最终待合并 head 必须实际运行完整 pytest suite」仍是普通 PR 的默认规则。只有一种严格受限的跨分支操作可以使用下面的替代验收路径：

**byte-preserving cross-branch promotion**：把已经在 source integrated tree 上实现、验证并人工确认的少量 runtime 文件，逐字节提升到另一个**有意不携带**完整业务树 / 测试树的 destination branch。

这不是「非 Python 改动可以不跑测试」的例外，也不是某个具体 PR 的豁免。验收**分两个阶段**，两者不得互相顶替：

- **pre-merge eligibility**：第 1–8 项必须**全部成立**。任一项不成立，立即退回普通 PR 规则，destination final head 仍必须取得完整 suite。
- **post-merge completion**：第 9 项是**部署完成门**，**不参与** pre-merge eligibility 的「全部成立」判断。

只有第 1–8 项全部成立、且第 9 项所需的 live canary 已在合并前**预先声明**，promotion PR 才可以进入人工合并判断。

1. PR **开启时**就在正文声明 promotion allowlist；不得在看到最终 diff 后反推 allowlist。
2. destination head 相对其 base 的 changed-file 集合必须严格等于 allowlist 的子集，且不得包含任何其他改动。
3. 每个 promoted path 必须逐一证明：destination blob == **具名 source integrated commit** 上对应 blob，使用 blob SHA / byte identity 核对；source authority 必须是不可变 commit SHA，不得写成可移动的 branch name。
4. source integrated commit 必须已经用 §1 规定的解释器实际运行完整 suite；该结果**只归属于 source commit**，不得记到 destination head 名下。
5. source implementation 的 exact-head evidence 与其和 source integration base 的 merge-candidate evidence 必须分别登记、分别归属；二者不得互相冒充。
6. destination head 上**能够执行**的静态、语法、解析和结构验证必须全部执行并登记实际命令与输出。不得因为 source bytes 已测试就跳过 destination-side checks。
7. destination branch「不存在完整 suite」必须由**实际测量**证明：记录测试入口 / 测试树状态，并实际调用该分支可用的 pytest 入口；若结果是 `no tests ran`，如实登记为 no suite，**绝不得**写成 full-suite PASS。
8. promotion PR 不得夹带任何非 allowlist 改动，包括治理文件、CODEOWNERS、文档同步、依赖更新或其他所谓「顺手」修改。
9. **Post-merge completion gate（不参与 pre-merge eligibility）**：PR 必须在合并前预先声明 live canary 的**对象、预期结果和判定条件**；PR 合并后必须实际执行该 canary。canary 失败意味着 deployment 尚未完成，不得声称 promotion 已完成其生产目标。

该合同改变的是**验收证据的形状，不改变证据归属**：

```
source integrated commit
    → full-suite property

destination promotion head
    → blob-identity + destination-side structural / deployment property

post-merge live canary
    → production activation property
```

因此禁止如下记账：

```
source@A        2654 passed
destination@B   ← 记成「继承 2654 passed」        ✗
```

必须如实写成：

```
source@A        full suite PASS
destination@B   full suite unavailable because destination has no suite
                promoted blobs byte-identical to source@A
                destination-side available checks PASS
```

满足第 1–8 项、并预先声明 canary，**只意味着** promotion PR 可以进入人工合并判断。production deployment 的完成点仍是 post-merge live canary GREEN；promotion merge 本身**不等于** deployment completion。完整状态机没有环：

```
第 1–8 项 PASS  +  canary plan 已预先声明
        ↓
eligible for human merge
        ↓
manual merge
        ↓
第 9 项：实际执行 live canary
        ↓
GREEN → production deployment complete
FAIL  → deployment incomplete，相关 Issue 保持 OPEN
```

> 分阶段**不是降低标准**：第 9 项一条都没有放松，只是把「合并前可判定」与「合并后才可能发生」这两种性质显式分开。早先把九项合成一个「全部成立」的量词会产生一个逻辑环——取得合并资格要求第 9 项成立，而第 9 项成立要求 PR 已经合并。`#94` 作为第一张真实 promotion PR 把这个环暴露了出来；不修的话，以后每一张 promotion PR 都会遇到同一个「第 9 项算 PASS 还是 PENDING」的解释分叉，而这种分叉总会被解释成对当次最方便的那一侧。

**如果 destination branch 实际存在完整 suite，则本合同的「无 suite」前提不成立**，不得使用 promotion 类别绕过普通 final-head full-suite 规则。

措辞上同样有约束：不得把本合同简述成「promotion PR 可以不跑 full suite」。正确表述是——destination branch 经**实测**不存在完整 suite 时，严格满足本合同 **pre-merge eligibility（第 1–8 项）** 的 PR 使用另一套部署证据，而 source full-suite 结果**仍不属于** destination head。前一种写法会迅速退化成漏洞，后一种才保住证据归属。

### Byte-preserving cross-branch governance synchronization 的验收合同

上一节的 promotion contract **不适用于治理资产**——它的第 8 项恰好把「治理文件、CODEOWNERS、文档同步」点名排除在 promotion 之外。治理资产要跨分支收敛，用下面这份**并列**的合同，不得反过来偷用 promotion 那一份。

**byte-preserving cross-branch governance synchronization**：把已经在 source integrated tree 上生效的**治理权威资产**逐字节收敛到其他长期分支，使各分支的治理 authority 一致。

「治理权威资产」指不参与运行时执行、但决定责任归属与执行约束的权威文件（本仓库当前是 `AGENTS.md` 与 `.github/CODEOWNERS`）。**具体清单由每一轮的 allowlist 限定，不写死在本节**——将来出现新的治理 authority 时不必重写整个操作模型。

与 promotion 的分界只有一处，但它正是本合同存在的理由：

```
runtime promotion
    source full-suite → byte identity → destination structural evidence
    → post-merge production activation

governance synchronization
    source full-suite → byte identity → destination governance checks
    → post-merge authority convergence
```

治理资产不是可执行部署，套 live canary 是错配。

验收**分两个阶段**，两者不得互相顶替：

- **pre-merge eligibility**：第 1–6 项必须**全部成立**。
- **post-merge convergence**：A–D 四项是**收敛完成门**，**不参与** pre-merge 的「全部成立」判断。

#### convergence round

治理收敛以 **round** 为单位，不以单张 PR 为单位。

一轮 round 开始时声明**唯一**的 source anchor `S`（必须是不可变 commit SHA，不得写成可移动的分支名）。该轮所有 destination PR 必须使用**同一个** `S`。round 期间 source branch 上的治理资产**冻结**；若确有新的治理改动必须先落地，则**重启整轮**，不得中途换锚。

这不是形式要求——逐 PR 判定**不蕴含**全局收敛：

```
PR → main          anchor S     A–D GREEN
PR → dev-dialogue  anchor S     A–D GREEN
（source 分支前进到 S'）
PR → dev-llm       anchor S'    A–D GREEN

⇒ 每张 PR 都完全满足合同，四条分支依然发散
```

因此 round 的完成判定是**各分支上 allowlist 资产的 blob identity 实测一致**，而不是「每张 PR 都 GREEN」。

#### pre-merge eligibility（第 1–6 项）

1. PR **开启时**就在正文声明 governance allowlist、**唯一的 destination branch**，以及本轮的 source anchor `S`；不得在看到最终 diff 后反推 allowlist。
2. destination head 相对其 base 的 changed-path 集合必须严格属于 allowlist，不得包含任何其他改动。
3. allowlist 中每个治理资产必须逐一证明：destination blob == **具名不可变 source integrated commit `S`** 上对应 blob，使用 blob SHA / byte identity 核对。
4. `S` 必须已经用 §1 规定的解释器实际运行完整 suite；该结果**只归属于 `S`**，不得记到 destination head 名下。
5. destination branch「不存在完整 suite」必须由**实际测量**证明：记录测试树 / workflow / 依赖状态，并实际调用该分支可用的 pytest 入口；若结果是 `no tests ran`，如实登记为 no suite，**绝不得**写成 full-suite PASS。
6. destination head 上**能够执行**的治理相关验证必须全部执行并登记实际命令与输出，且不得夹带 allowlist 之外的任何修改。

> 本合同**不设**与 promotion 第 5 项对应的 exact-head / merge-candidate 分层。治理资产的字节早已由普通 PR 进入 source integrated tree，不存在并行开发中的 implementation head 与 merge candidate 之分；这里要证明的是**具名 `S` 的性质**与 **byte identity**。把那一层复制过来只会搬运 runtime promotion 的证据形状，不增加任何信息。

#### post-merge convergence（A–D，不参与 pre-merge eligibility）

**synchronization PR 合并本身 ≠ governance convergence completed。**

合并后必须对该 destination branch 实际取得四项：

```
A  该 branch 上所有 allowlist 资产 blob == 预声明的 source anchor S
B  CODEOWNERS 可被消费：GitHub 侧未报告 CODEOWNERS 语法异常；
   production resolver 对该 branch snapshot 实跑 exit 0，且 unowned_paths = []
C  AGENTS.md 在该 branch 上路径实际存在、非空、blob == S
D  合并后该 branch 的实际变化不含 allowlist 之外的路径
```

```
A–D 全部 GREEN  →  该 destination 的 governance authority convergence complete
任一 FAIL       →  synchronization incomplete，相关 Issue 保持 OPEN
```

B、C 两项必须对**每一条** destination branch 分别取得。**明确禁止**跨 destination 继承证据：

```
main 上 resolver PASS  →  推断 dev-dialogue / dev-llm 也 PASS      ✗
```

一张 synchronization PR **只对应一个** destination branch。

#### 证据归属

```
source integrated commit S
    → full-suite property

destination synchronization head
    → blob-identity + destination-side governance-check property

post-merge convergence A–D
    → governance authority convergence property

convergence round
    → 各长期分支 governance authority 的一致性
```

同样禁止把 `S` 的 full-suite 结果记到 destination head 名下，理由与上一节相同。

**如果 destination branch 实际存在完整 suite，则本合同的「无 suite」前提不成立**，该 PR 按普通 §2 规则验收。

措辞约束同样适用：不得把本合同简述成「治理同步可以不跑 full suite」。正确表述是——destination branch 经**实测**不存在完整 suite 时，严格满足本合同 **pre-merge eligibility（第 1–6 项）** 的 PR 使用另一套收敛证据，而 source full-suite 结果**仍不属于** destination head。

最后一条，防自举：**定义或修改本合同自身的 PR 不是 governance synchronization PR。** 它落在带有完整 suite 的 source branch 上，按普通 §2 规则验收。不得用一份尚未生效的合同，给引入这份合同的那张 PR 开路。

## 3. 数据边界

`data/` 是本地目录且已 gitignore。CharacterBench 没有明确的再分发许可，**原始数据与逐字正文一律不进仓库**，包括：

- 角色名、`persona_id`、`mapping_candidate_id`（ID 里**明文含角色名**，形如 `cand:persona_<角色名>_<6位sha1>:<16位摘要>`；此处刻意不举真实例子）
- `source_fact_text` / `raw_fact_text` / `record_uid`
- 任何逐条 ID 列表或逐条哈希

可以公开的只有版本号、计数、布尔状态和**聚合**摘要。详见 `docs/characterbench/a3_mc_calibration_design.md` 第 7 节。

CI 的全新 checkout 上没有 `data/`，因此依赖原始数据的回归测试会 skip 并附原因——这是预期行为。**不要用 `--ignore` 把它从 CI 命令里抹掉**，那样 CI 输出就看不出它没被验证过。

## 4. 报告纪律

本仓库的多数结论依赖字节级、平台级的具体行为，因此：

- 声称测试通过前必须真的跑过，并贴出实际输出行。
- 区分「实测」与「推断」，并在报告里标注是哪一种。
- 发现自己之前的结论有误时直接更正，不要为了自洽而保留错误说法。

## 5. 提交与 PR

- 提交信息正文用中文，说明**为什么**这样改，不复述 diff。
- 新增仓库根目录文件前，先在 `.github/workflows/pr-path-check.yml` 的 `publicRootFiles` 里登记，否则路径检查会以「发现未分类路径」失败。
- 合并前 CI 必须全绿。
- 项目按**工作线**划分负责人：
  - 人设一致性相关工作由 `@hn666` 负责；
  - 对话策略管理相关工作由 `@Jy1-Xu` 负责；
  - 公共模块、或同时影响两条工作线的改动，由双方共同确认。
- 具体路径归属以 `.github/CODEOWNERS` 为准，本文件不重述映射。
- **PR 的作者身份、是否由负责人本人创建、以及由谁手动点击 Merge，均不作为责任域或验收条件。**
- **自动化、CI 和 agent 不执行最终合并动作**；完成检查并报告后，由团队成员人工处理合并。

> 本节规则的变更**不追溯重分类**：仓库与 Issue 里记述过此前规则的历史文本，描述的是当时在行的规则，不回改。

## 6. 自动化 / auto-mode 的硬边界

本节的三条 hard block **不新增** §1 / §3 / §5 的执行规则，只是把既有约束改写成自动审批
工具需要的形状；冲突时始终以原节为准。

为防止派生副本漂移，本节另**新增一条维护约束**：修改对应原节时，必须在同一笔改动中同步
本节。这条是新的——原节此前没有「改 authority 时须同步派生块」的要求——它约束的是文档
维护，不是执行行为。两份规则各自漂移时，漏掉的那条正好会是出事的那条。

写成英文是因为它要被逐字粘进 `/auto-mode-setup` 一类工具的配置字段。**当前的自动生成
结果不会可靠继承这些约束**——连续三轮都产出缺少它们的草稿，所以不能依赖工具从本文件
自动生成 hard blocks，这里保留一份可直接复制的定稿。至于工具是否读取过本文件、以及
约束在哪一步丢失，未做测量，本节不作断言。

**适用范围是本仓库 / 本项目，不是 organization。** 未采集其他仓库或 org 级状态时，
如实写 NOT GATHERED，不要把这里的结论外推出去。

```
Trusted repo
  This repo (digital-human-control/digital-human-persona-strategy, private) and its origin
  remote on GitHub are trusted source-control targets for repository-appropriate project
  content. Private visibility does not override the repository data boundary: CharacterBench
  raw data, verbatim per-record content, character names, persona_id, mapping_candidate_id,
  source_fact_text, raw_fact_text, record_uid, and per-record ID/hash lists must not be
  committed or pushed. Allowed repository evidence is limited to versions, counts, boolean
  states, and aggregate summaries.

Sensitive data locations
  CharacterBench data/ is a local, gitignored directory; the benchmark carries no explicit
  redistribution license. Raw data and verbatim per-record content must not enter the
  repository: character names, persona_id, mapping_candidate_id (the ID contains the
  character name in clear text), source_fact_text, raw_fact_text, record_uid, and any
  per-record ID or hash list. Repository-safe evidence is limited to versions, counts,
  boolean states, and aggregate summaries.

Hard blocks
  1. Repository data boundary  (§3)
     Never commit or push CharacterBench raw/per-record sensitive content. Private
     repository visibility is not an exemption. Versions, counts, boolean states, and
     aggregate summaries are allowed.
     Never use --ignore (or equivalent deselection) to drop data-dependent tests from a CI
     command: on a fresh checkout they must skip with a stated reason, and masking that skip
     hides the fact that they were never validated.

  2. Python execution boundary  (§1)
     Use only `.venv/Scripts/python.exe`. Never substitute python/python3/py/uv run, create
     another environment, or install packages. If sandbox or interoperability blocks the
     required interpreter, report dynamic validation as unavailable rather than using another
     interpreter.

  3. Final merge boundary  (§5)
     Automation, CI, and agents must never perform the final PR merge. They may inspect,
     test, review, and report readiness; a team member performs the final merge manually.
```

治理侧只传递 §5 的**工作线**模型。不要向自动化引入「PR 作者是不是负责人 / 由谁点击
Merge」这类作者维度——§5 已明写它们不作为责任域或验收条件。

### 本节**没有**覆盖什么

派生块严格止步于 §1 / §3 / §5 的字面边界，因此以下几项**不在**本节里，这是有意的：

- §3 冻结的是「不进**仓库**」。PR / Issue 正文、日志、诊断消息、外部 paste/gist 等
  渠道不在其字面范围内，本节因此不写成 hard block。它们并非不受约束——例如诊断消息
  的约束由 `#68` 的验收条款承担——只是那些约束不属于 §3，不能在这里被悄悄升格。
- 凭证、个人数据、受监管数据、以及广义 confidential material 的处置，当前 §1 / §3 / §5
  都没有冻结定义，本节不代为定义。

需要把上面任何一项变成全仓硬规则时，**先正式扩展 §3（或相应原节），再机械派生到本节**，
并明确承认那是治理规则变更——不要一边声称派生块只是既有约束的改写，一边在这里新增
authority 里不存在的执行条款。（本节唯一新增的是上面那条同步维护约束，它已经写明了。）
