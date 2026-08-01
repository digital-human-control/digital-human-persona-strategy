"""别名与绑定来源门禁（`#40` 第二轮评审后补）。

## 四条已实测确认的逃逸

前一版只做「按调用节点分类」，没有模块级上下文，导致：

    from io import open as io_open        函数别名：名字不是 open，整个不进门禁
    import io as i; i.open("x","w")       模块别名：receiver 名 'i' 不在硬编码表里

第二条更糟——分类器把第一个位置参数当成 `Path.open()` 的 mode，于是：

    i.open("out.json",   "w")  →  not_text_write        文件名不含 w/a/x/+
    i.open("draft.json", "w")  →  text_write_unpinned   文件名含 'a'
    i.open("export.json","w")  →  text_write_unpinned   文件名含 'x'

**同一种绕过写法，结论取决于文件名里恰好有没有那几个字母。** 这与「静态不可
判定一律 fail-closed」的冻结原则直接冲突。

另外两条关于共享 writer：

    from other_module import write_characterbench_pipeline_json_v1
    def run(..., write_characterbench_pipeline_json_v1=None)

调用节点都在，名字也对，但绑定到的根本不是冻结 serializer。**行为 spy 也发现
不了**——它 `monkeypatch.setattr(sut, NAME, spy)`，无论生产代码原来绑定到哪个
实现，测试时都会被替换成正确的那个。

## 修法：模块级上下文 + 绑定来源白名单

不做通用 Python 名称解析器，只针对三个受保护模块冻结：`_SHARED_WRITER` 必须
来自指定 import；任何把它用作别的 import alias / 形参 / 赋值目标的写法一律拒绝。
"""
from __future__ import annotations

import ast

import pytest

from gate_analysis import (
    OpenCallVerdict,
    ModuleGateContext,
    analyse_module,
    classify_open_call,
)

SHARED = "write_characterbench_pipeline_json_v1"


def ctx(src: str) -> ModuleGateContext:
    return analyse_module(ast.parse(src))


def first_call(src: str, c: ModuleGateContext) -> OpenCallVerdict:
    call = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call))
    return classify_open_call(call, c)


# ------------------------------------------------------------- open 的别名


@pytest.mark.parametrize("src", [
    'from io import open as io_open\nio_open(p, "w")',
    'from builtins import open as file_open\nfile_open(p, "w")',
    'from codecs import open as copen\ncopen(p, "w")',
])
def test_function_alias_of_open_is_rejected(src):
    """`from io import open as X` 之后 `X(...)` 名字不是 open，前一版整个漏掉。"""
    assert first_call(src, ctx(src)) == OpenCallVerdict.FORBIDDEN_FORM, src


@pytest.mark.parametrize("filename", ["out.json", "draft.json", "export.json"])
def test_module_alias_of_io_is_rejected_regardless_of_filename(filename):
    """`import io as i` 之后 `i.open(...)` 必须一律拒绝。

    参数化三个文件名是刻意的：前一版对这三个给出**两种不同结论**，因为它把
    文件名当成了 mode。修复后三者必须一致。
    """
    src = f'import io as i\ni.open("{filename}", "w")'
    assert first_call(src, ctx(src)) == OpenCallVerdict.FORBIDDEN_FORM, filename


def test_rebinding_builtin_open_is_rejected():
    """受保护模块里不得把内建名 `open` 重新绑定。"""
    src = 'open = my_writer\nopen(p, "w")'
    assert ctx(src).rebinds_builtin_open


# --------------------------------------------------- 共享 writer 的绑定来源


@pytest.mark.parametrize("src,ok", [
    (f"from ..artifact_io import {SHARED}", True),
    (f"from evaluation.characterbench.artifact_io import {SHARED}", True),
    (f"from other_module import {SHARED}", False),
    (f"from ..something_else import {SHARED}", False),
    (f"from evil import thing as {SHARED}", False),
])
def test_shared_writer_must_come_from_the_frozen_module(src, ok):
    """名字对不等于来源对。

    `from other_module import write_characterbench_pipeline_json_v1` 之后调用
    节点照样存在，前一版会通过——而它绑定到的根本不是冻结 serializer。
    """
    assert ctx(src).shared_writer_origin_ok is ok, src


@pytest.mark.parametrize("src", [
    f"def run(p, v, {SHARED}=None): pass",
    f"def run(p, v, *, {SHARED}): pass",
    f"lambda {SHARED}: None",
    f"{SHARED} = something",
    f"{SHARED}: object = something",
    f"with ctx() as {SHARED}: pass",
    f"for {SHARED} in xs: pass",
    f"if ({SHARED} := f()): pass",
])
def test_shared_writer_name_must_not_be_shadowed_anywhere(src):
    """七种遮蔽写法都要抓。

    前一版只看 `ast.Assign` 与同名 `FunctionDef`，形参、lambda、`with as`、
    `for` target、海象、带注解赋值全部漏掉——而任何一种都会让调用点绑定到
    别的东西。
    """
    assert ctx(src).shared_writer_shadowed, src


def test_clean_module_is_not_flagged():
    """正常写法不得误报，否则门禁一开就红，等于没有。"""
    src = (f"from ..artifact_io import {SHARED}\n"
           f"def f(p, v):\n    {SHARED}(p, v)\n")
    c = ctx(src)
    assert c.shared_writer_origin_ok
    assert not c.shared_writer_shadowed
    assert not c.rebinds_builtin_open


def test_bound_path_open_still_works_with_context():
    """加了上下文之后，正常的 `path.open("w", newline="")` 仍要被正确放行。"""
    src = 'path.open("w", encoding="utf-8", newline="")'
    assert first_call(src, ctx(src)) == OpenCallVerdict.OK


def test_star_import_is_flagged():
    """`from x import *` 可以静默引入 `open` 或共享 writer 的同名符号，
    而 AST 里看不到具体名字——静态判不了就必须拒绝。"""
    assert ctx("from somewhere import *").has_star_import


def test_normal_imports_are_not_flagged_as_star():
    assert not ctx(f"from ..artifact_io import {SHARED}").has_star_import


# ------------------------------------------------- 来源未登记的模块（第三轮）
#
# 第二轮只把 `_IO_MODULES` 这几个预先登记的模块当危险来源，于是冻结原则
# 「静态无法确认调用来源时 fail-closed」实际被实现成了「只有来源属于预先
# 登记的几个 I/O 模块时才 fail-closed」。四条实测确认的逃逸：
#
#     from custom_io import open as custom_open        →  not_text_write
#     import custom_io as cio; cio.open("out.json","w") →  not_text_write
#     from custom_io import open                        →  **ok**
#     from pkg import custom_io; custom_io.open(...)    →  not_text_write
#
# 第三条最坏：`classify_open_call` 直接放行，且 `rebinds_builtin_open` 没置位，
# 模块级那条断言同样抓不到——两层门禁一起静默。


@pytest.mark.parametrize("src", [
    'from custom_io import open as custom_open\ncustom_open("out.json", "w")',
    'from mypkg.helpers import open as h_open\nh_open("out.json", "w")',
    'from .local_io import open as l_open\nl_open("out.json", "w")',
])
def test_open_alias_from_unregistered_module_is_rejected(src):
    """`from <任意模块> import open as X` 一律拒绝，不看模块是谁。

    前一版要求 `node.module in _IO_MODULES`，于是只要包装模块不在那九个名字
    里就整个不进门禁。而「哪些模块提供 open」根本无法静态穷举。
    """
    assert first_call(src, ctx(src)) == OpenCallVerdict.FORBIDDEN_FORM, src


@pytest.mark.parametrize("filename", ["out.json", "draft.json", "export.json"])
def test_unregistered_module_alias_is_rejected_regardless_of_filename(filename):
    """`import custom_io as cio` 之后 `cio.open(...)` 必须一律拒绝。

    与 `test_module_alias_of_io_is_rejected_regardless_of_filename` 同构：三个
    文件名在前一版得到**两种不同结论**（out.json → not_text_write，另两个 →
    text_write_unpinned），因为 receiver 不在登记表里就被当成绑定式
    `path.open()`，第一个位置参数（文件名）被当成 mode。
    """
    src = f'import custom_io as cio\ncio.open("{filename}", "w")'
    assert first_call(src, ctx(src)) == OpenCallVerdict.FORBIDDEN_FORM, filename


def test_unregistered_module_from_import_is_rejected():
    """`from pkg import custom_io` 拿到的也是模块，走 `ImportFrom` 分支。

    只覆盖 `ast.Import` 不够——包内子模块通常就是这样导入的，而静态分不出
    `from pkg import x` 里的 x 是模块、类还是函数。
    """
    src = 'from pkg import custom_io\ncustom_io.open("out.json", "w")'
    assert first_call(src, ctx(src)) == OpenCallVerdict.FORBIDDEN_FORM


@pytest.mark.parametrize("src", [
    'from custom_io import open\nopen("out.json", "w", newline="")',
    'from mypkg.io_shim import open\nopen("out.json", "w", newline="\\n")',
])
def test_import_binding_the_name_open_is_rejected(src):
    """`from <任意模块> import open` 直接遮蔽内建名。

    **这是四条里最坏的一条**：前一版返回 `ok`（因为它长得就像钉好了 newline 的
    合规内建 open），同时 `rebinds_builtin_open` 没有置位，模块级断言也放行。
    两层门禁同时静默。
    """
    c = ctx(src)
    assert c.rebinds_builtin_open, "import 绑定了本地名 open，必须置位"
    assert first_call(src, c) == OpenCallVerdict.FORBIDDEN_FORM, src


def test_assignment_rebound_open_call_is_rejected():
    """赋值遮蔽 `open` 之后的裸调用也要拒绝。

    前一版只置位 `rebinds_builtin_open`（模块级断言能抓），但
    `classify_open_call` 仍按内建 open 解析这个调用，给出 text_write_unpinned。
    绑定已经不可知，判定就不该假装看得懂。
    """
    src = 'open = my_writer\nopen("out.json", "w")'
    c = ctx(src)
    assert c.rebinds_builtin_open
    assert first_call(src, c) == OpenCallVerdict.FORBIDDEN_FORM


def test_stdlib_imports_do_not_break_bound_path_open():
    """扩大到「所有导入名」之后，正常写法不得误报。

    三个受保护模块里全部 open 调用点的 receiver 都是 `path`（函数形参）与
    `csv_path`（局部变量），不是导入名。这条把该事实钉住：模块顶部有一堆
    stdlib 导入时，局部变量上的 `.open("w", newline="")` 仍要放行。
    """
    src = ('import csv\nimport json\nfrom pathlib import Path\n'
           'csv_path.open("w", encoding="utf-8", newline="")')
    assert first_call(src, ctx(src)) == OpenCallVerdict.OK
