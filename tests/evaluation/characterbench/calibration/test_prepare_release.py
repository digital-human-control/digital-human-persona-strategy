"""纯内存 preparation：四份最终字节 + 全部门禁，先于任何文件系统动作（`#24` PR3 RED-2E-1）。

## 这一档在链条里的位置

    CalibrationCoreBuild
      ↓  prepare_release_artifacts()          ← 本文件，全程纯内存
    PreparedArtifactSet                        逻辑文件名 + 最终字节，**没有落盘位置知识**
      ↓  bind_to_output_root()   （2E-3）
    ResolvedWritePlan                          concrete Path + bytes
      ↓  独占写出               （2E-2）
    tuple[Path, ...]

`PreparedArtifactSet` 刻意**不叫** `ValidatedArtifactSet`：dataclass 随时能被直接构造，
名义类型不是 capability。真正的保证来自「生产调用链只经 preparation 工厂拿到它」与
「writer 不是对外公共入口」，不来自类名。这与 2D-4 学到的
`producer == producer` 是同一类错误——**名字不是证明**。

## 只冻结有语义的偏序，不冻结完整线性 trace

有合同意义、本文件逐条钉住的：

    core 不变量        →  私有 payload
    私有最终字节        →  BundleIdentity（恰好一次）
    BundleIdentity     →  manifest / preview
    公开最终字节        →  公开字节哨兵门禁
    全部校验           →  return
    preview 的构造     →  **不依赖 manifest**（见下）
    全程               →  零文件系统动作

**刻意不冻结**（换了次序合同不变，写成测试只会把实现细节升格成合同）：
manifest 与 preview 两个 object 校验谁先谁后；两份公开 payload 谁先序列化；
结构扫描与投影门禁的相对次序。

## 为什么「preview 不依赖 manifest」要用「manifest 炸掉后 preview 仍已被调用」来证

`BundleIdentity` 的五个字段在公开 manifest 里**全部**有镜像，且 2D-4 的投影门禁强制
两边相等。所以「preview 从 bundle 投影」与「preview 从 manifest 重建一个 BundleIdentity」
在任何合法输入上**取值完全相同**，比较值永远分不开它们。

能分开的只有结构：让 manifest 构造抛错，preview 必须**已经**被调用过。那等价于要求
preview 先于 manifest 完成，于是「从 manifest 重建」在时序上不可能发生。这是少数几条
**有合同意义**的偏序之一（`#37` §8：两个消费者都不读对方产物），不是实现细节。

## spy 包真实函数，不换假实现

「serializer 被调 4 次」若用假 serializer 证明，只证明了次数，没证明那四份 bytes 真的
出自生产 serializer。所以 spy 一律 wrap 真实实现、记录实参与返回、再原样返回结果。
次数之外还钉**实参映射**：四次输入必须分别是 batch1 / batch2 / manifest / preview 四个
不同 payload——`serialize(batch1)` 写重两次同样恰好是 4 次。
"""
from __future__ import annotations

import dataclasses
from typing import Any, NamedTuple

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import prepare_release
from evaluation.characterbench.calibration.io.prepare_release import (
    prepare_release_artifacts,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    build_annotation_preview0_v1,
    build_public_manifest_v1,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    build_bundle_identity_v1,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)

#: 四个逻辑文件名，测试侧自己的字面量。import 生产常量时两边会一起漂。
BATCH1 = "batch1.json"
BATCH2 = "batch2.json"
MANIFEST = "calibration_batch_v0.1.json"
PREVIEW = "calibration_annotation_v0.1-preview.0.json"

PRIVATE_NAMES = (BATCH1, BATCH2)
PUBLIC_NAMES = (MANIFEST, PREVIEW)

#: `#37` §10.2 的五类，同样是测试侧字面量（与 2D-2 保持一致的做法）。
CHARACTER_SENTINEL = "LEAK_CHARACTER_NAME"
FACT_TEXT_SENTINEL = "LEAK_SOURCE_FACT_TEXT"
RECORD_UID_SENTINEL = "LEAK_RECORD_UID"
CANDIDATE_SENTINEL = "cand:persona_LEAK_CHARACTER_deadbe:0123456789abcdef"
PERSONA_SENTINEL = "persona_LEAK_PERSONA"
ALL_SENTINELS = (
    CANDIDATE_SENTINEL, PERSONA_SENTINEL, CHARACTER_SENTINEL,
    FACT_TEXT_SENTINEL, RECORD_UID_SENTINEL,
)

#: prepare 必须以这些名字持有各层能力，spy 才能钉在**查找点**上。
#: 这是 2C-3 学到的：patch `hashlib.sha256` 抓不到 `from x import f` 绑好的名字。
SPIED = (
    "assert_calibration_core_invariants",
    "build_private_batch_payloads_v1",
    "calibration_artifact_json_bytes_v1",
    "build_bundle_identity_v1",
    "build_public_manifest_v1",
    "build_annotation_preview0_v1",
    "assert_public_manifest_schema_v1",
    "assert_annotation_preview0_schema_v1",
    "assert_no_structural_leak_v1",
    "assert_manifest_equals_allowed_projection_v1",
    "assert_no_privacy_sentinels_v1",
)


class Call(NamedTuple):
    name: str
    args: tuple
    result: Any


@pytest.fixture
def build(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


@pytest.fixture
def trace(monkeypatch):
    """把 prepare 用到的每个生产函数包一层，**仍然调用真实实现**。

    记录发生在真实调用**返回之后**，所以事件下标是「完成序」。偏序断言要的正是它：
    「bundle 在两份私有字节之后」说的就是 bundle 完成时那两份字节已经存在。
    """
    events: list[Call] = []

    def install(name: str) -> None:
        real = getattr(prepare_release, name)

        def wrapper(*args, **kwargs):
            result = real(*args, **kwargs)
            events.append(Call(name=name, args=args, result=result))
            return result

        monkeypatch.setattr(prepare_release, name, wrapper)

    for name in SPIED:
        install(name)
    return events


def calls(events, name):
    return [event for event in events if event.name == name]


def only(events, name) -> Call:
    hits = calls(events, name)
    assert len(hits) == 1, f"{name} 应恰好一次，实得 {len(hits)}"
    return hits[0]


def index_of(events, name, predicate=lambda call: True) -> int:
    for position, event in enumerate(events):
        if event.name == name and predicate(event):
            return position
    raise AssertionError(f"事件序列里没有满足条件的 {name}")


def by_name(prepared) -> dict[str, Any]:
    return {artifact.logical_name: artifact for artifact in prepared.artifacts}


@pytest.fixture
def prepared(build):
    return prepare_release_artifacts(build, PIPELINE_METADATA)


# ---------------------------------------------------------------- 产物集合的内容边界

def test_exactly_four_artifacts(prepared):
    assert len(prepared.artifacts) == 4


def test_the_four_logical_names_are_frozen(prepared):
    assert sorted(by_name(prepared)) == sorted([BATCH1, BATCH2, MANIFEST, PREVIEW])


def test_logical_names_are_unique(prepared):
    names = [artifact.logical_name for artifact in prepared.artifacts]
    assert len(names) == len(set(names))


def test_visibility_grouping_is_correct(prepared):
    """private / public 归属决定 2E-3 把它绑到哪个 root，错了就是隐私事故。"""
    entries = by_name(prepared)
    for name in PRIVATE_NAMES:
        assert entries[name].visibility == "private", name
    for name in PUBLIC_NAMES:
        assert entries[name].visibility == "public", name


def test_only_two_visibility_values_exist(prepared):
    assert {a.visibility for a in prepared.artifacts} == {"private", "public"}


@pytest.mark.parametrize("name", [BATCH1, BATCH2, MANIFEST, PREVIEW])
def test_logical_name_carries_no_location(prepared, name):
    """逻辑名不得含目录成分——那是把落盘位置偷偷塞进本层。

    `#37` §1.4:160 已经为 bundle 里的 `path` 冻结过同一条：`str(Path("a")/"b")` 在本机
    产出 `'a\\b'`，这不是理论担忧。
    """
    assert "/" not in name and "\\" not in name
    assert not name.startswith(".") and ".." not in name


def test_no_artifact_carries_a_filesystem_object(prepared):
    """本层不得携带任何 concrete path 对象；2E-3 才有资格知道 root。"""
    import pathlib
    for artifact in prepared.artifacts:
        for field in dataclasses.fields(artifact):
            value = getattr(artifact, field.name)
            assert not isinstance(value, pathlib.PurePath), field.name


@pytest.mark.parametrize("name", [BATCH1, BATCH2, MANIFEST, PREVIEW])
def test_final_bytes_are_bytes(prepared, name):
    assert type(by_name(prepared)[name].final_bytes) is bytes


@pytest.mark.parametrize("name", [BATCH1, BATCH2, MANIFEST, PREVIEW])
def test_every_artifact_ends_with_exactly_one_lf(prepared, name):
    """四份都必须经 §1.5 的单一入口。这是最便宜的表面证据，实参映射在下面另证。"""
    payload = by_name(prepared)[name].final_bytes
    assert payload.endswith(b"\n") and not payload.endswith(b"\n\n")


def test_the_set_is_deeply_immutable(prepared):
    with pytest.raises(dataclasses.FrozenInstanceError):
        prepared.artifacts = ()
    assert type(prepared.artifacts) is tuple
    with pytest.raises(dataclasses.FrozenInstanceError):
        prepared.artifacts[0].final_bytes = b""


# ---------------------------------------------------------------- bytes 确实是最终字节

def test_private_bytes_equal_an_independent_serialization(build, prepared):
    payloads = build_private_batch_payloads_v1(build)
    entries = by_name(prepared)
    assert entries[BATCH1].final_bytes == calibration_artifact_json_bytes_v1(payloads.batch1)
    assert entries[BATCH2].final_bytes == calibration_artifact_json_bytes_v1(payloads.batch2)


def test_public_bytes_equal_an_independent_serialization(build, prepared):
    payloads = build_private_batch_payloads_v1(build)
    bundle = build_bundle_identity_v1(
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )
    entries = by_name(prepared)
    assert entries[MANIFEST].final_bytes == calibration_artifact_json_bytes_v1(
        build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)
    )
    assert entries[PREVIEW].final_bytes == calibration_artifact_json_bytes_v1(
        build_annotation_preview0_v1(bundle)
    )


def test_repeated_preparation_is_byte_identical(build):
    first = prepare_release_artifacts(build, PIPELINE_METADATA)
    second = prepare_release_artifacts(build, PIPELINE_METADATA)
    assert [a.final_bytes for a in first.artifacts] == [a.final_bytes for a in second.artifacts]


# ---------------------------------------------------------------- 调用计数与实参映射

def test_bundle_identity_is_built_exactly_once(build, trace):
    """`#37` §8 的核心：一次生成只算一次并冻结。"""
    prepare_release_artifacts(build, PIPELINE_METADATA)
    assert len(calls(trace, "build_bundle_identity_v1")) == 1


def test_bundle_identity_receives_the_two_private_final_bytes(build, trace):
    """`#37` §8：SHA 必须直接算最终 bytes，不是 decode → reserialize → hash。"""
    prepared = prepare_release_artifacts(build, PIPELINE_METADATA)
    entries = by_name(prepared)
    assert only(trace, "build_bundle_identity_v1").args == (
        entries[BATCH1].final_bytes, entries[BATCH2].final_bytes,
    )


def test_serializer_is_called_exactly_four_times(build, trace):
    prepare_release_artifacts(build, PIPELINE_METADATA)
    assert len(calls(trace, "calibration_artifact_json_bytes_v1")) == 4


def test_the_four_serializer_inputs_are_four_distinct_payloads(build, trace):
    """`serialize(batch1)` 写重两次、batch2 漏掉，同样恰好 4 次——次数抓不到它。

    四个 payload 各有唯一可辨的形状：wrapper 有 `batch_id`，manifest 有
    `selection_groups`，preview 有 `annotation_state_version`。
    """
    prepare_release_artifacts(build, PIPELINE_METADATA)
    inputs = [call.args[0] for call in calls(trace, "calibration_artifact_json_bytes_v1")]

    batch_ids = sorted(p["batch_id"] for p in inputs if "batch_id" in p)
    assert batch_ids == ["batch1", "batch2"]
    assert sum(1 for p in inputs if "selection_groups" in p) == 1
    assert sum(1 for p in inputs if "annotation_state_version" in p) == 1


def test_manifest_and_preview_consume_the_same_bundle(build, trace):
    prepare_release_artifacts(build, PIPELINE_METADATA)
    bundle = only(trace, "build_bundle_identity_v1").result
    assert only(trace, "build_public_manifest_v1").args[2] == bundle
    assert only(trace, "build_annotation_preview0_v1").args == (bundle,)


# ---------------------------------------------------------------- 有语义的偏序

def test_bundle_is_built_after_both_private_serializations(build, trace):
    prepared = prepare_release_artifacts(build, PIPELINE_METADATA)
    entries = by_name(prepared)
    bundle_at = index_of(trace, "build_bundle_identity_v1")
    for name in PRIVATE_NAMES:
        serialized_at = index_of(
            trace, "calibration_artifact_json_bytes_v1",
            lambda call, expected=entries[name].final_bytes: call.result == expected,
        )
        assert serialized_at < bundle_at, name


def test_public_payloads_are_built_after_the_bundle(build, trace):
    prepare_release_artifacts(build, PIPELINE_METADATA)
    bundle_at = index_of(trace, "build_bundle_identity_v1")
    assert bundle_at < index_of(trace, "build_public_manifest_v1")
    assert bundle_at < index_of(trace, "build_annotation_preview0_v1")


def test_core_invariants_run_before_any_payload(build, trace):
    prepare_release_artifacts(build, PIPELINE_METADATA)
    assert index_of(trace, "assert_calibration_core_invariants") < index_of(
        trace, "build_private_batch_payloads_v1"
    )


def test_sentinel_gate_runs_after_public_serialization(build, trace):
    """哨兵门禁的输入必须是**已经定稿的**字节（`#37` §10.2）。"""
    prepared = prepare_release_artifacts(build, PIPELINE_METADATA)
    entries = by_name(prepared)
    for name in PUBLIC_NAMES:
        serialized_at = index_of(
            trace, "calibration_artifact_json_bytes_v1",
            lambda call, expected=entries[name].final_bytes: call.result == expected,
        )
        checked_at = index_of(
            trace, "assert_no_privacy_sentinels_v1",
            lambda call, expected=entries[name].final_bytes: call.args[0] == expected,
        )
        assert serialized_at < checked_at, name


def test_preview_is_built_without_the_manifest(build, trace, monkeypatch):
    """`#37` §8：两个消费者都不读对方产物。

    **比较值永远证不了这条**：BundleIdentity 的五个字段在 manifest 里全有镜像，且
    2D-4 强制两边相等，所以「从 bundle 投影」与「从 manifest 重建」取值恒等。

    能分开的只有结构——让 manifest 构造抛错，preview 必须**已经**被调用过。那等价于
    要求 preview 先于 manifest 完成，「从 manifest 重建」在时序上就不可能发生。
    """
    def explode(*args, **kwargs):
        raise RuntimeError("manifest 构造被刻意打断")

    monkeypatch.setattr(prepare_release, "build_public_manifest_v1", explode)
    with pytest.raises(RuntimeError):
        prepare_release_artifacts(build, PIPELINE_METADATA)

    assert calls(trace, "build_annotation_preview0_v1"), (
        "preview 必须在 manifest 之前就已建成，否则它有可能从 manifest 取 binding"
    )


# ---------------------------------------------------------------- 五道门都被接上

def test_every_gate_is_invoked_on_the_right_object(build, trace):
    prepared = prepare_release_artifacts(build, PIPELINE_METADATA)
    manifest = only(trace, "build_public_manifest_v1").result
    preview = only(trace, "build_annotation_preview0_v1").result

    assert only(trace, "assert_public_manifest_schema_v1").args == (manifest,)
    assert only(trace, "assert_annotation_preview0_schema_v1").args == (preview,)
    assert only(trace, "assert_manifest_equals_allowed_projection_v1").args[0] is manifest

    scanned = [call.args[0] for call in calls(trace, "assert_no_structural_leak_v1")]
    assert manifest in scanned and preview in scanned

    entries = by_name(prepared)
    checked = [call.args[0] for call in calls(trace, "assert_no_privacy_sentinels_v1")]
    assert sorted(checked) == sorted(entries[name].final_bytes for name in PUBLIC_NAMES)


def test_sentinel_gate_is_not_applied_to_private_bytes(build, trace):
    """私有批次**按设计**含真实 ID / 角色名 / 原文。

    `for artifact in all_four: assert_no_privacy_sentinels(...)` 这种写法会在真实数据上
    直接拒掉合法产物——本条与下面的 fixture 一起把它钉死。
    """
    prepared = prepare_release_artifacts(build, PIPELINE_METADATA)
    entries = by_name(prepared)
    checked = [call.args[0] for call in calls(trace, "assert_no_privacy_sentinels_v1")]
    for name in PRIVATE_NAMES:
        assert entries[name].final_bytes not in checked, name


# ---------------------------------------------------------------- 哨兵在私有侧必须活着

@pytest.fixture
def sentinel_build(make_candidate, monkeypatch):
    """把哨兵放进**合法**私有字段：角色名、原文、record_uid。

    只放这三类：`persona_id` 与 `mapping_candidate_id` 的哨兵要动 ID 本身，会连带
    改变分组与排序，那时测的就不是本条合同了。**断言只覆盖夹具确实传播的那几类**，
    不写「私有字节必须含全部五类」——那句话夹具支撑不起来。
    """
    context = synthetic_context(make_candidate)
    for candidate in context.all_candidates:
        candidate.character_name = CHARACTER_SENTINEL
        candidate.source_occurrences = [
            dataclasses.replace(
                occurrence,
                record_uid=f"{RECORD_UID_SENTINEL}_{position}",
                raw_fact_text=FACT_TEXT_SENTINEL,
                source_fact_text=FACT_TEXT_SENTINEL,
            )
            for position, occurrence in enumerate(candidate.source_occurrences)
        ]
    patch_context(monkeypatch, context)
    return build_calibration_core([])


PROPAGATED_SENTINELS = (CHARACTER_SENTINEL, FACT_TEXT_SENTINEL, RECORD_UID_SENTINEL)


@pytest.mark.parametrize("sentinel", PROPAGATED_SENTINELS)
def test_private_bytes_keep_the_sentinels(sentinel_build, sentinel):
    """合同不是「私有产物必须含哨兵」，而是「preparation 不得为了通过公开隐私门禁而
    改写私有 payload，也不得把公开门禁误施加到私有字节上」。"""
    entries = by_name(prepare_release_artifacts(sentinel_build, PIPELINE_METADATA))
    for name in PRIVATE_NAMES:
        assert sentinel.encode("utf-8") in entries[name].final_bytes, name


@pytest.mark.parametrize("sentinel", ALL_SENTINELS)
def test_public_bytes_contain_no_sentinel(sentinel_build, sentinel):
    entries = by_name(prepare_release_artifacts(sentinel_build, PIPELINE_METADATA))
    for name in PUBLIC_NAMES:
        assert sentinel.encode("utf-8") not in entries[name].final_bytes, name


def test_preparation_succeeds_even_though_private_payload_is_full_of_sentinels(sentinel_build):
    assert len(prepare_release_artifacts(sentinel_build, PIPELINE_METADATA).artifacts) == 4


# ---------------------------------------------------------------- fail closed

def test_a_sentinel_reaching_the_public_manifest_fails_the_run(build):
    """端到端行为证据：`pipeline_metadata` 是唯一能把自由文本送进公开 manifest 的入口。

    这条只可能被**哨兵门禁**拦下：schema 门禁不校验这些版本字段的取值，结构扫描不认
    它（既非禁止键名也非 candidate ID 形状），投影门禁把同一份 metadata 当输入所以两边
    一致。单门鉴别力在这里是天然的。
    """
    poisoned = {**PIPELINE_METADATA, "layer1_rule_version": CHARACTER_SENTINEL}
    with pytest.raises(ValueError, match="哨兵"):
        prepare_release_artifacts(build, poisoned)


@pytest.mark.parametrize("gate", [
    "assert_public_manifest_schema_v1",
    "assert_annotation_preview0_schema_v1",
    "assert_no_structural_leak_v1",
    "assert_manifest_equals_allowed_projection_v1",
    "assert_no_privacy_sentinels_v1",
])
def test_any_failing_gate_aborts_the_whole_preparation(build, monkeypatch, gate):
    """任一门禁失败都不得返回 PreparedArtifactSet —— fail closed，不是尽力而为。"""
    def explode(*args, **kwargs):
        raise ValueError("门禁刻意失败")

    monkeypatch.setattr(prepare_release, gate, explode)
    with pytest.raises(ValueError, match="门禁刻意失败"):
        prepare_release_artifacts(build, PIPELINE_METADATA)


def test_core_invariants_are_enforced_on_a_hand_built_build(build):
    """`#37` §14：PR3 接收手工构造的 build 时仍调用 core 不变量断言。"""
    broken = dataclasses.replace(build, selection_groups=build.selection_groups[:-1])
    with pytest.raises(Exception):
        prepare_release_artifacts(broken, PIPELINE_METADATA)
