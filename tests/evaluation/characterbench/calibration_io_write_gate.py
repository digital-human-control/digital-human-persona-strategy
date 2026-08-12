"""`calibration/io/` 的二进制写出门禁（`#37` §14 第 7 条）。测试支持模块。

判据、与 `#35` 那份门禁的分界线、以及为什么自动发现而不是手工名单，全部写在
`test_calibration_io_write_gate.py` 的模块 docstring 里。这里只放实现。

复用 `gate_analysis`：那份分析器已经把五条实测过的绕过路径与「静态判不了就失败关闭」
的策略固化下来，重写一份只会在同样的地方再踩一次。
"""
from __future__ import annotations

import ast
from pathlib import Path

import evaluation.characterbench.calibration.io as calibration_io
from gate_analysis import OpenCallVerdict, analyse_module, scan_module_open_usage

CALIBRATION_IO_DIR = Path(calibration_io.__file__).parent

#: 非空守卫用的已知模块。**不是**门禁的作用范围——范围是 glob 出来的。
KNOWN_IO_MODULES = frozenset({
    "__init__.py", "serialize_batches.py", "generate_manifest.py", "privacy_gate.py",
    "prepare_release.py", "writer.py", "bind_output.py", "release.py",
})

#: 只有这一种裁决被放行：二进制写与只读。
#:
#: 注意 `OpenCallVerdict.OK` **不在**其中。那是 `#35` 的合格线（文本写但钉住了 LF），
#: 而本门禁要求受哈希产物的 content sink 只能是二进制。写成「非 OK 即失败」会让
#: `p.open("w", newline="")` 静默通过。
_ALLOWED_VERDICTS = frozenset({OpenCallVerdict.NOT_TEXT_WRITE})

#: 不经过 `open` 裁决路径的写法。`dumps` 有 s，是纯内存序列化，必须放行——
#: 按前缀或子串匹配会把它一起杀掉，而生产的 §1.5 serializer 正是靠它工作的。
_FORBIDDEN_CALL_NAMES = frozenset({"write_text", "write_bytes", "dump"})


def offenders(tree: ast.AST, ctx=None) -> list[str]:
    """列出该语法树里所有非二进制的文件内容写出能力。空列表即合规。"""
    module = tree if isinstance(tree, ast.Module) else ast.parse("")
    context = ctx if ctx is not None else analyse_module(module)

    found: list[str] = []
    for finding in scan_module_open_usage(module, context):
        if finding.verdict not in _ALLOWED_VERDICTS:
            found.append(
                f"第 {finding.lineno} 行 open 形态 {finding.form}："
                f"{finding.verdict.value}（本门禁只放行二进制写与只读）"
            )

    for node in ast.walk(module):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else None
        )
        if name in _FORBIDDEN_CALL_NAMES:
            found.append(f"第 {node.lineno} 行绕过 open 的写出调用：{name}")
    return found


def scan_calibration_io() -> dict[str, list[str]]:
    """自动发现并扫描 `calibration/io/*.py`。返回 `{模块名: 违规列表}`，空 dict 即合规。

    非递归 glob 就够：`test_calibration_boundary.py` 已经断言 `io` 是 calibration 下
    唯一含 Python 文件的子包，`io/` 自己再开子包会先在那条门禁上红。
    """
    report: dict[str, list[str]] = {}
    for path in sorted(CALIBRATION_IO_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        found = offenders(tree)
        if found:
            report[path.name] = found
    return report
