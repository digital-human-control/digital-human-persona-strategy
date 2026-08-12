"""`batch_bundle_digest_payload_v1` 的合同（`#37` §1.4，`#24` PR3 RED-C）。

## 冻结的是 payload，不是一个叫 `batch_bundle_digest_v1` 的函数

`#37` §1.4 逐字冻结的是：

    batch_bundle_digest_payload_v1(entries) -> bytes
    private_batch_bundle_sha256 = hashlib.sha256(payload).hexdigest()

以及**算法版本名** `batch_bundle_digest_v1`。它没有同等明确地要求存在一个同名 Python
callable——装配层可以直接 `hashlib.sha256(payload).hexdigest()`，也可以自己抽 helper。
**不要用测试把一个算法版本名升级成永久公开 API。** 所以本文件只 import payload 函数，
digest 由测试自己用 `hashlib` 算，期望值是字面量。

## 与 §1.5 的参数几乎处处相反

    §1.4 摘要载荷    sort_keys=True    紧凑分隔符    无缩进    无尾随 LF
    §1.5 产物字节    sort_keys=False   `": "` 冒号   indent=2  恰好一个尾随 LF

前者要「同一集合永远同一字节」，所以彻底归一化；后者要给人读。抽成一个「通用 canonical
serializer」会同时破坏两边。

## 归一化的两个维度必须分别证明

条目**之间**的顺序由 `sorted(key=path)` 消除；条目**内部**三个键的顺序由
`sort_keys=True` 消除。`#37` §1.4 点名：只按 path 排序解决不了条目内键序，实测相同值、
不同键序会产生不同字节与不同摘要。所以下面两条各测各的，不合并。
"""
from __future__ import annotations

import hashlib
import json

import pytest

from evaluation.characterbench.calibration.io.serialize_batches import (
    batch_bundle_digest_payload_v1,
)

#: batch1 的 sha 刻意**大于** batch2 的，batch1 的 record_count 也刻意大于 batch2 的。
#: 这样「按 path 排序」与「按 sha256 排序」「按 record_count 排序」给出**相反**的次序，
#: 排序键写错时才会转红。
#:
#: 初版用的是 `"1"*64` 与 `"abcdef…"`、58 与 91，三种排序键**恰好同解**——注入「改成
#: 按 sha256 排序」时 505 条全绿。这与 `#37` §6.2 记录的
#: `occurrence_count_distribution` 是同一类陷阱：真实数据上三种算法碰巧一致，缺陷因此
#: 不可见。计数也换成明显合成的 7 / 3，免得与真实的 58 / 91 两批规模混淆。
BATCH1_SHA = "f" * 64
BATCH2_SHA = "0123456789abcdef" * 4

ENTRIES = [
    {"path": "batch1.json", "sha256": BATCH1_SHA, "record_count": 7},
    {"path": "batch2.json", "sha256": BATCH2_SHA, "record_count": 3},
]

#: 手工冻结的 canonical payload。写成分段字面量是为了让「无空格、键按字母序、无缩进」
#: 直接可读；`"".join` 不引入任何分隔符。
GOLDEN_PAYLOAD = "".join([
    '[',
    '{"path":"batch1.json","record_count":7,"sha256":"', BATCH1_SHA, '"}',
    ',',
    '{"path":"batch2.json","record_count":3,"sha256":"', BATCH2_SHA, '"}',
    ']',
]).encode("utf-8")

#: 独立算出后粘贴，用来校验上面这段拼装本身。
GOLDEN_PAYLOAD_LENGTH = 233
GOLDEN_BUNDLE_SHA256 = "8f654412f685ae985f2d472e9cf611089590c7cd6ef82b74e16ccafb8da5d4f9"


def reordered_keys(entry):
    """同内容、键插入序颠倒的 entry。"""
    return {key: entry[key] for key in reversed(list(entry))}


# ---------------------------------------------------------------- 元测试：golden 自身

def test_golden_payload_matches_independently_computed_values():
    """先证明拼装是对的，再拿它去证明生产代码。"""
    assert len(GOLDEN_PAYLOAD) == GOLDEN_PAYLOAD_LENGTH
    assert hashlib.sha256(GOLDEN_PAYLOAD).hexdigest() == GOLDEN_BUNDLE_SHA256


def test_fixture_entry_key_order_is_not_alphabetical():
    """`sort_keys=True` 的可证伪前提：fixture 的插入序不是字母序。

    否则 `sort_keys=True` 与 `False` 输出相同，这份 golden 就证明不了那个参数。
    """
    assert list(ENTRIES[0]) != sorted(ENTRIES[0])


def test_fixture_discriminates_between_candidate_sort_keys():
    """`key=path` 的可证伪前提：三种排序键必须给出不同次序。

    初版 fixture（`"1"*64` / `"abcdef…"`，58 / 91）上三者**同解**，注入「改成按 sha256
    排序」时 505 条全绿。这条把区分度本身钉成断言，防止日后有人「顺手」把 fixture 改回
    看起来整齐的值，让排序键的证明悄悄失效。
    """
    by_path = [entry["path"] for entry in sorted(ENTRIES, key=lambda e: e["path"])]
    by_sha = [entry["path"] for entry in sorted(ENTRIES, key=lambda e: e["sha256"])]
    by_count = [entry["path"] for entry in sorted(ENTRIES, key=lambda e: e["record_count"])]

    assert by_path == ["batch1.json", "batch2.json"]
    assert by_sha != by_path
    assert by_count != by_path


def test_ensure_ascii_is_unfalsifiable_for_this_input_domain():
    """`ensure_ascii=False` 在本函数上**无法证伪**，如实记下来而不是假装覆盖了。

    校验层把输入域限死成纯 ASCII：`path` 只能是两个冻结逻辑名，`sha256` 只能是十六进制，
    `record_count` 是整数，三个键名也都是 ASCII。因此 payload 永远不含非 ASCII 字符，
    `ensure_ascii` 取 `True` 或 `False` 输出完全相同——实测注入 `ensure_ascii=True` 后
    505 条全绿。

    这与 `#37` §6.2 的 `occurrence_count_distribution` 是同一类记录：**不能**因为"测试
    全绿"就认为这个参数受到了保护。它在 `calibration_artifact_json_bytes_v1` 那边是被
    真实覆盖的（那里的载荷含中文），本合同这一份靠的是输入域约束。

    本条**刻意不调用生产函数**：它陈述的是 fixture 与 `json` 的性质，不是生产行为。
    掺进一次生产调用会让它在任何别的注入下也跟着变红，失败信息就不再只有一个含义。
    """
    normalized = sorted(ENTRIES, key=lambda entry: entry["path"])
    common = {"sort_keys": True, "separators": (",", ":"), "allow_nan": False}

    assert json.dumps(normalized, ensure_ascii=False, **common) == json.dumps(
        normalized, ensure_ascii=True, **common
    )
    assert GOLDEN_PAYLOAD.decode("utf-8").isascii()


# ---------------------------------------------------------------- golden vector

def test_payload_matches_the_golden():
    assert batch_bundle_digest_payload_v1(ENTRIES) == GOLDEN_PAYLOAD


def test_returns_bytes_not_str():
    assert type(batch_bundle_digest_payload_v1(ENTRIES)) is bytes


def test_bundle_sha256_matches_the_frozen_digest():
    """`private_batch_bundle_sha256` 的算法是 `sha256(payload).hexdigest()`。

    这里由**测试**做这一步，而不是要求生产侧存在一个 `batch_bundle_digest_v1()`
    callable——合同冻结的是算法与版本名，不是那个符号。
    """
    payload = batch_bundle_digest_payload_v1(ENTRIES)
    assert hashlib.sha256(payload).hexdigest() == GOLDEN_BUNDLE_SHA256


def test_repeated_calls_are_byte_identical():
    assert batch_bundle_digest_payload_v1(ENTRIES) == batch_bundle_digest_payload_v1(ENTRIES)


# ---------------------------------------------------------------- 归一化维度 1：条目之间

def test_entry_order_does_not_change_the_payload():
    assert batch_bundle_digest_payload_v1(ENTRIES[::-1]) == GOLDEN_PAYLOAD


def test_payload_lists_paths_in_ascending_order():
    """`sorted(key=path)` 的可观察后果：batch1 一定排在 batch2 前面。"""
    payload = batch_bundle_digest_payload_v1(ENTRIES[::-1]).decode("utf-8")
    assert payload.index("batch1.json") < payload.index("batch2.json")


def test_container_type_does_not_change_the_payload():
    assert batch_bundle_digest_payload_v1(tuple(ENTRIES)) == GOLDEN_PAYLOAD


# ---------------------------------------------------------------- 归一化维度 2：条目之内

def test_entry_internal_key_order_does_not_change_the_payload():
    """`sort_keys=True`：条目内三个键的插入序不得影响字节。

    `#37` §1.4 点名——只按 path 排序解决条目**之间**的顺序，条目**内部**仍未定义；
    实测相同值、不同键序会产生不同字节与不同摘要。
    """
    shuffled = [reordered_keys(entry) for entry in ENTRIES]
    assert [list(entry) for entry in shuffled] != [list(entry) for entry in ENTRIES]
    assert batch_bundle_digest_payload_v1(shuffled) == GOLDEN_PAYLOAD


def test_without_sort_keys_the_bytes_would_differ():
    """把上一条的理由复现成可观察事实，不是引用合同里的一句话。"""
    shuffled = [reordered_keys(entry) for entry in ENTRIES]
    loose = json.dumps(shuffled, ensure_ascii=False, sort_keys=False,
                       separators=(",", ":"), allow_nan=False)
    assert loose.encode("utf-8") != GOLDEN_PAYLOAD


def test_keys_appear_in_alphabetical_order_inside_each_entry():
    payload = batch_bundle_digest_payload_v1(ENTRIES).decode("utf-8")
    first = payload[: payload.index("},")]
    assert first.index('"path"') < first.index('"record_count"') < first.index('"sha256"')


# ---------------------------------------------------------------- 字节形态

def test_payload_is_compact_with_no_whitespace():
    """紧凑分隔符 `(",", ":")`：payload 里不得出现空格、换行或制表符。"""
    payload = batch_bundle_digest_payload_v1(ENTRIES)
    for char in (b" ", b"\n", b"\r", b"\t"):
        assert char not in payload


def test_payload_has_no_trailing_lf():
    """与 §1.5 的产物字节**规则相反**：摘要 payload 无尾随 LF，且不写盘。"""
    payload = batch_bundle_digest_payload_v1(ENTRIES)
    assert not payload.endswith(b"\n")
    assert payload.endswith(b"}]")


def test_payload_has_no_bom():
    payload = batch_bundle_digest_payload_v1(ENTRIES)
    assert not payload.startswith(b"\xef\xbb\xbf")
    assert payload.startswith(b"[")


def test_payload_is_utf8_and_round_trips_as_json():
    payload = batch_bundle_digest_payload_v1(ENTRIES)
    decoded = json.loads(payload.decode("utf-8"))
    assert [entry["path"] for entry in decoded] == ["batch1.json", "batch2.json"]


# ---------------------------------------------------------------- 只取三个键

def test_extra_keys_are_rejected_not_silently_dropped():
    """合同的 `normalized` 只摘三个键，但**多余键必须先被校验层拒绝**。

    若校验层放行、由这里静默丢弃，一个带多余字段的错误 entry 会产出看起来正常的摘要。
    """
    with pytest.raises(ValueError, match="path/sha256/record_count"):
        batch_bundle_digest_payload_v1([
            {**ENTRIES[0], "extra": 1},
            ENTRIES[1],
        ])


# ---------------------------------------------------------------- 校验层真的被调用了

def test_invalid_entries_raise_before_any_payload_is_produced():
    """摘要路径必须经过 `validate_batch_bundle_entries_v1`。

    合同把校验写在函数第一行。缺了它，`sha256` 写成大写 / int / null 都不会抛错，
    而是产出一个**看起来正常的错误摘要**（`#37` §1.4 实测表）。
    """
    with pytest.raises(ValueError, match="64 位小写十六进制"):
        batch_bundle_digest_payload_v1([
            {"path": "batch1.json", "sha256": "A" * 64, "record_count": 58},
            ENTRIES[1],
        ])


def test_every_entry_passes_through_the_validator(monkeypatch):
    """spy：校验器必须被真的调用，而不是「合法输入正好也能算对」。

    没有这一条时，把第一行的校验删掉，全部 golden 仍然全绿——只有非法输入用例会红，
    那是间接证据。patch 的是 `serialize_batches` 模块内的名字（同模块内定义，改模块
    属性即可拦截）。
    """
    from evaluation.characterbench.calibration.io import serialize_batches

    seen = []
    original = serialize_batches.validate_batch_bundle_entries_v1

    def spy(entries):
        seen.append(entries)
        return original(entries)

    monkeypatch.setattr(serialize_batches, "validate_batch_bundle_entries_v1", spy)

    assert serialize_batches.batch_bundle_digest_payload_v1(ENTRIES) == GOLDEN_PAYLOAD
    assert len(seen) == 1


def test_input_is_neither_reordered_nor_rewritten():
    """摘要函数不得就地排序调用方的 entries。

    输入刻意用逆序——正序输入上，`entries.sort()` 与 `sorted(entries)` 观察不到差别。
    """
    entries = [dict(entry) for entry in ENTRIES][::-1]
    snapshot = [dict(entry) for entry in entries]
    batch_bundle_digest_payload_v1(entries)
    assert entries == snapshot


# ---------------------------------------------------------------- 摘要的鉴别力

@pytest.mark.parametrize(
    "mutation",
    [
        pytest.param({"record_count": 8}, id="record_count"),
        pytest.param({"sha256": "e" * 64}, id="sha256"),
    ],
)
def test_any_field_change_changes_the_digest(mutation):
    """三个键都进摘要——改任意一个必须改变字节。

    只测 golden 相等时，某个键被漏掉不会被发现（漏掉的那个键的值再怎么变都不影响输出）。
    `path` 不在这里测：它只能取两个冻结值，换掉就被校验层拒绝，改不出合法变体。
    """
    mutated = [{**ENTRIES[0], **mutation}, ENTRIES[1]]
    assert batch_bundle_digest_payload_v1(mutated) != GOLDEN_PAYLOAD
