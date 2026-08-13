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

from .serialize_batches import BundleIdentity, build_bundle_identity_v1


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
