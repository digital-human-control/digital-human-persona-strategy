"""受保护边界测试的收集完整性门禁（`#130` Round 2 Step 3R-pre）。

## 本档钉的命题

    PROTECTED_NODES  ⊆  CI 实际收集到的 node id

**不是** `"--ignore" not in command`。字符串检查只挡一种语法；把 selection 收窄成
`tests/persona_snapshot/`、加 `-k`、加 `--deselect`，都能在字符串检查下绿着通过，
而受保护的仓库边界门禁已经不再运行。

## 为什么被测对象**不在**本套件里执行

生产判据由 CI 的**独立步骤**直接执行（`python .github/scripts/verify_...py`），
不经过 pytest 的选择。本档只测那个脚本的逻辑；它转红并不等于生产门禁生效，
生产门禁生效靠的是工作流里那一步真的在跑。两件事分开记：

    verifier 逻辑正确           本档
    verifier 真的被 CI 执行     tests/test_ci_workflow_steps.py 的步骤断言

## 为什么大部分用例注入假收集器

真实收集一次约 2 秒。把每条否定用例都跑真收集会让整套慢一倍，而它们要钉的是
**判定逻辑**，不是 pytest 是否遵守 `--ignore`（那是 pytest 自己的事）。
真实收集另有三条端到端用例覆盖参数确实透传，两者不互相替代。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFIER_PY = REPO_ROOT / ".github" / "scripts" / "verify_protected_test_collection.py"
PROTECTED = "tests/evaluation/characterbench/test_tracked_content_gate.py"


def _load():
    """按路径加载：`.github` 以点开头，不是合法包名。"""
    spec = importlib.util.spec_from_file_location("verify_protected", VERIFIER_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verifier = _load()


def workflow(*commands: str) -> str:
    """渲染一份最小工作流。每条 command 单独成为一个步骤的 `run`。"""
    steps = "\n".join(
        f"      - name: step-{i}\n        run: {cmd}" for i, cmd in enumerate(commands)
    )
    return f"jobs:\n  test:\n    steps:\n{steps}\n"


def fake_collector(mapping: dict[tuple[str, ...], set[str]]):
    """按参数元组返回预置的 node 集合；未预置的参数返回空集合。"""

    def _collect(args):
        return frozenset(mapping.get(tuple(args), set()))

    return _collect


# ---------------------------------------------------------------------------
# 从工作流里认出「哪一条才是全量调用」
# ---------------------------------------------------------------------------

def test_the_informational_pytest_call_is_not_a_candidate():
    """`python -m pytest --version` 在真实工作流里存在，它不是测试选择。

    把它算成候选会让「唯一全量调用」永远数出两条，判据在第一次运行时就 fail closed
    ——方向是安全的，但那道门禁从此一直红着，最终会被关掉。
    """
    text = workflow("python -m pytest --version", "python -m pytest tests/ -q")

    assert verifier.pytest_invocations(text) == (("tests/", "-q"),)
    assert verifier.full_suite_selection(text) == ("tests/", "-q")


def test_no_pytest_invocation_fails_closed():
    """一条都找不到时不能沉默通过。authority 是「CI 实际用的参数」，取不到就没有判据。"""
    with pytest.raises(verifier.ProtectedCollectionError, match="找不到"):
        verifier.full_suite_selection(workflow("python -c 'print(1)'"))


def test_two_candidate_invocations_fail_closed():
    """多于一条时**不猜**。

    猜错的方向恰好是挑中更窄的那条，于是判据在一个不代表 CI 真实行为的参数集上通过。
    """
    text = workflow("python -m pytest tests/ -q", "python -m pytest persona_schema/ -q")

    with pytest.raises(verifier.ProtectedCollectionError, match="无法唯一确定"):
        verifier.full_suite_selection(text)


def test_pytest_mentioned_outside_a_run_block_is_not_an_invocation():
    """只从 YAML 的 `run` 里取。步骤名或注释里出现 pytest 字样不算调用。

    对原文做正则会把 `- name: Run pytest suite` 认成一条调用，于是候选数变成两条，
    判据 fail closed——症状是「明明只有一条命令却说无法唯一确定」。
    """
    text = (
        "jobs:\n  test:\n    steps:\n"
        "      - name: Run pytest suite\n        run: python -m pytest tests/ -q\n"
    )

    assert verifier.full_suite_selection(text) == ("tests/", "-q")


# ---------------------------------------------------------------------------
# 判定逻辑（注入假收集器）
# ---------------------------------------------------------------------------

def test_protected_nodes_present_in_the_ci_selection_passes():
    text = workflow("python -m pytest tests/ -q")
    collector = fake_collector({
        (PROTECTED,): {f"{PROTECTED}::test_a", f"{PROTECTED}::test_b"},
        ("tests/", "-q"): {f"{PROTECTED}::test_a", f"{PROTECTED}::test_b", "tests/other.py::test_c"},
    })

    nodes = verifier.verify(text, (PROTECTED,), collector=collector)

    assert nodes == frozenset({f"{PROTECTED}::test_a", f"{PROTECTED}::test_b"})


def test_a_missing_protected_node_fails():
    """CI 选择漏掉**任何一个**受保护用例都要红，不是「大部分收到了就算」。"""
    text = workflow("python -m pytest tests/ -q")
    collector = fake_collector({
        (PROTECTED,): {f"{PROTECTED}::test_a", f"{PROTECTED}::test_b"},
        ("tests/", "-q"): {f"{PROTECTED}::test_a"},
    })

    with pytest.raises(verifier.ProtectedCollectionError, match="未收集到"):
        verifier.verify(text, (PROTECTED,), collector=collector)


def test_an_empty_protected_file_list_fails():
    """**空集合下子集关系恒真。** 名单为空等于这道门禁不守任何东西。"""
    with pytest.raises(verifier.ProtectedCollectionError, match="列表为空"):
        verifier.verify(workflow("python -m pytest tests/ -q"), (), collector=fake_collector({}))


def test_a_protected_file_that_does_not_exist_fails():
    """文件被删除时必须红，而不是因为无事可守而通过。

    这与 `#128` 那个 `unexplained` 洞是同一类：判据的主体消失了，而判据自己没发觉。
    """
    text = workflow("python -m pytest tests/ -q")

    with pytest.raises(verifier.ProtectedCollectionError, match="不存在"):
        verifier.verify(text, ("tests/nope_does_not_exist.py",), collector=fake_collector({}))


def test_a_protected_file_that_collects_zero_tests_fails():
    """文件在、但收集出 0 个用例——子集关系仍然恒真，仍然等于没有守卫。"""
    text = workflow("python -m pytest tests/ -q")
    collector = fake_collector({("tests/", "-q"): {"tests/other.py::test_c"}})

    with pytest.raises(verifier.ProtectedCollectionError, match="0 个用例"):
        verifier.verify(text, (PROTECTED,), collector=collector)


def test_an_empty_ci_collection_is_reported_as_its_own_failure():
    """「CI 收集出 0 条」与「收集到了但缺受保护项」分开报。

    实测踩过：CI 命令自带 `-q`，脚本再追加一个 `-q` 变成 `-qq`，那个层级下
    `--collect-only` 只打计数不打 node id，解析结果是空集合。颜色对、原因错，
    排查时看到的是一条指向 CI 选择的假线索。
    """
    text = workflow("python -m pytest tests/ -q")
    collector = fake_collector({(PROTECTED,): {f"{PROTECTED}::test_a"}})

    with pytest.raises(verifier.ProtectedCollectionError, match="收集出 0 个用例"):
        verifier.verify(text, (PROTECTED,), collector=collector)


# ---------------------------------------------------------------------------
# 真实收集（少数几条，证明参数确实透传到 pytest）
# ---------------------------------------------------------------------------

def test_verbosity_flags_do_not_break_node_id_parsing():
    """自带 `-q` 的选择必须仍然解析得出 node id。

    这条钉的正是上面那个实测过的失效：叠加成 `-qq` 后 `--collect-only` 不再打印
    node id。剔除详略参数、由脚本自己定层级，是唯一能同时接受 `-q`、`-v` 和无参
    三种 CI 写法的做法。
    """
    quiet = verifier.collect([PROTECTED, "-q"])
    verbose = verifier.collect([PROTECTED, "-v"])
    plain = verifier.collect([PROTECTED])

    assert quiet, "自带 -q 的选择解析出空集合——详略参数没有被剔除"
    assert quiet == verbose == plain


def test_ignore_really_reaches_pytest_and_removes_the_protected_file():
    """`--ignore` 确实透传：受保护文件被排除后必须收集不到它。

    基底用**目录**而不是文件。实测过：`--ignore` 不会覆盖显式指名的路径，
    `pytest <受保护文件> --ignore=<它的父目录>` 照样把它收进来，那条断言会以
    「`--ignore` 好像没生效」的形态失败，而真实原因是基底写错了。

    同时断言 collected 非空：只有「别的用例还在、唯独受保护的那些不见了」才说明
    `--ignore` 是**选择性**地移除了它，而不是整个收集失败。
    """
    base = "tests/evaluation/characterbench"
    collected = verifier.collect([base, f"--ignore={PROTECTED}"])

    assert collected, "整个收集为空，说明失败原因不是 --ignore 选择性排除"
    assert not any(node.startswith(PROTECTED) for node in collected)


def test_the_real_repository_currently_passes_the_gate():
    """**常驻断言。** 真实工作流 + 真实收集，端到端。

    它转红的含义是：CI 的测试选择已经不再覆盖受保护的仓库边界门禁。
    """
    nodes = verifier.verify(verifier.CI_WORKFLOW.read_text(encoding="utf-8"))

    assert nodes, "受保护用例集合为空"
    # 按**真实名单**逐条归属，不写死单个文件：3R-b 之后名单是两条，写死
    # `startswith(PROTECTED)` 会把第二个文件的 node 判成越界。
    assert all(
        any(node.startswith(f) for f in verifier.PROTECTED_TEST_FILES) for node in nodes
    )
    # 每个受保护文件都必须**真的**贡献了 node——否则「名单加了一条但它一个用例
    # 都没有」会以全绿的形式通过。
    for protected in verifier.PROTECTED_TEST_FILES:
        assert any(node.startswith(protected) for node in nodes), protected


def test_the_protected_list_is_not_empty_and_every_entry_exists():
    """名单本身的守卫：不得为空，且每一条都必须真实存在。

    不钉具体条数——将来给受保护文件加第 37 个用例是合法的，不该把这条弄红。
    **成员资格**由下一条单独钉住：这条是包含式的，名单缩水时它不会说话。
    """
    assert verifier.PROTECTED_TEST_FILES
    for relative in verifier.PROTECTED_TEST_FILES:
        assert (REPO_ROOT / relative).is_file(), relative


def test_the_protected_list_names_exactly_the_declared_repo_boundary_gates():
    """**成员资格钉成相等，不是包含。**

    上面两条都在**当前名单上**逐条求值：名单里剩几条，它们就检查几条。于是从名单里
    删掉一条的改动全绿——被守护对象消失，包含式判据跟着空洞成立。

    这个缺口的强度还随名单长度反着变，很容易被忽略：

        名单只有 1 条   删掉它 → 空表 → 撞上「不得为空」→ 红
        名单有 2 条以上 删掉任意一条 → 剩下的仍然逐条通过 → 全绿

    3R-b 把名单从 1 条加到 2 条，那层附带保护正好在这一刻消失，所以补在这里。
    实测：把 `tests/test_delivery_cleanliness.py` 从名单里删掉，全量 3032 passed。

    钉相等的两个方向都是有意的：

        少一条 → 红。有人把仓库边界门禁移出保护范围，必须有人看见。
        多一条 → 也红。新增受保护文件是一次治理决定（收录标准见
                 `verify_protected_test_collection.py` 里 PROTECTED_TEST_FILES 的注释），
                 应当在这里显式过一遍，而不是某个 PR 顺手加进去没人发现。

    递归到此为止：本文件自己**不在**受保护名单里。把守卫的守卫也收进去会让名单按
    收录标准之外的理由膨胀，而那份注释明确警告过膨胀的后果。这一层的登记见 PR 正文。
    """
    assert verifier.PROTECTED_TEST_FILES == (
        "tests/evaluation/characterbench/test_tracked_content_gate.py",
        "tests/test_delivery_cleanliness.py",
    )
