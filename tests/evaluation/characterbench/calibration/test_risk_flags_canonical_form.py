"""`#68` B2-B：`mapping_risk_flags` 的精确 canonical form 闭域（`#37` §7.2）。

本文件钉的命题是**构造与 `replace` 路径**级，不是「任何时刻内存里的 flags 一定规范」：

    `CalibrationRecord` 的构造路径（含 `dataclasses.replace()`，它会重跑
    `__post_init__`）只接受 §7.2 冻结的**四个 exact tuple**，其余一律拒绝。

为什么这次可以挂 `__post_init__`，而 B2-A 的严格整数门禁不行：`CalibrationRecord` 是
frozen，生产侧零构造后回写，`dataclasses.replace()` 会重新跑一遍 `__post_init__`；
`MappingCandidate` 则是 mutable 且 `_dedup()` 在构造之后明确回写。两者不同类。

**残留面（登记，不在本档修）：** `object.__setattr__` 仍能绕过 frozen 与 `__post_init__`
装进非规范 flags，且 B2-A 的 release boundary 门禁只走严格整数位、不看 flags。因此本档
**不**声称「任何时刻内存里的 flags 一定规范」。
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import textwrap

import pytest

from evaluation.characterbench.calibration.schema import (
    CANONICAL_RISK_FLAG_FORMS,
    CalibrationRecord,
)
from evaluation.characterbench.mapping import layer1_mapper


def _direct(record, **overrides) -> CalibrationRecord:
    """显式走 `CalibrationRecord(...)` 构造器，绕开 `pending_from_candidate()`。"""
    fields = {f.name: getattr(record, f.name) for f in dataclasses.fields(record)}
    fields.update(overrides)
    return CalibrationRecord(**fields)


@pytest.fixture
def mr0_record(make_candidate) -> CalibrationRecord:
    return CalibrationRecord.pending_from_candidate(
        make_candidate(
            mapping_risk_tier="MR0",
            mapping_risk_flags=["persona_resolution_pending"],
        ),
        batch="batch1",
        sampling_reason="canonical-form 用例",
    )


# --------------------------------------------------------------------------
# 1. 闭域本身：与生产实现的 append 顺序机械绑定
# --------------------------------------------------------------------------


def _emitted_flag_order(source: str | None = None) -> list[str]:
    """扫 `mapping_risk_tier()` 源码，按 `flags.append()` 的**源码顺序**收集字面量。

    只收集集合（`test_valid_risk_flags_matches_what_mapping_risk_tier_can_emit` 已经在做）
    不够：§7.2 冻结的第四种形式是有序 tuple，顺序本身就是合同。生产侧调换两条 append 的
    先后，集合断言不会红，而冻结的 tuple 会静默变成「逆序」。

    **`ast.walk()` 只负责「找全」，顺序由 `(lineno, col_offset)` 决定。** 官方文档对
    `walk()` 的合同是「以不确定的顺序递归产出」；CPython 的实现是 BFS，同父同层的兄弟
    节点确实保源码顺序，但**深度不同就会倒过来**。实测（CPython 3.13.5，一条 append 在
    双层 `if` 内、另一条在函数体顶层）：`ast.walk` 先产出源码里靠后的那条。生产侧当前
    两条 append 恰好同层，裸 `ast.walk` 的顺序才碰巧正确——那是巧合，不是性质，而这份
    扫描恰恰是拿来证明「顺序」的。深度不变这件事没有任何断言看着。
    `test_scan_recovers_source_order_across_nesting_depths` 把排序本身钉成可证伪的。
    """
    if source is None:
        source = inspect.getsource(layer1_mapper.mapping_risk_tier)
    tree = ast.parse(textwrap.dedent(source))
    calls: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "append"):
            continue
        if not (isinstance(func.value, ast.Name) and func.value.id == "flags"):
            continue
        calls.append(node)
    calls.sort(key=lambda call: (call.lineno, call.col_offset))
    order: list[str] = []
    for node in calls:
        for arg in node.args:
            assert isinstance(arg, ast.Constant) and isinstance(arg.value, str), (
                "flags.append() 的参数不再是字符串字面量，本扫描已失效，"
                "必须改扫描而不是删测试"
            )
            order.append(arg.value)
    return order


#: 两条 append 处在**不同嵌套深度**，且源码靠前的那条更深——这正是 BFS 会倒序的形状。
_NESTED_APPEND_SOURCE = """
def probe(c):
    flags = []
    if c.a:
        if c.b:
            flags.append("first_in_source")
    flags.append("second_in_source")
"""


def test_scan_recovers_source_order_across_nesting_depths():
    """扫描的顺序只能来自 `(lineno, col_offset)`，不能来自 `ast.walk()` 的产出顺序。

    去掉 `calls.sort(...)` 这条立刻红（生产源码那条**不会**红，因为两条 append 同层）。
    没有这条用例，「按源码顺序恢复 append 序列」就是一句只在当前嵌套形状下成立的断言。
    """
    assert _emitted_flag_order(_NESTED_APPEND_SOURCE) == [
        "first_in_source",
        "second_in_source",
    ]


def test_canonical_forms_are_derived_from_production_append_order():
    """闭域必须等于生产 append 顺序的**保序子序列**全集。

    这是 B2-B 的闭合断言，对应 B2-A 的 `test_case_table_equals_mechanical_closure`：
    §7.2 冻结的是一份手抄常量，若没有任何断言把它绑回生产实现，生产侧调换 append 顺序
    之后合同会静默变成描述「逆序」。
    """
    order = _emitted_flag_order()
    assert order, "没扫到任何 flags.append()，扫描已失效"
    assert len(order) == len(set(order)), "生产侧对同一个 flag append 了两次"

    expected = [()]
    expected += [(flag,) for flag in order]
    expected.append(tuple(order))
    assert list(CANONICAL_RISK_FLAG_FORMS) == expected, (
        "冻结闭域与生产 append 顺序已漂移"
    )


def test_canonical_forms_are_exactly_four_tuples():
    assert len(CANONICAL_RISK_FLAG_FORMS) == 4
    for form in CANONICAL_RISK_FLAG_FORMS:
        assert type(form) is tuple
        for flag in form:
            assert type(flag) is str


# --------------------------------------------------------------------------
# 2. 四种规范形式必须继续被接受（正向，防误伤）
# --------------------------------------------------------------------------


@pytest.mark.parametrize("form", CANONICAL_RISK_FLAG_FORMS)
def test_every_canonical_form_is_accepted(mr0_record, form):
    """闭域里的每一个 tuple 都必须放行。

    `MR0 ⟺ flags 非空` 是既有的独立不变量，因此空 tuple 要配非 MR0 的 tier。
    """
    tier = "MR0" if form else "MR5"
    record = _direct(mr0_record, mapping_risk_tier=tier, mapping_risk_flags=form)
    assert record.mapping_risk_flags == form


# --------------------------------------------------------------------------
# 3. 非规范表示必须被拒（本档要修的缺口）
# --------------------------------------------------------------------------


REVERSED_FORM = ("context_dependent", "persona_resolution_pending")
DUPLICATE_FORM = ("context_dependent", "context_dependent")
DUPLICATE_PRP_FORM = ("persona_resolution_pending", "persona_resolution_pending")
OVERLONG_FORM = (
    "persona_resolution_pending",
    "context_dependent",
    "context_dependent",
)


@pytest.mark.parametrize(
    ("label", "flags"),
    [
        ("真逆序", REVERSED_FORM),
        ("重复 context_dependent", DUPLICATE_FORM),
        ("重复 persona_resolution_pending", DUPLICATE_PRP_FORM),
        ("元数超出闭域", OVERLONG_FORM),
    ],
)
def test_non_canonical_sequences_are_rejected(mr0_record, label, flags):
    """真逆序 / 重复 / 超长——`2026-08-15` 实测这四种当前**全部 ACCEPTED**。

    注意 `("persona_resolution_pending", "context_dependent")` **不在**本表里：它是 §7.2
    冻结的第四种规范形式，被接受是正确行为。`#67` 重审记录曾把它误标为「逆序」，已订正。
    """
    with pytest.raises(ValueError, match="mapping_risk_flags"):
        _direct(mr0_record, mapping_risk_flags=flags)


def test_list_container_is_rejected(mr0_record):
    """list 是**第五种 core 表示**，不属于 §7.2 冻结的四个 tuple。

    口径要精确：`to_dict()` 走 `list(self.mapping_risk_flags)`，所以 list 与 tuple 当前
    产出**相同**的 JSON 形状，**不造成字节差异**。问题在于序列化时的 `list(...)` 归一化
    恰好**掩盖**了这个非法 core 状态——正因为字节层发现不了，才必须在 core canonicality
    gate 处 fail closed。
    """
    with pytest.raises(ValueError, match="容器形态") as excinfo:
        _direct(mr0_record, mapping_risk_flags=["context_dependent"])
    # 断到类别而不是只断字段名：闭域也会拒 list（`list != tuple` 按 `==` 同样不命中），
    # 只断字段名的话删掉容器闸本条仍绿，容器闸对 list 就不承重。
    assert "list" in str(excinfo.value), "诊断未点明实得容器类型"


class _FlagTuple(tuple):
    """`tuple` 子类。`in` 走 `==`，因此精确闭域**不能**靠成员判定把它分辨出来。"""


def test_tuple_subclass_is_rejected(mr0_record):
    """判别性用例：实测 `_FlagTuple(("context_dependent",)) in CANONICAL_RISK_FLAG_FORMS`
    为 `True`，所以只有 `type(v) is tuple` 的恒等判定才拒得掉它。"""
    probe = _FlagTuple(("context_dependent",))
    assert probe in CANONICAL_RISK_FLAG_FORMS, "前提失效：闭域已能分辨 tuple 子类"
    with pytest.raises(ValueError, match="容器形态") as excinfo:
        _direct(mr0_record, mapping_risk_flags=probe)
    assert "_FlagTuple" in str(excinfo.value), "诊断未点明实得容器类型"


class _FlagStr(str):
    """`str` 子类。等值且同 hash，因此 unknown-value gate 与精确闭域都放行。"""


def test_str_subclass_member_is_rejected(mr0_record):
    """**这条是「成员类型有独立守卫」的唯一有效证据，不能用 `(True,)` 代替。**

    `(True,)` 会被既有的 `set(flags) - VALID_RISK_FLAGS` 当 unknown 顺带拒掉——删掉真正的
    成员类型检查之后它仍然绿，那是 collateral green，和 `True == 1` 同类。`_FlagStr`
    专门绕过那道 gate：它等值命中合法取值，也等值命中精确闭域，只有
    `type(flag) is str` 分辨得出。
    """
    probe = (_FlagStr("context_dependent"),)
    assert not (set(probe) - {"context_dependent", "persona_resolution_pending"}), (
        "前提失效：unknown-value gate 已能分辨 str 子类"
    )
    assert probe in CANONICAL_RISK_FLAG_FORMS, "前提失效：闭域已能分辨 str 子类"
    with pytest.raises(ValueError, match="成员类型") as excinfo:
        _direct(mr0_record, mapping_risk_flags=probe)
    assert "_FlagStr" in str(excinfo.value), "诊断未点明实得成员类型"


# --------------------------------------------------------------------------
# 4. 既有正向回归 —— 不是本档新增证据，防止实现改写时丢掉
# --------------------------------------------------------------------------


def test_unknown_flag_is_still_rejected(mr0_record):
    with pytest.raises(ValueError, match="mapping_risk_flags"):
        _direct(mr0_record, mapping_risk_flags=("nope",))


def test_mr0_and_flags_must_still_agree(mr0_record):
    with pytest.raises(ValueError, match="MR0"):
        _direct(mr0_record, mapping_risk_tier="MR5", mapping_risk_flags=("context_dependent",))


def test_replace_reruns_the_canonical_gate(mr0_record):
    """`dataclasses.replace()` 必须重新过一遍门。

    这是本档命题写成「构造与 `replace` 路径」级的直接依据：`ingestion.py` 正是用
    `replace()` 回填 annotation。若 `replace` 不重跑 `__post_init__`，构造期门禁就只能
    覆盖第一次构造，命题必须相应削弱。
    """
    with pytest.raises(ValueError, match="mapping_risk_flags"):
        dataclasses.replace(mr0_record, mapping_risk_flags=DUPLICATE_FORM)


# --------------------------------------------------------------------------
# 5. 诊断卫生（scope-local）：不回显 flag value
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "flags"),
    [
        ("真逆序", REVERSED_FORM),
        ("重复", DUPLICATE_FORM),
        ("未知取值", ("nope",)),
    ],
)
def test_diagnostic_does_not_echo_flag_values(mr0_record, label, flags):
    """`#68` 冻结的数据边界：诊断只报字段名 / 非规范类别 / 实得容器或成员类型名。

    当前实现两处都在回显值——`sorted(unknown_flags)` 直接把取值放进消息，
    `MR0 ⟺ flags` 那条把完整 flags 也放进去。本档重做这段 validator，一并改掉，
    不把旧的 value echo 原样保留。
    """
    with pytest.raises(ValueError) as excinfo:
        _direct(mr0_record, mapping_risk_flags=flags)
    message = str(excinfo.value)
    assert "mapping_risk_flags" in message, f"{label}：诊断未点明字段：{message}"
    for value in set(flags) | {"nope"}:
        if value in {"context_dependent", "persona_resolution_pending"} and value not in flags:
            continue
        assert value not in message, f"{label}：诊断回显了 flag 取值：{message}"


def test_diagnostic_does_not_leak_the_member_count(mr0_record):
    """诊断也不带成员数：同类别、成员数不同的两个非法输入必须产出**逐字相同**的消息。

    写成行为断言而不是「消息里不许出现数字」：消息本身就带着 `#37`、`§7.2`、以及成员类型
    分支的 `[index]`，grep 数字既会误伤又会把定位序数一起判死。而「类别相同 → 消息相同」
    只对**输入派生量**敏感——成员数、去重后基数、位置计数，任何一个被塞回消息都会让它红。

    成员数确实不像 flag 文本那么敏感，但它不在 `#68` 冻结的诊断 allowlist 里，扩合同要有
    收益才值得，这里没有：`_non_canonical_category()` 的三条分支已经完备。
    """

    def message_for(flags: tuple[str, ...]) -> str:
        with pytest.raises(ValueError) as excinfo:
            _direct(mr0_record, mapping_risk_flags=flags)
        return str(excinfo.value)

    assert message_for(DUPLICATE_FORM) == message_for(OVERLONG_FORM), "重复类别的诊断随成员数变化"
    assert message_for(("nope",)) == message_for(("nope", "nah")), "未知取值类别的诊断随成员数变化"


def test_mr0_mismatch_diagnostic_does_not_echo_flag_values(mr0_record):
    with pytest.raises(ValueError) as excinfo:
        _direct(
            mr0_record,
            mapping_risk_tier="MR5",
            mapping_risk_flags=("context_dependent",),
        )
    message = str(excinfo.value)
    assert "context_dependent" not in message, f"诊断回显了 flag 取值：{message}"
