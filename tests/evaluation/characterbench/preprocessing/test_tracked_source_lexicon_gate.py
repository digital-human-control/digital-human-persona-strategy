"""tracked source 的词表门禁（`#6A`）。

## 为什么不能只查旧变量名

只断言 `KNOWN_IP_NAMES` 之类不再出现，等于只挡住"原样搬回来"。换个名字重写一套：

```python
SPECIAL_NAMES = {...}          # 旧变量名门禁全绿
```

因此本门禁扫的是**结构形状**：受控模块里任何"专名形状字符串集合"都必须落在**已登记
的精确 AST 结构**上，未登记即 RED。

## 但纯形状不可判定——所以要先做隐私交集判定

实测受控模块里还有 **8 处**专名形状集合，形状上与词表成员**无法区分**。它们不是词表：

```text
MEDIA_PATTERNS                作品来源正则模式
classification_provenance ×4  evidence 判据词汇（作品名 / 机构 / 角色类型词）
detect_structured_conflicts   源数据的字段名（别名键）
write_review_csv ×2           CSV 列名 schema
```

用**隐私判定口径**（protected identifier 集合，不是"看起来像专名"）实测：
**8 处与 protected 的交集全部为 0。**

因此它们被正式判定为**合法的语义/结构词汇，可以继续留在 tracked Python**——
不是临时私有债务，**也不是 `deferred_to: #6B`**。

> 这个区分是本轮实测得出的：
>
> - **身份/成员词表** —— `name in {...}`、`KNOWN_*`、8 个 subtype override，
>   回答「这个具体角色是谁 / 属于哪个集合」→ 必须外置到私有 `classification_lexicon`；
> - **语义判据词汇** —— `any(x in profile_text for x in (...))`，
>   回答「文本里出现了什么语义线索」→ 性质接近 `_KEYWORD_TABLE`，不因"看起来像专名"
>   就认定为隐私词表。
>
> 交集若不为 0，命中的 literal 必须在 `#6A` 外置，不得借"semantic vocabulary"之名豁免。

## 治理形状与既有机制一致

路径 + 符号 + AST 节点类型 + 内容指纹 —— 与 `#47` 的 `_GUARDED_MODULES`、
隐私扫描器的 `watched_symbols`、`_KEYWORD_TABLE` 的语义碰撞裁定是同一套模型，
不新发明第四种机制。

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

#: 已登记的非词表结构。**新增第 9 处同形结构、结构移到别的函数、literal 增删改，
#: 三种都会让下面的断言转红。**
REGISTERED = {
    # legacy_rules.py
    "8a8a74441ba9443f": ("legacy_rules.py", "MEDIA_PATTERNS",
                         "semantic_evidence_vocabulary"),
    "1d05108083290deb": ("legacy_rules.py", "detect_structured_conflicts",
                         "source_field_keys"),
    # characterbench_pipeline.py · classification_provenance 的四组 evidence 判据
    "2c2fc290fe9d1b57": ("characterbench_pipeline.py", "classification_provenance",
                         "semantic_evidence_vocabulary"),
    "e00517c23eafa759": ("characterbench_pipeline.py", "classification_provenance",
                         "semantic_evidence_vocabulary"),
    "3e8654473e24e537": ("characterbench_pipeline.py", "classification_provenance",
                         "semantic_evidence_vocabulary"),
    "4f8993f07a453ce7": ("characterbench_pipeline.py", "classification_provenance",
                         "semantic_evidence_vocabulary"),
    # CSV 列名 schema，不是词汇
    "74879b190e08ee11": ("characterbench_pipeline.py", "write_review_csv",
                         "artifact_column_schema"),
    "62d5e92f7bb87c52": ("characterbench_pipeline.py", "write_review_csv",
                         "artifact_column_schema"),
}

_REGEX_META = r"|\()[]{}?*+^$."


def _looks_like_proper_noun(s: str) -> bool:
    """专名形状：短、无空白、无正则元字符。**只描述形状，不判断是不是真名。**"""
    return bool(s) and len(s) <= 8 and not any(c.isspace() for c in s) \
        and not any(c in s for c in _REGEX_META)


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


def _fingerprint(rel: str, symbol: str, node: ast.AST, strs: list[str]) -> str:
    """内容指纹。literal 参与哈希输入，**但从不出现在任何输出里**。"""
    parts = [rel, symbol, type(node).__name__] + sorted(strs)
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def scan_proper_noun_collections(path: Path) -> list[dict]:
    rel = path.name
    tree = ast.parse(path.read_text(encoding="utf-8"))
    owner = _top_level_owner(tree)
    found = []
    for n in ast.walk(tree):
        if not isinstance(n, (ast.Set, ast.List, ast.Tuple)):
            continue
        strs = [e.value for e in n.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        if len(strs) < 3 or len(strs) != len(n.elts):
            continue
        if not any(_looks_like_proper_noun(x) for x in strs):
            continue
        sym = owner.get(n.lineno, "<module>")
        found.append({"path": rel, "symbol": sym, "line": n.lineno,
                      "count": len(strs),
                      "fingerprint": _fingerprint(rel, sym, n, strs)})
    return found


# ------------------------------------------------------------ 形状门禁


def test_every_proper_noun_collection_is_registered():
    """未登记的专名形状集合一律 RED——包括"换个变量名重写一套"。"""
    unregistered = [f for p in _GUARDED for f in scan_proper_noun_collections(p)
                    if f["fingerprint"] not in REGISTERED]
    assert not unregistered, (
        "受控模块出现未登记的专名形状集合：\n" + "\n".join(
            f"  {f['path']}:{f['line']}  symbol={f['symbol']}  count={f['count']}  "
            f"fingerprint={f['fingerprint']}" for f in unregistered) +
        "\n\n若确属合法语义词汇，须先用隐私判定口径确认与 protected identifier 交集为 0，"
        "再显式登记进 REGISTERED；若含 protected identifier，必须外置到私有词表（#6A）。")


def test_registered_structures_still_exist_and_have_not_moved():
    """登记项消失或漂移到别的函数同样 RED。

    符号名参与指纹，所以"整块搬到另一个函数"会表现为登记项缺失 + 新增未登记项。
    """
    seen = {f["fingerprint"] for p in _GUARDED for f in scan_proper_noun_collections(p)}
    missing = {fp: meta for fp, meta in REGISTERED.items() if fp not in seen}
    assert not missing, (
        "已登记结构消失或发生漂移：\n" + "\n".join(
            f"  {m[0]}  symbol={m[1]}  category={m[2]}  fingerprint={fp}"
            for fp, m in missing.items()))


def test_all_registered_categories_are_known():
    known = {"semantic_evidence_vocabulary", "source_field_keys", "artifact_column_schema"}
    assert {m[2] for m in REGISTERED.values()} <= known


# ------------------------------------------------------------ 旧形态门禁


@pytest.mark.parametrize("name", ["KNOWN_IP_NAMES", "KNOWN_REAL_OR_HISTORICAL_NAMES",
                                  "KNOWN_NON_HUMAN_NAMES"])
def test_old_known_sets_are_gone_without_deprecated_alias(name):
    """一次删干净，**不留兼容 alias**。

    留 `KNOWN_IP_NAMES = lexicon.group(...)` 这类兼容层，等于继续提供"从源码全局取
    词表"的入口，双来源就此重新出现。
    """
    tree = ast.parse(_LEGACY.read_text(encoding="utf-8"))
    defined = [n for n in ast.walk(tree)
               if isinstance(n, ast.Assign) and any(
                   isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    assert not defined, f"{name} 在 legacy_rules.py 重新出现（行 {[n.lineno for n in defined]}）"


def test_pipeline_no_longer_reaches_into_legacy_for_name_lists():
    tree = ast.parse(_PIPELINE.read_text(encoding="utf-8"))
    bad = [n.lineno for n in ast.walk(tree)
           if isinstance(n, ast.Attribute) and n.attr.startswith("KNOWN_")
           and isinstance(n.value, ast.Name) and n.value.id == "legacy"]
    assert not bad, f"characterbench_pipeline.py 仍引用 legacy.KNOWN_*（行 {bad}）"


def test_classify_character_has_no_inline_name_membership_literal():
    """`classify_character()` 里不得再有针对 `name` 的字符串集合/等值比较。

    8 个 non-human subtype override 就是以这种形态藏在函数体里的——它们不决定
    `main_category`，只细分 `sub_category`，因此当初没有被"三个 KNOWN_*"的口径覆盖。
    """
    tree = ast.parse(_LEGACY.read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "classify_character")
    bad = []
    for c in ast.walk(fn):
        if isinstance(c, ast.Compare) and isinstance(c.left, ast.Name) and c.left.id == "name":
            for op, comp in zip(c.ops, c.comparators):
                if isinstance(op, ast.In) and isinstance(comp, (ast.Set, ast.List, ast.Tuple)):
                    bad.append((c.lineno, "in <literal-collection>"))
                elif isinstance(op, ast.Eq) and isinstance(comp, ast.Constant):
                    bad.append((c.lineno, "== <literal>"))
    assert not bad, f"classify_character() 出现内联 name membership：{bad}"


def test_failure_messages_never_print_literals():
    """门禁自身的报告纪律：扫描结果里不得携带 literal 正文。"""
    for p in _GUARDED:
        for f in scan_proper_noun_collections(p):
            assert set(f) == {"path", "symbol", "line", "count", "fingerprint"}
