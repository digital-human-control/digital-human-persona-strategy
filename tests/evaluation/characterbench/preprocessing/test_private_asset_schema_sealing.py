"""两类私有资产与注册表的顶层 schema 封口（`#6A`）。

## 为什么单独一组

`#6A` 对外的说法是「版本化私有资产 + schema/fingerprint fail-fast」。但只校验**已知字段
的取值**、不约束**字段集合本身**，这句话只成立一半：

```python
artifact_version=str(raw.get("artifact_version", ""))   # 缺失 → ""，非字符串 → "123"
declared = raw.get("payload_sha256")
if declared is not None and declared != digest:          # 缺失 → 直接采用现场计算值
```

于是下面这些**本应非法**的资产会被正式 pipeline 接受：删掉 `payload_sha256`、
删掉 `artifact_version`、把 `artifact_version` 写成 `123`、顶层塞一个未经 version bump
的业务字段。

**实测过一次更糟的：真实 `classification_lexicon.json` 从生成起就没有 `payload_sha256`。**
也就是说词表这一侧的「摘要不符即失败」一次都没有真正生效过——它一直走的是
`declared is None` 那条分支。

pipeline **不读** tracked 的 `private_asset_registry.json` 来校验运行时资产身份
（registry 是公开可核对的登记，不是运行时门禁），所以这道防线只能由 loader 自己提供，
不能指望 registry 补上。

## 封口必须递归

`private_asset_registry` 的 entry 顶层确实是严格的七项 + `asset_type`，但两处逃逸口让
「多一个字段就 RED」只在第一层成立：

```json
{"registry_schema_version": "...", "assets": [...], "review_provenance": {...}}
{"source": {"migrated_from": "...", "migration_issue": "#6", "review_provenance": {...}}}
```

两者当前都能通过——正好绕开「不能把 `#6B` 的 `review_provenance` 偷塞进 `#6A` registry」
这条专门设计的门禁。递归封口之后该约束才是真的。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing.private_asset_registry import (
    ASSET_TYPES,
    DEFAULT_REGISTRY_PATH,
    load_private_asset_registry,
)
from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_LEXICON_SCHEMA_VERSION,
    MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
    OVERRIDE_GROUPS,
    PrivateAssetError,
    classification_lexicon_payload_sha256,
    load_classification_lexicon,
    load_manual_review_decision_asset,
    manual_review_decision_payload_sha256,
)

# ------------------------------------------------------------ 合成资产（已封口形态）


def _lexicon_payload(**over) -> dict:
    payload = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "sealing-test-0.1",
        "known_ip_names": ["SYNTHETIC_SEALING_NAME"],
        "known_real_or_historical_names": [],
        "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }
    payload.update(over)
    payload.setdefault("payload_sha256", classification_lexicon_payload_sha256(payload))
    return payload


def _decision_payload(**over) -> dict:
    payload = {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "sealing-test-0.1",
        "reviewer": "SYNTHETIC_REVIEWER",
        "review_basis": "合成测试用审核依据说明。",
        "entries": [
            {"record_uid": "aaaaaaaaaaaa", "task_type": "quality",
             "decision": "approved", "note": "合成裁决说明。"},
            {"record_uid": "aaaaaaaaaaaa", "task_type": "classification",
             "decision": "keep_existing", "note": "合成裁决说明。"},
        ],
    }
    payload.update(over)
    payload.setdefault("payload_sha256", manual_review_decision_payload_sha256(payload))
    return payload


def _write(tmp_path: Path, payload: dict, name: str) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


LOADERS = {
    "classification_lexicon": (_lexicon_payload, load_classification_lexicon),
    "manual_review_decisions": (_decision_payload, load_manual_review_decision_asset),
}
ASSETS = tuple(LOADERS)


def _expect_error(tmp_path: Path, kind: str, payload: dict, name: str) -> str:
    _, loader = LOADERS[kind]
    with pytest.raises(PrivateAssetError) as exc:
        loader(_write(tmp_path, payload, name))
    return str(exc.value)


def _mutate(kind: str, **over) -> dict:
    """先按封口形态造，再破坏——**摘要在破坏之前算好**。

    否则"删掉 artifact_version"这类用例会连带改变摘要，失败原因就分不清是缺字段还是
    摘要不符了。
    """
    builder, _ = LOADERS[kind]
    payload = builder()
    for key, value in over.items():
        if value is _DELETE:
            payload.pop(key, None)
        else:
            payload[key] = value
    return payload


class _Delete:
    def __repr__(self) -> str:                                   # pragma: no cover
        return "<DELETE>"


_DELETE = _Delete()


# ------------------------------------------------------------ 正向：封口形态可加载


@pytest.mark.parametrize("kind", ASSETS)
def test_sealed_payload_loads(tmp_path, kind):
    _, loader = LOADERS[kind]
    asset = loader(_write(tmp_path, LOADERS[kind][0](), f"ok_{kind}.json"))
    assert asset.artifact_version == "sealing-test-0.1"
    assert len(asset.payload_sha256) == 64


@pytest.mark.parametrize("kind", ASSETS)
def test_declared_digest_is_the_one_reported(tmp_path, kind):
    """声明值与计算值一致时才可加载，且对外报告的就是它。"""
    payload = LOADERS[kind][0]()
    asset = LOADERS[kind][1](_write(tmp_path, payload, f"rep_{kind}.json"))
    assert asset.payload_sha256 == payload["payload_sha256"]


# ------------------------------------------------------------ artifact_version


@pytest.mark.parametrize("kind", ASSETS)
def test_missing_artifact_version_fails(tmp_path, kind):
    """缺 `artifact_version` **必须失败**，不得退化成空字符串。

    空字符串会让资产失去版本身份，而所有报告、registry 与 provenance 都以它为准；
    一份「版本是空」的资产在下游看起来和一份正常资产没有区别。
    """
    msg = _expect_error(tmp_path, kind, _mutate(kind, artifact_version=_DELETE), f"av_miss_{kind}.json")
    assert "artifact_version" in msg


@pytest.mark.parametrize("kind", ASSETS)
@pytest.mark.parametrize("bad", [123, None, "", "   ", ["v1"], {"v": 1}])
def test_non_string_or_empty_artifact_version_fails(tmp_path, kind, bad):
    """`123` 不得被 `str()` 悄悄转成 `"123"`——那会让 JSON 里的类型错误静默消失。"""
    payload = _mutate(kind, artifact_version=bad)
    msg = _expect_error(tmp_path, kind, payload, f"av_bad_{kind}_{type(bad).__name__}_{len(str(bad))}.json")
    assert "artifact_version" in msg


# ------------------------------------------------------------ payload_sha256


@pytest.mark.parametrize("kind", ASSETS)
def test_missing_payload_sha256_fails(tmp_path, kind):
    """缺 `payload_sha256` **必须失败**，不得直接采用现场计算值。

    「用现场算的顶上」等于没有摘要：任何被改动过的资产都会自洽，摘要校验永远通过。
    真实词表资产曾经正是这个状态。
    """
    msg = _expect_error(tmp_path, kind, _mutate(kind, payload_sha256=_DELETE), f"sha_miss_{kind}.json")
    assert "payload_sha256" in msg


@pytest.mark.parametrize("kind", ASSETS)
@pytest.mark.parametrize("bad", ["", "NOTAHASH", "0" * 63, "0" * 65, "A" * 64, 12345, None])
def test_malformed_payload_sha256_fails(tmp_path, kind, bad):
    payload = _mutate(kind, payload_sha256=bad)
    msg = _expect_error(tmp_path, kind, payload, f"sha_bad_{kind}_{type(bad).__name__}_{len(str(bad))}.json")
    assert "payload_sha256" in msg


@pytest.mark.parametrize("kind", ASSETS)
def test_mismatched_payload_sha256_still_fails(tmp_path, kind):
    """格式合法但值不符 —— 原有行为保持。"""
    msg = _expect_error(tmp_path, kind, _mutate(kind, payload_sha256="0" * 64), f"sha_mis_{kind}.json")
    assert "payload_sha256" in msg


# ------------------------------------------------------------ 未知顶层字段


@pytest.mark.parametrize("kind", ASSETS)
@pytest.mark.parametrize("field", ["review_provenance", "reviewer_type", "future_business_field"])
def test_unknown_top_level_field_fails(tmp_path, kind, field):
    """顶层多一个字段就 RED。

    未经 version bump 就往资产里加字段，等于让同一个 `schema_version` 描述两种不同的
    资产形态——下游无法据版本判断该期待什么。要加字段，先 bump schema。
    """
    payload = _mutate(kind, **{field: {"x": 1}})
    payload["payload_sha256"] = (classification_lexicon_payload_sha256(payload)
                                 if kind == "classification_lexicon"
                                 else manual_review_decision_payload_sha256(payload))
    msg = _expect_error(tmp_path, kind, payload, f"top_{kind}_{field}.json")
    assert field in msg


@pytest.mark.parametrize("kind", ASSETS)
def test_unknown_top_level_field_is_rejected_before_digest(tmp_path, kind):
    """即使摘要**没有**同步更新，报的也应是未知字段而不是摘要不符。

    先报摘要不符会把人引向"重算一下摘要就好"，而真正的问题是这个字段根本不该存在。
    """
    msg = _expect_error(tmp_path, kind, _mutate(kind, review_provenance={"x": 1}),
                        f"topfirst_{kind}.json")
    assert "review_provenance" in msg


# ------------------------------------------------------------ 注册表递归封口


def _registry_payload() -> dict:
    return json.loads(DEFAULT_REGISTRY_PATH.read_text(encoding="utf-8"))


def _registry_error(tmp_path: Path, payload: dict, name: str) -> str:
    p = tmp_path / name
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PrivateAssetError) as exc:
        load_private_asset_registry(p)
    return str(exc.value)


def test_registry_root_rejects_unknown_fields(tmp_path):
    """**根节点**多一个字段就 RED。

    这正是「不能把 `#6B` 的 `review_provenance` 偷塞进 `#6A` registry」那条门禁的
    第二个逃逸口：entry 顶层封死了，根节点却没有。
    """
    payload = dict(_registry_payload(), review_provenance={"reviewer_type": "llm"})
    assert "review_provenance" in _registry_error(tmp_path, payload, "root.json")


def test_registry_source_rejects_unknown_subfields(tmp_path):
    """**`source` 子字段**多一个也 RED —— 第一个逃逸口。"""
    payload = _registry_payload()
    payload["assets"][0]["source"]["review_provenance"] = {"reviewer_type": "llm"}
    assert "review_provenance" in _registry_error(tmp_path, payload, "src.json")


def test_lexicon_source_has_exactly_two_fields(tmp_path):
    payload = _registry_payload()
    entry = next(a for a in payload["assets"] if a["asset_type"] == "classification_lexicon")
    assert tuple(sorted(entry["source"])) == ("migrated_from", "migration_issue")
    entry["source"]["source_review_queue_size"] = 57
    assert "source_review_queue_size" in _registry_error(tmp_path, payload, "lexsrc.json")


def test_decision_source_has_exactly_three_fields():
    payload = _registry_payload()
    entry = next(a for a in payload["assets"] if a["asset_type"] == "manual_review_decisions")
    assert tuple(sorted(entry["source"])) == (
        "migrated_from", "migration_issue", "source_review_queue_size")


@pytest.mark.parametrize("bad", [0, -1, "57", 57.0, None, True])
def test_source_review_queue_size_must_be_a_positive_integer(tmp_path, bad):
    payload = _registry_payload()
    entry = next(a for a in payload["assets"] if a["asset_type"] == "manual_review_decisions")
    entry["source"]["source_review_queue_size"] = bad
    assert "source_review_queue_size" in _registry_error(
        tmp_path, payload, f"sz_{type(bad).__name__}_{bad}.json")


def test_source_review_queue_size_must_agree_with_record_count(tmp_path):
    """两处描述同一个事实，必须由校验器绑定，不能只靠一条测试。

    此前这条一致性只写在测试里；测试只覆盖仓库里那一份注册表，换一份就没人检查了。
    """
    payload = _registry_payload()
    entry = next(a for a in payload["assets"] if a["asset_type"] == "manual_review_decisions")
    entry["source"]["source_review_queue_size"] = 56
    msg = _registry_error(tmp_path, payload, "disagree.json")
    assert "source_review_queue_size" in msg and "review_queue_records" in msg


def test_missing_source_review_queue_size_fails(tmp_path):
    payload = _registry_payload()
    entry = next(a for a in payload["assets"] if a["asset_type"] == "manual_review_decisions")
    del entry["source"]["source_review_queue_size"]
    assert "source_review_queue_size" in _registry_error(tmp_path, payload, "nosz.json")


def test_registry_still_loads_unchanged():
    """正向回归：封口之后仓库里那份注册表仍然合法。

    对齐的是 `ASSET_TYPES` 而不是一份手抄的集合——loader 自己就要求两者相等
    （缺任何一类都会抛），手抄一份只会在下次新增资产时无故转红。
    """
    registry = load_private_asset_registry()
    assert set(registry) == set(ASSET_TYPES)
