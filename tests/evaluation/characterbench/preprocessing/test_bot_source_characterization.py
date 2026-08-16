"""A1 bot 输入视图与合成产物字节的 characterization（`#88` 阶段 A，commit 1）。

## 为什么先写这一档，而不是先抽 adapter

`#88` 要在 A1 入口引入显式 source dispatch。**最危险的不是 human adapter 写错，而是为了
抽象入口把当前正式 bot path 悄悄改了**——Issue 已把 bot 字节稳定定成最重要的回归门禁。

而现有的真实数据回归**在 CI 上守不住这件事**：

    test_a1_artifact_bytes.py       需要 data/          CI 恒 skip
    test_pipeline_regression.py     需要 data/ + 私有词表  CI 恒 skip
    test_manifest_bindings.py       需要 data/          CI 恒 skip

`test_pipeline_regression.py` 自己记着这个缺口真的漏过一次回归：`#6A` 把 `build_v02()`
的 `lexicon` 改成必需关键字参数时，`regression_check.collect_failures()` 仍用旧签名调用，
CI 无 `data/` 所以永远 skip、本地只放了词表没放 raw，**两边都没暴露**。本次要改的正是
`build_v02()` 的上游入口，是同一类改动。

所以本档补一条**完全合成、不依赖任何 gitignored 资产**的字节 characterization，
且在引入 dispatch **之前**先钉住。

> 「不依赖 gitignored 资产」这一点**不另写静态自检**。初版写过一条扫自身源码、断言不出现
> `data/...` 字样的用例，它当场因为**自己的断言里就含有那个字符串**而转红——自指检查在
> 这里必然假阳。真正的保证是可观测的：CI 的全新 checkout 上没有 `data/`，本档若依赖它
> 就会 skip 或失败，而它在 CI 上正常通过。

## 两层各自回答什么

    第一层  bot 输入解释合同    query / answer / response 各自取自哪条字段路径，
                               以及 dialogue / user_name 视图
    第二层  完整 A1 产物字节    合成 raw → build_v02 → export_v02 →
                               all_processed_records.json 的 SHA-256

第二层刻意走 `export_v02()` 而不是只对 `result["records"]` 求摘要：后者只证明 payload，
走 export 还能证明**canonical artifact wiring** 本身没变（哪份内容写进哪个文件名）。

## golden 是转录的，不是运行时算出来的

    expected = sha256(current_output)        恒真，什么都不证明

下面那个常量是先写占位、在 base 上跑出实际值后**一次性转录**进来的。它证明的是
「base 行为 → 一次观测 → 字面量」，不是自证。

## SHA 红时先看语义断言

digest 之前刻意先断言 `quality_status` / `mapping_eligibility`：

    语义也红   → 抽取 / 业务输入本身变了
    语义绿、SHA 红 → 键序、metadata、序列化等字节层漂移

比只给一个 SHA mismatch 好定位得多。

## 合成夹具刻意满足正常主链

质量门禁当前要求 profile ≥ 40 字、user turn ≥ 5、对话以 user 结尾、query / answer /
response 三者非空。不满足就会锁住一条 exclude / review 路径——那不是本档要保护的东西。

分类刻意靠 profile 里的日常角色词，**不依赖词表 membership**：合成词表三个名单全为空，
这样 golden 保护的是 extraction → quality → classification → eligibility → export 这条
主链，而不是被某个特殊 membership 分支绑架。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import BOT_SOURCE_ID

import copy
import hashlib
import json
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing import legacy_rules as legacy
from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_LEXICON_SCHEMA_VERSION,
    OVERRIDE_GROUPS,
    classification_lexicon_payload_sha256,
    load_classification_lexicon,
)

#: 在 base（引入 adapter 之前）上一次性观测并转录。**不要在运行时重算。**
#: 它红了先当回归查原因，不要因为"这是重构"就顺手接受新值。
SYNTHETIC_BOT_ALL_PROCESSED_SHA256 = (
    "9755ac25552953d1c86d2be9f0853f79f781b9367e3a06670808ec7323b7de22"
)

#: 固定 seed：`build_v02` 的 mixed_generalization 抽样用随机数，不固定就不可复现。
SEED = 20260817

#: 合成来源文件名固定：manifest 记录来源文件名，虽然它不进
#: `all_processed_records.json`，但固定下来可以让整个 export 目录都可复现。
SOURCE_NAME = "synthetic_bot_source.json"


def synthetic_bot_record() -> dict:
    """一条满足 A1 正常主链的合成 bot 记录。

    字段路径**照当前生产实际读取的位置**摆放，特别是参考答案在
    `messages.output.answer`（`legacy_rules.get_query_answer_response()` 第 213 行读的
    就是这里）。不要照抄别处夹具里的 `messages.output.reference_answer`——那个路径
    生产根本不读，用它会得到一条 `missing_reference_answer` 的 exclude 记录。
    """
    dialogue = []
    for i in range(5):
        dialogue.append({"speaker": "synthetic_user", "utterance": f"合成用户第{i + 1}问。"})
        dialogue.append({"speaker": "SYNTHETIC_BOT_PERSONA", "utterance": f"合成角色第{i + 1}答。"})
    # 末轮必须是 user，否则触发 dialogue_does_not_end_with_user。
    dialogue.append({"speaker": "synthetic_user", "utterance": "合成用户最后一问。"})

    return {
        "record_uid": "synthetic-bot-0001",
        "character_name": "SYNTHETIC_BOT_PERSONA",
        "character_profile": (
            "这是一名合成学生。"
            "他在学校读书，喜欢和朋友一起打球。"
            "他每天骑自行车上学，放学后在图书馆看书。"
        ),
        "user_name": "synthetic_user",
        "dialogue": dialogue,
        "messages": {
            "output": {
                "query": "合成问题：他平时怎么上学？",
                "answer": "合成参考答案：他每天骑自行车上学。",
                "domain": "身份背景",
            }
        },
        "response_zh": "合成角色回复：我每天骑车去学校。",
        "annotation_score": 4,
    }


@pytest.fixture
def synthetic_lexicon(tmp_path):
    """三个名单全空的最小合成词表，走正式 `load_classification_lexicon()` 入口。

    刻意全空：分类结果因此只由 profile 文本决定，golden 不会被词表 membership 绑架。
    """
    path = tmp_path / "synthetic_lexicon.json"
    payload = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "issue88-characterization-0.1",
        "known_ip_names": [],
        "known_real_or_historical_names": [],
        "known_non_human_names": [],
        "non_human_subcategory_overrides": {group: [] for group in OVERRIDE_GROUPS},
    }
    payload["payload_sha256"] = classification_lexicon_payload_sha256(payload)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_classification_lexicon(path)


# ---------------------------------------------------------------------------
# 第一层：bot 输入解释合同
# ---------------------------------------------------------------------------

def test_current_bot_source_view_is_frozen_before_adapter_refactor():
    """当前生产从哪些字段路径读出 (query, answer, response) 与对话视图。

    `#88` commit 2 引入 adapter 后**可以改调用入口**，但这组期望语义不得改变——
    adapter 的职责是让 human 也能得到同一组值，不是重新定义这组值。
    """
    raw = synthetic_bot_record()

    query, answer, response = legacy.get_query_answer_response(raw)

    # 期望值是**归一化之后**的形态：`normalize_text()` 把全角标点转成半角
    # （`：` → `:`，`？` → `?`）。这一层也属于输入解释合同——adapter 之后仍须一致，
    # 否则同一份 human 记录会因为标点形态得到不同的 fact 切分与哈希。
    assert query == "合成问题:他平时怎么上学?", "query 应取自 messages.output.query"
    assert answer == "合成参考答案:他每天骑自行车上学。", "answer 应取自 messages.output.answer"
    assert response == "合成角色回复:我每天骑车去学校。", "response 应取自 response_zh 兜底路径"

    assert legacy.count_user_turns(raw) == 6
    assert legacy.dialogue_ends_with_user(raw) is True


def test_the_reference_answer_path_is_the_one_the_human_source_will_differ_on():
    """把「human 与 bot 的结构差异集中在参考答案路径」这件事钉成断言。

    `#88` 的 adapter 之所以能很薄，正是因为差异只在这一处：human 侧参考答案不在
    `messages.output.answer`。这条用**判别性输入**证明该路径确实承重——把它挪走，
    `answer` 立刻变空，而 `query` / `response` 不受影响。
    """
    raw = synthetic_bot_record()
    moved = copy.deepcopy(raw)
    moved["messages"]["reference"] = moved["messages"]["output"].pop("answer")

    query, answer, response = legacy.get_query_answer_response(moved)

    assert answer == "", "参考答案不在 messages.output.answer 时，当前生产读不到它"
    assert query and response, "另外两个字段不应受影响——差异确实只集中在参考答案路径"


# ---------------------------------------------------------------------------
# 第二层：完整 A1 产物字节
# ---------------------------------------------------------------------------

def _build_and_export(tmp_path: Path, lexicon, record=None) -> Path:
    """合成 raw → build_v02 → export_v02，返回 export 目录。"""
    source = tmp_path / SOURCE_NAME
    raw = [synthetic_bot_record() if record is None else record]
    source.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    result = pipeline.build_v02(
        raw, SEED, lexicon=lexicon, source_scope=pipeline.source_file_scope(source),
        source_id=BOT_SOURCE_ID,
    )
    out = tmp_path / "export"
    pipeline.export_v02(result, out, source)
    return out


def test_the_synthetic_bot_record_takes_the_normal_main_path(tmp_path, synthetic_lexicon):
    """digest 之前先钉语义：这条合成记录走的是**正常主链**，不是 exclude / review。

    SHA 红时先看这条：
        它也红      → 抽取 / 质量 / 业务输入本身变了
        它绿而 SHA 红 → 键序、metadata、序列化等字节层漂移
    """
    out = _build_and_export(tmp_path, synthetic_lexicon)
    records = json.loads((out / "all_processed_records.json").read_text(encoding="utf-8"))

    assert len(records) == 1
    meta = records[0]["processing_metadata"]
    assert meta["quality_assessment"]["quality_status"] == "pass"
    assert meta["quality_assessment"]["hard_errors"] == []
    assert meta["mapping_eligibility"]["status"] == "eligible"
    assert meta["mapping_eligibility"]["reasons"] == []


def test_the_synthetic_a1_artifact_bytes_are_frozen(tmp_path, synthetic_lexicon):
    """完整 A1 产物的字节锚点。**引入 source dispatch 前后必须逐字节相同。**

    走 `export_v02()` 而不是只对 `result["records"]` 求摘要：后者只证明 payload，
    走 export 还能证明 canonical artifact wiring（哪份内容写进哪个文件名）没变。
    """
    out = _build_and_export(tmp_path, synthetic_lexicon)
    payload = (out / "all_processed_records.json").read_bytes()

    assert hashlib.sha256(payload).hexdigest() == SYNTHETIC_BOT_ALL_PROCESSED_SHA256, (
        "合成 A1 产物字节变了。先查是不是回归——不要因为『这是重构』就把 golden "
        "改成当前输出，那正是自证写法的翻版"
    )


# ---------------------------------------------------------------------------
# 第三层：review queue 路径（`#88` commit 2 步骤 0 补的盲区）
# ---------------------------------------------------------------------------
#
# 上面那条 golden 只钉 `all_processed_records.json`，而 `_review_record()` —— review
# queue 条目的构造，也是 source view 的**第三个**生产消费者 —— 只对
#
#     quality_status == "review"  或  (confidence < 阈值 且 status != "exclude")
#
# 的记录执行。上面的合成记录是 `pass`，因此那个消费者很可能整条没被执行到；即使执行到，
# 它写出的 query / reference_answer / model_response 也落在
# `characterbench_review_queue.json` 里，不在已冻结的那份 golden 覆盖面内
# （records 里只有 `manual_review.status` 这个**成员资格**）。
#
# 所以另起一份 fixture 把这条路径也钉住。**刻意不往上面那份 fixture 里加第二条记录**
# ——那会改动已冻结的 `9755ac…`。两份互相独立。

def synthetic_bot_review_record() -> dict:
    """一条会进 review queue 的合成 bot 记录。

    **进 review 的原因刻意独立于 source extraction**：用结构性的
    `too_few_clean_facts<2`（profile 长度够、但只切得出一条 fact），而不是靠缺 answer /
    缺 response 把它送进去。

    否则将来 adapter 一坏，这条记录会直接从 `review` 变成 `exclude`，队列消费者反而
    不执行——诊断信号会重新混在一起，而本档存在的意义正是把它们分开。
    """
    record = synthetic_bot_record()
    record["record_uid"] = "synthetic-bot-review-0001"
    # 单句、无中间句末标点 → 只切得出一条 clean fact；长度仍远超 MIN_PROFILE_CHARS。
    record["character_profile"] = (
        "这是一名合成学生他在学校读书喜欢和朋友一起打球"
        "每天骑自行车上学放学后常常在图书馆看书直到傍晚才回家。"
    )
    return record


#: 与上面那条 pass 记录的 golden 相互独立，同样是 base 上一次性观测后转录。
SYNTHETIC_REVIEW_ALL_PROCESSED_SHA256 = (
    "e5f89c74a260d92aa1d4d0c9410eb0fac1cb71e6adb090c0f1aa26a68bec44f6"
)
SYNTHETIC_REVIEW_QUEUE_SHA256 = (
    "8af18c4064cf2635a7631128b9c62eccfa2c9e8c4161750c8685f46d42da6729"
)


def test_the_review_fixture_enters_the_queue_for_a_structural_reason(
    tmp_path, synthetic_lexicon,
):
    """先证明这条 characterization 不是空的：队列非空，且原因与 source extraction 无关。

    这条不成立时，下面两个 SHA 断言就是在一条从未执行过的路径上「守卫」。
    """
    out = _build_and_export(tmp_path, synthetic_lexicon, synthetic_bot_review_record())
    records = json.loads((out / "all_processed_records.json").read_text(encoding="utf-8"))
    queue = json.loads((out / "characterbench_review_queue.json").read_text(encoding="utf-8"))

    meta = records[0]["processing_metadata"]
    assert meta["quality_assessment"]["quality_status"] == "review"
    assert meta["quality_assessment"]["hard_errors"] == [], (
        "进 review 的原因必须是结构性 flag，不能是缺字段的 hard error——"
        "后者会让 adapter 一坏就变成 exclude，队列消费者反而不执行"
    )
    assert any("too_few_clean_facts" in flag for flag in meta["quality_assessment"]["review_flags"])

    assert len(queue) == 1, "队列必须恰好含这条合成记录"
    # `record_uid` 在队列里是**派生摘要**（生产的 `uid()` 算出来的），不是 raw 记录里
    # 那个字段值——初版按原样比较，被实测证伪。改用 source_index 定位，并把「因何进队」
    # 一起钉住：必须含 quality_review，否则这条 fixture 可能只是因为分类置信度低才进队，
    # 那就不是本档想要的结构性理由。
    assert queue[0]["source_index"] == 0
    assert "quality_review" in queue[0]["review_type"]


def test_the_queue_entry_carries_the_extracted_source_fields(tmp_path, synthetic_lexicon):
    """队列条目里的三个字段值 —— 在求 SHA **之前**先按值断言。

    这样 queue SHA 将来转红时能立刻分开两种原因：
        本条也红      → 字段抽取错了
        本条绿而 SHA 红 → 只是键序 / 序列化 / 其他字段变了
    """
    out = _build_and_export(tmp_path, synthetic_lexicon, synthetic_bot_review_record())
    entry = json.loads((out / "characterbench_review_queue.json").read_text(encoding="utf-8"))[0]

    assert entry["query"] == "合成问题:他平时怎么上学?"
    assert entry["reference_answer"] == "合成参考答案:他每天骑自行车上学。"
    assert entry["model_response"] == "合成角色回复:我每天骑车去学校。"


def test_the_review_path_record_bytes_are_frozen(tmp_path, synthetic_lexicon):
    """review 路径的记录侧字节（含 `manual_review.status` 这个成员资格字段）。"""
    out = _build_and_export(tmp_path, synthetic_lexicon, synthetic_bot_review_record())
    payload = (out / "all_processed_records.json").read_bytes()
    assert hashlib.sha256(payload).hexdigest() == SYNTHETIC_REVIEW_ALL_PROCESSED_SHA256


def test_the_review_queue_bytes_are_frozen(tmp_path, synthetic_lexicon):
    """**队列条目内容**的字节锚点——`_review_record()` 这个消费者真正的产出面。

    与上一条分开：记录侧变了和队列侧变了是两件事，合成一条时失败信息分不开谁动了。
    """
    out = _build_and_export(tmp_path, synthetic_lexicon, synthetic_bot_review_record())
    payload = (out / "characterbench_review_queue.json").read_bytes()
    assert hashlib.sha256(payload).hexdigest() == SYNTHETIC_REVIEW_QUEUE_SHA256


def test_the_export_writes_the_expected_artifact_set(tmp_path, synthetic_lexicon):
    """artifact wiring：export 目录里应当出现的文件名集合。

    单独一条而不是并进上面：文件少写一份与内容变了是两件事，合在一起时失败信息分不开。
    """
    out = _build_and_export(tmp_path, synthetic_lexicon)
    assert sorted(p.name for p in out.iterdir()) == sorted([
        "all_processed_records.json",
        # manifest 的实际文件名是 artifact_manifest.json，不跟 characterbench_ 前缀。
        # 初版按前缀猜成 characterbench_manifest.json，被本条当场证伪——这正是
        # 「wiring 要断言实际产物集合，不要照命名规律推断」的小实例。
        "artifact_manifest.json",
        "characterbench_daily_core.json",
        "characterbench_fictional_stress.json",
        "characterbench_mixed_generalization.json",
        "characterbench_review_queue.csv",
        "characterbench_review_queue.json",
        "processing_report.json",
    ])
