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
- 合并前 CI 必须全绿。
- 项目按**工作线**划分负责人：
  - 人设一致性相关工作由 `@hn666` 负责；
  - 对话策略管理相关工作由 `@Jy1-Xu` 负责；
  - 公共模块、或同时影响两条工作线的改动，由双方共同确认。
- 具体路径归属以 `.github/CODEOWNERS` 为准，本文件不重述映射。
- **PR 的作者身份、是否由负责人本人创建、以及由谁手动点击 Merge，均不作为责任域或验收条件。**
- **自动化、CI 和 agent 不执行最终合并动作**；完成检查并报告后，由团队成员人工处理合并。

> 本节规则的变更**不追溯重分类**：仓库与 Issue 里记述过此前规则的历史文本，描述的是当时在行的规则，不回改。
