"""`#35` 门禁的 open() 调用分析器（`#40` 评审后重写）。

## 为什么把分析逻辑单独拿出来测

原门禁把判定逻辑写在测试函数体内，无法针对「各种写法」逐个验证，结果三处漏洞
一直没被发现——而这条门禁被 PR 描述为「Ubuntu CI 里唯一有牙齿的检查」。

实测确认的三个漏洞：

    open("output.json", "w")      mode 取到 'output.json'  → 判为非写模式，漏
    path.open(mode="w")           mode 取到 ''             → 漏
    p.open("w", newline=None)     只检查关键字存在，不看值 → 放行

第三个最严重：`newline=None` 正是会做平台翻译的默认行为，`newline=os.linesep`
在 Windows 上就是 CRLF。两者都完全绕开 `#35` 要防的东西。

## 判定原则：静态不可判定一律失败关闭

模式或 newline 值取不到字面量时（变量、`*args`、`**kwargs`），判**失败**而不是
放行。放行等于给出一条明确的绕过路径；失败最多让人多写一行显式常量。
"""
from __future__ import annotations

import ast

import pytest

from gate_analysis import (
    OpenCallVerdict,
    classify_open_call,
)


def _call(src: str) -> ast.Call:
    return ast.parse(src).body[0].value


def verdict(src: str) -> OpenCallVerdict:
    return classify_open_call(_call(src))


# ---------------------------------------------------------------- 模式提取


@pytest.mark.parametrize("src", [
    'open("output.json", "w", encoding="utf-8")',
    'open("output.json", mode="w", encoding="utf-8")',
    'open(path_var, "w", encoding="utf-8")',
    'path.open("w", encoding="utf-8")',
    'path.open(mode="w", encoding="utf-8")',
    '(output_dir / "x.json").open("w", encoding="utf-8")',
])
def test_text_write_without_newline_is_rejected(src):
    """四种写法都必须被判为「文本写且未钉 newline」。

    前两条是实测漏掉的：`open()` 的第一个位置参数是路径不是模式，
    按「第一个字符串常量」取会取到文件名。
    """
    assert verdict(src) == OpenCallVerdict.TEXT_WRITE_UNPINNED, src


@pytest.mark.parametrize("mode", ["w", "a", "x", "r+", "w+", "a+"])
def test_all_text_write_modes_are_caught(mode):
    """不能只认 'w'。改成追加或独占创建就能绕过，`r+` 同样可写。"""
    assert verdict(f'path.open("{mode}", encoding="utf-8")') == OpenCallVerdict.TEXT_WRITE_UNPINNED


@pytest.mark.parametrize("mode", ["rb", "wb", "ab", "xb", "rb+", "wb+"])
def test_binary_modes_need_no_newline(mode):
    """二进制模式本来就不做换行翻译，不需要钉 newline。"""
    assert verdict(f'path.open("{mode}")') == OpenCallVerdict.NOT_TEXT_WRITE


@pytest.mark.parametrize("src", ['path.open("r")', 'path.open()', 'open(p)', 'open(p, "r")'])
def test_read_modes_are_not_write(src):
    """没传 mode 时默认 'r'，可放行。"""
    assert verdict(src) == OpenCallVerdict.NOT_TEXT_WRITE


# ------------------------------------------------------- newline 的值，不只是键


def test_newline_empty_string_is_accepted():
    assert verdict('path.open("w", encoding="utf-8", newline="")') == OpenCallVerdict.OK


def test_newline_explicit_lf_is_accepted():
    assert verdict(r'path.open("w", encoding="utf-8", newline="\n")') == OpenCallVerdict.OK


@pytest.mark.parametrize("value", ["None", "os.linesep", "some_var", '"\\r\\n"'])
def test_newline_values_that_do_not_pin_lf_are_rejected(value):
    """只检查 `newline=` 存在是不够的。

    `newline=None` 就是会做平台翻译的默认值；`os.linesep` 在 Windows 上是
    CRLF。两者都完全绕开 #35。取不到字面量的变量同样失败关闭。
    """
    assert verdict(f'path.open("w", encoding="utf-8", newline={value})') != OpenCallVerdict.OK


# -------------------------------------------------- 静态不可判定：失败关闭


@pytest.mark.parametrize("src", [
    'path.open(mode_var, encoding="utf-8")',
    'open(p, *args)',
    'open(p, **kwargs)',
    'path.open(mode=mode_var)',
])
def test_non_static_mode_fails_closed(src):
    """模式无法静态求值时判失败，不放行——放行等于留一条明确绕过路径。"""
    assert verdict(src) == OpenCallVerdict.UNDECIDABLE, src


def test_mode_given_both_positionally_and_by_keyword_is_ambiguous():
    """同时出现位置 mode 与关键字 mode 应判歧义失败，而不是让关键字『优先』。

    这在运行时本来就是 TypeError，但门禁不该假装看得懂它。
    """
    assert verdict('path.open("w", mode="r")') == OpenCallVerdict.UNDECIDABLE


# ------------------------------------------- 限定名 / 别名形式一律拒绝


@pytest.mark.parametrize("src", [
    'io.open(path, "w")',
    'codecs.open(path, "w")',
    'builtins.open(path, "w")',
    'os.fdopen(fd, "w")',
])
def test_qualified_open_forms_are_rejected_outright(src):
    """受保护的三个模块里不接受限定名 / 别名形式的 open。

    穷举所有 I/O API 做不到完备，所以改成语法白名单：只允许未被遮蔽的
    `open(...)` 与绑定式 `path.open(...)`，其余直接拒绝。这样新增一种
    绕过写法时门禁是「拒绝」而不是「看不见」。
    """
    assert verdict(src) == OpenCallVerdict.FORBIDDEN_FORM, src
