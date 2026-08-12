"""序列化前拒绝未排序的 `source_occurrences`（`#37` §7.4，`#24` PR3 RED-2E-0）。

## 为什么这是 2A 的补丁，而不是 writer 的一部分

`#37` §7.4 原话：「直接构造路径当前不验证 `source_occurrences` 已按 `sort_key()`
排序，实测可接受乱序。**序列化前必须拒绝**——否则同一批语义相同的记录会产出不同
字节。」它约束的是装配层，与文件系统无关，所以插在 2E 最前面而不是塞进 writer 档。

    CalibrationRecord.from_candidate()   排序        —— 既有行为，本档不动
    CalibrationRecord(...) 直接构造       不校验顺序  —— core 语义，本档不动
    build_private_batch_payloads_v1()    **拒绝**    —— 本档新增

## 「拒绝」与「自动排序后接受」必须可区分

两种实现都能让最终字节确定，但只有前者满足 §7.4。若 RED 只断言「产物里的
occurrences 是有序的」，`sorted()` 修正版本照样全绿——那正是把合同降级成实现细节。
所以本文件钉的是 **raises**，并另有一条断言调用方传入的对象没有被就地改写，堵住
「原地排好再继续」这条同解路径。

## 为什么不把检查加进 `CalibrationRecord.__post_init__`

那会扩大 core validator 的语义：core 是纯内存结构，乱序在内存里不是错误，只有在
**要产出字节**时才是。`test_core_record_still_accepts_unsorted_occurrences` 就是这条
边界的可证伪形式——有人把检查搬进 `__post_init__` 时它会转红。

## 相等 sort_key 不需要单独考虑

`sort_key()` 的末项是全部 11 个字段的 canonical JSON，两条 occurrence 的 sort_key
相等 ⟹ 全字段相同 ⟹ 已被 `CalibrationRecord.__post_init__` 的 occurrence_id 唯一性
拒绝。因此「非降序」与「严格递增」在合法输入域上同解，本文件按非降序
（`list == sorted(list)`）判定，不为一个构造不出来的情形写不可证伪的测试。

## 诊断不得回显 occurrence 内容

错误文本只允许 `selection_group`、序号与不变量名称（`#37` §10.5 的允许清单）。
2E-4 会在 production boundary 再包一层，但一条 io 层异常本身就不该把原文带出来。
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    build_private_batch_payloads_v1,
)
from evaluation.characterbench.calibration.schema import CalibrationRecord
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)

#: 唯一指向本门禁的稳定片段。`build_private_batch_payloads_v1` 里另有 core 不变量、
#: 摘要唯一性等多条 ValueError 路径，裸 `raises(ValueError)` 证明不了是哪一道门
#: 拦下的——这是 2D-2 里 `raises(TypeError)` 被 Python 自己满足那次的通用化。
ORDER_GATE = "source_occurrences 未按"

#: 测试自己构造的两条 occurrence，字段刻意与夹具不同，用于 batch2 一侧。
#: `uid_x` < `uid_y`，所以 `(Y, X)` 一定是乱序。
OCCURRENCE_X = SourceOccurrence(
    record_uid="uid_order_x",
    source_domain="身份背景",
    annotation_score=2,
    semantic_support_review_pending=False,
    source_fact_text="顺序探针甲",
    segment_index=0,
    raw_fact_text="顺序探针甲",
    mapping_method="content_keyword_match",
    mapping_confidence=0.45,
    mapping_status="needs_review",
    context_dependent=False,
)
OCCURRENCE_Y = dataclasses.replace(
    OCCURRENCE_X,
    record_uid="uid_order_y",
    segment_index=1,
    source_fact_text="顺序探针乙",
    raw_fact_text="顺序探针乙",
)


@pytest.fixture
def build(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


def sorted_occurrences(occurrences):
    return tuple(sorted(occurrences, key=lambda o: o.sort_key()))


def multi_occurrence_index(records) -> int:
    """夹具里唯一那条多来源记录的下标。

    写成查找而不是硬编码：夹具顺序变化时应当让本文件的前提断言失败，而不是让某条
    单来源记录被「反转」成一个恒有序的假乱序输入——那会让整组测试静默失效。
    """
    hits = [i for i, record in enumerate(records) if len(record.source_occurrences) > 1]
    assert len(hits) == 1, f"前提：夹具恰有一条多来源记录，实得 {len(hits)} 条"
    return hits[0]


def with_replaced_record(build, batch: str, index: int, record) -> object:
    field = f"{batch}_records"
    records = list(getattr(build, field))
    records[index] = record
    return dataclasses.replace(build, **{field: tuple(records)})


def unsorted_batch1(build):
    """把夹具里那条多来源记录的 occurrences 反转。"""
    index = multi_occurrence_index(build.batch1_records)
    target = build.batch1_records[index]
    reversed_occurrences = tuple(reversed(target.source_occurrences))
    assert reversed_occurrences != sorted_occurrences(reversed_occurrences), (
        "前提：反转之后确实不再有序"
    )
    tampered = dataclasses.replace(target, source_occurrences=reversed_occurrences)
    return with_replaced_record(build, "batch1", index, tampered)


def unsorted_batch2(build):
    """batch2 一侧另造一条乱序记录。

    夹具里 batch2 全是单来源记录，天然有序；只钉 batch1 时，
    `for record in build.batch1_records` 的半个实现会全绿。
    """
    target = build.batch2_records[0]
    tampered = dataclasses.replace(
        target,
        source_occurrences=(OCCURRENCE_Y, OCCURRENCE_X),
        rule_output=dataclasses.replace(target.rule_output, occurrence_count=2),
    )
    return with_replaced_record(build, "batch2", 0, tampered)


# ---------------------------------------------------------------- 反向：合法输入必须通过

def test_the_real_build_passes(build):
    assert build_private_batch_payloads_v1(build) is not None


def test_single_occurrence_is_trivially_sorted(build):
    """单条 occurrence 恒有序。实现若要求 `len >= 2` 或对空/单元素崩溃，这条会红。"""
    single = [r for r in build.batch2_records if len(r.source_occurrences) == 1]
    assert single, "前提：夹具里存在单来源记录"
    assert build_private_batch_payloads_v1(build) is not None


# ---------------------------------------------------------------- 正向：乱序必须被拒

def test_unsorted_occurrences_in_batch1_are_rejected(build):
    with pytest.raises(ValueError, match=ORDER_GATE):
        build_private_batch_payloads_v1(unsorted_batch1(build))


def test_unsorted_occurrences_in_batch2_are_rejected(build):
    """只扫 batch1 的半个实现在这里转红。"""
    with pytest.raises(ValueError, match=ORDER_GATE):
        build_private_batch_payloads_v1(unsorted_batch2(build))


def test_the_gate_rejects_instead_of_silently_sorting(build):
    """§7.4 要的是**拒绝**，不是「自动排序后接受」。

    两种实现都能产出确定字节，所以「产物里的 occurrences 是有序的」这类断言对它们
    同解。只有 raises 能区分——`sorted()` 修正版本在上面两条直接 DID NOT RAISE。

    **下半段的两条断言按构造不可证伪，如实记在这里而不是让它们冒充守卫**：
    `source_occurrences` 是 frozen dataclass 上的 `tuple`，既没有 `.sort()` 也不能
    重新绑定，「原地排好再继续」这条路在类型层面就不存在。留着它们是因为字段类型
    将来一旦松成 `list`，这条会立刻变成真守卫；现在它们只值一句前提断言的钱。
    """
    tampered = unsorted_batch1(build)
    index = multi_occurrence_index(tampered.batch1_records)
    before = tuple(tampered.batch1_records[index].source_occurrences)

    with pytest.raises(ValueError, match=ORDER_GATE):
        build_private_batch_payloads_v1(tampered)

    after = tuple(tampered.batch1_records[index].source_occurrences)
    assert after == before, "门禁不得就地改写调用方传入的 occurrences"
    assert after != sorted_occurrences(after), "输入必须仍然是乱序的"


# ---------------------------------------------------------------- 边界：core 语义不变

def test_core_record_still_accepts_unsorted_occurrences(build):
    """检查必须落在序列化边界，不得被塞进 `CalibrationRecord.__post_init__`。

    有人把顺序校验搬进 core validator 时，本条转红——它是「不扩大 core 语义」这句
    话的可证伪形式，而不是一句注释。
    """
    index = multi_occurrence_index(build.batch1_records)
    target = build.batch1_records[index]
    record = dataclasses.replace(
        target, source_occurrences=tuple(reversed(target.source_occurrences))
    )
    assert record.source_occurrences != sorted_occurrences(record.source_occurrences)


def test_pending_from_candidate_still_sorts(make_candidate):
    """既有行为回归钉：工厂路径仍然排序，本档不动它。

    与上一条合起来才是完整的边界：工厂**排序**、直接构造**放行**、装配层**拒绝**。
    少了这条，把排序从工厂里删掉也不会有任何测试转红。
    """
    candidate = make_candidate(source_occurrences=[OCCURRENCE_Y, OCCURRENCE_X])
    record = CalibrationRecord.pending_from_candidate(
        candidate, batch="batch2", sampling_reason="顺序回归钉"
    )
    assert record.source_occurrences == (OCCURRENCE_X, OCCURRENCE_Y)


# ---------------------------------------------------------------- 诊断不得成为泄漏通道

def test_diagnostic_does_not_echo_occurrence_content(build):
    """`#37` §10.5 的允许清单里没有原文、record_uid 与 candidate ID。"""
    index = multi_occurrence_index(build.batch1_records)
    target = build.batch1_records[index]

    with pytest.raises(ValueError) as excinfo:
        build_private_batch_payloads_v1(unsorted_batch1(build))
    message = str(excinfo.value)

    for occurrence in target.source_occurrences:
        assert occurrence.raw_fact_text not in message
        assert occurrence.source_fact_text not in message
        assert occurrence.record_uid not in message
    assert target.mapping_candidate_id not in message
    assert target.persona_id not in message
    assert target.character_name not in message
    assert "cand:" not in message


def test_diagnostic_names_the_selection_group(build):
    """允许且需要的定位信息：组名（`#37` §10.5 白名单第一项）。

    只断言冻结组名出现，不冻结整句 prose——组名是合同常量，措辞不是。
    """
    with pytest.raises(ValueError) as excinfo:
        build_private_batch_payloads_v1(unsorted_batch1(build))
    assert "batch1_context_dependent" in str(excinfo.value)
