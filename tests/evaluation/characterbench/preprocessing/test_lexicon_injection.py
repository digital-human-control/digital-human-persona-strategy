"""词表注入链路（`#6A`）：`main → build_v02 → process_records → classify_character`。

## 冻结一条：整个 A1 run 只加载一次 classification lexicon

```text
main()
  ↓ load once（唯一碰路径的地方）
ClassificationLexicon
  ↓
build_v02(..., source_id=BOT_SOURCE_ID, lexicon=...)
  ↓ 只转交
process_records(..., lexicon=...)
  ↓ 只转交
classify_character(..., lexicon=...)
```

`process_records()` 与 `classify_character()` **都不许自己碰路径**。让下游各自加载会带来
三个问题：同一次 run 里可能读到两份不同的资产；provenance 记的是哪一份变得不确定；
测试与并行运行都要各自 mock 文件系统。

## 两层职责必须保持分离

`characterbench_pipeline.py` 有**第二条独立消费路径**（`:186` 的 evidence、
`:211/:213/:215` 的 primary），它与 `legacy_rules.classify_character()` 不是同一段逻辑。
把数据集中进一个 lexicon 对象之后，最容易顺手把这两件事合并：

- **membership facts** —— 名字属于哪些组（资产回答）
- **classification priority** —— 多组命中时谁赢（代码的 `if/elif` 回答）

合并之后 evidence 会开始跟着优先级走，或者 primary 会开始跟着 membership 走。
本文件分别钉住它们。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import (
    BOT_ADAPTER,
    BOT_SOURCE_ID,
    materialize_source_views,
)

import json
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing import legacy_rules as legacy
from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_LEXICON_SCHEMA_VERSION,
    OVERRIDE_GROUPS,
    classification_lexicon_payload_sha256,
    load_classification_lexicon,
)

SYN_NONHUMAN = "SYNTHETIC_NONHUMAN_ONLY"
SYN_IP = "SYNTHETIC_IP_ONLY"
SYN_OVERRIDE_ONLY = "SYNTHETIC_OVERRIDE_ONLY"
NEUTRAL_PROFILE = "这是一段中性的合成描述文本，用于测试，不含任何分类线索。"


def _write(tmp_path: Path, payload: dict, name: str = "lex.json") -> Path:
    p = tmp_path / name
    payload = dict(payload)
    payload.setdefault("payload_sha256", classification_lexicon_payload_sha256(payload))
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _payload(**over) -> dict:
    base = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "test-0.1",
        "known_ip_names": [SYN_IP],
        "known_real_or_historical_names": [],
        "known_non_human_names": [SYN_NONHUMAN],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }
    base.update(over)
    return base


@pytest.fixture
def lexicon(tmp_path):
    return load_classification_lexicon(_write(tmp_path, _payload()))


def _raw(name: str, profile: str = NEUTRAL_PROFILE) -> dict:
    return {
        "character_name": name,
        "character_profile": profile + "这是一段足够长的合成 profile 文本，用于通过最短长度门槛检查。",
        "messages": {"output": {"query": "合成问题？", "reference_answer": "合成参考答案。"}},
        "annotation_score": 4,
    }


# ------------------------------------------------------------ 第二层：process_records


def test_process_records_requires_an_explicit_lexicon():
    """不传 lexicon 必须失败。

    **不给默认值是刻意的。** 默认值就是一条 embedded fallback 的路，而 `#6A` 的全部
    目的就是消除它——资产缺失应当在加载阶段 fail-fast，不是在分类时悄悄用回内嵌常量。
    """
    with pytest.raises(TypeError):
        legacy.process_records([_raw(SYN_IP)])          # type: ignore[call-arg]


def test_process_records_result_matches_direct_classify(lexicon):
    """穿过两层之后的分类结果，必须与直接调用 `classify_character` 一致。

    这条证明 `process_records()` 只是**转交**，没有在中途替换、合并或重建词表。
    """
    item = _raw(SYN_NONHUMAN)
    direct = legacy.classify_character(item, NEUTRAL_PROFILE, lexicon=lexicon)
    records, _ = legacy.process_records([item], lexicon=lexicon, source_views=materialize_source_views(BOT_ADAPTER, [item]))
    got = records[0]["processing_metadata"]["character_classification"]
    assert got["main_category"] == direct["main_category"]
    assert got["sub_category"] == direct["sub_category"]


def test_process_records_does_not_touch_the_filesystem(lexicon, monkeypatch):
    """`process_records()` 不得自己 load canonical asset。

    用「把 loader 换成会爆炸的实现」来证明它根本没被调用——比断言「没读文件」更直接。
    """
    def boom(*a, **k):
        raise AssertionError("process_records() 不得自行加载私有资产，必须由上层注入")

    monkeypatch.setattr(
        "evaluation.characterbench.preprocessing.private_assets.load_classification_lexicon", boom)
    legacy.process_records([_raw(SYN_IP)], lexicon=lexicon, source_views=materialize_source_views(BOT_ADAPTER, [_raw(SYN_IP)]))


# ------------------------------------------------------------ 第三层：build_v02


def test_build_v02_requires_an_explicit_lexicon():
    with pytest.raises(TypeError):
        pipeline.build_v02([_raw(SYN_IP)])              # type: ignore[call-arg]


def test_build_v02_only_forwards_and_never_loads(lexicon, monkeypatch):
    """`build_v02()` 只转交，不做 IO、不缓存、不重建第二份词表。"""
    def boom(*a, **k):
        raise AssertionError("build_v02() 不得自行加载私有资产")

    monkeypatch.setattr(
        "evaluation.characterbench.preprocessing.private_assets.load_classification_lexicon", boom)

    # **单实例前提**（`#6B-1` 起）：pipeline 用的就是包导入的那个模块对象，
    # 因此直接 patch 普通导入的 `legacy` 即可。
    #
    # 此前不是这样：`characterbench_pipeline.py` 曾用 `spec_from_file_location` 独立
    # 加载 legacy_rules，同一个文件在内存里有**两个不同的模块对象**，patch 普通导入那份
    # 对 pipeline 完全不生效，测试会安静地什么都没测到。这条断言是那次事故留下的
    # 前提守卫——**保留它**，前提若再次改变仍要求重写而不是安静失效。
    assert legacy is pipeline.legacy, "前提变了：legacy_rules 又出现多实例，本测试需重写"

    seen: list[object] = []
    real = legacy.process_records

    def spy(data, *, lexicon, **kw):
        seen.append(lexicon)
        return real(data, lexicon=lexicon, **kw)

    monkeypatch.setattr(legacy, "process_records", spy)
    pipeline.build_v02([_raw(SYN_IP)], source_scope="synthetic only", source_id=BOT_SOURCE_ID, lexicon=lexicon)

    assert len(seen) == 1, "整个 run 只应转交一次词表"
    assert seen[0] is lexicon, "转交的必须是**同一个对象**，不是重建的副本"


# ------------------------------------------------------------ 第二消费者：evidence 与 primary


def test_pipeline_evidence_records_membership_facts(lexicon):
    """`:186` 的 evidence 记的是 **membership fact**——命中了已知名称表。

    它与优先级无关：不管最终 primary 选了谁，只要名字在任一主分类组里，
    `known_name_list` 就该出现在 evidence 里。
    """
    meta = pipeline.build_v02([_raw(SYN_IP)], source_scope="synthetic only", source_id=BOT_SOURCE_ID, lexicon=lexicon)["records"][0]["processing_metadata"]
    prov = meta["classification_provenance"]
    assert "known_name_list" in prov.get("evidence_methods", []), prov


def test_membership_in_multiple_groups_keeps_priority_but_records_all_evidence(tmp_path):
    """名字同时属于多个主集合：**evidence 可以记多个来源，primary 仍按既有优先级**。

    这条专门防止「把数据集中进一个 lexicon 对象之后，顺手让 evidence 跟着优先级走」。
    """
    both = "SYNTHETIC_IN_TWO_GROUPS"
    lex = load_classification_lexicon(_write(tmp_path, _payload(
        known_ip_names=[both], known_non_human_names=[both]), "both.json"))
    meta = pipeline.build_v02([_raw(both)], source_scope="synthetic only", source_id=BOT_SOURCE_ID, lexicon=lex)["records"][0]["processing_metadata"]
    prov = meta["classification_provenance"]          # membership fact 在这里
    cls = meta["character_classification"]            # classification priority 在这里
    assert "known_name_list" in prov.get("evidence_methods", []), prov
    assert cls["main_category"] == "non_human_character", cls


def test_subtype_overrides_are_not_used_for_main_category_evidence(tmp_path):
    """**8 个 subtype override 不得参与主分类 evidence。**

    它们只在已判定为 `non_human_character` 之后细分 `sub_category`。若被误接进
    `:186` 的主分类 membership 判断，一个仅在 override 里的名字就会凭空获得
    `known_name_list` 证据。
    """
    lex = load_classification_lexicon(_write(tmp_path, _payload(
        known_ip_names=[], known_non_human_names=[],
        non_human_subcategory_overrides={"ai_or_artificial_entity": [SYN_OVERRIDE_ONLY],
                                         "animal_or_hybrid": [],
                                         "object_or_celestial_entity": []}), "ov.json"))
    meta = pipeline.build_v02([_raw(SYN_OVERRIDE_ONLY)], source_scope="synthetic only",
                              lexicon=lex,
                              source_id=BOT_SOURCE_ID)["records"][0]["processing_metadata"]
    prov = meta["classification_provenance"]
    assert "known_name_list" not in prov.get("evidence_methods", []), prov


def test_override_only_name_never_reaches_the_subtype_branches(tmp_path):
    """**两层职责分离的正面证据**：只在 override 组、不进非人类入口 → 不触发子类。

    override 是**子分类器不是入口**：名字必须先通过外层非人类闸门
    （`known_non_human_names` 或非人类正则）才会走到 AI / animal / celestial 三个分支。

    实测当前真实资产里 8 个 override 成员**全部已在** `KNOWN_*` 中，所以这条在真实数据上
    不会发生——但那是**当前私有资产的数据不变量，不是分类器的理论必要条件**。
    将来完全可能出现「仅靠 profile 正则进入 non-human、同时需要 override」的名字，
    因此这个性质**不写进 schema 硬规则**，只在 release gate 上作为数据不变量核对。
    """
    lex = load_classification_lexicon(_write(tmp_path, _payload(
        known_non_human_names=[],
        non_human_subcategory_overrides={"ai_or_artificial_entity": [SYN_OVERRIDE_ONLY],
                                         "animal_or_hybrid": [],
                                         "object_or_celestial_entity": []}), "only.json"))
    got = legacy.classify_character({"character_name": SYN_OVERRIDE_ONLY},
                                    NEUTRAL_PROFILE, lexicon=lex)
    assert got["main_category"] != "non_human_character", got
    assert got["sub_category"] != "ai_or_artificial_entity", got
