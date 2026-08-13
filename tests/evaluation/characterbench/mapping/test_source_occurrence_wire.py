"""`SourceOccurrence` 的 wire 逆变换与严格解码器（`#24` PR4 RED-4B-1）。

## 本文件只覆盖 mapping 侧的 11 键逆变换

    mapping 侧    canonical_payload() ↔ from_canonical_payload()          11 键
    calibration   source_occurrence_to_dict() ↔ source_occurrence_from_dict()  12 键

`occurrence_id` **不进** `from_canonical_payload` 的入参——它不是构造输入而是派生值。
混进去必须 FAIL，否则 `occurrence_id` 就多了一个 authority。

12 键 wire 归 calibration：实测 `SourceOccurrence` 没有 `to_dict()`，正向函数是
`calibration.schema.source_occurrence_to_dict()`，而 design §4.2 写死了
「`source_occurrences` 是 A3-MC 校准构建阶段的内部数据合同，不是 A3-L1 的文件合同」。
其测试见 `calibration/test_source_occurrence_wire_inverse.py`。

## 解码器不复述任何字段表

字段名取自 `dataclasses.fields()`，类型取自 `get_type_hints()`。43 个字段名与 43 个
类型判断一次都不出现在逆变换里，`to_dict()` 改字段时逆变换自动跟随。

## 本档最大的风险不是漂移，是解码器过于聪明

因此用例的重心放在**它不该做的事**：不 coercion、不忽略 unknown、不自动补 missing
Optional、不 fallback 未知类型形状。尤其 `Optional[T]` 说的是"值可以是 null"，不是
"键可以不存在"——exact wire 下 `{"note": null}` 与 `{}` 是两件事。

## 过程说明

`wire_decode.py` 的实现先于本文件写出，因此该模块的 RED 证据弱于其余各档；它的实际
证据来自缺陷注入轮。`SourceOccurrence` 的两个 classmethod 是正常 RED→GREEN。
"""
from __future__ import annotations

import dataclasses
import enum

import pytest

from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence
from evaluation.characterbench.wire_decode import (
    WireDecodeError,
    decode_dataclass_strict,
)

LEAK_CANARY = "LEAK_CANARY_9f2c"


# 解码器边界用的探针类型必须定义在**模块层**：本文件有
# `from __future__ import annotations`，注解是字符串，`get_type_hints()` 只在模块
# 全局里解析名字。定义在函数内会得到 NameError 而不是被测的 WireDecodeError——
# 那种红看起来像门禁生效，实际上门禁一次都没跑到。
@dataclasses.dataclass(frozen=True)
class _HasUnsupportedShape:
    payload: dict


@dataclasses.dataclass(frozen=True)
class _Inner:
    a: str


@dataclasses.dataclass(frozen=True)
class _Outer:
    inner: _Inner


@dataclasses.dataclass(frozen=True)
class _HasTuple:
    flags: tuple[str, ...]


class _Probe(str, enum.Enum):
    """解码器的 enum 分支探针。

    `SourceOccurrence` 没有 enum 字段，所以不加这个探针的话，解码器的 enum 分支在本档
    一次都执行不到——注入 E4B-7（未知 enum 值原样透传）会得到零失败。那不是"门禁无用"，
    是**尚未覆盖**：真正会走到该分支的是 `HumanAnnotation.decision`，属下一档。
    解码器本身现在就交付，它的分支就得现在有覆盖。
    """

    ONLY = "only"


@dataclasses.dataclass(frozen=True)
class _HasEnum:
    choice: _Probe


def canonical(**overrides):
    payload = {
        "record_uid": "uid_wire_a",
        "source_domain": "domain_a",
        "annotation_score": 3,
        "semantic_support_review_pending": False,
        "source_fact_text": "合成来源原文",
        "segment_index": 0,
        "raw_fact_text": "合成原始原文",
        "mapping_method": "rule",
        "mapping_confidence": 0.75,
        "mapping_status": "auto_mapped",
        "context_dependent": False,
    }
    payload.update(overrides)
    return payload


def occurrence(**overrides):
    return SourceOccurrence(**canonical(**overrides))


# ---------------------------------------------------------------------------
# from_canonical_payload：11 键
# ---------------------------------------------------------------------------

def test_canonical_payload_round_trips():
    original = occurrence()
    restored = SourceOccurrence.from_canonical_payload(original.canonical_payload())
    assert restored == original
    assert restored.canonical_payload() == original.canonical_payload()


def test_the_expected_keys_come_from_the_dataclass_not_a_restated_table():
    """字段 authority 唯一：`canonical_payload()` 的键集合就是 dataclass 字段集合。

    这条同时保护正向与逆向——两者只要有一边漂移，它就红。
    """
    fields = {field.name for field in dataclasses.fields(SourceOccurrence)}
    assert set(occurrence().canonical_payload()) == fields
    assert len(fields) == 11


def test_occurrence_id_mixed_into_the_canonical_payload_is_rejected():
    """`occurrence_id` 是派生值，不是构造输入。

    放行它等于给 `occurrence_id` 造出第二个 authority：从此磁盘上写什么就是什么。
    """
    payload = canonical()
    payload["occurrence_id"] = occurrence().occurrence_id()
    with pytest.raises(WireDecodeError) as excinfo:
        SourceOccurrence.from_canonical_payload(payload)
    assert "['occurrence_id']" in str(excinfo.value)


@pytest.mark.parametrize("missing", sorted(canonical()))
def test_every_missing_canonical_key_is_red(missing):
    payload = canonical()
    del payload[missing]
    with pytest.raises(WireDecodeError) as excinfo:
        SourceOccurrence.from_canonical_payload(payload)
    assert f"['{missing}']" in str(excinfo.value)


def test_unknown_canonical_key_is_red():
    with pytest.raises(WireDecodeError, match=r"\['nonsense_field'\]"):
        SourceOccurrence.from_canonical_payload(canonical(nonsense_field=1))


# ---------------------------------------------------------------------------
# 解码器不做 coercion
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("field", "value", "why"),
    [
        ("mapping_confidence", 1, "int 不是 float —— canonical writer 写 1.0"),
        ("mapping_confidence", "0.75", "str 不是 float"),
        ("segment_index", 1.0, "float 不是 int"),
        ("segment_index", "1", "str 不是 int"),
        ("segment_index", True, "bool 不是 int（isinstance(True, int) 为真）"),
        ("annotation_score", True, "Optional[int] 同样排除 bool"),
        ("annotation_score", 1.5, "Optional[int] 不接受 float"),
        ("context_dependent", 0, "0 不是 False"),
        ("context_dependent", 1, "1 不是 True"),
        ("context_dependent", "true", "字符串不是 bool"),
        ("record_uid", 1, "int 不是 str"),
        ("source_fact_text", None, "非 Optional 字段不接受 null"),
    ],
)
def test_no_type_coercion(field, value, why):
    with pytest.raises(WireDecodeError) as excinfo:
        SourceOccurrence.from_canonical_payload(canonical(**{field: value}))
    assert field in str(excinfo.value), why


def test_optional_accepts_null_but_still_requires_the_key():
    """`Optional[T]` = 值可以是 null；**不是**键可以不存在。

    `payload.get(name)` 那种实现会把 `{"annotation_score": null}` 与缺键吞成同一个
    状态，于是"文件少写了一个字段"这件事在解码层消失。
    """
    assert SourceOccurrence.from_canonical_payload(
        canonical(annotation_score=None)
    ).annotation_score is None

    payload = canonical()
    del payload["annotation_score"]
    with pytest.raises(WireDecodeError, match=r"\['annotation_score'\]"):
        SourceOccurrence.from_canonical_payload(payload)


def test_the_twelve_key_wire_inverse_does_not_live_on_this_type():
    """12 键 wire 归 calibration，不归 mapping。

    实测发现 `SourceOccurrence` **没有** `to_dict()`——12 键 wire 的正向函数是
    `calibration.schema.source_occurrence_to_dict()`。design §4.2 也写死了
    「`source_occurrences` 是 A3-MC 校准构建阶段的内部数据合同，不是 A3-L1 的文件
    合同」。把逆函数挂到本类型上会把校准的序列化关切泄漏进 mapping core，并让
    `mapping.* → calibration.*` 的禁止方向失去意义。

    逆函数与其对应测试都在 calibration 侧：`test_source_occurrence_wire_inverse.py`。
    """
    assert not hasattr(SourceOccurrence, "to_dict")
    assert not hasattr(SourceOccurrence, "from_dict")


# ---------------------------------------------------------------------------
# 解码器的边界：只支持冻结形状
# ---------------------------------------------------------------------------

def test_a_non_object_payload_is_red():
    for payload in ([], "x", 1, None, True):
        with pytest.raises(WireDecodeError, match="JSON object"):
            SourceOccurrence.from_canonical_payload(payload)


def test_an_unsupported_type_shape_fails_closed():
    """未来有人给 schema 加 `dict[str, Any]` —— 解码器必须拒，不得"大概能解"。"""
    with pytest.raises(WireDecodeError, match="冻结支持的集合"):
        decode_dataclass_strict(_HasUnsupportedShape, {"payload": {}}, where="probe")


def test_a_nested_dataclass_without_from_dict_fails_closed():
    """嵌套冻结 dataclass 必须自带 `from_dict`，通用解码器不猜它的 wire 形状。

    这正是 `SourceOccurrence` 的 12 键 wire 不会被按 11 个字段误解的原因。
    """
    with pytest.raises(WireDecodeError, match="from_dict"):
        decode_dataclass_strict(_Outer, {"inner": {"a": "x"}}, where="probe")


def test_tuple_wire_must_be_a_json_list_not_a_tuple():
    assert decode_dataclass_strict(
        _HasTuple, {"flags": ["a", "b"]}, where="probe"
    ).flags == ("a", "b")

    with pytest.raises(WireDecodeError, match="JSON list"):
        decode_dataclass_strict(_HasTuple, {"flags": ("a",)}, where="probe")


def test_an_unknown_enum_value_fails_closed():
    """未知 enum 取值必须拒，不得原样透传成字符串。

    透传会让一个 schema 不认识的状态一路流进领域对象，而 `AnnotationDecision` 正是
    RED-3 terminal gate 赖以判断的东西——那道门禁会拿到一个不是枚举成员的值。
    """
    assert decode_dataclass_strict(
        _HasEnum, {"choice": "only"}, where="probe"
    ).choice is _Probe.ONLY

    with pytest.raises(WireDecodeError, match="已知取值"):
        decode_dataclass_strict(_HasEnum, {"choice": "nonexistent"}, where="probe")


def test_diagnostics_carry_the_full_path():
    with pytest.raises(WireDecodeError, match=r"probe\.flags\[1\]"):
        decode_dataclass_strict(_HasTuple, {"flags": ["a", 2]}, where="probe")


# ---------------------------------------------------------------------------
# 数据边界与作用域
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field", ["record_uid", "source_fact_text", "raw_fact_text"])
def test_diagnostics_never_echo_values(field):
    """来源原文是真实 CharacterBench 内容，任何诊断都不得回显。"""
    with pytest.raises(WireDecodeError) as excinfo:
        SourceOccurrence.from_canonical_payload(canonical(**{field: [LEAK_CANARY]}))
    assert LEAK_CANARY not in str(excinfo.value)
    assert LEAK_CANARY not in repr(excinfo.value)


def test_wire_decode_stays_internal():
    """本 PR 冻结的是领域类型如何从各自的 wire 恢复，不是给全项目建通用序列化框架。

    因此解码器不从任何 `__init__` 重导出——调用方只有领域类型自己的 classmethod。
    """
    from evaluation import characterbench
    from evaluation.characterbench import mapping

    assert not hasattr(characterbench, "decode_dataclass_strict")
    assert not hasattr(mapping, "decode_dataclass_strict")
