"""私有批次的序列化原语（`#37` §1.4 / §1.5）。

## 为什么在 `io/` 而不是 core

只有一个理由：这些函数需要 `json`，而 `json` 在核心边界的 `_FORBIDDEN_IMPORT_ROOTS`
里。**不是因为它们写盘**——本模块当前一行盘都不写，writer 生命周期是后一档的事
（`#37` §9）。

反过来说，不需要 `json` 的原语就不该搬进来：`candidate_id_digest_v1` 只用 `hashlib`，
留在 `calibration/candidate_identity.py`，那里有自动门禁。

## 两份合同，不要合并

`batch_bundle_digest_payload_v1`（§1.4）与 `calibration_artifact_json_bytes_v1`（§1.5）
的 `json.dumps` 参数**几乎处处相反**：

    §1.4 摘要载荷    sort_keys=True    紧凑分隔符    无缩进    无尾随 LF
    §1.5 产物字节    sort_keys=False   `": "` 冒号   indent=2  恰好一个尾随 LF

前者要的是「同一集合永远同一字节」，所以彻底归一化；后者要给人读，所以保留业务插入序。
把它们抽成一个「通用 canonical serializer」会同时破坏两边——这正是 `#37` §1 开头把五份
合同分开列出的原因。
"""
from __future__ import annotations

import json


def calibration_artifact_json_bytes_v1(value: object) -> bytes:
    """任意 payload → 最终文件字节。

    三类产物（私有批次 / 公开 manifest / preview.0）的**唯一**写出入口（`#37` §14）。
    六个参数每一个都在 v1 合同里，改任意一个都会让全部已发布文件的 SHA 失配：

    - `ensure_ascii=False` —— 中文按 UTF-8 原样落字节，不写成 `\\uXXXX`。
    - `sort_keys=False` —— **有意的**。私有批次要给人读，按业务语义排列比字母序有价值
      得多。代价是每一层的键顺序都成为 schema 的一部分，必须按 `#37` §6 逐层冻结。
    - `indent=2` 与 `separators=(",", ": ")` —— 同时写出不是冗余。实测在 CPython
      3.13.5 上二者输出相同（`indent` 非 `None` 时默认 item separator 本就是 `","`），
      显式写出的价值是把依赖的默认值纳入 v1；误写成不带 `indent` 时的默认
      `(", ", ": ")` 会在逗号与换行之间留下尾随空格，字节改变。
    - `allow_nan=False` —— `NaN` / `Infinity` 不是合法 JSON，写出去外部解析器会报错。

    另冻结：UTF-8、无 BOM、仅 LF、**恰好一个尾随 LF**、文件 SHA 对最终 `read_bytes()`
    结果计算。注意与 `#35` 的 `characterbench_pipeline_json_bytes_v1` **结尾 LF 规则
    相反**（`#37` §13），两者是两份合同，不得为了「统一」合并。

    **禁止用于身份计算。** 本序列化器不得参与 `occurrence_id`、`sort_key()`、
    `candidate_id_digest_v1` 或 `batch_bundle_digest_v1` 的任何一步（`#37` §1.5）。
    """
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=False,
        indent=2,
        separators=(",", ": "),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")
