"""CLI stage 合同：`baseline` / `apply-decisions`（`#6B-3b`）。

## 合同

```text
不传 --stage              → baseline           只需词表        只产 v0.3
--stage baseline          → 同上
--stage apply-decisions   → 词表 + 决定资产                    产 v0.3 + v1.2
--stage reviewed          → **不再是正式 stage**
```

`#6` 的验收写的是「CLI 显式区分 `baseline` 与 `apply-decisions`；**默认只生成规则
基线**」，而 `#6A` 留下的是 `reviewed` 且默认 `reviewed`。**那条测试是迁移期的行为
快照，不是比最终验收更高一级的永久合同**，因此本步按验收改代码，不修订验收去迁就
旧行为。

默认改成 baseline 的实质理由：产出 reviewed 需要私有决定资产，而默认要求一份大多数
环境（全新 clone、CI）都没有的文件，等于让裸调用必然失败。让最小、无私有依赖的那条
链做默认。

**不保留 `reviewed` 隐式别名。** 仓库要建立的是 `baseline` / `apply-decisions` 这两个
语义名字；继续悄悄接受 `reviewed` 会让验收「表面完成」而 CLI 实际存在第三套历史语言。
将来若确有外部脚本需要兼容，应单独做一条显式的 deprecated alias 合同并登记移除版本。

## fail-fast 必须早于**任何**写盘

原顺序是：

```text
load asset → build v0.3 → scope check → export v0.3 → materialize → build v1.2 → export v1.2
                                        ^^^^^^^^^^^ 已写盘
```

于是 `build_v10()` 之后才发现的问题（例如 provenance 缺字段）会留下一份孤立的 v0.3。
仓库已在 scope mismatch 上禁止半套产物，这里保持同一原则：

```text
load → build v0.3 → scope check → materialize → build v1.2 → provenance check
     → export v0.3 → export v1.2
```

> **保证的边界要说准。** 这条重排保证的是「**校验**失败不留下任何产物」，**不是**
> 「永不产生半套产物」——`export_v10()` 中途的 I/O 错误仍可能留下已写好的 v0.3。
> 写盘原子性需要另一套机制，不在本步范围内，也不该被这条测试冒充。

## provenance 校验为什么要在 `main()` 里单独调一次

`export_v10()` 里已有 `_assert_processing_version`，且有测试钉住"断言必须在写盘之前"。
但**只放在那里没用**：新顺序下 `export_v02()` 先跑，等 `export_v10()` 的出口断言才失败
时，v0.3 已经落地。所以校验必须是 `main()` 中一次独立的、早于所有 export 的调用，
同时保留发布出口那一层——正是 `#39` 立的三层模式（中间结构不带、两条链各自赋值、
发布出口再断言一次）。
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

# 测试自带一份冻结，再与生产声明交叉核对。只 import 生产常量再断言"CLI 符合它"，
# 两边会一起漂移——改了声明测试自动跟着变绿，等于没有断言。
EXPECTED_STAGE_CHOICES = ("baseline", "apply-decisions")
EXPECTED_DEFAULT_STAGE = "baseline"
RETIRED_STAGE_NAME = "reviewed"

#: 合成资产的 reviewer。必须与下面那个退役字面量不同，否则本组断言无从证伪。
SYNTHETIC_REVIEWER = "SYNTHETIC_REVIEWER"

#: `processing_report` 里曾经硬编码的 reviewer 字面量。
#:
#: **这是禁用值登记，不是权威来源**——和 `RETIRED_STAGE_NAME` 同一性质。它恰好等于
#: canonical 资产的 reviewer，所以只能在**合成**运行里断言"它不该出现"；对 canonical
#: 数据断言这一条会红，而那个红是错的。
LEGACY_HARDCODED_REVIEWER = "ChatGPT_manual_semantic_review"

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
    data = [{
        "character_name": name,
        "user_name": "合成用户",
        "character_profile": _FACTS if name != "SYN_SHORT" else _FACTS + "（未闭合括号。",
        "messages": {"output": {"query": "请问你的合成设定是什么？",
                                "answer": "合成的参考答案内容。"}},
        "response_messages": {"response": "这是合成的角色回复内容。"},
        "dialogue": _dialogue(name),
        "annotation_score": 4,
    } for name in ("SYN_ONE", "SYN_SHORT", "SYN_TWO")]
    p = tmp_path / "raw.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _lexicon_file(tmp_path: Path) -> Path:
    payload = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "stage-lex-0.1",
        "known_ip_names": [], "known_real_or_historical_names": [], "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }
    payload["payload_sha256"] = classification_lexicon_payload_sha256(payload)
    p = tmp_path / "lex.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _asset_file(tmp_path: Path, queue: list[dict], name: str = "dec.json") -> Path:
    entries = [{"record_uid": e["record_uid"], "task_type": t,
                "decision": "approved" if t == "quality" else "keep_existing",
                "note": "合成裁决说明。"}
               for e in queue for t in DECISION_TASK_TYPES]
    payload = {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "stage-dec-0.1",
        "reviewer": SYNTHETIC_REVIEWER,
        "review_basis": "合成测试用审核依据说明。",
        "entries": entries,
    }
    payload["payload_sha256"] = manual_review_decision_payload_sha256(payload)
    p = tmp_path / name
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _argv(tmp_path: Path, *extra: str, out: str = "out",
          decisions: str | None = None) -> list[str]:
    argv = ["--input", str(_raw_input(tmp_path)),
            "--output-root", str(tmp_path / out),
            "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(_lexicon_file(tmp_path))]
    if decisions is not None:
        argv += ["--manual-review-decisions", decisions]
    return argv + list(extra)


def _run(tmp_path: Path, *extra: str, out: str = "out", decisions: str | None = None,
         expect_ok: bool = True):
    proc = subprocess.run(
        [sys.executable, "-m",
         "evaluation.characterbench.preprocessing.characterbench_pipeline",
         *_argv(tmp_path, *extra, out=out, decisions=decisions)],
        cwd=str(_REPO), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if expect_ok:
        assert proc.returncode == 0, proc.stderr[-2000:]
    else:
        assert proc.returncode != 0, "预期失败但退出码为 0"
    return proc


def _queue(tmp_path: Path) -> list[dict]:
    """先跑一次 baseline，用**真实产出的队列**造资产，不在测试里另算一份。"""
    _run(tmp_path, "--stage", "baseline", out="probe")
    q = json.loads((tmp_path / "probe" / "v0.3"
                    / "characterbench_review_queue.json").read_text(encoding="utf-8"))
    assert q, "合成 fixture 前提失效：review_queue 为空，覆盖不到决定资产路径"
    return q


def _asset_object(tmp_path: Path):
    """最小合法资产对象。本条只关心 export 出口的 provenance guard，裁决内容无关。"""
    from evaluation.characterbench.preprocessing.private_assets import (
        load_manual_review_decision_asset)
    payload = {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "exit-guard-0.1",
        "reviewer": SYNTHETIC_REVIEWER,
        "review_basis": "合成测试用审核依据说明。",
        "entries": [{"record_uid": "SYN", "task_type": t,
                     "decision": "approved" if t == "quality" else "keep_existing",
                     "note": "合成裁决说明。"} for t in DECISION_TASK_TYPES],
    }
    payload["payload_sha256"] = manual_review_decision_payload_sha256(payload)
    p = tmp_path / "exit_guard_asset.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_manual_review_decision_asset(p)


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


# ------------------------------------------------------------ 1 · stage 词汇


def test_stage_vocabulary_matches_the_frozen_contract():
    """`baseline` / `apply-decisions` 两个名字，默认 `baseline`。"""
    assert pipeline.STAGE_CHOICES == EXPECTED_STAGE_CHOICES
    assert pipeline.DEFAULT_STAGE == EXPECTED_DEFAULT_STAGE
    assert RETIRED_STAGE_NAME not in pipeline.STAGE_CHOICES, (
        "`reviewed` 不得继续作为正式 stage —— 保留它会让验收「表面完成」"
        "而 CLI 实际存在第三套历史语言")


def test_retired_stage_name_is_rejected(tmp_path):
    """`--stage reviewed` 必须失败，**不是**静默当成 apply-decisions。

    悄悄接受旧名等于同时维护两套语言，而只有一套被文档化。
    """
    proc = _run(tmp_path, "--stage", RETIRED_STAGE_NAME, out="retired", expect_ok=False)
    assert not (tmp_path / "retired").exists(), "被拒绝的 stage 不得产出任何东西"
    assert RETIRED_STAGE_NAME in (proc.stderr + proc.stdout)


# --------------------------------------------------- 2 · 默认不碰私有决定资产


def test_default_run_never_reads_the_decision_asset(tmp_path, monkeypatch):
    """**不传 `--stage` 时成功产出 v0.3，且加载器一次都没被调用。**

    早先的写法是把 `--manual-review-decisions` 指向一个不存在的路径再看命令是否成功；
    那条路现在被"决定文件参数不得被静默忽略"这条合同关掉了——传了该参数就必须响亮
    失败。所以改用更强的证明：**数加载器调用次数**。

    "默认能跑通"本身不够：canonical 默认路径在持有真实资产的机器上是存在的，那样的
    绿证明不了"没有读取"。调用计数为 0 才证明得了。
    """
    calls: list[str] = []
    monkeypatch.setattr(pipeline, "load_manual_review_decision_asset",
                        lambda path: calls.append(str(path)))
    pipeline.main(_argv(tmp_path, out="dflt"))
    assert calls == [], f"默认阶段读取了决定资产：{calls}"
    assert (tmp_path / "dflt" / "v0.3" / "all_processed_records.json").is_file()
    assert not (tmp_path / "dflt" / pipeline.A1_REVIEWED_DIRNAME).exists(), \
        "默认阶段不得产出 reviewed 产物"


def test_explicit_baseline_matches_the_default(tmp_path):
    """显式 `--stage baseline` 与不传 `--stage` 产出**逐字节相同**。"""
    _run(tmp_path, out="a")
    _run(tmp_path, "--stage", "baseline", out="b")
    assert _files(tmp_path / "a") == _files(tmp_path / "b")


# ------------------------------------------------------- 3 · apply-decisions


def test_apply_decisions_requires_the_asset(tmp_path):
    """资产缺失即失败，且失败必须来自**资产加载**而不是更早的一层。

    这条在 RED 阶段曾经「误绿」：那时 `apply-decisions` 还不是合法 choice，argparse
    先一步拒绝，于是「失败且不产出」碰巧成立。断言失败原因不是 `invalid choice`，
    以后就不会再因为更早的错误而误绿。
    """
    proc = _run(tmp_path, "--stage", "apply-decisions", out="need",
                decisions=str(tmp_path / "absent.json"), expect_ok=False)
    blob = proc.stderr + proc.stdout
    assert "invalid choice" not in blob, f"失败发生在 argparse 层，没测到资产加载：{blob[-400:]}"
    assert "absent.json" in blob, "错误信息应指出缺失的资产路径"
    assert not (tmp_path / "need").exists(), "资产缺失时不得留下任何产物"


def test_apply_decisions_produces_both_versions(tmp_path):
    asset = _asset_file(tmp_path, _queue(tmp_path))
    _run(tmp_path, "--stage", "apply-decisions", out="both", decisions=str(asset))
    assert (tmp_path / "both" / "v0.3" / "all_processed_records.json").is_file()
    assert (tmp_path / "both" / pipeline.A1_REVIEWED_DIRNAME
            / "all_reviewed_records.json").is_file()


def test_baseline_v03_is_byte_identical_under_both_stages(tmp_path):
    """**重排不得改变 v0.3 的任何字节。**

    `export_v02()` 从"build 之后立刻写"挪到"两条链都构建并校验之后再写"，
    v0.3 的内容不该因此变化——这条把"不该"变成"已证"，且不需要真实数据。
    """
    asset = _asset_file(tmp_path, _queue(tmp_path))
    _run(tmp_path, "--stage", "baseline", out="only")
    _run(tmp_path, "--stage", "apply-decisions", out="full", decisions=str(asset))
    assert _files(tmp_path / "only" / "v0.3") == _files(tmp_path / "full" / "v0.3")


# --------------------------------------------- 4 · 校验失败不留下任何产物


def test_scope_mismatch_leaves_neither_version(tmp_path):
    """范围不符 → v0.3 与 v1.2 **都**不得存在。

    原测试只查 v0.3；两个都查才覆盖"先写一个再失败"的全部形态。
    """
    truncated = _asset_file(tmp_path, _queue(tmp_path)[:1], "short.json")
    proc = _run(tmp_path, "--stage", "apply-decisions", out="scoped",
                decisions=str(truncated), expect_ok=False)
    assert "invalid choice" not in (proc.stderr + proc.stdout), \
        "失败发生在 argparse 层，没测到范围核对"
    assert not (tmp_path / "scoped" / "v0.3").exists()
    assert not (tmp_path / "scoped" / pipeline.A1_REVIEWED_DIRNAME).exists()


def test_incomplete_provenance_fails_before_anything_is_written(tmp_path, monkeypatch):
    """provenance 缺字段 → **一个文件都不产出**，包括 v0.3。

    这是重排真正要买到的东西：`build_v10()` 之后才发现的问题，原顺序下会留下一份
    孤立的 v0.3；事后无人能从目录状态判断它是本次成功产出的还是上次失败残留的。

    注入方式是让 `_review_provenance()` 少返回一个键——模拟"未来某个改动漏填字段"，
    而不是构造一份非法资产（那条路已被资产加载器挡住，测不到本步新增的这层）。
    """
    asset = _asset_file(tmp_path, _queue(tmp_path))
    real = pipeline._review_provenance
    monkeypatch.setattr(pipeline, "_review_provenance",
                        lambda a: {k: v for k, v in real(a).items() if k != "decision_source"})

    out = tmp_path / "broken"
    with pytest.raises(ValueError, match="review_provenance"):
        pipeline.main(_argv(tmp_path, "--stage", "apply-decisions",
                            out="broken", decisions=str(asset)))
    assert not out.exists() or not any(out.rglob("*")), (
        "provenance 校验失败后磁盘上仍有产物；校验必须早于**任何** export")


def test_provenance_guard_also_runs_at_the_release_exit(tmp_path):
    """发布出口保留同一条断言——三层里的最后一层，防止绕过 `main()` 的调用方。

    **必须真的调用 `export_v10()`**，不能只调 `_assert_review_provenance()`。后者只
    证明"这个函数会抛"，不证明"export 路径上挂着它"——有人把那行从 `export_v10()`
    删掉，生产合同已经坏了而测试仍然全绿。这正是 `#55` / `#56` 一路在防的
    「测试看似存在、实际没钉住调用路径」。

    `processing_version` 故意给对：否则版本断言会先炸，本条又会因为更早的错误而误绿。
    guard 在 `mkdir()` 之前跑，所以 fixture 不需要完整到能真正导出。
    """
    records = [{"processing_metadata": {
        "processing_version": pipeline.A1_REVIEWED_VERSION,
        "manual_review": {"status": "approved"},
        "review_provenance": {"schema_version": "x"}}}]
    out = tmp_path / "exit"
    with pytest.raises(ValueError, match="review_provenance"):
        pipeline.export_v10({"records": records}, out, tmp_path / "src.json",
                            asset=_asset_object(tmp_path))
    assert not out.exists(), "断言必须早于 mkdir()，否则失败也会留下目录"


# ------------------------------------- 5 · report 的 reviewer 来自资产而非字面量


def test_report_reviewer_comes_from_the_decision_asset(tmp_path):
    """**`processing_report` 的 reviewer 必须取自被加载的决定资产。**

    修的是一处由变异测试暴露的 correctness bug：记录流认 `asset.reviewer`，而
    report 认一个硬编码字面量——同一次审核，同一份文件，两个权威。用非 canonical
    资产跑时，报告会声称一个从未参与过这次审核的 reviewer。

    只在**合成**运行里断言退役字面量不出现：它恰好等于 canonical 资产的 reviewer，
    对真实数据断言这一条会得到一个错误的红。
    """
    asset = _asset_file(tmp_path, _queue(tmp_path))
    _run(tmp_path, "--stage", "apply-decisions", out="rep", decisions=str(asset))
    report = json.loads((tmp_path / "rep" / pipeline.A1_REVIEWED_DIRNAME
                         / "processing_report.json").read_text(encoding="utf-8"))
    assert report["manual_review"]["reviewer"] == SYNTHETIC_REVIEWER, (
        "report 的 reviewer 没有跟随注入的资产；它又变回了第二权威")
    assert LEGACY_HARDCODED_REVIEWER not in json.dumps(report, ensure_ascii=False), (
        "退役的硬编码 reviewer 字面量又出现在报告里")


# ------------------------------- 6 · preflight 覆盖两条链的全部发布断言


def test_bad_reviewed_version_leaves_no_artifacts(tmp_path, monkeypatch):
    """v1.2 版本号错 → **v0.3 也不得写出**。

    只前置 provenance 是不够的：`processing_version` 若只留在 export 出口，
    `export_v02()` 会先成功、`export_v10()` 才失败，仍然留下孤立的 v0.3。
    实测确认过这个缺口，本条把它钉住。
    """
    asset = _asset_file(tmp_path, _queue(tmp_path))
    real = pipeline.build_v10

    def wrong_version(*a, **k):
        result = real(*a, **k)
        result["records"][0]["processing_metadata"]["processing_version"] = "9.9.9"
        return result

    monkeypatch.setattr(pipeline, "build_v10", wrong_version)
    out = tmp_path / "verfail"
    with pytest.raises(ValueError, match="processing_version"):
        pipeline.main(_argv(tmp_path, "--stage", "apply-decisions",
                            out="verfail", decisions=str(asset)))
    assert not out.exists() or not any(out.rglob("*")), \
        "版本断言失败后仍写出了产物；两条链的发布断言都必须早于任何 export"


def test_validation_failure_writes_nothing_but_does_not_clean_the_output_root(tmp_path):
    """**边界：本次运行零写入 ≠ output root 为空。**

    复用一个已含旧产物的目录时，那些旧文件当然还在——校验失败只保证"本次运行没写
    任何东西"，不保证目录被清空。把这条写成测试，免得正文把 zero-writes 误述成
    "directory must be empty"。
    """
    truncated = _asset_file(tmp_path, _queue(tmp_path)[:1], "short.json")
    out = tmp_path / "reused"
    (out / "v0.3").mkdir(parents=True)
    sentinel = out / "v0.3" / "previous_run.json"
    sentinel.write_bytes(b'{"from": "an earlier run"}')

    _run(tmp_path, "--stage", "apply-decisions", out="reused",
         decisions=str(truncated), expect_ok=False)

    assert sentinel.read_bytes() == b'{"from": "an earlier run"}', "已存在的文件被改动了"
    assert sorted(p.name for p in (out / "v0.3").iterdir()) == ["previous_run.json"], \
        "本次运行不该向 output root 写入任何新文件"


# --------------------------- 7 · 决定文件参数不得被静默忽略


def test_decision_path_under_baseline_fails_loudly(tmp_path):
    """写了 `--manual-review-decisions` 却没写 `--stage apply-decisions` → **响亮失败**。

    与"不给 `reviewed` 留隐式别名"同一条原则：不维护一套没被文档化的隐藏行为。

    静默降级比 breaking change 更危险——`#6A` 时代恰好存在"不写 `--stage`、只传决定
    文件"这种调用方式；若默认 baseline 把该参数无声忽略，同一条旧命令会 exit 0、
    决定文件完全没被使用、只产 baseline，而调用者以为自己拿到了 reviewed 产物。
    """
    proc = _run(tmp_path, decisions=str(tmp_path / "whatever.json"),
                out="silent", expect_ok=False)
    assert not (tmp_path / "silent").exists(), "被拒绝的命令不得产出任何东西"
    assert "--manual-review-decisions" in (proc.stderr + proc.stdout)


def test_apply_decisions_falls_back_to_the_canonical_default_path(tmp_path, monkeypatch):
    """省略路径时仍解析 canonical 默认位置——默认值只是移出 argparse，没有消失。"""
    seen: list[str] = []

    def spy(path):
        seen.append(str(path))
        raise AssertionError("stop-after-resolve")

    monkeypatch.setattr(pipeline, "load_manual_review_decision_asset", spy)
    with pytest.raises(AssertionError, match="stop-after-resolve"):
        pipeline.main(_argv(tmp_path, "--stage", "apply-decisions", out="canon"))
    assert seen == [str(pipeline.DEFAULT_MANUAL_REVIEW_DECISIONS_PATH)]
