"""私有分类词表资产（`#6A`）。

## 为什么要外置

`legacy_rules.py` 里内嵌着 **119 处 dataset-specific classification lexicon membership**：
三个 `KNOWN_*` 集合共 111 处，加上 `classify_character()` 内 8 处 non-human subtype
override（`:338 / :340 / :342`）。107 个去重名与 CharacterBench 数据集交集 **100%**，
占 240 个角色的 46%——它公开的不只是「这些角色存在」，而是「这些角色在本数据集里」。

## 本文件只用合成词表

**不读真实私有资产。** 真实资产位于 gitignored 区域，CI 上不存在；
本文件验证的是**结构与算法性质**，真实等价性由 release gate 的三个 SHA 锚负责
（A `08044c9c…` / B1 `8f916433…` / B2 `c9ee5cfd…`），两层分工不同，互不替代。

## 两个必须分开验收的量

```text
membership_occurrences  = 119   （111 主分类 + 8 子类 override）
unique_names（四组联合） = 107   （override 的 8 个全部已在 KNOWN_* 中，独有 0）
```

**`unique_names` 对 override 的变化完全不敏感。** 把 8 个 override 整组删掉、或把一个
名字从 `ai_or_artificial_entity` 挪到 `animal_or_hybrid`，107 纹丝不动，而 `sub_category`
已经变了。因此必须同时钉 `membership_fingerprint`——按 `(group_name, member)` 对排序后
求 SHA，**不是对并集求 SHA**。

## 资产负责 membership，代码负责 priority

分支优先级（`character_type` → NON_HUMAN → REAL_OR_HISTORICAL → IP；
子类 AI → animal → celestial）保持冻结在 `classify_character()` 的 `if/elif` 里，
**不迁进资产**。把优先级也数据化属于规则引擎重构，不是资产搬家。

同理 `regex OR name_membership` 的**或**关系必须保持——外置最容易无意把它改成 `AND`
或只剩 membership，而这三种在真实 250 条上可能给出相同结果，靠 SHA 锚发现不了。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_LEXICON_SCHEMA_VERSION,
    LEXICON_GROUPS,
    PrivateAssetError,
    classification_lexicon_payload_sha256,
    load_classification_lexicon,
    membership_fingerprint,
)

# 合成名，**不是**任何真实数据集标识。
SYN_OVERLAP = "SYNTHETIC_OVERLAP_NAME"          # 同时属于三个主分类组
SYN_SUBTYPE = "SYNTHETIC_SUBTYPE_OVERLAP"       # 同时属于三个子类 override 组
SYN_IP = "SYNTHETIC_IP_ONLY"
SYN_REAL = "SYNTHETIC_REAL_ONLY"
SYN_NONHUMAN = "SYNTHETIC_NONHUMAN_ONLY"
SYN_ANIMAL = "SYNTHETIC_ANIMAL_ONLY"
SYN_CELESTIAL = "SYNTHETIC_CELESTIAL_ONLY"

#: 不命中 `classify_character()` 里任何既有正则的中性 profile。
#: 必须避开 AI/人工智能/机器人/人造人/电子/bot、猫/狗/狼/动物/妖、星球/行星/卫星，
#: 以及 MEDIA_RE 与非人类身份标记。
NEUTRAL_PROFILE = "这是一段中性的合成描述文本，用于测试，不含任何分类线索。"


def _asset(**overrides) -> dict:
    base = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "test-0.1",
        "known_ip_names": [SYN_IP, SYN_OVERLAP],
        "known_real_or_historical_names": [SYN_REAL, SYN_OVERLAP],
        # SYN_ANIMAL / SYN_CELESTIAL 也必须在这里：**override 组是子分类器，不是入口。**
        # 名字要先通过外层非人类闸门（known_non_human_names 或非人类正则）才会走到
        # AI / animal / celestial 那三个分支——真实词表里 8 个 override 成员同样全部
        # 已在 KNOWN_* 中，不存在"只在 override 里"的成员。
        "known_non_human_names": [SYN_NONHUMAN, SYN_OVERLAP, SYN_SUBTYPE,
                                  SYN_ANIMAL, SYN_CELESTIAL],
        "non_human_subcategory_overrides": {
            "ai_or_artificial_entity": [SYN_SUBTYPE],
            "animal_or_hybrid": [SYN_ANIMAL, SYN_SUBTYPE],
            "object_or_celestial_entity": [SYN_CELESTIAL, SYN_SUBTYPE],
        },
    }
    base.update(overrides)
    return base


def _seal(payload: dict, digest) -> dict:
    """写盘前补上 `payload_sha256`。

    **在写盘这一层封装，不在构造那一层**：很多用例先造一份合法资产、再故意破坏它，
    若在构造时算摘要，破坏动作会连带让摘要失配，失败原因就从"字段非法"变成
    "摘要不符"，测的东西被悄悄换掉了。显式设过 `payload_sha256` 的用例保持原值。
    """
    payload = dict(payload)
    payload.setdefault("payload_sha256", digest(payload))
    return payload


def write_asset(tmp_path: Path, payload: dict | None = None, name: str = "lexicon.json") -> Path:
    p = tmp_path / name
    sealed = _seal(payload if payload is not None else _asset(),
                   classification_lexicon_payload_sha256)
    p.write_text(json.dumps(sealed, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# ------------------------------------------------------------ 1 · loader 存在且路径可注入


def test_loader_accepts_an_injected_path(tmp_path):
    """**路径必须可注入。**

    真实词表位于 gitignored 区域，CI 上不存在。loader 若硬编码 `data/...`，
    CI 连合成测试都跑不了，只能退化成 skip——那样这一整层就没有牙齿了。
    生产调用可以有 canonical 默认路径，但 loader 本身必须接受路径参数。
    """
    lex = load_classification_lexicon(write_asset(tmp_path))
    assert lex.schema_version == CLASSIFICATION_LEXICON_SCHEMA_VERSION


def test_all_four_groups_are_independent_fields(tmp_path):
    """四组必须是**独立字段**，不是 `entries + category` 再运行时重排。

    合并成一张表会让「哪个名字属于哪个集合」依赖运行时的分组逻辑，
    而那正是决定分类结果的东西。
    """
    lex = load_classification_lexicon(write_asset(tmp_path))
    assert set(LEXICON_GROUPS) == {
        "known_ip_names", "known_real_or_historical_names", "known_non_human_names",
        "ai_or_artificial_entity", "animal_or_hybrid", "object_or_celestial_entity",
    }
    assert SYN_IP in lex.group("known_ip_names")
    assert SYN_ANIMAL in lex.group("animal_or_hybrid")
    assert SYN_ANIMAL not in lex.group("ai_or_artificial_entity")


def test_membership_and_unique_are_separate_quantities(tmp_path):
    """**两个量必须分开。** 只看 unique 会漏掉真实的行为变化。"""
    lex = load_classification_lexicon(write_asset(tmp_path))
    assert lex.membership_occurrences == 2 + 2 + 5 + 1 + 2 + 2
    assert lex.unique_name_count == len({
        SYN_IP, SYN_REAL, SYN_NONHUMAN, SYN_OVERLAP, SYN_SUBTYPE, SYN_ANIMAL, SYN_CELESTIAL})


def test_fingerprint_changes_when_a_name_moves_between_groups(tmp_path):
    """指纹按 `(group, member)` 对求 SHA，**不是对并集求 SHA**。

    把一个名字从一个组挪到另一个组：unique 不变、并集不变、
    membership_occurrences 也不变——只有这个指纹会变。
    """
    before = membership_fingerprint(load_classification_lexicon(write_asset(tmp_path)))

    moved = _asset()
    moved["known_ip_names"] = [SYN_OVERLAP]                    # 移走 SYN_IP
    moved["known_non_human_names"] = [SYN_NONHUMAN, SYN_OVERLAP, SYN_SUBTYPE,
                                      SYN_ANIMAL, SYN_CELESTIAL, SYN_IP]
    after_lex = load_classification_lexicon(write_asset(tmp_path, moved, "moved.json"))

    assert after_lex.unique_name_count == 7
    assert after_lex.membership_occurrences == 14
    assert membership_fingerprint(after_lex) != before, (
        "名字在组间移动必须改变指纹——否则这个指纹只是并集哈希的换皮")


def test_fingerprint_is_order_independent(tmp_path):
    """资产里条目顺序不同不应改变指纹——它描述的是 membership，不是排列。"""
    a = load_classification_lexicon(write_asset(tmp_path))
    shuffled = _asset()
    for k in ("known_ip_names", "known_real_or_historical_names", "known_non_human_names"):
        shuffled[k] = list(reversed(shuffled[k]))
    b = load_classification_lexicon(write_asset(tmp_path, shuffled, "shuffled.json"))
    assert membership_fingerprint(a) == membership_fingerprint(b)


# ------------------------------------------------------------ 2 · 主分类优先级不变


def test_main_category_priority_non_human_wins(tmp_path):
    """同时属于三个主分类组时，仍必须命中 **NON_HUMAN**。

    实测三组不互斥：`KNOWN_IP_NAMES ∩ KNOWN_NON_HUMAN_NAMES = 4`。
    这 4 个名字的分类完全由 `classify_character()` 的 `if/elif` 顺序决定：
    NON_HUMAN → REAL_OR_HISTORICAL → IP。外置若改变了集合装载或查找方式，
    这条会先红。
    """
    from evaluation.characterbench.preprocessing import legacy_rules as legacy

    lex = load_classification_lexicon(write_asset(tmp_path))
    got = legacy.classify_character({"character_name": SYN_OVERLAP}, NEUTRAL_PROFILE, lexicon=lex)
    assert got["main_category"] == "non_human_character", got


@pytest.mark.parametrize("name,expected", [
    (SYN_REAL, "celebrity"),
    (SYN_IP, "fictional_character"),
    (SYN_NONHUMAN, "non_human_character"),
])
def test_single_group_membership_classifies_as_that_group(tmp_path, name, expected):
    from evaluation.characterbench.preprocessing import legacy_rules as legacy

    lex = load_classification_lexicon(write_asset(tmp_path))
    assert legacy.classify_character({"character_name": name}, NEUTRAL_PROFILE, lexicon=lex)["main_category"] == expected


# ------------------------------------------------------------ 3 · 子类优先级不变


def test_subtype_priority_ai_wins(tmp_path):
    """同时属于三个 override 组 → **AI**。钉住 `if AI / elif animal / elif celestial`。"""
    from evaluation.characterbench.preprocessing import legacy_rules as legacy

    lex = load_classification_lexicon(write_asset(tmp_path))
    got = legacy.classify_character({"character_name": SYN_SUBTYPE}, NEUTRAL_PROFILE, lexicon=lex)
    assert got["main_category"] == "non_human_character"
    assert got["sub_category"] == "ai_or_artificial_entity", got


def test_subtype_priority_animal_beats_celestial(tmp_path):
    from evaluation.characterbench.preprocessing import legacy_rules as legacy

    payload = _asset()
    payload["known_non_human_names"] = [SYN_ANIMAL]
    payload["non_human_subcategory_overrides"] = {
        "ai_or_artificial_entity": [],
        "animal_or_hybrid": [SYN_ANIMAL],
        "object_or_celestial_entity": [SYN_ANIMAL],
    }
    lex = load_classification_lexicon(write_asset(tmp_path, payload, "ac.json"))
    from evaluation.characterbench.preprocessing import legacy_rules as legacy
    got = legacy.classify_character({"character_name": SYN_ANIMAL}, NEUTRAL_PROFILE, lexicon=lex)
    assert got["sub_category"] == "animal_or_hybrid", got


def test_subtype_only_celestial(tmp_path):
    from evaluation.characterbench.preprocessing import legacy_rules as legacy

    payload = _asset()
    payload["known_non_human_names"] = [SYN_CELESTIAL]
    payload["non_human_subcategory_overrides"] = {
        "ai_or_artificial_entity": [],
        "animal_or_hybrid": [],
        "object_or_celestial_entity": [SYN_CELESTIAL],
    }
    lex = load_classification_lexicon(write_asset(tmp_path, payload, "c.json"))
    got = legacy.classify_character({"character_name": SYN_CELESTIAL}, NEUTRAL_PROFILE, lexicon=lex)
    assert got["sub_category"] == "object_or_celestial_entity", got


# ------------------------------------------------------------ 4 · regex OR membership


def test_regex_alone_still_triggers_subtype(tmp_path):
    """名称**不在**任何 override 组，但 profile 命中既有 AI 正则 → 仍是 `ai_or_artificial_entity`。

    这一条防的是「外置时把 `regex OR membership` 改成了只剩 membership」。
    """
    from evaluation.characterbench.preprocessing import legacy_rules as legacy

    payload = _asset()
    payload["known_non_human_names"] = ["SYNTHETIC_REGEX_ONLY"]
    payload["non_human_subcategory_overrides"] = {
        "ai_or_artificial_entity": [], "animal_or_hybrid": [], "object_or_celestial_entity": []}
    lex = load_classification_lexicon(write_asset(tmp_path, payload, "rx.json"))
    got = legacy.classify_character({"character_name": "SYNTHETIC_REGEX_ONLY"}, "它是一个机器人，负责搬运。", lexicon=lex)
    assert got["sub_category"] == "ai_or_artificial_entity", got


def test_membership_alone_still_triggers_subtype(tmp_path):
    """反向：profile 不命中任何正则，但名称在 override 组里 → 仍命中对应子类。

    这一条防的是「改成了 `AND`」。两条合起来才钉住**或**关系。
    """
    from evaluation.characterbench.preprocessing import legacy_rules as legacy

    lex = load_classification_lexicon(write_asset(tmp_path))
    got = legacy.classify_character({"character_name": SYN_ANIMAL}, NEUTRAL_PROFILE, lexicon=lex)
    assert got["main_category"] == "non_human_character"
    assert got["sub_category"] == "animal_or_hybrid", got


# ------------------------------------------------------------ 5 · 缺失 / 篡改 fail-fast


def test_missing_asset_fails_fast_without_embedded_fallback(tmp_path):
    """资产缺失必须 fail-fast，**不得偷偷退回源码常量**。

    退回 fallback 是最坏的失败方式：结果看起来完全正常，而实际用的是本该被移除的
    内嵌词表——`#6A` 的全部目的就此落空，且没有任何信号。
    """
    with pytest.raises(PrivateAssetError) as e:
        load_classification_lexicon(tmp_path / "does_not_exist.json")
    assert "does_not_exist.json" in str(e.value)


@pytest.mark.parametrize("mutate,reason", [
    (lambda a: a.pop("schema_version"), "schema_version"),
    (lambda a: a.update(schema_version="classification_lexicon_v999"), "schema_version"),
    (lambda a: a.pop("known_ip_names"), "known_ip_names"),
    (lambda a: a.update(known_ip_names="not-a-list"), "known_ip_names"),
    (lambda a: a.update(known_ip_names=[SYN_IP, SYN_IP]), "重复"),
    (lambda a: a["non_human_subcategory_overrides"].pop("animal_or_hybrid"), "animal_or_hybrid"),
    (lambda a: a.update(non_human_subcategory_overrides={"unknown_group": []}), "unknown_group"),
    (lambda a: a.update(known_ip_names=[123]), "known_ip_names"),
])
def test_corrupt_asset_fails_fast(tmp_path, mutate, reason):
    payload = _asset()
    mutate(payload)
    with pytest.raises(PrivateAssetError) as e:
        load_classification_lexicon(write_asset(tmp_path, payload, "bad.json"))
    assert reason in str(e.value), str(e.value)


def test_payload_sha256_mismatch_fails_fast(tmp_path):
    """声明了 `payload_sha256` 就必须校验——改一个条目而不更新 SHA 必须转红。"""
    payload = _asset()
    p = write_asset(tmp_path, payload, "sha.json")
    lex = load_classification_lexicon(p)
    payload["payload_sha256"] = lex.payload_sha256
    p2 = write_asset(tmp_path, payload, "sha_ok.json")
    load_classification_lexicon(p2)                      # 相符 → 通过

    payload["known_ip_names"] = [SYN_IP, SYN_OVERLAP, "SYNTHETIC_SNEAKY_ADDITION"]
    p3 = write_asset(tmp_path, payload, "sha_bad.json")  # 改了条目、没更新 SHA
    with pytest.raises(PrivateAssetError) as e:
        load_classification_lexicon(p3)
    assert "payload_sha256" in str(e.value)


def test_error_messages_do_not_leak_lexicon_entries(tmp_path):
    """异常消息只允许出现资产身份与计数，**不得出现词表条目本身**。

    真实词表的每一条都是数据集专有标识；把它拼进异常，等于把私有资产的正文
    送进日志、CI 输出和错误上报。
    """
    payload = _asset()
    payload["known_ip_names"] = [SYN_IP, SYN_IP]
    with pytest.raises(PrivateAssetError) as e:
        load_classification_lexicon(write_asset(tmp_path, payload, "leak.json"))
    msg = str(e.value)
    for token in (SYN_IP, SYN_OVERLAP, SYN_SUBTYPE, SYN_ANIMAL):
        assert token not in msg, f"异常消息泄漏了词表条目: {msg}"
