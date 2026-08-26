"""`pr-path-check.yml` 的工作线登记门禁。

## 这道门禁挡的是哪一类事故

`pr-path-check.yml` 把每条改动路径分成三类：命中某条工作线的 `branchModules`
目录、命中 `publicDirectories` / `publicRootFiles`、以及**都不命中**。第三类
直接拦掉整张 PR。

于是新增一个生产包，如果忘了在这份登记表里写一行，症状不是「少了一条检查」，
而是**该工作线的 PR 全部无法通过**。这已经发生过两次：`constraints/`（已有
`test_ci_dependency_constraints.py` 里的字符串检查兜住）和 `persona_snapshot/`
（`#116` 开 PR 时才实测到，本次补上）。

## 为什么不沿用「字符串出现在文件里」这一种写法

`assert "'persona_snapshot/'" in body` 无法区分**登记到哪条工作线**。把
`persona_snapshot/` 误写进 `dev-llm` 的 `directories` 里，字符串检查照样绿，
而实际后果是 `dev-persona` 的 PR 被判成「跨模块改动」。所以这里把三张表解析
出来，按工作流自己的匹配顺序复算分类结果。

解析器只复算**分类**，不复算工作流的其余行为（跨模块提示语、summary 文案）。
那些没有第二份实现，也就没有漂移的余地。
"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pr-path-check.yml"

_COMMENT_RE = re.compile(r"//[^\n]*")
_BRANCH_MODULE_RE = re.compile(
    r"'(?P<branch>[A-Za-z0-9_-]+)':\s*\{\s*directories:\s*\[(?P<dirs>[^\]]*)\]",
    re.S,
)
_PUBLIC_DIRECTORIES_RE = re.compile(r"publicDirectories\s*=\s*\[(?P<items>[^\]]*)\]", re.S)
_PUBLIC_ROOT_FILES_RE = re.compile(r"publicRootFiles\s*=\s*new Set\(\[(?P<items>[^\]]*)\]", re.S)
_QUOTED_RE = re.compile(r"'([^']+)'")


def _quoted(block: str) -> list[str]:
    return _QUOTED_RE.findall(_COMMENT_RE.sub("", block))


def _branch_modules(body: str) -> dict[str, list[str]]:
    """按声明顺序取出每条工作线的目录表。"""
    return {
        m.group("branch"): _quoted(m.group("dirs"))
        for m in _BRANCH_MODULE_RE.finditer(body)
    }


def _public_paths(body: str) -> tuple[list[str], set[str]]:
    directories = _PUBLIC_DIRECTORIES_RE.search(body)
    root_files = _PUBLIC_ROOT_FILES_RE.search(body)
    assert directories and root_files, "pr-path-check.yml 里找不到 publicDirectories / publicRootFiles"
    return _quoted(directories.group("items")), set(_quoted(root_files.group("items")))


def classify(path: str) -> tuple[str, str | None]:
    """复算 `pr-path-check.yml` 对单条路径的分类，返回 (kind, branch)。

    匹配顺序与工作流一致：先按声明顺序找工作线目录前缀，再看公共路径。
    """
    body = WORKFLOW.read_text(encoding="utf-8")
    for branch, directories in _branch_modules(body).items():
        if any(path.startswith(directory) for directory in directories):
            return "module", branch
    public_directories, public_root_files = _public_paths(body)
    if any(path.startswith(directory) for directory in public_directories):
        return "public_directory", None
    if path in public_root_files:
        return "public_root_file", None
    return "unknown", None


def test_parser_recovers_all_three_work_lines():
    """解析器自身的判别性守卫。

    若上面的正则一条都没匹配上，`test_persona_snapshot_...` 会照样转红、
    `test_unregistered_...` 会照样转绿——两条都「看起来正确」，而实际上什么
    都没测。所以先钉住三条工作线都被解析出来且目录非空。
    """
    modules = _branch_modules(WORKFLOW.read_text(encoding="utf-8"))
    assert set(modules) == {"dev-persona", "dev-dialogue", "dev-llm"}, modules
    assert all(directories for directories in modules.values()), modules


def test_persona_snapshot_is_registered_to_the_persona_work_line():
    """`#10` 的生产包必须登记在 `dev-persona` 名下，不能只是「文件里出现过」。"""
    assert classify("persona_snapshot/member_index.py") == ("module", "dev-persona")


def test_unregistered_top_level_package_is_rejected():
    """未登记的顶层包必须落进 `unknown`——否则上一条会被一个过宽的分类器喂绿。"""
    assert classify("not_a_registered_package/__init__.py") == ("unknown", None)


# ---------------------------------------------------------------------------
# agent 指令资产的退役分治（Round 2 Step 3R-a）
#
# **证据等级必须写清楚。** 本节全部是**结构性**断言：它读得到工作流里的常量，
# 读不到那段 JS 的**行为**。上面 `classify()` 那套是把分类规则在 Python 里复算了
# 一遍，而 status 分治没有对应的复算——刻意不写，因为再写一份平行实现只会制造
# 「两份都对不上真实 JS」的第三种可能。
#
#     source deployed              YES
#     denylist                     EMPTY
#     current behavior changed     NO
#     static structure bound       YES   ← 本节
#     behavioral unit test         NO
#     first real behavioral canary       3R-b 那次 PR 运行
#
# 报告时不得把本节写成「status 分治已由测试守住」。
# ---------------------------------------------------------------------------

_DENYLIST_RE = re.compile(
    r"agentInstructionDenylist\s*=\s*new Set\(\[(?P<items>[^\]]*)\]", re.S
)
_DENYLIST_PREFIX_RE = re.compile(
    r"agentInstructionDenylistPrefixes\s*=\s*\[(?P<items>[^\]]*)\]", re.S
)


def _denylist() -> tuple[set[str], list[str]]:
    body = WORKFLOW.read_text(encoding="utf-8")
    exact = _DENYLIST_RE.search(body)
    prefixes = _DENYLIST_PREFIX_RE.search(body)
    assert exact and prefixes, (
        "pr-path-check.yml 里找不到 agentInstructionDenylist / "
        "agentInstructionDenylistPrefixes —— 退役分治能力被删掉了"
    )
    return set(_quoted(exact.group("items"))), _quoted(prefixes.group("items"))


def test_the_agent_instruction_denylist_capability_is_deployed():
    """能力已部署。删掉它会让 3R-b 那次退役 PR 把自己判成「未分类路径」。"""
    _denylist()


def test_the_denylist_names_both_agent_instruction_files():
    """3R-b 已填充：两份 agent 指令文档都在禁止项里。

    钉相等而不是包含：多一条会静默扩大禁止面（例如把某个正常根文件误列，导致它
    只能以删除方式退出）；少一条会给它留一条交付通道。前缀名单保持为空——当前没有
    任何**目录形态**的 agent 指令资产，凭空加前缀会让判据覆盖不存在的对象。
    """
    exact, prefixes = _denylist()

    assert exact == {"AGENTS.md", "CLAUDE.md"}
    assert prefixes == []


def test_the_two_agent_files_are_no_longer_public_root_files():
    """与上一条成对，必须同批落地。

    一头填 denylist、另一头留着白名单，两个集合会同时包含同一条路径：workflow 的
    分类先撞 denylist 分支就 `continue`，白名单那条永远走不到，读代码的人却会以为
    它仍是合法根文件。反过来只删白名单不填 denylist，则留下一个可以把 agent 文件
    重新提交进来的窗口。
    """
    _, public_root_files = _public_paths(WORKFLOW.read_text(encoding="utf-8"))

    assert "AGENTS.md" not in public_root_files
    assert "CLAUDE.md" not in public_root_files


def test_the_workflow_reads_file_status_not_only_filename():
    """分治必须以 `status` 为判据——这是自锁问题的根因。

    原实现是 `changedFiles.map((file) => file.filename)`：`status` 在那一行就被丢掉了，
    于是被删除的路径与被新增的路径在后续分类里完全同形。**这是结构性断言**，
    它挡的是「有人把分治改回只读 filename」，不证明分支逻辑正确。
    """
    body = WORKFLOW.read_text(encoding="utf-8")

    assert "file.status" in body, "工作流不再读取 file.status，退役 PR 会自锁"
    assert "'removed'" in body, "工作流不再区分 removed，删除动作会被判成未分类路径"


def test_the_workflow_also_reads_the_previous_filename():
    """**denylisted 资产只有一种合法退出方式：删除。**

    只看 `filename` 会把禁令从「禁止 agent 指令资产」悄悄降格成「禁止几个固定文件名」：
    `git mv AGENTS.md docs/development_notes.md` 的 `filename` 不在名单里，于是按普通
    公共路径分类并放行，内容原样留在版本库。`copied` 同样携带 `previous_filename`，
    所以判据不能限定在 `status === 'renamed'` 上。

    **结构性断言**：它挡的是「有人把旧路径这一侧删掉」，不证明分支逻辑正确。
    """
    body = WORKFLOW.read_text(encoding="utf-8")

    assert "previous_filename" in body, (
        "工作流不再检查 previous_filename —— 改名/复制可以把 agent 指令资产带出 denylist"
    )
