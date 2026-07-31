"""#35 的静态门禁：A1/A3 的 JSON 出口不得退回文本模式写入。

## 为什么需要静态门禁，而不是只靠字节断言

`Path.write_text()` 的换行翻译**只在 Windows 上发生**。CI 只有 ubuntu-latest
（`.github/workflows/python-ci.yml:30`），在那里文本模式和二进制模式落盘字节
完全相同——所以字节断言在 CI 上恒绿，**抓不到任何人把写法改回去**。

本门禁只看源码结构，两个平台行为一致，是 CI 里唯一对 #35 有牙齿的检查。

## 范围：精确到 3 个模块，不扫全仓

全仓有 26 处未钉 `newline` 的文本模式写入。#35 **刻意只管其中 5 个 JSON 出口**，
门禁范围必须与 issue 范围一致，否则它会连带要求修改 persona schema、YAML、
其他模块日志等本 issue 不该触碰的东西。

明确不在门禁内：
  - `persona_schema/loader.py:61`  写 YAML，独立后续项（该模块由 A3-L2 与下游共用）
  - `layer1_candidates.csv`        csv 模块按 RFC 4180 自己写 \\r\\n，且 newline=""
                                   已钉住，本来就是跨平台确定的
  - 仓库内手工维护的审计 JSON      不由代码生成
  - PR3 calibration serializer     独立合同、独立版本

## 三条规则

1. 这 3 个模块里不得出现 `.write_text(...)` —— 那是 #35 的病灶本身。
2. 不得出现 `json.dump(...)` —— 它往调用方给的文件对象里写，绕开本模块的
   字节合同；`json.dumps`（返回 str）不在此列。
3. 文本模式 `open(..., "w")` 必须显式钉 `newline=` —— 这条放行 CSV 的两个
   正确写法，同时挡住"换个写法写 JSON"。

另加一条正向断言：3 个模块必须真的导入共享 writer。否则"没有 write_text"
可以靠"什么都不写"满足，门禁就成了空转。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

import evaluation.characterbench as cb_package

_CB_DIR = Path(cb_package.__file__).parent

# 精确列举，不用 glob：门禁范围就是 #35 的范围，多一个少一个都要显式改这里。
_GUARDED_MODULES = (
    _CB_DIR / "preprocessing" / "characterbench_pipeline.py",
    _CB_DIR / "preprocessing" / "legacy_rules.py",
    _CB_DIR / "mapping" / "run_layer1.py",
)

_SHARED_WRITER = "write_characterbench_pipeline_json_v1"


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _callee_attr(node: ast.Call) -> str | None:
    """取调用的方法名/函数名，取不到返回 None。

    一律走 AST，不用 `"write_text(" in source`：子串检查会被注释满足，
    也会被字符串字面量满足。这条分支上别的门禁已经栽过。
    """
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


@pytest.mark.parametrize("path", _GUARDED_MODULES, ids=lambda p: p.name)
def test_no_write_text_in_guarded_modules(path):
    """规则 1：病灶本身。"""
    offenders = [
        node.lineno
        for node in ast.walk(_parse(path))
        if isinstance(node, ast.Call) and _callee_attr(node) == "write_text"
    ]
    assert not offenders, (
        f"{path.name} 第 {offenders} 行出现 write_text。JSON 产物必须走 "
        f"{_SHARED_WRITER}——文本模式在 Windows 上会把 \\n 翻成 \\r\\n，"
        f"同一份 payload 两个平台落盘 SHA 不同（#35）。"
    )


@pytest.mark.parametrize("path", _GUARDED_MODULES, ids=lambda p: p.name)
def test_no_json_dump_to_file_object_in_guarded_modules(path):
    """规则 2：`json.dump` 往调用方的文件对象里写，绕开本模块的字节合同。

    只禁 `dump`，不禁 `dumps`——后者返回 str，不接触磁盘，序列化器自己就在用。
    """
    offenders = []
    for node in ast.walk(_parse(path)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "dump":
            if isinstance(func.value, ast.Name) and func.value.id == "json":
                offenders.append(node.lineno)
    assert not offenders, (
        f"{path.name} 第 {offenders} 行出现 json.dump。它会往传进来的文件对象写，"
        f"字节合同管不到；请改用 {_SHARED_WRITER}。"
    )


@pytest.mark.parametrize("path", _GUARDED_MODULES, ids=lambda p: p.name)
def test_text_mode_open_must_pin_newline(path):
    """规则 3：文本模式写入必须显式钉 `newline=`。

    这条刻意放行 CSV：`run_layer1.py` 的 `csv_path.open("w", encoding="utf-8",
    newline="")` 和 `characterbench_pipeline.py` 的 `utf-8-sig` CSV 写入都已经
    钉住了 newline，是正确写法，不该被本次改动顺手"修"掉。

    二进制模式（"wb"）不需要钉——它本来就不做换行翻译。
    """
    offenders = []
    for node in ast.walk(_parse(path)):
        if not isinstance(node, ast.Call) or _callee_attr(node) != "open":
            continue
        mode = next(
            (a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)),
            "",
        )
        if "w" not in mode or "b" in mode:
            continue
        if not any(kw.arg == "newline" for kw in node.keywords):
            offenders.append(node.lineno)
    assert not offenders, (
        f"{path.name} 第 {offenders} 行以文本模式 open 写入却没钉 newline=。"
        f"Windows 会翻译换行，落盘字节因平台而异（#35）。"
    )


@pytest.mark.parametrize("path", _GUARDED_MODULES, ids=lambda p: p.name)
def test_guarded_modules_actually_use_the_shared_writer(path):
    """正向断言，防止门禁空转。

    上面三条都是"不得出现 X"。如果哪天有人把 JSON 写入整段删掉，或者换成
    一个门禁不认识的写法，三条会全绿而产物已经不再走冻结合同。这条要求
    这些模块真的引用了共享 writer。
    """
    source = path.read_text(encoding="utf-8")
    assert _SHARED_WRITER in source, (
        f"{path.name} 没有引用 {_SHARED_WRITER}。#35 要求 5 个 JSON 出口全部"
        f"复用同一个字节 serializer，不允许各自复制一份 json.dumps 参数。"
    )


def test_gate_scope_is_exactly_the_issue_scope():
    """门禁范围本身也要钉住。

    #35 明确不管 `persona_schema/loader.py` 的 YAML 落盘和其余 20 多处文本写入。
    如果有人把本门禁扩到全仓，它会开始要求修改本 issue 范围之外的模块——那是
    另一个 issue 的事。这条让"扩大范围"变成一个必须显式修改测试的动作。
    """
    assert len(_GUARDED_MODULES) == 3
    assert {p.name for p in _GUARDED_MODULES} == {
        "characterbench_pipeline.py",
        "legacy_rules.py",
        "run_layer1.py",
    }
    for path in _GUARDED_MODULES:
        assert path.exists(), f"门禁指向了不存在的模块：{path}"
