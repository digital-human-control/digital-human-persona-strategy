"""`review_provenance`：人工裁决的结构化出处（`#6B-3`）。

## 两条冻结的不变式

> **`review_provenance` describes an applied review decision, not review
> eligibility, queue membership, or review status.**

因此它**只**出现在真正发生过裁决的记录上。给只有 `manual_review = {status}` 的
记录挂一个字段全为 null 的 provenance，是把"没有裁决"伪装成"有一条 provenance
只是内容为空"——与写 `prompt_version: "manual"` 是同一类错误：**为不存在的东西
伪造一条记录**。

> **Duplicate review identity across B1 compatibility artifacts and B2 canonical
> records is intentional until B1 retirement; duplicate representations inside
> one B2 record are forbidden.**

B1（`manual_review_decisions.json` / `.csv`）的形状是 `#6A` 为迁移期**刻意冻结**
的遗留导出形态，它继续携带 `reviewer` / `review_basis`。B2 记录流改为结构化
provenance，并**不再**在 `manual_review` 里保留那两个字段。跨 artifact 的重复是
有名有据的兼容边界；同一条 B2 记录内部的重复是被禁止的。

## 顶层键恰好 6 个

草稿的最小结构原本是 **9** 个顶层键。删掉 3 个，每个都有实测依据，**不是"暂时
不做"，而是当前没有可信来源、或放进 provenance 本身就违反单一权威原则**：

| 删除 | 依据 |
| --- | --- |
| `timestamp` | 决定资产 schema 零个时间字段（`DECISION_TOP_LEVEL_FIELDS` / `_ENTRY_FIELDS` 实测）。`datetime.now()` 会让产物每次运行字节不同，直接作废 `characterbench_pipeline_json_bytes_v1`；硬编码日期则是在制造事实——审核确实发生过，但无人知道是哪天 |
| `rule_version` | 全仓唯一的规则版本是 `layer1_rule_version = "4.1"`，属于 **A3 Layer-1 映射**，不是 A1 分类。A1 分类规则版本在全仓不存在，发明一个等于在没有权威的情况下先造值，下次还要再做一次 `#6B-2` |
| `pipeline_version` | 它已存在于兄弟字段 `processing_metadata.processing_version`。放进 provenance 就是**同一条记录里存两份**——正是 `#6B-2` 整个 PR 在消除的模式 |

`prompt_version` / `prompt_applicable` **保留**：当前人工审核不是 prompt 驱动，
就显式冻结为 `null` + `False`。**不写 `"manual"` / `"none"`**——那是审核方式，
不是 prompt 版本；将来真接 LLM review 时，无法区分"没有 prompt"与"prompt 版本
就叫 none"。

## 版本策略：250 条改字节，57 条扩语义

`processing_version` 描述的是**整条 v1.1 发布链的合同版本**，不是"哪些记录有
provenance"。所以 250 / 250 条都升 `1.1.0 → 1.2.0`，其中 57 条新增
`review_provenance`。

**不要写「57 条记录发生变化」**——那是错的，字节变化面是 250 条。

v0.3 完全不动：`A1_RULE_BASELINE_VERSION` 保持 `0.3.0`，A1 输入身份
（`layer1_v4_17` 的 `input_sha256`）继续有效，`#6` 正文那张全链失效矩阵
**不触发**——它是条件性分支，不是 `#6B-3` 的必然结果。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import (
    BOT_ADAPTER,
    BOT_SOURCE_ID,
    materialize_source_views,
)

import copy
import json

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_LEXICON_SCHEMA_VERSION,
    MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
    OVERRIDE_GROUPS,
    classification_lexicon_payload_sha256,
    load_classification_lexicon,
    load_manual_review_decision_asset,
    manual_review_decision_payload_sha256,
)

# --------------------------------------------------------------------------
# 冻结口径：**测试自带一份，再与生产声明交叉核对**。
#
# 只 import 生产常量然后断言"记录符合它"，两边会一起漂移——改了生产声明，测试
# 自动跟着变绿，等于没有断言。两份各自冻结、互相核对，才既能挡住记录漂移，
# 也能挡住 schema 悄悄扩张。
# --------------------------------------------------------------------------
EXPECTED_PROVENANCE_FIELDS = (
    "schema_version",
    "reviewer_type",
    "reviewer_name",
    "prompt_applicable",
    "prompt_version",
    "decision_source",
)
EXPECTED_DECISION_SOURCE_FIELDS = (
    "asset_type",
    "schema_version",
    "artifact_version",
    "artifact_sha256",
)
EXPECTED_PROVENANCE_SCHEMA_VERSION = "a1_review_provenance_v0.1"
EXPECTED_REVIEWED_VERSION = "1.2.0"
EXPECTED_BASELINE_VERSION = "0.3.0"

#: `manual_review` 中**必须消失**的两个字段——它们移进了 provenance。
MOVED_OUT_OF_MANUAL_REVIEW = ("reviewer", "review_basis")

#: 绝不允许出现在 `prompt_version` 里的伪版本号。
FORBIDDEN_PROMPT_VERSIONS = ("manual", "none", "n/a", "", "human")

_FACTS = ("这是一段足够长的合成人物描述文本内容。它还有第二句同样足够长的合成描述文本内容。"
          "它还有第三句同样足够长的合成描述文本内容。")
_ONE_FACT = "这是一段仅有一句但长度足够通过最短长度检查的合成人物描述文本内容不含分类线索。"


def _dialogue(name: str) -> list[dict]:
    turns: list[dict] = []
    for i in range(5):
        turns.append({"speaker": "合成用户", "text": f"这是第{i}轮合成提问。"})
        if i < 4:
            turns.append({"speaker": name, "text": f"这是第{i}轮合成回答。"})
    return turns


def _record(name: str, profile: str) -> dict:
    return {
        "character_name": name,
        "user_name": "合成用户",
        "character_profile": profile,
        "messages": {"output": {"query": "请问你的合成设定是什么？",
                                "answer": "合成的参考答案内容。"}},
        "response_messages": {"response": "这是合成的角色回复内容。"},
        "dialogue": _dialogue(name),
        "annotation_score": 4,
    }


@pytest.fixture
def lexicon(tmp_path):
    """空词表。本文件的 `character_name` 都是合成串，真实词表对它们的贡献为零。"""
    payload = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "prov-0.1",
        "known_ip_names": [], "known_real_or_historical_names": [], "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }
    payload["payload_sha256"] = classification_lexicon_payload_sha256(payload)
    p = tmp_path / "lex.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_classification_lexicon(p)


@pytest.fixture
def v02(lexicon):
    """4 条记录，其中**只有一部分**进入 review_queue。

    "有裁决的记录"与"全部记录"必须在同一个 fixture 里同时存在——否则
    "provenance 只挂在裁决记录上"这条根本无从证伪。
    """
    data = [_record("SYN_PASS", _FACTS),
            _record("SYN_BRACKET", _FACTS + "这里有未闭合的括号（内容。"),
            _record("SYN_FEWFACT", _ONE_FACT),
            _record("SYN_PLAIN", _FACTS)]
    built = pipeline.build_v02(data, source_id=BOT_SOURCE_ID, lexicon=lexicon, source_scope="synthetic only")
    queue = built["review_queue"]
    assert 0 < len(queue) < len(built["records"]), (
        f"合成 fixture 前提失效：review_queue={len(queue)}、records={len(built['records'])}；"
        "需要同时存在「有裁决」与「无裁决」两种记录")
    return built


@pytest.fixture
def asset(tmp_path, v02):
    """按队列逐条生成**完整**决定：每条记录两项 task，一条不少。"""
    entries = []
    for e in v02["review_queue"]:
        entries.append({"record_uid": e["record_uid"], "task_type": "quality",
                        "decision": "approved", "note": "合成质量裁决备注。"})
        entries.append({"record_uid": e["record_uid"], "task_type": "classification",
                        "decision": "keep_existing", "note": "合成分类裁决备注。"})
    payload = {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "synthetic_provenance_round1",
        "reviewer": "合成审核者",
        "review_basis": "合成的审核依据说明文本。",
        "entries": entries,
    }
    payload["payload_sha256"] = manual_review_decision_payload_sha256(payload)
    p = tmp_path / "decisions.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_manual_review_decision_asset(p)


@pytest.fixture
def v10(v02, asset):
    decisions = pipeline.materialize_manual_review_decisions(v02["review_queue"], asset)
    return pipeline.build_v10(copy.deepcopy(v02), decisions, asset=asset), decisions


def _decided(records: list[dict]) -> list[dict]:
    return [r for r in records
            if r["processing_metadata"]["manual_review"]["status"] != "not_required"]


def _undecided(records: list[dict]) -> list[dict]:
    return [r for r in records
            if r["processing_metadata"]["manual_review"]["status"] == "not_required"]


# ------------------------------------------- 1 · 不变式：只挂在真正发生的裁决上


def test_review_provenance_describes_an_applied_decision_not_review_status(v10):
    """**核心不变式。** 有裁决的记录全部有 provenance，无裁决的记录一个都没有。

    两侧都断言，缺一不可：只查"有裁决的有"，把 provenance 挂到 250 条上也会通过；
    只查"无裁决的没有"，一条都不挂也会通过。
    """
    built, _ = v10
    decided, undecided = _decided(built["records"]), _undecided(built["records"])
    assert decided and undecided, "fixture 前提失效：两类记录都必须存在"

    missing = [r["processing_metadata"]["record_uid"] for r in decided
               if "review_provenance" not in r["processing_metadata"]]
    assert not missing, f"这些记录有裁决却没有 review_provenance：{len(missing)} 条"

    spurious = [r["processing_metadata"]["record_uid"] for r in undecided
                if "review_provenance" in r["processing_metadata"]]
    assert not spurious, (
        f"这些记录没有裁决却挂了 review_provenance：{len(spurious)} 条；"
        "给没有裁决的记录造一个 provenance 块，是把「没有裁决」伪装成"
        "「有一条 provenance 只是内容为空」")


def test_baseline_stage_has_no_review_provenance_anywhere(v02):
    """v0.3 完全不动——**A1 身份存活的结构性依据**。

    不是"字节碰巧没变"，是 baseline 这条链根本不产生 provenance。
    """
    blob = json.dumps(v02, ensure_ascii=False)
    assert "review_provenance" not in blob, "baseline 产物里出现了 review_provenance"


# ------------------------------------------------------------ 2 · schema 封口


def test_provenance_top_level_keys_are_exactly_six(v10):
    """顶层键恰好 6 个，且集合与顺序都冻结。

    草稿原本是 9 个；删掉的 3 个各有实测依据（见模块 docstring），**不是漏写**。
    """
    built, _ = v10
    for record in _decided(built["records"]):
        prov = record["processing_metadata"]["review_provenance"]
        assert tuple(prov) == EXPECTED_PROVENANCE_FIELDS, (
            f"review_provenance 顶层键变了：{tuple(prov)}\n"
            f"冻结为 {EXPECTED_PROVENANCE_FIELDS}（6 个）")


def test_frozen_field_set_matches_the_production_declaration():
    """测试自带的冻结集合必须与生产声明一致。

    只 import 生产常量再断言记录符合它，两边会一起漂移；两份各自冻结、互相核对，
    才既挡得住记录漂移，也挡得住 schema 悄悄扩张。
    """
    assert pipeline.REVIEW_PROVENANCE_FIELDS == EXPECTED_PROVENANCE_FIELDS
    assert pipeline.DECISION_SOURCE_FIELDS == EXPECTED_DECISION_SOURCE_FIELDS
    assert pipeline.REVIEW_PROVENANCE_SCHEMA_VERSION == EXPECTED_PROVENANCE_SCHEMA_VERSION


def test_decision_source_keys_are_exactly_four(v10):
    built, _ = v10
    for record in _decided(built["records"]):
        src = record["processing_metadata"]["review_provenance"]["decision_source"]
        assert tuple(src) == EXPECTED_DECISION_SOURCE_FIELDS, (
            f"decision_source 键变了：{tuple(src)}")


def test_removed_fields_do_not_come_back(v10):
    """`timestamp` / `rule_version` / `pipeline_version` 不得出现。

    它们不是"暂时不做"：当前没有可信来源，或放进 provenance 本身就违反单一权威。
    重新加回来必须先解决来源问题，而不是先加字段。
    """
    built, _ = v10
    for record in _decided(built["records"]):
        prov = record["processing_metadata"]["review_provenance"]
        for field in ("timestamp", "rule_version", "pipeline_version"):
            assert field not in prov, (
                f"review_provenance 里出现了 {field}；它被删除是因为当前没有可信来源"
                "（或它已存在于兄弟字段），加回来之前必须先解决来源问题")


# ------------------------------------------------- 3 · prompt 字段不得伪造


def test_prompt_version_is_null_and_not_a_fake_version_string(v10):
    """`prompt_version = null` + `prompt_applicable = false`。

    **不写 `"manual"`**——那是审核方式不是 prompt 版本。将来真接 LLM review 时，
    `"none"` 这类字符串会让"没有 prompt"与"prompt 版本就叫 none"无法区分。
    """
    built, _ = v10
    for record in _decided(built["records"]):
        prov = record["processing_metadata"]["review_provenance"]
        assert prov["prompt_version"] is None, (
            f"prompt_version 必须是 null，实际是 {prov['prompt_version']!r}")
        assert prov["prompt_applicable"] is False, (
            f"prompt_applicable 必须是 false，实际是 {prov['prompt_applicable']!r}")
        assert prov["prompt_version"] not in FORBIDDEN_PROMPT_VERSIONS or \
            prov["prompt_version"] is None, "prompt_version 不得写成伪版本号字符串"


# ------------------------------------- 4 · 与 classification_provenance 并列不嵌套


def test_review_and_classification_provenance_are_siblings(v10):
    """两者回答不同问题：一个是"哪条规则赢"，一个是"裁决从哪来"。

    合并会让分类证据跟着审核出处走，或反之。并列，不嵌套，互不引用。
    """
    built, _ = v10
    for record in _decided(built["records"]):
        meta = record["processing_metadata"]
        assert "classification_provenance" in meta and "review_provenance" in meta
        assert "review_provenance" not in json.dumps(meta["classification_provenance"],
                                                     ensure_ascii=False)
        assert "classification_provenance" not in json.dumps(meta["review_provenance"],
                                                             ensure_ascii=False)


# ------------------------------------------- 5 · 同一条记录内部不得重复表达


def test_manual_review_no_longer_carries_reviewer_or_review_basis(v10):
    """B2 记录里 `reviewer` / `review_basis` 移进 provenance，旧位置**必须消失**。

    留在原地再加一份 provenance，就是同一条记录里存两份同样的信息——`#6B-2` 整个
    PR 消除的正是这个模式。
    """
    built, _ = v10
    for record in _decided(built["records"]):
        mr = record["processing_metadata"]["manual_review"]
        leftover = [f for f in MOVED_OUT_OF_MANUAL_REVIEW if f in mr]
        assert not leftover, (
            f"manual_review 里仍有 {leftover}；它们已移入 review_provenance，"
            "同一条记录内部不允许重复表达")


def test_reviewer_identity_appears_exactly_once_per_record(v10):
    """审核者身份在一条 B2 记录里只能出现一次。"""
    built, _ = v10
    for record in _decided(built["records"]):
        meta = record["processing_metadata"]
        hits = [path for path, value in _walk(meta) if path.endswith("reviewer_name")
                or path.endswith("manual_review.reviewer")]
        assert len(hits) == 1, f"审核者身份在同一条记录里出现 {len(hits)} 次：{hits}"


def _walk(obj, prefix=""):
    """dict **与 list** 都要下钻。

    只下钻 dict 的话，将来任何把身份嵌进列表的结构变化都会被漏数——而漏数的表现
    是"出现 1 次"这条断言继续绿，也就是空转。
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield prefix + k, v
            yield from _walk(v, prefix + k + ".")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{prefix}[{i}].")


# --------------------------------- 6 · decision_source 身份来自资产，不是常量


def test_decision_source_identity_comes_from_the_loaded_asset(v10, asset):
    """身份必须**流自被加载的那份资产**，不是写死的常量。

    写死常量的话，换一份资产跑，记录里仍会写着旧身份——那正是自由文本
    `review_basis` 的老毛病，只是换了个形状。
    """
    built, _ = v10
    for record in _decided(built["records"]):
        src = record["processing_metadata"]["review_provenance"]["decision_source"]
        assert src["asset_type"] == "manual_review_decisions"
        assert src["schema_version"] == asset.schema_version
        assert src["artifact_version"] == asset.artifact_version
        assert src["artifact_sha256"] == asset.payload_sha256


def test_reviewer_name_comes_from_the_asset(v10, asset):
    built, _ = v10
    for record in _decided(built["records"]):
        prov = record["processing_metadata"]["review_provenance"]
        assert prov["reviewer_name"] == asset.reviewer
        assert prov["reviewer_type"] == "human"


# ------------------------------------------ 7 · B1 是冻结兼容面，形状不动


def test_b1_keeps_the_frozen_legacy_shape(v10):
    """**跨 artifact 的重复是刻意的。**

    B1 是 `#6A` 为迁移期冻结的遗留导出形态，继续携带 `reviewer` / `review_basis`。
    改它是独立的兼容性决定，不该被 provenance 顺手带走——所以 B1 / B1c 的字节
    在本步**必须不变**。
    """
    _, decisions = v10
    for entry in decisions:
        for field in MOVED_OUT_OF_MANUAL_REVIEW:
            assert field in entry, (
                f"B1 决定条目里少了 {field}；B1 的形状在 `#6A` 冻结，"
                "本步不得改动——跨 artifact 的重复是刻意的兼容边界")


def test_b1_does_not_gain_review_provenance(v10):
    """provenance 属于记录流，不进 B1——否则 B1 字节变化，锚失守。"""
    _, decisions = v10
    assert "review_provenance" not in json.dumps(decisions, ensure_ascii=False)


# --------------------------------------------------- 8 · 版本策略：250 vs 57


def test_reviewed_chain_version_is_bumped_for_every_record(v10):
    """**250 / 250 条都升 1.2.0**，不是只有带 provenance 的那些。

    `processing_version` 描述整条 v1.1 发布链的合同版本，不是"哪些记录有
    provenance"。报告时必须说"250 条发生字节变化、57 条发生语义扩展"——
    写成"57 条记录发生变化"是错的。
    """
    built, _ = v10
    versions = {r["processing_metadata"]["processing_version"] for r in built["records"]}
    assert versions == {EXPECTED_REVIEWED_VERSION}, (
        f"v1.1 记录的 processing_version 集合是 {versions}，期望全部为 "
        f"{EXPECTED_REVIEWED_VERSION}")
    assert pipeline.A1_REVIEWED_VERSION == EXPECTED_REVIEWED_VERSION


def test_baseline_version_must_not_move(v02):
    """v0.3 版本号**不许动**——升它等于用版本号把方案 A 变成方案 C。

    v0.3 内容没变却改版本号，会在没有任何语义理由的情况下作废 A1 输入身份，
    连带触发 `#6` 那张全链失效矩阵。
    """
    versions = {r["processing_metadata"]["processing_version"] for r in v02["records"]}
    assert versions == {EXPECTED_BASELINE_VERSION}, (
        f"v0.3 记录的 processing_version 集合是 {versions}，必须保持 "
        f"{EXPECTED_BASELINE_VERSION}")
    assert pipeline.A1_RULE_BASELINE_VERSION == EXPECTED_BASELINE_VERSION
