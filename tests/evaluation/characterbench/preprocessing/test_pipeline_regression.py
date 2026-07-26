from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing.regression_check import collect_failures

PROJECT_ROOT = Path(__file__).resolve().parents[4]
RAW_SOURCE = PROJECT_ROOT / "data" / "characterbench" / "raw" / "attribute_consistency_bot_test.json"


@pytest.mark.skipif(
    not RAW_SOURCE.exists(),
    reason=(
        "缺少 CharacterBench 原始数据。data/ 是本地目录且已 gitignore——"
        "CharacterBench 没有明确的再分发许可，原始数据不进仓库，所以 CI 的"
        "全新 checkout 上这个文件永远不存在。这条回归只能在持有原始数据的"
        "本地环境里跑。不用 --ignore 从 CI 命令里抹掉，是因为那样 CI 输出"
        "看不出它没被验证过；跳过并带原因才是如实汇报，CI 的 -ra 会把这条打出来。"
    ),
)
def test_a15_cleaning_regression_fixture_matches_raw_source():
    assert collect_failures(RAW_SOURCE) == []
