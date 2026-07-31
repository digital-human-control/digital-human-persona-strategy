"""字节敏感依赖的锁定门禁（`#26` 剩余范围之一，`#41` 的前置项）。

## 为什么只锁 PyYAML

`#41` 要为 persona YAML 产物冻结 golden bytes。`yaml.dump` 的 emitter 输出格式
**不受任何跨版本稳定性承诺约束**——PyYAML 任意一次发版改动换行、缩进或引号
策略，golden bytes 就会在没人动代码的情况下转红。

JSON 侧没有这个问题：`json` 是标准库，行为随 Python 版本走且极稳定，所以
`#35` 的字节合同不需要锁依赖。**两者不能照搬。**

## 为什么不顺手做成全局精确锁

`requirements.txt` 继续表达「项目允许的依赖范围」，`constraints/` 表达
「字节敏感验收环境的精确约束」。两者职责不同：

    requirements.txt                   项目允许的范围
    constraints/serialization-py313.txt Python 3.13 字节敏感验收环境的精确约束

全局锁属于 `#26` 的完整范围（`requirements.in` + `requirements.lock.txt`），
本次**只交付其中与字节验收相关的最小切片**。不要把这次工作描述成
「全仓依赖完全可复现」——它当前只保证参与 YAML emitter 字节验收的环境
使用同一个 PyYAML 版本。

## 这组测试为什么是静态检查而不是版本断言

断言 `yaml.__version__ == "6.0.3"` 写成测试的话，任何本地装了别的 PyYAML 的
贡献者都会红——而在 `#41` 落地之前，他们并没有做字节验收，红得没有道理。
所以精确版本断言放在 CI 步骤里；**这里只钉住「CI 确实引用了 constraints
文件」**，防止有人改工作流时把 `-c` 丢掉而无人察觉。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "python-ci.yml"
CONSTRAINTS = REPO_ROOT / "constraints" / "serialization-py313.txt"

CONSTRAINTS_REL = "constraints/serialization-py313.txt"
PINNED_PYYAML = "PyYAML==6.0.3"


def test_constraints_file_exists():
    assert CONSTRAINTS.is_file(), f"缺少 {CONSTRAINTS_REL}"


def test_constraints_file_pins_pyyaml_exactly():
    """必须是 `==` 精确锁。`>=` 或 `~=` 都允许 emitter 行为漂移，
    而那正是这个文件存在的唯一理由。"""
    body = CONSTRAINTS.read_text(encoding="utf-8")
    lines = [ln.strip() for ln in body.splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    assert PINNED_PYYAML in lines, f"{CONSTRAINTS_REL} 未精确锁定 PyYAML，实际：{lines}"


def test_constraints_file_pins_nothing_else():
    """范围控制：本次只锁字节敏感依赖。

    多锁一个包就多一处需要维护的版本，而 `#26` 的完整锁定方案（
    requirements.in + requirements.lock.txt）还没定。这条让「顺手多锁一个」
    变成一个必须显式修改测试的动作。
    """
    lines = [ln.strip() for ln in CONSTRAINTS.read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    assert lines == [PINNED_PYYAML], f"constraints 只应含 {PINNED_PYYAML}，实际：{lines}"


def test_requirements_keeps_the_permissive_range():
    """`requirements.txt` 不改成精确锁——它表达的是项目允许的范围。

    把范围收成精确版本会让每次升级都要改两个文件，而且会把「允许什么」
    和「验收环境用什么」这两件事混成一件。
    """
    body = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "PyYAML>=6.0" in body
    assert "PyYAML==" not in body, "requirements.txt 不应写死精确版本，那是 constraints 的职责"


def test_ci_install_step_references_the_constraints_file():
    """本组的核心：CI 安装命令必须引用 constraints 文件。

    这条防的是「有人改工作流时把 `-c` 丢掉」——那样 CI 会静默回到装最新
    PyYAML，而 golden bytes 的前提条件已经没了，却不会有任何报错。
    """
    body = CI_WORKFLOW.read_text(encoding="utf-8")
    install_lines = [ln for ln in body.splitlines() if "pip install" in ln and "-r requirements.txt" in ln]
    assert install_lines, "python-ci.yml 里找不到 `pip install -r requirements.txt`"
    for line in install_lines:
        assert CONSTRAINTS_REL in line, (
            f"CI 安装命令未引用 {CONSTRAINTS_REL}：{line.strip()}"
        )


def test_ci_asserts_pyyaml_version():
    """CI 必须显式核对 PyYAML 版本。

    只写 `-c` 不够：constraints 文件写错名字、路径打错、或 pip 出于任何原因
    没有应用它，`pip install` 都不会失败。必须有一步真的去读
    `yaml.__version__`。
    """
    body = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "yaml.__version__" in body, "CI 没有核对 PyYAML 实际版本"
    assert "6.0.3" in body, "CI 的版本核对没有绑定具体版本号"


def test_ci_runs_pip_check():
    body = CI_WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"pip\s+check", body), "CI 未执行 pip check"


def test_ci_cache_key_includes_the_constraints_file():
    """缓存键应覆盖 constraints 文件。

    **这一条的理由曾被写错，更正记录在此。** 最初写的是「缓存键不变时 CI 可能
    命中一个装着旧 PyYAML 的缓存，锁定看起来生效了实际没有」——**那是错的**。

    `actions/setup-python` 的 `cache: pip` 缓存的是 pip 的**下载/构建缓存**，
    不是 runner 上已安装的环境。缓存键陈旧不会让 pip 跳过约束解析：每次
    `pip install` 仍会重新求解 `PyYAML>=6.0` ∩ `==6.0.3`，正确性不受影响。
    真正的代价只是缓存不失效、反复下载新 wheel。

    所以这条测试保留，但降级为**效率与一致性**约束，不再声称它防的是正确性
    问题。真正保证版本正确的是 CI 里那条读 `yaml.__version__` 的断言。
    """
    body = CI_WORKFLOW.read_text(encoding="utf-8")
    m = re.search(r"cache-dependency-path:\s*(\|[\s\S]*?)(?=\n\s{6}\w|\n\s{4}-|\Z)|cache-dependency-path:\s*(.+)", body)
    assert m, "python-ci.yml 里找不到 cache-dependency-path"
    block = (m.group(1) or m.group(2) or "")
    assert CONSTRAINTS_REL in block, (
        f"cache-dependency-path 未包含 {CONSTRAINTS_REL}，缓存可能命中旧依赖：{block!r}"
    )


def test_constraints_directory_is_registered_in_pr_path_check():
    """新增的仓库根目录必须在 pr-path-check 里登记。

    `publicDirectories` 只有 tests/ docs/ .github/，`publicRootFiles` 是精确
    匹配集合。未登记的 `constraints/` 会落进 `unknownPaths`，PR 直接被拦。
    AGENTS.md 对根目录**文件**有这条要求，根目录**目录**同理。
    """
    body = (REPO_ROOT / ".github" / "workflows" / "pr-path-check.yml").read_text(encoding="utf-8")
    assert "'constraints/'" in body or '"constraints/"' in body, (
        "constraints/ 未在 pr-path-check.yml 的 publicDirectories 里登记"
    )
