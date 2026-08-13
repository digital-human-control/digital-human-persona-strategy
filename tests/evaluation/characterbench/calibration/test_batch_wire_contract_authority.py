"""wrapper / envelope 键序的生产 authority（`#24` PR4 RED-4B3-P0）。

## 这一档只交付一件事

PR3 writer 与未来 PR4 reader 终于有**一份共同的生产级 wrapper / envelope schema
authority**。不解析 `records` 内容，不碰 reader 业务。

## 为什么必须是生产常量而不是只加测试

在此之前，wrapper 与 envelope 是 `serialize_batches.py` 里的**裸 dict 字面量**
（`_wrapper()` 与 `envelopes()` 内），而 `BATCH_WRAPPER_KEYS` /
`RECORD_ENVELOPE_KEYS` 只存在于测试文件 `frozen_key_orders.py`——`_wrapper()` 上方的
注释甚至是按名字引用那个测试常量的。

若 PR4 的 reader 再列一遍字面量，就是货真价实的第二生产 authority：writer 建一份、
reader 列一份，中间没有任何东西把两者绑住。所以：

    常量提升为生产 authority；writer 字面量不动；writer 加生产自检；reader 只 import。

**writer 刻意不改写成 `dict(zip(KEYS, values))`。** 单一来源看起来更纯，但会降低可
读性、引入位置错位风险，并为 PR3 已冻结的生产路径带来不必要改写。本档的目标不是重构
PR3 serializer。

## 顺序是合同，不只是集合

常量是 `tuple[str, ...]` 而非 `frozenset`：`calibration_artifact_json_bytes_v1` 用
`sort_keys=False`，字面量顺序直接决定最终文件字节。自检必须写成

    tuple(payload) == KEYS          而不是      set(payload) == set(KEYS)

否则调换键序仍然全绿，而 PR3 的字节合同已经把顺序冻结了。
"""
from __future__ import annotations

import ast
import inspect
import pathlib

import pytest

from evaluation.characterbench.calibration.io import serialize_batches
from evaluation.characterbench.calibration.io.serialize_batches import (
    BATCH_WRAPPER_KEYS,
    RECORD_ENVELOPE_KEYS,
    build_private_batch_payloads_v1,
)

from tests.evaluation.characterbench.calibration.frozen_key_orders import (
    BATCH_WRAPPER_KEYS as FROZEN_WRAPPER_KEYS,
    RECORD_ENVELOPE_KEYS as FROZEN_ENVELOPE_KEYS,
)
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)


@pytest.fixture
def build(make_candidate, monkeypatch):
    """与 `test_private_batch_assembly.py` 同形的两行 fixture。

    刻意不为此重构 conftest：本档要小。`synthetic_context` / `patch_context` 是共享
    helper（已在 `test_build_calibration_set.py`），这里复用的是它们，不是复制一份
    合成上下文——真正会漂移的是那两个 helper，而它们只有一份。
    """
    from evaluation.characterbench.calibration.build_calibration_set import (
        build_calibration_core,
    )

    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


# ---------------------------------------------------------------------------
# 常量形态
# ---------------------------------------------------------------------------

def test_the_constants_are_ordered_tuples_not_sets():
    """顺序是合同。`frozenset` 会让"键序被调换"这件事在类型层就无法表达。"""
    assert type(BATCH_WRAPPER_KEYS) is tuple
    assert type(RECORD_ENVELOPE_KEYS) is tuple
    assert BATCH_WRAPPER_KEYS == (
        "calibration_batch_version", "batch_id", "record_count", "records",
    )
    assert RECORD_ENVELOPE_KEYS == ("selection_group", "calibration_record")


def test_the_production_constants_agree_with_the_frozen_test_constants():
    """生产常量与测试侧已冻结的键序表必须一致。

    两者本来就该是同一份事实；本档之前只有测试侧那一份，现在生产侧也有了，
    这条把它们钉在一起——否则以后改一边不会有任何东西红。
    """
    assert BATCH_WRAPPER_KEYS == tuple(FROZEN_WRAPPER_KEYS)
    assert RECORD_ENVELOPE_KEYS == tuple(FROZEN_ENVELOPE_KEYS)


# ---------------------------------------------------------------------------
# writer 实际输出 ↔ 生产常量
# ---------------------------------------------------------------------------

def test_writer_output_key_order_equals_the_production_constants(build):
    """三者绑定的第一环：writer 真实输出的键序 == 生产常量。

    断言的是 `tuple(...)` 而不是 `set(...)`——集合相等对调换键序完全无感。
    """
    payloads = build_private_batch_payloads_v1(build)
    for wrapper in (payloads.batch1, payloads.batch2):
        assert tuple(wrapper) == BATCH_WRAPPER_KEYS
        assert wrapper["records"], "fixture 必须非空，否则 envelope 断言一次都不跑"
        for envelope in wrapper["records"]:
            assert tuple(envelope) == RECORD_ENVELOPE_KEYS


def test_the_writer_self_check_rejects_a_reordered_wrapper():
    """生产自检本身要能转红，而不只是"writer 恰好没写错"。

    直接喂一个键序被调换的 wrapper 给自检函数——若自检退化成集合比较，这条就绿。
    """
    reordered = {
        "batch_id": "batch1",
        "calibration_batch_version": "x",
        "record_count": 0,
        "records": [],
    }
    assert set(reordered) == set(BATCH_WRAPPER_KEYS)          # 集合相同
    assert tuple(reordered) != BATCH_WRAPPER_KEYS             # 顺序不同
    with pytest.raises(ValueError, match="键序"):
        serialize_batches._assert_exact_key_order(
            reordered, BATCH_WRAPPER_KEYS, "private calibration batch wrapper",
        )


def test_the_writer_self_check_rejects_a_missing_or_extra_key():
    with pytest.raises(ValueError):
        serialize_batches._assert_exact_key_order(
            {"selection_group": "g"}, RECORD_ENVELOPE_KEYS, "envelope",
        )
    with pytest.raises(ValueError):
        serialize_batches._assert_exact_key_order(
            {"selection_group": "g", "calibration_record": {}, "extra": 1},
            RECORD_ENVELOPE_KEYS, "envelope",
        )


def test_the_self_check_runs_on_the_production_path(build, monkeypatch):
    """自检必须真的接在生产路径上，不是"函数存在且能工作"。

    spy 包裹真实函数：行为不变，只记调用。若有人把自检从 writer 里摘掉，
    调用数归零，这条红——而不是靠"输出恰好正确"蒙混过去。

    这正是 #67 记录的第 33 项误判形态所要防的：callee 单测冒充 production wiring。
    """
    calls = []
    real = serialize_batches._assert_exact_key_order

    def spy(payload, expected, where):
        calls.append(where)
        return real(payload, expected, where)

    monkeypatch.setattr(serialize_batches, "_assert_exact_key_order", spy)
    payloads = build_private_batch_payloads_v1(build)

    total_envelopes = len(payloads.batch1["records"]) + len(payloads.batch2["records"])
    assert len(calls) == 2 + total_envelopes           # 两个 wrapper + 每条 envelope
    assert calls.count("private calibration batch wrapper") == 2


# ---------------------------------------------------------------------------
# 单一 authority：不得在别处重写等价 key tuple
# ---------------------------------------------------------------------------

def _production_modules():
    root = pathlib.Path(serialize_batches.__file__).parent.parent
    return [p for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts]


def test_only_one_production_module_defines_these_key_tuples():
    """等价 key tuple 只允许在 `serialize_batches.py` 里出现一次。

    钉的是 **AST 里的 tuple/list 字面量**，不是源码子串：诊断文本与注释里出现键名是
    正常的，用子串扫描会产生假阳性——这条分支上已经因为子串检查产生过两次假绿/假红。

    未来 `batch_reader.py` 若不 import 而自行重写 4 键 / 2 键，这条转红（E4B3-P2）。

    > 「reader **必须** import 这两个常量」的正向断言留到 4B-3：P0 阶段 reader 还没有
    > 用到它们，现在断言它必须 import 会是一条假命题。本档先钉住"不得另立一份"。
    """
    targets = {BATCH_WRAPPER_KEYS, RECORD_ENVELOPE_KEYS}
    offenders = []
    for path in _production_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Tuple, ast.List)):
                continue
            if not node.elts or not all(
                isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts
            ):
                continue
            literal = tuple(e.value for e in node.elts)
            if literal in targets:
                offenders.append((path.name, node.lineno))

    assert [name for name, _ in offenders] == ["serialize_batches.py"] * len(offenders)
    assert len(offenders) == 2, f"应恰好两处定义（各一次），实得 {offenders}"


def test_the_gate_would_catch_a_restated_tuple():
    """门禁的可证伪性：把常量原样复述一遍，上面那条必须能看见它。

    在**运行时**构造等价字面量不会被 AST 看到——这正是该门禁的边界，写出来而不是
    假装它无所不能。真正会被抓的是源码里的字面量，由 E4B3-P2 注入证明。
    """
    tree = ast.parse(
        'X = ("calibration_batch_version", "batch_id", "record_count", "records")\n'
    )
    found = [
        tuple(e.value for e in n.elts)
        for n in ast.walk(tree)
        if isinstance(n, ast.Tuple)
        and n.elts
        and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in n.elts)
    ]
    assert BATCH_WRAPPER_KEYS in found


# ---------------------------------------------------------------------------
# golden bytes 不变
# ---------------------------------------------------------------------------

def test_frozen_bytes_are_unaffected_by_this_change(build):
    """第三环：本档不得改变任何已冻结字节。

    自检是纯断言（不修改 payload、不返回新对象），因此 writer 的输出必须与
    `frozen_key_orders` 描述的顺序逐字一致。真正的 golden 字节回归由
    `test_key_order_goldens.py` / `test_artifact_bytes.py` 承担，这里只钉住
    "自检没有顺手改动 payload"。
    """
    payloads = build_private_batch_payloads_v1(build)
    for wrapper in (payloads.batch1, payloads.batch2):
        assert list(wrapper) == list(FROZEN_WRAPPER_KEYS)
        for envelope in wrapper["records"]:
            assert list(envelope) == list(FROZEN_ENVELOPE_KEYS)
