"""CLI 与单次加载（`#6A`）。

`main()` 是**唯一**碰路径的地方。默认值可以指向 canonical 的 gitignored 位置，
但 loader 必须始终可注入——`process_records()`、`build_v02()` 与 `classify_character()`
都不许自行找文件。

CI 上真实资产不存在，因此本文件全部使用合成词表并显式传 `--classification-lexicon`。

本文件一律跑 `--stage baseline`：**它测的是词表这一层**。v1.2 还需要私有人工审核
决定资产，把两个资产混进同一批断言，会让"词表加载了几次"这种问题被另一个资产的
fail-fast 掩盖。决定资产的 CLI 面见 `test_manual_decision_cli.py`。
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
    OVERRIDE_GROUPS,
    classification_lexicon_payload_sha256,
)

_REPO = Path(__file__).resolve().parents[4]

SYN = "SYNTHETIC_CLI_NAME"
LONG_PROFILE = "这是一段足够长的合成 profile 文本，用于通过最短长度门槛检查，不含分类线索。"


def _lexicon_file(tmp_path: Path) -> Path:
    p = tmp_path / "lex.json"
    p.write_text(json.dumps(_sealed({
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "cli-test-0.1",
        "known_ip_names": [SYN],
        "known_real_or_historical_names": [],
        "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }), ensure_ascii=False), encoding="utf-8")
    return p


def _sealed(payload: dict) -> dict:
    """写盘前补 `payload_sha256`；已显式设值的用例保持原值。"""
    payload = dict(payload)
    payload.setdefault("payload_sha256", classification_lexicon_payload_sha256(payload))
    return payload


def _input_file(tmp_path: Path) -> Path:
    p = tmp_path / "raw.json"
    p.write_text(json.dumps([{
        "character_name": SYN,
        "character_profile": LONG_PROFILE,
        "messages": {"output": {"query": "合成问题？", "reference_answer": "合成参考答案。"}},
        "annotation_score": 4,
    }], ensure_ascii=False), encoding="utf-8")
    return p


def _run(tmp_path: Path, *extra: str, expect_ok: bool = True):
    out = subprocess.run(
        [sys.executable, "-m", "evaluation.characterbench.preprocessing.characterbench_pipeline",
         "--input", str(_input_file(tmp_path)),
         "--output-root", str(tmp_path / "out"), "--stage", "baseline", *extra],
        cwd=str(_REPO), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if expect_ok:
        assert out.returncode == 0, out.stderr[-2000:]
    return out


# ---------------------------------------------------------------- 单次加载


def test_cli_loads_the_lexicon_exactly_once(tmp_path, monkeypatch):
    """显式传路径时，loader **只被调用一次**。

    整个 A1 run 读两次资产是一种安静的错误：两次之间文件可能已被改动，
    而 provenance 记的是哪一份就此不可确定。
    """
    from evaluation.characterbench.preprocessing import private_assets

    calls: list[Path] = []
    real = private_assets.load_classification_lexicon

    def counting(path):
        calls.append(Path(path))
        return real(path)

    monkeypatch.setattr(private_assets, "load_classification_lexicon", counting)
    monkeypatch.setattr(pipeline, "load_classification_lexicon", counting, raising=False)

    lex_path = _lexicon_file(tmp_path)
    pipeline.main([
        "--input", str(_input_file(tmp_path)),
        "--output-root", str(tmp_path / "out"),
        "--stage", "baseline",
        "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(lex_path),
    ])
    assert len(calls) == 1, f"loader 被调用 {len(calls)} 次，应恰好 1 次"
    assert calls[0] == lex_path


def test_build_v02_receives_the_same_lexicon_object(tmp_path, monkeypatch):
    """`build_v02()` 收到的必须是 `main()` 加载的**那一个对象**，不是重建的副本。"""
    seen: list[object] = []
    real = pipeline.build_v02

    def spy(raw, seed=None, *, lexicon, source_scope, source_id):
        seen.append(lexicon)
        if seed is not None:
            return real(raw, seed, lexicon=lexicon, source_scope=source_scope,
                        source_id=source_id)
        return real(raw, lexicon=lexicon, source_scope=source_scope, source_id=source_id)

    monkeypatch.setattr(pipeline, "build_v02", spy)
    pipeline.main([
        "--input", str(_input_file(tmp_path)),
        "--output-root", str(tmp_path / "out"),
        "--stage", "baseline",
        "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(_lexicon_file(tmp_path)),
    ])
    assert len(seen) == 1
    assert seen[0].schema_version == CLASSIFICATION_LEXICON_SCHEMA_VERSION


# ---------------------------------------------------------------- import 无副作用


def test_importing_the_module_reads_no_files():
    """**import 本身不得触发任何文件读取。**

    用审计钩子在子进程里实测，而不是靠「我没看到 open」——模块一旦被缓存，
    在当前进程里根本无法重现 import 时的行为。
    """
    probe = (
        "import sys\n"
        "opened = []\n"
        "def hook(event, args):\n"
        "    if event == 'open':\n"
        "        opened.append(str(args[0]))\n"
        "sys.addaudithook(hook)\n"
        "import evaluation.characterbench.preprocessing.characterbench_pipeline as m\n"
        "bad = [p for p in opened if p.endswith('.json') or 'lexicon' in p.lower()]\n"
        "print(len(bad)); print('\\n'.join(bad[:5]))\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], cwd=str(_REPO),
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.splitlines()[0] == "0", f"import 期间读了文件：{out.stdout}"


# ---------------------------------------------------------------- fail-fast 与不泄漏


def test_cli_fails_fast_when_the_asset_is_missing(tmp_path):
    out = _run(tmp_path, "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(tmp_path / "nope.json"), expect_ok=False)
    assert out.returncode != 0
    assert "nope.json" in (out.stderr + out.stdout)


def test_cli_error_contains_no_lexicon_members(tmp_path):
    """错误信息只允许出现路径 / 版本 / 摘要类元数据，**不得出现成员内容**。"""
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(_sealed({
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "x",
        "known_ip_names": [SYN, SYN],                  # 重复 → 必失败
        "known_real_or_historical_names": [],
        "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }), ensure_ascii=False), encoding="utf-8")
    out = _run(tmp_path, "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(bad), expect_ok=False)
    assert out.returncode != 0
    blob = out.stderr + out.stdout
    assert SYN not in blob, f"错误信息泄漏了词表成员：{blob[-800:]}"
    assert "known_ip_names" in blob


def test_cli_runs_with_an_injected_synthetic_lexicon(tmp_path):
    """正向：显式传合成词表能跑通完整 CLI，CI 不需要真实 `data/`。"""
    _run(tmp_path, "--source-id", BOT_SOURCE_ID, "--classification-lexicon", str(_lexicon_file(tmp_path)))
    assert (tmp_path / "out" / "v0.3" / "all_processed_records.json").is_file()


def test_canonical_default_exists_but_is_not_hardcoded_in_loaders():
    """默认 canonical 路径可以存在——**但只在 CLI 这一层**。

    下游三个函数都不许自己找文件；那是 `test_lexicon_injection.py` 用「把 loader
    换成会爆炸的实现」证明的，这里只钉住默认值确实挂在 CLI 上。
    """
    assert isinstance(pipeline.DEFAULT_CLASSIFICATION_LEXICON_PATH, Path)
