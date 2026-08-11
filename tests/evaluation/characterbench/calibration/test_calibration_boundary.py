# PR2 的无写盘边界门禁。全包唯一一处，覆盖 calibration/ **根目录**的每个模块。
#
# 目录结构是合同，不是巧合：
#   calibration/*.py     纯内存 core，全部强制进入本门禁；
#   calibration/io/      持久化适配层（PR3 的批次序列化与 manifest 生成、PR4 的
#                        decision 摄入），本门禁**刻意不递归**扫描它。
#
# 下面的 glob 不递归，所以 io/ 子包天然落在门禁之外，而根目录新增的任何模块都会
# 自动落进来。这不是"顺手利用 glob 的偶然行为"——它就是边界本身，因此写成显式
# 命名（_CORE_*）和这段注释，而不是留给后人自己去发现 glob 非递归。io/ 也是
# 唯一获准利用这条边界的 Python 子包；其他子包会把代码一起藏到非递归 glob 外。
#
# 为什么要有共享的一份而不是各模块各写一份：门禁的价值来自"没有例外"，散在各
# 测试文件里的同名检查会各自漂移，而漏掉的那个模块正好就是能写盘的那个。
#
# 与之配套的是依赖方向门禁（见文件末尾）：
#   calibration.io → calibration core    允许
#   calibration core → calibration.io    禁止
# 只靠 glob 非递归**挡不住**反向依赖——core 里写 `from .io.serialize_batches
# import write_batches` 时，写盘代码不在被扫描的文件里，AST 黑名单完全无感。
#
# 两层同时跑，缺一不可（项目 lead 的原话："AST 黑名单负责抓常见写盘，接口检查
# 负责防止换一种写法绕过"）：
#   第一层 AST 黑名单——抓源码里写出来的写盘调用与动态派发；
#   第二层接口检查——抓"自己不写盘，但接一个调用方给的 sink/路径进来"这种把写盘
#     责任外包给 PR3 的写法，AST 层对它完全无感。
#
# 五条实测过的绕过方式决定了下面的写法，改动前先读：
#   1) 只按名单列 write_text/write_bytes 会被 sink.writerecords() 绕过——所以用
#      前缀规则 name.startswith("write")，不是枚举。
#   2) getattr(obj, "write_" + "text")(...) 的 node.func 是 ast.Call，按名字解析
#      得到 None；__import__("pathlib") 也不是 ast.Import 节点，pathlib 永远不会
#      进 import 根集合。所以"解析不出静态名字"本身必须直接判失败。
#   3) json.dump(records, sink)：json 不在根黑名单、dump 不在调用黑名单、参数名
#      sink 不含任何路径词根，三层全过。所以序列化模块也要进根黑名单，dump 也要
#      进调用黑名单。
#   4) storage/writer.py 把 open + json.dump 藏进另一个子包，再让根目录 bridge.py
#      调它，三层门禁会因为 glob 非递归而全绿。所以非递归不能只靠目录默契，必须
#      另有一条门禁断言 io/ 是唯一含 Python 文件的子包。
#   5) from .. import calibration 先把自身包绑定成本地名，再沿
#      calibration.io.persist(records) 触达 I/O。依赖门禁只看到 calibration、
#      调用黑名单只看到 persist、接口没有路径参数，目录门禁又确认它是根模块，四层
#      全过。所以既禁 core 绑定自身包，也从 ast.Attribute 重建完整属性链。
#
# 本文件所有源码级判断一律走 ast.walk。这条分支上已经栽过两次：`"foo(" in source`
# 会被**注释**满足，也会被模块里**另一处无关调用**满足。子串检查在这里不是"够用
# 就行"，是已知会返回假绿。

import ast
import dataclasses
import importlib
import inspect
import re
from collections.abc import Iterable
from importlib.util import resolve_name
from pathlib import Path

import pytest

import evaluation.characterbench.calibration as calibration_package

_PACKAGE_NAME = "evaluation.characterbench.calibration"
_PACKAGE_SEGMENTS = tuple(_PACKAGE_NAME.split("."))

# 非递归：只取 calibration/ 根目录的直接 .py 文件。io/ 子包不在其中，这是合同。
_CORE_DIR = Path(calibration_package.__file__).parent
_CORE_MODULE_PATHS = sorted(_CORE_DIR.glob("*.py"))
_CORE_MODULE_IDS = [path.name for path in _CORE_MODULE_PATHS]

# I/O 子包的名字。注意它与标准库的 io **同名但无关**：core 里 `import io` 拿到的
# 是标准库，由 _FORBIDDEN_IMPORT_ROOTS 负责拦截；下面的依赖方向门禁拦的是
# calibration 自己的 io 子包。两条规则各管一头，不要合并。
_IO_SUBPACKAGE = "io"
_IO_ABSOLUTE_PREFIX = f"{_PACKAGE_NAME}.{_IO_SUBPACKAGE}"

# 非递归 glob 只对这一层有意开口。任何新增的 Python 子包都必须先进入这份显式
# 合同，否则它会像 io/ 一样绕开 core 的全部源码与接口门禁。
_ALLOWED_PYTHON_SUBPACKAGES = frozenset({"io"})

_KNOWN_MODULES = frozenset({
    "__init__.py", "schema.py", "validation.py", "sampling.py",
    "build_calibration_set.py", "candidate_identity.py",
})

# 精确名单只放"名字本身不带 write 前缀"的写盘/落盘入口；write 家族整体交给下面的
# 前缀规则，把它拆成枚举正是上一版门禁被绕过的原因。
# dump 同时覆盖 json.dump 与 pickle.dump；DictWriter 是 csv 里唯一不以 write 开头
# 的写入器（csv.writer 已被前缀规则拿下）。
_BANNED_CALL_NAMES = frozenset({
    "open", "fdopen", "touch", "mkdir", "makedirs",
    "mkstemp", "mkdtemp", "NamedTemporaryFile", "TemporaryFile",
    "dump", "DictWriter",
})

# 动态派发一律禁止。理由不是"动态派发不好"，是它让上面那层静态名单失效：
# getattr(obj, "write_" + "text") 之后，源码里再也没有 write_text 这个词。
# 注意 importlib.import_module(...) 解析出来的名字是 import_module 而不是
# importlib——只禁 importlib 这一个词抓不到它，两个都要在。
_BANNED_DYNAMIC_NAMES = frozenset({
    "getattr", "setattr", "delattr", "__import__",
    "importlib", "import_module", "eval", "exec", "compile",
})

# 文件系统 + 序列化落盘 + 动态导入，三类根模块。PR2 五个模块当前只 import
# __future__/dataclasses/enum/typing/itertools/persona_schema/evaluation 与包内
# 相对模块，与下面任何一项都不相交。
_FORBIDDEN_IMPORT_ROOTS = frozenset({
    "pathlib", "os", "shutil", "tempfile", "io", "importlib",
    "json", "csv", "pickle", "marshal", "shelve", "sqlite3",
    "gzip", "bz2", "lzma", "zipfile", "tarfile", "subprocess", "socket",
})

# 按**标识符**匹配而不是子串匹配：子串写法会让 RuleOutput 这类名字随时可能撞上
# "IO"，而这条分支上的两个假绿缺陷正是子串检查造成的。
_FORBIDDEN_ANNOTATION_TOKENS = frozenset({
    "Path", "PurePath", "PosixPath", "WindowsPath", "PathLike",
    "IO", "TextIO", "BinaryIO", "IOBase", "TextIOBase", "TextIOWrapper",
    "BufferedWriter", "BufferedRandom", "BufferedIOBase", "FileIO",
    "StringIO", "BytesIO", "SupportsWrite", "Traversable",
    "pathlib", "os", "io", "tempfile", "shutil",
})

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# lead 给的词根表。它**不能**原样铺到全模块：schema.py 的 rule_output 与
# matches_rule_output 都含 "out"，两者都是冻结 schema 的语义字段，与输出路径毫无
# 关系。所以主判据是下面的标注类型黑名单（类型骗不了人），词根表只作为补充，并
# 带一份逐条写死的豁免名单——豁免必须是具体到某个字段的字符串，不能是通配，否则
# 将来真加了一个 output_path 字段会被同一条豁免一起放过。
_FORBIDDEN_PARAM_TOKENS = ("path", "dir", "file", "out", "dest")
_PARAM_TOKEN_ALLOWLIST = frozenset({
    "schema.CalibrationRecord.rule_output",
    "schema.HumanAnnotation.matches_rule_output",
})


def _called_name(node: ast.Call):
    # 解析不出静态名字时返回 None，调用方必须把 None 当作"间接派发"直接判失败，
    # 不能当作"没查到，放过"——后者正是 getattr(...)(...) 的绕过路径。
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _parse(module_path: Path) -> ast.AST:
    return ast.parse(module_path.read_text(encoding="utf-8"))


def _subpackage_roots(root: Path, py_files: Iterable[Path]) -> set[str]:
    """从 Python 文件路径中提取 root 下的一级子包名，根目录文件不计入。"""
    roots = set()
    for py_file in py_files:
        relative_parts = py_file.relative_to(root).parts
        if len(relative_parts) > 1:
            roots.add(relative_parts[0])
    return roots


# ---- 第一层：AST 黑名单 -------------------------------------------------------


@pytest.mark.parametrize("module_path", _CORE_MODULE_PATHS, ids=_CORE_MODULE_IDS)
def test_module_makes_no_write_or_dynamic_dispatch_call(module_path):
    offenders = []
    for node in ast.walk(_parse(module_path)):
        if not isinstance(node, ast.Call):
            continue
        name = _called_name(node)
        if name is None:
            offenders.append((node.lineno, "间接派发：调用目标既不是 Name 也不是 Attribute"))
        elif name.startswith("write"):
            offenders.append((node.lineno, f"write* 前缀调用: {name}"))
        elif name in _BANNED_CALL_NAMES:
            offenders.append((node.lineno, f"写盘/落盘调用: {name}"))
        elif name in _BANNED_DYNAMIC_NAMES:
            offenders.append((node.lineno, f"动态派发调用: {name}"))
    assert offenders == [], f"{module_path.name} 违反无写盘边界: {offenders}"


@pytest.mark.parametrize("module_path", _CORE_MODULE_PATHS, ids=_CORE_MODULE_IDS)
def test_module_imports_no_filesystem_or_serialisation_root(module_path):
    roots = set()
    for node in ast.walk(_parse(module_path)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            # level > 0 是包内相对导入，node.module 是同包模块名而不是顶层根，
            # 拿它去比根黑名单没有意义（也永远不会命中）。
            roots.add(node.module.split(".")[0])
    assert not (roots & _FORBIDDEN_IMPORT_ROOTS), (
        f"{module_path.name} 导入了文件系统/序列化根模块: "
        f"{sorted(roots & _FORBIDDEN_IMPORT_ROOTS)}"
    )


# ---- 第二层：接口检查 ---------------------------------------------------------


def _import_module_for(module_path: Path):
    if module_path.name == "__init__.py":
        return importlib.import_module(_PACKAGE_NAME)
    return importlib.import_module(f"{_PACKAGE_NAME}.{module_path.stem}")


def _own_functions(module):
    # 公开与私有一起收。私有 helper 同样是可达的写盘入口——PR3 直接 import 这个
    # 模块，_write_batch(path) 这种下划线开头的函数拦不住任何人。
    found = []
    for name, obj in vars(module).items():
        if inspect.isfunction(obj) and obj.__module__ == module.__name__:
            found.append((name, obj))
            continue
        if not (inspect.isclass(obj) and getattr(obj, "__module__", None) == module.__name__):
            continue
        for attribute, member in vars(obj).items():
            target = member
            if isinstance(member, (classmethod, staticmethod)):
                target = member.__func__
            elif isinstance(member, property):
                target = member.fget
            if not inspect.isfunction(target):
                continue
            # dataclass 生成的 __init__/__eq__ 等一律跳过：它们的参数就是字段
            # 本身，字段在下面按 dataclasses.fields() 单独枚举，重复检查只会让
            # 失败信息出现两次。__post_init__ 是作者手写的，必须留下。
            if attribute.startswith("__") and attribute != "__post_init__":
                continue
            # 只看在本模块里定义的实现。Enum 会把 enum 模块的
            # _generate_next_value_ 放进类命名空间，那不是本模块的接口。
            if getattr(target, "__module__", None) != module.__name__:
                continue
            found.append((f"{name}.{attribute}", target))
    return found


def _interface_slots(module_path: Path):
    """(定位串, 名字, 标注) —— 模块对外暴露的每一个"可以塞进去一个值"的位置。"""
    module = _import_module_for(module_path)
    stem = module_path.stem
    slots = []
    for qualname, function in _own_functions(module):
        for parameter_name, parameter in inspect.signature(function).parameters.items():
            if parameter_name in ("self", "cls"):
                continue
            slots.append(
                (f"{stem}.{qualname}.{parameter_name}", parameter_name, parameter.annotation)
            )
    for obj in vars(module).values():
        if not (inspect.isclass(obj) and getattr(obj, "__module__", None) == module.__name__):
            continue
        if not dataclasses.is_dataclass(obj):
            continue
        for field in dataclasses.fields(obj):
            slots.append((f"{stem}.{obj.__name__}.{field.name}", field.name, field.type))
    return slots


@pytest.mark.parametrize("module_path", _CORE_MODULE_PATHS, ids=_CORE_MODULE_IDS)
def test_module_interface_accepts_no_output_sink(module_path):
    problems = []
    for key, name, annotation in _interface_slots(module_path):
        if annotation is inspect.Parameter.empty:
            # 强制标注不是风格要求，是让下面那条类型黑名单有东西可查：一个没有
            # 标注的 sink 参数对类型黑名单完全隐形，而 PR3 只要传
            # open("batch1.json", "w") 进来就完成了写盘。
            problems.append(f"{key}: 没有类型标注，类型黑名单对它形同虚设")
            continue
        banned = sorted(set(_IDENTIFIER.findall(str(annotation))) & _FORBIDDEN_ANNOTATION_TOKENS)
        if banned:
            problems.append(f"{key}: 标注里含文件系统类型 {banned}")
        if key in _PARAM_TOKEN_ALLOWLIST:
            continue
        hits = [token for token in _FORBIDDEN_PARAM_TOKENS if token in name.lower()]
        if hits:
            problems.append(f"{key}: 名字含输出路径词根 {hits}")
    assert problems == [], f"{module_path.name} 的接口能接收输出目标: {problems}"


# ---- 门禁自身的非空守卫 -------------------------------------------------------


def test_boundary_gate_covers_every_module_and_is_not_vacuous():
    # 上面三条全部是 parametrize + "违规清单必须为空"的形态，glob 指错目录时它们
    # 会集体变成 0 个用例或空清单，全绿而什么都没查。这条守的就是门禁自己。
    assert _CORE_DIR.parts[-3:] == ("evaluation", "characterbench", "calibration")
    assert _KNOWN_MODULES <= set(_CORE_MODULE_IDS)

    call_nodes = sum(
        1 for path in _CORE_MODULE_PATHS for node in ast.walk(_parse(path))
        if isinstance(node, ast.Call)
    )
    assert call_nodes >= 50, call_nodes

    slots = sum(len(_interface_slots(path)) for path in _CORE_MODULE_PATHS)
    assert slots >= 90, slots


def test_subpackage_roots_uses_only_first_relative_directory():
    root = Path("纯路径样例") / "calibration"

    assert _subpackage_roots(root, [root / "storage" / "writer.py"]) == {"storage"}
    assert _subpackage_roots(root, [root / "io" / "serialize.py"]) == {"io"}
    assert _subpackage_roots(root, [root / "schema.py"]) == set()
    assert _subpackage_roots(root, [root / "a" / "b" / "c.py"]) == {"a"}


def test_core_has_only_allowed_python_subpackages():
    subpackages = _subpackage_roots(_CORE_DIR, _CORE_DIR.rglob("*.py"))
    unexpected = subpackages - _ALLOWED_PYTHON_SUBPACKAGES
    assert subpackages <= _ALLOWED_PYTHON_SUBPACKAGES, (
        f"calibration 出现未纳入边界合同的 Python 子包: {sorted(unexpected)}"
    )


# ---- 包的公开接口面 -----------------------------------------------------------


def test_public_api_is_exactly_all():
    # __all__ 就是这个包声明的公开边界，上面第二层检查的"公开接口"以它为准。
    # 目前 __all__ 里加一个不存在的名字、或者删掉两个真实导出，全套都仍然全绿。
    declared = list(calibration_package.__all__)
    assert len(declared) == len(set(declared)), "__all__ 有重复项"

    # 排除子模块对象：`from .schema import ...` 会顺带把 schema 这个模块绑到包上，
    # 它是导入机制的副产物，不是公开接口。
    reexported = {
        name for name, value in vars(calibration_package).items()
        if not name.startswith("_") and not inspect.ismodule(value)
    }
    assert sorted(declared) == sorted(reexported)

    # 行为侧的另一半：__all__ 里写了一个不存在的名字时，`import *` 会直接
    # AttributeError，而上面的集合比较只能说明两份名单不一致。
    namespace: dict = {}
    exec(f"from {_PACKAGE_NAME} import *", namespace)  # noqa: S102
    starred = {name for name in namespace if not name.startswith("__")}
    assert sorted(starred) == sorted(declared)


# ---- 第三层：依赖方向门禁 -----------------------------------------------------
#
# 冻结方向：
#   calibration.io → calibration core    允许（I/O 层组合 core 的纯函数）
#   calibration core → calibration.io    禁止
#
# 为什么上面两层挡不住反向依赖：它们只扫 _CORE_MODULE_PATHS 里的文件。core 里写
# `from .io.serialize_batches import write_batches` 时，写盘代码在 io/ 里，不在被
# 扫描的文件里，AST 黑名单看到的只是一次普通 import；接口检查看到的也只是一个
# 普通可调用对象。没有这一层，"纯内存 core"这句话就只剩目录约定。


def _is_io_dependency_target(target: str) -> bool:
    """绝对导入目标是否落在 calibration.io 子包中。"""
    return target == _IO_ABSOLUTE_PREFIX or target.startswith(
        _IO_ABSOLUTE_PREFIX + "."
    )


def _attribute_segments(node: ast.Attribute) -> tuple[str, ...] | None:
    """把以 Name 为根的 Attribute 节点还原成从根到叶的名字分段。"""
    reversed_segments = [node.attr]
    value = node.value
    while isinstance(value, ast.Attribute):
        reversed_segments.append(value.attr)
        value = value.value
    if not isinstance(value, ast.Name):
        return None
    reversed_segments.append(value.id)
    return tuple(reversed(reversed_segments))


def _is_io_attribute_chain(segments: tuple[str, ...]) -> bool:
    """属性链是否从 calibration 触达其 io 能力。"""
    has_calibration_io_pair = any(
        left == "calibration" and right == _IO_SUBPACKAGE
        for left, right in zip(segments, segments[1:])
    )
    package_tail = segments[len(_PACKAGE_SEGMENTS):]
    reaches_io_from_package_root = (
        segments[:len(_PACKAGE_SEGMENTS)] == _PACKAGE_SEGMENTS
        and _IO_SUBPACKAGE in package_tail
    )
    return has_calibration_io_pair or reaches_io_from_package_root


def _io_dependency_offenders(tree: ast.AST) -> list[tuple[int, str]]:
    """列出 core 模块里所有能触达 calibration.io 子包的依赖。

    ImportFrom 的 node.module 保留源码里的相对形状，不是模块身份。同一个目标既可
    写成 `.io`，也可写成 `..calibration.io` 或
    `...characterbench.calibration.io`；按字符串前缀枚举形状必然留缺口。

    每个 ImportFrom 都以 core 文件所在包 _PACKAGE_NAME 为锚点解析成绝对基名，再把
    names 里的名字逐个接到基名后形成候选目标。后一步不能省：`from . import io`
    的 node.module 是 None，真正的 io 只存在于 names 里。绝对与相对导入最终共用
    同一个目标判据，失败信息也统一报告解析后的绝对目标。

    只查导入仍会漏掉先绑定 calibration 自身、再访问 calibration.io 的属性链。
    因此 ImportFrom 的基名与实际绑定目标分开处理：基名等于 calibration 合法，
    绑定目标等于 calibration 则禁止；属性访问从 ast.Attribute 逐段还原，完全不看
    源码子串。嵌套 Attribute 只报告最外层一次，让失败信息保留完整调用链。
    """
    offenders: list[tuple[int, str]] = []
    nodes = list(ast.walk(tree))
    nested_attribute_ids = {
        id(node.value)
        for node in nodes
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute)
    }
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            relative_name = f"{'.' * node.level}{node.module or ''}"
            try:
                resolved_base = resolve_name(relative_name, _PACKAGE_NAME)
            except ImportError:
                # 越过顶层包的相对导入本身无效，也不可能解析到 calibration.io；
                # 这里跳过，让真正执行该源码的一侧报告它自己的 ImportError。
                continue
            imported_targets = {
                f"{resolved_base}.{alias.name}" for alias in node.names
            }
            for target in sorted(imported_targets):
                if target == _PACKAGE_NAME:
                    offenders.append((node.lineno, f"导入并绑定自身包: {target}"))
            targets = {resolved_base} | imported_targets
            for target in sorted(targets):
                if _is_io_dependency_target(target):
                    offenders.append((node.lineno, f"导入解析到 {target}"))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                target = alias.name
                if target == _PACKAGE_NAME:
                    offenders.append((node.lineno, f"导入并绑定自身包: {target}"))
                if _is_io_dependency_target(target):
                    offenders.append((node.lineno, f"导入解析到 {target}"))
        elif isinstance(node, ast.Attribute) and id(node) not in nested_attribute_ids:
            segments = _attribute_segments(node)
            if segments is not None and _is_io_attribute_chain(segments):
                chain = ".".join(segments)
                offenders.append((node.lineno, f"属性链触达 I/O 子包: {chain}"))
    return offenders


@pytest.mark.parametrize("module_path", _CORE_MODULE_PATHS, ids=_CORE_MODULE_IDS)
def test_core_module_does_not_depend_on_io_subpackage(module_path):
    offenders = _io_dependency_offenders(_parse(module_path))
    assert offenders == [], (
        f"{module_path.name} 反向依赖了 calibration.io 子包: {offenders}"
    )


# 每一条都必须被抓到。这份清单把同一绝对目标的当前包、父级包与绝对写法都固定成
# 可执行版本——注释会过期，参数化用例不会。
_IO_DEPENDENCY_VIOLATIONS = [
    "from .io.serialize_batches import write_batches",
    "from .io import serialize_batches",
    "from . import io",
    "from . import io as writer",
    "from ..calibration.io import serialize_batches",
    "from ..calibration import io",
    "from ...characterbench.calibration.io import serialize_batches",
    "from ...characterbench.calibration import io",
    "import evaluation.characterbench.calibration.io.serialize_batches",
    "from evaluation.characterbench.calibration.io import serialize_batches",
    "from evaluation.characterbench.calibration.io.generate_manifest import build",
    "from .. import calibration",
    "from evaluation.characterbench import calibration",
    "import evaluation.characterbench.calibration",
    "calibration.io.persist(records)",
    "evaluation.characterbench.calibration.io.persist(records)",
]

# 每一条都必须放过。第一条最关键：标准库 io 与 calibration.io 同名，这一层不负责
# 它——它归 _FORBIDDEN_IMPORT_ROOTS 管。两条规则若在这里合并，失败信息会指向错误
# 的原因，而修的人会去动错的那条规则。
_IO_DEPENDENCY_ALLOWED = [
    "import io",
    "from io import StringIO",
    "from .schema import CalibrationRecord",
    "from . import schema",
    "from .sampling import one_per_group",
    "from ..mapping import layer1_mapper",
    "from ..mapping.source_occurrence import SourceOccurrence",
    "from ...characterbench.mapping import layer1_mapper",
    "import evaluation.characterbench.calibration.schema",
    "from evaluation.characterbench.calibration import schema",
    "from evaluation.characterbench.mapping import source_occurrence",
    "schema.rule_output.to_dict()",
    "record.annotation.evidence.occurrence_id",
    "candidate.io_unrelated_field",
    "sys.io_something.x",
    "evaluation.characterbench.calibration_schema.io.persist(records)",
]


@pytest.mark.parametrize("source", _IO_DEPENDENCY_VIOLATIONS)
def test_io_dependency_gate_catches_every_known_form(source):
    assert _io_dependency_offenders(ast.parse(source)) != [], source


@pytest.mark.parametrize("source", _IO_DEPENDENCY_ALLOWED)
def test_io_dependency_gate_does_not_over_reach(source):
    assert _io_dependency_offenders(ast.parse(source)) == [], source


def test_io_dependency_gate_survives_relative_import_beyond_top_level():
    source = "from ........ import nowhere"
    assert _io_dependency_offenders(ast.parse(source)) == [], (
        "越过顶层包的相对导入不能让依赖方向门禁崩溃"
    )


def test_root_package_does_not_reexport_io():
    # 根包只导出 core API。写盘能力必须显式从 calibration.io.* 导入，不能伪装成
    # calibration 的普通核心能力——`from evaluation.characterbench.calibration
    # import write_batches` 一旦成立，调用方就再也看不出自己碰了文件系统。
    declared = set(calibration_package.__all__)
    leaked = {name for name in declared if name.startswith(("write_", "read_", "load_", "dump_"))}
    assert leaked == set(), f"根包 __all__ 泄漏了 I/O 接口: {sorted(leaked)}"

    init_path = _CORE_DIR / "__init__.py"
    assert _io_dependency_offenders(_parse(init_path)) == [], (
        "__init__.py 不得从 io 子包重新导出任何东西"
    )
