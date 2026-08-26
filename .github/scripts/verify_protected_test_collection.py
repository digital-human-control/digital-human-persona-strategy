"""受保护边界测试的**收集完整性**门禁（`#130` Round 2 Step 3R-pre）。

## 它钉的命题

    PROTECTED_NODES  ⊆  CI 实际收集到的 node id

**不是** `"--ignore" not in command`。后者只挡一种语法；把 selection 收窄成
`tests/persona_snapshot/`、加 `-k`、加 `--deselect`、或者任何未来的 pytest 选择
方式，都能在字符串检查下绿着通过，而受保护的边界测试已经不再运行。

判据落在**收集结果**上，因此只要最终受保护的 node 缺席就转红，不必枚举参数形态。

## 为什么它必须是独立的 CI 步骤，而不是套件里的一个测试

写成 `tests/` 下的一个用例会有一个同型漏洞：

    有人把 pytest selection 收窄
      -> 受保护的隐私门禁被排除
      -> **这个检查自己也被排除**
      -> CI 仍然全绿

守卫和被守护对象一起消失。所以工作流必须**直接执行本脚本**，不经过 pytest 的选择。

这不是一道无法绕过的门：同一个 PR 仍然可以同时删掉这个步骤和本文件。那属于更高层的
边界——repository-local gate 能挡意外漂移，不能机械阻止有写权限的人同时改实现与探针
（`#101`）。**不为此再造第三层本地守卫。**

## fail closed 的几处

authority 是「CI 实际用的参数」。解析不出来时**不能跳过**，否则这道门会在最需要它的
那次改动里静默消失：

    0 个全量 pytest 调用             -> 失败
    多于 1 个且无法唯一确定           -> 失败
    受保护文件不存在                  -> 失败
    受保护文件存在但收集出 0 个 node  -> 失败（空集合下子集关系恒真）
    收集进程异常退出                  -> 失败

最后一条尤其重要：`protected ⊆ collected` 在 `protected` 为空时**永远成立**，
那正是「删掉被守护对象就自动通过」的形态。
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]

#: CI 的 authority。判据读的是这份文件里**实际写着**的命令，不维护第二份期望参数副本。
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "python-ci.yml"

#: 受保护对象。**收录标准写在这里，避免日后凭感觉增删。**
#:
#: 只收「守护**什么可以进入版本库**」的门禁——它转红意味着敏感内容可能被提交。
#: 写盘边界、发布 payload 形态之类的门禁不在此列：它们守的是另一条边界，重要但
#: 属于不同的判据，混进来会让这张名单膨胀到没人愿意维护，进而退化成「从名单里
#: 删一条」就能绕过。
#:
#: Round 2 Step 3R-b 已落地，delivery cleanliness gate 因此在列：它守的正是
#: 「agent 指令资产不得进入版本库」，与收录标准同类。
PROTECTED_TEST_FILES = (
    "tests/evaluation/characterbench/test_tracked_content_gate.py",
    "tests/test_delivery_cleanliness.py",
)

#: 纯信息型调用，不是测试选择。`python -m pytest --version` 在 CI 里真实存在。
_INFORMATIONAL_FLAGS = frozenset({"--version", "-V", "--help", "-h"})


class ProtectedCollectionError(RuntimeError):
    """收集完整性判据不满足，或判据本身无法可靠求值。两种都必须让 CI 红。"""


def _run_lines(workflow_text: str) -> list[str]:
    """workflow 里所有步骤的 `run` 行，已合并反斜杠续行。

    按 YAML 结构取而不是对原文做正则：`run` 之外的地方出现 `pytest` 字样
    （步骤名、注释）不该被当成调用。
    """
    document = yaml.safe_load(workflow_text)
    lines: list[str] = []
    for job in (document.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            run = step.get("run")
            if not run:
                continue
            merged = run.replace("\\\n", " ")
            lines.extend(line.strip() for line in merged.splitlines() if line.strip())
    return lines


def pytest_invocations(workflow_text: str) -> tuple[tuple[str, ...], ...]:
    """所有**测试选择型** pytest 调用的参数（已去掉解释器与 `-m pytest` 前缀）。"""
    found: list[tuple[str, ...]] = []
    for line in _run_lines(workflow_text):
        try:
            tokens = shlex.split(line)
        except ValueError:
            # 引号不配对之类：不猜，交给 full_suite_selection 去 fail closed。
            continue
        if "pytest" not in tokens:
            continue
        args = tuple(tokens[tokens.index("pytest") + 1 :])
        if _INFORMATIONAL_FLAGS & set(args):
            continue
        found.append(args)
    return tuple(found)


def full_suite_selection(workflow_text: str) -> tuple[str, ...]:
    """唯一那条全量调用的参数。**0 条或多于 1 条一律失败。**

    多于 1 条时不去猜「哪条才是真正的全量」：猜错的方向恰好是挑中那条更窄的，
    于是判据在一个不代表 CI 真实行为的参数集上通过。
    """
    candidates = pytest_invocations(workflow_text)
    if not candidates:
        raise ProtectedCollectionError(
            f"{CI_WORKFLOW.name} 里找不到任何测试选择型 pytest 调用；"
            "无法确定 CI 实际收集了什么"
        )
    if len(candidates) > 1:
        rendered = "；".join(" ".join(c) for c in candidates)
        raise ProtectedCollectionError(
            f"{CI_WORKFLOW.name} 里有 {len(candidates)} 条测试选择型 pytest 调用，"
            f"无法唯一确定全量调用：{rendered}"
        )
    return candidates[0]


#: 只影响**输出详略**、不影响**选择**的参数。必须剔除后由本模块自己定一个已知层级。
#:
#: 实测踩过：CI 命令自带 `-q`，本模块再追加一个 `-q` 就成了 `-qq`——那个层级下
#: `--collect-only` 只打印计数、不打印 node id，解析结果是空集合。空集合会让
#: 「CI 未收集到受保护用例」这条错误照常报出来，颜色是对的、原因是错的，而排查
#: 时看到的是一条指向 CI 选择的假线索。
_VERBOSITY_ONLY = re.compile(r"\A(-q+|-v+|--quiet|--verbose)\Z")


def collect(args: Iterable[str], root: Path = REPO_ROOT) -> frozenset[str]:
    """真实执行 `pytest --collect-only`，返回 node id 集合。

    剔除详略参数后追加固定的三个，它们都**不影响选择**：`--collect-only` 只收集
    不执行，`-q` 让每个 node 独占一行便于解析，`-p no:cacheprovider` 避免这道门禁
    自己往仓库里写东西。
    """
    selection = [a for a in args if not _VERBOSITY_ONLY.match(a)]
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", *selection,
         "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=root,
        capture_output=True,
        text=True,
        env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"},
    )
    # 5 = 一个用例都没收集到。那是合法的**结果**（选择太窄），不是判据失效，
    # 交给下面的子集判定去报错，那里能说清缺了哪些 node。
    if proc.returncode not in (0, 5):
        raise ProtectedCollectionError(
            f"pytest --collect-only 以 {proc.returncode} 退出，收集结果不可信："
            f"{(proc.stderr or proc.stdout)[-400:]}"
        )
    return frozenset(
        line.strip().replace("\\", "/")
        for line in proc.stdout.splitlines()
        if "::" in line and not line.startswith(" ")
    )


def verify(
    workflow_text: str,
    protected_files: Iterable[str] = PROTECTED_TEST_FILES,
    collector: Callable[[Iterable[str]], frozenset[str]] = collect,
    root: Path = REPO_ROOT,
) -> frozenset[str]:
    """全部判据。任何一条不满足都抛 `ProtectedCollectionError`，返回受保护 node 集合。

    `collector` 走参数是为了让用例能在不真跑收集的前提下钉住**判定逻辑**；
    真实收集另有少数几条端到端用例覆盖，两者不互相替代。
    """
    protected_files = tuple(protected_files)
    if not protected_files:
        raise ProtectedCollectionError(
            "受保护文件列表为空——子集关系会恒真，这道门禁将不守任何东西"
        )

    missing_files = [f for f in protected_files if not (root / f).is_file()]
    if missing_files:
        raise ProtectedCollectionError(
            f"受保护文件不存在：{missing_files}。"
            "文件被删除时这道门禁必须转红，而不是因为无事可守而通过"
        )

    protected_nodes = collector(protected_files)
    if not protected_nodes:
        raise ProtectedCollectionError(
            f"受保护文件 {list(protected_files)} 收集出 0 个用例；"
            "空集合下子集关系恒真，等于没有守卫"
        )

    selection = full_suite_selection(workflow_text)
    collected = collector(selection)
    if not collected:
        # 与「收集到了但缺受保护项」分开报。两者都该红，但原因完全不同：这一条
        # 通常是调用或解析出了问题，报成「CI 选择漏掉了受保护用例」会把排查引偏。
        raise ProtectedCollectionError(
            f"CI 的测试选择 `pytest {' '.join(selection)}` 收集出 0 个用例；"
            "这更像是调用或解析失效，而不是一次真实的选择收窄"
        )

    missing_nodes = sorted(protected_nodes - collected)
    if missing_nodes:
        raise ProtectedCollectionError(
            f"CI 的测试选择 `pytest {' '.join(selection)}` 未收集到 "
            f"{len(missing_nodes)} 个受保护用例，例如：{missing_nodes[:5]}。"
            "受保护的仓库边界门禁必须始终被 CI 运行"
        )
    return protected_nodes


def main(argv: list[str]) -> int:                           # pragma: no cover
    try:
        nodes = verify(CI_WORKFLOW.read_text(encoding="utf-8"))
    except ProtectedCollectionError as exc:
        print(f"受保护测试收集完整性检查失败：{exc}", file=sys.stderr)
        return 1
    print(
        f"收集完整性通过：{len(PROTECTED_TEST_FILES)} 个受保护文件、"
        f"{len(nodes)} 个用例全部在 CI 的收集范围内。"
    )
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main(sys.argv))
