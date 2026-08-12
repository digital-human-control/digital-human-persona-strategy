"""`calibration/io/` 的二进制写出门禁（`#37` §14「字节确定性」第 7 条，`#24` A14-7）。

## 为什么不是把 writer.py 塞进 `#35` 那份名单

`test_artifact_io_gate.py` 的 `_GUARDED_MODULES` 是**显式枚举**的三个模块，注释写得很
清楚：「门禁范围就是 `#35` 的范围，多一个少一个都要显式改这里」。那对 `#35` 是正确的
设计，但用在这里会留下同一类缺口——将来 `calibration/io/foo.py` 新增一个 text writer
时，没有任何东西会提醒谁去改那份名单。§14 回填时发现的正是这个：PR3 侧只有行为证明
（writer 的 mode 断言 + 二进制探针 + 注入），没有能拦住「别处新增」的静态门禁。

所以本门禁**自动发现**：

    evaluation/characterbench/calibration/io/*.py

非递归即可——`test_calibration_boundary.py::test_core_has_only_allowed_python_subpackages`
已经断言 `io` 是 calibration 下唯一含 Python 文件的子包，`io/` 自己再开子包会先在那里红。

## 判据比 `#35` 更严：只允许二进制

复用 `gate_analysis.classify_open_call`（那份分析器的五条已实测绕过路径与失败关闭策略
不必重写一遍），但**裁决映射不同**：

    #35   文本写 + newline 钉住 LF  → OK
    本门禁 同一形态                  → **FAIL**

`p.open("w", newline="")` 在 `#35` 下判 `ok`，在这里必须被拒。理由是合同不同：`#35` 要的
是「文本写也别翻译行尾」，PR3 要的是「受哈希产物的 content sink 只能是二进制」。文本
模式即使钉住 newline，编码层仍可能引入差异，而这些字节的 SHA 已经写进了公开 manifest。

因此本门禁只放行 `NOT_TEXT_WRITE`（二进制写与只读），其余四种裁决——包括 `OK`——全判失败。

## 三条辅助禁令

`Path.write_text` / `Path.write_bytes` / `json.dump` 都不经过 `open` 的裁决路径：

    write_text    直接文本写，`classify_open_call` 看不到
    write_bytes   `#37` §9 明令禁止（内部以 `wb` 打开，会截断既有文件）
    dump          `json.dump(payload, sink)` 把序列化与写盘合成一步

`json.dumps`（有 s）是纯内存的，必须放行——两者只差一个字母，这正是需要正控的地方。
"""
from __future__ import annotations

import ast

import pytest

from calibration_io_write_gate import (
    CALIBRATION_IO_DIR,
    KNOWN_IO_MODULES,
    offenders,
    scan_calibration_io,
)


# ---------------------------------------------------------------- 施加于真实模块

def test_every_calibration_io_module_writes_binary_only():
    found = scan_calibration_io()
    assert found == {}, f"calibration/io 出现非二进制写出: {found}"


def test_the_gate_discovers_modules_automatically():
    """名单是 glob 出来的，不是手写的。

    非空守卫：glob 指错目录时上面那条会静默变成「扫了 0 个模块，没有 offender」。
    """
    discovered = {path.name for path in CALIBRATION_IO_DIR.glob("*.py")}
    assert KNOWN_IO_MODULES <= discovered, (
        f"已知模块缺失，glob 可能指错目录: {KNOWN_IO_MODULES - discovered}"
    )
    assert len(discovered) >= len(KNOWN_IO_MODULES)


def test_a_new_module_would_be_covered_without_editing_any_list():
    """自动发现的意义：新增模块**不需要**有人记得改名单。

    直接把一个违规源码交给同一个 `offenders()`——它就是 `scan_calibration_io()`
    对每个 glob 到的文件调用的那一个。
    """
    assert offenders(ast.parse('p.open("w", newline="")')) != []


# ---------------------------------------------------------------- 正控：必须被拒

_MUST_BE_CAUGHT = [
    pytest.param('p.open("w")', id="text_write"),
    pytest.param('p.open("w", newline="")', id="text_write_with_pinned_newline"),
    pytest.param('p.open("a", newline="\\n")', id="text_append_with_pinned_newline"),
    pytest.param('open("x.json", "wt")', id="builtin_text_write"),
    pytest.param('p.open("x")', id="exclusive_text_create"),
    pytest.param("p.open(mode)", id="undecidable_mode_fails_closed"),
    pytest.param('io.open(p, "w")', id="forbidden_qualified_form"),
    pytest.param('p.write_text(data)', id="write_text"),
    pytest.param("p.write_bytes(data)", id="write_bytes"),
    pytest.param("json.dump(payload, stream)", id="json_dump_to_sink"),
    pytest.param('getattr(p, "open")("out", "w")', id="literal_getattr_open"),
    pytest.param("sink = p.open", id="open_escaping_as_a_value"),
]


@pytest.mark.parametrize("source", _MUST_BE_CAUGHT)
def test_gate_rejects_every_non_binary_write_form(source):
    assert offenders(ast.parse(source)) != [], source


def test_pinned_newline_text_write_is_rejected_here_although_35_accepts_it():
    """两份合同的分界线，单独钉一条。

    `p.open("w", newline="")` 在 `gate_analysis` 里判 `OK`（`#35` 的合同满足了）。
    本门禁必须仍然拒绝它——把裁决映射写成「非 OK 即失败」会让这条静默通过。
    """
    from gate_analysis import OpenCallVerdict, analyse_module, scan_module_open_usage

    tree = ast.parse('p.open("w", newline="")')
    verdicts = [f.verdict for f in scan_module_open_usage(tree, analyse_module(tree))]
    assert OpenCallVerdict.OK in verdicts, "前提：#35 的分析器认为这是合规的"
    assert offenders(tree) != [], "本门禁的判据更严，必须拒绝它"


# ---------------------------------------------------------------- 反控：必须放行

_MUST_BE_ALLOWED = [
    pytest.param('p.open("xb")', id="exclusive_binary_create"),
    pytest.param('p.open("rb")', id="binary_read"),
    pytest.param('p.open("r", encoding="utf-8")', id="text_read"),
    pytest.param("json.dumps(payload)", id="json_dumps_in_memory"),
    pytest.param('raw.decode("utf-8")', id="decode"),
    pytest.param("hashlib.sha256(raw).hexdigest()", id="hashing"),
    pytest.param("p.read_bytes()", id="read_bytes"),
    pytest.param("p.unlink()", id="unlink"),
    pytest.param("p.exists()", id="exists"),
]


@pytest.mark.parametrize("source", _MUST_BE_ALLOWED)
def test_gate_does_not_over_reach(source):
    assert offenders(ast.parse(source)) == [], source


def test_json_dumps_and_json_dump_are_one_letter_apart():
    """一个字母之差：`dumps` 纯内存必须放行，`dump` 写进 sink 必须拒。

    把禁令写成「名字含 dump」会把 `dumps` 一起杀掉，而 `calibration_artifact_json_bytes_v1`
    正是靠 `json.dumps` 工作的——那时真实生产代码会被自己的门禁拒掉。
    """
    assert offenders(ast.parse("json.dumps(payload)")) == []
    assert offenders(ast.parse("json.dump(payload, stream)")) != []


def test_the_positive_control_is_not_empty():
    assert len(_MUST_BE_CAUGHT) >= 10
    assert len(_MUST_BE_ALLOWED) >= 8
