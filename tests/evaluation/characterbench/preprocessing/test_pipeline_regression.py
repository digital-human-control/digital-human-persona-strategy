"""A1.5 清洗结果与冻结统计的回归比对。

## 为什么这条要同时要求原始数据**和**真实私有词表

冻结统计里有 `automatic_processing.categories`，它由分类结果决定。换成合成词表跑出来
的分布与冻结值毫无关系，比对会退化成"两个都不对的数字碰巧一样吗"。所以两份资产缺
任何一份都必须 skip，而不是拿合成词表凑一个能跑的形态。

> 这条 skip 曾经掩盖过一次真实回归：`#6A` 把 `build_v02()` 的 `lexicon` 改成必需
> 关键字参数时，`regression_check.collect_failures()` 仍用旧签名调用。CI 没有 `data/`
> 所以永远 skip，本地也只放了私有词表没放 raw，于是两边都没暴露。**skip 的原因写得
> 再清楚，也不能替代"在持有数据的环境里真的跑一次"。**
"""
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing.private_assets import load_classification_lexicon
from evaluation.characterbench.preprocessing.regression_check import collect_failures

PROJECT_ROOT = Path(__file__).resolve().parents[4]
RAW_SOURCE = PROJECT_ROOT / "data" / "characterbench" / "raw" / "attribute_consistency_bot_test.json"
LEXICON_PATH = (PROJECT_ROOT / "data" / "characterbench" / "private"
                / "classification_lexicon.json")

_MISSING = [p.name for p in (RAW_SOURCE, LEXICON_PATH) if not p.exists()]


@pytest.mark.skipif(
    bool(_MISSING),
    reason=(
        f"缺少本地资产 {_MISSING}。data/ 是本地目录且已 gitignore——CharacterBench "
        "没有明确的再分发许可，原始数据不进仓库；私有分类词表同样只存在于受控环境。"
        "所以 CI 的全新 checkout 上这两个文件永远不存在，这条回归只能在两者齐备的"
        "本地环境里跑。不用 --ignore 从 CI 命令里抹掉，是因为那样 CI 输出看不出它"
        "没被验证过；跳过并带原因才是如实汇报，CI 的 -ra 会把这条打出来。"
    ),
)
def test_a15_cleaning_regression_fixture_matches_raw_source():
    lexicon = load_classification_lexicon(LEXICON_PATH)
    assert collect_failures(RAW_SOURCE, lexicon=lexicon) == []


def test_collect_failures_requires_an_explicit_lexicon():
    """**不给默认值是刻意的，且这条不依赖任何本地资产。**

    上面那条在 CI 上永远 skip，所以签名契约必须由一条能在 CI 上跑的测试守住——
    否则下一次改签名仍然只有持有数据的人才会发现。
    """
    with pytest.raises(TypeError):
        collect_failures(RAW_SOURCE)  # type: ignore[call-arg]
