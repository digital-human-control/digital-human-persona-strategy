"""决定资产 → 旧输出形状的重建（`#6A` 第二簇）。

## 两个顺序，必须分清

```text
private decision asset          顺序无语义
        │
        ▼  materialize（按 review_queue 逐条取）
manual_review_decisions.json    顺序 = review_queue 的顺序   ← B1 字节锚
        │
        ▼  build_v10（先建 decision_map 再逐记录应用）
all_reviewed_records.json       与 decision list 顺序无关     ← B2 字节锚
```

于是本文件同时钉住**两条方向相反**的性质：

- 打乱**资产**里的 entries → B1 **必须逐字节不变**；
- 打乱 **review_queue** → B1 **必须变化**（否则说明输出顺序另有来源，
  "canonical order 由 queue 决定"这句话就是空的）；
- 打乱**决定列表** → B2 **必须不变**（业务应用不依赖 list 顺序）。

只测第一条会很危险：一个把 decisions 无条件按 `record_uid` 排序的实现同样能让第一条通过，
但它已经改变了 B1 的真实来源。

## `source_index` 从队列取回，不从资产取

输出仍有 `source_index` 字段（B1 字节要求），但它的值只能来自**当前** review_queue。
资产里根本没有这个字段（见 `test_manual_decision_asset.py`），因此不存在
"信任资产里的陈旧行号"这条路径。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import (
    BOT_ADAPTER,
    BOT_SOURCE_ID,
    materialize_source_views,
)

import copy
import hashlib
import json
import random
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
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

PROFILE_SENTINEL = "SENTINEL_PROFILE_MUST_NOT_LEAK"
QUERY_SENTINEL = "SENTINEL_QUERY_MUST_NOT_LEAK"
RESPONSE_SENTINEL = "SENTINEL_RESPONSE_MUST_NOT_LEAK"
NOTE_SENTINEL = "SENTINEL_NOTE_MUST_NOT_LEAK"

_FACTS = ("这是一段足够长的合成人物描述文本内容用于通过最短长度门槛检查。"
          "它有第二句同样足够长的合成描述文本内容。"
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
        "character_profile": profile + PROFILE_SENTINEL,
        "messages": {"output": {"query": "请问你的合成设定是什么？" + QUERY_SENTINEL,
                                "answer": "合成的参考答案内容。"}},
        "response_messages": {"response": "这是合成的角色回复内容。" + RESPONSE_SENTINEL},
        "dialogue": _dialogue(name),
        "annotation_score": 4,
    }


@pytest.fixture
def lexicon(tmp_path):
    p = tmp_path / "lex.json"
    payload = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "mat-0.1",
        "known_ip_names": [], "known_real_or_historical_names": [], "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }
    payload["payload_sha256"] = classification_lexicon_payload_sha256(payload)
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_classification_lexicon(p)


@pytest.fixture
def v02(lexicon):
    """三条记录、三种 review_type 组合的合成 v0.3 结果。

    实测形态（若上游门槛改动导致不再成立，下面的前提断言会立刻指出来）：

    | 记录 | quality_status | review_type |
    | --- | --- | --- |
    | `SYN_PASS` | pass | 仅 classification_review |
    | `SYN_BRACKET` | review | quality + classification |
    | `SYN_FEWFACT` | review | quality + classification |
    """
    data = [_record("SYN_PASS", _FACTS),
            _record("SYN_BRACKET", _FACTS + "这里有未闭合的括号（内容。"),
            _record("SYN_FEWFACT", _ONE_FACT)]
    built = pipeline.build_v02(data, source_id=BOT_SOURCE_ID, lexicon=lexicon, source_scope="synthetic only")
    queue = built["review_queue"]
    assert len(queue) == 3, f"合成 fixture 前提失效：review_queue={len(queue)}，期望 3"
    assert any("quality_review" in e["review_type"] for e in queue)
    assert any("quality_review" not in e["review_type"] for e in queue), \
        "前提失效：需要至少一条仅分类审核的记录来覆盖 not_applicable 路径"
    return built


def _asset_payload(queue: list[dict], verdicts: dict[tuple[str, str], str] | None = None) -> dict:
    """按队列逐条生成**完整**决定：每条记录两项 task，一条不少。

    不是"只写覆盖项、其余走默认"——那正是 `default_manual_review_decisions()` 的形状。
    """
    verdicts = verdicts or {}
    entries = []
    for entry in queue:
        uid = entry["record_uid"]
        has_quality = "quality_review" in entry["review_type"]
        q = verdicts.get((uid, "quality"), "approved" if has_quality else "not_applicable")
        c = verdicts.get((uid, "classification"), "keep_existing")
        entries.append({"record_uid": uid, "task_type": "quality",
                        "decision": q, "note": NOTE_SENTINEL + "质量"})
        entries.append({"record_uid": uid, "task_type": "classification",
                        "decision": c, "note": NOTE_SENTINEL + "分类"})
    return {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "mat-0.1",
        "reviewer": "SYNTHETIC_REVIEWER",
        "review_basis": "合成测试用审核依据说明。",
        "entries": entries,
    }


def _write_asset(tmp_path: Path, payload: dict, name: str = "asset.json"):
    """写盘前补 `payload_sha256`——顺序扰动用例正是靠"重算摘要"证明顺序不影响身份。"""
    p = tmp_path / name
    payload = dict(payload)
    payload.setdefault("payload_sha256", manual_review_decision_payload_sha256(payload))
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_manual_review_decision_asset(p)


def _b1_sha(tmp_path: Path, decisions: list[dict], name: str) -> str:
    """走真实字节合同落盘再取 SHA，不用 `json.dumps` 近似。"""
    path = tmp_path / f"{name}.json"
    pipeline.write_json(path, decisions)
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------ 输出顺序来自队列


def test_output_order_follows_the_review_queue(tmp_path, v02):
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue))
    decisions = pipeline.materialize_manual_review_decisions(queue, asset)
    assert [d["record_uid"] for d in decisions] == [e["record_uid"] for e in queue]


def test_shuffling_the_asset_does_not_change_b1_bytes(tmp_path, v02):
    """**本簇最值钱的一条。** 资产 entries 正序 / 倒序 / 稳定置换 → B1 逐字节相同。"""
    queue = v02["review_queue"]
    base = _asset_payload(queue)
    entries = base["entries"]

    shuffled = list(entries)
    random.Random(20260807).shuffle(shuffled)

    variants = {
        "forward": entries,
        "reversed": list(reversed(entries)),
        "rotated": entries[3:] + entries[:3],
        "shuffled": shuffled,
    }
    shas = {}
    for name, ents in variants.items():
        asset = _write_asset(tmp_path, dict(base, entries=ents), f"a_{name}.json")
        shas[name] = _b1_sha(tmp_path, pipeline.materialize_manual_review_decisions(queue, asset),
                             f"b1_{name}")
    assert len(set(shas.values())) == 1, f"资产顺序改变了 B1 字节：{shas}"


def test_changing_the_queue_order_does_change_b1_bytes(tmp_path, v02):
    """反向证明：canonical order 确实**由队列决定**。

    没有这一条，一个"按 record_uid 排序输出"的实现也能通过上一条测试——
    但它已经把 B1 的顺序来源从队列换成了字典序。
    """
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue))
    forward = _b1_sha(tmp_path, pipeline.materialize_manual_review_decisions(queue, asset), "q_f")
    backward = _b1_sha(
        tmp_path, pipeline.materialize_manual_review_decisions(list(reversed(queue)), asset), "q_b")
    assert forward != backward, "改变 review_queue 顺序后 B1 没变，说明输出顺序另有来源"


# ------------------------------------------------------------ source_index 来自队列


def test_source_index_is_recovered_from_the_queue(tmp_path, v02):
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue))
    decisions = pipeline.materialize_manual_review_decisions(queue, asset)
    assert [d["source_index"] for d in decisions] == [e["source_index"] for e in queue]


def test_materialized_shape_matches_the_frozen_field_list(tmp_path, v02):
    """输出字段集合冻结。B1 的 JSON 是**键序敏感**的，少一个字段或多一个字段都改变字节。"""
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue))
    got = pipeline.materialize_manual_review_decisions(queue, asset)[0]
    assert list(got) == [
        "record_uid", "source_index", "character_name", "review_priority", "review_type",
        "original_classification_category", "original_classification_confidence",
        "classification_method", "classification_decision", "final_classification_category",
        "classification_note", "original_quality_status", "quality_review_flags",
        "quality_decision", "quality_note", "domain_metadata", "annotation_score",
        "query", "reference_answer", "model_response", "character_profile",
        "reviewer", "review_basis",
    ]


def test_reviewer_and_basis_come_from_the_asset(tmp_path, v02):
    """`reviewer` / `review_basis` 是审核出处，不是代码常量。"""
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue))
    got = pipeline.materialize_manual_review_decisions(queue, asset)[0]
    assert got["reviewer"] == "SYNTHETIC_REVIEWER"
    assert got["review_basis"] == "合成测试用审核依据说明。"


def test_final_category_is_derived_by_code_not_stored_in_the_asset(tmp_path, v02):
    """资产只存裁决，`final_classification_category` 由代码推导。

    与第一簇同一条分工：**资产负责判断，代码负责形状与推导**。
    """
    queue = v02["review_queue"]
    uid = queue[0]["record_uid"]
    asset = _write_asset(tmp_path, _asset_payload(queue, {(uid, "classification"): "celebrity"}))
    decisions = pipeline.materialize_manual_review_decisions(queue, asset)
    by_uid = {d["record_uid"]: d for d in decisions}
    assert by_uid[uid]["final_classification_category"] == "celebrity"
    other = queue[1]["record_uid"]
    assert by_uid[other]["classification_decision"] == "keep_existing"
    assert by_uid[other]["final_classification_category"] == queue[1]["classification_category"]


# ------------------------------------------------------------ 范围必须精确对应


def test_missing_task_for_a_queued_record_fails_fast(tmp_path, v02):
    """队列里有、资产里缺 —— 不得按默认放行。"""
    queue = v02["review_queue"]
    payload = _asset_payload(queue)
    payload["entries"] = [e for e in payload["entries"]
                          if not (e["record_uid"] == queue[0]["record_uid"]
                                  and e["task_type"] == "quality")]
    asset = _write_asset(tmp_path, payload, "missing.json")
    with pytest.raises(PrivateAssetError) as exc:
        pipeline.materialize_manual_review_decisions(queue, asset)
    assert "quality" in str(exc.value)


def test_asset_entry_for_an_unqueued_record_fails_fast(tmp_path, v02):
    """资产里有、队列里没有 —— 同样 fail-fast。

    这正是索引表积累出 3 条死条目的那种情况：旧实现只做单向查表，
    多余条目永远不会被发现。
    """
    queue = v02["review_queue"]
    payload = _asset_payload(queue)
    payload["entries"] += [
        {"record_uid": "ffffffffffff", "task_type": "quality",
         "decision": "rejected", "note": NOTE_SENTINEL},
        {"record_uid": "ffffffffffff", "task_type": "classification",
         "decision": "keep_existing", "note": NOTE_SENTINEL},
    ]
    asset = _write_asset(tmp_path, payload, "extra.json")
    with pytest.raises(PrivateAssetError):
        pipeline.materialize_manual_review_decisions(queue, asset)


def test_scope_mismatch_error_reports_counts_only(tmp_path, v02):
    """范围不符的错误消息：只出现计数与 task_type。"""
    queue = v02["review_queue"]
    payload = _asset_payload(queue)
    payload["entries"] = payload["entries"][:2]
    asset = _write_asset(tmp_path, payload, "scope.json")
    with pytest.raises(PrivateAssetError) as exc:
        pipeline.materialize_manual_review_decisions(queue, asset)
    msg = str(exc.value)
    for sentinel in (NOTE_SENTINEL, PROFILE_SENTINEL, QUERY_SENTINEL, RESPONSE_SENTINEL):
        assert sentinel not in msg, f"范围错误消息泄漏了正文：{msg[-400:]}"
    assert queue[0]["record_uid"] not in msg


def test_empty_queue_requires_an_empty_asset(tmp_path, v02):
    """空队列 + 非空资产 = 范围不符，不是"没有需要审核的记录，忽略即可"。"""
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue), "nonempty.json")
    with pytest.raises(PrivateAssetError):
        pipeline.materialize_manual_review_decisions([], asset)


# ------------------------------------------------------------ B2：应用与顺序无关


def test_build_v10_is_invariant_under_decision_list_order(tmp_path, v02):
    """决定列表正序 / 倒序 → `all_reviewed_records.json` 逐字节相同。

    `build_v10()` 先建 `decision_map` 再逐记录应用，因此**语义上**不该依赖 list 顺序。
    这条把"不该"变成"已证"。
    """
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue))
    decisions = pipeline.materialize_manual_review_decisions(queue, asset)

    forward = pipeline.build_v10(copy.deepcopy(v02), list(decisions), asset=asset)
    backward = pipeline.build_v10(copy.deepcopy(v02), list(reversed(decisions)), asset=asset)

    a = _b1_sha(tmp_path, forward["records"], "b2_f")
    b = _b1_sha(tmp_path, backward["records"], "b2_b")
    assert a == b, "decision list 顺序改变了 all_reviewed_records 字节"


def test_shuffling_the_asset_does_not_change_b2_bytes(tmp_path, v02):
    """资产顺序 → B2 也必须不变（经由 B1 的 canonical order 传递）。"""
    queue = v02["review_queue"]
    base = _asset_payload(queue)
    shas = []
    for name, ents in (("f", base["entries"]), ("r", list(reversed(base["entries"])))):
        asset = _write_asset(tmp_path, dict(base, entries=ents), f"b2a_{name}.json")
        decisions = pipeline.materialize_manual_review_decisions(queue, asset)
        built = pipeline.build_v10(copy.deepcopy(v02), decisions, asset=asset)
        shas.append(_b1_sha(tmp_path, built["records"], f"b2s_{name}"))
    assert shas[0] == shas[1]


# ------------------------------------------------------------ 注入而非自行加载


def test_materializer_never_loads_the_asset_itself(tmp_path, v02, monkeypatch):
    """materializer 只消费注入的资产对象，**不碰路径**。"""
    queue = v02["review_queue"]
    asset = _write_asset(tmp_path, _asset_payload(queue))

    def boom(*a, **k):
        raise AssertionError("materialize 不得自行加载私有资产，必须由上层注入")

    monkeypatch.setattr(
        "evaluation.characterbench.preprocessing.private_assets."
        "load_manual_review_decision_asset", boom)
    pipeline.materialize_manual_review_decisions(queue, asset)


def test_materializer_requires_an_explicit_asset(v02):
    with pytest.raises(TypeError):
        pipeline.materialize_manual_review_decisions(v02["review_queue"])  # type: ignore[call-arg]
