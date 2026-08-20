"""tracked universe 的逐条标识门禁（`#69` A1）。测试支持模块。

判据如何由测量得到、为什么必须 **structure ∧ shape**（两张网都不能单用）、以及反证
形态，全部写在 `test_tracked_content_gate.py` 的模块 docstring 里。这里只放实现。

四条实现约束：

**一 · 结构与形状两张网合取。** 命中要求同时满足「出现在结构化文档的某个对象里」与
「取值符合冻结的数据集标识形状」。实测两张网都不能单用：形状单用在本仓库产生 25 处
误报（源码与设计文档里的合成字面量），结构单用产生 2 处误报（合成 persona 定义自己的
`persona_id`）。合取后剩 1 处，正是 `#69` 登记的事故本体。

没有冻结形状的键（`record_uid` / `source_fact_text` …）按出现即命中判——它们在 tracked
结构化资产里没有合法出现的理由，也没有可用的形状判据。

**二 · 形状权威取自生产解析器。** `PERSONA_ID_PATTERN` 与 `parse_mapping_candidate_id()`
都从 `calibration.schema` 导入，门禁不自带副本。副本会漂移，而漂移的那一版一定是宽的。

**三 · 不看后缀。** 每个 tracked 文件都依次尝试 JSON / CSV / YAML 解析。按后缀白名单
扫描时，把 `.json` 改名成 `.dat` 就能绕过。

**四 · 取不到 tracked universe 就抛。** 退化成「扫了 0 个文件，通过」是最坏的失败方式：
看起来全绿，实际什么都没查。
"""
from __future__ import annotations

import csv
import io
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml

from evaluation.characterbench.calibration.schema import (
    PERSONA_ID_PATTERN,
    parse_mapping_candidate_id,
)

#: 受保护的**逐条**标识键。取自 `AGENTS.md` §3 点名禁止公开的那几类，
#: 与 `synthetic_provenance.SENSITIVE_KWARGS` 同源。
PROTECTED_RECORD_KEYS = frozenset({
    "mapping_candidate_id",
    "candidate_id",
    "persona_id",
    "character_name",
    "record_uid",
    "source_record_uid",
    "source_record_uids",
    "raw_fact_text",
    "source_fact_text",
    "source_fact_texts",
})

#: 有冻结生成器形状的键。**只有这些键**走第二张网；其余按出现即命中。
SHAPED_KEYS = frozenset({"persona_id", "candidate_id", "mapping_candidate_id"})


class TrackedUniverseUnavailable(RuntimeError):
    """无法从 Git 取得 tracked universe。门禁在这种情况下失败关闭。"""


class ProhibitedTrackedContent(AssertionError):
    """tracked 内容里出现了受保护的逐条标识。"""


@dataclass(frozen=True)
class Finding:
    """命中报告。**字段集合是封闭的：真实取值没有任何出口。**"""

    path: str
    keys: tuple[str, ...]
    object_count: int


def is_dataset_identifier(key: str, value: Any) -> bool:
    """该取值是否是**数据集派生**的逐条标识。

    合成 persona 自己的 `persona_id`（`persona_full_example`）与真实数据集 persona_id
    （`persona_<safe_name>_<6 位十六进制>`）的区别就落在这个形状上。
    """
    if isinstance(value, (list, tuple)):
        # 包一层列表不构成豁免。
        return any(is_dataset_identifier(key, item) for item in value)
    if not isinstance(value, str):
        return False
    if key == "persona_id":
        return bool(re.fullmatch(PERSONA_ID_PATTERN, value))
    try:
        parse_mapping_candidate_id(value)
    except (TypeError, ValueError):
        return False
    return True


def _count_protected_objects(node: Any, keys: set[str]) -> int:
    """递归统计携带受保护逐条标识的对象数。"""
    total = 0
    if isinstance(node, dict):
        hit = set()
        for key, value in node.items():
            if not isinstance(key, str) or key not in PROTECTED_RECORD_KEYS:
                continue
            if key in SHAPED_KEYS and not is_dataset_identifier(key, value):
                continue
            hit.add(key)
        if hit:
            total += 1
            keys |= hit
        for value in node.values():
            total += _count_protected_objects(value, keys)
    elif isinstance(node, list):
        for value in node:
            total += _count_protected_objects(value, keys)
    return total


def _as_json(text: str) -> Any | None:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _as_csv_rows(text: str) -> list[dict[str, Any]] | None:
    """严格识别 CSV/TSV：首行必须是一组非空、无空白的裸字段名，且至少一个受保护。

    宽松一点就会把源码首行也当成表头——那是误报的主要来源。识别成功后交给统一的
    对象计数路径，CSV 不单独实现一套判据。
    """
    first = text.split("\n", 1)[0].strip()
    if not first:
        return None
    for delimiter in (",", "\t"):
        if delimiter not in first:
            continue
        columns = [c.strip() for c in first.split(delimiter)]
        if len(columns) < 2 or not all(columns):
            continue
        if any(any(ch.isspace() for ch in c) for c in columns):
            continue
        if not PROTECTED_RECORD_KEYS & set(columns):
            continue
        return list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
    return None


def _as_yaml(text: str) -> Any | None:
    try:
        loaded = yaml.safe_load(text)
    except Exception:
        return None
    return loaded if isinstance(loaded, (dict, list)) else None


def _as_structured_document(text: str) -> Any | None:
    """依次尝试三种解析。**顺序固定**：JSON 最严，YAML 最宽，宽的放最后。"""
    document = _as_json(text)
    if document is not None:
        return document
    rows = _as_csv_rows(text)
    if rows is not None:
        return rows
    return _as_yaml(text)


def scan_entries(entries: Iterable[tuple[str, bytes]]) -> list[Finding]:
    """纯检测：吃 `(path, bytes)`，吐 `Finding`。不碰文件系统，也不碰 Git。"""
    findings: list[Finding] = []
    for path, raw in entries:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue    # 不是文本，装不下结构化逐条记录

        document = _as_structured_document(text)
        if document is None:
            continue

        keys: set[str] = set()
        count = _count_protected_objects(document, keys)
        if count:
            findings.append(Finding(path=path, keys=tuple(sorted(keys)),
                                    object_count=count))
    return sorted(findings, key=lambda f: f.path)


def tracked_entries(root: Path | str) -> list[tuple[str, bytes]]:
    """枚举 Git tracked universe 并读回字节。取不到就抛，**不返回空列表**。

    索引里存在但工作区已删除的路径直接跳过：不存在的内容不可能泄漏。
    """
    root = Path(root)
    try:
        proc = subprocess.run(["git", "ls-files", "-z"], cwd=root,
                              capture_output=True)
    except OSError as exc:
        raise TrackedUniverseUnavailable(
            f"无法在 {root.name} 下调用 git：{type(exc).__name__}") from None
    if proc.returncode != 0:
        raise TrackedUniverseUnavailable(
            f"git ls-files 在 {root.name} 下返回 {proc.returncode}；"
            f"取不到 tracked universe 时门禁必须失败关闭，不得当作「没有命中」")

    entries: list[tuple[str, bytes]] = []
    for chunk in proc.stdout.split(b"\0"):
        if not chunk:
            continue
        rel = chunk.decode("utf-8", errors="surrogateescape")
        candidate = root / rel
        if not candidate.is_file():
            continue
        entries.append((rel, candidate.read_bytes()))
    return entries


def assert_no_prohibited_tracked_content(root: Path | str) -> None:
    """生产接线：枚举 tracked universe → 调检测器 → 命中即抛。

    把下面那次 `scan_entries()` 调用删掉，`test_synthetic_repository_with_injected_
    prohibited_asset_is_rejected` 立刻转红——这正是 `#69` 要求的接线反证。
    """
    findings = scan_entries(tracked_entries(root))
    if not findings:
        return
    lines = "\n".join(
        f"  {f.path}  keys={list(f.keys)}  objects={f.object_count}"
        for f in findings)
    raise ProhibitedTrackedContent(
        "tracked 内容里出现受保护的逐条标识键：\n" + lines +
        "\n\n真实逐条标识不得作为普通版本库资产存在。请把资产移出版本控制、"
        "登记进 private_asset_registry.json，并让消费者改从私有路径读取（#69 A1）。")
