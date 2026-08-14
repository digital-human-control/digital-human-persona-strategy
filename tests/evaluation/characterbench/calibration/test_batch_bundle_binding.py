"""raw-byte bundle identity verification（PR4 合同 §4.1–§4.2，`#24` PR4 RED-4A）。

## 只做身份通道

    batch1 / batch2 的**原始字节**
            ↓  build_bundle_identity_v1（PR3 冻结实现，全仓唯一摘要实现）
    实际 bundle identity
            ↓  exact compare
    completed_decisions.json 声明的 private_batch_bundle_sha256

**decision 声明的 SHA 是待验证值，不是重算来源。** 同理，公开 manifest 里的那个值也
不是重算来源——它是另一个对象的另一个值（合同 §0.2 / design §6.5:754）。

## verifier 重算是必须做的，不是第二事实源

    producer 重算   把重序列化/内存对象当摘要输入      禁止
    verifier 重算   从磁盘原始字节重新算一遍再比对      **必须做**——这是它存在的理由

design §6.5:762 的断言就是后者。

## 第一层并非"完全不碰 JSON"

实测 `serialize_batches._file_identity`：SHA 取 `hashlib.sha256(raw)`（纯字节），但
同一函数确实做一次 `json.loads(raw.decode("utf-8"))`，用于取
`calibration_batch_version` 并交叉核对 `record_count` 与 `len(records)`。这是 PR3
冻结的行为，PR4 复用不改。

所以"字节身份 vs 语义身份"的可证伪形式**不是**「坏 JSON 也能过第一层」——语法损坏的
JSON 在这一层就会失败。真正的两条是：

    test_structurally_invalid_records_still_pass_the_identity_layer
        records[] 里塞垃圾对象、record_count 与 version 正确 → 通过
        （证明本层不做语义校验，语义校验属 RED-4B）

    test_whitespace_only_change_changes_the_bundle_sha
        只改空白字符、JSON 语义完全等价 → SHA 必须变
        （直接证伪 sha256(json.dumps(json.loads(raw)))）

## 不在本层验证摘要算法本身

happy path 的期望值由 `build_bundle_identity_v1` 自己算出——在**这一层**这是正确的
分层，不是循环论证：摘要算法的正确性由 PR3 的 `test_bundle_identity.py` /
`test_batch_bundle_entries.py` 负责，本层负责的是"声明值 vs 重算值"的绑定。
本层若再抄一遍算法，就成了第二份摘要实现。

「重算确实发生了、且喂进去的是原始字节」由
`test_the_frozen_digest_function_is_called_once_with_the_raw_bytes` 用包裹真实函数的
spy 证明，不靠相等性——相等性在正确实现与"直接回传声明值"上同解。
"""
from __future__ import annotations

import json

import pytest

from evaluation.characterbench.calibration.io import batch_reader
from evaluation.characterbench.calibration.io.serialize_batches import (
    CALIBRATION_BATCH_VERSION_V1,
    build_bundle_identity_v1,
)
from evaluation.characterbench.calibration.io.batch_reader import (
    verify_bundle_binding_v1,
)

LEAK_CANARY = "LEAK_CANARY_9f2c"


def batch_bytes(batch_id: str, record_count: int, *, records=None, separators=(",", ":")):
    """最小合法批次字节。

    **不经过真实序列化器**：本层要的是"某组字节"，而真实序列化器需要完整领域对象。
    `records[]` 内容在本层无关紧要——这正是 §4.1 分层的可证伪点之一。
    """
    payload = {
        "calibration_batch_version": CALIBRATION_BATCH_VERSION_V1,
        "batch_id": batch_id,
        "record_count": record_count,
        "records": records if records is not None else [{"i": i} for i in range(record_count)],
    }
    return json.dumps(payload, ensure_ascii=False, separators=separators).encode("utf-8")


@pytest.fixture
def pair():
    #: 规模 4 / 3 —— 避开 149（真实批次）、13（PR3 合成）、7/3（RED-1 合成）。
    #: 三处各不相同，跨文件复制粘贴会被立刻看出来。
    return batch_bytes("batch1", 4), batch_bytes("batch2", 3)


@pytest.fixture
def declared(pair):
    identity = build_bundle_identity_v1(*pair)
    return identity.private_batch_bundle_sha256


# ---------------------------------------------------------------------------
# 正向
# ---------------------------------------------------------------------------

def test_matching_declaration_passes_and_returns_the_recomputed_identity(pair, declared):
    identity = verify_bundle_binding_v1(
        batch1_bytes=pair[0], batch2_bytes=pair[1],
        declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
        declared_bundle_sha256=declared,
    )
    assert identity.private_batch_bundle_sha256 == declared
    # 返回的是完整重算身份，带有声明里根本没有的字段——声明值无法伪造出它。
    assert identity.total_candidate_count == 7
    assert len(identity.batch_files) == 2


def test_structurally_invalid_records_still_pass_the_identity_layer():
    """本层不做语义校验：`records[]` 是垃圾对象也照样通过。

    正向控制。谁把 RED-4B 的反序列化提前到这一层，这条就红——那会让身份通道依赖
    语义通道，两条通道的方向就反了。
    """
    garbage = [{"definitely": "not a calibration record"}, 12345]
    left = batch_bytes("batch1", 2, records=garbage)
    right = batch_bytes("batch2", 0, records=[])
    identity = build_bundle_identity_v1(left, right)

    result = verify_bundle_binding_v1(
        batch1_bytes=left, batch2_bytes=right,
        declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
        declared_bundle_sha256=identity.private_batch_bundle_sha256,
    )
    assert result.private_batch_bundle_sha256 == identity.private_batch_bundle_sha256


# ---------------------------------------------------------------------------
# 身份是字节身份
# ---------------------------------------------------------------------------

def test_whitespace_only_change_breaks_the_binding(pair, declared):
    """JSON 语义完全等价、仅分隔符空白不同 —— 绑定必须断。

    直接证伪 `sha256(json.dumps(json.loads(raw)))`：那种实现会把两份字节归一化成同一
    个摘要，于是"文件被改过"这件事在身份层消失。

    **穿过被测函数而不是直接调 `build_bundle_identity_v1`。** 后者只是在重测 PR3——
    注入 E4A-3（在本层做 JSON 归一化再送进摘要）时它照样绿，对本层没有防护力。
    """
    spaced = batch_bytes("batch1", 4, separators=(", ", ": "))
    assert json.loads(spaced) == json.loads(pair[0])       # 语义等价
    assert spaced != pair[0]                                # 字节不同

    with pytest.raises(ValueError, match="private_batch_bundle_sha256"):
        verify_bundle_binding_v1(
            batch1_bytes=spaced, batch2_bytes=pair[1],
            declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
            declared_bundle_sha256=declared,
        )


@pytest.mark.parametrize("which", [0, 1], ids=["batch1", "batch2"])
def test_a_single_record_byte_change_breaks_the_binding(pair, declared, which):
    """改动 `records[]` 内部的一个字节。

    刻意选一个**保持结构与计数都合法**的锚点：改 `record_count` 这种键会在
    `_file_identity` 里触发 KeyError，那是结构失败而不是绑定失败，两者混在一起
    这条就证明不了"字节变了绑定就断"。
    """
    mutated = list(pair)
    mutated[which] = mutated[which].replace(b'{"i":0}', b'{"i":9}', 1)
    assert mutated[which] != pair[which]
    assert json.loads(mutated[which])["record_count"] == len(
        json.loads(mutated[which])["records"]
    )

    with pytest.raises(ValueError, match="private_batch_bundle_sha256"):
        verify_bundle_binding_v1(
            batch1_bytes=mutated[0], batch2_bytes=mutated[1],
            declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
            declared_bundle_sha256=declared,
        )


def test_swapping_the_two_batches_breaks_the_binding(pair, declared):
    """读取器把 batch2 的字节喂到第一个位置时必须失败。

    `build_bundle_identity_v1` 内部按 `BATCH_BUNDLE_PATHS_V1` 与传入字节 `zip`，
    调换后 batch2 的 SHA 会被标注成 `batch1.json`，摘要随之不同。这条钉住的是
    **读取器的映射方向**，而不是依赖"恰好会失败"。
    """
    with pytest.raises(ValueError, match="private_batch_bundle_sha256"):
        verify_bundle_binding_v1(
            batch1_bytes=pair[1], batch2_bytes=pair[0],
            declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
            declared_bundle_sha256=declared,
        )


# ---------------------------------------------------------------------------
# 声明值是待验证值，不是重算来源
# ---------------------------------------------------------------------------

def test_a_wrong_declared_sha_is_rejected(pair):
    with pytest.raises(ValueError, match="private_batch_bundle_sha256"):
        verify_bundle_binding_v1(
            batch1_bytes=pair[0], batch2_bytes=pair[1],
            declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
            declared_bundle_sha256="0" * 64,
        )


def test_a_wrong_declared_batch_version_is_rejected(pair, declared):
    """design §6.5:760：decision 声明的批次版本必须与**批次**一致。

    这条判据在 parse 层刻意留空（那里拿不到批次），落在这里。
    """
    with pytest.raises(ValueError, match="calibration_batch_version"):
        verify_bundle_binding_v1(
            batch1_bytes=pair[0], batch2_bytes=pair[1],
            declared_batch_version="a3_mc_batch_v9.9",
            declared_bundle_sha256=declared,
        )


def test_the_frozen_digest_function_is_called_once_with_the_raw_bytes(pair, declared, monkeypatch):
    """证明重算确实发生、且喂进去的是**原始字节**。

    不用相等性证明——正确实现与"直接把声明值当结果回传"在 happy path 上同解。
    spy 包裹真实函数（不是替换成假实现），所以行为不变，只多记一次调用。
    """
    calls = []
    real = batch_reader.build_bundle_identity_v1

    def spy(batch1_bytes, batch2_bytes):
        calls.append((batch1_bytes, batch2_bytes))
        return real(batch1_bytes, batch2_bytes)

    monkeypatch.setattr(batch_reader, "build_bundle_identity_v1", spy)

    verify_bundle_binding_v1(
        batch1_bytes=pair[0], batch2_bytes=pair[1],
        declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
        declared_bundle_sha256=declared,
    )

    assert len(calls) == 1
    assert calls[0] == (pair[0], pair[1])          # 原始字节，未经任何归一化


def test_the_declared_sha_is_not_used_as_the_digest_input(pair):
    """哨兵：一个**不可能**由真实字节算出的声明值必须被拒，而不是被采纳。

    与 `test_a_wrong_declared_sha_is_rejected` 的区别在措辞之外：这里的哨兵值形状
    合法（64 位小写十六进制），因此不会被形状检查顺带挡掉——只能由真正的比对拒绝。
    """
    sentinel = "f" * 64
    with pytest.raises(ValueError, match="private_batch_bundle_sha256"):
        verify_bundle_binding_v1(
            batch1_bytes=pair[0], batch2_bytes=pair[1],
            declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
            declared_bundle_sha256=sentinel,
        )


# ---------------------------------------------------------------------------
# 数据边界
# ---------------------------------------------------------------------------

def test_diagnostics_never_echo_batch_content(pair):
    """批次正文含角色名与候选 ID，任何一条诊断都不得回显它。"""
    tainted = batch_bytes("batch1", 1, records=[{"leak": LEAK_CANARY}])
    with pytest.raises(ValueError) as excinfo:
        verify_bundle_binding_v1(
            batch1_bytes=tainted, batch2_bytes=pair[1],
            declared_batch_version=CALIBRATION_BATCH_VERSION_V1,
            declared_bundle_sha256="0" * 64,
        )
    assert LEAK_CANARY not in str(excinfo.value)
    assert LEAK_CANARY not in repr(excinfo.value)


def test_the_signature_takes_bytes_not_paths():
    """本层不碰文件系统：读盘在调用方，这里只收字节。

    收 `Path` 会让身份层同时承担"去哪读"的职责，而 PR3 的 root policy 已经把那件事
    冻结在 `release.py`。两处各自决定路径，迟早会指向不同的地方。
    """
    import inspect

    parameters = inspect.signature(verify_bundle_binding_v1).parameters
    assert list(parameters) == [
        "batch1_bytes", "batch2_bytes", "declared_batch_version", "declared_bundle_sha256",
    ]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in parameters.values())
