"""私有资产加载器（`#6A`）。

本模块管两类私有资产：**分类词表**与**人工审核决定**。两者共享同一套边界规则，
但回答的问题不同——前者是「这个名字属于哪个集合」，后者是「人在这条记录上判了什么」。

## 为什么存在

`legacy_rules.py` 里内嵌着 **119 处 dataset-specific classification lexicon membership**
（三个 `KNOWN_*` 共 111 处 + `classify_character()` 内 8 处 non-human subtype override），
107 个去重名与 CharacterBench 数据集交集 **100%**。它公开的不只是「这些角色存在」，
而是「这些角色在本数据集里」。本模块把这类真实数据移出 tracked source。

`characterbench_pipeline.py` 里另有 **42 条按数据集行号索引的人工裁决**
（`MANUAL_CATEGORY_BY_INDEX` 35 + `MANUAL_QUALITY_REJECT_BY_INDEX` 6 +
`MANUAL_CATEGORY_OVERRIDE_BY_INDEX` 1），拒绝理由里直接出现角色名与作品名。
它们同样属于本模块的管辖范围。

## 三条硬规则

**一 · 路径必须可注入。** 真实资产位于 gitignored 区域，CI 上不存在。loader 若硬编码
`data/...`，CI 连合成测试都跑不了，只能退化成 skip——那一整层就没有牙齿了。
生产调用可以有 canonical 默认路径，**但 loader 本身必须接受路径参数**。

**二 · 缺失即失败，没有 embedded fallback。** 退回源码常量是最坏的失败方式：
结果看起来完全正常，而实际用的是本该被移除的内嵌词表，且没有任何信号。

**三 · 异常与日志只出现资产身份与计数，不出现条目本身。** 真实词表的每一条都是数据集
专有标识；把它拼进异常，等于把私有资产正文送进日志、CI 输出和错误上报。

## 资产负责 membership，代码负责 priority

本模块只回答「某个名字属于哪些组」。分支优先级（`character_type` → NON_HUMAN →
REAL_OR_HISTORICAL → IP；子类 AI → animal → celestial）仍然冻结在
`classify_character()` 的 `if/elif` 控制流里，**不进资产**。把优先级也数据化属于规则
引擎重构，那时三个字节锚就不再能证明等价了。

同理 `regex OR name_membership` 的**或**关系由代码保持，本模块不参与。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

CLASSIFICATION_LEXICON_SCHEMA_VERSION = "classification_lexicon_v0.1"

#: 三个主分类组。**顺序即 `classify_character()` 的消费顺序**，仅供文档对照；
#: 真正的优先级由那边的 `if/elif` 决定，这里改动不会改变分类。
MAIN_GROUPS = (
    "known_non_human_names",
    "known_real_or_historical_names",
    "known_ip_names",
)

#: non-human 子类 override 组。同样只描述 membership。
OVERRIDE_GROUPS = (
    "ai_or_artificial_entity",
    "animal_or_hybrid",
    "object_or_celestial_entity",
)

LEXICON_GROUPS = MAIN_GROUPS + OVERRIDE_GROUPS

_OVERRIDE_FIELD = "non_human_subcategory_overrides"

#: 词表资产允许出现的**全部**顶层字段。多一个就拒绝。
#:
#: 未经 version bump 就往资产里加字段，等于让同一个 `schema_version` 描述两种不同的
#: 资产形态——下游无法据版本判断该期待什么。要加字段，先 bump schema。
LEXICON_TOP_LEVEL_FIELDS = (
    ("schema_version", "artifact_version", "payload_sha256") + MAIN_GROUPS + (_OVERRIDE_FIELD,)
)


class PrivateAssetError(Exception):
    """私有资产缺失、schema 不合法或摘要不符。

    **只抛不猜。** 任何一种情况都不得回退到内嵌常量——那正是本模块要消除的东西。
    消息中只允许出现资产路径、字段名、组名与计数。
    """


@dataclass(frozen=True)
class ClassificationLexicon:
    schema_version: str
    artifact_version: str
    payload_sha256: str
    _groups: Mapping[str, frozenset[str]]

    def group(self, name: str) -> frozenset[str]:
        if name not in LEXICON_GROUPS:
            raise PrivateAssetError(f"未知词表组 {name!r}；已登记的组：{list(LEXICON_GROUPS)}")
        return self._groups[name]

    @property
    def membership_occurrences(self) -> int:
        """**与 `unique_name_count` 是两个量，不能互相替代。**

        实测：真实词表的 override 8 个成员**全部已在** `KNOWN_*` 中，因此把 override
        整组删掉、或把一个名字从 `ai` 挪到 `animal`，`unique_name_count` 纹丝不动，
        而 `sub_category` 已经变了。
        """
        return sum(len(v) for v in self._groups.values())

    @property
    def unique_name_count(self) -> int:
        return len(frozenset().union(*self._groups.values())) if self._groups else 0


def membership_fingerprint(lexicon: ClassificationLexicon) -> str:
    """按 `(group_name, member)` 对排序后求 SHA-256。

    **不是对并集求 SHA。** 并集哈希对「名字在组间移动」完全不敏感——而那恰好是
    会改变分类结果、却不改变任何计数的一种变化。
    """
    pairs = sorted(f"{g}\x00{m}" for g in LEXICON_GROUPS for m in lexicon.group(g))
    return hashlib.sha256("\n".join(pairs).encode("utf-8")).hexdigest()


def classification_lexicon_payload_sha256(raw: Mapping[str, Any]) -> str:
    """摘要**排除 `payload_sha256` 字段本身**。

    写进被自己哈希的对象里就是自引用：写入后内容改变、摘要随之改变，声明值立刻失效，
    不存在能同时成立的取值。排除该字段是标准解法。

    成员列表排序后参与摘要，因此资产里的条目顺序不影响身份——它描述的是 membership，
    不是排列。
    """
    body = {k: v for k, v in raw.items() if k != "payload_sha256"}
    for g in MAIN_GROUPS:
        if isinstance(body.get(g), list):
            body[g] = sorted(body[g])
    ov = body.get(_OVERRIDE_FIELD)
    if isinstance(ov, dict):
        body[_OVERRIDE_FIELD] = {k: sorted(v) if isinstance(v, list) else v
                                 for k, v in sorted(ov.items())}
    return hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        .encode("utf-8")).hexdigest()


def _reject_unknown_top_level(raw: Mapping[str, Any], allowed: tuple[str, ...], kind: str) -> None:
    """顶层字段集合封口。**在摘要校验之前**做。

    顺序是刻意的：若先报"摘要不符"，会把人引向"重算一下摘要就好"，而真正的问题是
    这个字段根本不该存在。
    """
    extra = sorted(set(raw) - set(allowed))
    if extra:
        raise PrivateAssetError(
            f"{kind}出现未登记的顶层字段 {extra}；已登记：{list(allowed)}。"
            f"新增字段必须先 bump schema_version——否则同一个版本号会描述两种资产形态。")


def _require_declared_sha256(raw: Mapping[str, Any], kind: str) -> str:
    """`payload_sha256` 是**必需**字段，且必须是 64 位小写十六进制。

    早先写成"声明了才校验"，于是缺失时直接采用现场计算值——那等于没有摘要：
    任何被改动过的资产都会自洽。实测真实词表资产从生成起就没有这个字段，
    因此词表这一侧的摘要校验从未真正生效过。
    """
    if "payload_sha256" not in raw:
        raise PrivateAssetError(
            f"{kind}缺少必需字段 payload_sha256。**不接受「没有摘要就按现场计算值」**——"
            f"那样任何被改动过的资产都会自洽，摘要校验永远通过。")
    declared = raw["payload_sha256"]
    if not isinstance(declared, str) or len(declared) != 64 or \
            any(c not in "0123456789abcdef" for c in declared):
        raise PrivateAssetError(
            f"{kind}的 payload_sha256 必须是 64 位小写十六进制"
            f"（实际类型 {type(declared).__name__}；取值不记入消息）")
    return declared


def _read_json(path: Path, kind: str) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise PrivateAssetError(
            f"{kind}私有资产缺失：{p.name}（完整路径未记入消息）。"
            f"**不回退到内嵌常量**——静默 fallback 会让结果看起来正常，"
            f"而实际用的是本该被移除的源码内嵌数据。")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise PrivateAssetError(f"{kind}私有资产 {p.name} 不是合法 JSON：{type(exc).__name__}") from None
    if not isinstance(raw, dict):
        raise PrivateAssetError(f"{kind}私有资产 {p.name} 顶层必须是对象，实际是 {type(raw).__name__}")
    return raw


def _require_name_list(raw: Mapping[str, Any], field: str) -> frozenset[str]:
    """校验一个名称组。**错误消息里只出现字段名与计数，不出现条目。**"""
    if field not in raw:
        raise PrivateAssetError(f"词表缺少必需字段 {field}")
    value = raw[field]
    if not isinstance(value, list):
        raise PrivateAssetError(f"字段 {field} 必须是数组，实际是 {type(value).__name__}")
    if not all(isinstance(x, str) for x in value):
        bad = sum(1 for x in value if not isinstance(x, str))
        raise PrivateAssetError(f"字段 {field} 含 {bad} 个非字符串条目")
    if len(set(value)) != len(value):
        raise PrivateAssetError(
            f"字段 {field} 存在重复条目：{len(value)} 项中只有 {len(set(value))} 项唯一")
    return frozenset(value)


def load_classification_lexicon(path: Path | str) -> ClassificationLexicon:
    """加载并校验私有分类词表。路径**必须**由调用方给出。"""
    raw = _read_json(Path(path), "分类词表")
    _reject_unknown_top_level(raw, LEXICON_TOP_LEVEL_FIELDS, "分类词表")

    got = raw.get("schema_version")
    if got != CLASSIFICATION_LEXICON_SCHEMA_VERSION:
        raise PrivateAssetError(
            f"schema_version 不匹配：期望 {CLASSIFICATION_LEXICON_SCHEMA_VERSION!r}，"
            f"实际 {got!r}。不同版本字段含义可能不同，拒绝按当前版本解释。")

    artifact_version = _require_text(raw, "artifact_version", "分类词表")
    declared = _require_declared_sha256(raw, "分类词表")

    groups: dict[str, frozenset[str]] = {g: _require_name_list(raw, g) for g in MAIN_GROUPS}

    if _OVERRIDE_FIELD not in raw:
        raise PrivateAssetError(f"词表缺少必需字段 {_OVERRIDE_FIELD}")
    ov = raw[_OVERRIDE_FIELD]
    if not isinstance(ov, dict):
        raise PrivateAssetError(f"字段 {_OVERRIDE_FIELD} 必须是对象，实际是 {type(ov).__name__}")
    unknown = sorted(set(ov) - set(OVERRIDE_GROUPS))
    if unknown:
        raise PrivateAssetError(f"{_OVERRIDE_FIELD} 出现未登记的组：{unknown}")
    for g in OVERRIDE_GROUPS:
        if g not in ov:
            raise PrivateAssetError(f"{_OVERRIDE_FIELD} 缺少必需的组 {g}")
        groups[g] = _require_name_list(ov, g)

    digest = classification_lexicon_payload_sha256(raw)
    if declared != digest:
        raise PrivateAssetError(
            "payload_sha256 与实际内容不符——资产被改动但摘要未同步更新。"
            "（两个摘要值均不记入消息，请用离线工具比对。）")

    return ClassificationLexicon(
        schema_version=raw["schema_version"],
        artifact_version=artifact_version,
        payload_sha256=digest,
        _groups=groups,
    )


# ===================================================================== 人工审核决定
#
# ## 稳定键：`(record_uid, task_type)`
#
# 旧实现用数据集行号 `source_index` 当身份。行号是**位置**不是身份：实测三张索引表共
# 42 条，其中 3 条指向的记录已经不在当前审核队列里（其中 `MANUAL_CATEGORY_OVERRIDE_BY_INDEX`
# 的唯一一条如此，整张表对当前产物零影响），而旧实现对此没有任何信号。
#
# `record_uid` 由记录内容派生；`task_type` 区分同一记录上两项互相独立的裁决。
#
# ## 资产不接受 `source_index`
#
# 不是"保留但不信任"，是 schema 层面直接拒绝——连同任何其它未登记字段。输出仍需要的
# `source_index` 由 materializer 从**当前** review_queue 取回。这样"表面新增 record_uid、
# 内部仍按 index 匹配"在结构上就不可能。
#
# ## 两层摘要
#
# `decision_fingerprint` 只覆盖裁决本身，`payload_sha256` 覆盖含 note 正文的整份资产。
# 前者变了 = 判断变了；只有后者变了 = 措辞变了但 B1 字节会变。

MANUAL_REVIEW_DECISION_SCHEMA_VERSION = "manual_review_decision_asset_v0.1"

#: 同一条记录上两项**互相独立**的人工裁决。
DECISION_TASK_TYPES = ("quality", "classification")

QUALITY_DECISION_VALUES = ("approved", "rejected", "not_applicable")

#: 与 `characterbench_pipeline.VALID_CATEGORIES ∪ {keep_existing}` 必须相等。
#: 本模块不导入 pipeline（会成环），因此另存一份；两份是否一致由测试显式钉住，
#: 不靠"记得同步"。
CLASSIFICATION_DECISION_VALUES = (
    "keep_existing",
    "daily_life_character",
    "fictional_character",
    "celebrity",
    "non_human_character",
)

_DECISION_VALUES: dict[str, tuple[str, ...]] = {
    "quality": QUALITY_DECISION_VALUES,
    "classification": CLASSIFICATION_DECISION_VALUES,
}

#: entry 允许出现的字段，**多一个都拒绝**。`source_index` 正是靠这条被挡在外面。
_ENTRY_FIELDS = ("record_uid", "task_type", "decision", "note")

#: 决定资产允许出现的**全部**顶层字段。与词表同一条规则：多一个就拒绝，
#: 要加字段先 bump `schema_version`。
DECISION_TOP_LEVEL_FIELDS = (
    "schema_version", "artifact_version", "payload_sha256",
    "reviewer", "review_basis", "entries",
)


def stable_key_digest(record_uid: str, task_type: str) -> str:
    """稳定键的短摘要，供异常与日志引用。

    **这不是对持有资产者的保密手段**——他们本来就有 uid。它的作用是让原始记录标识
    不流进日志、CI 输出与错误上报，同时仍能在同一次 run 内把报错和资产条目对上。
    """
    return hashlib.sha256(f"{record_uid}\x00{task_type}".encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class ManualReviewDecision:
    """一项人工裁决。**没有任何位置型身份字段。**"""

    record_uid: str
    task_type: str
    decision: str
    note: str


@dataclass(frozen=True)
class ManualReviewDecisionAsset:
    schema_version: str
    artifact_version: str
    payload_sha256: str
    reviewer: str
    review_basis: str
    _decisions: Mapping[tuple[str, str], ManualReviewDecision]

    def decision(self, record_uid: str, task_type: str) -> ManualReviewDecision:
        """查不到就抛。**不返回 `None`，也没有默认值。**

        返回 `None` 会让调用方顺手写出 `decision or DEFAULT`——那就是 embedded default
        换个位置重新出现。
        """
        try:
            return self._decisions[(record_uid, task_type)]
        except KeyError:
            raise PrivateAssetError(
                f"决定资产缺少 task_type={task_type!r} 的裁决"
                f"（键摘要 {stable_key_digest(record_uid, task_type)}；uid 原文不记入消息）"
            ) from None

    def has(self, record_uid: str, task_type: str) -> bool:
        return (record_uid, task_type) in self._decisions

    @property
    def entry_count(self) -> int:
        return len(self._decisions)

    @property
    def record_uids(self) -> frozenset[str]:
        return frozenset(uid for uid, _ in self._decisions)

    @property
    def stable_keys(self) -> frozenset[tuple[str, str]]:
        return frozenset(self._decisions)


def decision_fingerprint(asset: ManualReviewDecisionAsset) -> str:
    """按 `(record_uid, task_type, decision)` 排序后求 SHA-256。**不含 note。**

    note 属于措辞，改写它不改变任何裁决；但它会改变 B1 字节，因此由 `payload_sha256`
    负责。两个摘要各盯一件事，合并成一个就再也分不清"改了判断"和"改了措辞"。
    """
    triples = sorted(f"{d.record_uid}\x00{d.task_type}\x00{d.decision}"
                     for d in asset._decisions.values())
    return hashlib.sha256("\n".join(triples).encode("utf-8")).hexdigest()


def manual_review_decision_payload_sha256(raw: Mapping[str, Any]) -> str:
    """摘要**排除 `payload_sha256` 字段本身**，并把 entries 排序后参与计算。

    排序之后资产里 entries 的顺序不再影响身份——它描述的是一组裁决，不是一个序列。
    """
    body = {k: v for k, v in raw.items() if k != "payload_sha256"}
    entries = body.get("entries")
    if isinstance(entries, list):
        body["entries"] = sorted(
            (e for e in entries if isinstance(e, dict)),
            key=lambda e: (str(e.get("record_uid")), str(e.get("task_type"))),
        )
    return hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        .encode("utf-8")).hexdigest()


def _require_text(raw: Mapping[str, Any], field: str, where: str) -> str:
    if field not in raw:
        raise PrivateAssetError(f"{where}缺少必需字段 {field}")
    value = raw[field]
    if not isinstance(value, str) or not value.strip():
        raise PrivateAssetError(
            f"{where}的字段 {field} 必须是非空字符串"
            f"（实际类型 {type(value).__name__}；取值不记入消息）")
    return value


def _duplicate_report(keys: Iterable[tuple[str, str]]) -> str:
    seen: set[tuple[str, str]] = set()
    dups: list[tuple[str, str]] = []
    for key in keys:
        if key in seen:
            dups.append(key)
        else:
            seen.add(key)
    by_task: dict[str, list[str]] = {}
    for uid, task in dups:
        by_task.setdefault(task, []).append(stable_key_digest(uid, task))
    detail = "；".join(f"task_type={task} {len(v)} 组（键摘要 {', '.join(sorted(v))}）"
                      for task, v in sorted(by_task.items()))
    return f"决定资产存在重复的稳定键：共 {len(dups)} 组 —— {detail}"


def load_manual_review_decision_asset(path: Path | str) -> ManualReviewDecisionAsset:
    """加载并校验私有人工审核决定资产。路径**必须**由调用方给出。"""
    raw = _read_json(Path(path), "人工审核决定")
    _reject_unknown_top_level(raw, DECISION_TOP_LEVEL_FIELDS, "决定资产")

    got = raw.get("schema_version")
    if got != MANUAL_REVIEW_DECISION_SCHEMA_VERSION:
        raise PrivateAssetError(
            f"schema_version 不匹配：期望 {MANUAL_REVIEW_DECISION_SCHEMA_VERSION!r}，"
            f"实际 {got!r}。不同版本字段含义可能不同，拒绝按当前版本解释。")

    artifact_version = _require_text(raw, "artifact_version", "决定资产")
    declared = _require_declared_sha256(raw, "决定资产")
    reviewer = _require_text(raw, "reviewer", "决定资产")
    review_basis = _require_text(raw, "review_basis", "决定资产")

    if "entries" not in raw:
        raise PrivateAssetError("决定资产缺少必需字段 entries")
    entries = raw["entries"]
    if not isinstance(entries, list):
        raise PrivateAssetError(f"字段 entries 必须是数组，实际是 {type(entries).__name__}")

    keys: list[tuple[str, str]] = []
    decisions: dict[tuple[str, str], ManualReviewDecision] = {}
    for position, entry in enumerate(entries):
        where = f"entries 第 {position} 条"
        if not isinstance(entry, dict):
            raise PrivateAssetError(f"{where}必须是对象，实际是 {type(entry).__name__}")

        # **未登记字段一律拒绝。** `source_index` 只是其中一种：宽松接受未知字段
        # 会让资产逐渐长出第二套事实来源，而没有任何一步会失败。
        unknown = sorted(set(entry) - set(_ENTRY_FIELDS))
        if unknown:
            raise PrivateAssetError(
                f"{where}出现未登记字段 {unknown}；已登记字段：{list(_ENTRY_FIELDS)}。"
                f"（`source_index` 不是身份字段，输出所需的行号由 materializer 从当前 "
                f"review_queue 取回。）")

        record_uid = _require_text(entry, "record_uid", where)
        task_type = _require_text(entry, "task_type", where)
        note = _require_text(entry, "note", where)

        # **task_type 必须先于 decision 校验。** 取值域是按 task 分的，先认出 task
        # 才能说清"这个裁决对这项 task 不合法"；反过来先查 decision，空串只会得到
        # 一句"必须是非空字符串"，看不出是哪项裁决出了问题。
        if task_type not in DECISION_TASK_TYPES:
            raise PrivateAssetError(
                f"{where}的 task_type={task_type!r} 未登记；已登记：{list(DECISION_TASK_TYPES)}")
        if "decision" not in entry:
            raise PrivateAssetError(f"{where}缺少必需字段 decision")
        decision = entry["decision"]
        allowed = _DECISION_VALUES[task_type]
        if not isinstance(decision, str) or decision not in allowed:
            raise PrivateAssetError(
                f"{where}的 task_type={task_type} 裁决取值不在允许集合内"
                f"（实际类型 {type(decision).__name__}；取值不记入消息）；"
                f"允许：{list(allowed)}")

        key = (record_uid, task_type)
        keys.append(key)
        decisions[key] = ManualReviewDecision(record_uid=record_uid, task_type=task_type,
                                              decision=decision, note=note)

    if len(decisions) != len(keys):
        raise PrivateAssetError(_duplicate_report(keys))

    digest = manual_review_decision_payload_sha256(raw)
    if declared != digest:
        raise PrivateAssetError(
            "payload_sha256 与实际内容不符——资产被改动但摘要未同步更新。"
            "（两个摘要值均不记入消息，请用离线工具比对。）")

    return ManualReviewDecisionAsset(
        schema_version=raw["schema_version"],
        artifact_version=artifact_version,
        payload_sha256=digest,
        reviewer=reviewer,
        review_basis=review_basis,
        _decisions=decisions,
    )
