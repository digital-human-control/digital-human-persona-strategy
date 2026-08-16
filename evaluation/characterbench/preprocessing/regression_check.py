"""验证CharacterBench A1.5清洗结果是否仍匹配冻结统计。

冻结统计里包含 `automatic_processing.categories`，它由分类结果决定，因此本检查
**必须用真实私有词表**——换成合成词表得到的分类分布与冻结值无关，比对会退化成
"两个都不对的数字碰巧一样吗"。

与流水线同一条规则：`collect_failures()` 不碰路径，词表由调用方注入；只有 `main()`
这一层解析路径，并沿用 canonical 默认值。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import BOT_SOURCE_ID

import argparse
import json
from pathlib import Path
from typing import Any

from . import characterbench_pipeline as cbp
from .private_assets import ClassificationLexicon, load_classification_lexicon

HERE = Path(__file__).resolve().parent
FIXTURE_PATH = HERE / "fixtures" / "attribute_consistency_bot_expected.json"

CHECKED_PATHS = [
    "input_records",
    "automatic_processing.profile_parse_modes",
    "automatic_processing.categories",
    "automatic_processing.quality_statuses",
    "automatic_processing.score_polarity",
    "automatic_processing.removed_fact_reasons",
    "automatic_processing.duplicate_records_excluded",
    "automatic_processing.mapping_eligibility_statuses",
    "automatic_processing.mapping_ineligible_reasons",
    "candidate_subsets.daily_core",
    "candidate_subsets.fictional_stress",
    "candidate_subsets.mixed_generalization",
    "review_queue.total",
    "review_queue.high",
    "review_queue.deferred",
    "review_queue.quality_review_records",
    "review_queue.classification_review_records",
    "record_accounting",
]

FIXTURE_KEY_MAP = {
    "input_records": "input_records",
    "automatic_processing.profile_parse_modes": "profile_parse_modes",
    "automatic_processing.categories": "categories",
    "automatic_processing.quality_statuses": "quality_statuses",
    "automatic_processing.score_polarity": "score_polarity",
    "automatic_processing.removed_fact_reasons": "removed_fact_reasons",
    "automatic_processing.duplicate_records_excluded": "duplicate_records_excluded",
    "automatic_processing.mapping_eligibility_statuses": "mapping_eligibility_statuses",
    "automatic_processing.mapping_ineligible_reasons": "mapping_ineligible_reasons",
    "candidate_subsets.daily_core": "candidate_subsets.daily_core",
    "candidate_subsets.fictional_stress": "candidate_subsets.fictional_stress",
    "candidate_subsets.mixed_generalization": "candidate_subsets.mixed_generalization",
    "review_queue.total": "review_queue.total",
    "review_queue.high": "review_queue.high",
    "review_queue.deferred": "review_queue.deferred",
    "review_queue.quality_review_records": "review_queue.quality_review_records",
    "review_queue.classification_review_records": "review_queue.classification_review_records",
    "record_accounting": "record_accounting",
}


def _get(data: dict[str, Any], path: str) -> Any:
    current: Any = data
    for key in path.split("."):
        current = current[key]
    return current


def collect_failures(source_path: Path, *,
                     lexicon: ClassificationLexicon) -> list[tuple[str, Any, Any]]:
    raw = json.loads(source_path.read_text(encoding="utf-8"))
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    # 本脚本按设计只核 bot 基线（见模块 docstring 与 CLI 帮助），因此显式写死
    # BOT_SOURCE_ID —— 显式常量可 grep、可审计，比隐式默认好（`#88`）。
    report = cbp.build_v02(raw, seed=20260718, lexicon=lexicon,
                          source_scope=cbp.source_file_scope(source_path),
                          source_id=BOT_SOURCE_ID)["report"]

    failures: list[tuple[str, Any, Any]] = []
    for path in CHECKED_PATHS:
        actual = _get(report, path)
        expected = _get(fixture, FIXTURE_KEY_MAP[path])
        if actual != expected:
            failures.append((path, expected, actual))
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, help="原始attribute_consistency_bot_test.json")
    parser.add_argument("--classification-lexicon",
                        default=str(cbp.DEFAULT_CLASSIFICATION_LEXICON_PATH),
                        help="私有分类词表路径；默认指向 canonical gitignored 位置")
    args = parser.parse_args()

    # 缺失 / schema 不合法 / 摘要不符一律在这里 fail-fast，没有 embedded fallback。
    lexicon = load_classification_lexicon(args.classification_lexicon)
    failures = collect_failures(args.source, lexicon=lexicon)
    if failures:
        print(f"REGRESSION DETECTED -- {len(failures)} field(s) mismatched")
        for path, expected, actual in failures:
            print(f"{path}: expected={expected!r}, actual={actual!r}")
        return 1

    print(f"OK -- all {len(CHECKED_PATHS)} tracked fields match the verified baseline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
