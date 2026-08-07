"""人工审核决定资产的 loader 与稳定键（`#6A` 第二簇）。

## 稳定键从 `source_index` 换成 `(record_uid, task_type)`

旧实现用**数据集里的行号**当身份：

```python
index = int(entry["source_index"])
if index in MANUAL_QUALITY_REJECT_BY_INDEX: ...
```

行号是**位置**不是身份。实测证据：三张索引表共 42 条，其中 **3 条指向的记录不在当前
审核队列里**（`MANUAL_QUALITY_REJECT_BY_INDEX` 的 46/220，`MANUAL_CATEGORY_OVERRIDE_BY_INDEX`
的 50——那是它唯一一条，整张表对当前产物零影响）。索引表在上游数据变动后会安静地
指向空处或指向**别的记录**，而两种情况都没有任何信号。

`record_uid` 是记录内容派生的身份，`task_type` 区分同一记录上的两项独立裁决
（质量 / 分类）。两者合起来才是稳定键。

## 资产里不存在 `source_index`

不是"保留但不信任"，是**根本不接受**：entry 出现 `source_index` 直接 fail-fast。
输出里仍需要的 `source_index` 由 materializer 从**当前 review_queue** 取回。
这样"代码表面新增 record_uid、内部仍按 index 匹配"这条退路在结构上就不存在。

## 两层摘要，各管一件事

- `decision_fingerprint` —— `(record_uid, task_type, decision)`，**只覆盖裁决本身**。
  它变了说明有人改了判断结果。
- `payload_sha256` —— 覆盖包括 note 正文在内的整份资产。note 改写不改变语义、
  但会改变 B1 字节，所以必须被某个摘要盯住，只是不该由前者盯。

## 报告纪律

错误消息只允许出现：字段名 / `task_type` / 计数 / **稳定键的摘要**。
不出现 `record_uid` 原文、note 正文、角色名、query、response、profile。

> 键摘要不是对持有资产者的保密手段——他们本来就有 uid。它的作用是让原始记录标识
> 不流进日志、CI 输出与异常上报。
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_DECISION_VALUES,
    DECISION_TASK_TYPES,
    MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
    QUALITY_DECISION_VALUES,
    ManualReviewDecision,
    PrivateAssetError,
    decision_fingerprint,
    load_manual_review_decision_asset,
    manual_review_decision_payload_sha256,
)

UID_A = "aaaaaaaaaaaa"
UID_B = "bbbbbbbbbbbb"

#: 决定 note 里塞哨兵。真实资产的 note 含角色名（实测：被拒条目的理由里直接出现
#: 角色名与作品名），所以 note 正文一旦进异常消息就是私有资产泄漏。
NOTE_SENTINEL = "SENTINEL_NOTE_MUST_NOT_LEAK"


def _entry(uid: str, task: str, decision: str, note: str = NOTE_SENTINEL) -> dict:
    return {"record_uid": uid, "task_type": task, "decision": decision, "note": note}


def _payload(entries: list[dict] | None = None, **over) -> dict:
    base = {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "test-0.1",
        "reviewer": "SYNTHETIC_REVIEWER",
        "review_basis": "合成测试用审核依据说明。",
        "entries": entries if entries is not None else [
            _entry(UID_A, "quality", "approved"),
            _entry(UID_A, "classification", "keep_existing"),
            _entry(UID_B, "quality", "rejected"),
            _entry(UID_B, "classification", "fictional_character"),
        ],
    }
    base.update(over)
    return base


def _write(tmp_path: Path, payload: dict, name: str = "decisions.json") -> Path:
    """写盘前补 `payload_sha256`。

    **在写盘这一层封装，不在构造那一层**：很多用例先造一份合法资产、再故意破坏它，
    若在构造时算摘要，破坏动作会连带让摘要失配，失败原因就从"字段非法"变成
    "摘要不符"，测的东西被悄悄换掉了。显式设过 `payload_sha256` 的用例保持原值。
    """
    p = tmp_path / name
    payload = dict(payload)
    payload.setdefault("payload_sha256", manual_review_decision_payload_sha256(payload))
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _load(tmp_path: Path, payload: dict, name: str = "decisions.json"):
    return load_manual_review_decision_asset(_write(tmp_path, payload, name))


def _expect_error(tmp_path: Path, payload: dict, name: str = "bad.json") -> str:
    with pytest.raises(PrivateAssetError) as exc:
        _load(tmp_path, payload, name)
    return str(exc.value)


# ------------------------------------------------------------ 稳定键


def test_lookup_requires_both_record_uid_and_task_type(tmp_path):
    """同一 `record_uid` 上的两项裁决必须能分别取到，且**只能**用两段键取。"""
    asset = _load(tmp_path, _payload())
    assert asset.decision(UID_A, "quality").decision == "approved"
    assert asset.decision(UID_A, "classification").decision == "keep_existing"
    assert asset.decision(UID_B, "quality").decision == "rejected"
    assert asset.decision(UID_B, "classification").decision == "fictional_character"


def test_missing_task_for_a_known_record_fails_fast(tmp_path):
    """记录在资产里、但缺这项 task —— 不得回退成"没有决定就按默认"。

    退回默认正是 `default_manual_review_decisions()` 的行为，也正是本簇要消灭的东西。
    """
    asset = _load(tmp_path, _payload([_entry(UID_A, "quality", "approved")]))
    with pytest.raises(PrivateAssetError):
        asset.decision(UID_A, "classification")


def test_unknown_record_uid_fails_fast(tmp_path):
    asset = _load(tmp_path, _payload())
    with pytest.raises(PrivateAssetError):
        asset.decision("cccccccccccc", "quality")


def test_lookup_error_does_not_echo_the_raw_uid(tmp_path):
    """查不到时也不许把 uid 原文拼进消息。"""
    asset = _load(tmp_path, _payload())
    with pytest.raises(PrivateAssetError) as exc:
        asset.decision("cccccccccccc", "quality")
    assert "cccccccccccc" not in str(exc.value)


# ------------------------------------------------------------ source_index 反向证明


def test_source_index_is_rejected_as_an_asset_field(tmp_path):
    """**资产不接受 `source_index`。**

    这是"迁移是否真的完成"的判据。若 schema 仍容忍它，实现完全可以一边声明
    `record_uid`、一边继续按 index 匹配，而所有正向测试都会照常通过。
    """
    msg = _expect_error(tmp_path, _payload([
        dict(_entry(UID_A, "quality", "approved"), source_index=11),
        _entry(UID_A, "classification", "keep_existing"),
    ]))
    assert "source_index" in msg


def test_decision_record_has_no_positional_identity_attribute():
    """结构断言：决定对象上不存在任何位置型身份字段。"""
    names = {f.name for f in dataclasses.fields(ManualReviewDecision)}
    assert names == {"record_uid", "task_type", "decision", "note"}
    assert "source_index" not in names
    assert "index" not in names


def test_unknown_entry_fields_are_rejected(tmp_path):
    """未登记字段一律拒绝——`source_index` 只是其中一种。

    宽松接受未知字段会让资产逐渐长出第二套事实来源，而没有任何一步会失败。
    """
    msg = _expect_error(tmp_path, _payload([
        dict(_entry(UID_A, "quality", "approved"), reviewer_mood="happy"),
        _entry(UID_A, "classification", "keep_existing"),
    ]))
    assert "reviewer_mood" in msg


# ------------------------------------------------------------ 重复键


def test_duplicate_stable_key_is_rejected(tmp_path):
    """同一 `(record_uid, task_type)` 出现两次 —— 直接拒绝，不取最后一条。

    "后写覆盖先写"会让两条互相矛盾的人工裁决安静地只剩一条，且没有任何信号
    说明另一条存在过。
    """
    msg = _expect_error(tmp_path, _payload([
        _entry(UID_A, "quality", "approved"),
        _entry(UID_A, "quality", "rejected"),
        _entry(UID_A, "classification", "keep_existing"),
    ]))
    assert "quality" in msg
    assert "1" in msg          # 重复计数


def test_duplicate_error_reports_only_key_digest_not_the_uid(tmp_path):
    """重复键的错误消息：只出现 task_type、计数与**键摘要**。"""
    msg = _expect_error(tmp_path, _payload([
        _entry(UID_A, "quality", "approved"),
        _entry(UID_A, "quality", "rejected"),
    ]))
    assert UID_A not in msg, f"错误消息泄漏了 record_uid：{msg}"
    assert NOTE_SENTINEL not in msg, f"错误消息泄漏了 note 正文：{msg}"


def test_same_record_with_two_task_types_is_not_a_duplicate(tmp_path):
    """反向：一条记录两项 task 是**正常形态**，不能被重复检查误伤。"""
    asset = _load(tmp_path, _payload([
        _entry(UID_A, "quality", "approved"),
        _entry(UID_A, "classification", "keep_existing"),
    ]))
    assert asset.entry_count == 2
    assert asset.record_uids == frozenset({UID_A})


# ------------------------------------------------------------ 取值域


def test_unknown_task_type_is_rejected(tmp_path):
    msg = _expect_error(tmp_path, _payload([_entry(UID_A, "spelling", "approved")]))
    assert "spelling" in msg
    assert "task_type" in msg


@pytest.mark.parametrize("bad", ["approve", "pass", "", "REJECTED"])
def test_unknown_quality_decision_is_rejected(tmp_path, bad):
    msg = _expect_error(tmp_path, _payload([_entry(UID_A, "quality", bad)]), f"q_{bad or 'empty'}.json")
    assert "quality" in msg


@pytest.mark.parametrize("bad", ["keep", "human_reviewed_category", "", "fictional"])
def test_unknown_classification_decision_is_rejected(tmp_path, bad):
    msg = _expect_error(tmp_path, _payload([_entry(UID_A, "classification", bad)]),
                        f"c_{bad or 'empty'}.json")
    assert "classification" in msg


def test_decision_value_domains_agree_with_the_pipeline(tmp_path):
    """**两处定义必须一致。**

    loader 不导入 pipeline（会成环），所以取值域在 `private_assets` 里另有一份。
    两份定义各自漂移时，漏掉的那条正好会是出事的那条——因此显式钉住它们相等，
    而不是靠"记得同步"。
    """
    assert set(CLASSIFICATION_DECISION_VALUES) == {"keep_existing"} | set(pipeline.VALID_CATEGORIES)
    assert set(QUALITY_DECISION_VALUES) == {"approved", "rejected", "not_applicable"}
    assert set(DECISION_TASK_TYPES) == {"quality", "classification"}


# ------------------------------------------------------------ 顺序无语义


def test_entry_order_does_not_change_asset_identity(tmp_path):
    """资产里 entries 的顺序**不是**信息。

    正序 / 倒序 / 稳定置换三份资产必须得到同一个 `payload_sha256` 与
    `decision_fingerprint`。B1 的顺序由 review_queue 决定，不由资产文件的数组顺序决定。
    """
    entries = _payload()["entries"]
    forward = _load(tmp_path, _payload(entries), "f.json")
    backward = _load(tmp_path, _payload(list(reversed(entries))), "b.json")
    rotated = _load(tmp_path, _payload(entries[2:] + entries[:2]), "r.json")

    assert forward.payload_sha256 == backward.payload_sha256 == rotated.payload_sha256
    assert decision_fingerprint(forward) == decision_fingerprint(backward) == decision_fingerprint(rotated)


def test_decision_fingerprint_changes_when_a_verdict_changes(tmp_path):
    entries = _payload()["entries"]
    changed = [dict(e) for e in entries]
    changed[0]["decision"] = "rejected"
    assert decision_fingerprint(_load(tmp_path, _payload(entries), "a.json")) != \
        decision_fingerprint(_load(tmp_path, _payload(changed), "b.json"))


def test_note_only_change_moves_payload_digest_but_not_the_verdict_fingerprint(tmp_path):
    """note 改写：**语义摘要不变，整体摘要变**。

    两个摘要必须分工。只有 `payload_sha256` 时无法区分"改了判断"和"改了措辞"；
    只有 `decision_fingerprint` 时，改写 note 会静默改变 B1 字节而无人察觉。
    """
    entries = _payload()["entries"]
    reworded = [dict(e) for e in entries]
    reworded[0]["note"] = NOTE_SENTINEL + "（措辞调整）"
    a = _load(tmp_path, _payload(entries), "a.json")
    b = _load(tmp_path, _payload(reworded), "b.json")
    assert decision_fingerprint(a) == decision_fingerprint(b)
    assert a.payload_sha256 != b.payload_sha256


# ------------------------------------------------------------ schema 与 fail-fast


def test_missing_asset_fails_fast_without_embedded_fallback(tmp_path):
    with pytest.raises(PrivateAssetError) as exc:
        load_manual_review_decision_asset(tmp_path / "nope.json")
    assert "nope.json" in str(exc.value)


def test_schema_version_mismatch_is_rejected(tmp_path):
    msg = _expect_error(tmp_path, _payload(schema_version="manual_review_decision_asset_v9.9"))
    assert "schema_version" in msg


@pytest.mark.parametrize("field", ["reviewer", "review_basis", "entries"])
def test_required_top_level_fields(tmp_path, field):
    payload = _payload()
    del payload[field]
    assert field in _expect_error(tmp_path, payload, f"top_{field}.json")


@pytest.mark.parametrize("field", ["record_uid", "task_type", "decision", "note"])
def test_required_entry_fields(tmp_path, field):
    entry = _entry(UID_A, "quality", "approved")
    del entry[field]
    assert field in _expect_error(tmp_path, _payload([entry]), f"e_{field}.json")


def test_entries_must_be_a_list_of_objects(tmp_path):
    assert "entries" in _expect_error(tmp_path, _payload(entries={"a": 1}), "not_list.json")
    assert "entries" in _expect_error(tmp_path, _payload(["not-an-object"]), "not_obj.json")


def test_corrupt_json_is_rejected_without_echoing_content(tmp_path):
    p = tmp_path / "corrupt.json"
    p.write_text('{"entries": [{"note": "' + NOTE_SENTINEL + '"', encoding="utf-8")
    with pytest.raises(PrivateAssetError) as exc:
        load_manual_review_decision_asset(p)
    assert NOTE_SENTINEL not in str(exc.value)


def test_declared_payload_sha256_must_match(tmp_path):
    payload = _payload(payload_sha256="0" * 64)
    assert "payload_sha256" in _expect_error(tmp_path, payload, "digest.json")


def test_payload_digest_excludes_itself(tmp_path):
    """声明值与计算值一致时才可加载——摘要**排除自身字段**，否则不存在能成立的取值。"""
    payload = _payload()
    truth = _load(tmp_path, payload, "truth.json").payload_sha256
    payload["payload_sha256"] = truth
    assert _load(tmp_path, payload, "sealed.json").payload_sha256 == truth


# ------------------------------------------------------------ 泄漏总闸


@pytest.mark.parametrize("broken,name", [
    (_payload(schema_version="x"), "v"),
    (_payload([_entry(UID_A, "spelling", "approved")]), "t"),
    (_payload([_entry(UID_A, "quality", "approve")]), "d"),
    (_payload([_entry(UID_A, "quality", "approved"), _entry(UID_A, "quality", "rejected")]), "dup"),
    (_payload([dict(_entry(UID_A, "quality", "approved"), source_index=11)]), "si"),
    (_payload(payload_sha256="0" * 64), "sha"),
])
def test_no_failure_path_leaks_note_text_or_uid(tmp_path, broken, name):
    """**六条失败路径统一过一遍泄漏闸。**

    单独给某一条写不泄漏断言挡不住新增第七条。这里把「所有失败路径」当成一个整体来钉。
    """
    msg = _expect_error(tmp_path, broken, f"leak_{name}.json")
    assert NOTE_SENTINEL not in msg, f"{name}: note 正文进了异常消息"
    assert UID_A not in msg, f"{name}: record_uid 原文进了异常消息"
