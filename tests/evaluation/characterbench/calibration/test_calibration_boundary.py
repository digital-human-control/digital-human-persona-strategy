# PR2 的无写盘边界门禁。全包唯一一处，覆盖 calibration 目录下的**每个**模块。
#
# 为什么要有共享的一份而不是各模块各写一份：门禁的价值来自"没有例外"，散在各
# 测试文件里的同名检查会各自漂移，而漏掉的那个模块正好就是能写盘的那个。这里按
# 目录 glob 枚举模块，将来新增第六个模块会自动落进门禁，不需要有人记得补一行。
#
# 两层同时跑，缺一不可（项目 lead 的原话："AST 黑名单负责抓常见写盘，接口检查
# 负责防止换一种写法绕过"）：
#   第一层 AST 黑名单——抓源码里写出来的写盘调用与动态派发；
#   第二层接口检查——抓"自己不写盘，但接一个调用方给的 sink/路径进来"这种把写盘
#     责任外包给 PR3 的写法，AST 层对它完全无感。
#
# 三条实测过的绕过方式决定了下面的写法，改动前先读：
#   1) 只按名单列 write_text/write_bytes 会被 sink.writerecords() 绕过——所以用
#      前缀规则 name.startswith("write")，不是枚举。
#   2) getattr(obj, "write_" + "text")(...) 的 node.func 是 ast.Call，按名字解析
#      得到 None；__import__("pathlib") 也不是 ast.Import 节点，pathlib 永远不会
#      进 import 根集合。所以"解析不出静态名字"本身必须直接判失败。
#   3) json.dump(records, sink)：json 不在根黑名单、dump 不在调用黑名单、参数名
#      sink 不含任何路径词根，三层全过。所以序列化模块也要进根黑名单，dump 也要
#      进调用黑名单。
#
# 本文件所有源码级判断一律走 ast.walk。这条分支上已经栽过两次：`"foo(" in source`
# 会被**注释**满足，也会被模块里**另一处无关调用**满足。子串检查在这里不是"够用
# 就行"，是已知会返回假绿。

import ast
import dataclasses
import importlib
import inspect
import re
from pathlib import Path

import pytest

import evaluation.characterbench.calibration as calibration_package

_PACKAGE_NAME = "evaluation.characterbench.calibration"
_CALIBRATION_DIR = Path(calibration_package.__file__).parent
_MODULE_PATHS = sorted(_CALIBRATION_DIR.glob("*.py"))
_MODULE_IDS = [path.name for path in _MODULE_PATHS]

_KNOWN_MODULES = frozenset({
    "__init__.py", "schema.py", "validation.py", "sampling.py",
    "build_calibration_set.py",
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


# ---- 第一层：AST 黑名单 -------------------------------------------------------


@pytest.mark.parametrize("module_path", _MODULE_PATHS, ids=_MODULE_IDS)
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


@pytest.mark.parametrize("module_path", _MODULE_PATHS, ids=_MODULE_IDS)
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


@pytest.mark.parametrize("module_path", _MODULE_PATHS, ids=_MODULE_IDS)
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
    assert _CALIBRATION_DIR.parts[-3:] == ("evaluation", "characterbench", "calibration")
    assert _KNOWN_MODULES <= set(_MODULE_IDS)

    call_nodes = sum(
        1 for path in _MODULE_PATHS for node in ast.walk(_parse(path))
        if isinstance(node, ast.Call)
    )
    assert call_nodes >= 50, call_nodes

    slots = sum(len(_interface_slots(path)) for path in _MODULE_PATHS)
    assert slots >= 90, slots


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
