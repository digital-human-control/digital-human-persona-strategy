"""私有资产七项登记（`#6A`）。

注册表是 tracked 的，两份私有资产本身不是。它要回答的是：**仓库依赖两份不可分发的
资产，各自什么版本、什么摘要、多少条、谁能消费。** 不回答资产里有什么。

本文件分两层：

- **结构层**（无需真实资产，CI 常绿）—— 字段集合、`record_count` 消歧、
  `source` 不含路径、消费入口边界、以及"决定资产不得被 baseline 消费"。
- **release gate**（真实资产存在时才跑）—— 注册的 SHA 与计数必须与真实资产逐位相符。
  CI 上真实资产不存在，这一层 **skip 并带原因**，不用 `--ignore` 从命令里抹掉。

## 冻结的验证证据放在测试里，不放进注册表

group counts 与 `membership_fingerprint` 是本轮实测出的核对依据，但它们**不进注册表**：
注册表固定为七项登记，多一个字段就会长出第二处版本口径。更重要的是，**逐名哈希一律
不登记**——真实词表只有 107 个名字，无盐单名哈希可被字典轻易反查。
`artifact_sha256` 覆盖整份资产，已经足够。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing.private_asset_registry import (
    ASSET_TYPES,
    CONSUMER_VOCABULARY,
    DEFAULT_REGISTRY_PATH,
    PRIVACY_LEVELS,
    RECORD_COUNT_FIELDS,
    REGISTRY_FIELDS,
    REGISTRY_SCHEMA_VERSION,
    load_private_asset_registry,
)
from evaluation.characterbench.preprocessing.private_assets import (
    LEXICON_GROUPS,
    PrivateAssetError,
    load_classification_lexicon,
    load_manual_review_decision_asset,
    membership_fingerprint,
)

_PRIVATE = Path(__file__).resolve().parents[4] / "data" / "characterbench" / "private"
_LEXICON_PATH = _PRIVATE / "classification_lexicon.json"
_DECISIONS_PATH = _PRIVATE / "manual_review_decisions_asset.json"
_AUDIT_PATH = _PRIVATE / "auto_mapped_audit.json"

#: 三份发布 manifest 通过 `reused_audit_artifact_sha256` 指向审计产物。
#: `#69` A1 把产物移出版本控制后，**这条指向必须仍然可核对**——否则删除动作会把
#: 三份已冻结的发布 manifest 变成指向不存在对象的悬空引用。
_AUDITS_DIR = Path(__file__).resolve().parents[4] / "evaluation" / "characterbench" / "audits"

#: 实测冻结值。**只作为核对依据存在于测试里**，不进注册表。
FROZEN_GROUP_COUNTS = {
    "known_non_human_names": 14,
    "known_real_or_historical_names": 37,
    "known_ip_names": 60,
    "ai_or_artificial_entity": 4,
    "animal_or_hybrid": 3,
    "object_or_celestial_entity": 1,
}
FROZEN_MEMBERSHIP_FINGERPRINT = (
    "74e481c3ff40d5fdcd3355d7f0b28e5205012a329bf8409df7b05c64b6d40973")


#: 每份资产由哪个 Issue 迁出。**逐项钉住**，不放宽成「像个 Issue 号就行」——
#: 迁出动作的归属正是 `source` 要回答的问题。
_MIGRATION_ISSUE = {
    "classification_lexicon": "#6",
    "manual_review_decisions": "#6",
    "auto_mapped_audit": "#69",
}


@pytest.fixture(scope="module")
def registry():
    return load_private_asset_registry()


# ------------------------------------------------------------ 结构层


def test_all_assets_are_registered_separately(registry):
    """每份**分开**登记，不合成 bundle。

    它们的隐私性质、消费入口与失效条件都不同；合成一份会让「baseline 不需要决定资产」
    这条边界消失。`#69` 迁入的审计产物同理：它只被 release 校验消费。
    """
    assert set(registry) == set(ASSET_TYPES)
    assert len(registry) == 3


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_exactly_the_seven_registrations_plus_asset_type(registry, asset_type):
    """**不多不少。** 多出的字段会变成第二处版本口径，而那是 `#6B` 的职责。"""
    assert tuple(sorted(registry[asset_type])) == tuple(sorted(REGISTRY_FIELDS))
    assert len(REGISTRY_FIELDS) == 8


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_record_count_is_disambiguated(registry, asset_type):
    """`record_count` 必须是带名子字段。

    单写一个 `107` 或 `114`，读的人无法判断它指的是去重名数、membership 次数、
    角色数还是 task 数——而这四种读法对应完全不同的验收。
    """
    counts = registry[asset_type]["record_count"]
    assert tuple(sorted(counts)) == tuple(sorted(RECORD_COUNT_FIELDS[asset_type]))
    assert all(isinstance(v, int) and v >= 0 for v in counts.values())


def test_registered_counts_match_the_frozen_measurements(registry):
    lexicon = registry["classification_lexicon"]["record_count"]
    assert lexicon == {"membership_occurrences": 119, "unique_names": 107}
    decisions = registry["manual_review_decisions"]["record_count"]
    assert decisions == {"review_queue_records": 57, "decision_entries": 114}
    assert decisions["decision_entries"] == decisions["review_queue_records"] * 2, \
        "每条队列记录两项 task；不成倍数说明范围不再精确对应"


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_source_records_identity_not_a_filesystem_path(registry, asset_type):
    source = registry[asset_type]["source"]
    assert source["migration_issue"] == _MIGRATION_ISSUE[asset_type]
    assert source["migrated_from"]
    for key, value in source.items():
        if isinstance(value, str):
            assert "/" not in value and "\\" not in value, f"source.{key} 含路径分隔符"
            assert ".json" not in value, f"source.{key} 含文件名"


def test_decision_source_records_the_review_queue_size(registry):
    """决定资产的来源要带队列规模——它是"范围精确对应"的公开可核对依据。"""
    source = registry["manual_review_decisions"]["source"]
    assert source["source_review_queue_size"] == 57
    assert source["source_review_queue_size"] == \
        registry["manual_review_decisions"]["record_count"]["review_queue_records"]


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_allowed_consumers_are_code_entry_points(registry, asset_type):
    consumers = registry[asset_type]["allowed_consumers"]
    assert consumers
    assert set(consumers) <= set(CONSUMER_VOCABULARY)
    for c in consumers:
        assert "/" not in c.replace("reviewed/apply-decisions", ""), f"{c} 疑似路径"


def test_decision_asset_may_not_be_consumed_by_the_baseline_path(registry):
    """**这条是本组最关键的边界。**

    实测：`all_processed_records.json` 在任何人工决定被读取之前就已写盘。把 baseline
    列为决定资产的消费入口，等于在公开元数据里承认一条并不存在的依赖，并让
    "只跑基线不需要私有决定资产"这条结论失去依据。
    """
    consumers = registry["manual_review_decisions"]["allowed_consumers"]
    assert "characterbench_pipeline baseline classification" not in consumers
    assert consumers == ["characterbench_pipeline reviewed/apply-decisions stage"]


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_privacy_level_is_registered(registry, asset_type):
    assert registry[asset_type]["privacy_level"] in PRIVACY_LEVELS


def test_the_two_assets_have_different_privacy_levels(registry):
    """词表是数据集标识，决定资产含人工审核自由文本，性质不同，等级不该相同。"""
    assert registry["classification_lexicon"]["privacy_level"] == "private_dataset_identifiers"
    assert registry["manual_review_decisions"]["privacy_level"] == "private_review_content"


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_registry_schema_versions_match_the_loaders(registry, asset_type):
    """注册的 schema_version 必须与 loader 实际接受的版本一致。

    两处各写各的会让注册表逐渐变成一份"曾经是这样"的文档。
    """
    from evaluation.characterbench.mapping import verify_release_csv as vrc
    from evaluation.characterbench.preprocessing import private_assets as pa
    expected = {"classification_lexicon": pa.CLASSIFICATION_LEXICON_SCHEMA_VERSION,
                "manual_review_decisions": pa.MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
                "auto_mapped_audit": vrc.AUTO_MAPPED_AUDIT_SCHEMA_VERSION}
    assert registry[asset_type]["schema_version"] == expected[asset_type]


def test_registry_contains_no_non_ascii_text():
    """**纵深防御，不是隐私证明。**

    真实资产里的每个标识都是中文，而注册表按设计只登记英文元数据。ASCII 约束让
    "顺手把一条角色名或审核理由粘进注册表"这种事在提交前就失败。它挡不住 ASCII
    形态的标识，因此下面的 release gate 还会与真实资产做一次交叉核对。
    """
    text = DEFAULT_REGISTRY_PATH.read_text(encoding="utf-8")
    bad = sorted({c for c in text if ord(c) > 127})
    assert not bad, f"注册表出现非 ASCII 字符（可能是资产正文被粘了进来）：{bad}"


# ------------------------------------------------------------ 校验器 fail-fast


def _write(tmp_path: Path, payload: dict) -> Path:
    p = tmp_path / "reg.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _base_payload() -> dict:
    return json.loads(DEFAULT_REGISTRY_PATH.read_text(encoding="utf-8"))


def test_extra_field_is_rejected(tmp_path):
    payload = _base_payload()
    payload["assets"][0]["review_provenance"] = {"reviewer_type": "llm"}
    with pytest.raises(PrivateAssetError, match="review_provenance"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_bare_integer_record_count_is_rejected(tmp_path):
    payload = _base_payload()
    payload["assets"][0]["record_count"] = 107
    with pytest.raises(PrivateAssetError, match="record_count"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_wrong_record_count_subfields_are_rejected(tmp_path):
    payload = _base_payload()
    payload["assets"][0]["record_count"] = {"entries": 119, "unique_names": 107}
    with pytest.raises(PrivateAssetError, match="record_count"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_pathlike_source_is_rejected(tmp_path):
    payload = _base_payload()
    payload["assets"][0]["source"]["migrated_from"] = "data/characterbench/private/lex.json"
    with pytest.raises(PrivateAssetError, match="source"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_baseline_consumer_on_the_decision_asset_is_rejected(tmp_path):
    payload = _base_payload()
    entry = next(a for a in payload["assets"] if a["asset_type"] == "manual_review_decisions")
    entry["allowed_consumers"].append("characterbench_pipeline baseline classification")
    with pytest.raises(PrivateAssetError, match="baseline"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_duplicate_asset_type_is_rejected(tmp_path):
    payload = _base_payload()
    payload["assets"].append(dict(payload["assets"][0]))
    with pytest.raises(PrivateAssetError, match="重复登记"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_missing_asset_registration_is_rejected(tmp_path):
    payload = _base_payload()
    payload["assets"] = payload["assets"][:1]
    with pytest.raises(PrivateAssetError, match="manual_review_decisions"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_malformed_sha256_is_rejected(tmp_path):
    payload = _base_payload()
    payload["assets"][0]["artifact_sha256"] = "NOTAHASH"
    with pytest.raises(PrivateAssetError, match="artifact_sha256"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_registry_schema_version_is_checked(tmp_path):
    payload = _base_payload()
    payload["registry_schema_version"] = "private_asset_registry_v9.9"
    with pytest.raises(PrivateAssetError, match="registry_schema_version"):
        load_private_asset_registry(_write(tmp_path, payload))


def test_registry_schema_version_constant_matches_the_file():
    assert _base_payload()["registry_schema_version"] == REGISTRY_SCHEMA_VERSION


# ------------------------------------------------------------ release gate


_needs_real_assets = pytest.mark.skipif(
    not (_LEXICON_PATH.is_file() and _DECISIONS_PATH.is_file()),
    reason="真实私有资产不在 gitignored data/ 中（CI 预期如此）；"
           "注册值与真实资产的一致性属于 release gate，只在受控环境验证",
)


@_needs_real_assets
def test_registered_lexicon_facts_match_the_real_asset(registry):
    lexicon = load_classification_lexicon(_LEXICON_PATH)
    entry = registry["classification_lexicon"]
    assert entry["artifact_sha256"] == lexicon.payload_sha256
    assert entry["artifact_version"] == lexicon.artifact_version
    assert entry["schema_version"] == lexicon.schema_version
    assert entry["record_count"]["membership_occurrences"] == lexicon.membership_occurrences
    assert entry["record_count"]["unique_names"] == lexicon.unique_name_count
    assert {g: len(lexicon.group(g)) for g in LEXICON_GROUPS} == FROZEN_GROUP_COUNTS
    assert membership_fingerprint(lexicon) == FROZEN_MEMBERSHIP_FINGERPRINT


@_needs_real_assets
def test_registered_decision_facts_match_the_real_asset(registry):
    asset = load_manual_review_decision_asset(_DECISIONS_PATH)
    entry = registry["manual_review_decisions"]
    assert entry["artifact_sha256"] == asset.payload_sha256
    assert entry["artifact_version"] == asset.artifact_version
    assert entry["schema_version"] == asset.schema_version
    assert entry["record_count"]["decision_entries"] == asset.entry_count
    assert entry["record_count"]["review_queue_records"] == len(asset.record_uids)


@_needs_real_assets
def test_no_registry_string_appears_inside_the_private_assets():
    """交叉核对：注册表里的任何字符串都不得是资产里的成员或裁决理由。

    ASCII 约束挡不住 ASCII 形态的标识，这一层才是真正的核对。
    """
    lexicon = load_classification_lexicon(_LEXICON_PATH)
    members = {m for g in LEXICON_GROUPS for m in lexicon.group(g)}
    asset = load_manual_review_decision_asset(_DECISIONS_PATH)

    strings: list[str] = []

    def walk(node):
        if isinstance(node, str):
            strings.append(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                strings.append(k)
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(_base_payload())
    assert not (set(strings) & members), "注册表出现了词表成员"
    notes = {d.note for d in asset._decisions.values()}
    assert not (set(strings) & notes), "注册表出现了审核理由正文"


# --------------------------------------------------- #69 迁入的审计产物


def _release_manifests() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(_AUDITS_DIR.glob("layer1_v4_*/manifest.json"))]


def test_auto_mapped_audit_is_registered(registry):
    """`#69` A1 把审计产物移出版本控制，身份必须留在注册表里。

    否则「仓库依赖一份不可分发的审计资产」就退回成只有本机知道的隐性依赖——正是本
    注册表存在的理由。
    """
    assert "auto_mapped_audit" in registry


def test_auto_mapped_audit_registration_still_binds_the_release_manifests(registry):
    """删除动作不得把三份已冻结的发布 manifest 变成悬空引用。

    这一条不需要真实资产即可执行：manifest 与注册表都是 tracked 的，CI 上照跑。
    """
    entry = registry["auto_mapped_audit"]
    referencing = [m for m in _release_manifests() if "reused_audit_artifact_sha256" in m]
    assert referencing, "没有任何发布 manifest 引用审计产物，本条断言会变成空断言"
    for manifest in referencing:
        assert manifest["reused_audit_artifact_sha256"] == entry["artifact_sha256"]
        assert manifest["auto_mapped_audit_pool_size"] == \
            entry["record_count"]["audited_candidates"]
        assert manifest["audit_record_count"] == entry["record_count"]["audit_records"]


_needs_real_audit = pytest.mark.skipif(
    not _AUDIT_PATH.is_file(),
    reason="真实审计资产不在 gitignored data/ 中（CI 预期如此）；"
           "注册值与真实资产的一致性属于 release gate，只在受控环境验证",
)


@_needs_real_audit
def test_registered_audit_facts_match_the_real_asset(registry):
    """口径必须写明：这里的 `artifact_sha256` 是**整份文件的原始字节**摘要。

    另外两份资产登记的是 `payload_sha256`（规范化后的载荷摘要）。两种口径不可互换，
    而三份发布 manifest 断言的正是原始字节摘要，所以本资产沿用原始字节口径。
    """
    import hashlib

    entry = registry["auto_mapped_audit"]
    raw = _AUDIT_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == entry["artifact_sha256"]

    records = json.loads(raw.decode("utf-8"))
    assert len(records) == entry["record_count"]["audit_records"]
    assert len({r["mapping_candidate_id"] for r in records}) == \
        entry["record_count"]["audited_candidates"]
