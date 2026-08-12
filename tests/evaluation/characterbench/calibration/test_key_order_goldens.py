"""17 组冻结键序的 synthetic golden 与重排证伪（`#37` §14 第 8 条，`#24` A14-8）。

## §14 回填时查出的缺口

原话是「6.2 的 **17 组**键序常量每一组都有字面量断言；改任一层键序 golden 转红
（红绿双证）」。回填时实测：17/17 确实有字面量断言，但「改键序 golden 转红」只对
**12/16** 个常量成立——另外四个没有任何生产输出消费者：

    CORRECTED_CONSTRAINT_KEYS       键序另有独立字面量断言，但不走该常量（两份真相源）
    OWNER_ANNOTATION_KEYS           PR3 产物里恒为 null，键序不物化
    EVIDENCE_ANNOTATION_KEYS        同上
    SOURCE_DECISION_ARTIFACT_KEYS   PR4 形状，preview.0 中为 null

**「当前没有生产消费者」不等于「不可测试」。** 每一组都可以用 synthetic miniature
独立物化，这正是 `#37` §11.1 要的形态：仓库内只提交完全合成的 miniature golden。

## 为什么不去让 preview.0 产出非法数据

那会为了测试而破坏产物合同。这里换一条路：直接用**测试侧**的键序常量构造最小合成
对象，走生产序列化器，与冻结 golden 比对。产物合同一动不动，也不新增任何生产消费者。

## golden 是转录的字面量，不是运行时算出来的

    assert sha(ser(payload(keys))) == sha(ser(payload(keys)))     恒真，什么都不证明

所以下面的 64 位十六进制串是**一次性生成后转录**进来的。有人改了键序常量、改了序列化
参数、或改了填充值构造方式，这些串都会立刻对不上。

## 键来源是测试侧常量，不是生产常量

`frozen_key_orders.py` 在 `tests/` 下，是测试自己的一份 literal authority。生产端若把
某层键序改了，生产输出比对（`test_public_manifest.py` 等）会红；本文件则钉住「这份
测试侧清单本身」的字节含义，两者互为对照而不是同源。
"""
from __future__ import annotations

import hashlib

import pytest

from evaluation.characterbench.calibration.io.serialize_batches import (
    calibration_artifact_json_bytes_v1,
)

from tests.evaluation.characterbench.calibration import frozen_key_orders as F

#: 一次性生成后**转录**的 golden。绝不在运行时从被测对象重新算。
STATIC_GOLDENS = {
    "ANNOTATION_STATE_PREVIEW0_KEYS":
        "7d485dba9ab18b7cb44f491f0673ef350c5b5a03554a828cd7b561d20829548e",
    "BATCH_FILE_ENTRY_KEYS":
        "e8160f0957a6626478042dd2f2ff906521aed8831858e781ee9f377e695f4221",
    "BATCH_WRAPPER_KEYS":
        "2018695e985b2fe01ef001a01908e6c0dda28d929e2d5a989be20603f9a267c9",
    "CALIBRATION_RECORD_KEYS":
        "8ec8a5ff41d2f0f4670406ec3b8b3c719c52b3402a9bdf50d7a79338b0d1eb76",
    "CORRECTED_CONSTRAINT_KEYS":
        "5ab39e6abff5b4c448d28561cb15e932664b53eb360f7bb1eec09d5056d6788d",
    "EVIDENCE_ANNOTATION_KEYS":
        "6ce6978ff73d6cf0ca79ca65e15d796e6cce0a81de8f94c0b46fd1ec6c8a15ed",
    "HUMAN_ANNOTATION_KEYS":
        "74f1b3891efa4010cff55485acf589a75894f2c15cdff14439558e2068fe9b89",
    "OWNER_ANNOTATION_KEYS":
        "b13f2821c8b0ae96976a0bb2e7a5ef01da1fdb79713a3777b910b65ca1647b3a",
    "PUBLIC_MANIFEST_KEYS":
        "7b01a64dc27adac9bc6fea74f2dd10faf8fc37ecbbd3b799ba68827a8051c115",
    "RECORD_ENVELOPE_KEYS":
        "b2435c44b0cbb783ba18ec6fb0113e50ccbbea20e2870fc3dbda8ad9aa334463",
    "RULE_OUTPUT_KEYS":
        "2b1fc9b1d9329a1306e7034fd8ba3495e4790d16ff5d5c04a818de3e707b0ccc",
    "SELECTION_GROUP_KEYS":
        "2466e6ab08ec473019875f70619bc6aeb74cfb2b9c71ef3804dbaf051928c235",
    "SOURCE_DECISION_ARTIFACT_KEYS":
        "3a3911f0da88bbc917dd4d047c55ab65e36fe00f31b87f6bff329b0a61486335",
    "SOURCE_DECISION_COUNTS_KEYS":
        "e97c534e006e0af5004253a11c52e21f9c186608531dc765c9f6e0d2b17f4437",
    "SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS":
        "72bd280539e6b38428fd325b6537e1e36e97b0fd3166443280a520a2591095eb",
    "SOURCE_OCCURRENCE_TO_DICT_KEYS":
        "26afc66c2933907c8a67efa6f6aeb70d80ca9de421f7e2162cd539fcc3e1aadf",
}

#: 第 17 组：`occurrence_count_distribution` 的动态数字字符串键，按**数值**升序。
#: 用 1/2/10 而不是 1/2/3——字典序与数值序在后者上同解。
DISTRIBUTION_KEYS = ("1", "2", "10")
DISTRIBUTION_GOLDEN = "b70a9ca3df0e0e007ecc869d640c8ff8cdbe293fef0387d1635c36a85b416c77"

GROUP_NAMES = sorted(F.FROZEN_KEY_ORDERS)


def payload(canonical, keys=None) -> dict[str, int]:
    """最小合成对象。**值绑定到键在冻结顺序中的位置，不绑定到它在本次序列中的位置。**

    初版写成 `{key: index for index, key in enumerate(keys)}`，交换首尾时**值也跟着
    换了**——于是「golden 变了」既可能来自键序，也可能来自值，这条断言分不开两者，
    而本文件冻结的恰恰只有键序。`test_dict_equality_would_not_catch_the_reorder`
    因此全部转红（16/16），把这个缺陷当场暴露出来。

    改成按冻结顺序取值之后，重排只改变**插入顺序**，键值对逐个不变：`dict ==` 仍为真，
    而 `sort_keys=False` 的序列化字节必然不同。这才把「键序」单独隔离出来。

    值本身不承载语义，只需确定且可序列化。
    """
    order = {key: index for index, key in enumerate(canonical)}
    return {key: order[key] for key in (canonical if keys is None else keys)}


def digest(canonical, keys=None) -> str:
    return hashlib.sha256(
        calibration_artifact_json_bytes_v1(payload(canonical, keys))
    ).hexdigest()


def swap_ends(keys) -> list[str]:
    swapped = list(keys)
    swapped[0], swapped[-1] = swapped[-1], swapped[0]
    return swapped


# ---------------------------------------------------------------- 覆盖面守卫

def test_every_frozen_group_has_a_golden():
    """注册表新增一组而这里忘了加 golden 时转红。

    少了这条，新增的键序常量会安安静静地没有 golden——而参数化只会跑现有的那些。
    """
    assert set(STATIC_GOLDENS) == set(F.FROZEN_KEY_ORDERS)


def test_the_seventeenth_group_is_the_dynamic_one():
    assert len(STATIC_GOLDENS) == 16
    assert F.DYNAMIC_KEY_ORDER_GROUPS == 1
    assert len(STATIC_GOLDENS) + F.DYNAMIC_KEY_ORDER_GROUPS == F.TOTAL_FROZEN_KEY_ORDER_GROUPS == 17


def test_every_group_has_at_least_two_keys():
    """重排证伪的前提：单键组无法构造顺序差异。

    实测最短组是 2 键（`OWNER_ANNOTATION_KEYS` / `EVIDENCE_ANNOTATION_KEYS`），
    所以 17 组**全部**可证伪，没有需要豁免的。
    """
    short = {n for n, (keys, _) in F.FROZEN_KEY_ORDERS.items() if len(keys) < 2}
    assert short == set(), short
    assert len(DISTRIBUTION_KEYS) >= 2


# ---------------------------------------------------------------- 16 个静态组

@pytest.mark.parametrize("name", GROUP_NAMES)
def test_group_matches_its_transcribed_golden(name):
    keys, _ = F.FROZEN_KEY_ORDERS[name]
    assert digest(keys) == STATIC_GOLDENS[name]


@pytest.mark.parametrize("name", GROUP_NAMES)
def test_reordering_the_group_breaks_the_golden(name):
    """**红绿双证的红那一半**：改键序，golden 必须对不上。

    这是 §14 第 8 条真正要的东西。之前四个没有生产消费者的常量因此没有这一半——
    「当前产物里不出现」不等于「不可测试」。
    """
    keys, _ = F.FROZEN_KEY_ORDERS[name]
    reordered = swap_ends(keys)

    assert set(reordered) == set(keys), "交换首尾不改变键集合——集合比较的盲区"
    assert payload(keys, reordered) == payload(keys), "键值对逐个不变，只有插入顺序变了"
    assert digest(keys, reordered) != STATIC_GOLDENS[name]


@pytest.mark.parametrize("name", GROUP_NAMES)
def test_dict_equality_would_not_catch_the_reorder(name):
    """为什么必须比字节而不是比 dict（`#37` §6.1）。

    键序不同、内容相同时 `dict.__eq__` 仍为真——整字典相等断言**不冻结顺序**。
    """
    keys, _ = F.FROZEN_KEY_ORDERS[name]
    assert payload(keys, swap_ends(keys)) == payload(keys)


# ---------------------------------------------------------------- 第 17 组（动态）

def test_distribution_matches_its_transcribed_golden():
    assert digest(DISTRIBUTION_KEYS) == DISTRIBUTION_GOLDEN


def test_distribution_numeric_order_is_not_lexicographic():
    """夹具的可证伪前提：1/2/10 上数值序与字典序**不同解**。

    用 1/2/3 时两者同解，「按数值排」的实现与「按字符串排」的实现产出相同字节，
    下面那条重排断言就失去鉴别力。
    """
    assert sorted(DISTRIBUTION_KEYS, key=int) == ["1", "2", "10"]
    assert sorted(DISTRIBUTION_KEYS) == ["1", "10", "2"]


def test_lexicographic_distribution_order_breaks_the_golden():
    assert digest(DISTRIBUTION_KEYS, sorted(DISTRIBUTION_KEYS)) != DISTRIBUTION_GOLDEN


# ---------------------------------------------------------------- golden 不是自证

def test_the_goldens_are_transcribed_not_recomputed():
    """本文件的可信度前提。

    golden 若在运行时由同一个 `digest()` 算出，`assert digest(k) == digest(k)` 恒真，
    整份文件什么都不证明。这条断言 golden 表里的值是**字面量**：全部为 64 位小写
    十六进制字符串，且互不相同（16 组不同键序不可能碰撞出同一个 SHA）。
    """
    values = list(STATIC_GOLDENS.values()) + [DISTRIBUTION_GOLDEN]
    assert all(isinstance(v, str) and len(v) == 64 for v in values)
    assert all(c in "0123456789abcdef" for v in values for c in v)
    assert len(set(values)) == len(values), "17 个 golden 必须互不相同"
