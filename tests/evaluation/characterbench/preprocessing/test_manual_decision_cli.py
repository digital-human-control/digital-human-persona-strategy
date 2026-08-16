"""决定资产的 CLI 面与阶段依赖（`#6A` 第二簇）。

## 两个阶段的依赖不同，这条必须显式钉住

```text
--stage baseline   词表          → v0.3          （**不需要**决定资产）
--stage apply-decisions  词表 + 决定  → v0.3 + v1.2  （缺资产即失败）
```

baseline 的构建与发布**不依赖**人工决定资产；apply-decisions 则必须在**任何产物写盘
之前**加载并验证它。把决定资产做成整条 A1 流水线的无条件启动依赖是错的——只想跑基线
的人会被一份与他无关的私有文件挡住；而一旦要产出 v1.2，它就是硬依赖。

> 这段在 `#6B-3b` 之前写的是「`all_processed_records.json` 在任何人工决定被读取之前
> 就已写盘」。那在当时为真，`#6B-3b` 把 export 全部挪到两条链构建并校验之后，它就
> 变成了假话。**执行顺序变了，解释顺序的文字必须同一个 PR 里跟着改**，否则留下的是
> 一条描述不存在行为的说明。

## 失败必须发生在写盘之前

范围不符时若先写出 v0.3 再报错，磁盘上会留下**半套产物**——事后没人能从目录状态判断
那份 v0.3 是"这次成功产出的"还是"上次失败留下的"。所以范围核对与全部发布断言都排在
任何 `export_*()` 之前。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import (
    BOT_ADAPTER,
    BOT_SOURCE_ID,
    materialize_source_views,
)

import json
import subprocess
import sys
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_LEXICON_SCHEMA_VERSION,
    DECISION_TASK_TYPES,
    MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
    OVERRIDE_GROUPS,
    classification_lexicon_payload_sha256,
    manual_review_decision_payload_sha256,
)

_REPO = Path(__file__).resolve().parents[4]

NOTE_SENTINEL = "SENTINEL_CLI_NOTE_MUST_NOT_LEAK"
PROFILE_SENTINEL = "SENTINEL_CLI_PROFILE_MUST_NOT_LEAK"

_FACTS = ("这是一段足够长的合成人物描述文本内容用于通过最短长度门槛检查。"
          "它有第二句同样足够长的合成描述文本内容。"
          "它还有第三句同样足够长的合成描述文本内容。")


def _dialogue(name: str) -> list[dict]:
    turns: list[dict] = []
    for i in range(5):
        turns.append({"speaker": "合成用户", "text": f"这是第{i}轮合成提问。"})
        if i < 4:
            turns.append({"speaker": name, "text": f"这是第{i}轮合成回答。"})
    return turns


def _raw_input(tmp_path: Path) -> Path:
    data = [
        {
            "character_name": name,
            "user_name": "合成用户",
            "character_profile": profile + PROFILE_SENTINEL,
            "messages": {"output": {"query": "请问你的合成设定是什么？",
                                    "answer": "合成的参考答案内容。"}},
            "response_messages": {"response": "这是合成的角色回复内容。"},
            "dialogue": _dialogue(name),
            "annotation_score": 4,
        }
        for name, profile in (
            ("SYN_CLI_PASS", _FACTS),
            ("SYN_CLI_BRACKET", _FACTS + "这里有未闭合的括号（内容。"),
        )
    ]
    p = tmp_path / "raw.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _lexicon_file(tmp_path: Path) -> Path:
    p = tmp_path / "lex.json"
    payload = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "cli-dec-0.1",
        "known_ip_names": [], "known_real_or_historical_names": [], "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }
    payload["payload_sha256"] = classification_lexicon_payload_sha256(payload)
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _asset_file(tmp_path: Path, queue: list[dict], name: str = "asset.json") -> Path:
    entries = [
        {"record_uid": e["record_uid"], "task_type": task,
         "decision": ("approved" if "quality_review" in e["review_type"] else "not_applicable")
         if task == "quality" else "keep_existing",
         "note": NOTE_SENTINEL}
        for e in queue for task in DECISION_TASK_TYPES
    ]
    p = tmp_path / name
    payload = {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "cli-dec-0.1",
        "reviewer": "SYNTHETIC_REVIEWER",
        "review_basis": "合成测试用审核依据说明。",
        "entries": entries,
    }
    payload["payload_sha256"] = manual_review_decision_payload_sha256(payload)
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _run(tmp_path: Path, *extra: str, out: str = "out", expect_ok: bool = True):
    proc = subprocess.run(
        [sys.executable, "-m",
         "evaluation.characterbench.preprocessing.characterbench_pipeline",
         "--input", str(_raw_input(tmp_path)),
         "--output-root", str(tmp_path / out),
         "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(_lexicon_file(tmp_path)), *extra],
        cwd=str(_REPO), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if expect_ok:
        assert proc.returncode == 0, proc.stderr[-2000:]
    else:
        assert proc.returncode != 0, "预期失败但退出码为 0"
    return proc


def _queue_from_baseline(tmp_path: Path) -> list[dict]:
    """先跑一次 baseline，用**真实产出的队列**造资产，而不是在测试里另算一份。"""
    _run(tmp_path, "--stage", "baseline", out="probe")
    queue = json.loads(
        (tmp_path / "probe" / "v0.3" / "characterbench_review_queue.json").read_text(encoding="utf-8"))
    assert queue, "合成 fixture 前提失效：review_queue 为空，无法覆盖决定资产路径"
    return queue


# ---------------------------------------------------------------- 阶段依赖


def test_baseline_stage_needs_no_decision_asset(tmp_path):
    """只跑基线时，决定资产**不是**启动依赖——默认路径指向的私有文件在 CI 上并不存在。"""
    _run(tmp_path, "--stage", "baseline")
    assert (tmp_path / "out" / "v0.3" / "all_processed_records.json").is_file()
    assert not (tmp_path / "out" / "v1.2").exists(), "baseline 阶段不得产出 v1.2"


def test_apply_decisions_stage_fails_fast_without_the_asset(tmp_path):
    """apply-decisions 阶段资产缺失即失败，**不得回退到内嵌决定**。

    这里**显式传一个不存在的路径**，不依赖"本机恰好没有 canonical 资产"。
    早先的写法就是靠后者：在真正持有私有资产的开发机上，它会因为资产存在而
    直接跑通，测试等于什么都没证明——环境变一下就暴露了。
    """
    proc = _run(tmp_path, "--stage", "apply-decisions",
                "--manual-review-decisions", str(tmp_path / "absent.json"),
                expect_ok=False)
    blob = proc.stderr + proc.stdout
    assert "absent.json" in blob
    assert not (tmp_path / "out" / "v0.3").exists(), "资产缺失时不应留下半套产物"


def test_baseline_is_the_default_stage(tmp_path):
    """**不传 `--stage` 时默认是 baseline**（`#6B-3b` 起）。

    改写而不是删除：`#6A` 时这条断言的是默认 reviewed，那是**迁移期的行为快照**，
    不是比 `#6` 验收更高一级的永久合同。验收要求的是「默认只生成规则基线」，
    因为产出 apply-decisions 需要一份大多数环境都没有的私有资产。

    仍然是行为证明而不是读 help 文本：**什么参数都不传**。若默认仍是 apply-decisions，
    命令会去加载 canonical 决定资产——在 CI 上因缺文件而失败，在持有资产的机器上则会
    产出 v1.2。两种环境下这条都能证伪，不依赖"本机恰好没有资产"。

    （不再用"指向不存在的决定文件"那种写法：`#6B-3b` 起，baseline 下传该参数本身就
    是响亮失败，见 `test_cli_stage_contract.py::test_decision_path_under_baseline_fails_loudly`。）
    """
    _run(tmp_path, out="defaulted")
    assert (tmp_path / "defaulted" / "v0.3" / "all_processed_records.json").is_file()
    assert not (tmp_path / "defaulted" / "v1.2").exists()


def test_apply_decisions_with_an_injected_asset_produces_both_versions(tmp_path):
    queue = _queue_from_baseline(tmp_path)
    _run(tmp_path, "--stage", "apply-decisions",
         "--manual-review-decisions", str(_asset_file(tmp_path, queue)))
    assert (tmp_path / "out" / "v0.3" / "all_processed_records.json").is_file()
    assert (tmp_path / "out" / "v1.2" / "all_reviewed_records.json").is_file()
    assert (tmp_path / "out" / "v1.2" / "manual_review_decisions.json").is_file()


# ---------------------------------------------------------------- 失败早于写盘


def test_scope_mismatch_fails_before_anything_is_written(tmp_path):
    """范围不符 → 一个文件都不产出。

    若先写 v0.3 再报错，磁盘上会留下半套产物；事后无法从目录状态判断那份 v0.3
    是本次成功产出的还是上次失败残留的。
    """
    queue = _queue_from_baseline(tmp_path)
    truncated = _asset_file(tmp_path, queue[:1], "short.json")
    proc = _run(tmp_path, "--stage", "apply-decisions",
                "--manual-review-decisions", str(truncated),
                out="scoped", expect_ok=False)
    assert not (tmp_path / "scoped" / "v0.3").exists(), \
        "范围核对必须早于 export_v02()，否则失败会留下半套产物"
    blob = proc.stderr + proc.stdout
    assert NOTE_SENTINEL not in blob
    assert PROFILE_SENTINEL not in blob


def test_cli_error_contains_no_note_or_profile_text(tmp_path):
    """损坏资产：错误里只允许出现路径 / 字段名 / 计数。"""
    queue = _queue_from_baseline(tmp_path)
    bad = _asset_file(tmp_path, queue, "bad.json")
    payload = json.loads(bad.read_text(encoding="utf-8"))
    payload["entries"].append(dict(payload["entries"][0]))       # 重复稳定键
    bad.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    proc = _run(tmp_path, "--stage", "apply-decisions",
                "--manual-review-decisions", str(bad), out="bad", expect_ok=False)
    blob = proc.stderr + proc.stdout
    assert NOTE_SENTINEL not in blob, f"note 正文进了 CLI 输出：{blob[-600:]}"
    assert PROFILE_SENTINEL not in blob, f"profile 正文进了 CLI 输出：{blob[-600:]}"
    assert queue[0]["record_uid"] not in blob, "record_uid 原文进了 CLI 输出"


# ---------------------------------------------------------------- 单次加载与注入


def test_decision_asset_is_loaded_exactly_once(tmp_path, monkeypatch):
    """整个 run 只加载一次资产。

    读两次是一种安静的错误：两次之间文件可能已被改动，而产物记的是哪一份就此不可确定。
    """
    from evaluation.characterbench.preprocessing import private_assets

    queue = _queue_from_baseline(tmp_path)
    asset_path = _asset_file(tmp_path, queue)

    calls: list[Path] = []
    real = private_assets.load_manual_review_decision_asset

    def counting(path):
        calls.append(Path(path))
        return real(path)

    monkeypatch.setattr(private_assets, "load_manual_review_decision_asset", counting)
    monkeypatch.setattr(pipeline, "load_manual_review_decision_asset", counting, raising=False)

    pipeline.main([
        "--input", str(_raw_input(tmp_path)),
        "--output-root", str(tmp_path / "once"),
        "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(_lexicon_file(tmp_path)),
        "--manual-review-decisions", str(asset_path),
        "--stage", "apply-decisions",
    ])
    assert len(calls) == 1, f"决定资产被加载 {len(calls)} 次，应恰好 1 次"
    assert calls[0] == asset_path


def test_materializer_receives_the_same_asset_object(tmp_path, monkeypatch):
    queue = _queue_from_baseline(tmp_path)
    seen: list[object] = []
    real = pipeline.materialize_manual_review_decisions

    def spy(review_queue, asset):
        seen.append(asset)
        return real(review_queue, asset)

    monkeypatch.setattr(pipeline, "materialize_manual_review_decisions", spy)
    pipeline.main([
        "--input", str(_raw_input(tmp_path)),
        "--output-root", str(tmp_path / "same"),
        "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(_lexicon_file(tmp_path)),
        "--manual-review-decisions", str(_asset_file(tmp_path, queue)),
        "--stage", "apply-decisions",
    ])
    assert len(seen) == 1
    assert seen[0].schema_version == MANUAL_REVIEW_DECISION_SCHEMA_VERSION


def test_canonical_default_path_is_a_constant_not_a_read(tmp_path):
    """默认 canonical 路径只是一个 `Path` 常量，**import 时不读它**。"""
    assert isinstance(pipeline.DEFAULT_MANUAL_REVIEW_DECISIONS_PATH, Path)
    assert pipeline.DEFAULT_MANUAL_REVIEW_DECISIONS_PATH.name == "manual_review_decisions_asset.json"
