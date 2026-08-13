"""私有批次的读取（PR4 合同 §4）。

## 全仓第一个反向进入批次的模块

PR3 一直是「内存对象 → bytes」。本模块是第一次「bytes → 内存对象」，因此也是第二
事实源最容易长出来的地方。两条通道必须严格分开：

```text
身份通道                              语义通道
raw = path.read_bytes()               同一份 raw bytes
        ↓                                     ↓
build_bundle_identity_v1(raw, raw)    UTF-8 / JSON 解析
        ↓                                     ↓
实际 bundle identity                  wrapper / envelope 严格校验
        ↓                                     ↓
与 decision 声明值 exact compare       调用 core / mapping 的逆函数恢复领域对象
```

**语义通道的产物永不回流到身份通道。** 不得出现 `sha256(json.dumps(json.loads(raw)))`
或 `sha256(record.to_dict()...)`——那会把文件身份从字节身份降级成语义 JSON 身份，
PR3 刚冻结的字节合同随之作废。

## verifier 重算是必须做的

    producer 重算   把重序列化 / 内存对象当摘要输入     禁止（第二事实源）
    verifier 重算   从磁盘原始字节重新算一遍再比对       **必须**（design §6.5:762）

**decision 声明的 SHA 是待验证值，不是重算来源。** 公开 manifest 里的那个值同样不是
——它是另一个对象的另一个值（design §6.5:754）。

## 身份层并非"完全不碰 JSON"

`serialize_batches._file_identity` 的 SHA 取 `hashlib.sha256(raw)`（纯字节），但同一
函数确实做一次 `json.loads` 取 `calibration_batch_version` 并交叉核对 `record_count`。
这是 PR3 冻结的行为，本模块复用不改。推论：**语法损坏的 JSON 在身份层就会失败**，
不会留到语义层；而 `records[]` 内容非法**不**影响身份层。

## LIMITATION-PR4-BATCH-RELEASE-AUTHENTICITY

bundle 绑定证明的是「decision 文件与本次实际摄入的 batch bytes 一致」，**不证明**
这些 bytes 就是该 calibration release 的权威发布批次——两者被同时替换并重新生成
匹配摘要时，本模块的局部检查仍然自洽。外部真实性 / freshness 归 `#32`。
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from ..schema import CalibrationRecord
from ...wire_decode import WireDecodeError
from .serialize_batches import (
    BATCH_WRAPPER_KEYS,
    BundleIdentity,
    RECORD_ENVELOPE_KEYS,
    build_bundle_identity_v1,
)


def verify_bundle_binding_v1(
    *,
    batch1_bytes: bytes,
    batch2_bytes: bytes,
    declared_batch_version: str,
    declared_bundle_sha256: str,
) -> BundleIdentity:
    """校验 decision 文件声明的批次绑定，返回**重算得到**的 bundle identity。

    只收字节，不收路径：读盘归调用方。收 `Path` 会让本层同时承担"去哪读"的职责，
    而那件事已由 `release.py` 的 root policy 冻结——两处各自决定路径，迟早指向
    不同的地方。

    `declared_batch_version` 的比对落在这里而不是 wire parse 层：parse 层拿不到批次，
    只能校验形状；design §6.5:760 要求它与**批次**比对。
    """
    identity = build_bundle_identity_v1(batch1_bytes, batch2_bytes)

    if identity.calibration_batch_version != declared_batch_version:
        # 只报字段名与类别，不回显两个版本串本身，也不回显批次正文。
        raise ValueError(
            "completed_decisions.json 声明的 calibration_batch_version 与私有批次不一致"
        )

    if identity.private_batch_bundle_sha256 != declared_bundle_sha256:
        raise ValueError(
            "completed_decisions.json 声明的 private_batch_bundle_sha256 与从原始批次"
            "字节重算的结果不一致；声明值是待验证值，不是重算来源"
        )

    return identity


@dataclass(frozen=True)
class ReadRecordEnvelope:
    """一条 envelope 的忠实恢复结果。

    `selection_group` 与记录**成对**返回，不拆成两个平行序列——design §4.1 记录过那个
    教训：扁平列表各自处理后，来源之间的对应关系就丢了，「看得出有哪些值，看不出哪个
    配哪个」。忠实读取不该制造这种损耗。
    """

    selection_group: str
    calibration_record: CalibrationRecord


@dataclass(frozen=True)
class PrivateBatchRead:
    """batch metadata + envelopes。**没有别的。**

    刻意不含 candidate index、covered / pending / counts、group-file ownership 判定：
    那些分别属于 4C 与摄入层。reader 的合同只有一句——
    「我能忠实恢复这个 batch 文件里写了哪些 CalibrationRecord。」
    """

    calibration_batch_version: str
    batch_id: str
    record_count: int
    envelopes: tuple[ReadRecordEnvelope, ...]


def _assert_exact_ordered_keys(payload: object, expected: tuple[str, ...], where: str) -> None:
    """键集合**与顺序**都必须精确相等。

    只比 key set 的 reader 会接受一份**不是** PR3 canonical wire 的文件。这与 4A 的
    SHA 门禁不重复：绕过 4A 直接调用 reader，也只应能读 PR3 定义的 canonical artifact。
    """
    if type(payload) is not dict:
        raise WireDecodeError(
            f"{where} 必须是 JSON object，实得 {type(payload).__name__}"
        )
    if tuple(payload) != expected:
        extra = sorted(set(payload) - set(expected))
        missing = sorted(set(expected) - set(payload))
        raise WireDecodeError(
            f"{where} 的键序或键集合不符合冻结生产合同（缺 {missing}，多 {extra}）"
        )


def read_private_calibration_batch(
    raw: bytes, *, where: str = "private_batch",
) -> PrivateBatchRead:
    """原始字节 → 忠实恢复的私有批次（PR4 合同 §4.1 语义通道）。

    ## 只知道两层

    wrapper 的 4 键与 envelope 的 2 键——那是 PR3 batch **文件格式**本身，属 I/O 层，
    且两组键都从 `serialize_batches` **import** 而来，本模块不自列。

    记录内部（`CalibrationRecord` 10 键、`RuleOutput` 12 键、`HumanAnnotation` 8 键、
    `SourceOccurrence` 的 12 键 calibration wire）一律交给既有 inverse authority
    `CalibrationRecord.from_dict()`。本模块出现 `record_payload["mapping_candidate_id"]`
    这类取值即越界。

    ## 三条不做

        duplicate candidate_id       忠实读出（去重属 4C 的 candidate authority index）
        业务非法但结构可恢复的记录     忠实读出（业务校验属 4D，在 graft 之后）
        group / file ownership 判定   不做（design §6.5:789-800，属摄入层）

    ## record_count 是有意的重复不变量

    `serialize_batches._file_identity`（身份通道）也检查同一条谓词，但目的不同：那里是
    身份摘要构建时的交叉核对，这里是保证 reader 不返回一个结构上自相矛盾的 batch。
    绕过身份通道直接调 reader 时，没有这条就会得到 `record_count` 与实际条数不符的对象。
    **去重优化时不要误删其中任何一处。**
    """
    if type(raw) is not bytes:
        raise WireDecodeError(f"{where} 必须收 bytes，实得 {type(raw).__name__}")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        # 不转述原始异常：它带偏移与字节片段，而批次正文含角色名与来源原文。
        raise WireDecodeError(f"{where} 不是合法的 UTF-8 字节序列") from None

    try:
        payload = json.loads(text)
    except ValueError:
        raise WireDecodeError(f"{where} 不是合法的 JSON") from None

    _assert_exact_ordered_keys(payload, BATCH_WRAPPER_KEYS, where)

    if type(payload["calibration_batch_version"]) is not str:
        raise WireDecodeError(f"{where}.calibration_batch_version 必须是 str")
    if type(payload["batch_id"]) is not str:
        raise WireDecodeError(f"{where}.batch_id 必须是 str")
    # bool 明确排除：isinstance(True, int) 为真。
    if type(payload["record_count"]) is not int:
        raise WireDecodeError(
            f"{where}.record_count 必须是 int（bool 明确排除），"
            f"实得 {type(payload['record_count']).__name__}"
        )
    if type(payload["records"]) is not list:
        raise WireDecodeError(
            f"{where}.records 必须是 JSON list，实得 {type(payload['records']).__name__}"
        )
    if payload["record_count"] != len(payload["records"]):
        raise WireDecodeError(
            f"{where}.record_count 声明值与实际 records 条数不一致"
        )

    envelopes = []
    for index, envelope in enumerate(payload["records"]):
        located = f"{where}.records[{index}]"
        _assert_exact_ordered_keys(envelope, RECORD_ENVELOPE_KEYS, located)
        if type(envelope["selection_group"]) is not str:
            raise WireDecodeError(
                f"{located}.selection_group 必须是 str，"
                f"实得 {type(envelope['selection_group']).__name__}"
            )
        envelopes.append(ReadRecordEnvelope(
            selection_group=envelope["selection_group"],
            calibration_record=CalibrationRecord.from_dict(
                envelope["calibration_record"], where=f"{located}.calibration_record",
            ),
        ))

    return PrivateBatchRead(
        calibration_batch_version=payload["calibration_batch_version"],
        batch_id=payload["batch_id"],
        record_count=payload["record_count"],
        envelopes=tuple(envelopes),
    )
