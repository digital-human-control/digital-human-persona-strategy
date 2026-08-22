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
