"""`io/prepare_release.py` 的窄能力门禁（`#24` PR3 RED-2E-1）。

## 为什么 `io/` 里的模块还要再设一道门

`calibration/io/` 是**允许**写盘的子包，但「允许」是包级的，不是模块级的。
preparation 的全部价值在于「所有内容在首字节写出前就已冻结并校验」；它一旦自己能碰
文件系统，这句话就退化成注释——没有任何行为能证伪它。

    calibration/*.py        纯内存 core        由 test_calibration_boundary.py 管
    calibration/io/         允许写盘的适配层
      prepare_release.py    **纯内存编排**     ← 本文件管
      serialize_batches.py  纯内存序列化       （不在本门禁内，它没有编排职责）
      writer.py（2E-2）      唯一写盘者

## 不照抄 core 那份门禁

core 的第二层接口检查禁止参数/字段名含 `path` / `dir` / `file` / `out` / `dest`。
`PreparedArtifactSet` 恰恰要带**逻辑文件名**字段，照抄会逼我把字段起成规避性的名字，
那是让门禁去塑造设计，方向反了。本文件只做 AST 层（导入根 + 调用名 + 依赖方向），
另加一条**只针对文件系统类型标注**的接口检查——类型骗不了人，名字会。

`visibility` 而不是 `destination`：后者含 `dest`，更重要的是它读起来像一个落盘位置，
而这个类型恰恰必须**没有**落盘位置知识。

## 正控必须真有牙齿

只断言「扫到了 prepare_release.py 且没有 offender」的门禁，在 checker 自己写错时同样
全绿。所以下面把每一种绕法写成可执行的源码片段，逐条要求 gate 抓到；另有一组必须**放过**
的合法写法，防止门禁宽到无用或严到误伤。这与 `test_calibration_boundary.py` 里
`_IO_DEPENDENCY_VIOLATIONS` / `_IO_DEPENDENCY_ALLOWED` 是同一套做法。
"""
from __future__ import annotations

import ast
import dataclasses
import inspect
import re
from importlib.util import resolve_name
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.io import prepare_release

_MODULE_PATH = Path(prepare_release.__file__)
_PACKAGE_NAME = "evaluation.characterbench.calibration.io"

#: 文件系统与子进程根模块。`json` 不在其中——preparation 本身不序列化，但把 `json`
#: 也禁掉只会诱使实现绕道，而真正要挡的是「碰盘」。
_FORBIDDEN_IMPORT_ROOTS = frozenset({
    "pathlib", "os", "shutil", "tempfile", "io", "importlib",
    "subprocess", "socket", "sqlite3", "zipfile", "tarfile",
})

#: 名字本身不带 `write` 前缀的写盘入口。`write*` 整体交给前缀规则——把它拆成枚举
#: 正是 core 那道门被 `sink.writerecords()` 绕过的原因。
#:
#: `replace` 会连带禁掉 `str.replace` 与 `dataclasses.replace`：AST 层解析不出接收者
#: 类型，无法只禁 `Path.replace`。在一个纯编排模块里这个代价可以接受，且与 core 门禁
#: 用前缀而非枚举是同一种取舍。
_FORBIDDEN_CALL_NAMES = frozenset({
    "open", "fdopen", "Path", "mkdir", "makedirs", "touch",
    "unlink", "remove", "rename", "replace", "rmtree", "symlink_to",
    "mkstemp", "mkdtemp", "NamedTemporaryFile", "TemporaryFile", "dump",
})

_FORBIDDEN_DYNAMIC_NAMES = frozenset({
    "getattr", "setattr", "delattr", "__import__",
    "importlib", "import_module", "eval", "exec", "compile",
})

#: 依赖方向：preparation 不得触达写盘层与 CLI 层。没有这一条，
#: `from .writer import write_artifacts` 会让上面两层完全无感。
_FORBIDDEN_SIBLING_MODULES = frozenset({"writer", "release"})

_FORBIDDEN_ANNOTATION_TOKENS = frozenset({
    "Path", "PurePath", "PosixPath", "WindowsPath", "PathLike",
    "IO", "TextIO", "BinaryIO", "IOBase", "TextIOWrapper", "BufferedWriter",
    "FileIO", "StringIO", "BytesIO", "SupportsWrite", "Traversable",
    "pathlib", "os", "tempfile", "shutil",
})

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _called_name(node: ast.Call):
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    # 解析不出静态名字 = 间接派发，直接判失败。`getattr(o, "write_" + "bytes")(...)`
    # 之后源码里再也没有 write_bytes 这个词。
    return None


def _import_targets(node) -> set[str]:
    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}
    relative = f"{'.' * node.level}{node.module or ''}"
    try:
        base = resolve_name(relative, _PACKAGE_NAME)
    except ImportError:
        return set()
    return {base} | {f"{base}.{alias.name}" for alias in node.names}


def offenders(tree: ast.AST) -> list[str]:
    """本模块被禁止的每一种能力。返回诊断字符串列表，空列表即合规。"""
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for target in sorted(_import_targets(node)):
                if target.split(".")[0] in _FORBIDDEN_IMPORT_ROOTS:
                    found.append(f"第 {node.lineno} 行导入文件系统根: {target}")
                tail = target[len(_PACKAGE_NAME) + 1:] if target.startswith(
                    _PACKAGE_NAME + "."
                ) else ""
                if tail.split(".")[0] in _FORBIDDEN_SIBLING_MODULES:
                    found.append(f"第 {node.lineno} 行依赖写盘/CLI 层: {target}")
        elif isinstance(node, ast.Call):
            name = _called_name(node)
            if name is None:
                found.append(f"第 {node.lineno} 行间接派发：调用目标不是静态名字")
            elif name.startswith("write"):
                found.append(f"第 {node.lineno} 行 write* 调用: {name}")
            elif name in _FORBIDDEN_CALL_NAMES:
                found.append(f"第 {node.lineno} 行写盘调用: {name}")
            elif name in _FORBIDDEN_DYNAMIC_NAMES:
                found.append(f"第 {node.lineno} 行动态派发: {name}")
    return found


# ---------------------------------------------------------------- 门禁施加于真实模块

def test_prepare_release_touches_no_filesystem():
    tree = ast.parse(_MODULE_PATH.read_text(encoding="utf-8"))
    assert offenders(tree) == [], f"prepare_release.py 取得了写盘能力: {offenders(tree)}"


def test_prepare_release_interface_accepts_no_filesystem_type():
    """名字可以起得很无辜，标注类型骗不了人。"""
    problems = []
    slots = []
    for name, value in vars(prepare_release).items():
        if inspect.isfunction(value) and value.__module__ == prepare_release.__name__:
            for parameter in inspect.signature(value).parameters.values():
                slots.append((f"{name}.{parameter.name}", parameter.annotation))
        elif (
            inspect.isclass(value)
            and getattr(value, "__module__", None) == prepare_release.__name__
            and dataclasses.is_dataclass(value)
        ):
            for field in dataclasses.fields(value):
                slots.append((f"{value.__name__}.{field.name}", field.type))
    assert slots, "前提：模块确实暴露了函数参数或 dataclass 字段"
    for key, annotation in slots:
        if annotation is inspect.Parameter.empty:
            problems.append(f"{key}: 没有标注，类型黑名单对它形同虚设")
            continue
        banned = sorted(set(_IDENTIFIER.findall(str(annotation))) & _FORBIDDEN_ANNOTATION_TOKENS)
        if banned:
            problems.append(f"{key}: 标注含文件系统类型 {banned}")
    assert problems == [], problems


def test_the_gate_is_pointed_at_the_right_module():
    assert _MODULE_PATH.name == "prepare_release.py"
    assert _MODULE_PATH.parent.name == "io"


# ---------------------------------------------------------------- 正控：必须被抓到

_MUST_BE_CAUGHT = [
    'open("x", "wb")',
    'Path("x").write_bytes(b"x")',
    "import pathlib",
    "from pathlib import Path",
    "import os",
    'os.makedirs("x")',
    "target.write_bytes(payload)",
    "stream.write(payload)",
    "sink.writerecords(rows)",
    'getattr(obj, "write_" + "bytes")(b"x")',
    'json.dump(payload, sink)',
    "import tempfile",
    "from .writer import write_artifacts",
    "from . import writer",
    "from .release import main",
    "from evaluation.characterbench.calibration.io.writer import write_artifacts",
]

_MUST_BE_ALLOWED = [
    "from .serialize_batches import build_private_batch_payloads_v1",
    "from .generate_manifest import build_public_manifest_v1",
    "from .privacy_gate import assert_no_privacy_sentinels_v1",
    "from ..build_calibration_set import CalibrationCoreBuild",
    "from dataclasses import dataclass",
    "import hashlib",
    "payload = record.to_dict()",
    "artifacts = tuple(entries)",
    "assert_no_privacy_sentinels_v1(final_bytes)",
]


@pytest.mark.parametrize("source", _MUST_BE_CAUGHT)
def test_gate_catches_every_known_bypass(source):
    assert offenders(ast.parse(source)) != [], source


@pytest.mark.parametrize("source", _MUST_BE_ALLOWED)
def test_gate_does_not_over_reach(source):
    assert offenders(ast.parse(source)) == [], source


def test_the_positive_control_is_not_empty():
    """门禁自己的非空守卫：两组样例任何一组被清空，上面两条都会静默变成 0 个用例。"""
    assert len(_MUST_BE_CAUGHT) >= 10
    assert len(_MUST_BE_ALLOWED) >= 5
