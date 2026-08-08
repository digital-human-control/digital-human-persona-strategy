"""`legacy_rules` 必须只有一个模块实例（`#6B-1`）。

## 要消除的是遗留加载路径，不是"让代码更漂亮"

```python
spec = importlib.util.spec_from_file_location("legacy_rules", LEGACY_PATH)
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
```

这三行来自 `aaae20e`（2026-07-25 初次导入 A1.5 流水线），是外部脚本时代"按文件路径
加载同目录模块"的产物；代码成为包之后从未复审。后果是同一个 `.py` 在内存里存在
**两个互不相同的模块对象**：包导入一份，按路径加载又一份。

它已经造成过一次真实事故：`monkeypatch.setattr(legacy, ...)` 打到了未被使用的那一份，
测试安静地什么都没测到（`test_lexicon_injection.py` 里留有该记录）。

## 不变式是"没有第二条加载路径"，不是"import 不做 I/O"

正常包导入本来就会读 `.py` 或 `.pyc`。把不变式写成"导入不产生 I/O"，要么永远为假，
要么只能靠白名单糊过去——两种都不是证明。**能证伪的三条**是：

1. 对象同一性：`pipeline.legacy is legacy_rules`；
2. 内存里 `__file__` 指向 `legacy_rules.py` 的模块对象**恰好一个**；
3. 受控模块源码中不存在 `spec_from_file_location` / `module_from_spec` / `exec_module`。

第三条防的是"换个写法再加载一遍"——只测同一性挡不住把 `spec_from_file_location`
换成 `SourceFileLoader` 重来一次。

## 本步只改加载方式

不碰 stale A1 锚（`#6B-2`）、CLI 名（`#6B-3`）、provenance（`#6B-3`）、version 字段、
manifest、serializer。**四个字节锚任何一个变化，就不是行为保持 PR，必须停下找原因。**
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

import evaluation.characterbench as cb_package
from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing import legacy_rules

_CB = Path(cb_package.__file__).parent
_LEGACY_PATH = (_CB / "preprocessing" / "legacy_rules.py").resolve()
_PIPELINE_PATH = _CB / "preprocessing" / "characterbench_pipeline.py"
_GUARDED = (_PIPELINE_PATH, _CB / "preprocessing" / "legacy_rules.py")

#: 第二条加载路径的三种形态。**换写法也算**——这三个名字合起来覆盖
#: `importlib.util` 手工装载模块的标准做法。
_SECOND_LOADER_CALLS = ("spec_from_file_location", "module_from_spec", "exec_module",
                        "SourceFileLoader", "load_module")

#: 实测冻结：pipeline 经 `legacy.X` **属性访问**消费 15 个符号。
#: 数量参与断言，**新增/删除消费点会转红并要求重新确认**，而不是安静通过。
#:
#: 还有第 16 个引用——`legacy.ClassificationLexicon`——只出现在**字符串类型标注**里，
#: 在 AST 上是 `Constant` 不是 `Attribute`，属性扫描看不见它。用 grep 数会得到 16，
#: 用 AST 数会得到 15：**两种口径都对，但必须知道差在哪**，否则下次有人"修正"这个
#: 数字时会把一条真实引用抹掉。下面 `test_string_annotation_reference` 单独钉住它。
EXPECTED_CONSUMED_SYMBOLS = 15

#: 只在字符串标注里出现的引用。
STRING_ANNOTATION_REFERENCES = ("ClassificationLexicon",)


def _consumed_symbols() -> set[str]:
    """从 pipeline 源码里现算 `legacy.X` 的集合，不写死清单。

    写死清单会在有人新增消费点时安静过期；现算 + 冻结数量，两者一起才既不过期
    也不会悄悄扩张。
    """
    tree = ast.parse(_PIPELINE_PATH.read_text(encoding="utf-8"))
    return {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "legacy"}


# ------------------------------------------------------------ 1 · 对象同一性


def test_pipeline_uses_the_package_imported_legacy_module():
    """**核心断言。** pipeline 里的 `legacy` 必须就是包导入的那个模块对象。

    不是"内容相同"、不是"行为一致"——是同一个对象。只有同一性成立，
    `monkeypatch`、`isinstance`、模块级状态才在两侧指向同一处。
    """
    assert pipeline.legacy is legacy_rules, (
        "pipeline.legacy 与包导入的 legacy_rules 不是同一个模块对象；"
        "说明仍存在第二条加载路径")


def test_exactly_one_legacy_rules_module_object_exists():
    """内存里 `__file__` 指向 `legacy_rules.py` 的模块对象**恰好一个**。

    只查 `sys.modules` 不够：`module_from_spec` 造出来的模块**不会**注册进
    `sys.modules`，它只挂在 pipeline 的一个全局名上。所以要把 `pipeline.legacy`
    一并纳入统计。
    """
    seen = {}
    for mod in list(sys.modules.values()) + [pipeline.legacy]:
        f = getattr(mod, "__file__", None)
        if f and Path(f).resolve() == _LEGACY_PATH:
            seen[id(mod)] = getattr(mod, "__name__", "<unnamed>")
    assert len(seen) == 1, f"存在 {len(seen)} 个 legacy_rules 模块对象：{sorted(seen.values())}"


# ------------------------------------------------------------ 2 · 没有第二条加载路径


@pytest.mark.parametrize("path", _GUARDED, ids=lambda p: p.name)
def test_no_manual_module_loading_call_remains(path):
    """受控模块里不得再出现手工装载模块的调用。

    同一性断言挡不住"换个写法再加载一遍"；这条是结构层的兜底。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    hits = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            fn = n.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
            if name in _SECOND_LOADER_CALLS:
                hits.append(f"{path.name}:{n.lineno} {name}()")
    assert not hits, f"仍存在手工装载模块的调用：{hits}"


def test_pipeline_does_not_import_importlib():
    """`importlib` 的唯一用途就是那条遗留加载路径，随之移除。

    留着未使用的 import 会让下一个人以为这里还需要动态加载能力。
    """
    tree = ast.parse(_PIPELINE_PATH.read_text(encoding="utf-8"))
    bad = [n.lineno for n in ast.walk(tree)
           if (isinstance(n, ast.Import) and any(a.name.split(".")[0] == "importlib" for a in n.names))
           or (isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "importlib")]
    assert not bad, f"characterbench_pipeline.py 仍导入 importlib（行 {bad}）"


# ------------------------------------------------------------ 3 · 16 个消费点仍可用


def test_all_consumed_symbols_exist_on_the_package_module():
    """16 个 `legacy.*` 消费点在包导入的模块上必须全部可用。

    这条现在就该是绿的——它守的是迁移**不丢符号**，不是迁移已完成。
    """
    consumed = _consumed_symbols()
    assert len(consumed) == EXPECTED_CONSUMED_SYMBOLS, (
        f"消费点数量变了：{len(consumed)}（冻结 {EXPECTED_CONSUMED_SYMBOLS}）；"
        f"新增或删除消费点需要重新确认本步范围：{sorted(consumed)}")
    missing = sorted(s for s in consumed if not hasattr(legacy_rules, s))
    assert not missing, f"包导入的 legacy_rules 缺少这些被消费的符号：{missing}"


def test_string_annotation_reference_also_resolves_on_the_package_module():
    """字符串标注里的 `legacy.ClassificationLexicon` 同样必须在包模块上可解析。

    它是 AST 属性扫描的盲区：类型标注写成字符串后，静态扫描只看到一个 `Constant`。
    单独钉住它，免得"消费点只有 15 个"这个结论被当成"只有 15 处引用"。
    """
    src = _PIPELINE_PATH.read_text(encoding="utf-8")
    for name in STRING_ANNOTATION_REFERENCES:
        assert f'"legacy.{name}"' in src or f"'legacy.{name}'" in src, \
            f"字符串标注 legacy.{name} 不见了——若确已移除，请同步更新本清单"
        assert hasattr(legacy_rules, name), f"包导入的 legacy_rules 缺少 {name}"


def test_consumed_symbols_are_the_same_objects_on_both_sides():
    """逐个符号的对象同一性——比"两边都有这个名字"强。

    两个模块实例里的 `MEDIA_RE` 是两个不同的编译结果；名字都在，对象不同。
    """
    diff = sorted(s for s in _consumed_symbols()
                  if getattr(pipeline.legacy, s, None) is not getattr(legacy_rules, s, object()))
    assert not diff, f"这些符号在两侧不是同一个对象：{diff}"


# ------------------------------------------------------------ 4 · 行为后果


def test_monkeypatching_the_package_module_reaches_the_pipeline(monkeypatch):
    """**这条是整件事的意义所在。**

    双实例时代必须 patch `pipeline.legacy` 才生效，patch 普通导入的那份完全不起作用——
    而后者恰恰是所有人下意识会写的形式，于是测试安静地什么都没测到。单实例之后，
    patch 普通导入的模块必须直接生效。
    """
    called: list[str] = []
    real = legacy_rules.normalize_text

    def spy(value):
        called.append("hit")
        return real(value)

    monkeypatch.setattr(legacy_rules, "normalize_text", spy)
    pipeline.normalize_text("合成文本")
    assert called, ("patch 普通导入的 legacy_rules 没有影响 pipeline；"
                    "说明 pipeline 用的是另一个模块对象")
