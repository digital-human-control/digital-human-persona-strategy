"""tracked source 的人工决定门禁（`#6A` 第二簇）。

## 要挡的不是四个名字，是"源码里有内置人工决定"这件事

只断言 `MANUAL_CATEGORY_BY_INDEX` 不再出现，等于只挡住原样搬回来。换个名字重写一套：

```python
REVIEWER_CALLS = {15: "daily_life_character", 18: "fictional_character", ...}
```

旧名字门禁全绿。因此本门禁扫的是**结构形状**：

| 形状 | 为什么可疑 |
| --- | --- |
| 整数常量做键、≥3 项的 dict | 这正是 `{source_index: 裁决}` 的形状——用**位置**当身份 |
| ≥3 个取值落在裁决取值域里的集合/列表/dict 值 | 逐条裁决被硬编码进源码的直接特征 |

## 纯形状不可判定——所以同样先做取值判定再登记

实测受控模块里剩余 **4 处**同形结构，逐一核对后确认都不是人工裁决：

```text
VALID_CATEGORIES              分类取值域 schema enum
SCORE_LEVELS                  annotation_score 的四级语义（键是分数 1–4，不是记录行号）
_v10_mixed_sample             类别遍历顺序
make_mixed_generalization     类别遍历顺序
```

判据不是"看起来像不像"，而是：**它是否对某条具体记录作出判断**。四处都不是——
它们对任何输入都一样，与数据集里有哪些记录无关。因此正式登记为合法结构，
**不是临时私有债务**。

新增第 5 处、结构移到别的函数、登记项内容增删改，三种都会转红。

## 治理形状与既有机制一致

路径 + 符号 + AST 节点类型 + 内容指纹 —— 与 `#47` 的 `_GUARDED_MODULES`、隐私扫描器的
`watched_symbols`、第一簇的词表门禁是同一套模型，不新发明第五种机制。

**失败信息只报 path / symbol / category / count / fingerprint，永不打印 literal 正文。**
"""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest

import evaluation.characterbench as cb_package

_CB = Path(cb_package.__file__).parent
_LEGACY = _CB / "preprocessing" / "legacy_rules.py"
_PIPELINE = _CB / "preprocessing" / "characterbench_pipeline.py"
_GUARDED = (_LEGACY, _PIPELINE)

#: 裁决取值域。源码里出现 ≥3 个这里的取值，就有"逐条裁决被硬编码"的嫌疑。
_DECISION_VALUES = frozenset({
    "keep_existing", "daily_life_character", "fictional_character",
    "celebrity", "non_human_character",
    "approved", "rejected", "not_applicable",
})

#: 已登记的合法同形结构。登记依据是**取值判定**（它是否对某条具体记录作出判断），
#: 不是形状。
REGISTERED = {
    "c53f2fffe89ac108": ("characterbench_pipeline.py", "VALID_CATEGORIES",
                         "classification_value_domain"),
    "a9b4d563517fb6f1": ("characterbench_pipeline.py", "SCORE_LEVELS", "score_level_enum"),
    "3a1e58250169bc94": ("characterbench_pipeline.py", "_v10_mixed_sample",
                         "category_iteration_order"),
    "28516581cee2b7ca": ("legacy_rules.py", "make_mixed_generalization",
                         "category_iteration_order"),
}

#: 一次删干净，**不留兼容 alias**。留 `MANUAL_CATEGORY_BY_INDEX = _asset_backed_view(...)`
#: 这类兼容层，等于继续提供"从源码全局取人工决定"的入口，双来源就此重新出现。
REMOVED_SYMBOLS = (
    "MANUAL_CATEGORY_BY_INDEX",
    "MANUAL_QUALITY_REJECT_BY_INDEX",
    "MANUAL_CATEGORY_OVERRIDE_BY_INDEX",
    "QUALITY_APPROVAL_RATIONALE",
    "default_manual_review_decisions",
    "_approval_note",
)


def _top_level_owner(tree: ast.Module) -> dict[int, str]:
    m: dict[int, str] = {}
    for n in tree.body:
        name = getattr(n, "name", None) or (
            n.targets[0].id if isinstance(n, ast.Assign)
            and isinstance(n.targets[0], ast.Name) else None)
        if name:
            for ln in range(n.lineno, (n.end_lineno or n.lineno) + 1):
                m[ln] = name
    return m


def _fingerprint(rel: str, symbol: str, node: ast.AST, parts: list[str]) -> str:
    """内容指纹。literal 参与哈希输入，**但从不出现在任何输出里**。"""
    payload = [rel, symbol, type(node).__name__] + sorted(parts)
    return hashlib.sha256("\x1f".join(payload).encode("utf-8")).hexdigest()[:16]


def _constant_strings(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Dict):
        source = node.values
    elif isinstance(node, (ast.Set, ast.List, ast.Tuple)):
        source = node.elts
    else:
        return []
    return [e.value for e in source if isinstance(e, ast.Constant) and isinstance(e.value, str)]


def scan_decision_table_shapes(path: Path) -> list[dict]:
    rel = path.name
    tree = ast.parse(path.read_text(encoding="utf-8"))
    owner = _top_level_owner(tree)
    found: list[dict] = []
    for n in ast.walk(tree):
        shape = None
        parts: list[str] = []

        if isinstance(n, ast.Dict):
            keys = [k.value for k in n.keys if isinstance(k, ast.Constant)]
            ints = [k for k in keys if isinstance(k, int) and not isinstance(k, bool)]
            if len(ints) >= 3:
                shape = "integer_keyed_table"
                parts = [str(k) for k in keys] + _constant_strings(n)

        if shape is None and isinstance(n, (ast.Dict, ast.Set, ast.List, ast.Tuple)):
            strings = _constant_strings(n)
            if len([s for s in strings if s in _DECISION_VALUES]) >= 3:
                shape = "decision_valued_collection"
                parts = list(strings)

        if shape is None:
            continue
        sym = owner.get(n.lineno, "<module>")
        found.append({"path": rel, "symbol": sym, "line": n.lineno, "shape": shape,
                      "count": len(parts), "fingerprint": _fingerprint(rel, sym, n, parts)})
    return found


# ------------------------------------------------------------ 形状门禁


def test_every_decision_table_shape_is_registered():
    """未登记的裁决表形状一律 RED——包括"换个变量名重写一套"。"""
    unregistered = [f for p in _GUARDED for f in scan_decision_table_shapes(p)
                    if f["fingerprint"] not in REGISTERED]
    assert not unregistered, (
        "受控模块出现未登记的裁决表形状：\n" + "\n".join(
            f"  {f['path']}:{f['line']}  symbol={f['symbol']}  shape={f['shape']}  "
            f"count={f['count']}  fingerprint={f['fingerprint']}" for f in unregistered) +
        "\n\n若确属合法结构，须先确认它不对任何具体记录作出判断，再显式登记进 REGISTERED；"
        "若是逐条人工裁决，必须外置到私有决定资产（#6A）。")


def test_registered_structures_still_exist_and_have_not_moved():
    """登记项消失或漂移到别的函数同样 RED。

    符号名参与指纹，所以"整块搬到另一个函数"会表现为登记项缺失 + 新增未登记项。
    """
    seen = {f["fingerprint"] for p in _GUARDED for f in scan_decision_table_shapes(p)}
    missing = {fp: meta for fp, meta in REGISTERED.items() if fp not in seen}
    assert not missing, (
        "已登记结构消失或发生漂移：\n" + "\n".join(
            f"  {m[0]}  symbol={m[1]}  category={m[2]}  fingerprint={fp}"
            for fp, m in missing.items()))


def test_all_registered_categories_are_known():
    known = {"classification_value_domain", "score_level_enum", "category_iteration_order"}
    assert {m[2] for m in REGISTERED.values()} <= known


# ------------------------------------------------------------ 旧形态门禁


@pytest.mark.parametrize("name", REMOVED_SYMBOLS)
def test_embedded_decision_symbols_are_gone_without_alias(name):
    for path in _GUARDED:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        hits = []
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name:
                hits.append(n.lineno)
            if isinstance(n, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == name for t in n.targets):
                hits.append(n.lineno)
            if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) \
                    and n.target.id == name:
                hits.append(n.lineno)
        assert not hits, f"{name} 在 {path.name} 重新出现（行 {hits}）"


def test_no_function_advertises_a_default_decision():
    """函数名里不得再出现"默认决定"这一概念。

    `#6A` 要消灭的是 **embedded default 这个概念**，不只是三张 dict。一个叫
    `default_*decision*` 的函数即使内部改成读资产，名字仍在告诉调用方
    "不给资产也有默认值可用"。
    """
    bad = []
    for path in _GUARDED:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                lowered = n.name.lower()
                if "default" in lowered and "decision" in lowered:
                    bad.append(f"{path.name}:{n.lineno} {n.name}")
    assert not bad, f"出现暗示「内置默认决定」的函数：{bad}"


def test_materializer_has_no_default_asset_argument():
    """materializer 的 `asset` **不给默认值**。

    默认值就是一条 embedded fallback 的路：资产缺失时不该在裁决阶段悄悄用回内置常量，
    而该在加载阶段就失败。
    """
    tree = ast.parse(_PIPELINE.read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef)
              and n.name == "materialize_manual_review_decisions")
    assert not fn.args.defaults and not fn.args.kw_defaults, \
        "materialize_manual_review_decisions() 不得给参数默认值"


def test_failure_messages_never_print_literals():
    """门禁自身的报告纪律：扫描结果里不得携带 literal 正文。"""
    for p in _GUARDED:
        for f in scan_decision_table_shapes(p):
            assert set(f) == {"path", "symbol", "line", "shape", "count", "fingerprint"}
