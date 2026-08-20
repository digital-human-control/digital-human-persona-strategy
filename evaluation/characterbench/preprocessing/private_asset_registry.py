"""私有资产注册元数据（`#6A`）。

## 登记的是资产身份，不是资产内容

两类私有资产本身在 gitignored 的 `data/` 里，不进版本库。但「仓库里存在两份不可分发的
私有资产、各自是什么版本、谁能消费」这件事必须是**公开可核对**的——否则资产就成了只有
本机知道的隐性依赖，换一台机器跑出不同结果时没有任何东西能指出原因。

因此本注册表是 tracked 的，且**只允许出现非敏感元数据**：

```text
asset_type · schema_version · artifact_version · artifact_sha256
record_count · source · privacy_level · allowed_consumers
```

`asset_type` 是结构字段（用来区分两条登记），其余七项是 `#6` 正文要求的七项登记。
**不多不少**——多出来的字段会变成第二处版本口径，而 `#6B` 才负责 manifest 与
version/provenance 重构。

## 两份分开登记，不合成 bundle

它们的隐私性质、消费入口、失效条件都不同：词表在 baseline 阶段被消费，决定资产
**只在 reviewed 阶段**被消费。合成一份会让「baseline 不需要决定资产」这条边界消失。

## `record_count` 必须消歧

单写一个数字会产生「107 到底是什么」「114 是角色数还是 task 数」这类问题，而这两种读法
对应完全不同的验收。因此按资产类型固定子字段：

| 资产 | 子字段 |
| --- | --- |
| `classification_lexicon` | `membership_occurrences` / `unique_names` |
| `manual_review_decisions` | `review_queue_records` / `decision_entries` |
| `auto_mapped_audit` | `audit_records` / `audited_candidates` |

`auto_mapped_audit` 的两个子字段当前**取值相同**（各 34）。正因为相同才必须分开登记：
同一个数字在两种口径下碰巧相等时，只写一个数会让「每条候选恰好一条审计记录」这条
不变量退化成不可核对。

## `source` 与 `allowed_consumers` 都写身份，不写路径

写本机路径会把私有资产的存放位置固化进公开仓库，且换机即失效。`allowed_consumers`
写**代码入口**，因此「决定资产不得被 baseline 路径消费」这条边界是可断言的。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from evaluation.characterbench.preprocessing.private_assets import PrivateAssetError

REGISTRY_SCHEMA_VERSION = "private_asset_registry_v0.1"

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().parent / "private_asset_registry.json"

#: 七项登记 + `asset_type` 结构字段。**多一个字段就 RED**——注册表不是杂物抽屉，
#: 新增口径应当先在 `#6B` 里定好归属。
REGISTRY_FIELDS = (
    "asset_type",
    "schema_version",
    "artifact_version",
    "artifact_sha256",
    "record_count",
    "source",
    "privacy_level",
    "allowed_consumers",
)

ASSET_TYPES = ("classification_lexicon", "manual_review_decisions", "auto_mapped_audit")

#: 每类资产的 `record_count` 子字段。固定下来才能消除"这个数字指什么"的歧义。
RECORD_COUNT_FIELDS: dict[str, tuple[str, ...]] = {
    "classification_lexicon": ("membership_occurrences", "unique_names"),
    "manual_review_decisions": ("review_queue_records", "decision_entries"),
    "auto_mapped_audit": ("audit_records", "audited_candidates"),
}

#: 注册表**根节点**允许出现的全部字段。
#:
#: 封口必须递归：entry 顶层严格、根节点宽松，等于留了第二个入口——
#: `{"registry_schema_version": …, "assets": […], "review_provenance": {…}}` 会照样通过，
#: 正好绕开「不能把 `#6B` 的 provenance 偷塞进 `#6A` registry」这条门禁。
REGISTRY_ROOT_FIELDS = ("registry_schema_version", "assets")

PRIVACY_LEVELS = ("private_dataset_identifiers", "private_review_content")

#: 允许出现的消费入口。**`manual_review_decisions` 不得出现 baseline 入口**——
#: 基线阶段在任何人工决定被读取之前就已完成写盘，把它列进来等于承认一条不存在的依赖。
CONSUMER_VOCABULARY = (
    "characterbench_pipeline baseline classification",
    "characterbench_pipeline reviewed/apply-decisions stage",
    "verify_release_csv release audit gate",
)

_BASELINE_CONSUMER = "characterbench_pipeline baseline classification"

#: 每类资产的 `source` 允许出现的**全部**子字段。同样是精确集合，不是"至少包含"。
SOURCE_FIELDS: dict[str, tuple[str, ...]] = {
    "classification_lexicon": ("migrated_from", "migration_issue"),
    "manual_review_decisions": ("migrated_from", "migration_issue", "source_review_queue_size"),
    "auto_mapped_audit": ("migrated_from", "migration_issue"),
}


def _reject_pathlike(value: str, where: str) -> None:
    """`source` 里不许出现路径。

    路径既会把私有资产的存放位置固化进公开仓库，也会在换机后立刻失效——登记的应当是
    **来源身份**（从哪段旧实现迁来、由哪个 Issue 承载），不是本机文件在哪。
    """
    if any(token in value for token in ("/", "\\", ".json", "~", "://")) or \
            (len(value) > 1 and value[1] == ":"):
        raise PrivateAssetError(f"{where} 疑似包含文件路径；source 只登记来源身份，不登记路径")


def _validate_entry(entry: Mapping[str, Any], position: int) -> str:
    where = f"assets 第 {position} 条"
    if not isinstance(entry, dict):
        raise PrivateAssetError(f"{where}必须是对象，实际是 {type(entry).__name__}")

    missing = [f for f in REGISTRY_FIELDS if f not in entry]
    if missing:
        raise PrivateAssetError(f"{where}缺少必需字段 {missing}")
    extra = sorted(set(entry) - set(REGISTRY_FIELDS))
    if extra:
        raise PrivateAssetError(
            f"{where}出现未登记字段 {extra}；本注册表固定为七项登记 + asset_type，"
            f"新增口径请先在 #6B 里定好归属")

    asset_type = entry["asset_type"]
    if asset_type not in ASSET_TYPES:
        raise PrivateAssetError(f"{where}的 asset_type={asset_type!r} 未登记；已登记：{list(ASSET_TYPES)}")

    for field in ("schema_version", "artifact_version"):
        if not isinstance(entry[field], str) or not entry[field].strip():
            raise PrivateAssetError(f"{where}的 {field} 必须是非空字符串")

    sha = entry["artifact_sha256"]
    if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise PrivateAssetError(f"{where}的 artifact_sha256 必须是 64 位小写十六进制")

    counts = entry["record_count"]
    if not isinstance(counts, dict):
        raise PrivateAssetError(f"{where}的 record_count 必须是对象——单个数字有歧义")
    expected = RECORD_COUNT_FIELDS[asset_type]
    if tuple(sorted(counts)) != tuple(sorted(expected)):
        raise PrivateAssetError(
            f"{where}的 record_count 子字段应为 {list(expected)}，实际 {sorted(counts)}")
    for key, value in counts.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PrivateAssetError(f"{where}的 record_count.{key} 必须是非负整数")

    source = entry["source"]
    if not isinstance(source, dict):
        raise PrivateAssetError(f"{where}的 source 必须是对象")
    expected_source = SOURCE_FIELDS[asset_type]
    if tuple(sorted(source)) != tuple(sorted(expected_source)):
        missing = sorted(set(expected_source) - set(source))
        extra = sorted(set(source) - set(expected_source))
        raise PrivateAssetError(
            f"{where}的 source 子字段应精确为 {list(expected_source)}；"
            f"缺少 {missing}，多出 {extra}。source 与 entry 顶层同一条规则：多一个就拒绝。")
    for key, value in source.items():
        if isinstance(value, str):
            _reject_pathlike(value, f"{where}的 source.{key}")

    if asset_type == "manual_review_decisions":
        size = source["source_review_queue_size"]
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise PrivateAssetError(
                f"{where}的 source.source_review_queue_size 必须是正整数"
                f"（实际类型 {type(size).__name__}）")
        # 两处描述同一个事实，必须由校验器绑定。此前这条一致性只写在测试里，
        # 而测试只覆盖仓库里那一份注册表——换一份就没人检查了。
        if size != counts["review_queue_records"]:
            raise PrivateAssetError(
                f"{where}的 source.source_review_queue_size={size} 与 "
                f"record_count.review_queue_records={counts['review_queue_records']} 不一致")

    if entry["privacy_level"] not in PRIVACY_LEVELS:
        raise PrivateAssetError(
            f"{where}的 privacy_level 未登记；已登记：{list(PRIVACY_LEVELS)}")

    consumers = entry["allowed_consumers"]
    if not isinstance(consumers, list) or not consumers:
        raise PrivateAssetError(f"{where}的 allowed_consumers 必须是非空数组")
    unknown = sorted(set(consumers) - set(CONSUMER_VOCABULARY))
    if unknown:
        raise PrivateAssetError(f"{where}的 allowed_consumers 出现未登记入口 {unknown}")
    if asset_type == "manual_review_decisions" and _BASELINE_CONSUMER in consumers:
        raise PrivateAssetError(
            "manual_review_decisions 不得把 baseline 列为允许消费入口："
            "基线产物在任何人工决定被读取之前就已写盘")

    return asset_type


def load_private_asset_registry(path: Path | str = DEFAULT_REGISTRY_PATH) -> dict[str, dict[str, Any]]:
    """加载并校验注册表，返回 `{asset_type: entry}`。"""
    p = Path(path)
    if not p.is_file():
        raise PrivateAssetError(f"私有资产注册表缺失：{p.name}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise PrivateAssetError(f"注册表 {p.name} 不是合法 JSON：{type(exc).__name__}") from None
    if not isinstance(raw, dict):
        raise PrivateAssetError(f"注册表 {p.name} 顶层必须是对象")

    extra_root = sorted(set(raw) - set(REGISTRY_ROOT_FIELDS))
    if extra_root:
        raise PrivateAssetError(
            f"注册表根节点出现未登记字段 {extra_root}；已登记：{list(REGISTRY_ROOT_FIELDS)}。"
            f"七项登记不长成杂物抽屉这条约束必须递归成立，不能只在 entry 顶层成立。")

    got = raw.get("registry_schema_version")
    if got != REGISTRY_SCHEMA_VERSION:
        raise PrivateAssetError(
            f"registry_schema_version 不匹配：期望 {REGISTRY_SCHEMA_VERSION!r}，实际 {got!r}")

    assets = raw.get("assets")
    if not isinstance(assets, list):
        raise PrivateAssetError("注册表缺少数组字段 assets")

    out: dict[str, dict[str, Any]] = {}
    for position, entry in enumerate(assets):
        asset_type = _validate_entry(entry, position)
        if asset_type in out:
            raise PrivateAssetError(f"asset_type={asset_type} 重复登记")
        out[asset_type] = dict(entry)

    missing = sorted(set(ASSET_TYPES) - set(out))
    if missing:
        raise PrivateAssetError(f"注册表缺少资产登记：{missing}")
    return out
