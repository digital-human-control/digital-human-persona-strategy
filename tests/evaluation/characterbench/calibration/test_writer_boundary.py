"""`io/writer.py` 的职责门禁（`#24` PR3 RED-2E-2）。

## 与 prepare_release 那道门方向相反

    prepare_release.py   **不得**碰文件系统   ——它的价值是「首字节前一切已冻结」
    writer.py            **允许**碰文件系统   ——那就是它的职责

所以本文件禁的不是 `pathlib`，而是**业务知识**：writer 一旦能 import 装配层或门禁层，
就有机会在写盘阶段重新序列化、重算摘要或重跑校验，而那恰好会让 2E-1 花整档建立的
「所有内容在首字节写出前已冻结」重新变成一句无法证伪的话。

另禁 `mkdir` / `makedirs`：目录创建属于 2E-3。writer 一旦建目录，「本次创建的文件」
之外又多出一套「本次创建的目录」的清理合同，而 `#37` §9.1 只冻结了文件那一套。

## 正控同样必须真有牙齿

只断言「扫到了 writer.py 且没有 offender」的门禁，在 checker 自己写错时照样全绿。
下面每一种绕法都写成可执行片段逐条要求被抓到，另有一组必须放过的合法写法。
"""
from __future__ import annotations

import ast
import re
from importlib.util import resolve_name
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.io import writer

_MODULE_PATH = Path(writer.__file__)
_PACKAGE_NAME = "evaluation.characterbench.calibration.io"

#: 业务层。writer 不得依赖其中任何一个——它只认识 Path 与 bytes。
_FORBIDDEN_MODULE_TAILS = frozenset({
    "prepare_release", "serialize_batches", "generate_manifest",
    "privacy_gate", "build_calibration_set", "schema", "sampling",
    "candidate_identity", "validation",
})

#: 序列化与摘要根模块。writer 写的是**已经定稿的字节**，用不上任何一个。
_FORBIDDEN_IMPORT_ROOTS = frozenset({
    "json", "hashlib", "csv", "pickle", "marshal", "yaml",
})

#: 目录创建与业务计算调用。`unlink` / `open` 不在其中——那正是 writer 的工作。
_FORBIDDEN_CALL_NAMES = frozenset({
    "mkdir", "makedirs", "loads", "dumps", "load", "dump",
    "sha256", "md5", "new",
    "getattr", "setattr", "__import__", "eval", "exec", "compile",
})

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _called_name(node: ast.Call):
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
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
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for target in sorted(_import_targets(node)):
                if target.split(".")[0] in _FORBIDDEN_IMPORT_ROOTS:
                    found.append(f"第 {node.lineno} 行导入序列化/摘要根: {target}")
                if set(target.split(".")) & _FORBIDDEN_MODULE_TAILS:
                    found.append(f"第 {node.lineno} 行依赖业务层: {target}")
        elif isinstance(node, ast.Call):
            name = _called_name(node)
            if name is None:
                found.append(f"第 {node.lineno} 行间接派发：调用目标不是静态名字")
            elif name in _FORBIDDEN_CALL_NAMES:
                found.append(f"第 {node.lineno} 行越权调用: {name}")
    return found


# ---------------------------------------------------------------- 施加于真实模块

def test_writer_carries_no_business_knowledge():
    tree = ast.parse(_MODULE_PATH.read_text(encoding="utf-8"))
    assert offenders(tree) == [], f"writer.py 越出了「只写 bytes」的职责: {offenders(tree)}"


def test_the_gate_is_pointed_at_the_right_module():
    assert _MODULE_PATH.name == "writer.py"
    assert _MODULE_PATH.parent.name == "io"


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """所有 docstring 常量节点的 id。"""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                found.add(id(first.value))
    return found


def test_writer_holds_no_production_root_literal():
    """生产 `/data/` 边界属于 2E-3。writer 里出现那个路径**常量**，说明职责漂了。

    只查**可执行的**字符串常量，不查整个源码文本。初版写成
    `assert "data/characterbench" not in source`，被本模块解释「这条边界属于 2E-3」
    的那句 docstring 直接判红——**在正确的实现上转红的门禁，抓的是散文不是行为**。
    """
    tree = ast.parse(_MODULE_PATH.read_text(encoding="utf-8"))
    docstrings = _docstring_nodes(tree)
    literals = [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]
    assert not [text for text in literals if "data/characterbench" in text]


def test_the_docstring_exemption_does_not_swallow_real_literals():
    """上一条的可证伪前提：非 docstring 位置的同一个字面量必须被抓到。

    豁免写错时（比如把整个模块都当成 docstring）上一条会永远绿，而这条会红。
    """
    source = 'ROOT = "data/characterbench/calibration/"\n'
    tree = ast.parse(source)
    docstrings = _docstring_nodes(tree)
    hits = [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and "data/characterbench" in node.value
    ]
    assert hits == ["data/characterbench/calibration/"]


# ---------------------------------------------------------------- 正控

_MUST_BE_CAUGHT = [
    "from .prepare_release import PreparedArtifactSet",
    "from . import prepare_release",
    "from .serialize_batches import calibration_artifact_json_bytes_v1",
    "from .generate_manifest import build_public_manifest_v1",
    "from .privacy_gate import assert_no_privacy_sentinels_v1",
    "from ..build_calibration_set import CalibrationCoreBuild",
    "import json",
    "import hashlib",
    "hashlib.sha256(payload).hexdigest()",
    "json.loads(payload)",
    'target.parent.mkdir(parents=True, exist_ok=True)',
    'os.makedirs(target.parent)',
    'getattr(obj, "mk" + "dir")()',
]

_MUST_BE_ALLOWED = [
    "from pathlib import Path",
    "from dataclasses import dataclass",
    'stream = path.open("xb")',
    "created.append(path)",
    "path.unlink()",
    "path.exists()",
    "stream.write(final_bytes)",
    "raise ExceptionGroup('两类失败', [original, *cleanup_errors])",
]


@pytest.mark.parametrize("source", _MUST_BE_CAUGHT)
def test_gate_catches_every_known_overreach(source):
    assert offenders(ast.parse(source)) != [], source


@pytest.mark.parametrize("source", _MUST_BE_ALLOWED)
def test_gate_does_not_over_reach(source):
    assert offenders(ast.parse(source)) == [], source


def test_the_positive_control_is_not_empty():
    assert len(_MUST_BE_CAUGHT) >= 10
    assert len(_MUST_BE_ALLOWED) >= 5
