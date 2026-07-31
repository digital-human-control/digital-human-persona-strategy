"""`#35` 门禁的静态分析原语。测试专用，不是生产代码。

放在 `tests/` 下而不是 `evaluation/` 下：它只被门禁测试调用，生产路径不依赖它。
（`tests/` 没有 `__init__.py`，pytest 的 prepend 导入模式会把测试文件所在目录
放进 `sys.path`，所以同目录测试可以直接 `from gate_analysis import ...`。）

## 判定原则：静态不可判定一律失败关闭

模式或 `newline` 取不到字面量时判失败，不放行。放行等于留一条明确的绕过路径；
失败最多让人多写一行显式常量。

## 为什么不穷举 I/O API

`os.open` / `io.FileIO` / `tempfile` + `os.replace` / `shutil` 都能写盘，穷举做不到
完备（何况 `shutil` 目前在 `run_layer1.py` 里合法用于清目录）。所以改成**语法
白名单**：受保护模块里只接受未被遮蔽的 `open(...)` 与绑定式 `path.open(...)`，
其余限定名 / 别名形式一律 `FORBIDDEN_FORM`。这样新增一种绕过写法时，门禁的
反应是「拒绝」而不是「看不见」。
"""
from __future__ import annotations

import ast
from enum import Enum

#: 可以静态确认钉住 LF 的 newline 值。`None` 不在其中——它就是会做平台翻译的默认值。
ACCEPTED_NEWLINE_VALUES = ("", "\n")

#: 出现在 `X.open(...)` 的 `X` 位置时视为模块限定名，直接拒绝。
_MODULE_LIKE_RECEIVERS = frozenset({
    "io", "codecs", "builtins", "os", "tempfile", "shutil", "gzip", "bz2", "lzma",
})

#: 无论 receiver 是什么都拒绝的低层写盘入口。
_FORBIDDEN_ATTRS = frozenset({"fdopen", "FileIO", "open_osfhandle"})

#: 文本写模式的判据：含其中之一即可写。不能只认 "w"——改成 "a"（追加）或
#: "x"（独占创建）同样写文本，"r+" 也可写。
_WRITE_MODE_CHARS = frozenset("wax+")


class OpenCallVerdict(Enum):
    OK = "ok"                                   # 文本写且已静态钉住 LF
    NOT_TEXT_WRITE = "not_text_write"           # 二进制或只读，无需钉
    TEXT_WRITE_UNPINNED = "text_write_unpinned"  # 文本写但 newline 未钉或钉得不对
    UNDECIDABLE = "undecidable"                 # 静态判不了 → 失败关闭
    FORBIDDEN_FORM = "forbidden_form"           # 限定名 / 别名 / 低层入口


def _is_builtins_open(func: ast.expr) -> bool:
    return isinstance(func, ast.Name) and func.id == "open"


def _forbidden_form(func: ast.expr) -> bool:
    if isinstance(func, ast.Attribute):
        if func.attr in _FORBIDDEN_ATTRS:
            return True
        if func.attr == "open" and isinstance(func.value, ast.Name):
            return func.value.id in _MODULE_LIKE_RECEIVERS
    return False


def _static_str(node: ast.expr | None):
    """取字面量字符串；取不到返回 `None`（调用方按失败关闭处理）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def classify_open_call(node: ast.Call) -> OpenCallVerdict:
    """判定一个 `open` 类调用。

    模式的位置取决于被调用者：

        builtins.open(path, mode)   mode 是**第二个**位置参数
        path.open(mode)             mode 是**第一个**位置参数

    按「第一个字符串常量」取会在 `open("out.json", "w")` 上取到文件名——
    那正是实测确认过的漏洞。
    """
    func = node.func

    if _forbidden_form(func):
        return OpenCallVerdict.FORBIDDEN_FORM

    is_builtin = _is_builtins_open(func)
    is_bound = isinstance(func, ast.Attribute) and func.attr == "open"
    if not (is_builtin or is_bound):
        return OpenCallVerdict.NOT_TEXT_WRITE  # 不是 open 调用，不归本门禁管

    # *args / **kwargs 让位置与关键字都不可靠
    if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
        return OpenCallVerdict.UNDECIDABLE

    mode_index = 1 if is_builtin else 0
    positional = node.args[mode_index] if len(node.args) > mode_index else None
    keyword = next((k.value for k in node.keywords if k.arg == "mode"), None)

    # 同时给了位置和关键字 mode：运行时本来就是 TypeError，门禁不该假装看得懂
    if positional is not None and keyword is not None:
        return OpenCallVerdict.UNDECIDABLE

    raw = positional if positional is not None else keyword
    if raw is None:
        return OpenCallVerdict.NOT_TEXT_WRITE  # 未传 mode，默认 "r"

    mode = _static_str(raw)
    if mode is None:
        return OpenCallVerdict.UNDECIDABLE  # 变量模式 → 失败关闭

    if "b" in mode:
        return OpenCallVerdict.NOT_TEXT_WRITE
    if not (_WRITE_MODE_CHARS & set(mode)):
        return OpenCallVerdict.NOT_TEXT_WRITE

    newline_kw = next((k for k in node.keywords if k.arg == "newline"), None)
    if newline_kw is None:
        return OpenCallVerdict.TEXT_WRITE_UNPINNED

    # 只检查关键字存在是不够的：newline=None 是平台翻译的默认值，
    # newline=os.linesep 在 Windows 上就是 CRLF。必须看值。
    value = _static_str(newline_kw.value)
    if value in ACCEPTED_NEWLINE_VALUES:
        return OpenCallVerdict.OK
    return OpenCallVerdict.TEXT_WRITE_UNPINNED
