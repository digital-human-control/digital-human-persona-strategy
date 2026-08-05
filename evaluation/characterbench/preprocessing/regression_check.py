"""验证CharacterBench A1.5清洗结果是否仍匹配冻结统计。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from . import characterbench_pipeline as cbp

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


def collect_failures(source_path: Path) -> list[tuple[str, Any, Any]]:
    raw = json.loads(source_path.read_text(encoding="utf-8"))
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    report = cbp.build_v02(raw, seed=20260718)["report"]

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
    args = parser.parse_args()

    failures = collect_failures(args.source)
    if failures:
        print(f"REGRESSION DETECTED -- {len(failures)} field(s) mismatched")
        for path, expected, actual in failures:
            print(f"{path}: expected={expected!r}, actual={actual!r}")
        return 1

    print(f"OK -- all {len(CHECKED_PATHS)} tracked fields match the verified baseline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
