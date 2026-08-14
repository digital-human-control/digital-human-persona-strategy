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

import hashlib
import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, NamedTuple

from ..build_calibration_set import (
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
)
from ..candidate_identity import candidate_id_digest_v1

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


# ---------------------------------------------------------------------------
# §2 私有批次装配（内存 payload，不写盘）
# ---------------------------------------------------------------------------

#: 两份私有批次共用的批次版本。写进每个 wrapper 顶层，供文件独立判断自己属于哪一版。
CALIBRATION_BATCH_VERSION_V1 = "a3_mc_batch_v0.1"

#: 产生 `private_batch_bundle_sha256` 的算法身份。
BATCH_BUNDLE_DIGEST_VERSION_V1 = "batch_bundle_digest_v1"


class PrivateBatchPayloads(NamedTuple):
    """装配结果。**内部结构，不是公共合同**，不 re-export 到包的 `__all__`。

    `group_candidate_digests` 按 `SELECTION_GROUP_ORDER` 保序，供 manifest 层消费。
    """

    batch1: dict[str, Any]
    batch2: dict[str, Any]
    group_candidate_digests: dict[str, str]


def _assert_occurrences_sorted(record, group_name: str, index: int) -> None:
    """`#37` §7.4：序列化前拒绝未按 `sort_key()` 排序的 `source_occurrences`。

    **拒绝，不是静默排序。** 两种实现都能让最终字节确定，但静默排序会把顺序合同从
    可观察行为里抹掉：调用方永远看不出自己交进来的记录违约，于是「直接构造」这条
    路径可以一直产出乱序记录而没有任何反馈。§7.4 明写「序列化前必须拒绝」。

    **检查落在这里，不落在 `CalibrationRecord.__post_init__`。** 乱序在纯内存 core
    里不构成错误——只有在要产出字节时才是。把它搬进 core validator 会扩大 core 的
    语义，而 core 的不变量集合是 PR2 已冻结的。

    判据是**非降序**而不是严格递增。`sort_key()` 末项是全部 11 个字段的 canonical
    JSON，两条 occurrence 的键相等 ⟹ 全字段相同 ⟹ 已被 `__post_init__` 的
    `occurrence_id` 唯一性拒绝，因此二者在合法输入域上同解，取更弱的那个。

    诊断只带 `selection_group` 与序号（`#37` §10.5 的允许清单），不带任何 occurrence
    内容。release boundary 之后还会再净化一次，那是纵深，不是在这里放松的理由。
    """
    keys = [occurrence.sort_key() for occurrence in record.source_occurrences]
    for position in range(1, len(keys)):
        if keys[position - 1] > keys[position]:
            raise ValueError(
                f"selection_group={group_name} 第 {index} 条记录的 source_occurrences "
                f"未按 sort_key() 排序（首个逆序位置 {position}）；"
                "序列化前必须拒绝，不得静默排序"
            )


#: 私有批次 wrapper 与 record envelope 的**生产** schema authority（`#24` PR4 §4）。
#:
#: 提升成生产常量的理由：在此之前这两组键只是下面两个函数里的裸 dict 字面量，而键序表
#: 只存在于测试文件 `frozen_key_orders.py`。PR4 的 reader 若再列一遍字面量，writer 一份、
#: reader 一份，中间没有任何东西把两者绑住——那正是第二 schema authority。
#:
#: **是有序 `tuple` 而不是 `frozenset`。** `calibration_artifact_json_bytes_v1` 用
#: `sort_keys=False`，字面量顺序直接决定最终文件字节，顺序本身就是合同的一部分。
#:
#: writer 的 dict 字面量刻意**不**改写成 `dict(zip(KEYS, values))`：单一来源看起来更纯，
#: 但会降低可读性、引入位置错位风险，并为 PR3 已冻结的生产路径带来不必要改写。改为在
#: 进入 canonical serialization 前做生产自检。
BATCH_WRAPPER_KEYS = (
    "calibration_batch_version",
    "batch_id",
    "record_count",
    "records",
)

RECORD_ENVELOPE_KEYS = (
    "selection_group",
    "calibration_record",
)


def _assert_exact_key_order(
    payload: dict[str, Any], expected: tuple[str, ...], where: str,
) -> None:
    """键集合**与顺序**都必须精确相等。

    写成 `tuple(payload) == expected` 而不是 `set(payload) == set(expected)`：集合比较
    对调换键序完全无感，而调换键序会改变最终文件字节与两个批次 SHA。
    """
    if tuple(payload) != expected:
        extra = sorted(set(payload) - set(expected))
        missing = sorted(set(expected) - set(payload))
        # 只报键名与计数，不回显任何值——记录正文含角色名与候选 ID。
        raise ValueError(
            f"{where} 的键序或键集合不符合冻结生产合同（缺 {missing}，多 {extra}）"
        )


def _wrapper(batch_id: str, envelopes: list[dict[str, Any]]) -> dict[str, Any]:
    # 键的写入顺序就是 BATCH_WRAPPER_KEYS。`calibration_artifact_json_bytes_v1` 用
    # sort_keys=False，所以这里的字面量顺序直接决定最终文件字节。
    wrapper = {
        "calibration_batch_version": CALIBRATION_BATCH_VERSION_V1,
        "batch_id": batch_id,
        "record_count": len(envelopes),
        "records": envelopes,
    }
    _assert_exact_key_order(wrapper, BATCH_WRAPPER_KEYS, "private calibration batch wrapper")
    return wrapper


def build_private_batch_payloads_v1(build: CalibrationCoreBuild) -> PrivateBatchPayloads:
    """完整 `CalibrationCoreBuild` → 两份 wrapper payload + 每组候选聚合摘要。

    **必须收完整 build，不能只收 records 列表**（`#37` §2.4）。`selection_group` 归属
    只能从完整 build 唯一推导；只给 records 时实现者只剩「按计数切连续片段」或「解析
    `sampling_reason` 文本」两条路，两者都是把合同交给实现者去猜。envelope 存在的理由
    也在这里——`CalibrationRecord` 本身没有 `selection_group` 字段。

    **core 不变量先跑，且在摘要之前。** 手工拼出来的 build 是 PR3 的真实入口，它没有
    任何不变量先跑过；先算摘要再校验，等于在一个可能自相矛盾的分组上已经产出了值。

    **records 保持 builder 的输出顺序，这里不二次排序。** 重排会改变文件字节与两个
    批次 SHA，而 `#37` §2.2 把顺序也写进了合同。

    送进 `candidate_id_digest_v1` 的是 `group.candidate_ids`（有序 tuple）**原样**。
    不得先 `set()`／`sorted(set())`：摘要原语的签名是 `Collection[str]`，`set` 是合法
    `Collection`，它没有能力发现调用方已经把重复信息丢掉了。
    """
    if type(build) is not CalibrationCoreBuild:
        raise TypeError(
            "私有批次装配必须收完整 CalibrationCoreBuild，"
            f"实得 {type(build).__name__}（组归属无法从裸 records 列表推导）"
        )

    assert_calibration_core_invariants(build)

    group_of_candidate = {
        candidate_id: group.name
        for group in build.selection_groups
        for candidate_id in group.candidate_ids
    }

    def envelopes(records) -> list[dict[str, Any]]:
        built = []
        for index, record in enumerate(records):
            group_name = group_of_candidate[record.mapping_candidate_id]
            # 放在 to_dict() 之前只是不做无用功——两种次序都会抛同一个异常，
            # **没有任何测试能区分它们**（to_dict() 无副作用），所以这不是一条合同，
            # 别把它写成合同。真正的合同是「抛，而不是排序」。
            _assert_occurrences_sorted(record, group_name, index)
            envelope = {
                "selection_group": group_name,
                "calibration_record": record.to_dict(),
            }
            _assert_exact_key_order(
                envelope, RECORD_ENVELOPE_KEYS, f"record envelope[{index}]",
            )
            built.append(envelope)
        return built

    return PrivateBatchPayloads(
        batch1=_wrapper("batch1", envelopes(build.batch1_records)),
        batch2=_wrapper("batch2", envelopes(build.batch2_records)),
        group_candidate_digests={
            group.name: candidate_id_digest_v1(group.candidate_ids)
            for group in build.selection_groups
        },
    )


# ---------------------------------------------------------------------------
# §8 Bundle identity（最小骨架：happy path 之外的合同在 RED-2B-2 落地）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BatchFileIdentity:
    """一个私有批次文件的身份。**内部结构，不 re-export。**

    `frozen=True` 不是装饰：identity 一旦建立就是后续全部 decision 的绑定锚，
    可就地改写等于让锚点漂移而没有任何痕迹。
    """

    path: str
    sha256: str
    record_count: int


@dataclass(frozen=True)
class BundleIdentity:
    """两个私有批次文件合起来的身份。**内部结构，不 re-export。**

    深不可变靠两层：本类与 `BatchFileIdentity` 都 `frozen`，`batch_files` 是 `tuple`。
    只冻顶层时 `bundle.batch_files[0].sha256 = ...` 仍然成立——那时身份照样能被就地改。
    """

    calibration_batch_version: str
    batch_bundle_digest_version: str
    private_batch_bundle_sha256: str
    batch_files: tuple[BatchFileIdentity, ...]
    total_candidate_count: int


def _file_identity(path: str, raw: bytes) -> BatchFileIdentity:
    """单个文件的身份。**SHA 直接算传入的字节。**

    `json.loads()` 在这里只用于交叉核对计数，**不得**参与 SHA：写成
    `sha256(json.dumps(json.loads(raw), ...))` 会把刚冻结的 artifact byte 合同绕掉，
    文件身份从字节身份降级成语义 JSON 身份。
    """
    decoded = json.loads(raw.decode("utf-8"))
    version = decoded["calibration_batch_version"]
    declared = decoded["record_count"]
    actual = len(decoded["records"])
    if declared != actual:
        # 只报路径、类别与两个数字。记录正文含 candidate ID 与角色 slug，不进异常。
        raise ValueError(
            f"{path} 的 record_count 声明 {declared} 与实际 records 数 {actual} 不一致"
        )
    return version, BatchFileIdentity(
        path=path,
        sha256=hashlib.sha256(raw).hexdigest(),
        record_count=actual,          # 用通过一致性检查后的**实际**数，不是声明值
    )


def build_bundle_identity_v1(batch1_bytes: bytes, batch2_bytes: bytes) -> BundleIdentity:
    """最终字节 → bundle identity。

    **只收 bytes。** `sha256` 与 `record_count` 都能从字节自己推出，让调用方传进来等于
    主动制造第二事实源——而第二事实源正是本档要防的东西。

    bundle entries 由两个 file identity **投影**而来，不另拼一份
    `{path, sha256, record_count}`：另拼一份就是同一组值的第二个写法，两者会各自漂移。
    """
    versioned = [
        _file_identity(path, raw)
        for path, raw in zip(BATCH_BUNDLE_PATHS_V1, (batch1_bytes, batch2_bytes))
    ]
    versions = {version for version, _ in versioned}
    if len(versions) != 1:
        # 只报类别与数量，不回显正文，也不回显两个版本串本身。
        raise ValueError(
            f"两份私有批次的 calibration_batch_version 必须相同，实得 {len(versions)} 种"
        )
    files = tuple(identity for _, identity in versioned)
    entries = [
        {
            "path": identity.path,
            "sha256": identity.sha256,
            "record_count": identity.record_count,
        }
        for identity in files
    ]
    return BundleIdentity(
        # 来自两份最终字节并通过相等校验，**不是**模块常量：常量会让
        # 「两个文件都是 v0.2、常量还是 v0.1」这种分叉在 identity 上完全看不出来。
        calibration_batch_version=versions.pop(),
        # 这一项不从字节推出——它是产生下面那个 SHA 的**算法身份**，来自冻结常量。
        # 冻进 identity 的理由是 authority 完整性：三个 binding 字段应当同出一源。
        batch_bundle_digest_version=BATCH_BUNDLE_DIGEST_VERSION_V1,
        private_batch_bundle_sha256=hashlib.sha256(
            batch_bundle_digest_payload_v1(entries)
        ).hexdigest(),
        batch_files=files,
        total_candidate_count=sum(identity.record_count for identity in files),
    )
