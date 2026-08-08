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
from dataclasses import dataclass, field
from enum import Enum

#: 冻结 serializer 的名字。
SHARED_WRITER = "write_characterbench_pipeline_json_v1"

#: `SHARED_WRITER` 只允许来自这两处：相对导入用于包内模块，绝对导入用于
#: `legacy_rules.py`。
#:
#: 绝对导入最初是**被迫**的——`legacy_rules.py` 曾被 `spec_from_file_location` 按文件
#: 路径加载，没有包上下文，相对导入会直接 ImportError。`#6B-1` 消除了那条加载路径，
#: 该模块现在只经由正常包导入进入内存，绝对导入变成**保留的选择**而不是必需。
#: **取值与判定不变**：两种来源都合法，`legacy_rules.py` 也未改写导入形式。
ALLOWED_WRITER_ORIGINS = ("..artifact_io", "evaluation.characterbench.artifact_io")

#: 可以静态确认钉住 LF 的 newline 值。`None` 不在其中——它就是会做平台翻译的默认值。
ACCEPTED_NEWLINE_VALUES = ("", "\n")

#: 出现在 `X.open(...)` 的 `X` 位置时视为模块限定名，直接拒绝。**即使模块内没有
#: 对应的 import 语句**（可能来自 star import 或别处注入）也拒绝。
#:
#: 这只是兜底清单，不是判据主体——判据主体是 `ModuleGateContext.imported_names`，
#: 它收集本模块 import 绑定的**全部**本地名。只靠这份硬编码清单等于把冻结原则
#: 悄悄改成「只有来源属于预先登记的模块时才 fail-closed」。
_MODULE_LIKE_RECEIVERS = frozenset({
    "io", "codecs", "builtins", "os", "tempfile", "shutil", "gzip", "bz2", "lzma",
})

#: 无论 receiver 是什么都拒绝的低层写盘入口。
_FORBIDDEN_ATTRS = frozenset({"fdopen", "FileIO", "open_osfhandle"})

#: 动态导入入口。`x = __import__("io")` 与 `x = importlib.import_module("io")` 让
#: 一个模块对象绑定到普通局部名，之后 `x.open(...)` 在 AST 上与 `path.open(...)`
#: 完全同形。受控模块里动态导入仍是活的惯用法——`characterbench_pipeline.py` 的
#: `__import__("random").Random(seed)`——只是目前没落到 `open` 上。
#:
#: （`importlib.util.spec_from_file_location` 曾是第二个例子，已由 `#6B-1` 移除；
#: 移除前核对过上一个例子仍然存在，本条门禁的存在理由没有被抽空。）
_DYNAMIC_IMPORT_FUNCS = frozenset({"__import__", "import_module"})

#: 文本写模式的判据：含其中之一即可写。不能只认 "w"——改成 "a"（追加）或
#: "x"（独占创建）同样写文本，"r+" 也可写。
_WRITE_MODE_CHARS = frozenset("wax+")


class OpenCallVerdict(Enum):
    OK = "ok"                                   # 文本写且已静态钉住 LF
    NOT_TEXT_WRITE = "not_text_write"           # 二进制或只读，无需钉
    TEXT_WRITE_UNPINNED = "text_write_unpinned"  # 文本写但 newline 未钉或钉得不对
    UNDECIDABLE = "undecidable"                 # 静态判不了 → 失败关闭
    FORBIDDEN_FORM = "forbidden_form"           # 限定名 / 别名 / 低层入口


@dataclass
class ModuleGateContext:
    """模块级上下文。必须先收集，再逐个分类调用。

    最初没有这一层，于是 `import io as i` 后 `i.open(...)` 的 receiver 名 `i`
    不在硬编码表里，被当成绑定式 `path.open()`，第一个位置参数（文件名）被当成
    mode——判定结果因此取决于文件名里恰好有没有 `w/a/x/+`。

    加上这一层后仍留了一个缺口：只登记 `io/codecs/os/...` 这几个预先列举的模块。
    实测确认四条逃逸（见 `test_gate_binding_origin.py`），其中
    `from custom_io import open` 会被判成 **ok** 且不置位 `rebinds_builtin_open`,
    两层门禁一起静默。**「哪些模块提供 open」静态穷举不了**，所以现在收集的是
    import 绑定的全部本地名。
    """

    #: import 语句绑定的**所有**本地名（`import x as y` 的 y、`from p import m`
    #: 的 m 等）。静态分不出 `from pkg import x` 里的 x 是模块、类还是函数，因此
    #: 一律当成可疑 receiver：`x.open(...)` 拒绝。
    imported_names: set[str] = field(default_factory=set)
    #: 绑定到模块**对象**的本地名：`alias = io`、`m = __import__("io")`、
    #: `m = importlib.import_module("io")`。这些名字在 AST 上与路径变量无法区分，
    #: 必须靠绑定来源识别，且要做到不动点——马甲可以套两层（`a = io; b = a`）。
    module_object_aliases: set[str] = field(default_factory=set)
    #: 绑定到某个 `open` 实现的本地名，不论来自哪个模块。
    open_function_aliases: set[str] = field(default_factory=set)
    rebinds_builtin_open: bool = False
    shared_writer_origin_ok: bool = False
    shared_writer_shadowed: bool = False
    has_star_import: bool = False


def _bound_names(node: ast.AST):
    """产出该节点绑定的所有名字（不含 import）。

    覆盖形参、lambda 形参、赋值、带注解赋值、`with as`、`for` target、海象——
    前一版只看 `Assign` 与同名 `FunctionDef`，其余六种全漏。
    """
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = node.args
        for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs,
                    *( [a.vararg] if a.vararg else [] ),
                    *( [a.kwarg] if a.kwarg else [] )]:
            yield arg.arg
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            yield from _names_in_target(t)
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        yield from _names_in_target(node.target)
    elif isinstance(node, ast.NamedExpr):
        yield from _names_in_target(node.target)
    elif isinstance(node, (ast.For, ast.AsyncFor)):
        yield from _names_in_target(node.target)
    elif isinstance(node, (ast.With, ast.AsyncWith)):
        for item in node.items:
            if item.optional_vars is not None:
                yield from _names_in_target(item.optional_vars)


def _names_in_target(t: ast.expr):
    if isinstance(t, ast.Name):
        yield t.id
    elif isinstance(t, (ast.Tuple, ast.List)):
        for e in t.elts:
            yield from _names_in_target(e)


def _record_import_binding(ctx: ModuleGateContext, local: str, source: str) -> None:
    """登记一个 import 语句绑定的本地名。

    `source` 是被导入的原名：`from X import <source> as <local>`，或
    `import <source> as <local>`（此时 source 是点分模块路径）。

    **不看 X 是谁。** 之前要求来源属于九个预先登记的 I/O 模块，于是
    `from custom_io import open as w` 整个不进门禁——而任何模块都可以提供一个叫
    `open` 的东西，包装模块、项目内部工具、条件导入的 shim 都算。
    """
    if source == "open" or local == "open":
        ctx.open_function_aliases.add(local)
        if local == "open":
            # 内建名被 import 遮蔽后，裸 open(...) 已经不是内建 open
            ctx.rebinds_builtin_open = True
        return
    ctx.imported_names.add(local)


def analyse_module(tree: ast.Module) -> ModuleGateContext:
    """单遍收集模块级绑定事实。

    刻意不做作用域分析：受保护的只有三个固定模块，任何一处出现可疑绑定就该
    人工看一眼，不需要精确到"只在某个函数内遮蔽"。**宁可保守。**
    """
    ctx = ModuleGateContext()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                # `import a.b.c` 绑定顶层名 `a`；`import a.b.c as x` 绑定 `x`
                local = a.asname or a.name.split(".")[0]
                if (a.asname or a.name) == SHARED_WRITER:
                    ctx.shared_writer_shadowed = True
                    continue
                _record_import_binding(ctx, local, a.name)
        elif isinstance(node, ast.ImportFrom):
            module = ("." * node.level) + (node.module or "")
            for a in node.names:
                if a.name == "*":
                    # `from x import *` 可以静默引入 open 或共享 writer 的同名符号，
                    # 而 AST 里看不到具体名字。受保护模块里一律拒绝。
                    ctx.has_star_import = True
                    continue
                local = a.asname or a.name
                if local == SHARED_WRITER:
                    if a.name == SHARED_WRITER and module in ALLOWED_WRITER_ORIGINS:
                        ctx.shared_writer_origin_ok = True
                    else:
                        # 名字对但来源不对，或用 as 把别的东西改名成它
                        ctx.shared_writer_shadowed = True
                    continue
                _record_import_binding(ctx, local, a.name)
        else:
            for name in _bound_names(node):
                if name == SHARED_WRITER:
                    ctx.shared_writer_shadowed = True
                elif name == "open":
                    ctx.rebinds_builtin_open = True

    _collect_module_object_aliases(tree, ctx)
    return ctx


def _is_dynamic_import_call(node: ast.expr) -> bool:
    """`__import__(...)` / `importlib.import_module(...)`（含任意别名 receiver）。"""
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    if isinstance(f, ast.Name):
        return f.id in _DYNAMIC_IMPORT_FUNCS
    if isinstance(f, ast.Attribute):
        return f.attr in _DYNAMIC_IMPORT_FUNCS
    return False


def _collect_module_object_aliases(tree: ast.Module, ctx: ModuleGateContext) -> None:
    """第二遍：收集绑定到模块对象的本地名，**跑到不动点**。

    单遍不够，两个原因：

    1. `import` 语句与 `alias = io` 在 `ast.walk` 的产出顺序里没有保证的先后
       （同为顶层语句时按源码序，但赋值出现在函数体里会更晚），单遍会漏掉写在
       import 之前的赋值；
    2. 马甲可以套：`a = io` 之后 `b = a`，一轮只能推进一层。

    迭代次数以「本轮有没有新增」为准，不设固定轮数——固定轮数是个静默上限，
    源码多套一层马甲就会悄悄失效。
    """
    assigns: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if node.value is None:
                continue
            for t in targets:
                for name in _names_in_target(t):
                    assigns.append((name, node.value))

    changed = True
    while changed:
        changed = False
        for name, value in assigns:
            if name in ctx.module_object_aliases:
                continue
            hit = _is_dynamic_import_call(value) or (
                isinstance(value, ast.Name)
                and (value.id in ctx.imported_names
                     or value.id in ctx.module_object_aliases))
            if hit:
                ctx.module_object_aliases.add(name)
                changed = True


def _is_builtins_open(func: ast.expr) -> bool:
    return isinstance(func, ast.Name) and func.id == "open"


def _forbidden_form(func: ast.expr, ctx: "ModuleGateContext | None") -> bool:
    if isinstance(func, ast.Name):
        if ctx is None:
            return False
        # 函数别名：from <任意模块> import open as X  →  X(...)
        if func.id in ctx.open_function_aliases:
            return True
        # 内建名已被 import 或赋值重新绑定，裸 open(...) 绑定到什么已不可知。
        # 之前这里仍按内建 open 解析，于是 `from custom_io import open` 之后
        # `open(p, "w", newline="")` 被判成 ok——它长得就像合规的内建调用。
        if func.id == "open" and ctx.rebinds_builtin_open:
            return True
        return False
    if isinstance(func, ast.Attribute):
        if func.attr in _FORBIDDEN_ATTRS:
            return True
        if func.attr == "open":
            return _receiver_is_untrusted(func.value, ctx)
    return False


def _receiver_root(node: ast.expr) -> ast.Name | None:
    """剥掉属性访问、下标与 pathlib 的 `/` 拼接，取最左端的基名。

    取不到 `ast.Name` 就返回 `None`——**含调用是最重要的一种**：
    `__import__("io").open(...)`、`factory().open(...)` 的返回值类型静态不可知。
    """
    while True:
        if isinstance(node, ast.Name):
            return node
        if isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            node = node.left            # (out_dir / "x.json").open(...)
        else:
            return None


def _receiver_is_untrusted(value: ast.expr, ctx: "ModuleGateContext | None") -> bool:
    """`<X>.open(...)` 里的 X 是否**不能**静态确认为普通路径对象。

    **判据在这里翻了个方向**，这是 `#47` 的核心修正。旧实现是白名单式拒绝：
    只有 receiver 落在硬编码模块表或 import 名里才拒绝，其余一律当作
    `path.open(mode)` 放行——于是 `__import__("io").open(f, "w")` 这种 receiver
    是 `ast.Call` 的形式落进「绑定式」分支，`mode_index = 0` 把**第一个位置参数
    （文件名）当成 mode 去解析**：文件名含 `w/a/x/+` 就报警，不含就放行。
    同一段危险代码的判定取决于输出文件叫什么名字。

    现在改成：**取不到静态基名，或基名是已知模块对象，一律不可信。**
    `path` / `csv_path` / `self.out_dir` / `(out_dir / "x.json")` 这些普通路径写法
    的基名都是非模块的局部名，继续放行；受控模块里全部合法 open 调用都属于这类。

    代价是 `factory().open(...)` 也会被拒——这正是 `#47` 写明的 fail-closed 行为，
    不是误伤：返回值类型静态不可知时，门禁的正确反应是拒绝而不是猜。
    """
    root = _receiver_root(value)
    if root is None:
        return True
    if root.id in _MODULE_LIKE_RECEIVERS:
        return True
    if ctx and (root.id in ctx.imported_names or root.id in ctx.module_object_aliases):
        return True
    return False


def _static_str(node: ast.expr | None):
    """取字面量字符串；取不到返回 `None`（调用方按失败关闭处理）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def classify_open_call(node: ast.Call,
                       ctx: "ModuleGateContext | None" = None) -> OpenCallVerdict:
    """判定一个 `open` 类调用。

    模式的位置取决于被调用者：

        builtins.open(path, mode)   mode 是**第二个**位置参数
        path.open(mode)             mode 是**第一个**位置参数

    按「第一个字符串常量」取会在 `open("out.json", "w")` 上取到文件名——
    那正是实测确认过的漏洞。
    """
    func = node.func

    if _forbidden_form(func, ctx):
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


# --------------------------------------------------------------- 模块级扫描


@dataclass(frozen=True)
class OpenFinding:
    lineno: int
    verdict: OpenCallVerdict
    form: str


def _is_literal_getattr_open(node: ast.Call) -> bool:
    """`getattr(X, "open")` 与 `X.open` 语义相同，只是绕开了 `ast.Attribute`。

    属性名是**字面量**时静态完全可判定，没有理由放过。属性名为运行时变量
    （`getattr(obj, name)`）属于 `#47` 明确的非目标——那条路无法靠枚举结束，
    此处不做断言，也不假装能判。
    """
    f = node.func
    if not (isinstance(f, ast.Name) and f.id == "getattr" and len(node.args) >= 2):
        return False
    return _static_str(node.args[1]) == "open"


def scan_module_open_usage(tree: ast.Module,
                           ctx: "ModuleGateContext | None" = None) -> list[OpenFinding]:
    """整模块扫描：调用点 + **取值点**。

    ## 为什么必须有取值点这一层

    `classify_open_call()` 只能判「一个调用节点是不是合规的 open」。可是

        W = {"t": open};  W["t"]("out.json", "w")
        w = deco(io.open);  w("out.json", "w")

    的调用节点 `W["t"](...)` / `w(...)` 在静态上什么都不是——要判它得先知道容器
    里装了什么、装饰器返回了什么，那是解释执行，不是静态分析。

    **真正可判定的事实发生在更早一步**：`open` 或 `<X>.open` 作为**值**离开调用位
    的那一刻。那一步是纯语法的。拦它，就不需要追踪它之后去了哪里。

    因此规则是：非调用位出现 `open`（未被遮蔽的内建名）或 `<X>.open` 一律
    `FORBIDDEN_FORM`，不看它被存到哪、传给谁。

    赋值**目标**位（`open = my_writer`）不在此列——那由 `rebinds_builtin_open`
    单独处理，重复报会让失败信息指错地方。
    """
    findings: list[OpenFinding] = []
    call_func_ids = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            findings.append(OpenFinding(node.lineno, classify_open_call(node, ctx), "call"))
            if _is_literal_getattr_open(node):
                findings.append(OpenFinding(
                    node.lineno, OpenCallVerdict.FORBIDDEN_FORM, "getattr_literal_open"))
            continue

        if id(node) in call_func_ids or not isinstance(node, (ast.Name, ast.Attribute)):
            continue
        if not isinstance(getattr(node, "ctx", None), ast.Load):
            continue
        if isinstance(node, ast.Name) and node.id == "open":
            findings.append(OpenFinding(
                node.lineno, OpenCallVerdict.FORBIDDEN_FORM, "open_as_value"))
        elif isinstance(node, ast.Attribute) and node.attr == "open":
            findings.append(OpenFinding(
                node.lineno, OpenCallVerdict.FORBIDDEN_FORM, "attribute_open_as_value"))

    return findings
