"""A1 显式 source dispatch（`#88` 阶段 A，commit 2）。

## 本档钉的命题

    source_id 必填
      → resolve_source_adapter(source_id) 恰好一次
      → 每条 raw record 恰好 materialize 一个 SourceView
      → 同一批 sidecar views 下传
      → quality / dedup identity / review queue 三个消费者共用同一 view

`#88` 要避免的不是「human adapter 写错」，而是**为了抽象入口把当前 bot 正式路径悄悄改了**，
以及**同一份 source schema 出现两个读取边界**。

## 为什么要有「恰好 N 次」这条

三个消费者今天读同一批字段、同解。但如果它们各自调用 adapter 重新解释一次，human adapter
日后只要有一点 fallback 或结构校验差异，同一条 raw record 在三个消费者眼里就可能不是同一组
`query / answer / response`。用 spy 计数把「每条记录只解释一次」从设计意图变成机器性质。

## 为什么 fail closed 要分成两条

    缺 source_id        → TypeError                  调用方不能省略选择
    未知 source_id      → UnsupportedSourceAdapter   选了未知也不能 fallback

两者是不同性质。最危险的坏实现是 `ADAPTERS.get(source_id, BOT_ADAPTER)`——它在当前唯一
正式 bot 输入上完全可能全绿，却正好违反 `#88`。

## adapter 不碰业务语义

adapter 只做**字段定位**，不做 normalize、不判 quality、不定 eligibility、不碰 classification /
persona identity / A3 mapping。`SourceView` 因此保留 raw 值，normalization 留在共享层——
这也避开 `source_adapters.py` ↔ `legacy_rules.py` 的循环依赖。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import (
    BOT_ADAPTER,
    BOT_SOURCE_ID,
    materialize_source_views,
)

import json

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing import legacy_rules as legacy
from evaluation.characterbench.preprocessing import source_adapters as sa

from tests.evaluation.characterbench.preprocessing.test_bot_source_characterization import (  # noqa: F401
    SEED,
    SOURCE_NAME,
    synthetic_bot_record,
    synthetic_lexicon,
)


# ---------------------------------------------------------------------------
# D1 / D2：dispatch 与 fail closed
# ---------------------------------------------------------------------------

def test_the_known_bot_source_id_resolves_to_the_bot_adapter():
    adapter = sa.resolve_source_adapter(sa.BOT_SOURCE_ID)
    assert adapter is sa.BOT_ADAPTER
    assert adapter.source_id == sa.BOT_SOURCE_ID


@pytest.mark.parametrize("unknown", [
    # `attribute_consistency_human_test` 曾列在这里（commit 2 时它还未注册）。commit 3
    # 注册 human adapter 后本条会因它变成已知而假红，所以移出——**改的是参数，不是命题**：
    # 「未注册的 id 一律拒绝」没有被弱化，由 test_human_source_contract.py 的
    # `test_unknown_sources_still_fail_closed` 继续守着。
    "attribute_consistency_some_future_test",
    "unknown-source",
    "",
    None,
])
def test_an_unknown_source_id_fails_closed(unknown):
    """**不得 fallback 到 bot。**

    `ADAPTERS.get(source_id, BOT_ADAPTER)` 这种实现在当前唯一正式输入上会全绿，
    所以必须由本条单独证伪。
    """
    with pytest.raises(sa.UnsupportedSourceAdapter):
        sa.resolve_source_adapter(unknown)


def test_build_v02_refuses_to_run_without_an_explicit_source_id(synthetic_lexicon):
    """调用方不能省略选择——与 `lexicon` 同形的必填关键字参数。

    与上一条是**不同性质**：那条管「选了未知怎么办」，这条管「根本没选」。
    """
    with pytest.raises(TypeError):
        pipeline.build_v02(
            [synthetic_bot_record()], SEED,
            lexicon=synthetic_lexicon, source_scope="synthetic only",
        )   # source_id 缺失


def test_process_records_refuses_to_run_without_source_views(synthetic_lexicon):
    """下层也不许自己解析：它只消费已经解析好的 canonical view。"""
    with pytest.raises(TypeError):
        legacy.process_records([synthetic_bot_record()], lexicon=synthetic_lexicon)


# ---------------------------------------------------------------------------
# D3 / D4：adapter 的责任面 —— 与 commit 1 的 characterization 逐字一致
# ---------------------------------------------------------------------------

def test_the_bot_adapter_locates_the_same_fields_as_the_frozen_characterization():
    """adapter 只做字段定位；**归一化留在共享层**，所以 view 里是 raw 值。"""
    raw = synthetic_bot_record()
    view = sa.BOT_ADAPTER.source_view(raw)

    assert view.query == "合成问题：他平时怎么上学？"
    assert view.answer == "合成参考答案：他每天骑自行车上学。"
    assert view.response == "合成角色回复：我每天骑车去学校。"
    # normalize 之后才等于 commit 1 冻结的期望值——两层职责分开。
    assert legacy.normalize_text(view.query) == "合成问题:他平时怎么上学?"


def test_the_bot_adapter_passes_dialogue_and_user_name_through_untouched():
    """`dialogue` / `user_name` **原样直通**，不在 adapter 里重新归一化。

    归一化时机一变就有字节风险，而那正是 commit 2 唯一不该动的东西。
    """
    raw = synthetic_bot_record()
    view = sa.BOT_ADAPTER.source_view(raw)

    assert view.dialogue is raw["dialogue"]
    assert view.user_name is raw["user_name"]


def test_the_source_view_is_frozen():
    """view 是不可变的：三个消费者共用同一个对象，任何一个改到它都会污染其余两个。"""
    view = sa.BOT_ADAPTER.source_view(synthetic_bot_record())
    with pytest.raises(Exception):
        view.query = "篡改"                                  # type: ignore[misc]


def test_the_adapter_does_not_decide_any_business_semantics():
    """adapter 的产出面只有五个字段，不含 quality / eligibility / classification。

    按属性集合断言而不是按文档声称：将来有人往 `SourceView` 里塞
    `quality_status`，本条立刻转红。
    """
    import dataclasses

    fields = {f.name for f in dataclasses.fields(sa.SourceView)}
    assert fields == {"query", "answer", "response", "user_name", "dialogue"}


# ---------------------------------------------------------------------------
# 「每条记录恰好解释一次」—— 把设计意图变成机器性质
# ---------------------------------------------------------------------------

class _CountingAdapter:
    """转调真实 bot adapter 并计数。行为与 `BOT_ADAPTER` 完全相同。"""

    source_id = sa.BOT_SOURCE_ID

    def __init__(self):
        self.calls = 0

    def source_view(self, item):
        self.calls += 1
        return sa.BOT_ADAPTER.source_view(item)


@pytest.mark.parametrize("n", [1, 3])
def test_each_raw_record_is_interpreted_exactly_once(tmp_path, synthetic_lexicon, n, monkeypatch):
    """N 条输入 → 恰好 N 次 `source_view()`，不是 2N / 3N。

    三个消费者各自调一次 adapter 也能让所有值断言通过，但那样同一条 raw record 会被
    解释三次；human adapter 日后只要有一点 fallback 差异，三个消费者眼里的
    `query / answer / response` 就可能不是同一组。这条把它挡在结构上。
    """
    spy = _CountingAdapter()
    monkeypatch.setattr(sa, "_ADAPTERS", {sa.BOT_SOURCE_ID: spy})

    raw = []
    for i in range(n):
        record = synthetic_bot_record()
        record["record_uid"] = f"synthetic-bot-{i:04d}"
        raw.append(record)

    pipeline.build_v02(
        raw, SEED, lexicon=synthetic_lexicon,
        source_scope="synthetic only", source_id=sa.BOT_SOURCE_ID,
    )
    assert spy.calls == n, f"{n} 条输入被解释了 {spy.calls} 次"


def test_the_views_are_index_aligned_with_the_raw_records(synthetic_lexicon):
    """sidecar 与 raw 必须逐位对齐，长度不等要**显式失败**，不能靠 zip 静默截断。

    截断的后果极隐蔽：多出来的记录会拿到别人的 view，而所有值断言仍可能通过。
    """
    raw = [synthetic_bot_record(), synthetic_bot_record()]
    views = sa.materialize_source_views(sa.BOT_ADAPTER, raw)
    assert len(views) == len(raw)

    with pytest.raises(ValueError):
        legacy.process_records(raw, lexicon=synthetic_lexicon, source_views=views[:1])


# ---------------------------------------------------------------------------
# wiring：旧 helper 不再是 production 的字段路径 authority
# ---------------------------------------------------------------------------

def test_production_no_longer_routes_through_the_legacy_helper(
    tmp_path, synthetic_lexicon, monkeypatch,
):
    """把旧 helper 换成会爆炸的实现，正式 `build_v02` 仍须通过。

    **新模块存在 ≠ production 已接线**——`#68` 反复撞到的同一条纪律。旧 helper 保留为
    兼容 wrapper 可以，但它不能再被生产链路调用，也不能持有第二份字段路径知识。
    """
    def boom(*args, **kwargs):                                # pragma: no cover
        raise AssertionError("production 仍在调用 legacy.get_query_answer_response()")

    monkeypatch.setattr(legacy, "get_query_answer_response", boom)
    monkeypatch.setattr(pipeline.legacy, "get_query_answer_response", boom)

    result = pipeline.build_v02(
        [synthetic_bot_record()], SEED, lexicon=synthetic_lexicon,
        source_scope="synthetic only", source_id=sa.BOT_SOURCE_ID,
    )
    assert len(result["records"]) == 1


def test_the_legacy_helper_is_only_a_compatibility_wrapper():
    """旧 helper 仍可用，但字段路径知识只在 `BOT_ADAPTER` 一处。

    否则只是把「双 authority」从三个消费者挪成两个 helper。
    """
    import inspect

    source = inspect.getsource(legacy.get_query_answer_response)
    assert "BOT_ADAPTER" in source or "source_view" in source, (
        "旧 helper 必须转调 adapter，不得自己保留一份字段路径"
    )
    for path in ('"answer"', '"response_zh"', '"response_messages"'):
        assert path not in source, f"旧 helper 里仍有字段路径 {path}，字段 authority 被复制成两份"


# ---------------------------------------------------------------------------
# CLI：两个入口都必须显式 --source-id，且共用同一个 resolver
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("module", ["characterbench_pipeline", "legacy_rules"])
def test_both_clis_expose_an_explicit_source_id_flag(module):
    """library 层显式而 CLI 层隐式，等于留了一个能绕过 dispatch 的生产入口。"""
    from pathlib import Path

    path = Path(pipeline.__file__).with_name(f"{module}.py")
    source = path.read_text(encoding="utf-8")
    assert "--source-id" in source, f"{module} 的 CLI 没有显式 --source-id"


@pytest.mark.parametrize("module", ["characterbench_pipeline", "legacy_rules"])
def test_the_clis_do_not_maintain_their_own_adapter_table(module):
    """CLI 可以写帮助文本，但 adapter authority 只能有一处。

    `choices=[...]` 里再抄一份 source id 列表就是第二份 authority——正是 `#86` 刚消掉的
    那种形态（workflow 自带第二张路径表）。
    """
    from pathlib import Path

    path = Path(pipeline.__file__).with_name(f"{module}.py")
    source = path.read_text(encoding="utf-8")
    assert "choices=" not in source or "known_source_ids" in source, (
        f"{module} 的 CLI 自带了一份 source id 列表；应当向 resolver 取"
    )
