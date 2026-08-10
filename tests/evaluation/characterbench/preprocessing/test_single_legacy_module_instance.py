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
3. 受控模块源码中不存在手工装载模块的调用（五类入口，见 `_SECOND_LOADER_CALLS`）。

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
from typing import get_type_hints

import pytest

import evaluation.characterbench as cb_package
from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing import legacy_rules

_CB = Path(cb_package.__file__).parent
_LEGACY_PATH = (_CB / "preprocessing" / "legacy_rules.py").resolve()
_PIPELINE_PATH = _CB / "preprocessing" / "characterbench_pipeline.py"
_GUARDED = (_PIPELINE_PATH, _CB / "preprocessing" / "legacy_rules.py")

#: 第二条加载路径的五类调用入口。**换写法也算**——这些名字合起来覆盖手工装载
#: 模块的常见做法；只挡 `spec_from_file_location` 一个是挡不住的。
_SECOND_LOADER_CALLS = ("spec_from_file_location", "module_from_spec", "exec_module",
                        "SourceFileLoader", "load_module")

# --------------------------------------------------------------------------
# 引用点的三个口径必须分开写，混用会产生"碰巧对上"的假验证
#
#     runtime attribute    15 distinct symbols  /  16 source occurrences
#     string annotation     1 distinct symbol   /   2 source occurrences
#     combined             16 distinct symbols  /  18 source occurrences
#
# **两个 16 含义完全不同却数值相同**：combined 的 16 是 distinct 符号数
# （15 + 1），而 runtime attribute 的 16 是出现次数——`legacy.daily_core_suitable`
# 在两处各出现一次，正好把 15 顶到 16。任何人按"引用位置"重数得到 16 会误以为
# 验证通过，实际数的是另一件事。四个数一起冻结，就是让这次巧合无法再藏住。
#
# grep 的三种口径同样各不相同，报数时必须写明用的哪条命令：
#     grep -o 'legacy\.[A-Za-z_]*' … | sort -u | wc -l  → 16（distinct 符号）
#     grep -c 'legacy\.'                                 → 17（命中行数）
#     裸子串计数                                          → 18（总出现次数）
# --------------------------------------------------------------------------

#: `legacy.X` 属性访问：distinct 符号数 / 源码出现次数。
EXPECTED_ATTRIBUTE_SYMBOLS = 15
EXPECTED_ATTRIBUTE_OCCURRENCES = 16

#: 字符串前向标注 `"legacy.X"`：AST 属性扫描的盲区（是 `Constant` 不是 `Attribute`）。
EXPECTED_ANNOTATION_SYMBOLS = frozenset({"ClassificationLexicon"})
EXPECTED_ANNOTATION_OCCURRENCES = 2

#: 合计口径由上面四个数派生，不另写字面量——两处字面量迟早会各自漂移。
EXPECTED_COMBINED_SYMBOLS = EXPECTED_ATTRIBUTE_SYMBOLS + len(EXPECTED_ANNOTATION_SYMBOLS)
EXPECTED_COMBINED_OCCURRENCES = (EXPECTED_ATTRIBUTE_OCCURRENCES
                                 + EXPECTED_ANNOTATION_OCCURRENCES)


def _attribute_references() -> list[str]:
    """从 pipeline 源码里现算 `legacy.X` 属性访问的**逐次出现**列表，不写死清单。

    返回 list 而不是 set：distinct 符号数与出现次数是两个要分别冻结的量，在源头
    去重会让后者永远数不出来——这次口径混淆的根源正是只留下了去重后的那个数。
    """
    tree = ast.parse(_PIPELINE_PATH.read_text(encoding="utf-8"))
    return [n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "legacy"]


def _annotation_references() -> list[tuple[str, str, str]]:
    """只扫**函数签名 annotation 节点**里的字符串前向引用 `"legacy.X"`。

    不做普通字符串搜索：docstring、注释、日志字面量里出现同样的文本会污染证明，
    让"标注还在"在标注其实已被删除时依然为真。

    返回 `(函数名, 形参名或 "return", 符号名)` 的逐次出现列表。消费者集合现算、
    不写死，理由与 `_attribute_references()` 相同：写死会在新增第三个标注消费者
    时安静过期。
    """
    tree = ast.parse(_PIPELINE_PATH.read_text(encoding="utf-8"))
    found: list[tuple[str, str, str]] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        args = fn.args
        slots = [(a.arg, a.annotation)
                 for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)
                 if a.annotation is not None]
        slots += [(a.arg, a.annotation) for a in (args.vararg, args.kwarg)
                  if a is not None and a.annotation is not None]
        if fn.returns is not None:
            slots.append(("return", fn.returns))
        for slot, node in slots:
            # 走整棵标注子树而不是只看顶层：`Optional["legacy.X"]` 这类嵌套形式
            # 同样是真实引用，只看顶层会把它数漏。
            found += [(fn.name, slot, sub.value.split(".", 1)[1])
                      for sub in ast.walk(node)
                      if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                      and sub.value.startswith("legacy.")]
    return found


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


# ------------------------------------------------------- 3 · 引用点：三个口径各自冻结


def test_all_attribute_symbols_exist_on_the_package_module():
    """15 个 distinct 运行时 `legacy.*` 属性符号在包导入的模块上必须全部可用。

    这条现在就该是绿的——它守的是迁移**不丢符号**，不是迁移已完成。

    distinct 数与出现次数**都**参与断言：只冻结前者时，把一处引用复制成两处不会
    转红，而那恰恰是需要重新确认范围的改动。
    """
    refs = _attribute_references()
    distinct = set(refs)
    assert len(distinct) == EXPECTED_ATTRIBUTE_SYMBOLS, (
        f"distinct 属性符号数变了：{len(distinct)}（冻结 {EXPECTED_ATTRIBUTE_SYMBOLS}）；"
        f"新增或删除消费符号需要重新确认本步范围：{sorted(distinct)}")
    assert len(refs) == EXPECTED_ATTRIBUTE_OCCURRENCES, (
        f"属性访问出现次数变了：{len(refs)}"
        f"（冻结 {EXPECTED_ATTRIBUTE_OCCURRENCES}）")
    missing = sorted(s for s in distinct if not hasattr(legacy_rules, s))
    assert not missing, f"包导入的 legacy_rules 缺少这些被消费的符号：{missing}"


def test_string_annotations_resolve_to_the_package_module_object():
    """字符串前向标注 `"legacy.X"` 的三层证明，三层都由本条自己守。

    1. **源码结构层** —— 函数签名里确实存在 2 处这样的 annotation occurrence；
    2. **符号集合层** —— 它们都指向唯一的 distinct symbol `ClassificationLexicon`；
    3. **运行时解析层** —— `get_type_hints()` 把它解析到**包导入的那个对象**。

    第 3 层才是这条门禁真正要证明的事。只做文本匹配（`'"legacy.X"' in src`）证不
    到它：标注被删掉、只在 docstring 里留下同样的文本，文本匹配依然为真。

    三种劣化各自都会让**本条**转红：标注消失 → 出现次数变 0；消费者增减 → 出现
    次数变；解析目标变化 → 恒等断言红。**不依赖** `EXPECTED_ATTRIBUTE_SYMBOLS`
    顺便转红——比如"标注改写成真实 import"目前确实会让那条红，但那是另一条不变
    式偶然帮的忙，借它挡住变化只是运气好，不该写成本条的设计承诺。

    注：`ClassificationLexicon` 由 `legacy_rules` **再导出**，本体定义在
    `private_assets` 里。断言的是对象恒等，再导出不影响结论。
    """
    refs = _annotation_references()
    assert len(refs) == EXPECTED_ANNOTATION_OCCURRENCES, (
        f"字符串标注出现次数变了：{len(refs)}"
        f"（冻结 {EXPECTED_ANNOTATION_OCCURRENCES}）；当前：{[(f, s) for f, s, _ in refs]}")
    symbols = {sym for _, _, sym in refs}
    assert symbols == set(EXPECTED_ANNOTATION_SYMBOLS), (
        f"字符串标注符号集合变了：{sorted(symbols)}"
        f"（冻结 {sorted(EXPECTED_ANNOTATION_SYMBOLS)}）")

    for func_name, slot, symbol in refs:
        func = getattr(pipeline, func_name, None)
        assert func is not None, (
            f"标注消费者 {func_name} 不是 pipeline 的模块级函数，运行时解析无法验证；"
            "若确已改成嵌套函数，本条需要重写而不是放行")
        hints = get_type_hints(func)
        assert slot in hints, f"{func_name} 的 {slot} 标注没能解析出类型"
        assert hints[slot] is getattr(legacy_rules, symbol), (
            f"{func_name}.{slot} 解析到的不是包导入 legacy_rules 上的 {symbol}")


def test_the_two_sixteens_are_not_the_same_quantity():
    """把三个口径的数值同时钉住，防止"碰巧对上"被当成验证通过。

    combined distinct symbols（16）与 runtime attribute occurrences（16）数值相
    同、含义完全不同。这条的意义不在数字本身，而在于**它们必须被同时写出来**：
    只报一个 16，读的人无从判断报的是哪一个，重数时也就无从发现自己数错了。
    """
    attr_refs = _attribute_references()
    ann_refs = _annotation_references()
    attr_symbols = set(attr_refs)
    ann_symbols = {sym for _, _, sym in ann_refs}

    overlap = sorted(attr_symbols & ann_symbols)
    assert not overlap, (
        f"这些符号同时以属性访问和字符串标注出现：{overlap}；"
        "两个集合不再互斥，合计 distinct 数不能再由两者相加得到，本条需要重写")

    combined_symbols = attr_symbols | ann_symbols
    assert len(combined_symbols) == EXPECTED_COMBINED_SYMBOLS, (
        f"combined distinct 符号数变了：{len(combined_symbols)}"
        f"（冻结 {EXPECTED_COMBINED_SYMBOLS}）")
    combined_occurrences = len(attr_refs) + len(ann_refs)
    assert combined_occurrences == EXPECTED_COMBINED_OCCURRENCES, (
        f"combined 出现次数变了：{combined_occurrences}"
        f"（冻结 {EXPECTED_COMBINED_OCCURRENCES}）")
    assert len(combined_symbols) != combined_occurrences, (
        "distinct 符号数与出现次数变得相等了——两个口径不再能靠数值区分，"
        "报数时必须显式写明是哪一个，本条注释需要相应重写")


def test_attribute_symbols_are_the_same_objects_on_both_sides():
    """逐个符号的对象同一性——比"两边都有这个名字"强。

    两个模块实例里的 `MEDIA_RE` 是两个不同的编译结果；名字都在，对象不同。
    """
    diff = sorted(s for s in set(_attribute_references())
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
