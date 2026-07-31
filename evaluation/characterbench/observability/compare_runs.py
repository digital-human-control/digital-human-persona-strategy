"""`compare-runs`：比较两份 run manifest，定位差异（#42 一阶段）。

    compare-runs run_a.json run_b.json [--format json] [--allow-stage-mismatch]

## 它解决的具体问题

一份诊断稿记录 human_test 候选数 1322，复测得 1393。查明原因（原数字来自
**不同代码版本**生成的产物）靠的是人工翻十几个文件逐个比对。这个工具把那
件事压缩成一条命令。

## 一阶段只做结构化比较

不理解业务含义：验证 → 排除非身份字段 → 分层报告。业务判断（某阶段该有
哪些指标）由 `stage_summary.schema_id` 自描述，比较器不内置任何阶段知识。

跨阶段 lineage 定位（沿 `parent_run_ids` 找整条链上首个分叉节点）属二阶段，
不是本模块的重复实现，而是在它之上的一层。

## 退出码是合同

    0 = 排除 non-identity 字段后完全相同
    1 = 存在有效差异
    2 = 输入或 schema 非法

「存在差异」不是工具失败，所以不能与解析错误共用退出码——否则
`compare-runs || handle_error` 会把正常的差异报告当成崩溃。

## 输出隐私

本工具的输出会被贴进 issue 和聊天记录。只打印字段路径与标量值，不打印
输入文件的绝对路径，也不回显 manifest 里的自由文本。manifest 本身已经
禁止携带角色名 / persona ID / candidate ID / 正文。
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .non_identity import NON_IDENTITY_FIELDS_VERSION, strip_non_identity
from .run_manifest import RunManifestError, validate_run_manifest

EXIT_SAME = 0
EXIT_DIFFERENT = 1
EXIT_INVALID = 2

#: 顶层键 -> 报告分层。未列出的键归入 OTHER。
_LAYER_BY_ROOT = {
    "code": "IDENTITY",
    "stage": "IDENTITY",
    "status": "IDENTITY",
    "inputs": "INPUTS",
    "outputs": "OUTPUTS",
    "contracts": "CONTRACTS",
    "stage_summary": "STAGE SUMMARY",
}

_LAYER_ORDER = ("IDENTITY", "INPUTS", "CONTRACTS", "OUTPUTS", "STAGE SUMMARY", "OTHER")


@dataclass(frozen=True)
class Difference:
    layer: str
    path: str
    a: Any
    b: Any


@dataclass
class ComparisonResult:
    exit_code: int
    differences: list[Difference] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unchanged: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    error_path: str | None = None


def _walk(a: Any, b: Any, path: str, out: list[tuple[str, Any, Any]]) -> None:
    """逐层比对，只在叶子上记差异。

    对 dict 取键并集：只遍历 a 的键会漏掉 b 独有的字段，而"b 多了一个字段"
    正是需要报告的差异。
    """
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            _walk(a.get(key, _MISSING), b.get(key, _MISSING), f"{path}.{key}", out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((f"{path}.length", len(a), len(b)))
            return
        for i, (x, y) in enumerate(zip(a, b)):
            _walk(x, y, f"{path}[{i}]", out)
    elif a != b:
        out.append((path, a, b))


class _Missing:
    def __repr__(self) -> str:
        return "<absent>"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Missing)


_MISSING = _Missing()


def _layer_for(path: str) -> str:
    root = path[2:].split(".")[0].split("[")[0] if path.startswith("$.") else ""
    return _LAYER_BY_ROOT.get(root, "OTHER")


def compare(a: dict[str, Any], b: dict[str, Any],
            allow_stage_mismatch: bool = False) -> ComparisonResult:
    """比较两份 manifest。校验失败返回 `EXIT_INVALID`，不抛异常。"""
    for m in (a, b):
        try:
            validate_run_manifest(m)
        except RunManifestError as e:
            return ComparisonResult(EXIT_INVALID, error_code=e.error_code, error_path=e.path)

    if a["stage"] != b["stage"] and not allow_stage_mismatch:
        # 比较两个不同阶段的 manifest 几乎总是拿错了文件。要比就显式说。
        return ComparisonResult(EXIT_INVALID, error_code="stage_mismatch", error_path="$.stage")

    result = ComparisonResult(EXIT_SAME)

    if a["code"].get("dirty") or b["code"].get("dirty"):
        # 不拒绝：排查本地实验时 dirty run 仍有价值。只是不能作为 release evidence。
        result.warnings.append("not_release_eligible")

    raw: list[tuple[str, Any, Any]] = []
    _walk(strip_non_identity(a), strip_non_identity(b), "$", raw)
    result.differences = [Difference(_layer_for(p), p, x, y) for p, x, y in raw]

    changed_paths = {d.path for d in result.differences}
    contracts_changed = any(p.startswith("$.contracts") for p in changed_paths)
    outputs_changed = any(p.startswith("$.outputs") for p in changed_paths)
    inputs_changed = any(p.startswith("$.inputs") for p in changed_paths)
    commit_changed = "$.code.git_commit" in changed_paths

    if outputs_changed and not (contracts_changed or inputs_changed or commit_changed):
        # 相同输入、相同代码、相同合同版本，输出却不同：确定性合同可能已被破坏。
        result.flags.append("same_contract_different_output")
    if contracts_changed and not outputs_changed:
        # 不一定是错误——#35 就是合同升级而业务统计不变——但必须显式展示。
        result.flags.append("contract_changed_output_unchanged")

    payload_a = a["stage_summary"].get("payload") or {}
    payload_b = b["stage_summary"].get("payload") or {}
    for key in sorted(set(payload_a) & set(payload_b)):
        if payload_a[key] == payload_b[key]:
            # "哪些没变"和"哪些变了"同等重要：#35 正是靠 1899/34/1865 一个没变
            # 证明了纯字节修复的业务中性。
            result.unchanged[key] = payload_a[key]

    result.exit_code = EXIT_DIFFERENT if result.differences else EXIT_SAME
    return result


def _render_text(r: ComparisonResult) -> str:
    if r.exit_code == EXIT_INVALID:
        return f"INVALID\n  error_code: {r.error_code}\n  path: {r.error_path}\n"

    lines: list[str] = []
    for w in r.warnings:
        lines.append(f"WARNING  {w}")
    for f in r.flags:
        lines.append(f"FLAG     {f}")
    if lines:
        lines.append("")

    by_layer: dict[str, list[Difference]] = {}
    for d in r.differences:
        by_layer.setdefault(d.layer, []).append(d)
    for layer in _LAYER_ORDER:
        if layer not in by_layer:
            continue
        lines.append(layer)
        for d in by_layer[layer]:
            lines.append(f"  {d.path}:")
            lines.append(f"    a: {d.a}")
            lines.append(f"    b: {d.b}")
        lines.append("")

    if r.unchanged:
        lines.append("UNCHANGED KEY METRICS")
        for k, v in r.unchanged.items():
            lines.append(f"  {k} = {v}")
        lines.append("")

    if not r.differences:
        lines.append("IDENTICAL  (排除 " + NON_IDENTITY_FIELDS_VERSION + " 后无差异)")
    return "\n".join(lines) + "\n"


def _render_json(r: ComparisonResult) -> str:
    return json.dumps({
        "exit_code": r.exit_code,
        "non_identity_fields_version": NON_IDENTITY_FIELDS_VERSION,
        "error_code": r.error_code,
        "error_path": r.error_path,
        "flags": r.flags,
        "warnings": r.warnings,
        "differences": [
            {"layer": d.layer, "path": d.path, "a": _safe(d.a), "b": _safe(d.b)}
            for d in r.differences
        ],
        "unchanged": r.unchanged,
    }, ensure_ascii=False, indent=2)


def _safe(v: Any) -> Any:
    return v if isinstance(v, (str, int, float, bool, type(None))) else repr(v)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="compare-runs",
        description="比较两份 run manifest，定位首个差异（#42 一阶段，单阶段比较）",
    )
    parser.add_argument("run_a")
    parser.add_argument("run_b")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--allow-stage-mismatch", action="store_true")
    args = parser.parse_args(argv)

    loaded = []
    for name in (args.run_a, args.run_b):
        try:
            loaded.append(json.loads(Path(name).read_text(encoding="utf-8")))
        except FileNotFoundError:
            # 只打印文件名不打印绝对路径——本工具输出会被贴进 issue。
            r = ComparisonResult(EXIT_INVALID, error_code="file_not_found",
                                 error_path=Path(name).name)
            print(_render_text(r) if args.format == "text" else _render_json(r))
            return EXIT_INVALID
        except json.JSONDecodeError:
            r = ComparisonResult(EXIT_INVALID, error_code="malformed_json",
                                 error_path=Path(name).name)
            print(_render_text(r) if args.format == "text" else _render_json(r))
            return EXIT_INVALID

    result = compare(loaded[0], loaded[1], allow_stage_mismatch=args.allow_stage_mismatch)
    print(_render_text(result) if args.format == "text" else _render_json(result))
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
