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
import re
from collections.abc import Collection

# ---------------------------------------------------------------------------
# §1.5 产物字节
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# §1.4 bundle 摘要的输入域
# ---------------------------------------------------------------------------

#: bundle 内的两个**逻辑名称**。不是磁盘路径——磁盘位置由公开 manifest 的
#: `private_payload_location` 表达，不参与摘要。
BATCH_BUNDLE_PATHS_V1 = ("batch1.json", "batch2.json")

#: 无锚点，配合 `fullmatch()` 使用。
#:
#: 这里用 `re.compile()`，而 `calibration/schema.py` 里存的是模式字符串——两处不一致是
#: 有原因的：core 的无写盘门禁把 `compile` 列在 `_BANNED_DYNAMIC_NAMES` 里（它拦的是
#: 内建 `compile()` 这条动态派发逃逸），而门禁的 `_called_name()` 只拿得到属性名，
#: 分不清 `re.compile`。`io/` 不在那条非递归 glob 的扫描范围内，所以可以照合同原样写。
#: 若将来这个函数被搬回 core，门禁会立刻报出来——那是想要的行为。
SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")


def validate_batch_bundle_entries_v1(entries: Collection[dict]) -> None:
    """校验 bundle 条目的合法输入域（`#37` §1.4）。

    **缺了这一层不是异常，是静默错值。** 合同记录的实测：`sha256` 写成 64 位大写、
    `123`、`null` 时 `json.dumps` 一律正常通过，产出一个看起来正常的、错误的
    `private_batch_bundle_sha256`——而那个值要写进公开 manifest 当承诺，并且是全部
    `completed_decisions.json` 的绑定锚。

    几处刻意的严格：

    - `type(entry) is not dict` 而非 `isinstance` —— `["path", "sha256", "record_count"]`
      能通过下一行的键集合检查（`set()` 接受任意可迭代对象），要到索引时才炸成
      `TypeError: list indices must be integers`，诊断指向错误的位置。
    - `type(v) is int` 而非 `isinstance` —— `record_count=True` 会序列化成 `true` 而不是
      `1`，字节不同，而 `isinstance(True, int)` 为真，挡不住它。
    - `path` 只接受两个逻辑名 —— 禁止 `./batch1.json`、完整相对路径，以及
      `str(Path("batches") / "batch1.json")` 在 Windows 上产出的反斜杠变体。

    **不做 `record_count == len(decoded_batch["records"])`。** 本函数的输入只有 entries，
    没有 decoded batch 可比；加参数就等于把装配层的职责塞进原语。该交叉检查在组装
    `BatchFileIdentity` 之前做。

    异常消息只报类别与数量，不复述 `sha256` 取值——它是私有批次的身份。
    """
    if len(entries) != 2:
        raise ValueError(f"batch bundle 必须恰好 2 个 entry，实得 {len(entries)}")

    for entry in entries:
        if type(entry) is not dict:
            raise TypeError(f"batch bundle entry 必须是 dict，实得 {type(entry).__name__}")
        if set(entry) != {"path", "sha256", "record_count"}:
            raise ValueError("batch bundle entry 的键必须恰好是 path/sha256/record_count")
        if type(entry["path"]) is not str:
            raise TypeError(f"path 必须是 str，实得 {type(entry['path']).__name__}")
        if type(entry["sha256"]) is not str:
            raise TypeError(f"sha256 必须是 str，实得 {type(entry['sha256']).__name__}")
        if not SHA256_HEX_RE.fullmatch(entry["sha256"]):
            raise ValueError("sha256 必须是 64 位小写十六进制")
        if type(entry["record_count"]) is not int:
            raise TypeError(
                "record_count 必须是 int（bool 是 int 子类，明确排除），"
                f"实得 {type(entry['record_count']).__name__}"
            )
        if entry["record_count"] < 0:
            raise ValueError("record_count 不能为负")

    paths = [entry["path"] for entry in entries]
    if len(paths) != len(set(paths)):
        raise ValueError("batch bundle 的 path 不得重复")
    if set(paths) != set(BATCH_BUNDLE_PATHS_V1):
        raise ValueError(
            "batch bundle 的 path 必须恰好是 "
            f"{BATCH_BUNDLE_PATHS_V1[0]} 与 {BATCH_BUNDLE_PATHS_V1[1]}"
        )


def batch_bundle_digest_payload_v1(entries: Collection[dict]) -> bytes:
    """两个私有批次文件 → bundle 摘要的 canonical 载荷（`#37` §1.4）。

    调用方对载荷取 SHA-256 得到 `private_batch_bundle_sha256`：

        private_batch_bundle_sha256 = hashlib.sha256(
            batch_bundle_digest_payload_v1(entries)
        ).hexdigest()

    **这里刻意只提供载荷，不提供一个叫 `batch_bundle_digest_v1` 的函数。** 合同冻结的
    是载荷构造、上面那行 SHA-256、以及**算法版本名**；那个版本名写进公开 manifest 的
    版本字段，不是一个必须存在的 Python 符号。

    归一化有**两个维度**，缺一不可：

    - 条目**之间**：按 `path` 升序。
    - 条目**之内**：`sort_keys=True`。`#37` §1.4 点名——只按 `path` 排序解决不了条目内
      键序，实测相同值、不同键序会产生不同字节与不同摘要。仅写「compact JSON」等于把一个
      未定义术语换成另一个。

    字节形态与 `calibration_artifact_json_bytes_v1` **几乎处处相反**：紧凑分隔符、无缩进、
    **无尾随 LF**、不写盘。两者是两份合同，不要抽成一个「通用 canonical serializer」。

    只摘三个键是归一化的一部分，不是容错：多余键在上面的校验层就被拒绝了，走不到这里。
    """
    validate_batch_bundle_entries_v1(entries)

    normalized = sorted(
        [
            {
                "path": entry["path"],
                "sha256": entry["sha256"],
                "record_count": entry["record_count"],
            }
            for entry in entries
        ],
        key=lambda entry: entry["path"],
    )
    text = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return text.encode("utf-8")
