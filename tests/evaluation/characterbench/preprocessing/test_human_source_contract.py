"""attribute-human 的字段合同（`#88` 阶段 A，commit 3）。

## 这一步只回答一个问题

commit 2 已经把 dispatch 收口：`resolve_source_adapter()` 是唯一 authority，
`SourceView` 只含五个 raw 字段，bot 的字段路径只在 `BotSourceAdapter`。所以本档不需要再
碰任何 plumbing，只回答：**human 的字段映射对不对，以及它是否真的接到了既有链路。**

## 唯一已实证的 schema 差异是参考答案

诊断稿实测：加一个最小 shim 把参考答案指向 `messages.reference` 后，同一份 human_test 得到
**244 pass / 6 review / 0 exclude，零 hard error**。

`missing_character_response` 本身就是 hard error，所以「零 hard error」反证了
`response` 在 250/250 上都非空——**既有的 bot-compatible response 路径在 human 上已经能
工作**。因此 human 顶层多出来的 `reference_response`**不是** A1 应消费的 response
authority；「字段存在」推不出「它是 authority」。本档把这一点机器化：给
`reference_response` 放一个 sentinel，并断言 `view.response` **不是**它。

`query` 沿用与 bot 完全相同的顺序（`output.query` → `messages.response`）。真实 human 当前
250/250 走兜底路径且取值正确（诊断稿实测 `messages.response == dialogue[-1].utterance`），
写死 `messages.response` 不会改变结果，却会在未来某份 human 文件真带 `output.query` 时
静默忽略它——adapter 描述的是**该来源的字段合同**，不是当前这一份文件的偶然形态。

## 判别性夹具

合成 human 记录刻意在**两条路径上放不同的值**：

    messages.reference          human 的正确参考答案
    messages.output.answer      bot 路径上的 sentinel（故意不同）
    reference_response          顶层 sentinel（故意不同）

缺了这个设计，把 `BOT_ADAPTER` 误注册给 human 也可能碰巧全绿。

## 不冻结 244 / 6 / 0

那仍然只是历史 controlled probe。`#88` 明确规定它不得自动升级成验收常量——本档验证的是
**结构性质**，不伪造 250 条去复刻那个统计。真实受控复跑属阶段 B。
"""
from __future__ import annotations

import json

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing import legacy_rules as legacy
from evaluation.characterbench.preprocessing import source_adapters as sa

from tests.evaluation.characterbench.preprocessing.test_bot_source_characterization import (  # noqa: F401
    SEED,
    synthetic_bot_record,
    synthetic_lexicon,
)

#: 放在 bot 参考答案路径上的诱饵。human adapter 取到它就说明取错了路径。
BOT_PATH_SENTINEL = "SENTINEL-bot-answer-path-must-not-be-read-for-human"

#: 放在 human 顶层 `reference_response` 上的诱饵。「字段存在 ≠ 它是 authority」。
REFERENCE_RESPONSE_SENTINEL = "SENTINEL-reference-response-is-not-the-response-authority"

HUMAN_ANSWER = "合成参考答案：human 侧位于 messages.reference。"
HUMAN_QUERY_FALLBACK = "合成问题：human 侧走 messages.response 兜底。"


def synthetic_human_record() -> dict:
    """一条合成 human 记录。

    `dialogue` / `user_name` / `character_profile` 沿用 bot 形态——诊断稿实测两份文件
    「字段结构基本一致，human 多 `reference_response` 与 `response_usage`」，差异只在
    参考答案的位置。
    """
    record = synthetic_bot_record()
    record["record_uid"] = "synthetic-human-0001"
    record["messages"] = {
        # human 侧参考答案的真实位置。
        "reference": HUMAN_ANSWER,
        # query 的兜底来源；真实 human 250/250 走的就是这条。
        "response": HUMAN_QUERY_FALLBACK,
        # **诱饵**：bot 的参考答案路径上放一个不同的值。
        "output": {"answer": BOT_PATH_SENTINEL, "domain": "身份背景"},
    }
    # human 顶层多出的两个字段。前者是诱饵，后者只是形态还原。
    record["reference_response"] = REFERENCE_RESPONSE_SENTINEL
    record["response_usage"] = {"prompt_tokens": 0, "completion_tokens": 0}
    return record


# ---------------------------------------------------------------------------
# 注册与 dispatch
# ---------------------------------------------------------------------------

def test_the_human_source_id_resolves_to_the_human_adapter():
    adapter = sa.resolve_source_adapter(sa.HUMAN_SOURCE_ID)
    assert adapter is sa.HUMAN_ADAPTER
    assert adapter.source_id == sa.HUMAN_SOURCE_ID


def test_both_sources_are_registered_and_distinct():
    assert set(sa.known_source_ids()) == {sa.BOT_SOURCE_ID, sa.HUMAN_SOURCE_ID}
    assert sa.BOT_ADAPTER is not sa.HUMAN_ADAPTER


def test_unknown_sources_still_fail_closed():
    """新增一个 adapter 不得弱化 `#88` 的 fail-closed 门禁。"""
    with pytest.raises(sa.UnsupportedSourceAdapter):
        sa.resolve_source_adapter("attribute_consistency_some_future_test")


# ---------------------------------------------------------------------------
# 字段合同：判别性断言
# ---------------------------------------------------------------------------

def test_the_human_adapter_reads_the_reference_answer_from_messages_reference():
    """**唯一已实证的 schema 差异。**

    诱饵在 `messages.output.answer` 上：误把 `BOT_ADAPTER` 注册给 human，本条立刻转红。
    """
    view = sa.HUMAN_ADAPTER.source_view(synthetic_human_record())
    assert view.answer == HUMAN_ANSWER
    assert view.answer != BOT_PATH_SENTINEL


def test_reference_response_is_not_the_response_authority():
    """**字段存在 ≠ 它是 authority。**

    依据是诊断稿的实测反证：shim 只改参考答案路径就得到零 hard error，而
    `missing_character_response` 本身是 hard error——说明既有 response 路径在 human 上
    已经能工作。所以顶层那个 `reference_response` 不该被读。
    """
    view = sa.HUMAN_ADAPTER.source_view(synthetic_human_record())
    assert view.response != REFERENCE_RESPONSE_SENTINEL
    assert view.response == "合成角色回复：我每天骑车去学校。"


def test_the_human_query_keeps_the_same_fallback_order_as_bot():
    """`output.query` → `messages.response`，与 bot 同序。

    真实 human 当前走兜底；但若将来某份文件真带 `output.query`，不该被静默忽略。
    """
    record = synthetic_human_record()
    assert sa.HUMAN_ADAPTER.source_view(record).query == HUMAN_QUERY_FALLBACK

    record["messages"]["output"]["query"] = "显式 query 应优先"
    assert sa.HUMAN_ADAPTER.source_view(record).query == "显式 query 应优先"


def test_the_human_adapter_passes_dialogue_and_user_name_through():
    record = synthetic_human_record()
    view = sa.HUMAN_ADAPTER.source_view(record)
    assert view.dialogue is record["dialogue"]
    assert view.user_name is record["user_name"]


def test_the_human_adapter_decides_no_business_semantics():
    """与 bot adapter 同一条约束：只做字段定位。"""
    import inspect

    source = inspect.getsource(sa.HumanSourceAdapter)
    for forbidden in ("quality", "eligibility", "persona", "classif"):
        assert forbidden not in source.lower(), f"human adapter 里出现了业务语义 {forbidden}"


# ---------------------------------------------------------------------------
# 接到既有链路：业务判定仍由既有 authority 决定
# ---------------------------------------------------------------------------

def test_a_human_record_runs_through_the_existing_chain(synthetic_lexicon):
    """经 `HUMAN_SOURCE_ID` 后，质量与 eligibility 由**既有** authority 得出。

    human adapter 不写任何业务判定——它只是让这条记录第一次能被正确读取。
    """
    result = pipeline.build_v02(
        [synthetic_human_record()], SEED, lexicon=synthetic_lexicon,
        source_scope="synthetic only", source_id=sa.HUMAN_SOURCE_ID,
    )
    meta = result["records"][0]["processing_metadata"]
    assert meta["quality_assessment"]["quality_status"] == "pass"
    assert meta["quality_assessment"]["hard_errors"] == []
    assert meta["mapping_eligibility"]["status"] == "eligible"


def test_reading_a_human_record_with_the_bot_adapter_fails_silently_not_loudly(
    synthetic_lexicon,
):
    """**判别性对照，也是 `#88` 危险形态本身。**

    用 bot adapter 读 human 记录**不会报错**——它会取到 bot 路径上的值，然后一路正常产出
    一份内容错误的产物。诊断稿把这件事描述为「缺失时不失败、只静默产出假阳性结果」。

    所以这条断言的是**静默取错**，不是「被拒绝」：

        answer 取到诱饵 ≠ 真正的参考答案
        而 quality 仍然 pass（诱饵非空，过得了 missing_reference_answer 这道 hard error）

    这同时证明上一条的 `pass` 确实来自 human adapter 的正确定位，而不是这条合成记录
    本来就怎么读都合法——两条用同一份 raw，只有 source_id 不同。
    """
    view = sa.BOT_ADAPTER.source_view(synthetic_human_record())
    assert view.answer == BOT_PATH_SENTINEL, "bot adapter 在 human 记录上取的是 bot 路径"
    assert view.answer != HUMAN_ANSWER

    result = pipeline.build_v02(
        [synthetic_human_record()], SEED, lexicon=synthetic_lexicon,
        source_scope="synthetic only", source_id=sa.BOT_SOURCE_ID,
    )
    meta = result["records"][0]["processing_metadata"]
    assert meta["quality_assessment"]["quality_status"] == "pass", (
        "本条要证明的正是「读错来源不会失败」——若这里变成 exclude，说明诱饵设计失效，"
        "静默取错这一危险形态就没有被证明"
    )


@pytest.mark.parametrize("n", [1, 3])
def test_human_records_are_also_interpreted_exactly_once(synthetic_lexicon, n, monkeypatch):
    """新增 adapter 没有重新打开「一条记录被解释多次」的口子。"""
    calls = {"n": 0}
    real = sa.HUMAN_ADAPTER.source_view

    class _Spy:
        source_id = sa.HUMAN_SOURCE_ID

        def source_view(self, item):
            calls["n"] += 1
            return real(item)

    monkeypatch.setattr(sa, "_ADAPTERS", {sa.HUMAN_SOURCE_ID: _Spy()})

    raw = []
    for i in range(n):
        record = synthetic_human_record()
        record["record_uid"] = f"synthetic-human-{i:04d}"
        raw.append(record)

    pipeline.build_v02(
        raw, SEED, lexicon=synthetic_lexicon,
        source_scope="synthetic only", source_id=sa.HUMAN_SOURCE_ID,
    )
    assert calls["n"] == n
