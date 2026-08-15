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
- 合并前 CI 必须全绿。这一条与下面的 review 门禁互不替代。
- 合并权按责任域划分。**责任域的唯一权威是 `.github/CODEOWNERS`**，本文件不重述映射——两处各自维护时，漂移掉的那条正好会是出事的那条。
  - PR 只涉及自己独占的责任域时，由该负责人核对后自行合并，不要求额外 review。
  - PR 触及其他责任域时（**包括落在默认 `*` 上的共同域**），需该域负责人的正式 GitHub APPROVED。
- **合并动作一律由人手动执行，且在核对之后。** 不由自动化、CI 或 agent 代为合并；agent（含自动模式）准备并报告 PR，合并留给负责人。「自行合并」指的是负责人本人按下合并，不是免除核对。
- **合并执行人：PR 作者本人**，前提是下面的判定全部通过——取得跨域 APPROVED 之后，仍由作者执行合并，审核者不代按。作者不在任何被触及文件的 owner-set 里时（例如无 CODEOWNERS 条目的协作者提交），由这些 owner-set 并集中的任一负责人执行。

### 合并前提的判定算法

逐文件、可机械执行，输入是 PR 的完整改动文件清单（`git diff --name-only <base>...<head>`）：

```
1  对每个文件 f，按 .github/CODEOWNERS 取**最后**一条匹配的规则，得到 owner-set(f)
2  若 owner-set(f) == {作者}                          → 作者独占域，该文件无需 review
3  否则 owner-set(f) \ {作者} 中至少一位正式 APPROVED  → 该文件满足
4  全部文件满足，且 CI 全绿                            → 可以合并
```

三处容易读错的地方：

- **第 1 步以最后匹配为准**，不是第一条，也不是最具体的一条。这是 GitHub CODEOWNERS 的语义；本文件里 A3-MC 三条排在 `/tests/` 之后正是为此。
- **第 2 步用相等，不是「作者 ∈ owner-set」。** 默认规则 `*` 覆盖全仓且列出了全部负责人，用「属于」判定会让任何一位负责人独自合并任何文件，规则当场塌掉。
- **第 3 步的「至少一位」是 owner-set 内部的析取**（同一条规则列出多人时任一位即可），与第 2 步的独占判定不冲突。

这套判定**只能靠人执行**：本仓库当前计划不支持分支保护（`GET …/branches/*/protection` 返回 `403`），合并侧没有任何工具层强制。

> **本条自 PR `#77` 合并进 `dev-persona` 起生效，不以日期为准。** `#77` 合并之前发生的 PR
> 合并——**包括 `2026-08-15` 当日更早的合并**——仍按此前规则登记：「业务链 PR 需要非作者的
> 正式 GitHub APPROVED 且 CI 全绿后才能合并，不要自行合并」。仓库里复述过该规则的历史文本
> （例如 `docs/characterbench/a3_mc_pr3_section14_evidence.md`）记述的是**当时在行**的规则，
> 不回改；`#24` 治理台账的既往条目同样保留，不追溯重分类。
>
> 用事件而不是日期作边界，是因为 `#73` / `#75` / `#76` 三笔合并与本规则落库同在
> `2026-08-15`，按日期机械判定会把它们误判给新规则，正好破坏「不追溯重分类」。
>
> `#77` 自身按新规则处理：取得跨域正式 APPROVED 后由作者手动合并。否则「自本 PR 合并起
> 生效」会让本 PR 的合并动作落在旧规则的「不要自行合并」之下，生效边界当场自相矛盾。
