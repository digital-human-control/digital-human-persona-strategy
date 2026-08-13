"""12 键 occurrence wire 的逆变换（`#24` PR4 RED-4B-1，合同 §4.4）。

## 为什么在 calibration 而不是 mapping

裁定原本假设存在 `SourceOccurrence.to_dict()`，逆函数应与它同处一处。实测**不存在**
——12 键 wire 的正向函数是本模块的 `source_occurrence_to_dict()`，而 design §4.2 写死：

> `source_occurrences` 是 A3-MC 校准构建阶段的内部数据合同，不是 A3-L1 的文件合同。

所以逆函数落在 calibration，与正向函数并排。挂到 mapping 的类型上会把校准的序列化
关切泄漏进 mapping core，并让 `mapping.* → calibration.*` 的禁止方向失去意义。

    mapping 侧    SourceOccurrence.canonical_payload() ↔ from_canonical_payload()   11 键
    calibration   source_occurrence_to_dict()          ↔ source_occurrence_from_dict()  12 键

## 两条互补的篡改证明

    只改磁盘 occurrence_id，11 个 canonical 字段不动   → FAIL
    只改一个 canonical 字段，保留旧 occurrence_id      → FAIL

单有前者只证明"ID 被看过"；两条合起来才证明它真的绑定 canonical payload，而不是
只检查 ID 长得像不像。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.schema import (
    source_occurrence_from_dict,
    source_occurrence_to_dict,
)
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence
from evaluation.characterbench.wire_decode import WireDecodeError

CANONICAL_KEYS = (
    "record_uid", "source_domain", "annotation_score",
    "semantic_support_review_pending", "source_fact_text", "segment_index",
    "raw_fact_text", "mapping_method", "mapping_confidence", "mapping_status",
    "context_dependent",
)


def occurrence(**overrides):
    payload = {
        "record_uid": "uid_inv_a",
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
    return SourceOccurrence(**payload)


def test_wire_round_trips():
    original = occurrence()
    wire = source_occurrence_to_dict(original)
    assert source_occurrence_from_dict(wire) == original
    assert source_occurrence_to_dict(source_occurrence_from_dict(wire)) == wire


def test_the_wire_is_twelve_keys():
    wire = source_occurrence_to_dict(occurrence())
    assert len(wire) == 12
    assert set(wire) == {"occurrence_id", *CANONICAL_KEYS}


def test_a_tampered_occurrence_id_is_rejected():
    """只改磁盘上的 `occurrence_id`，11 个 canonical 字段一字不动。

    重建出的对象完全正常，派生 ID 与磁盘声明值不符 —— 必须 FAIL。
    """
    wire = source_occurrence_to_dict(occurrence())
    wire["occurrence_id"] = "occ:" + "0" * 64
    with pytest.raises(WireDecodeError, match="occurrence_id"):
        source_occurrence_from_dict(wire)


def test_a_tampered_canonical_field_with_a_stale_id_is_rejected():
    """反方向：只改一个 canonical 字段，保留旧的 `occurrence_id`。"""
    wire = source_occurrence_to_dict(occurrence())
    wire["segment_index"] = wire["segment_index"] + 1
    with pytest.raises(WireDecodeError, match="occurrence_id"):
        source_occurrence_from_dict(wire)


def test_a_tampered_field_outside_the_identity_payload_keeps_the_same_id():
    """正向控制：`occurrence_id` 只由五个身份字段派生。

    改 `mapping_confidence` 这类**非身份**字段不改变派生 ID，因此不该被这道门禁拒。
    这条钉住的是"比对的另一边确实是冻结的 `occurrence_id()`"——若有人把比对改成
    "整条 canonical payload 的哈希"，它会红。规则版本变化不该让已完成的人工标注失效
    （见 `_SOURCE_IDENTITY_FIELDS` 上方的注释）。
    """
    wire = source_occurrence_to_dict(occurrence())
    wire["mapping_confidence"] = 0.25
    restored = source_occurrence_from_dict(wire)
    assert restored.mapping_confidence == 0.25
    assert restored.occurrence_id() == wire["occurrence_id"]


def test_the_derived_id_authority_is_the_frozen_algorithm():
    original = occurrence()
    wire = source_occurrence_to_dict(original)
    assert wire["occurrence_id"] == original.occurrence_id()


@pytest.mark.parametrize("missing", ["occurrence_id", "record_uid", "context_dependent"])
def test_missing_wire_key_is_red(missing):
    wire = source_occurrence_to_dict(occurrence())
    del wire[missing]
    with pytest.raises(WireDecodeError, match=rf"\['{missing}'\]"):
        source_occurrence_from_dict(wire)


def test_unknown_wire_key_is_red():
    wire = source_occurrence_to_dict(occurrence())
    wire["extra_field"] = 1
    with pytest.raises(WireDecodeError, match=r"\['extra_field'\]"):
        source_occurrence_from_dict(wire)


@pytest.mark.parametrize("payload", [[], "x", 1, None, True])
def test_a_non_object_wire_is_red(payload):
    with pytest.raises(WireDecodeError, match="JSON object"):
        source_occurrence_from_dict(payload)


def test_the_expected_key_set_is_derived_not_restated():
    """12 键期望集合由 dataclass 字段派生。

    本文件的 `CANONICAL_KEYS` 是**测试侧**的独立复述，正是用来发现生产侧漂移的；
    生产实现里不得再出现第二份 12 键清单。
    """
    import dataclasses

    assert set(CANONICAL_KEYS) == {
        field.name for field in dataclasses.fields(SourceOccurrence)
    }


def test_diagnostics_never_echo_values():
    canary = "LEAK_CANARY_9f2c"
    wire = source_occurrence_to_dict(occurrence())
    wire["record_uid"] = [canary]
    with pytest.raises(WireDecodeError) as excinfo:
        source_occurrence_from_dict(wire)
    assert canary not in str(excinfo.value)
    assert canary not in repr(excinfo.value)
