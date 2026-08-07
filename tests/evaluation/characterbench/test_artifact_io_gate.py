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

from gate_analysis import (
    ALLOWED_WRITER_ORIGINS,
    OpenCallVerdict,
    analyse_module,
    scan_module_open_usage,
)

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
    """规则 3：文本模式写入必须把 `newline` 静态钉成 LF。

    判定逻辑在 `gate_analysis.classify_open_call()`，那里有独立单元测试
    （`test_open_call_analysis.py`，37 条）。原来内联在本函数里的版本有三个
    实测确认的漏洞：`open("x.json","w")` 会把文件名当模式、`mode="w"` 取不到、
    只检查 `newline=` 存在而不看值（`newline=None` 与 `os.linesep` 都被放行）。

    刻意放行 CSV：`run_layer1.py` 的 `csv_path.open("w", encoding="utf-8",
    newline="")` 与 `characterbench_pipeline.py` 的 `utf-8-sig` CSV 写入都已经
    静态钉住 `newline=""`，是正确写法，不该被本次改动顺手"修"掉。

    `#47` 起改用 `scan_module_open_usage()`：除调用点外还扫**取值点**。
    `W = {"t": open}` 这类形式的调用节点静态上什么都不是，只有 `open` 离开调用位
    的那一刻可判定——不扫取值点，B 类五种形式在受控模块里仍然无声穿过。
    """
    tree = _parse(path)
    bad = [(f.lineno, f.verdict.value, f.form)
           for f in scan_module_open_usage(tree, analyse_module(tree))
           if f.verdict in (OpenCallVerdict.TEXT_WRITE_UNPINNED,
                            OpenCallVerdict.UNDECIDABLE,
                            OpenCallVerdict.FORBIDDEN_FORM)]
    assert not bad, (
        f"{path.name} 存在不合规的 open 用法 {bad}。文本写必须静态钉 "
        f"newline=\"\" 或 \"\\n\"；模式/换行不可静态判定、限定名形式、"
        f"以及把 open 当值传出去，一律拒绝（#35 / #47）。"
    )


@pytest.mark.parametrize("path", _GUARDED_MODULES, ids=lambda p: p.name)
def test_guarded_modules_actually_call_the_shared_writer(path):
    """正向断言，防止门禁空转。

    **原来是子串匹配 `assert NAME in source`，实测是假正向**：删光
    `run_layer1.py` 里全部 3 处真实调用、只留 import 行，断言仍然通过。

    改成统计真实 `ast.Call`。但**刻意不钉死调用次数**（1/1/3）：`ast.Call` 只是
    语法节点，放进 `if False` 也能凑数；而把三处调用重构成一个循环是合法改动，
    钉死次数会误报。「五个产物缺一个都失败」由行为测试用 spy 断言产物文件名
    集合来保证（见 `test_run_layer1_artifact_bytes.py`），两层分工不同。

    这里只证明：模块确实**调用**了共享 writer，且那个名字没有被本地重新绑定
    成别的东西。
    """
    tree = _parse(path)

    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and _callee_attr(n) == _SHARED_WRITER]
    assert calls, (
        f"{path.name} 没有任何对 {_SHARED_WRITER} 的真实调用。#35 要求 5 个 JSON "
        f"出口全部复用同一个字节 serializer——只 import 不调用不算数。"
    )

    ctx = analyse_module(tree)

    # 名字对不等于来源对。from other_module import <同名> 之后调用节点照样存在。
    assert ctx.shared_writer_origin_ok, (
        f"{path.name} 没有从冻结模块导入 {_SHARED_WRITER}。允许的来源："
        f"{list(ALLOWED_WRITER_ORIGINS)}。名字对但来源不对，调用的不是冻结 serializer——"
        f"而行为 spy 发现不了这个（它 monkeypatch 掉了绑定，无论原来指向谁）。"
    )

    # 七种遮蔽写法：形参 / lambda / 赋值 / 带注解赋值 / with as / for / 海象
    assert not ctx.shared_writer_shadowed, (
        f"{path.name} 把 {_SHARED_WRITER} 用作了 import 别名、形参或赋值目标，"
        f"调用点看起来合规但实际走的不是冻结 serializer。"
    )

    assert not ctx.rebinds_builtin_open, (
        f"{path.name} 重新绑定了内建名 open，open 门禁的判定随之失效。"
    )

    assert not ctx.has_star_import, (
        f"{path.name} 使用了 `from x import *`，它能静默引入 open 或共享 writer 的"
        f"同名符号，而 AST 看不到具体名字——静态判不了就必须拒绝。"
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
