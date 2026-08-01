"""CharacterBench A1/A3 运行时 JSON 产物的字节序列化合同（#35）。

模块名刻意不叫 `io.py`，避免与标准库 `io` 混淆。

## 为什么需要这个模块

原来五个写入点各自调用 `Path.write_text(json.dumps(...))`。`write_text`
以文本模式打开文件，**Windows 把 `\\n` 翻成 `\\r\\n`，Linux 不翻**，而
`json.dumps(..., indent=2)` 产出的正是 `\\n`。于是同一份 payload 在两个平台
落盘得到不同字节与不同 SHA-256，而这种不一致不会被任何功能测试发现。

实测后果：`data/characterbench/processed/all_processed_records.json` 的冻结
基线 `sha256 = e24c9256…`（4,425,537 字节、CRLF=0、无结尾 LF），用当前
Windows 写入路径**复现不出来**（会得到 4,529,832 字节的另一个 SHA）。
`#9` / `#24` / `#35` / `#37` 引用的整条 1899/34/1865 基线都锚在那个 SHA 上。

## 三类 JSON 产物家族，结尾 LF 规则不同，刻意不统一

    A1 / A3 运行时流水线 JSON   无结尾 LF   ← 本模块
    PR3 人工校准批次 JSON       恰好一个     calibration_artifact_json_bytes_v1
    仓库内手工维护的审计 JSON   沿用仓库文本合同（不由代码生成）

本模块**只**负责第一类。不要把它套到校准批次上——那是 `#24` PR3 的独立
合同，版本独立、实现不共用。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: 序列化合同版本号，写进 manifest 的 `artifact_serialization_version`
ARTIFACT_SERIALIZATION_VERSION = "characterbench_pipeline_json_bytes_v1"


def characterbench_pipeline_json_bytes_v1(value: object) -> bytes:
    """把 `value` 序列化为冻结合同规定的字节。

    冻结项，任何一项改变都会让下游 SHA 基线失配：

    - UTF-8、无 BOM、仅 LF
    - `indent=2`
    - `ensure_ascii=False`     —— 中文不转义，现有基线是未转义的
    - `sort_keys=False`        —— **承重参数**：现有字节依赖插入顺序
    - `separators=(",", ": ")` —— 与 indent 同用时等于默认值，显式写出是
                                  为了挡住有人改成 `(", ", ": ")`（实测会让
                                  A1 输入多 64,683 字节）
    - `allow_nan=False`        —— 默认的 True 会写出字面量 `NaN`/`Infinity`，
                                  那不是合法 JSON。宁可直接失败，也不产出
                                  下游解析行为不一致的坏文件。
    - **不追加结尾 LF**        —— 身份合同，见模块 docstring

    非有限浮点数会抛 `ValueError`，不静默兜底。
    """
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=False,
        indent=2,
        separators=(",", ": "),
        allow_nan=False,
    )
    return text.encode("utf-8")


def write_characterbench_pipeline_json_v1(path: Path | str, value: Any) -> None:
    """按 v1 合同把 `value` 落盘到 `path`。

    必须走二进制模式。文本模式会把 `newline` 的决定权交回平台，那正是本
    模块要消灭的东西——序列化改对了、写盘仍走文本模式，等于什么都没修。

    先序列化再开文件：`write_bytes` 的实参在打开文件之前求值，所以 NaN 这类
    错误会在磁盘上留下任何东西之前抛出。反过来写（先建文件再序列化）会留下
    一个 0 字节的残留产物，下游按"文件存在即有效"处理就会读到空内容。
    """
    Path(path).write_bytes(characterbench_pipeline_json_bytes_v1(value))
