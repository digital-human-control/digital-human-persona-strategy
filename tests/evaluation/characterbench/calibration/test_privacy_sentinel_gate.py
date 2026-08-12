"""隐私哨兵：最终 UTF-8 字节中的原样泄漏（`#37` §10.2，`#24` PR3 RED-2D-2）。

## 这一层的职责窄到只有一句话

**接收已经完成序列化的最终字节，发现五类哨兵的原样出现。** 它不解析 JSON、不重序列化、
不做任何 schema 或结构判断——那些分别是 2D-1 与 2D-3 的事。

    2D-1  公开对象只能长成允许的 schema
    2D-2  最终 bytes 中不得原样出现五类已知敏感哨兵      ← 本文件
    2D-3  即使不是哨兵，也不得出现结构性敏感信息
    2D-4  整个公开对象必须精确等于独立允许聚合投影

## 夹具不必先是合法产物

直接构造 synthetic JSON bytes。要求它先通过 2D-1 会让这一层的失败被上一层提前拦下，
而「每道门各自证明自己有牙齿」是已经冻结的纪律。

## 只承诺原样泄漏

`.lower()`、截断、拆段、base64/hex 都能绕过——`#37` §10.2 明写它因此是第二道门而不是
唯一的门。**不要为了「更安全」在这里加大小写折叠或编码探测**：那会把本层与 2D-3 的
威胁模型混在一起，并引入合法内容的假阳性。

## 期望哨兵是测试自己的字面量

不 import 生产的哨兵常量。两边同源时，生产哨兵被删掉或拼错，测试会跟着一起漂移而
仍然全绿。
"""
from __future__ import annotations

import json

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    build_annotation_preview0_v1,
    build_public_manifest_v1,
)
from evaluation.characterbench.calibration.io.privacy_gate import (
    assert_no_privacy_sentinels_v1,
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

#: `#37` §10.2 的五类，逐字抄成测试自己的字面量。
CANDIDATE_SENTINEL = "cand:persona_LEAK_CHARACTER_deadbe:0123456789abcdef"
PERSONA_SENTINEL = "persona_LEAK_PERSONA"
CHARACTER_SENTINEL = "LEAK_CHARACTER_NAME"
FACT_TEXT_SENTINEL = "LEAK_SOURCE_FACT_TEXT"
RECORD_UID_SENTINEL = "LEAK_RECORD_UID"

ALL_SENTINELS = (
    CANDIDATE_SENTINEL, PERSONA_SENTINEL, CHARACTER_SENTINEL,
    FACT_TEXT_SENTINEL, RECORD_UID_SENTINEL,
)


def as_bytes(payload) -> bytes:
    """合成最终字节。刻意用 `json.dumps` 而不是生产序列化器——本层只看字节。"""
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


@pytest.fixture
def real_artifacts(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    payloads = build_private_batch_payloads_v1(build)
    bundle = build_bundle_identity_v1(
        calibration_artifact_json_bytes_v1(payloads.batch1),
        calibration_artifact_json_bytes_v1(payloads.batch2),
    )
    return (
        calibration_artifact_json_bytes_v1(
            build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA)
        ),
        calibration_artifact_json_bytes_v1(build_annotation_preview0_v1(bundle)),
    )


# ---------------------------------------------------------------- 五类各自能咬住

@pytest.mark.parametrize("sentinel", ALL_SENTINELS, ids=[
    "candidate_id", "persona_id", "character_name", "source_fact_text", "record_uid",
])
def test_every_sentinel_class_is_caught_in_a_plain_value(sentinel):
    """五类逐个独立立证。少扫任何一类，只有对应那条会红。"""
    with pytest.raises(ValueError, match="哨兵"):
        assert_no_privacy_sentinels_v1(as_bytes({"note": sentinel}))


# ---------------------------------------------------------------- 四种结构位置

def test_caught_as_a_dict_key():
    """candidate ID 可以被当作对象**键**使用——只扫 value 会漏掉。"""
    with pytest.raises(ValueError, match="哨兵"):
        assert_no_privacy_sentinels_v1(as_bytes({CANDIDATE_SENTINEL: 1}))


def test_caught_inside_a_list():
    with pytest.raises(ValueError, match="哨兵"):
        assert_no_privacy_sentinels_v1(as_bytes({"ids": ["ok", PERSONA_SENTINEL]}))


def test_caught_in_a_deeply_nested_value():
    """只扫顶层对象会漏掉深层——这一层扫的是字节，深度天然无关。"""
    payload = {"a": {"b": {"c": [{"d": {"e": CHARACTER_SENTINEL}}]}}}
    with pytest.raises(ValueError, match="哨兵"):
        assert_no_privacy_sentinels_v1(as_bytes(payload))


def test_caught_when_embedded_between_other_text():
    """`"prefix-<sentinel>-suffix"` 必须失败。

    证明本层做的是**字节子串包含**，而不是「完整 JSON 值等于哨兵」。后者会被任何一次
    字符串拼接绕开，而拼接恰恰是诊断信息最常见的产生方式。
    """
    embedded = f"selected={CANDIDATE_SENTINEL} (group=batch2_mr1)"
    assert embedded != CANDIDATE_SENTINEL, "前提：整体不等于哨兵"
    with pytest.raises(ValueError, match="哨兵"):
        assert_no_privacy_sentinels_v1(as_bytes({"diagnostic": embedded}))


def test_multiple_sentinels_are_all_reported():
    """一次报全部命中的类别，而不是遇到第一个就返回——修的人需要知道有几处。"""
    payload = {"a": CHARACTER_SENTINEL, "b": [RECORD_UID_SENTINEL]}
    with pytest.raises(ValueError) as excinfo:
        assert_no_privacy_sentinels_v1(as_bytes(payload))
    assert "2" in str(excinfo.value)


# ---------------------------------------------------------------- 反向：合法内容必须通过

def test_real_manifest_bytes_pass(real_artifacts):
    manifest_bytes, _ = real_artifacts
    assert assert_no_privacy_sentinels_v1(manifest_bytes) is None


def test_real_preview_bytes_pass(real_artifacts):
    _, preview_bytes = real_artifacts
    assert assert_no_privacy_sentinels_v1(preview_bytes) is None


@pytest.mark.parametrize(
    "legal_text",
    [
        pytest.param("selected_unique_persona_count", id="persona_in_a_field_name"),
        pytest.param("candidate_id_digest", id="candidate_in_a_field_name"),
        pytest.param("candidate_id_digest_version", id="candidate_id_in_a_field_name"),
        pytest.param("data/characterbench/calibration/", id="private_payload_location"),
        pytest.param("character_name 这个词本身", id="the_word_character_name"),
    ],
)
def test_legal_field_names_are_not_false_positives(legal_text):
    """合法字段名含 persona / candidate / character 等词，不得被这一层误杀。

    哨兵是**具体的完整字符串**，不是关键词。改成关键词匹配会让正确产物直接被拒。
    """
    assert assert_no_privacy_sentinels_v1(as_bytes({"k": legal_text, legal_text: 1})) is None


def test_the_gate_does_not_fold_case_or_decode(real_artifacts):
    """明确记录本层**不承诺**的能力（`#37` §10.2）。

    小写化后的哨兵通过，不是缺陷——它是这道门声明过的边界，第二道与第三道门负责其余。
    把大小写折叠或 base64 探测塞进来，会让本层与 2D-3 的威胁模型混在一起，并引入合法
    内容的假阳性。
    """
    assert assert_no_privacy_sentinels_v1(
        as_bytes({"k": CHARACTER_SENTINEL.lower()})
    ) is None


def test_input_must_be_bytes_not_str():
    """只接收最终字节。收 `str` 时若静默 encode，调用方就可能喂进未定稿的中间形态。

    **`match` 不是装饰。** 实测：删掉显式类型检查后，`sentinel.encode() in <str>` 自己
    会抛 `TypeError: a bytes-like object is required`，裸 `raises(TypeError)` 照样全绿——
    它证明不了那道检查存在。钉住我们自己的消息才有鉴别力。
    """
    with pytest.raises(TypeError, match="最终字节"):
        assert_no_privacy_sentinels_v1(json.dumps({"note": "ok"}))


def test_empty_bytes_pass():
    assert assert_no_privacy_sentinels_v1(b"") is None
