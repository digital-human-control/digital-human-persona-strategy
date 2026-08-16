"""A1 输入的显式 source dispatch（`#88`）。

## 这个模块存在的理由

A1 此前把 bot 的字段结构**写死**在 `legacy_rules.get_query_answer_response()` 里。后果是
把 `attribute_consistency_human_test` 喂进同一条流程时，A1 判定 250/250 为
`missing_reference_answer` 的 `exclude`——**缺的是 adapter，不是数据**。

修法不是给那个函数加分支，而是把「哪个来源的字段在哪里」收成一处显式 authority：

    raw record
      ↓ 显式 source_id（不猜字段形状、不猜文件名）
    resolve_source_adapter(source_id)
      ↓
    SourceView                    每条 raw record 恰好一个
      ↓
    normalize_text / quality / classification / eligibility     共享层，与来源无关

## adapter 只做字段定位

`SourceView` 保留 **raw 值**，不 normalize。两个理由：

1. 归一化时机一变就有字节风险，而 `#88` 的最重要门禁正是「bot 产物逐字节不变」；
2. 不 normalize 就不必 import `legacy_rules`，避免与它形成循环依赖。

adapter **不得**判 quality、不得定 mapping eligibility、不得碰 classification /
persona identity / A3 mapping——那些各有自己的 authority（`#39` 已冻结其中之一）。

## 没有默认 adapter

`resolve_source_adapter()` 对未知 id 一律抛 `UnsupportedSourceAdapter`，**不 fallback 到
bot**。`_ADAPTERS.get(source_id, BOT_ADAPTER)` 这种写法在当前唯一正式输入上完全可能全绿，
却正好是要避免的缺陷。同一条纪律在 `lexicon` 上已经立过：显式注入、无内嵌 fallback。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

#: 当前唯一正式支持的输入源。与 `preprocessing/README.md` 声明的范围一致。
BOT_SOURCE_ID = "attribute_consistency_bot_test"


class UnsupportedSourceAdapter(ValueError):
    """`source_id` 没有注册的 adapter。

    单独一个异常类：调用方要把「这个来源还没接入」与「文件读不到」之类的环境错误分开，
    前者需要有人去实现 adapter，后者不是。
    """


@dataclass(frozen=True)
class SourceView:
    """一条 raw record 中**与来源 schema 有关**的那部分，定位后的原值。

    frozen：三个消费者（quality / dedup identity / review queue）共用同一个对象，
    任何一个改到它都会污染其余两个。

    `dialogue` / `user_name` 原样直通——它们在 bot 与 human 两侧路径相同，但仍放进 view，
    这样「source-dependent 的读取」只有一个边界，而不是一半走 adapter、一半仍直读 raw。
    """

    query: Any
    answer: Any
    response: Any
    user_name: Any
    dialogue: Any


@runtime_checkable
class SourceAdapter(Protocol):
    """把某个来源的 raw record 定位成 `SourceView`。**只做定位。**"""

    source_id: str

    def source_view(self, item: Mapping[str, Any]) -> SourceView: ...


class BotSourceAdapter:
    """`attribute_consistency_bot_test` 的字段路径。

    这些路径此前写在 `legacy_rules.get_query_answer_response()` 里，现在**只在这里**。
    旧 helper 已降级为转调本 adapter 的兼容 wrapper，不再持有第二份路径知识。
    """

    source_id = BOT_SOURCE_ID

    def source_view(self, item: Mapping[str, Any]) -> SourceView:
        messages = item.get("messages") or {}
        output = messages.get("output") or {}
        response_messages = item.get("response_messages") or {}
        return SourceView(
            # `query` 的兜底路径 `messages.response` 是既有行为，原样保留：诊断稿实测
            # `messages.response == dialogue[-1].utterance` 250/250 一致，取到的内容是对的。
            query=output.get("query") or messages.get("response") or "",
            answer=output.get("answer") or "",
            response=response_messages.get("response") or item.get("response_zh") or "",
            user_name=item.get("user_name"),
            dialogue=item.get("dialogue"),
        )


BOT_ADAPTER = BotSourceAdapter()


#: 第二个真实来源。`#39` 记录过它当前被 A1 判 250/250 `missing_reference_answer`——
#: 那不是数据不可用，是**缺 adapter**。
HUMAN_SOURCE_ID = "attribute_consistency_human_test"


class HumanSourceAdapter:
    """`attribute_consistency_human_test` 的字段路径。

    ## 与 bot 的差异只有参考答案一处

    诊断稿实测：加一个最小 shim 把参考答案指向 `messages.reference` 后，同一份 human_test
    得到 **244 pass / 6 review / 0 exclude，零 hard error**。

    「零 hard error」是一条反证：`missing_character_response` 本身就是 hard error，所以
    250/250 的 `response` 都非空——**既有的 response 路径在 human 上已经能工作**。因此
    human 顶层多出来的 `reference_response` **不读**：字段存在推不出它是 authority。

    ## `query` 沿用与 bot 相同的顺序

    真实 human 当前 250/250 走 `messages.response` 兜底，且诊断稿实测该值与
    `dialogue[-1].utterance` 完全一致，取到的内容是对的。保留 `output.query` 优先不会改变
    当前结果，却避免在未来某份 human 文件真带 `output.query` 时静默忽略它——adapter 描述的
    是**这个来源的字段合同**，不是当前这一份文件的偶然形态。

    ## 只做字段定位

    与 `BotSourceAdapter` 同一条约束：不 normalize、不判质量、不定准入、不碰身份与映射。
    `244 / 6 / 0` 是历史 controlled probe，**不作为验收常量**，真实受控复跑属阶段 B。
    """

    source_id = HUMAN_SOURCE_ID

    def source_view(self, item: Mapping[str, Any]) -> SourceView:
        messages = item.get("messages") or {}
        output = messages.get("output") or {}
        response_messages = item.get("response_messages") or {}
        return SourceView(
            query=output.get("query") or messages.get("response") or "",
            # ← 与 bot 的唯一已实证差异。
            answer=messages.get("reference") or "",
            response=response_messages.get("response") or item.get("response_zh") or "",
            user_name=item.get("user_name"),
            dialogue=item.get("dialogue"),
        )


HUMAN_ADAPTER = HumanSourceAdapter()

#: 唯一的 adapter 注册表。CLI 与库层都向 `resolve_source_adapter()` 取，
#: **不得各自维护一份 id 列表**——那就是 `#86` 刚消掉的「第二份路径 authority」形态。
_ADAPTERS: dict[str, SourceAdapter] = {
    BOT_SOURCE_ID: BOT_ADAPTER,
    HUMAN_SOURCE_ID: HUMAN_ADAPTER,
}


def known_source_ids() -> tuple[str, ...]:
    """给 CLI 帮助文本用。CLI 可以显示它，但不得复制它。"""
    return tuple(sorted(_ADAPTERS))


def resolve_source_adapter(source_id: Any) -> SourceAdapter:
    """`source_id` → adapter。未知一律 fail closed，**没有默认值**。"""
    try:
        return _ADAPTERS[source_id]
    except (KeyError, TypeError):
        raise UnsupportedSourceAdapter(
            f"未注册的 source_id {source_id!r}；已注册：{known_source_ids()}。"
            "不提供默认 adapter——猜错来源会产出一份看起来正常、实则来自错误结构假设的产物"
        ) from None


def materialize_source_views(
    adapter: SourceAdapter, raw_data: Sequence[Mapping[str, Any]],
) -> tuple[SourceView, ...]:
    """每条 raw record **恰好一次** `source_view()`。

    产出 sidecar 而不是让下游各自调 adapter：三个消费者今天读同一批字段、同解，但各自
    解释一次的话，human adapter 日后只要有一点 fallback 差异，同一条 record 在三个消费者
    眼里就可能不是同一组值。
    """
    return tuple(adapter.source_view(item) for item in raw_data)


def assert_views_align(views: Sequence[SourceView], raw_data: Sequence[Any]) -> None:
    """sidecar 与 raw 必须逐位对齐。

    **显式失败，不靠 `zip` 静默截断**：截断的后果极隐蔽——多出来的记录会拿到别人的 view，
    而所有值断言仍可能通过。
    """
    if len(views) != len(raw_data):
        raise ValueError(
            f"source_views 与输入记录数不一致：{len(views)} vs {len(raw_data)}；"
            "sidecar 必须逐位对应，不得截断"
        )
