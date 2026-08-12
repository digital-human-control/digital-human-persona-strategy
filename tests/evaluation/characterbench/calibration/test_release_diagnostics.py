"""生产诊断边界：真实泄漏源穿过它之后必须不再泄漏（`#37` §10.5，`#24` PR3 RED-2E-4）。

## 本档最关键的形态是「双运行」

对**同一条真实调用**跑两遍：

    裸跑（不经边界）   → 断言原始异常**确实**含敏感值   ← 证明它真是泄漏源
    穿过 boundary     → 断言全部可见诊断面不再含敏感值   ← 证明净化生效

少了第一遍，将来 core 自己碰巧改成安全消息时，第二遍照样全绿——但那时它已经不再
证明「production boundary 能净化真实泄漏异常」，只是在证明「这条路径没有泄漏」。
两者是完全不同的命题。

两个真实泄漏源（`#37` §10.5 点名的就是它们）：

    build_calibration_set.py:271   两两不重叠 → 回显 sorted(overlap) 全部候选 ID
    sampling.py:38                 候选池重复 → 回显该 candidate ID

**不手造 `ValueError("cand:...")` 代替。** 手造的异常只能证明「字符串没出去」，
证明不了「真实 core 路径的异常没出去」。

## 安全消息是**重建**的，不是清洗出来的

禁止 `str(exc)` / `repr(exc)` / `re.sub(..., str(exc))` 进入安全消息：那类方案永远
依赖黑名单的完整性，而 `#37` §10.4 已经写过为什么黑名单的完整性无法证明。安全消息
只能由白名单事实拼出——阶段名与错误类别。

`#37` §10.5 说 `selection_group` / 期望计数 / 实际计数「允许输出」，**不是「必须输出」**。
当前两个泄漏源都是普通 `AssertionError` / `ValueError`，调用点没有独立的结构化安全
信息；从异常字符串里解析组名与计数等于重新依赖敏感字符串的格式，所以不做。

## 检查的是**用户真正看得到的面**

    str(exc)
    repr(exc.args)
    traceback.format_exception(...)
    stdout
    stderr

其中 formatted traceback 最有价值：它直接证明 `from None` 把原始泄漏异常压出了正常
展示链，而不是只断言某个 Python 属性为 `None`。`__cause__` / `__suppress_context__`
另有断言，但只作结构辅助，不替代 traceback 门禁。

## 不改 core 的异常文本

`build_calibration_set.py` 与 `sampling.py` 的详细消息**保持原样**。职责划分是：

    core 直接调用        保留高诊断价值的详细错误
    production boundary  对外只给安全错误

把 core 改成不回显 ID 虽然也能让系统变安全，却会同时删掉「真实泄漏源经过 boundary
被净化」这条证据，并改掉已经裁定的职责边界。
"""
from __future__ import annotations

import dataclasses
import traceback

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import release
from evaluation.characterbench.calibration.io.release import (
    SafeReleaseError,
    diagnostic_boundary,
    release_calibration_artifacts_v1,
)
from evaluation.characterbench.calibration.sampling import one_per_group

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)
from tests.evaluation.characterbench.calibration.test_release_policy import (
    PRIVATE_RELATIVE,
    PUBLIC_RELATIVE,
)

#: `#37` §10.2 的五类，测试侧字面量。
SENTINELS = (
    "cand:persona_LEAK_CHARACTER_deadbe:0123456789abcdef",
    "persona_LEAK_PERSONA",
    "LEAK_CHARACTER_NAME",
    "LEAK_SOURCE_FACT_TEXT",
    "LEAK_RECORD_UID",
)

#: 任何 candidate ID 都以它开头——比逐个列举具体 ID 更难被绕过。
CANDIDATE_PREFIX = "cand:persona_"


@pytest.fixture
def build(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(release, "_repo_root", lambda: root)
    return root, root.joinpath(*PRIVATE_RELATIVE), root.joinpath(*PUBLIC_RELATIVE)


@pytest.fixture
def overlapping(build):
    """真实的组重叠：把 `batch2_mr1` 的一个候选也塞进 `batch2_mr3`。

    刻意选这两组：`assert_calibration_core_invariants` 前四条只涉及
    batch1 / batch2 core / MR0，都不会先行触发，于是失败的确实是两两不重叠那一条。
    """
    groups = list(build.selection_groups)
    donor = next(group for group in groups if group.name == "batch2_mr1")
    assert donor.candidates, "前提：捐出候选的组非空"
    stolen = donor.candidates[0]

    index = next(i for i, group in enumerate(groups) if group.name == "batch2_mr3")
    victim = groups[index]
    groups[index] = dataclasses.replace(
        victim, candidates=tuple(victim.candidates) + (stolen,)
    )
    return dataclasses.replace(build, selection_groups=tuple(groups)), stolen


@pytest.fixture
def duplicated(build):
    """真实的候选池重复：同一个候选出现两次。"""
    candidates = list(build.context.all_candidates)
    return candidates + [candidates[0]], candidates[0]


def visible_surfaces(error: BaseException, capsys) -> str:
    """用户真正能看到的全部诊断面拼成一段文本。"""
    captured = capsys.readouterr()
    return "\n".join([
        str(error),
        repr(error.args),
        "".join(traceback.format_exception(type(error), error, error.__traceback__)),
        captured.out,
        captured.err,
    ])


def assert_clean(text: str, *extra: str) -> None:
    assert CANDIDATE_PREFIX not in text
    for sentinel in SENTINELS:
        assert sentinel not in text, sentinel
    for value in extra:
        assert value not in text, value


# ---------------------------------------------------------------- 第一遍：证明它真是泄漏源

def test_the_overlap_path_really_leaks_when_called_directly(overlapping):
    """裸跑 core：原始异常**确实**回显整组候选 ID。

    没有这一条，下面那条「穿过 boundary 之后干净」在 core 哪天自己变安全时会静默失去
    意义——它会继续全绿，却不再证明 boundary 做了任何事。
    """
    from evaluation.characterbench.calibration.build_calibration_set import (
        assert_calibration_core_invariants,
    )

    broken, stolen = overlapping
    with pytest.raises(AssertionError) as excinfo:
        assert_calibration_core_invariants(broken)
    assert stolen.mapping_candidate_id in str(excinfo.value)
    assert CANDIDATE_PREFIX in str(excinfo.value)


def test_the_duplicate_path_really_leaks_when_called_directly(duplicated):
    """裸跑 sampling：原始异常**确实**回显该 candidate ID。"""
    candidates, repeated = duplicated
    with pytest.raises(ValueError) as excinfo:
        one_per_group(candidates, group_key=lambda candidate: candidate.persona_id)
    assert repeated.mapping_candidate_id in str(excinfo.value)


# ---------------------------------------------------------------- 第二遍：穿过边界后干净

def test_the_overlap_path_is_sanitised_by_the_release_boundary(
    overlapping, fake_repo, capsys
):
    """**同一条真实调用**，唯一的差别是跨过了 production boundary。"""
    root, private, public = fake_repo
    broken, stolen = overlapping

    with pytest.raises(SafeReleaseError) as excinfo:
        release_calibration_artifacts_v1(broken, PIPELINE_METADATA, private)

    assert_clean(
        visible_surfaces(excinfo.value, capsys),
        stolen.mapping_candidate_id,
        stolen.persona_id,
        stolen.character_name,
    )


def test_the_duplicate_path_is_sanitised_by_the_boundary(duplicated, capsys):
    """sampling 的重复异常发生在**构建期**，当前 release 签名收的是已建好的 build。

    所以这里直接把真实调用放进同一个 boundary——真实 149 接入时，「构造
    CalibrationCoreBuild」只需要落进同一个作用域，不用重新设计错误策略。
    """
    candidates, repeated = duplicated

    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("候选池分组"):
            one_per_group(candidates, group_key=lambda candidate: candidate.persona_id)

    assert_clean(visible_surfaces(excinfo.value, capsys), repeated.mapping_candidate_id)


# ---------------------------------------------------------------- 安全消息是重建的

def test_the_safe_message_is_not_derived_from_the_original(capsys):
    """哪怕原始消息**整条**都是敏感值，安全消息也不得含它的任何片段。

    `str(exc)` / `re.sub(...)` 这类「先取完整敏感消息再删敏感部分」的实现永远依赖
    黑名单完整性——`#37` §10.4 已经写过为什么那种完整性无法证明。
    """
    leaky = ValueError(" ".join(SENTINELS))
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("产物准备"):
            raise leaky
    assert_clean(visible_surfaces(excinfo.value, capsys))


def test_the_safe_message_still_says_something_useful():
    """净化不等于失去可操作性：阶段名与错误类别是 §10.5 的白名单事实。"""
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("产物准备"):
            raise ValueError(SENTINELS[0])
    message = str(excinfo.value)
    assert "产物准备" in message
    assert "ValueError" in message


def test_the_original_is_suppressed_from_the_traceback(capsys):
    """`from None` 的**行为**证明，不是只断言属性。

    只写 `assert exc.__cause__ is None` 抓不到「忘了 from None」——那时 __cause__
    本来也是 None，泄漏发生在 __context__ 经由 traceback 展示出来。
    """
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("产物准备"):
            raise ValueError(SENTINELS[0])

    formatted = "".join(
        traceback.format_exception(
            type(excinfo.value), excinfo.value, excinfo.value.__traceback__
        )
    )
    assert SENTINELS[0] not in formatted
    assert "During handling of the above exception" not in formatted


def test_the_structural_suppression_flags_are_set():
    """结构辅助，不替代上面那条 traceback 门禁。"""
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("产物准备"):
            raise ValueError(SENTINELS[0])
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__ is True


# ---------------------------------------------------------------- 边界不打印任何东西

def test_the_boundary_prints_nothing(capsys):
    """stdout / stderr 的安全性最容易推理的方式就是：这一层什么都不打印。

    真实 CLI 之后只需要 `catch SafeReleaseError` → 打印**已经安全的**那条消息 →
    非零退出，且不调用 traceback。
    """
    with pytest.raises(SafeReleaseError):
        with diagnostic_boundary("产物准备"):
            raise ValueError(SENTINELS[0])
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_a_successful_run_prints_nothing_either(build, fake_repo, capsys):
    root, private, public = fake_repo
    release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_the_boundary_is_transparent_on_success():
    with diagnostic_boundary("产物准备"):
        value = 42
    assert value == 42


# ---------------------------------------------------------------- 不二次包装

def test_an_already_safe_error_passes_through_unwrapped():
    """边界内部收到的若已经是 SafeReleaseError，原样抛出。

    再包一层会把第一层已经写好的阶段信息换成外层那句泛化文本，诊断价值凭空消失。
    """
    already_safe = SafeReleaseError("上游已经净化过的消息")
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("产物准备"):
            raise already_safe
    assert excinfo.value is already_safe


def test_nested_boundaries_do_not_stack_messages():
    inner = SafeReleaseError("内层阶段：候选池分组")
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("外层"):
            with diagnostic_boundary("内层"):
                raise inner
    assert excinfo.value is inner


# ---------------------------------------------------------------- 只 catch Exception

def test_keyboard_interrupt_passes_through(capsys):
    """与 2E-2 的 writer 同一条纪律：Ctrl-C 不是业务失败。"""
    with pytest.raises(KeyboardInterrupt):
        with diagnostic_boundary("产物准备"):
            raise KeyboardInterrupt()


def test_system_exit_passes_through():
    with pytest.raises(SystemExit):
        with diagnostic_boundary("产物准备"):
            raise SystemExit(3)


# ---------------------------------------------------------------- ExceptionGroup 也必须安全

def test_an_exception_group_is_sanitised(capsys):
    """2E-2 允许 writer 在「主流程失败 + 清理也失败」时抛 `ExceptionGroup`。

    `safe_message = f"failed: {exc}"` 这种写法会把 group 里**每个子异常**的文本一起
    带出来——这条覆盖的正是 2E-2 → 2E-4 的合法组合路径。
    """
    group = ExceptionGroup("写出失败，且清理时又发生错误", [
        ValueError(SENTINELS[0]),
        OSError(SENTINELS[3]),
    ])
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("独占写出"):
            raise group
    assert_clean(visible_surfaces(excinfo.value, capsys))


def test_a_nested_exception_group_is_also_sanitised(capsys):
    inner = ExceptionGroup("内层", [ValueError(SENTINELS[2])])
    outer = ExceptionGroup("外层", [inner, OSError(SENTINELS[4])])
    with pytest.raises(SafeReleaseError) as excinfo:
        with diagnostic_boundary("独占写出"):
            raise outer
    assert_clean(visible_surfaces(excinfo.value, capsys))


# ---------------------------------------------------------------- core 的详细诊断保持不变

def test_core_keeps_its_detailed_diagnostics(overlapping):
    """职责边界的另一半：core 直接调用时**仍然**回显完整候选 ID 集合。

    有人为了让 §10.5 变绿而去删 core 的诊断信息时，这条转红。安全是靠 boundary
    实现的，不是靠把 core 的调试能力挖空。
    """
    from evaluation.characterbench.calibration.build_calibration_set import (
        assert_calibration_core_invariants,
    )

    broken, stolen = overlapping
    with pytest.raises(AssertionError) as excinfo:
        assert_calibration_core_invariants(broken)
    assert "batch2_mr1" in str(excinfo.value) or "batch2_mr3" in str(excinfo.value)
    assert stolen.mapping_candidate_id in str(excinfo.value)


# ---------------------------------------------------------------- 路径错误不进边界

def test_a_bad_output_path_still_reports_the_path_problem(build, fake_repo):
    """路径校验**不**包进诊断边界。

    它的消息由我们自己按路径事实构造，不含任何候选内容，而调用方必须看得出是哪条
    路径规则被违反——把它一起泛化成「发布失败」会让一个纯粹的参数错误无法自助修复。
    """
    root, private, public = fake_repo
    with pytest.raises(ValueError, match="私有输出目录"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private / "run-1")
