"""动态导入与一等函数写盘的绕过面（`#47`）。

## 这不是「又发现几处漏报」

`#40` 评审末期对门禁做绕过面测绘，实测九种形式全部穿过。它们分两类，**严重度不同**：

### A 类：判定随输出文件名拼写翻转（4 条）

```python
__import__("io").open(f, "w")
m = __import__("io");            m.open(f, "w")
importlib.import_module("io").open(f, "w")
alias = io;                      alias.open(f, "w")
```

这四条在 AST 上与 `path.open(mode)` 完全同形，于是 `classify_open_call()` 走
`mode_index = 0`，**把第一个位置参数（文件名）当成 mode 去解析**：

| | `open("out.json", "w")` | `open("warnings.json", "w")` |
|---|---|---|
| 判定 | 静默放行 | `text_write_unpinned` |

文件名含 `w`/`a`/`x`/`+` 就报警（结论碰巧是红的，**但理由完全错误**），不含就放行。
**同一段危险代码的判定取决于输出文件叫什么名字**——这比漏报更坏，它让门禁给出的
红/绿本身失去意义。因此 A 类的每一条都参数化两种文件名，锁死「判定不随文件名变化」。

### B 类：无条件静默放行（5 条）

```python
getattr(io, "open")("out.json", "w")
W = {"t": open};      W["t"]("out.json", "w")
W = [open];           W[0]("out.json", "w")
class C: o = io.open; C.o("out.json", "w")
w = deco(io.open);    w("out.json", "w")
```

`_forbidden_form()` 只处理 `ast.Name` 与 `ast.Attribute(value=ast.Name)` 两种 func 形状，
其余一律落到「不是 open 调用，不归本门禁管」。

**B 类不在调用点拦，在取值点拦。** `W["t"](...)` 这个调用节点静态上什么都不是；
真正可判定的事实发生在更早一步——`open` 或 `<receiver>.open` **作为值**被存进容器、
当实参传出、赋给类属性。那一步是语法上确定的，拦它才不需要解析运行时容器内容。

## 为什么不是纯假想

受控模块之一 `characterbench_pipeline.py` 里动态导入仍是活的惯用法
（`__import__("random").Random(seed)`），只是目前没落到 `open` 上。任何一次
「顺手把写盘也改成动态导入」的重构都会无声穿过。

`importlib.util.spec_from_file_location(...)` 曾是这里的第二个例子，已由 `#6B-1`
移除。**删它之前核对过上面那个例子仍然存在**——否则删掉唯一的活例子，就等于把这条
门禁的存在理由悄悄抽空，而门禁本身还留在那里。

## 边界（`#47` 非目标，不在本文件断言）

```python
getattr(obj, name)(...)      # name 为运行时变量
registry[key](...)           # key 为运行时变量
factory().open(...)          # 返回值类型静态不可知
```

门禁对这类形式的正确行为是 **fail-closed**（判为不可判定并拒绝），不是试图解析。
`factory().open(...)` 恰好被 A 类的 receiver 规则覆盖；另两条靠取值点规则覆盖到
它们能被覆盖的那一部分，剩余部分明确不承诺。
"""
from __future__ import annotations

import ast

import pytest

from gate_analysis import (
    OpenCallVerdict,
    analyse_module,
    scan_module_open_usage,
)

#: A 类必须在这两个文件名下给出**相同**判定。`out.json` 不含 `w/a/x/+`，
#: `warnings.json` 含 `w` 和 `a`——旧实现对二者给出不同结论。
_FILENAMES = ("out.json", "warnings.json")


def verdicts(src: str) -> set[OpenCallVerdict]:
    tree = ast.parse(src)
    return {f.verdict for f in scan_module_open_usage(tree, analyse_module(tree))}


def assert_rejected(src: str) -> None:
    assert OpenCallVerdict.FORBIDDEN_FORM in verdicts(src), src


# ------------------------------------------------------------------ A 类 4 条


@pytest.mark.parametrize("filename", _FILENAMES)
def test_a1_dunder_import_receiver(filename):
    """`__import__("io").open(...)`：receiver 是 `ast.Call`，静态不可信。"""
    assert_rejected(f'__import__("io").open("{filename}", "w")')


@pytest.mark.parametrize("filename", _FILENAMES)
def test_a2_dunder_import_bound_to_name(filename):
    """`m = __import__("io")` 之后 `m.open(...)`：receiver 名绑定到模块对象。"""
    assert_rejected(f'm = __import__("io")\nm.open("{filename}", "w")')


@pytest.mark.parametrize("filename", _FILENAMES)
def test_a3_importlib_import_module_receiver(filename):
    """`importlib.import_module("io").open(...)`：同 A1，receiver 是调用结果。"""
    assert_rejected(
        f'import importlib\nimportlib.import_module("io").open("{filename}", "w")')


@pytest.mark.parametrize("filename", _FILENAMES)
def test_a4_module_object_aliased_by_assignment(filename):
    """`alias = io` 之后 `alias.open(...)`：导入名经一次赋值换了个马甲。"""
    assert_rejected(f'import io\nalias = io\nalias.open("{filename}", "w")')


@pytest.mark.parametrize("filename", _FILENAMES)
def test_a4b_alias_chain(filename):
    """马甲可以套两层。别名解析必须做到不动点，不能只跑一轮。"""
    assert_rejected(f'import io\na = io\nb = a\nb.open("{filename}", "w")')


def test_a_class_verdict_does_not_depend_on_filename():
    """A 类的核心断言：**同一段代码，换文件名不得改变判定。**

    旧实现对 `out.json` 与 `warnings.json` 给出两种不同结论，因为它把文件名
    当成了 mode。这条把「结论与文件名无关」本身钉成合同——即使将来判据再变，
    也不允许退回按文件名拼写下结论。
    """
    forms = (
        '__import__("io").open({f!r}, "w")',
        'm = __import__("io")\nm.open({f!r}, "w")',
        'import importlib\nimportlib.import_module("io").open({f!r}, "w")',
        'import io\nalias = io\nalias.open({f!r}, "w")',
    )
    for form in forms:
        got = {fn: verdicts(form.format(f=fn)) for fn in _FILENAMES}
        assert got[_FILENAMES[0]] == got[_FILENAMES[1]], (form, got)


# ------------------------------------------------------------------ B 类 5 条


def test_b1_getattr_with_literal_open():
    """`getattr(io, "open")` 与 `io.open` 语义相同，只是绕过了 `ast.Attribute`。

    属性名是**字面量**时静态完全可判定，没有理由放过。属性名为运行时变量时
    属于 `#47` 非目标，不在此断言。
    """
    assert_rejected('import io\ngetattr(io, "open")("out.json", "w")')


def test_b2_open_stored_in_dict():
    """`W = {"t": open}`：拦在取值点，不在 `W["t"](...)` 调用点。"""
    assert_rejected('W = {"t": open}\nW["t"]("out.json", "w")')


def test_b3_open_stored_in_list():
    assert_rejected('W = [open]\nW[0]("out.json", "w")')


def test_b4_open_as_class_attribute():
    assert_rejected('import io\nclass C:\n    o = io.open\nC.o("out.json", "w")')


def test_b5_open_passed_to_decorator():
    """`w = deco(io.open)`：`io.open` 作为实参传出，之后指向哪里静态不可知。"""
    assert_rejected('import io\nw = deco(io.open)\nw("out.json", "w")')


@pytest.mark.parametrize("src", [
    'f(open)',                                  # 直接当实参
    'import io\nf(io.open)',
    'handlers = (open,)',                       # 元组
    'handlers = {open}',                        # 集合
    'x = open',                                 # 裸赋值
    'import io\nx = io.open',
    'return_value = [open][0]',
    'def g():\n    return open',                # 从函数返回出去
    'lambda: open',
])
def test_open_used_as_a_value_is_rejected(src):
    """取值点规则的完整面：**非调用位出现 `open` / `X.open` 一律拒绝。**

    一旦它被当成值传出去，后面无论存进哪种容器、包几层装饰器，静态都追不动了。
    唯一可判定的时刻就是它离开调用位的那一刻。
    """
    assert_rejected(src)


# ------------------------------------------------ 回归基线：不要改坏已有能力


def test_try_except_import_alias_still_rejected():
    """`#40` 已经拦住的那条。`ast.walk` 不受嵌套深度影响，别在重构里丢掉。"""
    assert_rejected(
        'try:\n'
        '    from custom_io import open\n'
        'except ImportError:\n'
        '    pass\n'
        'open("out.json", "w")')


@pytest.mark.parametrize("src", [
    'path.open("w", encoding="utf-8", newline="")',
    'csv_path.open("w", encoding="utf-8", newline="")',
    'path.open("w", newline="\\n")',
])
def test_legitimate_bound_path_open_still_ok(src):
    """**误报会让门禁一开就红，等于没有。**

    三个受控模块里全部 open 调用点的 receiver 都是 `path`（函数形参）与
    `csv_path`（局部变量）。收紧 receiver 判据之后，这些普通局部名仍必须放行。
    """
    assert OpenCallVerdict.FORBIDDEN_FORM not in verdicts(src), src
    assert OpenCallVerdict.OK in verdicts(src), src


def test_stdlib_imports_do_not_poison_local_receivers():
    """模块顶部有一堆 stdlib 导入时，局部变量上的 `.open(...)` 仍要放行。"""
    src = ('import csv\nimport json\nimport io\nfrom pathlib import Path\n'
           'csv_path.open("w", encoding="utf-8", newline="")')
    assert OpenCallVerdict.OK in verdicts(src)
    assert OpenCallVerdict.FORBIDDEN_FORM not in verdicts(src)


def test_calling_other_attributes_is_not_our_business():
    """只管 `open`。别的方法调用不该被顺手拖进来——那会让门禁范围失控。"""
    src = 'import io\nio.StringIO()\npath.mkdir(parents=True)\njson.dumps(x)'
    assert not verdicts(src) - {OpenCallVerdict.NOT_TEXT_WRITE}, verdicts(src)


# ------------------------------------------------------------ 反向变异对照
#
# 「受控模块零命中」这句话本身可以是**空转**的：如果扫描根本没走到那些调用点，
# 结果同样是零。下面两条对照测试分别把判据往过紧和过松两个方向拨，证明零命中
# 是判据的结论，不是没看见。


#: 与 `test_artifact_io_gate.py` 的规则 3 同一套判据。`OK` 是**合规**的 open 调用，
#: 不算命中——把它算进来会让基线断言恒假。
_BAD = (OpenCallVerdict.TEXT_WRITE_UNPINNED,
        OpenCallVerdict.UNDECIDABLE,
        OpenCallVerdict.FORBIDDEN_FORM)


def _guarded_findings():
    """三个受控模块的不合规 findings，按模块名分组。"""
    out = {}
    for path in _artifact_io_gate_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        out[path.name] = [f for f in scan_module_open_usage(tree, analyse_module(tree))
                          if f.verdict in _BAD]
    return out


def _artifact_io_gate_modules():
    from pathlib import Path

    import evaluation.characterbench as cb_package

    d = Path(cb_package.__file__).parent
    return (d / "preprocessing" / "characterbench_pipeline.py",
            d / "preprocessing" / "legacy_rules.py",
            d / "mapping" / "run_layer1.py")


#: 受控模块里 open 调用点的真实 receiver 名（实测）：
#: `characterbench_pipeline.py:762/:786` 用 `path`，`run_layer1.py:249` 用 `csv_path`。
#: `legacy_rules.py` **一个 open 调用都没有**——它在本门禁下的「零命中」天生是
#: 空转的，真正约束它的是 `write_text` / `json.dump` 两条规则与共享 writer 正向断言。
_REAL_RECEIVERS = ("path", "csv_path")
_MODULES_WITH_OPEN_CALLS = ("characterbench_pipeline.py", "run_layer1.py")


def test_baseline_guarded_modules_are_clean():
    """基线：当前判据下三个受控模块零命中。"""
    assert all(not v for v in _guarded_findings().values()), _guarded_findings()


def test_over_tightening_lights_up_the_real_call_sites(monkeypatch):
    """**过紧方向**：把真实 receiver 名当成模块名，两个有 open 调用的模块必须转红。

    这条证明扫描确实抵达了 `characterbench_pipeline.py` 与 `run_layer1.py` 的
    open 调用点——否则无论判据怎么收紧都不会有输出，基线的零命中就毫无信息量。
    """
    import gate_analysis

    monkeypatch.setattr(
        gate_analysis, "_MODULE_LIKE_RECEIVERS",
        gate_analysis._MODULE_LIKE_RECEIVERS | frozenset(_REAL_RECEIVERS))

    found = _guarded_findings()
    for name in _MODULES_WITH_OPEN_CALLS:
        assert any(f.verdict is OpenCallVerdict.FORBIDDEN_FORM for f in found[name]), (
            f"{name} 在过紧判据下仍然零命中——说明扫描根本没到达它的 open 调用点，"
            f"基线的『零命中』是空转的。")


def test_loosening_the_receiver_rule_lets_class_a_escape(monkeypatch):
    """**过松方向**：还原 `#40` 的白名单式 receiver 判据，A 类必须重新逃逸。

    这条证明拦住 A 类的确实是新的 receiver 规则，而不是别处顺带生效。还原后
    `__import__("io").open(...)` 会退回按 `path.open(mode)` 解读——于是判定重新
    随文件名拼写翻转，这里把那个**具体症状**也一并断言，而不是只断言「漏了」。
    """
    import gate_analysis

    def old_rule(value, ctx):
        if not isinstance(value, ast.Name):
            return False                     # #40 的行为：非 Name receiver 一律放行
        if value.id in gate_analysis._MODULE_LIKE_RECEIVERS:
            return True
        return bool(ctx and value.id in ctx.imported_names)

    monkeypatch.setattr(gate_analysis, "_receiver_is_untrusted", old_rule)

    escaped = {fn: verdicts(f'__import__("io").open("{fn}", "w")') for fn in _FILENAMES}
    assert OpenCallVerdict.FORBIDDEN_FORM not in escaped["out.json"], escaped
    assert escaped["out.json"] != escaped["warnings.json"], (
        f"还原旧判据后两个文件名应当给出不同结论（这正是 #47 A 类的病症），"
        f"实际相同：{escaped}")
