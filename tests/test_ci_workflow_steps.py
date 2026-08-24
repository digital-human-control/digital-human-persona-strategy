"""CI workflow 的 step 级门禁（`#44` 评审后重写）。

## 原来的断言证明不了它声称的事

初版是全文件子串匹配：

    assert "yaml.__version__" in body
    assert "6.0.3" in body

它只证明这两个字符串**出现在文件某处**，不证明它们出现在真正做验证的那个
step 里，更不证明该 step 同时核验了 import 到的实现与已安装 distribution。

（顺带澄清：评审最初说「删掉 Verify step 后测试仍通过」——实测**不成立**，
因为 `6.0.3` 会随 step 一起消失，第二条断言会红。但下面这种退化确实能通过，
所以问题真实存在，只是理由不同。）

    - name: Show environment
      run: python -c "import yaml; print(yaml.__version__)"   # 提供 yaml.__version__

    - name: Verify byte-sensitive dependency pins
      run: echo "expected version is 6.0.3"                   # 提供 6.0.3

两个字符串都在，实际什么都没验证。

## 判据：必须存在**单个** step 同时满足四项

不按 step 名字定位，而是要求「存在某一个 step，它的 run 同时包含四项标记」。
两个好处：改名不误报（改名是合法重构），而把验证拆散到两个 step 就无法满足
「同一个 step」——恰好挡住上面那种退化。

四项标记是互补的：`yaml.__version__` 验证**实际导入到的实现**，
`version("PyYAML")` 验证**装进环境的分发包**，两者不一致说明有同名本地模块
遮蔽；缺任何一个都只验证了一半。

## 这条路的天花板

静态检查 workflow 文本只能证明「命令写在那里」，证明不了「它会在版本不对时
真的非零退出」。后者由 CI 实际运行时保证——版本不符时 `sys.exit(str)` 返回
非零，job 失败。两者分工，不互相替代。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "python-ci.yml"

CONSTRAINTS_REL = "constraints/serialization-py313.txt"
PINNED_VERSION = "6.0.3"

#: 真正做版本核验的 step 必须同时满足这四项，缺一不可。
#:
#: 用正则而非字面子串：`python -c "..."` 内部只能用单引号，所以工作流里写的是
#: `version('PyYAML')`。断言不该关心引号风格——那样测试是在钉当前写法，
#: 而不是钉「这件事被验证了」。
REQUIRED_VERIFY_PATTERNS = (
    (r"yaml\.__version__", "实际导入到的 yaml 实现版本"),
    (r"version\(\s*['\"]PyYAML['\"]\s*\)", "已安装的 PyYAML distribution 版本"),
    (re.escape(PINNED_VERSION), f"绑定到具体版本 {PINNED_VERSION}"),
    (r"pip\s+check", "依赖关系自洽"),
)


def _steps() -> list[dict]:
    doc = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    out: list[dict] = []
    for job in doc.get("jobs", {}).values():
        out.extend(job.get("steps", []) or [])
    return out


def _strip_shell_comments(run: str) -> str:
    """去掉整行 shell 注释再做匹配。

    **这一步是变异测试补出来的。** 不去注释时，把验证命令改成

        # python -m pip check

    仍然满足 `pip\\s+check` 正则——门禁完全看不出验证已被停用。这与本文件
    开头描述的原缺陷是同一类错误：在脚本文本里做子串匹配，分不清代码和注释。

    只处理整行注释，不试图解析行尾注释：`echo "# not a comment"` 这类情况需要
    真正的 shell 词法分析，而那超出本门禁的职责。整行注释已经覆盖了实际会
    发生的停用方式。
    """
    return "\n".join(ln for ln in run.splitlines() if not ln.strip().startswith("#"))


def _run_texts() -> list[str]:
    return [_strip_shell_comments(s["run"]) for s in _steps() if isinstance(s.get("run"), str)]


def _fully_verifies(run: str) -> bool:
    """该 step 的 run 是否同时满足四项验证。"""
    return all(re.search(p, run) for p, _ in REQUIRED_VERIFY_PATTERNS)


def test_workflow_parses_and_has_steps():
    """先证明解析本身有效，否则下面全是空集合上的断言。"""
    assert _steps(), "python-ci.yml 解析不出任何 step"
    assert _run_texts(), "没有任何带 run 的 step"


def test_one_single_step_performs_the_full_version_verification():
    """核心断言：必须存在**单个** step 同时满足四项标记。

    拆散到两个 step 就不满足——这正是要挡的退化。
    """
    satisfying = [r for r in _run_texts() if _fully_verifies(r)]
    assert satisfying, (
        "没有任何单个 step 同时满足四项验证："
        f"{[d for _, d in REQUIRED_VERIFY_PATTERNS]}。把它们拆到不同 step 不算数"
        "——验证必须在同一处完成，否则删掉其中一半不会被发现。"
    )


@pytest.mark.parametrize("pattern,desc", REQUIRED_VERIFY_PATTERNS,
                         ids=[d for _, d in REQUIRED_VERIFY_PATTERNS])
def test_each_verification_marker_is_individually_required(pattern, desc):
    """逐项要求，让失败信息指出缺的是哪一项。

    `yaml.__version__` 与 `version("PyYAML")` 缺任何一个都只验证了一半：
    前者是导入到的实现，后者是装进环境的分发包。
    """
    assert any(re.search(pattern, r) for r in _run_texts()), f"没有任何 step 验证「{desc}」"


def test_install_step_uses_requirements_and_constraints():
    """安装 step 必须同时引用 requirements 与 constraints。"""
    installs = [r for r in _run_texts() if "pip install" in r and "-r requirements.txt" in r]
    assert installs, "找不到 `pip install -r requirements.txt`"
    for r in installs:
        assert CONSTRAINTS_REL in r, f"安装命令未引用 {CONSTRAINTS_REL}：{r.strip()[:120]}"


def test_verification_is_not_neutralised_by_continue_on_error():
    """做验证的那个 step 不得带 `continue-on-error: true`。

    那会让它失败也不影响 job 结论，等于验证不存在——而静态子串检查完全看不见
    这种退化。
    """
    for s in _steps():
        run = s.get("run")
        if isinstance(run, str) and _fully_verifies(run):
            assert not s.get("continue-on-error"), (
                "版本验证 step 带了 continue-on-error，失败不会让 job 红"
            )


def test_the_protected_collection_gate_runs_as_its_own_step():
    """**收集完整性判据必须自己执行，不经过 pytest 的选择。**

    写成套件里的一个测试会有同型漏洞：任何收窄 pytest selection 的改动会把被守护
    对象与守卫**一起**排除，CI 仍然全绿——守卫和被守护对象一起消失。

    本条钉的是「那一步真的在工作流里」，与 `tests/test_protected_test_collection.py`
    钉的「脚本逻辑正确」是两件事，缺哪一件那道门禁都不成立。
    """
    steps = _steps()
    runs = [step.get("run") or "" for step in steps]
    gate = [r for r in runs if "verify_protected_test_collection.py" in r]

    assert len(gate) == 1, "工作流里没有独立执行收集完整性判据的步骤"
    assert not any("pytest" in r for r in gate), (
        "收集完整性判据被塞进了 pytest 调用里——那样它会随 selection 一起被排除"
    )

    gate_index = next(
        i for i, r in enumerate(runs) if "verify_protected_test_collection.py" in r
    )
    suite_index = next(
        i for i, r in enumerate(runs)
        if "pytest" in r and "--version" not in r
    )
    assert gate_index < suite_index, "判据应作为 preflight 先跑，失败时快速反馈"
