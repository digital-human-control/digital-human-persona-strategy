"""独占写出的生命周期（`#37` §9 / §9.1，`#24` PR3 RED-2E-2）。

## writer 只认识 Path 与 bytes

它不认识 `CalibrationCoreBuild`、manifest、`BundleIdentity`，不 `json.loads`、
不算 SHA、不跑隐私或 schema 校验、不判断目标是否属于生产 `/data/`，也**不建目录**。
只要它能接到业务对象，就有机会在写盘阶段重新序列化或重新计算摘要，而
「所有内容在首字节写出前已冻结」正是 2E-1 花整档建立起来的性质。

目录创建留给 2E-3：writer 一旦开始 `mkdir`，「本次创建的文件」之外又多出一套
「本次创建的目录」的清理合同，而 `#37` §9.1 只冻结了文件那一套。

生产 root / `..` / symlink 逃逸全部属于 2E-3（§9.2）。所以本文件的计划直接指向
`tmp_path`——`#37` §9.2 原话就是「测试可以对临时目录调用底层 serializer」。

## §9.1 七条与本文件的对应

    1 内存先行            2E-1 已证
    2 写前一次性检查全部目标   test_precheck_is_one_pass_before_any_open
    3 任一已存在 → 零字节    同上 + test_retry_with_residual_writes_nothing
    4 实际写入用 "xb"       test_open_uses_exclusive_binary_mode
                          test_a_file_appearing_after_the_precheck_still_fails
    5 失败时清本次创建的      test_write_failure_removes_the_file_created_this_call
                          test_close_failure_removes_it_too
    6 绝不删既有文件         test_a_foreign_file_is_never_removed
                          test_the_racing_file_is_left_untouched
    7 清理异常与原异常分开     test_dual_failure_keeps_both_exceptions

## 三个最容易「看起来等价」的地方

**预检查是一次性的还是边写边查。** 只让第一个目标预先存在时两种实现同解——都在第一个
目标上失败且零字节写出。让**第四个**目标预先存在才分叉：边写边查会先把前三个写出来。

**登记发生在 open 成功时还是 with 结束后。** 只注入 `write()` 失败时两种实现同解，
因为 `with` 尚未结束、两种写法都还没登记……不对，恰恰相反：write 失败时「open 后
登记」已登记而「with 后登记」没有，所以这条能分。真正分不开的是把登记挪到
`write()` 成功之后——那要靠 **close 失败**才能分。两条都要有。

**清理是「删本次创建的」还是「把 plan 里的路径全删」。** 全部目标都由本次创建时两者
同解。竞态 fixture 让 plan 里出现一个**不是**本次创建的目标，两者立刻分叉。
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.io import writer
from evaluation.characterbench.calibration.io.writer import (
    PlannedWrite,
    ResolvedWritePlan,
    write_resolved_plan_v1,
)

PAYLOAD_A = b'{\n  "a": 1\n}\n'
PAYLOAD_B = b'{\n  "b": 2\n}\n'
PAYLOAD_C = b'{\n  "c": 3\n}\n'
PAYLOAD_D = b'{\n  "d": 4\n}\n'

FOREIGN_TEXT = b"foreign content that must survive\n"


class InjectedFailure(Exception):
    """测试自己的异常类型。用它而不是 `RuntimeError`，是为了让

        caught is boom

    这条断言有意义——writer 若重包装成 `RuntimeError(str(boom))`，类型与实例都会变。
    """


def plan_for(directory: Path, *names_and_payloads) -> ResolvedWritePlan:
    return ResolvedWritePlan(
        writes=tuple(
            PlannedWrite(target=directory / name, final_bytes=payload)
            for name, payload in names_and_payloads
        )
    )


def four_file_plan(directory: Path) -> ResolvedWritePlan:
    return plan_for(
        directory,
        ("a.json", PAYLOAD_A), ("b.json", PAYLOAD_B),
        ("c.json", PAYLOAD_C), ("d.json", PAYLOAD_D),
    )


class StreamProbe:
    """包住真实文件对象的探针。

    **不替换成纯内存假货**：那样「文件被创建了」「字节落到盘上了」都无从验证，而这
    一档要证的恰恰是盘上发生了什么。探针只在指定环节插入失败。
    """

    def __init__(self, real, *, on_write=None, on_close=None, short=False):
        self._real = real
        self._on_write = on_write
        self._on_close = on_close
        self._short = short

    def __enter__(self):
        self._real.__enter__()
        return self

    def __exit__(self, *exc_info):
        result = self._real.__exit__(*exc_info)
        if self._on_close is not None:
            # 真实文件此时已经关闭：内容在盘上，异常发生在 close 环节。
            raise self._on_close
        return result

    def write(self, data):
        if self._on_write is not None:
            raise self._on_write
        written = self._real.write(data)
        return written - 1 if self._short else written


@pytest.fixture
def seam(monkeypatch):
    """替换 `_open_exclusive` 这个**私有 module-level 接缝**。

    生产签名里不加 `_stream_factory=` 之类的可测性参数：那会把测试需要暴露到公共
    API 上，而 writer 的公共面越窄越好。
    """
    real = writer._open_exclusive
    state = {"opened": []}

    def install(**probe_kwargs):
        # 在**安装时**取出 hook。写成在 replacement 里 pop 会让它只在第一次调用时
        # 生效——「第二个文件上失败」那类夹具会因此静默变成 happy path。
        hook = probe_kwargs.pop("before_open", None)

        def replacement(path):
            state["opened"].append(path)
            if hook is not None:
                hook(path)
            return StreamProbe(real(path), **probe_kwargs)

        monkeypatch.setattr(writer, "_open_exclusive", replacement)
        return state

    install.state = state
    return install


@pytest.fixture
def counting_seam(monkeypatch):
    """只计数，不改变行为。用于「零次 open」这类断言。"""
    real = writer._open_exclusive
    opened: list[Path] = []

    def replacement(path):
        opened.append(path)
        return real(path)

    monkeypatch.setattr(writer, "_open_exclusive", replacement)
    return opened


def names_in(directory: Path) -> list[str]:
    return sorted(entry.name for entry in directory.iterdir())


# ---------------------------------------------------------------- happy path

def test_all_targets_are_created_with_the_exact_bytes(tmp_path):
    plan = four_file_plan(tmp_path)
    write_resolved_plan_v1(plan)
    for planned in plan.writes:
        assert planned.target.read_bytes() == planned.final_bytes


def test_returned_paths_are_the_targets_in_plan_order(tmp_path):
    """计划顺序刻意**不是**字典序。

    实测：用 a/b/c/d 这种本身有序的名字时，把返回值换成 `tuple(sorted(created))`
    的注入**零失败**——两种实现在那份夹具上同解。真实的四个逻辑名同样不是字典序
    （batch1 / batch2 / calibration_batch… / calibration_annotation…），返回值一旦
    被排序，调用方按位置取路径就会拿错。
    """
    plan = plan_for(
        tmp_path,
        ("d.json", PAYLOAD_D), ("b.json", PAYLOAD_B),
        ("c.json", PAYLOAD_C), ("a.json", PAYLOAD_A),
    )
    returned = write_resolved_plan_v1(plan)
    assert returned == tuple(w.target for w in plan.writes)
    assert returned != tuple(sorted(returned)), "前提：夹具的计划顺序不是字典序"


def test_no_extra_file_is_created(tmp_path):
    """`#37` §11.2 第 4 条：直接枚举目录，断言没有额外文件。

    `/data/` 整体被 gitignore，`git status` 看不见私有产物——枚举是唯一的证据来源。
    """
    write_resolved_plan_v1(four_file_plan(tmp_path))
    assert names_in(tmp_path) == ["a.json", "b.json", "c.json", "d.json"]


def test_bytes_are_written_in_binary_mode(tmp_path):
    """文本模式在本机会把 `\\n` 翻成 `\\r\\n`，`read_bytes()` 立刻分叉。

    `#37` §14 的「禁止受哈希产物使用未指定 newline 的文本模式写入」在这里变成一条
    可执行断言，而不是一句约定。
    """
    payload = b"a\nb\n"
    target = tmp_path / "raw.json"
    write_resolved_plan_v1(ResolvedWritePlan(
        writes=(PlannedWrite(target=target, final_bytes=payload),)
    ))
    assert target.read_bytes() == payload
    assert b"\r" not in target.read_bytes()


def test_open_uses_exclusive_binary_mode(tmp_path, monkeypatch):
    """`#37` §9 明写 `open("xb")`，所以模式本身也钉住。

    行为侧的证明在竞态那条——但合同写了字面量，字面量就该有断言。
    """
    modes = []
    real_open = Path.open

    def recording_open(self, mode="r", *args, **kwargs):
        modes.append(mode)
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", recording_open)
    write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))
    assert modes == ["xb"]


def test_write_bytes_is_not_used(tmp_path, monkeypatch):
    """`#37` §9：不得使用 `Path.write_bytes()`——它内部以 `wb` 打开，会截断既有文件。"""
    def explode(*args, **kwargs):
        raise AssertionError("writer 使用了会截断既有文件的 write_bytes()")

    monkeypatch.setattr(Path, "write_bytes", explode)
    write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))


# ---------------------------------------------------------------- 计划的性质

def test_duplicate_targets_are_rejected(tmp_path):
    """同一路径出现两次时，第二次必然撞上自己刚创建的文件——那是计划缺陷，
    不该以 `FileExistsError` 的形态在写到一半时才暴露。"""
    duplicated = ResolvedWritePlan(writes=(
        PlannedWrite(target=tmp_path / "a.json", final_bytes=PAYLOAD_A),
        PlannedWrite(target=tmp_path / "a.json", final_bytes=PAYLOAD_B),
    ))
    with pytest.raises(ValueError, match="唯一"):
        write_resolved_plan_v1(duplicated)
    assert names_in(tmp_path) == []


def test_the_plan_is_immutable(tmp_path):
    plan = four_file_plan(tmp_path)
    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.writes = ()
    assert type(plan.writes) is tuple


def test_an_empty_plan_writes_nothing_and_returns_nothing(tmp_path):
    assert write_resolved_plan_v1(ResolvedWritePlan(writes=())) == ()
    assert names_in(tmp_path) == []


# ---------------------------------------------------------------- 预检查是一次性的

def test_precheck_is_one_pass_before_any_open(tmp_path, counting_seam):
    """**第四个**目标预先存在。

    只让第一个目标预先存在时，「一次性预检查」与「边遍历边检查」同解——两者都在第
    一个目标上失败、零字节写出。让最后一个预先存在才分叉：边写边查会先把前三个
    写出来，然后才发现第四个。
    """
    existing = tmp_path / "d.json"
    existing.write_bytes(FOREIGN_TEXT)

    with pytest.raises(FileExistsError):
        write_resolved_plan_v1(four_file_plan(tmp_path))

    assert counting_seam == [], "预检查失败时不得打开任何目标"
    assert names_in(tmp_path) == ["d.json"], "前三个目标不得被创建"
    assert existing.read_bytes() == FOREIGN_TEXT, "既有文件的字节必须一字未动"


def test_precheck_failure_reports_the_existing_target(tmp_path):
    (tmp_path / "c.json").write_bytes(FOREIGN_TEXT)
    with pytest.raises(FileExistsError) as excinfo:
        write_resolved_plan_v1(four_file_plan(tmp_path))
    assert "c.json" in str(excinfo.value)


def test_retry_with_residual_writes_nothing(tmp_path, counting_seam):
    """`#37` §9.1：再次运行遇残留文件必须失败——不得「存在就跳过」，不得自动覆盖。"""
    plan = four_file_plan(tmp_path)
    write_resolved_plan_v1(plan)
    before = {w.target: w.target.read_bytes() for w in plan.writes}
    counting_seam.clear()

    with pytest.raises(FileExistsError):
        write_resolved_plan_v1(plan)

    assert counting_seam == [], "残留存在时零次 open"
    assert {w.target: w.target.read_bytes() for w in plan.writes} == before
    assert names_in(tmp_path) == ["a.json", "b.json", "c.json", "d.json"]


# ---------------------------------------------------------------- "xb" 与竞态

def test_a_file_appearing_after_the_precheck_still_fails(tmp_path, seam):
    """预检查通过之后、打开 B 之前，外部创建了 B。

    这一条同时证明三件事，比 `mode == "xb"` 强：
      1. `xb` 真的在起作用（`wb` 会静默覆盖 B）；
      2. 竞态不会覆盖别人的文件；
      3. 清理**不是**「把 plan 里的路径全删」——B 在 plan 里，但不是本次创建的。
    """
    target_a = tmp_path / "a.json"
    target_b = tmp_path / "b.json"

    def create_b_externally(path):
        if path == target_a and not target_b.exists():
            target_b.write_bytes(FOREIGN_TEXT)

    seam(before_open=create_b_externally)

    with pytest.raises(FileExistsError):
        write_resolved_plan_v1(plan_for(
            tmp_path, ("a.json", PAYLOAD_A), ("b.json", PAYLOAD_B)
        ))

    assert not target_a.exists(), "本次创建的 A 必须被清理"
    assert target_b.read_bytes() == FOREIGN_TEXT, "竞态出现的 B 不得被覆盖或删除"
    assert names_in(tmp_path) == ["b.json"]


# ---------------------------------------------------------------- 登记时机

def test_write_failure_removes_the_file_created_this_call(tmp_path, seam):
    """登记若发生在 `write()` 成功之后，本条转红。"""
    boom = InjectedFailure("write 失败")
    seam(on_write=boom)

    with pytest.raises(InjectedFailure):
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))

    assert names_in(tmp_path) == [], "open('xb') 成功的那一刻文件就属于本次调用"


def test_close_failure_removes_it_too(tmp_path, seam):
    """**写成功、close 失败。**

    只注入 `write()` 失败抓不到「登记挪到 `write()` 之后」这种写法；close 失败才能。
    `#37` §9 的登记时机理由原文点名的正是「此后的短写、flush 异常或 close 异常」。
    """
    boom = InjectedFailure("close 失败")
    seam(on_close=boom)

    with pytest.raises(InjectedFailure):
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))

    assert names_in(tmp_path) == [], "close 抛错时文件已在盘上，必须已登记并被清理"


def test_short_write_is_detected(tmp_path, seam):
    seam(short=True)
    with pytest.raises(OSError, match="short write"):
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))
    assert names_in(tmp_path) == []


def test_failure_on_a_later_file_cleans_up_the_earlier_ones(tmp_path, seam):
    """A 写成功、B 上失败：A 也必须被清掉，不能留半套。"""
    boom = InjectedFailure("第二个文件失败")
    target_b = tmp_path / "b.json"

    def fail_on_b(path):
        if path == target_b:
            raise boom

    seam(before_open=fail_on_b)

    with pytest.raises(InjectedFailure):
        write_resolved_plan_v1(plan_for(
            tmp_path, ("a.json", PAYLOAD_A), ("b.json", PAYLOAD_B)
        ))

    assert names_in(tmp_path) == []


# ---------------------------------------------------------------- 既有文件永不删

def test_a_foreign_file_is_never_removed(tmp_path, seam):
    """`#37` §9.1 第 6 条。同目录下与本次无关的文件必须原封不动。"""
    foreign = tmp_path / "someone_elses.json"
    foreign.write_bytes(FOREIGN_TEXT)
    seam(on_write=InjectedFailure("失败"))

    with pytest.raises(InjectedFailure):
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))

    assert foreign.read_bytes() == FOREIGN_TEXT
    assert names_in(tmp_path) == ["someone_elses.json"]


# ---------------------------------------------------------------- 原异常与清理异常

def test_the_original_exception_is_reraised_unchanged(tmp_path, seam):
    """清理全部成功时，抛出的必须**就是**原异常实例。

    断言 `is boom` 而不是类型或消息：`RuntimeError(str(boom))` 这种重包装在类型断言
    下可能仍然通过，而它已经把原始 traceback 与异常身份丢掉了。
    """
    boom = InjectedFailure("原始失败")
    seam(on_write=boom)

    with pytest.raises(InjectedFailure) as excinfo:
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))

    assert excinfo.value is boom


def test_dual_failure_keeps_both_exceptions(tmp_path, seam, monkeypatch):
    """主异常 + 清理异常：两个都必须还在，谁都不许被吞掉。

    只冻结**语义**（两个实例都在 group 里），不冻结整句 prose。
    """
    boom = InjectedFailure("原始失败")
    cleanup_boom = InjectedFailure("清理也失败")
    seam(on_write=boom)

    def failing_unlink(self, *args, **kwargs):
        raise cleanup_boom

    monkeypatch.setattr(Path, "unlink", failing_unlink)

    with pytest.raises(ExceptionGroup) as excinfo:
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))

    inner = list(excinfo.value.exceptions)
    assert boom in inner, "原始异常被清理异常吞掉了"
    assert cleanup_boom in inner, "清理异常没有被报告"


def test_a_cleanup_error_does_not_abort_the_remaining_cleanup(tmp_path, seam, monkeypatch):
    """清理是「尽力」的：第一个文件删不掉，第二个仍然必须被尝试。

    `for p in created: p.unlink()` 不套 try 时，第一个 unlink 抛错就会让后面的文件
    连尝试都没有——而它们同样是本次调用创建的。
    """
    boom = InjectedFailure("第三个文件失败")
    target_c = tmp_path / "c.json"

    def fail_on_c(path):
        if path == target_c:
            raise boom

    seam(before_open=fail_on_c)

    attempted: list[str] = []

    def flaky_unlink(self, *args, **kwargs):
        attempted.append(self.name)
        raise InjectedFailure(f"清理 {self.name} 失败")

    monkeypatch.setattr(Path, "unlink", flaky_unlink)

    with pytest.raises(ExceptionGroup) as excinfo:
        write_resolved_plan_v1(plan_for(
            tmp_path, ("a.json", PAYLOAD_A), ("b.json", PAYLOAD_B), ("c.json", PAYLOAD_C)
        ))

    assert attempted == ["a.json", "b.json"], "两个本次创建的文件都必须被尝试清理"
    assert boom in list(excinfo.value.exceptions)
    assert len(excinfo.value.exceptions) == 3, "原异常 + 两条清理异常"


def test_base_exceptions_pass_through_untouched(tmp_path, seam):
    """只 catch `Exception`。

    把 `KeyboardInterrupt` / `SystemExit` 也卷进 group 会让 Ctrl-C 变成一个需要
    `except*` 才能处理的东西。代价是这时不做清理——`#37` §9 已明写「进程被强杀仍可能
    留下半套产物」，那是声明过的边界，不是缺陷。

    **这一条单独存在时没有鉴别力**：把 `except Exception` 改成 `except BaseException`
    后，清理成功、裸 `raise` 原样抛出，`raises(KeyboardInterrupt)` 照样绿（实测零失败）。
    分叉只发生在清理**也**失败的时候——见下一条。
    """
    seam(on_write=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))


def test_a_base_exception_is_not_wrapped_even_when_cleanup_fails(tmp_path, seam, monkeypatch):
    """上一条的鉴别力补足：`BaseException` + 清理失败。

    `except BaseException` 的实现在这里会走进 `ExceptionGroup([KeyboardInterrupt, …])`,
    而 `ExceptionGroup` 拒绝容纳非 `Exception`，于是 Ctrl-C 变成一个 `TypeError`——
    用户按下的中断被换成了一个看起来像 bug 的东西。
    """
    seam(on_write=KeyboardInterrupt())
    monkeypatch.setattr(
        Path, "unlink",
        lambda self, *a, **k: (_ for _ in ()).throw(InjectedFailure("清理失败")),
    )
    with pytest.raises(KeyboardInterrupt):
        write_resolved_plan_v1(plan_for(tmp_path, ("a.json", PAYLOAD_A)))


# ---------------------------------------------------------------- 不建目录

def test_writer_does_not_create_missing_directories(tmp_path):
    """目录创建属于 2E-3。writer 一旦 `mkdir`，「本次创建的目录」又是一套 `#37` 没有
    冻结的清理合同。父目录不存在时底层 open 自然失败，这就是正确行为。"""
    missing = tmp_path / "not_created_yet"
    with pytest.raises(OSError):
        write_resolved_plan_v1(plan_for(missing, ("a.json", PAYLOAD_A)))
    assert not missing.exists()
