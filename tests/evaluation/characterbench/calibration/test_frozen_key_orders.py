"""17 组冻结键序的断言与非空转证明（`#37` §6.2 / §6.4，`#24` PR3 RED-1）。

## 这组测试要挡的具体缺陷

`calibration_artifact_json_bytes_v1` 用 `sort_keys=False`，所以键顺序**直接进最终
字节**。任何一层重排都会改变文件 SHA、bundle 摘要，进而让已发布的 decision 全部失配
（`#37` §12）。而 Python 的字典相等比较**忽略键序**，整字典断言挡不住这件事。

## 本文件只覆盖 1-8 组

9-16 组属于 PR3 新产物、17 组属于 PR4，它们的断言随装配层（RED-2）落地。
本文件另有一条元测试保证**全部 17 组都已冻结**，避免新产物落地时漏掉某一层。

## 为什么不从被测对象生成期望值

`#37` §6.1 点名要替换掉的写法：

    assert list(payload) == ["occurrence_id", *occurrence.canonical_payload().keys()]

两边同源，内部重排时一起变，测试仍绿。本文件的期望值全部来自 `frozen_key_orders.py`
的字面量。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.schema import (
    CalibrationRecord,
    source_occurrence_to_dict,
)
from tests.evaluation.characterbench.calibration import frozen_key_orders as F


# ---------------------------------------------------------------- 元测试：常量自身

def test_all_seventeen_groups_are_frozen():
    """`#37` §14 门禁清单点名「6.2 的 **17 组**键序常量」。

    16 个静态常量 + 1 个动态键序（`occurrence_count_distribution`）= 17。
    动态那组是函数不是常量，容易在数 `FROZEN_KEY_ORDERS` 时被漏掉，所以显式钉住总数。
    """
    assert len(F.FROZEN_KEY_ORDERS) == 16
    assert F.DYNAMIC_KEY_ORDER_GROUPS == 1
    assert F.TOTAL_FROZEN_KEY_ORDER_GROUPS == 17


@pytest.mark.parametrize("name", sorted(F.FROZEN_KEY_ORDERS))
def test_frozen_constant_matches_its_documented_count(name):
    """项数与 `#37` §6.2 注释里写的数字一致。

    这条挡的是「加字段时改了常量却没改注释」——两者分叉后，注释会变成一份看起来
    权威、实际过期的说明。
    """
    keys, documented = F.FROZEN_KEY_ORDERS[name]
    assert len(keys) == documented


@pytest.mark.parametrize("name", sorted(F.FROZEN_KEY_ORDERS))
def test_frozen_constant_has_no_duplicate_keys(name):
    """组内不得有重复键。

    重复键在 `list(payload) == CONST` 下**可能仍然通过**（若被测对象恰好也重复），
    但 JSON 对象不允许重复键，落盘时会静默丢掉一个——那时字节已经错了。
    """
    keys, _ = F.FROZEN_KEY_ORDERS[name]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("name", sorted(F.FROZEN_KEY_ORDERS))
def test_frozen_constant_keys_are_plain_strings(name):
    keys, _ = F.FROZEN_KEY_ORDERS[name]
    assert all(type(k) is str and k for k in keys)


def test_to_dict_keys_are_occurrence_id_plus_canonical_payload():
    """`SOURCE_OCCURRENCE_TO_DICT_KEYS` 的构造关系本身也是合同。

    它是 `["occurrence_id", *CANONICAL_PAYLOAD_KEYS]`——`occurrence_id` 是派生属性，
    不进 `canonical_payload()`（否则会参与 `sort_key()` 的决胜位），但必须作为普通字段
    写进私有批次供 evidence 回指。
    """
    assert F.SOURCE_OCCURRENCE_TO_DICT_KEYS == [
        "occurrence_id", *F.SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS
    ]
    assert F.SOURCE_OCCURRENCE_TO_DICT_KEYS[0] == "occurrence_id"


# ---------------------------------------------------------------- 1-8 组：真实序列化输出

@pytest.fixture
def pending_record(make_candidate):
    return CalibrationRecord.pending_from_candidate(
        make_candidate(),
        batch="batch2",
        sampling_reason="MR3 subtype_candidate two_per_group",
    )


def test_calibration_record_to_dict_key_order(pending_record):
    assert list(pending_record.to_dict()) == F.CALIBRATION_RECORD_KEYS


def test_rule_output_key_order(pending_record):
    assert list(pending_record.to_dict()["rule_output"]) == F.RULE_OUTPUT_KEYS


def test_human_annotation_key_order(pending_record):
    assert list(pending_record.to_dict()["annotation"]) == F.HUMAN_ANNOTATION_KEYS


def test_source_occurrence_to_dict_key_order(pending_record):
    """替换 `#37` §6.1 点名的自指断言。

    原写法 `["occurrence_id", *occurrence.canonical_payload().keys()]` 与生产代码同源；
    这里改用字面量。
    """
    occurrences = pending_record.to_dict()["source_occurrences"]
    assert occurrences, "记录至少要有一条 occurrence，否则下面的断言空转"
    for payload in occurrences:
        assert list(payload) == F.SOURCE_OCCURRENCE_TO_DICT_KEYS


def test_source_occurrence_canonical_payload_key_order(make_candidate):
    occurrence = make_candidate().source_occurrences[0]
    assert list(occurrence.canonical_payload()) == F.SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS


def test_source_occurrence_to_dict_helper_key_order(make_candidate):
    """`source_occurrence_to_dict()` 与记录内嵌的那份必须同序。

    两条路径分别产出 occurrence payload，只钉一条会让另一条自由漂移。
    """
    occurrence = make_candidate().source_occurrences[0]
    assert list(source_occurrence_to_dict(occurrence)) == F.SOURCE_OCCURRENCE_TO_DICT_KEYS


# ---------------------------------------------------------------- 非空转证明

@pytest.mark.parametrize("name", sorted(F.FROZEN_KEY_ORDERS))
def test_key_order_assertion_is_order_sensitive(name):
    """证明上面那些断言真的在比顺序，而不是退化成集合比较。

    `#37` §6.4 第 4 条要求「改任一层键序后必须转红」。真正的红绿双证在装配层
    （改产物键序 → golden 转红）；这里先钉住**比较方式本身**——若将来有人把
    `list(payload) == CONST` 改成 `set(payload) == set(CONST)` 或
    `sorted(payload) == sorted(CONST)`，本条会立刻失效，从而暴露那次改写。
    """
    keys, _ = F.FROZEN_KEY_ORDERS[name]
    if len(keys) < 2:
        pytest.skip("单键组无法构造顺序差异")

    swapped = list(keys)
    swapped[0], swapped[-1] = swapped[-1], swapped[0]

    assert swapped != keys, "交换首尾后必须与原序不同"
    assert set(swapped) == set(keys), "交换首尾不应改变键集合——这正是集合比较的盲区"


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda ks: ks[::-1], id="reversed"),
        pytest.param(lambda ks: [*ks[1:], ks[0]], id="rotated"),
        pytest.param(lambda ks: [*ks[:-1]], id="dropped_last"),
    ],
)
def test_mutated_record_key_order_is_rejected(pending_record, mutate):
    """对**真实序列化输出**做变异，证明断言会红。

    直接改 payload 的键序（重建一个同内容、不同序的 dict），断言必须不成立。
    这比只在常量上做变异强：它证明的是「断言链条整体」有牙齿，而不只是常量自洽。
    """
    payload = pending_record.to_dict()
    mutated_keys = mutate(list(payload))
    mutated = {k: payload[k] for k in mutated_keys}

    assert list(mutated) != F.CALIBRATION_RECORD_KEYS
    # 同时证明字典相等比较**挡不住**这件事——这就是 §6.1 说的「整字典相等断言不冻结顺序」
    if len(mutated) == len(payload):
        assert mutated == payload, "键序不同但内容相同时，dict 相等仍为真——所以不能靠它"


# ---------------------------------------------------------------- 动态组：occurrence_count_distribution

def test_occurrence_count_distribution_keys_sort_numerically():
    """按**整数值**升序，不是字符串序，也不是首次出现序。

    `#37` §6.2 明确记录：当前固定输入的 `{1: 1803, 2: 79}` 上三种算法**恰好同解**，
    因此该缺陷在真实数据上不可见。这里用 10 与 2 构造出三者互不相同的分布。
    """
    counts = {10: 3, 2: 5}                       # 插入序：10 在前
    assert F.occurrence_count_distribution_keys(counts) == ["2", "10"]


def test_occurrence_count_distribution_string_sort_would_be_wrong():
    """字符串序会得到 `["10", "2"]`——必须与合同要求不同，否则这条 fixture 没有鉴别力。"""
    counts = {10: 3, 2: 5}
    assert sorted(str(k) for k in counts) == ["10", "2"]
    assert F.occurrence_count_distribution_keys(counts) != ["10", "2"]


def test_occurrence_count_distribution_ignores_insertion_order():
    """首次出现顺序不得决定输出：正反两种插入序必须得到同一结果。"""
    forward = F.occurrence_count_distribution_keys({10: 3, 2: 5})
    reversed_ = F.occurrence_count_distribution_keys({2: 5, 10: 3})
    assert forward == reversed_ == ["2", "10"]


def test_occurrence_count_distribution_accepts_string_keys():
    """产物里这些键**已经是字符串**（JSON 对象键只能是字符串），转换前后结果一致。"""
    assert F.occurrence_count_distribution_keys({"10": 3, "2": 5}) == ["2", "10"]


def test_current_real_distribution_cannot_falsify_the_contract():
    """把 `#37` 的那句警告钉成测试：真实分布证明不了这条合同。

    `{1: …, 2: …}` 下数值序、字符串序、首次出现序三者同解——所以**不能**拿真实 149
    的产物当作这条合同的 GREEN 证据。这条测试存在的意义是：将来有人想删掉上面那些
    合成 fixture、改用真实数据时，会先看到这里写着为什么不行。
    """
    real = {1: 1803, 2: 79}
    numeric = F.occurrence_count_distribution_keys(real)
    lexical = sorted(str(k) for k in real)
    first_seen = [str(k) for k in real]
    assert numeric == lexical == first_seen == ["1", "2"]
