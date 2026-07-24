from pathlib import Path

from evaluation.characterbench.preprocessing.regression_check import collect_failures

PROJECT_ROOT = Path(__file__).resolve().parents[4]
RAW_SOURCE = PROJECT_ROOT / "data" / "characterbench" / "raw" / "attribute_consistency_bot_test.json"


def test_a15_cleaning_regression_fixture_matches_raw_source():
    assert collect_failures(RAW_SOURCE) == []
