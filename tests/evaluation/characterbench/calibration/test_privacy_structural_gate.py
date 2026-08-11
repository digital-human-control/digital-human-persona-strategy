"""结构递归扫描（`#37` §10.3，`#24` PR3 RED-2D-3）。

## 与 2D-2 的分层

    2D-2  最终 bytes      → 五类**已知哨兵**的原样泄漏
    2D-3  decoded 对象    → 任意位置的**结构性**敏感信息（即使不是哨兵）

所以本层接 Python 对象，不接最终字节：让它重新承担 UTF-8 或 serializer 合同只会把
职责混回去。

## 每个 fixture 只违反一条合同

这是本文件最重要的设计原则。`{"candidate_id": <合法 candidate ID>}` 同时违反**键名门禁**
与 **value 形状门禁**——删掉键名门禁后，value 正则仍会抛同类异常，测试继续绿。所以拆成：

    仅违反键名   {"candidate_id": "not-sensitive"}
    仅违反形状   {"safe_key": "<valid candidate id>"}

并且两道门的诊断片段可区分，`match=` 才能唯一指向目标门禁。这正是 2D-2 里
`raises(TypeError)` 被另一条路径满足那次事故的通用化。

## candidate_id_digest 的职责边界

它表面含 `candidate_id` 字样却是**合法**公开字段。本层只冻结「它的值不得是集合 / 逐条
结构」；SHA 格式合法性属于 2D-1，不在这里复制一份 validator——两份会各自漂移。

## 测试侧模式是自己的字面量

不 import 生产的 candidate ID 正则或禁止键集合。两边同源时，生产侧漏掉一个单数键名，
测试会跟着漏而仍然全绿。
"""
from __future__ import annotations

import re

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io.generate_manifest import (
    build_annotation_preview0_v1,
    build_public_manifest_v1,
)
from evaluation.characterbench.calibration.io.privacy_gate import (
    assert_no_structural_leak_v1,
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

#: 一个形状合法、但不是 2D-2 哨兵的 candidate ID。刻意不用哨兵：那会让本层的失败与
#: 2D-2 的语义混在一起。
VALID_CANDIDATE = "cand:persona_alpha_0f1e2d:0000000000000001"

#: 测试自己的一份形状模式，用于断言 fixture 的前提，不 import 生产正则。
CANDIDATE_SHAPE = re.compile(r"cand:persona_[\w一-鿿]*_[0-9a-f]{6}:[0-9a-f]{16}")

#: `#37` §10.3 的完整禁止键集合，**含最容易漏的单数形式**。测试侧 literal authority。
FORBIDDEN_KEYS = (
    "mapping_candidate_id", "candidate_id", "candidate_ids", "candidate_hashes",
    "persona_id", "persona_ids", "character_name", "character_names",
    "source_fact_text", "raw_fact_text", "source_occurrences", "evidence",
    "record_uid", "record_uids",
)

#: 含敏感词但**合法**的键。精确匹配退化成子串扫描时，这些会杀掉真实 manifest。
LEGAL_LOOKALIKE_KEYS = (
    "selected_unique_persona_count", "candidate_id_digest",
    "candidate_id_digest_version", "private_payload_location",
    "all_mr0_count", "total_count",
)

KEY_GATE = "禁止键名"
SHAPE_GATE = "candidate ID 形状"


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
        build_public_manifest_v1(build, payloads, bundle, PIPELINE_METADATA),
        build_annotation_preview0_v1(bundle),
    )


# ---------------------------------------------------------------- 反向：真实产物必须通过

def test_real_manifest_passes(real_artifacts):
    manifest, _ = real_artifacts
    assert assert_no_structural_leak_v1(manifest) is None


def test_real_preview_passes(real_artifacts):
    _, preview = real_artifacts
    assert assert_no_structural_leak_v1(preview) is None


@pytest.mark.parametrize("key", LEGAL_LOOKALIKE_KEYS)
def test_legal_lookalike_keys_pass(key):
    """精确键名匹配的反向证明。

    改成 `"persona" in key` / `"candidate" in key` 时，这些**合法**键会被杀掉，真实
    manifest 直接被拒。
    """
    assert assert_no_structural_leak_v1({key: 1}) is None


# ---------------------------------------------------------------- 仅违反：键名门禁

@pytest.mark.parametrize("key", FORBIDDEN_KEYS)
def test_forbidden_key_alone_is_rejected(key):
    """值刻意**无害**，只违反键名这一条。

    值若放一个真 candidate ID，删掉键名门禁后 value 形状门禁仍会抛同类异常，本条会
    假绿——那正是 2D-2 里 `raises(TypeError)` 被另一条路径满足的同一种事故。
    """
    payload = {key: "not-sensitive"}
    assert not CANDIDATE_SHAPE.search("not-sensitive"), "前提：值本身不违反形状门禁"
    with pytest.raises(ValueError, match=KEY_GATE):
        assert_no_structural_leak_v1(payload)


def test_forbidden_key_is_caught_deep_inside(real_artifacts):
    manifest, _ = real_artifacts
    tampered = {**manifest, "selection_groups": {
        **manifest["selection_groups"],
        "batch2_mr1": {**manifest["selection_groups"]["batch2_mr1"], "persona_id": "x"},
    }}
    with pytest.raises(ValueError, match=KEY_GATE):
        assert_no_structural_leak_v1(tampered)


def test_forbidden_key_inside_a_list_element(real_artifacts):
    with pytest.raises(ValueError, match=KEY_GATE):
        assert_no_structural_leak_v1({"rows": [{"ok": 1}, {"record_uid": "x"}]})


# ---------------------------------------------------------------- 仅违反：形状门禁

def test_candidate_shape_in_a_plain_value(real_artifacts):
    """键名无害，只违反形状这一条。"""
    with pytest.raises(ValueError, match=SHAPE_GATE):
        assert_no_structural_leak_v1({"safe_key": VALID_CANDIDATE})


def test_candidate_shape_as_a_dict_key():
    """candidate ID 可以被当作对象**键**使用——只扫 value 会漏掉。"""
    with pytest.raises(ValueError, match=SHAPE_GATE):
        assert_no_structural_leak_v1({VALID_CANDIDATE: 1})


def test_candidate_shape_inside_a_list():
    """`#37` §10.3 尤其点名：由 ID 形状字符串构成的 list。

    这挡的是「回退到公开 candidate_ids 列表」那个已被否决的设计——哨兵抓不到它，因为
    那时是真 ID 而不是哨兵。
    """
    with pytest.raises(ValueError, match=SHAPE_GATE):
        assert_no_structural_leak_v1({"safe_key": ["ok", VALID_CANDIDATE]})


def test_candidate_shape_deeply_nested():
    payload = {"a": {"b": [{"c": {"d": VALID_CANDIDATE}}]}}
    with pytest.raises(ValueError, match=SHAPE_GATE):
        assert_no_structural_leak_v1(payload)


def test_embedded_candidate_requires_search_not_fullmatch():
    """`"selected=<valid id>"` 必须失败。

    先显式断言整体**不是** candidate ID、但内部确实含一个：`fullmatch` 实现会放过它，
    只有 `re.search` 抓得住。这与 ID parser 那次是同一个区别。
    """
    embedded = f"selected={VALID_CANDIDATE} group=batch2_mr1"
    assert not CANDIDATE_SHAPE.fullmatch(embedded), "前提：整体不是 candidate ID"
    assert CANDIDATE_SHAPE.search(embedded), "前提：内部确实含一个"
    with pytest.raises(ValueError, match=SHAPE_GATE):
        assert_no_structural_leak_v1({"diagnostic": embedded})


# ---------------------------------------------------------------- candidate_id_digest 特例

def test_digest_single_string_is_allowed(real_artifacts):
    """含 `candidate_id` 字样却合法——只有单值形态被允许。"""
    assert assert_no_structural_leak_v1({"candidate_id_digest": "a" * 64}) is None


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(["a" * 64, "b" * 64], id="per_candidate_list"),
        pytest.param({"cand_1": "a" * 64}, id="per_candidate_mapping"),
        pytest.param(("a" * 64,), id="tuple"),
    ],
)
def test_digest_must_not_be_a_collection(value):
    """逐条 digest 结构必须红。

    **SHA 格式合法性不在这一层**——那属于 2D-1。这里只冻结「不得退化成集合 / 逐条
    结构」，两层不复制同一个 validator。
    """
    with pytest.raises(ValueError, match="candidate_id_digest"):
        assert_no_structural_leak_v1({"candidate_id_digest": value})


# ---------------------------------------------------------------- 容器与标量边界

@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"n": 1}, id="int"),
        pytest.param({"b": True}, id="bool"),
        pytest.param({"z": None}, id="none"),
        pytest.param({"empty": []}, id="empty_list"),
        pytest.param({"empty": {}}, id="empty_dict"),
        pytest.param([], id="bare_list"),
    ],
)
def test_json_scalars_and_empty_containers_pass(payload):
    """标量直接安全返回，**不做 `str(value)` 再正则**。

    字符串化会把未来某个对象的 `repr` 内部字段当成公开内容扫描，既不稳定又扩大了本层
    的输入域。公开产物只应含 JSON 兼容类型，schema 由 2D-1 保证。
    """
    assert assert_no_structural_leak_v1(payload) is None


def test_tuple_is_traversed_like_a_list():
    """构建期可能出现 tuple；不遍历它等于留一个静默旁路。"""
    with pytest.raises(ValueError, match=SHAPE_GATE):
        assert_no_structural_leak_v1({"safe_key": ("ok", VALID_CANDIDATE)})
