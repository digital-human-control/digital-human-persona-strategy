"""私有批次装配的合同（`#37` §2，`#24` PR3 RED-2A）。

## 本档只做内存对象

不碰 `BundleIdentity`、manifest、preview.0、writer。这一层要冻结的是「从
`CalibrationCoreBuild` 到两份 wrapper payload」这段纯内存变换，以及**送进摘要函数的
参数长什么样**。

## 为什么 serializer 必须收完整 build

`#37` §2.4：`selection_group` 归属只能从完整 build 唯一推导。只收 `records` 列表时，
实现者只剩两条路——「按 manifest 计数切连续片段」或「从 `sampling_reason` 文本反推」，
两者都是把合同交给实现者去猜。envelope 的存在理由也在这里：`CalibrationRecord` 本身
没有 `selection_group` 字段。

## 摘要参数证明

`candidate_id_digest_v1` 的签名是 `Collection[str]`，`set` 是合法 `Collection`——所以
**原语自己没有能力**发现调用方先 `set()` 造成的信息丢失（见
`test_candidate_id_digest.py::test_set_input_can_never_trigger_the_duplicate_check`）。
那条防线只能在这里：spy 捕获实参，逐项逐序比对，并断言它是有序容器而不是 set-like。

断言的是**有序、可保留重复的信息载体**，不是「必须是 tuple」——`tuple` 与 `list` 都接受。

## 夹具来自 test_build_calibration_set

直接复用那边的 `synthetic_context`，而不是另起一份：它是仓库里唯一一份能通过全部七条
core invariant 的合成 build，重写一份等于让两份夹具各自漂移，而漂移的那一份会先在这里
悄悄放宽。
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from evaluation.characterbench.calibration import build_calibration_set as build_module
from evaluation.characterbench.calibration.build_calibration_set import (
    SELECTION_GROUP_ORDER,
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import serialize_batches
from evaluation.characterbench.calibration.io.serialize_batches import (
    CALIBRATION_BATCH_VERSION_V1,
    build_private_batch_payloads_v1,
)

from tests.evaluation.characterbench.calibration import frozen_key_orders as F
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)

BATCH2_GROUP_ORDER = SELECTION_GROUP_ORDER[1:]


@pytest.fixture
def build(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


@pytest.fixture
def payloads(build):
    return build_private_batch_payloads_v1(build)


# ---------------------------------------------------------------- 输入契约

def test_requires_a_full_core_build_not_a_record_list(build):
    """`#37` §2.4：只收 records 列表时，组归属只能靠猜。"""
    with pytest.raises(TypeError, match="CalibrationCoreBuild"):
        build_private_batch_payloads_v1(list(build.all_records))


def test_core_invariants_run_before_anything_is_assembled(build, monkeypatch):
    """核心不变量必须**先**跑，而且要在摘要计算之前。

    手工拼出来的 `CalibrationCoreBuild` 是 PR3 的真实入口（`build_calibration_set.py`
    的 `group()` 注释写明了这一点），它没有任何不变量先跑过。顺序也是合同的一部分：
    先算摘要再校验，等于在一个可能自相矛盾的分组上先产出了值。
    """
    order = []
    original_invariants = build_module.assert_calibration_core_invariants
    original_digest = serialize_batches.candidate_id_digest_v1

    def spy_invariants(target):
        order.append("invariants")
        return original_invariants(target)

    def spy_digest(ids):
        order.append("digest")
        return original_digest(ids)

    monkeypatch.setattr(
        serialize_batches, "assert_calibration_core_invariants", spy_invariants
    )
    monkeypatch.setattr(serialize_batches, "candidate_id_digest_v1", spy_digest)

    build_private_batch_payloads_v1(build)

    assert order.count("invariants") == 1
    assert order[0] == "invariants", order


def test_invariant_violation_stops_assembly(build):
    """不变量不通过时不得产出任何 payload。"""
    corrupted = replace(build, selection_groups=build.selection_groups[:-1])
    with pytest.raises(AssertionError):
        build_private_batch_payloads_v1(corrupted)


# ---------------------------------------------------------------- wrapper schema

def test_wrapper_key_order_is_frozen(payloads):
    """`sort_keys=False` 下键序直接进字节，期望值取自字面量常量。"""
    assert list(payloads.batch1) == F.BATCH_WRAPPER_KEYS
    assert list(payloads.batch2) == F.BATCH_WRAPPER_KEYS


def test_batch_ids_are_batch1_and_batch2(payloads):
    assert payloads.batch1["batch_id"] == "batch1"
    assert payloads.batch2["batch_id"] == "batch2"


def test_both_files_share_one_calibration_batch_version(payloads):
    assert payloads.batch1["calibration_batch_version"] == CALIBRATION_BATCH_VERSION_V1
    assert payloads.batch2["calibration_batch_version"] == CALIBRATION_BATCH_VERSION_V1
    assert CALIBRATION_BATCH_VERSION_V1 == "a3_mc_batch_v0.1"


def test_record_count_equals_len_records(payloads):
    for wrapper in (payloads.batch1, payloads.batch2):
        assert wrapper["record_count"] == len(wrapper["records"])


def test_record_count_is_a_real_int_not_bool(payloads):
    """`record_count` 会进 bundle entry，那里 `type(v) is int`；bool 序列化成 `true`。"""
    for wrapper in (payloads.batch1, payloads.batch2):
        assert type(wrapper["record_count"]) is int


def test_envelope_key_order_is_frozen(payloads):
    for wrapper in (payloads.batch1, payloads.batch2):
        assert wrapper["records"], "非空守卫：records 为空时下面的循环一次都不执行"
        for envelope in wrapper["records"]:
            assert list(envelope) == F.RECORD_ENVELOPE_KEYS


def test_envelope_carries_the_full_record_to_dict(payloads, build):
    """envelope 内层就是 `CalibrationRecord.to_dict()` 的完整输出，键序也一致。"""
    by_id = {record.mapping_candidate_id: record for record in build.all_records}
    for wrapper in (payloads.batch1, payloads.batch2):
        for envelope in wrapper["records"]:
            payload = envelope["calibration_record"]
            record = by_id[payload["mapping_candidate_id"]]
            assert payload == record.to_dict()
            assert list(payload) == F.CALIBRATION_RECORD_KEYS


# ---------------------------------------------------------------- §2.3 顶层禁止字段

@pytest.mark.parametrize(
    "banned",
    ["generated_at", "created_at", "timestamp", "sha256", "path", "output_dir", "manifest_sha256"],
)
def test_top_level_has_no_banned_field(payloads, banned):
    """时间戳引入非确定性；自身 SHA 引入自引用（文件不能包含自己的哈希）。"""
    assert banned not in payloads.batch1
    assert banned not in payloads.batch2


def test_top_level_has_exactly_four_keys(payloads):
    """比逐个点名禁止字段更强：多出**任何**键都会红。"""
    assert len(payloads.batch1) == 4
    assert len(payloads.batch2) == 4


# ---------------------------------------------------------------- 分组归属

def test_batch1_contains_only_the_context_dependent_group(payloads):
    groups = {envelope["selection_group"] for envelope in payloads.batch1["records"]}
    assert groups == {"batch1_context_dependent"}


def test_batch2_groups_follow_the_frozen_order(payloads):
    """batch2 的组按 `SELECTION_GROUP_ORDER` 的后六组依次出现，不得交错。"""
    seen = []
    for envelope in payloads.batch2["records"]:
        name = envelope["selection_group"]
        if not seen or seen[-1] != name:
            seen.append(name)
    assert seen == [name for name in BATCH2_GROUP_ORDER if name in set(seen)]
    assert tuple(seen) == BATCH2_GROUP_ORDER


def test_every_selection_group_is_in_the_frozen_enum(payloads):
    for wrapper in (payloads.batch1, payloads.batch2):
        for envelope in wrapper["records"]:
            assert envelope["selection_group"] in SELECTION_GROUP_ORDER


def test_three_layer_batch_attribution_agrees(payloads, build):
    """`wrapper.batch_id == selection_group.batch == calibration_record.batch`。"""
    group_batch = {group.name: group.batch for group in build.selection_groups}
    for wrapper in (payloads.batch1, payloads.batch2):
        for envelope in wrapper["records"]:
            assert group_batch[envelope["selection_group"]] == wrapper["batch_id"]
            assert envelope["calibration_record"]["batch"] == wrapper["batch_id"]


# ---------------------------------------------------------------- 顺序与不相交

def test_records_keep_the_builder_order(payloads, build):
    """serializer **不得**二次排序。

    只断言集合相等时，任何重排都测不出来；而重排会改变文件字节与两个批次 SHA。
    """
    assert [
        envelope["calibration_record"]["mapping_candidate_id"]
        for envelope in payloads.batch1["records"]
    ] == [record.mapping_candidate_id for record in build.batch1_records]
    assert [
        envelope["calibration_record"]["mapping_candidate_id"]
        for envelope in payloads.batch2["records"]
    ] == [record.mapping_candidate_id for record in build.batch2_records]


def test_builder_order_is_not_already_sorted(build):
    """上一条的可证伪前提：builder 顺序本身不是字典序。

    否则「不二次排序」与「排序了」输出相同，那条断言证明不了任何事。
    """
    ids = [record.mapping_candidate_id for record in build.batch2_records]
    assert ids != sorted(ids)


def test_candidate_ids_are_unique_within_each_file(payloads):
    for wrapper in (payloads.batch1, payloads.batch2):
        ids = [
            envelope["calibration_record"]["mapping_candidate_id"]
            for envelope in wrapper["records"]
        ]
        assert len(ids) == len(set(ids))


def test_the_two_files_do_not_share_any_candidate_id(payloads):
    def ids(wrapper):
        return {
            envelope["calibration_record"]["mapping_candidate_id"]
            for envelope in wrapper["records"]
        }

    first, second = ids(payloads.batch1), ids(payloads.batch2)
    assert first and second, "非空守卫：任一为空时下面的交集恒为空"
    assert not (first & second)


# ---------------------------------------------------------------- 摘要参数（set 边界的装配层证明）

def test_group_digest_receives_the_exact_ordered_sequence(build, monkeypatch):
    """送进 `candidate_id_digest_v1` 的实参必须与该组的 selected IDs **逐项逐序**相等。

    这是 `Collection[str]` 边界的装配层防线：`set(...)` / `frozenset(...)` /
    `sorted(set(...))` 都是合法 `Collection`，摘要原语自己发现不了信息已经丢了。
    """
    captured = []
    original = serialize_batches.candidate_id_digest_v1

    def spy(ids):
        captured.append(ids)
        return original(ids)

    monkeypatch.setattr(serialize_batches, "candidate_id_digest_v1", spy)
    build_private_batch_payloads_v1(build)

    expected = [list(group.candidate_ids) for group in build.selection_groups]
    assert [list(ids) for ids in captured] == expected


def test_group_digest_argument_is_an_ordered_container(build, monkeypatch):
    """实参必须是有序、可保留重复的载体。

    只比较内容时 `set` 在当前全唯一的输入上恰好也能通过——这正是 fixture 让错误实现
    也通过的形态。**不冻结「必须是 tuple」**，`list` 同样合法；要挡的是 set-like。
    """
    captured = []
    original = serialize_batches.candidate_id_digest_v1
    monkeypatch.setattr(
        serialize_batches,
        "candidate_id_digest_v1",
        lambda ids: (captured.append(ids), original(ids))[1],
    )
    build_private_batch_payloads_v1(build)

    assert captured
    for ids in captured:
        assert type(ids) in (tuple, list), type(ids).__name__


def test_one_digest_per_selection_group(payloads, build):
    digests = payloads.group_candidate_digests
    assert list(digests) == [group.name for group in build.selection_groups]
    assert len(digests) == len(SELECTION_GROUP_ORDER)
    for value in digests.values():
        assert len(value) == 64 and set(value) <= set("0123456789abcdef")


def test_group_digests_are_not_all_equal(payloads):
    """非空转守卫：七组内容不同，摘要就不该只有一个值。

    实现若误把同一组 ID 传给全部七次调用，上面的长度/格式断言仍会全绿。
    """
    assert len(set(payloads.group_candidate_digests.values())) > 1
