"""changed files → PR responsibility set（`#86`）。

## 为什么这个文件存在

`auto-reviewer.yml` 此前自带**第二份路径 authority**（`touchesPersona` / `touchesDialogue`
/ `touchesShared` 三张表），与 `.github/CODEOWNERS` 已经不是同一个模型，实测把
persona-only 的 PR（`#82`、`#83`）路由给了对话策略线负责人。

修复方向不是把第二张表补完整，而是**取消它**：ownership authority 只有 `CODEOWNERS`，
本模块从它派生，不复述任何路径。`CLAUDE.md` 早写过「不单独维护第二份规则——两份规则
各自漂移时，漏掉的那条正好会是出事的那条」，这里是它的自动化版本。

## 两个必须分开的量

    responsibility set          = changed files → CODEOWNERS last-match → owners 并集
                                  **与 PR author 无关**
    actionable review-request   = responsibility set 中 GitHub 实际允许 request 的人
                                  （GitHub 不接受把作者请求成 reviewer）

合成一个量正是原实现出错的根源：它在求责任集的过程里就把作者过滤掉了，于是
「唯一负责人恰好是作者」被兜底逻辑变成了「另一位工作线负责人负责」。责任不会因为
谁提交而转移，只有**能不能发出请求**会变。

## 支持的 pattern 形态与 fail closed

只支持 `CODEOWNERS` 里实际出现的三种形态：

    *              默认行，匹配一切
    /path/to/dir/  目录前缀
    /path/to/file  精确路径（同时匹配其下内容，与 CODEOWNERS 语义一致）

遇到任何其它形态（不带前导 `/`、含 `*` `?` `[` `]` 或反斜杠等 glob 元字符、否定 `!`）
一律抛 `UnsupportedCodeownersPattern`，让整个 run 失败并报出该行。

（这里写「反斜杠」而不是把它放进反引号：模块 docstring 不是 raw 字符串，裸反斜杠会触发
`SyntaxWarning: invalid escape sequence`——本轮 CI 实测到过一次，是本文件引入的。）

**刻意不提供任何默认兜底。** 原实现 `reviewers.size === 0` 就塞两个人，把「没匹配上」
静默变成「两人共同域」——那正是缺陷的藏身处。没有默认行时无人负责应当是**显式错误**，
不是悄悄扩大责任面。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Iterable, NamedTuple


class UnsupportedCodeownersPattern(ValueError):
    """CODEOWNERS 里出现了本模块未实现的 pattern 形态。

    单独一个异常类而不是复用 `ValueError`：调用方（workflow）需要把它与「文件读不到」
    之类的错误区分开——前者要求人去扩展解析器，后者是环境问题。
    """


class Rule(NamedTuple):
    """一条 CODEOWNERS 规则。`pattern` 保留原文，用于错误消息与调试。"""

    pattern: str
    owners: tuple[str, ...]


#: glob 元字符。裸 `*` 默认行单独放行，其余一律拒绝——本模块不实现 gitignore 风格匹配，
#: 实现一半会比不实现更危险：它会在某些 pattern 上静默给出错误答案。
_GLOB_CHARS = frozenset("*?[]\\")

#: 只接受个人账号形态的 owner。CODEOWNERS 还允许邮箱与 `@org/team`，但那两种在
#: `pulls.requestReviewers` 里走的是**不同参数**（`team_reviewers`），当成个人账号提交
#: 会被静默忽略——责任集看起来算对了，实际没人收到请求。当前文件里没有这两种形态，
#: 出现即 fail closed。
_OWNER_RE = re.compile(r"\A@[A-Za-z0-9][A-Za-z0-9-]*\Z")


def _parse_pattern(pattern: str) -> str:
    """校验 pattern 形态，返回用于匹配的规范化 body。

    返回值约定：`"*"` 表示默认行；其余返回去掉前导 `/` 后的路径（目录形态保留尾随 `/`）。
    """
    if pattern == "*":
        return "*"
    if pattern.startswith("!"):
        raise UnsupportedCodeownersPattern(f"不支持否定 pattern：{pattern!r}")
    if not pattern.startswith("/"):
        raise UnsupportedCodeownersPattern(
            f"不支持无前导 `/` 的 pattern（gitignore 风格的任意深度匹配）：{pattern!r}"
        )
    if _GLOB_CHARS & set(pattern):
        raise UnsupportedCodeownersPattern(f"不支持含 glob 元字符的 pattern：{pattern!r}")
    return pattern[1:]


def parse_codeowners(text: str) -> tuple[Rule, ...]:
    """CODEOWNERS 文本 → 规则序列，**保持文件内顺序**。

    顺序即语义：CODEOWNERS 以**最后**匹配的规则为准，所以这里绝不能排序或去重。
    """
    rules: list[Rule] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        pattern, *owners = line.split()
        if not owners:
            raise UnsupportedCodeownersPattern(f"pattern 没有 owner：{raw.strip()!r}")
        _parse_pattern(pattern)
        for owner in owners:
            if not _OWNER_RE.fullmatch(owner):
                raise UnsupportedCodeownersPattern(
                    f"不支持的 owner 形态 {owner!r}：只接受 @个人账号；邮箱与 @org/team "
                    "在 requestReviewers 里走不同参数，当成个人账号提交会被静默忽略"
                )
        rules.append(Rule(pattern, tuple(owners)))
    return tuple(rules)


def _matches(pattern: str, path: str) -> bool:
    body = _parse_pattern(pattern)
    if body == "*":
        return True
    if body.endswith("/"):
        return path.startswith(body)
    # 无尾随 `/`：既匹配这个路径本身，也匹配它作为目录时的内容——与 CODEOWNERS 语义
    # 一致，且不需要猜 `/docs` 指的是文件还是目录。
    return path == body or path.startswith(body + "/")


def owners_for_path(path: str, rules: Iterable[Rule]) -> tuple[str, ...]:
    """单个文件的 owners。**最后匹配的规则获胜**，没有任何匹配时返回空元组。

    不在这里兜底：是否允许「无人负责」是调用方的策略，不是匹配算法的一部分。
    """
    found: tuple[str, ...] = ()
    for rule in rules:
        if _matches(rule.pattern, path):
            found = rule.owners
    return found


def responsibility_set(paths: Iterable[str], rules: Iterable[Rule]) -> frozenset[str]:
    """全部改动文件的 owners 并集。

    **签名里没有 author。** 这不是疏忽——责任集与谁提交 PR 无关是本模块要保证的性质，
    把 author 收进来就等于给「作者维度重新参与路由」留了入口。
    """
    rules = tuple(rules)
    return frozenset(owner for path in paths for owner in owners_for_path(path, rules))


def _login(name: str) -> str:
    """统一成可比较的 login：去掉前导 `@`，转小写。

    **两侧形态本来就不同**：CODEOWNERS 记的是 `@hn666`，而
    `pull_request.user.login` 是裸 `hn666`。直接比较会让作者过滤**永远不命中**——
    责任集里只有作者时反而会把作者本人提交给 API，请求被静默拒绝，看起来像"没配置好"。
    GitHub 登录名大小写不敏感，所以一并 casefold。
    """
    return name.lstrip("@").lower()


def actionable_reviewers(responsibility: Iterable[str], author: str) -> tuple[str, ...]:
    """责任集 → GitHub 实际能 request 的人。

    只做一件事：去掉作者，因为 GitHub 不接受把 PR 作者请求成 reviewer。
    **不因此把责任转移给别人**——责任集里只有作者时，正确结果是空集合，不是「换一个人」。
    """
    target = _login(author)
    return tuple(sorted(r for r in responsibility if _login(r) != target))


def resolve(codeowners_text: str, paths: Iterable[str], author: str) -> dict:
    """一次算出两个量，供 workflow 消费。两者都输出，便于日志里看出差别。"""
    rules = parse_codeowners(codeowners_text)
    paths = list(paths)
    responsibility = responsibility_set(paths, rules)
    unowned = [p for p in paths if not owners_for_path(p, rules)]
    return {
        "responsibility": sorted(responsibility),
        "actionable": list(actionable_reviewers(responsibility, author)),
        "unowned_paths": unowned,
    }


def main(argv: list[str]) -> int:
    """`ownership.py <codeowners> <changed-files-json> <author>` → stdout JSON。

    改动文件列表从**文件**读入而不是命令行：路径里可能有空格，也可能有几百条。
    """
    codeowners_path, changed_path, author = argv[1], argv[2], argv[3]
    paths = json.loads(Path(changed_path).read_text(encoding="utf-8"))
    result = resolve(Path(codeowners_path).read_text(encoding="utf-8"), paths, author)
    if result["unowned_paths"]:
        # 没有默认行时才可能发生。显式失败，不静默扩大责任面。
        print(f"以下路径没有任何 CODEOWNERS 规则匹配：{result['unowned_paths']}", file=sys.stderr)
        return 2
    json.dump(result, sys.stdout)
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main(sys.argv))
