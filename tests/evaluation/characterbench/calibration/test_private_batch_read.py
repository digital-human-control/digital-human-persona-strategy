"""私有批次的严格语义读取（`#24` PR4 RED-4B-3，合同 §4.1 第二层）。

## 调用链

```
raw bytes → UTF-8 decode → json.loads
→ wrapper exact ordered 4 keys（import 生产常量，不自列）
→ record_count == len(records)
→ envelope exact ordered 2 keys
→ CalibrationRecord.from_dict(where=f"{where}.records[{i}].calibration_record")
→ tuple[envelope(selection_group, CalibrationRecord), ...]
```

## reader 只知道两层

它知道 wrapper 的 4 键与 envelope 的 2 键——那是 PR3 batch **文件格式**本身，属 I/O 层。
它**不**知道 `CalibrationRecord` 的 10 键、`RuleOutput` 的 12 键、`HumanAnnotation` 的
8 键、`SourceOccurrence` 的 12 键 calibration wire；那些继续由既有 inverse authority 处理。

出现 `record_payload["mapping_candidate_id"]` 这类取值即越界信号。

## 三条职责边界，各有正向控制

    duplicate candidate_id      → reader PASS   （属 4C candidate authority index）
    结构可恢复但业务非法         → reader PASS   （属 4D annotation/business validation）
    group / file ownership 判断  → 不做          （design §6.5:789-800，属摄入层）

reader 的合同只有一句：**「我能忠实恢复这个 batch 文件里写了哪些 CalibrationRecord。」**
少了这三条正向控制，reader 会一步步长成 reader + authority index + validator。

## 返回结构为什么是 envelope 对而不是两个平行 tuple

wire 上 `selection_group` 与 `calibration_record` 是成对的。拆成
`selection_groups: tuple[str, ...]` + `records: tuple[CalibrationRecord, ...]` 两个平行
序列，就重演了 design §4.1 记录过的那个教训——扁平列表各自去重排序后，来源之间的对应
关系就丢了，「看得出有哪些值，看不出哪个配哪个」。忠实读取不该制造这种损耗。

## 诊断

保留 `where` / `records[i]` / 嵌套字段路径；不保留真实 candidate id、annotation 内容、
source text、core 原始 `ValueError` 文本。
"""
from __future__ import annotations

import ast
import dataclasses
import inspect
import json
import pathlib

import pytest

from evaluation.characterbench.calibration.io import batch_reader
from evaluation.characterbench.calibration.io.batch_reader import (
    read_private_calibration_batch,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    BATCH_WRAPPER_KEYS,
    RECORD_ENVELOPE_KEYS,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)
from evaluation.characterbench.calibration import schema as schema_module
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
)
from evaluation.characterbench.calibration.validation import validate_calibration_record
from evaluation.characterbench.wire_decode import WireDecodeError

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)

LEAK_CANARY = "LEAK_CANARY_9f2c"


@pytest.fixture
def build(make_candidate, monkeypatch):
    from evaluation.characterbench.calibration.build_calibration_set import (
        build_calibration_core,
    )

    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


@pytest.fixture
def wrapper(build):
    """真实 writer 产出的 batch1 wrapper（dict 形态）。"""
    return build_private_batch_payloads_v1(build).batch1


@pytest.fixture
def raw(wrapper):
    """真实 writer 产出的最终字节。"""
    return calibration_artifact_json_bytes_v1(wrapper)


def rewrite(wrapper_dict) -> bytes:
    """把改动过的 wrapper 变回字节。

    刻意**不**走 `calibration_artifact_json_bytes_v1`——它带生产自检（P0 那一档加的），
    会在这里先把被故意破坏的 payload 拦下来，于是 reader 的判据一次都跑不到。
    """
    return json.dumps(wrapper_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# 正向
# ---------------------------------------------------------------------------

def test_round_trips_real_writer_output(build, raw, wrapper):
    result = read_private_calibration_batch(raw)
    assert result.calibration_batch_version == wrapper["calibration_batch_version"]
    assert result.batch_id == wrapper["batch_id"]
    assert result.record_count == wrapper["record_count"]
    assert len(result.envelopes) == len(wrapper["records"])

    for envelope, original in zip(result.envelopes, wrapper["records"]):
        assert envelope.selection_group == original["selection_group"]
        assert isinstance(envelope.calibration_record, CalibrationRecord)
        assert envelope.calibration_record.to_dict() == original["calibration_record"]


def test_the_envelope_pairing_is_preserved_not_flattened(raw):
    """`selection_group` 与记录成对返回，不拆成两个平行序列（design §4.1 的教训）。"""
    result = read_private_calibration_batch(raw)
    fields = {f.name for f in dataclasses.fields(result.envelopes[0])}
    assert fields == {"selection_group", "calibration_record"}


def test_the_result_carries_no_index_no_counts_no_ownership(raw):
    """收口面：只有 metadata + envelopes。

    出现 candidate index / covered / pending / counts / group-ownership 判定，
    说明 4C 或 4D 的职责提前漂进来了。
    """
    result = read_private_calibration_batch(raw)
    assert {f.name for f in dataclasses.fields(result)} == {
        "calibration_batch_version", "batch_id", "record_count", "envelopes",
    }


# ---------------------------------------------------------------------------
# 字节 → JSON
# ---------------------------------------------------------------------------

def test_invalid_utf8_is_red():
    with pytest.raises(WireDecodeError, match="UTF-8"):
        read_private_calibration_batch(b"\xff\xfe not utf-8")


def test_invalid_json_is_red():
    with pytest.raises(WireDecodeError, match="JSON"):
        read_private_calibration_batch(b"{not json")


@pytest.mark.parametrize(
    ("raw_bytes", "why"),
    [
        (b"\xff\xfe not utf-8", "UnicodeDecodeError 的消息含出错字节值与位置"),
        (b'{"a": 1,,}', "JSONDecodeError 的消息含 Expecting/line/column 定位"),
    ],
)
def test_decode_failures_do_not_relay_the_core_message(raw_bytes, why):
    """UTF-8 / JSON 解码失败只报类别，不转述底层异常原文。

    这条是注入 E4B3-11 逼出来的：把 `except ValueError` 改成转述 `{exc}` 后，全部用例
    照样绿——`test_invalid_json_is_red` 只匹配 "JSON"，而被转述的消息里也含这个词。
    那不是门禁无用，是**未覆盖**。

    转述的具体风险：`UnicodeDecodeError` 的消息带出错字节值与位置，`JSONDecodeError`
    带 `line/column/char` 定位。批次正文含角色名与来源原文，wire 边界不该把底层解码器
    对内容的任何描述带出去。
    """
    with pytest.raises(WireDecodeError) as excinfo:
        read_private_calibration_batch(raw_bytes)
    message = str(excinfo.value)
    for fragment in ("Expecting", "codec can't decode", "line 1 column", "char ", "0xff"):
        assert fragment not in message, why


@pytest.mark.parametrize("payload", ["[]", '"x"', "1", "null", "true"])
def test_non_object_top_level_is_red(payload):
    with pytest.raises(WireDecodeError, match="JSON object"):
        read_private_calibration_batch(payload.encode("utf-8"))


# ---------------------------------------------------------------------------
# wrapper：exact ordered 4 keys
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("missing", list(BATCH_WRAPPER_KEYS))
def test_missing_wrapper_key_is_red(wrapper, missing):
    broken = {k: v for k, v in wrapper.items() if k != missing}
    with pytest.raises(WireDecodeError) as excinfo:
        read_private_calibration_batch(rewrite(broken))
    assert missing in str(excinfo.value)


def test_unknown_wrapper_key_is_red(wrapper):
    broken = dict(wrapper)
    broken["surprise"] = 1
    with pytest.raises(WireDecodeError, match="surprise"):
        read_private_calibration_batch(rewrite(broken))


def test_wrapper_key_order_matters(wrapper):
    """键集合相同、顺序不同 —— 必须红。

    PR3 是 canonical byte artifact；只比 key set 的 reader 会接受一份**不是** PR3
    canonical wire 的文件。这与 4A 的 SHA 门禁不重复：绕过 4A 直接调 reader，
    也只应能读 PR3 定义的 canonical artifact。
    """
    reordered = {"batch_id": wrapper["batch_id"], **{
        k: v for k, v in wrapper.items() if k != "batch_id"
    }}
    assert set(reordered) == set(wrapper)
    assert tuple(reordered) != tuple(wrapper)
    with pytest.raises(WireDecodeError, match="键序"):
        read_private_calibration_batch(rewrite(reordered))


@pytest.mark.parametrize("value", [{}, "x", None, 0, 1.5])
def test_records_must_be_a_json_list(wrapper, value):
    broken = dict(wrapper)
    broken["records"] = value
    with pytest.raises(WireDecodeError, match="records"):
        read_private_calibration_batch(rewrite(broken))


def test_record_count_must_equal_the_actual_record_count(wrapper):
    """**有意的重复不变量**。

    4A 的 `_file_identity` 也检查这一条，但目的不同：那里是身份摘要构建时的交叉核对，
    这里是保证 reader 不返回一个结构上自相矛盾的 batch。绕过 4A 直接调 reader 时，
    没有这条就会得到 `record_count=10` 而实际 8 条的对象。

    去重优化时不要误删其中任何一处。
    """
    broken = dict(wrapper)
    broken["record_count"] = len(wrapper["records"]) + 1
    with pytest.raises(WireDecodeError, match="record_count"):
        read_private_calibration_batch(rewrite(broken))


@pytest.mark.parametrize("value", [True, "3", 1.0, None])
def test_record_count_must_be_a_real_int(wrapper, value):
    broken = dict(wrapper)
    broken["record_count"] = value
    with pytest.raises(WireDecodeError, match="record_count"):
        read_private_calibration_batch(rewrite(broken))


# ---------------------------------------------------------------------------
# envelope：exact ordered 2 keys
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("missing", list(RECORD_ENVELOPE_KEYS))
def test_missing_envelope_key_is_red(wrapper, missing):
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    del broken["records"][0][missing]
    with pytest.raises(WireDecodeError) as excinfo:
        read_private_calibration_batch(rewrite(broken))
    assert missing in str(excinfo.value)
    assert "records[0]" in str(excinfo.value)


def test_unknown_envelope_key_is_red(wrapper):
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    broken["records"][0]["surprise"] = 1
    with pytest.raises(WireDecodeError, match="surprise"):
        read_private_calibration_batch(rewrite(broken))


def test_envelope_key_order_matters(wrapper):
    broken = dict(wrapper)
    first = wrapper["records"][0]
    broken["records"] = [
        {"calibration_record": first["calibration_record"],
         "selection_group": first["selection_group"]},
        *wrapper["records"][1:],
    ]
    with pytest.raises(WireDecodeError, match="键序"):
        read_private_calibration_batch(rewrite(broken))


@pytest.mark.parametrize("value", [None, 1, [], {}])
def test_selection_group_must_be_a_string(wrapper, value):
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    broken["records"][0]["selection_group"] = value
    with pytest.raises(WireDecodeError, match="selection_group"):
        read_private_calibration_batch(rewrite(broken))


@pytest.mark.parametrize("value", [None, 1, "x", []])
def test_envelope_must_be_an_object(wrapper, value):
    broken = dict(wrapper)
    broken["records"] = [value, *wrapper["records"][1:]]
    with pytest.raises(WireDecodeError, match=r"records\[0\]"):
        read_private_calibration_batch(rewrite(broken))


# ---------------------------------------------------------------------------
# 委托给既有 inverse authority
# ---------------------------------------------------------------------------

def test_records_are_delegated_to_calibration_record_from_dict(raw, wrapper, monkeypatch):
    """spy 包裹真实 classmethod。

    本档最容易出现的错误实现是直接 `decode_dataclass_strict(...)` 或
    `CalibrationRecord(**payload)`——happy path 仍然可能全绿，但
    `source_occurrence_from_dict` 的 `occurrence_id` verifier 会被整个跳过。
    要钉的是「reader 委托给既有 inverse authority」，不是「最后碰巧造出了同样的对象」。
    """
    calls = []
    real = CalibrationRecord.from_dict.__func__

    def spy(cls, payload, *, where="calibration_record"):
        calls.append(where)
        return real(cls, payload, where=where)

    monkeypatch.setattr(CalibrationRecord, "from_dict", classmethod(spy))
    read_private_calibration_batch(raw, where="probe")

    assert len(calls) == len(wrapper["records"])
    assert calls[0] == "probe.records[0].calibration_record"
    assert calls[-1] == f"probe.records[{len(wrapper['records']) - 1}].calibration_record"


def test_a_tampered_occurrence_id_is_caught_through_the_reader(wrapper):
    """端到端：`occurrence_id` verifier 没有被 reader 这一层绕过去。"""
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    record = dict(broken["records"][0]["calibration_record"])
    record["source_occurrences"] = [dict(o) for o in record["source_occurrences"]]
    record["source_occurrences"][0]["occurrence_id"] = "occ:" + "0" * 64
    broken["records"][0]["calibration_record"] = record
    with pytest.raises(WireDecodeError, match="occurrence_id"):
        read_private_calibration_batch(rewrite(broken))


def test_reader_imports_the_production_key_authority():
    """正向 wiring：reader 必须 import 那两个生产常量。

    P0 阶段这条还是假命题（reader 尚未用到它们），现在才成立。
    钉的是 AST 的 `ImportFrom`，不是源码子串——注释与诊断文本里出现常量名是正常的。
    """
    tree = ast.parse(inspect.getsource(batch_reader))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("serialize_batches")
        for alias in node.names
    }
    assert {"BATCH_WRAPPER_KEYS", "RECORD_ENVELOPE_KEYS"} <= imported


def test_reader_does_not_restate_the_key_tuples():
    """并且不得自己重写一份等价 tuple（E4B3-P2 在 P0 已建立，这里对 reader 再钉一次）。"""
    tree = ast.parse(inspect.getsource(batch_reader))
    literals = {
        tuple(e.value for e in node.elts)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Tuple, ast.List)) and node.elts
        and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts)
    }
    assert BATCH_WRAPPER_KEYS not in literals
    assert RECORD_ENVELOPE_KEYS not in literals


# ---------------------------------------------------------------------------
# 三条职责边界的正向控制
# ---------------------------------------------------------------------------

def test_duplicate_candidate_ids_are_read_faithfully(wrapper):
    """**过严控制 E4B3-12**：重复 candidate ID 在本层必须能读出来。

    去重是 candidate authority index 的职责（4C）。reader 顺手拒掉，两档就无法各自
    证明自己，而"文件里到底写了什么"这个问题也就再也答不上来了。
    """
    duplicated = dict(wrapper)
    first = wrapper["records"][0]
    duplicated["records"] = [first, first]
    duplicated["record_count"] = 2

    result = read_private_calibration_batch(rewrite(duplicated))
    assert len(result.envelopes) == 2
    ids = [e.calibration_record.mapping_candidate_id for e in result.envelopes]
    assert ids[0] == ids[1]


def test_a_business_invalid_record_is_read_faithfully(wrapper):
    """**过严控制 E4B3-13**：结构可恢复但业务非法的记录必须能读出来。

    `human_confirmed` 且人工字段全为 null：`from_dict` 成功，
    `validate_calibration_record` 拒绝。业务校验属 4D 的 graft 之后，不属 reader。
    """
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    record = dict(broken["records"][0]["calibration_record"])
    record["annotation"] = {**record["annotation"], "decision": "human_confirmed"}
    broken["records"][0]["calibration_record"] = record

    result = read_private_calibration_batch(rewrite(broken))
    first = result.envelopes[0].calibration_record
    assert first.annotation.decision is AnnotationDecision.HUMAN_CONFIRMED
    # 第三层确实会拒它——否则这条正向控制没有区分力。
    assert validate_calibration_record(first) != []


def test_reader_makes_no_group_ownership_judgement(wrapper):
    """batch1 的文件里出现 batch2 组名，reader 仍应忠实读出。

    组归属与所在文件是否匹配（design §6.5:789-800）属摄入层。
    """
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    broken["records"][0]["selection_group"] = "batch2_mr1"

    result = read_private_calibration_batch(rewrite(broken))
    assert result.envelopes[0].selection_group == "batch2_mr1"


# ---------------------------------------------------------------------------
# 诊断
# ---------------------------------------------------------------------------

def test_nested_diagnostics_carry_the_full_breadcrumb(wrapper):
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    record = dict(broken["records"][1]["calibration_record"])
    record["rule_output"] = {**record["rule_output"], "mapping_confidence": "0.75"}
    broken["records"][1]["calibration_record"] = record
    with pytest.raises(WireDecodeError) as excinfo:
        read_private_calibration_batch(rewrite(broken), where="probe")
    assert "probe.records[1].calibration_record.rule_output.mapping_confidence" in str(
        excinfo.value
    )


def test_diagnostics_never_echo_batch_content(wrapper):
    broken = dict(wrapper)
    broken["records"] = [dict(e) for e in wrapper["records"]]
    broken["records"][0]["selection_group"] = [LEAK_CANARY]
    with pytest.raises(WireDecodeError) as excinfo:
        read_private_calibration_batch(rewrite(broken))
    assert LEAK_CANARY not in str(excinfo.value)
    assert LEAK_CANARY not in repr(excinfo.value)


def test_the_reader_signature_takes_bytes_not_paths():
    parameters = inspect.signature(read_private_calibration_batch).parameters
    assert list(parameters) == ["raw", "where"]
    assert parameters["raw"].annotation in (bytes, "bytes")
