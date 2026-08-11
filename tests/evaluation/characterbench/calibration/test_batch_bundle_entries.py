"""`validate_batch_bundle_entries_v1` 的合同（`#37` §1.4，`#24` PR3 RED-B）。

## 本文件只测 entry 自身的合法输入域

**不碰 decoded batch。** `record_count == len(decoded_batch["records"])` 这条交叉关系
**不属于**本函数——它的签名只有 `entries`，没有 decoded batch 可比。把它塞进来只会逼出
第二个参数，那正是 `#37` §7.3 分层要防的事。该检查在 RED-2 装配层，组装
`BatchFileIdentity` 之前做。

## 为什么这一层不是形式主义

`#37` §1.4 实测记录：缺这些检查时**不会抛异常，而是产出一个看起来正常的错误摘要**。

| `sha256` 取值 | 没有该检查时 |
| --- | --- |
| 64 位大写十六进制 | `json.dumps` 正常，产出**不同的** bundle 摘要 |
| `123`（int） | 序列化成 `"sha256":123`，合法 JSON |
| `null` | 序列化成 `null`，合法 JSON |

那个值要写进公开 manifest 当承诺，并且是全部 `completed_decisions.json` 的绑定锚。
所以下面每条 sha256 负例都断言 **raise**，并另有一条把「不检查时确实静默通过」复现出来。

## 错误匹配只钉稳定类别

`match=` 一律只匹配 `dict` / `str` / `int` / `bool` / `path` / `sha256` / `record_count`
这些标识符，或「64 位小写十六进制」这类类别词，**不冻结整句 prose**。目的是让断言在
「被另一层错误提前满足」时能露出来，而不是把文案变成合同。
"""
from __future__ import annotations

import json

import pytest

from evaluation.characterbench.calibration.io.serialize_batches import (
    BATCH_BUNDLE_PATHS_V1,
    validate_batch_bundle_entries_v1,
)

BATCH1_SHA = "1111111111111111111111111111111111111111111111111111111111111111"
BATCH2_SHA = "abcdef0123456789" * 4  # 64 位小写十六进制


def make_entries(first=None, second=None):
    """两条合法 entry，可按需覆盖字段。58 / 91 是 `#24` 已公开的两批规模。"""
    entry1 = {"path": "batch1.json", "sha256": BATCH1_SHA, "record_count": 58}
    entry2 = {"path": "batch2.json", "sha256": BATCH2_SHA, "record_count": 91}
    entry1.update(first or {})
    entry2.update(second or {})
    return [entry1, entry2]


# ---------------------------------------------------------------- 合法输入

def test_valid_entries_pass_and_return_none():
    assert validate_batch_bundle_entries_v1(make_entries()) is None


def test_entry_order_does_not_matter():
    """校验器不管条目顺序——排序是 `batch_bundle_digest_payload_v1` 的事。"""
    assert validate_batch_bundle_entries_v1(make_entries()[::-1]) is None


def test_accepts_any_collection_not_just_list():
    assert validate_batch_bundle_entries_v1(tuple(make_entries())) is None


def test_zero_record_count_is_legal():
    """`>= 0`，不是 `> 0`。空批次是合法状态，抽样核心自己允许空结果。"""
    assert validate_batch_bundle_entries_v1(make_entries({"record_count": 0})) is None


def test_input_is_neither_reordered_nor_rewritten():
    """校验器不得就地改写调用方的 entries。

    **输入刻意用逆序。** `make_entries()` 本来就是 batch1/batch2 序，若校验器「顺手」
    `entries.sort(key=...)`，在正序输入上完全观察不到。排序是
    `batch_bundle_digest_payload_v1` 的职责，校验器越权排序会改掉调用方手里的顺序。
    列表相等比较是顺序敏感的，所以下面一条断言同时覆盖顺序与内容。

    **这条测不到的一类，说清楚：** 对已经合法的输入做幂等归一化（例如再 `.lower()`
    一次 sha256）在任何能走到那一步的输入上都是空操作，本条永远抓不到——实测注入后
    483 全绿。真正危险的是「先归一化再校验」，那会让大写 sha 被接受，由
    `test_sha256_must_be_64_lowercase_hex[64_uppercase]` 抓住。两种注入分别落在两条上，
    不是同一条测试的两种表现。
    """
    entries = make_entries()[::-1]
    snapshot = [dict(entry) for entry in entries]
    validate_batch_bundle_entries_v1(entries)
    assert entries == snapshot


def test_frozen_path_tuple_is_exported_and_ordered():
    """`BATCH_BUNDLE_PATHS_V1` 是合同常量，不是实现细节。"""
    assert BATCH_BUNDLE_PATHS_V1 == ("batch1.json", "batch2.json")


# ---------------------------------------------------------------- 条目数量

@pytest.mark.parametrize("count", [0, 1, 3])
def test_entry_count_must_be_exactly_two(count):
    entries = (make_entries() * 2)[:count]
    with pytest.raises(ValueError, match="2 个 entry"):
        validate_batch_bundle_entries_v1(entries)


# ---------------------------------------------------------------- entry 类型

def test_entry_must_be_a_dict():
    with pytest.raises(TypeError, match="dict"):
        validate_batch_bundle_entries_v1([make_entries()[0], ["path", "sha256"]])


def test_list_entry_fails_at_the_type_check_not_at_indexing():
    """`#37` §1.4 点名的那条：`set(entry)` 接受任意可迭代对象。

    `["path", "sha256", "record_count"]` 能通过键集合检查，要到下一行索引时才炸成
    `TypeError: list indices must be integers`——错误信息指向错误的位置。这里断言消息
    里出现的是 `dict`（我们自己那道检查），而不是 `list indices`。
    """
    fake = ["path", "sha256", "record_count"]
    assert set(fake) == {"path", "sha256", "record_count"}, "前提：它确实骗得过键集合检查"

    with pytest.raises(TypeError) as excinfo:
        validate_batch_bundle_entries_v1([make_entries()[0], fake])
    assert "list indices" not in str(excinfo.value)
    assert "dict" in str(excinfo.value)


def test_subclass_of_dict_is_rejected():
    """`type(...) is not dict`，不是 `isinstance`。

    `dict` 子类可以重载 `__getitem__` / `keys()`，让校验看到的值与序列化拿到的值不同。
    """
    class SneakyDict(dict):
        pass

    entries = make_entries()
    with pytest.raises(TypeError, match="dict"):
        validate_batch_bundle_entries_v1([entries[0], SneakyDict(entries[1])])


# ---------------------------------------------------------------- 键集合

@pytest.mark.parametrize(
    "entry, reason",
    [
        pytest.param({"path": "batch2.json", "sha256": BATCH2_SHA}, "缺 record_count", id="missing_key"),
        pytest.param(
            {"path": "batch2.json", "sha256": BATCH2_SHA, "record_count": 91, "extra": 1},
            "多了 extra", id="extra_key",
        ),
        pytest.param({}, "空 dict", id="empty_dict"),
    ],
)
def test_entry_keys_must_be_exactly_three(entry, reason):
    with pytest.raises(ValueError, match="path/sha256/record_count"):
        validate_batch_bundle_entries_v1([make_entries()[0], entry])


# ---------------------------------------------------------------- path

@pytest.mark.parametrize(
    "bad_path",
    [
        pytest.param(2, id="int"),
        pytest.param(None, id="none"),
        pytest.param(b"batch2.json", id="bytes"),
    ],
)
def test_path_must_be_str(bad_path):
    with pytest.raises(TypeError, match="path 必须是 str"):
        validate_batch_bundle_entries_v1(make_entries(second={"path": bad_path}))


@pytest.mark.parametrize(
    "bad_path",
    [
        pytest.param("./batch2.json", id="dot_slash"),
        pytest.param("data/characterbench/calibration/batch2.json", id="full_path"),
        pytest.param("batches\\batch2.json", id="windows_backslash"),
        pytest.param("batch3.json", id="unknown_name"),
        pytest.param("BATCH2.JSON", id="uppercase"),
        pytest.param("batch2.json ", id="trailing_space"),
    ],
)
def test_path_is_a_logical_name_not_a_filesystem_path(bad_path):
    """`#37` §1.4：`path` 是 bundle 内的逻辑名称，磁盘位置由公开 manifest 的
    `private_payload_location` 表达，不参与摘要。

    反斜杠那条不是理论担忧——合同记录了实测：`str(Path("batches") / "batch2.json")`
    在 Windows 上产出 `'batches\\\\batch2.json'`。
    """
    with pytest.raises(ValueError, match="batch1.json"):
        validate_batch_bundle_entries_v1(make_entries(second={"path": bad_path}))


def test_duplicate_paths_are_rejected_before_the_set_check():
    """两条都叫 batch1.json 时，报的应该是「重复」而不是「集合不对」。

    两条检查都会不满足，顺序决定诊断质量：重复是上游把同一个文件登记了两次，和
    「名字写错」是不同的缺陷。
    """
    with pytest.raises(ValueError, match="不得重复"):
        validate_batch_bundle_entries_v1(make_entries(second={"path": "batch1.json"}))


# ---------------------------------------------------------------- sha256：四条负例各自独立

@pytest.mark.parametrize(
    "bad_sha",
    [
        pytest.param(123, id="int"),
        pytest.param(None, id="none"),
        pytest.param(b"a" * 64, id="bytes"),
    ],
)
def test_sha256_must_be_str(bad_sha):
    with pytest.raises(TypeError, match="sha256 必须是 str"):
        validate_batch_bundle_entries_v1(make_entries(second={"sha256": bad_sha}))


@pytest.mark.parametrize(
    "bad_sha",
    [
        pytest.param("a" * 63, id="63_chars"),
        pytest.param("a" * 65, id="65_chars"),
        pytest.param("A" * 64, id="64_uppercase"),
        pytest.param("g" * 64, id="64_non_hex"),
        pytest.param("a" * 63 + "\n", id="trailing_newline"),
        pytest.param("", id="empty"),
    ],
)
def test_sha256_must_be_64_lowercase_hex(bad_sha):
    with pytest.raises(ValueError, match="64 位小写十六进制"):
        validate_batch_bundle_entries_v1(make_entries(second={"sha256": bad_sha}))


def test_sha256_uses_fullmatch_not_search():
    """64 位合法十六进制**嵌在**更长的串里必须拒绝。

    `re.search` 会在 `"zz" + "a"*64 + "zz"` 里找到一段合法子串并放行——那时校验通过，
    却把一个错的 sha 写进了摘要。
    """
    with pytest.raises(ValueError, match="64 位小写十六进制"):
        validate_batch_bundle_entries_v1(
            make_entries(second={"sha256": "zz" + "a" * 64 + "zz"})
        )


def test_sha256_error_does_not_echo_the_value():
    """摘要值是私有批次的身份，不进日志与 CI 输出。"""
    leaky = "A" * 64
    with pytest.raises(ValueError) as excinfo:
        validate_batch_bundle_entries_v1(make_entries(second={"sha256": leaky}))
    assert leaky not in str(excinfo.value)


@pytest.mark.parametrize(
    "silent_bad_sha",
    [
        pytest.param("A" * 64, id="uppercase"),
        pytest.param(123, id="int"),
        pytest.param(None, id="null"),
    ],
)
def test_without_the_check_these_would_serialize_silently(silent_bad_sha):
    """复现 `#37` §1.4 的实测表：这三种输入**不会**在序列化阶段抛错。

    也就是说缺了校验层，失败模式不是异常，而是一个看起来正常的错误
    `private_batch_bundle_sha256`。这条测试证明校验层挡住的是**静默错值**，而不是
    「反正 json 会炸」。
    """
    payload = [{"path": "batch1.json", "sha256": silent_bad_sha, "record_count": 58}]
    assert json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


# ---------------------------------------------------------------- record_count

@pytest.mark.parametrize(
    "bad_count",
    [
        pytest.param("58", id="str"),
        pytest.param(58.0, id="float"),
        pytest.param(None, id="none"),
    ],
)
def test_record_count_must_be_int(bad_count):
    with pytest.raises(TypeError, match="record_count 必须是 int"):
        validate_batch_bundle_entries_v1(make_entries(second={"record_count": bad_count}))


@pytest.mark.parametrize("flag", [True, False])
def test_bool_record_count_is_rejected(flag):
    """`#37` §1.4 实测：`record_count=True` 序列化成 `true` 而非 `1`，字节不同；
    而 `isinstance(True, int)` 为真，挡不住它。所以必须是 `type(v) is int`。
    """
    assert isinstance(flag, int), "前提：bool 是 int 子类，isinstance 放行"
    with pytest.raises(TypeError, match="record_count 必须是 int"):
        validate_batch_bundle_entries_v1(make_entries(second={"record_count": flag}))


def test_bool_would_serialize_differently():
    """把上一条的理由钉成可观察事实，而不是引用合同里的一句话。"""
    as_bool = json.dumps({"record_count": True}, separators=(",", ":"))
    as_int = json.dumps({"record_count": 1}, separators=(",", ":"))
    assert as_bool != as_int
    assert as_bool == '{"record_count":true}'


@pytest.mark.parametrize("negative", [-1, -58])
def test_record_count_must_be_non_negative(negative):
    with pytest.raises(ValueError, match="不能为负"):
        validate_batch_bundle_entries_v1(make_entries(second={"record_count": negative}))


# ---------------------------------------------------------------- 分层证明

def test_record_count_is_not_cross_checked_against_any_batch_content():
    """本层**不知道**正文里实际有多少条，所以任意非负计数都合法。

    这不是漏洞，是分层：`record_count == len(decoded_batch["records"])` 在 RED-2 装配层
    验证。显式钉住它，免得日后有人看见「计数校验通过」就以为已经和正文核对过。
    """
    assert validate_batch_bundle_entries_v1(
        make_entries({"record_count": 0}, {"record_count": 999999})
    ) is None
