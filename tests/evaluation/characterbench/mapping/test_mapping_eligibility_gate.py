"""#39：A1→A3 mapping_eligibility 合同与输入门禁。

这组测试的重点不是"门禁能挡住不可映射记录"，而是**门禁挡的不是 quality_status**。
#39 的缺陷是 A1 算了质量判断、A3 完全不消费；如果修法写成"A3 改读 quality_status"，
表面上断口补上了，实际把 benchmark 可用性和可映射性焊死在一起——一条缺参考答案
但 profile 完好的记录会被错误地挡在 A3 之外。所以下面每一组独立性测试都构造两个
判断相互背离的记录，任何一处偷偷回读 quality_status 都会让它们变红。

全部使用合成数据：公开 CI 上没有 CharacterBench 原始数据，真实输入的验收留在
本地受控环境（AGENTS.md 数据边界）。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import (
    BOT_ADAPTER,
    BOT_SOURCE_ID,
    materialize_source_views,
)

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import pytest

from evaluation.characterbench.mapping.eligibility_gate import (
    MAPPING_ELIGIBILITY_GATE_VERSION,
    MappingEligibilityContractError,
    gate_records,
    validate_mapping_eligibility,
)
from evaluation.characterbench.mapping.layer1_mapper import (
    DuplicateSourceOccurrenceError,
    MappingCandidate,
    _dedup,
    map_dataset,
    map_dataset_gated,
)
from evaluation.characterbench.mapping.run_layer1 import (
    prepare_risk_calibrated_candidates,
    run,
)
from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_REASONS,
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
    mapping_eligibility,
    process_records,
)

# 合成空词表。**实测依据**：本文件 fixture 里出现的 character_name 字面量，没有一个
# 曾在被外置的四组词表中，因此空词表与真实词表对它们的贡献都是零——换成空词表是
# **行为等价**的，不是「凑合能跑」。关心分类的测试见 test_classification_lexicon.py。
from evaluation.characterbench.preprocessing.private_assets import (
    ClassificationLexicon as _Lex,
    LEXICON_GROUPS as _GROUPS,
)

EMPTY_LEXICON = _Lex(schema_version="classification_lexicon_v0.1",
                     artifact_version="synthetic-empty",
                     payload_sha256="0" * 64,
                     _groups={g: frozenset() for g in _GROUPS})


_LONG_PROFILE = "张三是一名资深的机械工程师，出生于南方沿海城市，性格沉稳内敛，业余时间喜欢修复老式钟表。"


def _record(
    *,
    record_uid: str = "uid_001",
    character_name: str = "张三",
    facts: list[str] | None = None,
    quality_status: str = "pass",
    eligibility_status: str = "eligible",
    eligibility_reasons: list[str] | None = None,
    schema_version: str = MAPPING_ELIGIBILITY_SCHEMA_VERSION,
    omit_eligibility: bool = False,
    eligibility_block: object = None,
) -> dict:
    metadata = {
        "normalized_character_name": character_name,
        "record_uid": record_uid,
        "domain_metadata": {"raw_domain": "身份背景"},
        "cleaned_profile_facts": list(facts if facts is not None else ["性格沉稳内敛"]),
        "quality_assessment": {
            "quality_status": quality_status,
            "semantic_support_review_pending": False,
        },
    }
    if eligibility_block is not None:
        metadata["mapping_eligibility"] = eligibility_block
    elif not omit_eligibility:
        metadata["mapping_eligibility"] = {
            "schema_version": schema_version,
            "status": eligibility_status,
            "reasons": list(eligibility_reasons or []),
        }
    return {
        "character_profile": _LONG_PROFILE,
        "annotation_score": 3,
        "processing_metadata": metadata,
    }


# ---------------------------------------------------------------------------
# 一、独立性：门禁读 mapping_eligibility，不读 quality_status
# ---------------------------------------------------------------------------

def test_quality_pass_but_ineligible_is_blocked():
    """质量合格不代表可映射。偷偷回读 quality_status 会让这条放行。"""
    records = [_record(quality_status="pass", eligibility_status="ineligible",
                       eligibility_reasons=["profile_too_short"])]
    result = map_dataset_gated(records)
    grouped, report = result.grouped_candidates, result.eligibility_report
    assert grouped == {}
    assert report["mapping_eligible_records"] == 0
    assert report["quality_pass"] == 1


def test_quality_review_but_ineligible_is_blocked():
    records = [_record(quality_status="review", eligibility_status="ineligible",
                       eligibility_reasons=["no_cleaned_profile_facts"])]
    result = map_dataset_gated(records)
    grouped, report = result.grouped_candidates, result.eligibility_report
    assert grouped == {}
    assert report["quality_review"] == 1


def test_quality_exclude_but_eligible_still_enters_mapping():
    """本组最关键的一条。

    quality_status=exclude 且 mapping_eligibility=eligible 是合法组合：一条
    缺参考答案的记录不适合当评测样本，但它的 character_profile 可能完好无损，
    profile facts 完全可映射。这条记录必须真的产出候选——只要实现里还剩任何
    一处 "exclude 就不映射"，它就会变红。
    """
    records = [_record(quality_status="exclude", eligibility_status="eligible")]
    result = map_dataset_gated(records)
    grouped, report = result.grouped_candidates, result.eligibility_report

    assert grouped, "quality_status=exclude 的记录只要 eligible 就必须进入映射"
    assert sum(len(v) for v in grouped.values()) > 0
    assert report["quality_exclude"] == 1
    assert report["mapping_eligible_records"] == 1


def test_benchmark_duplicate_does_not_affect_eligibility():
    """A1 的内容重复只是质量信号，不改映射资格。

    两条 character_name + query + reference_answer 完全相同、profile 都完好的
    记录：第二条会被 A1 判成 exclude（不适合作为第二个独立 benchmark 样本），
    但它的 profile 照样能抽人设事实，mapping_eligibility 必须仍是 eligible。

    这条专门拦截把实现偷懒写成：
        "ineligible" if quality_status == "exclude" else "eligible"
    """
    raw_item = {
        "character_name": "张三",
        "character_profile": _LONG_PROFILE,
        "user_name": "用户",
        "messages": {"output": {"query": "你平时做什么？", "answer": "我修钟表。"}},
        "response_messages": {"response": "我平时在修老式钟表。"},
        "dialogue": [{"speaker": "user", "text": f"第{i}句"} for i in range(6)],
        "annotation_score": 3,
    }
    processed, report = process_records([dict(raw_item), dict(raw_item)], lexicon=EMPTY_LEXICON, source_views=materialize_source_views(BOT_ADAPTER, [dict(raw_item), dict(raw_item)]))

    second = processed[1]["processing_metadata"]
    assert "duplicate_character_query_answer_record" in second["quality_assessment"]["hard_errors"]
    assert second["quality_assessment"]["quality_status"] == "exclude"
    assert second["mapping_eligibility"]["status"] == "eligible"
    assert second["mapping_eligibility"]["reasons"] == []
    assert report["duplicate_records_excluded"] == 1


# ---------------------------------------------------------------------------
# 二、A1 侧四个 blocker 各自独立成立
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "kwargs, expected_reason",
    [
        (dict(profile_text="太短", facts=["某条事实"], name="张三"), "profile_too_short"),
        (dict(profile_text=_LONG_PROFILE, facts=["某条事实"], name="  "), "missing_character_name"),
        (dict(profile_text=_LONG_PROFILE, facts=[], name="张三"), "no_cleaned_profile_facts"),
    ],
)
def test_each_blocker_marks_ineligible(kwargs, expected_reason):
    block = mapping_eligibility(
        {"character_name": kwargs["name"]},
        kwargs["profile_text"],
        kwargs["facts"],
        "sentence_text",
    )
    assert block["status"] == "ineligible"
    assert block["reasons"] == [expected_reason]


def test_unregistered_parse_mode_is_ineligible():
    """parse_profile() 当前只返回四种模式，所以这条在生产路径上不可触发。

    保留它是因为枚举的作用正是 fail-closed：将来新增一种 profile 形态而忘了
    登记时，未登记的形态必须被判成不可映射，而不是默认按 eligible 放行。
    """
    block = mapping_eligibility(
        {"character_name": "张三"}, _LONG_PROFILE, ["某条事实"], "some_future_shape"
    )
    assert block["status"] == "ineligible"
    assert block["reasons"] == ["unsupported_profile_shape"]


def test_reasons_use_frozen_order_not_set_order():
    """同时命中多个 blocker 时，reasons 的顺序必须是冻结顺序。

    直接从 set 输出会让字节随哈希顺序漂移，产物就不再确定——这正是 #35 刚
    修完的那类问题，不能在新字段上重新引入。
    """
    block = mapping_eligibility({"character_name": ""}, "短", [], "unknown_shape")
    assert block["reasons"] == list(MAPPING_ELIGIBILITY_REASONS)


def test_eligible_record_has_empty_reasons():
    block = mapping_eligibility({"character_name": "张三"}, _LONG_PROFILE, ["某条事实"], "sentence_text")
    assert block == {
        "schema_version": MAPPING_ELIGIBILITY_SCHEMA_VERSION,
        "status": "eligible",
        "reasons": [],
    }


def test_every_processed_record_carries_eligibility():
    """250 条也好 2 条也好，每条都必须有这个字段——缺失不得被解释为 eligible。"""
    raw = [
        {"character_name": "张三", "character_profile": _LONG_PROFILE,
         "messages": {"output": {"query": "q", "answer": "a"}}},
        {"character_name": "", "character_profile": "短", "messages": {}},
    ]
    processed, report = process_records(raw, lexicon=EMPTY_LEXICON, source_views=materialize_source_views(BOT_ADAPTER, raw))
    assert all("mapping_eligibility" in r["processing_metadata"] for r in processed)
    assert report["mapping_eligibility_statuses"]["ineligible"] >= 1


# ---------------------------------------------------------------------------
# 三、八种违约一律 fail-fast
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "record_kwargs, expected_fragment",
    [
        (dict(omit_eligibility=True), "缺少 mapping_eligibility"),
        (dict(schema_version="a1_mapping_eligibility_v9.9"), "未知 schema_version"),
        (dict(eligibility_status="maybe", eligibility_reasons=[]), "未知 status"),
        (dict(eligibility_block={"schema_version": MAPPING_ELIGIBILITY_SCHEMA_VERSION,
                                 "status": "eligible", "reasons": "profile_too_short"}),
         "reasons 必须是字符串数组"),
        (dict(eligibility_status="eligible", eligibility_reasons=["profile_too_short"]),
         "status=eligible 但 reasons 非空"),
        (dict(eligibility_status="ineligible", eligibility_reasons=[]),
         "status=ineligible 但 reasons 为空"),
        (dict(eligibility_status="ineligible", eligibility_reasons=["profile_smells_bad"]),
         "未知 reason"),
        (dict(eligibility_status="ineligible",
              eligibility_reasons=["profile_too_short", "profile_too_short"]),
         "reasons 存在重复项"),
    ],
)
def test_contract_violations_fail_fast(record_kwargs, expected_fragment):
    records = [_record(**record_kwargs)]
    with pytest.raises(MappingEligibilityContractError, match=expected_fragment):
        map_dataset(records)


def test_missing_processing_metadata_fails_fast():
    with pytest.raises(MappingEligibilityContractError, match="缺少 processing_metadata"):
        map_dataset([{"character_profile": _LONG_PROFILE}])


def test_non_object_eligibility_fails_fast():
    with pytest.raises(MappingEligibilityContractError, match="必须是对象"):
        map_dataset([_record(eligibility_block="eligible")])


# ---------------------------------------------------------------------------
# 四、四条调用路径都绕不过门禁
# ---------------------------------------------------------------------------

def _bad_records() -> list[dict]:
    return [_record(omit_eligibility=True)]


def test_map_dataset_path_cannot_bypass():
    with pytest.raises(MappingEligibilityContractError):
        map_dataset(_bad_records())


def test_prepare_risk_calibrated_candidates_path_cannot_bypass():
    with pytest.raises(MappingEligibilityContractError):
        prepare_risk_calibrated_candidates(_bad_records())


def test_run_layer1_path_cannot_bypass(tmp_path):
    import json

    input_path = tmp_path / "records.json"
    input_path.write_text(json.dumps(_bad_records(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(MappingEligibilityContractError):
        run(input_path, tmp_path / "out")


def test_calibration_builder_path_cannot_bypass():
    from evaluation.characterbench.calibration.build_calibration_set import (
        build_calibration_core,
    )

    with pytest.raises(MappingEligibilityContractError):
        build_calibration_core(_bad_records())


# ---------------------------------------------------------------------------
# 五、occurrence 身份重复：fail-fast，不折叠
# ---------------------------------------------------------------------------

def _candidate(record_uid: str, fact_text: str = "性格沉稳内敛") -> MappingCandidate:
    return MappingCandidate(
        persona_id="p1",
        character_name="张三",
        source_record_uid=record_uid,
        source_domain="身份背景",
        source_fact_text=fact_text,
        segment_index=0,
        raw_fact_text=fact_text,
        mapping_method="rule",
        mapping_confidence=0.9,
        mapping_status="auto_mapped",
        mapping_reason="测试",
        context_dependent=False,
        constraint_type_candidate="identity_fact",
        subtype_candidate="personality",
        value="沉稳内敛",
    )


def test_duplicate_occurrence_identity_fails_fast():
    """同一个 occurrence 身份出现两次是流水线不变式被破坏，不是脏数据。"""
    c = _candidate("uid_001")
    duplicate = _candidate("uid_001")
    with pytest.raises(DuplicateSourceOccurrenceError, match="duplicate_source_occurrence"):
        _dedup([c, duplicate])


def test_distinct_occurrences_supporting_one_candidate_are_kept():
    """两个不同来源支持同一条候选是正常的：合并成一条，occurrence_count = 2。"""
    result = _dedup([_candidate("uid_001"), _candidate("uid_002")])
    assert len(result) == 1
    assert result[0].occurrence_count == 2
    assert len(result[0].source_occurrences) == 2


def test_duplicate_occurrence_error_leaks_no_content():
    """异常里不得出现角色名、正文、record_uid 或 candidate ID 本身。"""
    from evaluation.characterbench.mapping.layer1_mapper import _stable_candidate_id

    c = _candidate("uid_001", fact_text="他的妈妈是李红")
    with pytest.raises(DuplicateSourceOccurrenceError) as excinfo:
        _dedup([c, _candidate("uid_001", fact_text="他的妈妈是李红")])

    message = str(excinfo.value)
    for forbidden in ("张三", "李红", "他的妈妈是李红", "uid_001"):
        assert forbidden not in message
    assert _stable_candidate_id(c.dedup_key()) not in message
    assert "duplicate_count=1" in message


# ---------------------------------------------------------------------------
# 六、聚合报告：只有计数，没有逐记录信息
# ---------------------------------------------------------------------------

def test_gate_report_is_pure_aggregate():
    records = [
        _record(record_uid="uid_001", quality_status="pass"),
        _record(record_uid="uid_002", quality_status="review"),
        _record(record_uid="uid_003", quality_status="exclude",
                eligibility_status="ineligible", eligibility_reasons=["profile_too_short"]),
    ]
    eligible, report = gate_records(records)

    assert len(eligible) == 2
    assert report == {
        "mapping_eligibility_gate_version": MAPPING_ELIGIBILITY_GATE_VERSION,
        "input_records": 3,
        "quality_pass": 1,
        "quality_review": 1,
        "quality_exclude": 1,
        "mapping_eligible_records": 2,
        "mapping_ineligible_records": 1,
        "mapping_ineligible_reasons": {"profile_too_short": 1},
    }

    serialized = repr(report)
    for forbidden in ("uid_001", "uid_002", "uid_003", "张三", _LONG_PROFILE):
        assert forbidden not in serialized


def test_gate_error_message_carries_position_not_identity():
    """异常要能定位到"第几条"，但不能带 record_uid、角色名或正文。"""
    records = [_record(record_uid="uid_001"), _record(record_uid="uid_bad", omit_eligibility=True)]
    with pytest.raises(MappingEligibilityContractError) as excinfo:
        gate_records(records)

    message = str(excinfo.value)
    assert "#1" in message
    for forbidden in ("uid_bad", "张三", _LONG_PROFILE):
        assert forbidden not in message


def test_validate_returns_the_block_for_valid_records():
    block = validate_mapping_eligibility(_record(), 0)
    assert block["status"] == "eligible"


# ---------------------------------------------------------------------------
# 七、ineligible 记录不得通过 persona 同名冲突这条侧路影响 A3
# ---------------------------------------------------------------------------
#
# 门禁只挡住"生成候选"是不够的。同名冲突检测如果拿到全量 records，一条从未
# 产出任何候选的 ineligible 记录仍会：进 collision_report、把同名的 eligible
# persona 标成 persona_resolution_pending、把它的候选整体推进 MR0、改变校准
# 分组。而 profile_too_short 那类记录 profile 极短，与正常 profile 的重叠率
# 几乎必然低于 0.3 阈值——所以这不是偶发碰撞，是系统性污染。

def _named_record(uid_: str, name: str, profile: str, *, eligible: bool) -> dict:
    r = _record(
        record_uid=uid_,
        character_name=name,
        eligibility_status="eligible" if eligible else "ineligible",
        eligibility_reasons=None if eligible else ["profile_too_short"],
    )
    r["character_profile"] = profile
    return r


def test_ineligible_record_does_not_trigger_persona_collision():
    """同名、profile 完全不同，但其中一条 ineligible。

    ineligible 那条根本没进映射链，不该让对方背上 persona_resolution_pending。
    """
    a = _named_record("uid_a", "同名角色", _LONG_PROFILE, eligible=True)
    b = _named_record("uid_b", "同名角色", "短", eligible=False)

    ctx = prepare_risk_calibrated_candidates([a, b])

    assert ctx.eligibility_report["mapping_eligible_records"] == 1
    assert ctx.collision_report["duplicate_character_names"] == 0
    assert ctx.collision_report["profiles_needing_merge_review_count"] == 0
    assert ctx.pending_persona_ids == set()
    assert ctx.all_candidates, "eligible 那条必须正常产出候选"
    assert all(not c.persona_resolution_pending for c in ctx.all_candidates)
    assert all(c.mapping_risk_tier != "MR0" for c in ctx.all_candidates)
    assert all(c.source_record_uid != "uid_b" for c in ctx.all_candidates)


def test_collision_is_computed_over_eligible_records_only():
    """两个 eligible + 一个 ineligible 同名：冲突只基于两个 eligible 计算。"""
    a = _named_record("uid_a", "同名角色", "甲的完整简介：机械工程师，喜欢修复老式钟表，性格沉稳。", eligible=True)
    b = _named_record("uid_b", "同名角色", "乙的完整简介：远洋船长，热爱航海与天文观测，脾气火爆。", eligible=True)
    c = _named_record("uid_c", "同名角色", "短", eligible=False)

    ctx = prepare_risk_calibrated_candidates([a, b, c])
    review = ctx.collision_report["profiles_needing_merge_review"]

    assert ctx.collision_report["duplicate_character_names"] == 1
    assert len(review) == 1
    # 只有两个 eligible 进入这份报告，ineligible 的 uid_c 不在其中
    assert review[0]["record_count"] == 2
    assert review[0]["record_uids"] == ["uid_a", "uid_b"]


# ---------------------------------------------------------------------------
# 八、门禁失败不得留下上一轮的正式产物
# ---------------------------------------------------------------------------

def test_gate_failure_clears_previous_owned_outputs(tmp_path):
    """失败后目录里若还留着上一轮完整产物，自动化和人都会当成本次结果。

    宁可失败后什么都没有，也不能留下一套看起来完整、实则版本不明的产物。
    """
    import json

    out = tmp_path / "out"
    out.mkdir()
    stale = {
        "layer1_candidates.json": '[{"stale": true}]',
        "layer1_summary.json": '{"stale": true}',
        "layer1_candidates.csv": "stale\n",
    }
    for name, content in stale.items():
        (out / name).write_text(content, encoding="utf-8")
    preview = out / "personas_preview"
    preview.mkdir()
    (preview / "persona_stale.yaml").write_text("stale: true\n", encoding="utf-8")
    # 本工具不拥有的文件必须原样保留
    (out / "README_local.md").write_text("人写的说明，不该被删\n", encoding="utf-8")

    bad_input = tmp_path / "records.json"
    bad_input.write_text(json.dumps(_bad_records(), ensure_ascii=False), encoding="utf-8")

    with pytest.raises(MappingEligibilityContractError):
        run(bad_input, out)

    for name in stale:
        assert not (out / name).exists(), f"{name} 属于本工具产物，门禁失败后必须已清除"
    assert not preview.exists(), "personas_preview/ 必须已清除"
    assert (out / "README_local.md").read_text(encoding="utf-8") == "人写的说明，不该被删\n"


# ---------------------------------------------------------------------------
# 九、reasons 的冻结顺序是合同的一部分，消费侧也要校验
# ---------------------------------------------------------------------------

def test_reasons_out_of_frozen_order_fail_fast():
    """只查集合的话，乱序 reasons 能一路通过。

    但它序列化出来的字节与生产侧不同——同一条记录于是有了两种合法字节表示，
    而本轮刚为此在生产侧钉死了输出顺序。消费侧不跟上，那道约束就只是单边的。
    """
    records = [_record(
        eligibility_status="ineligible",
        eligibility_reasons=["no_cleaned_profile_facts", "profile_too_short"],
    )]
    with pytest.raises(MappingEligibilityContractError, match="未按冻结顺序排列"):
        map_dataset(records)


def test_reasons_in_frozen_order_pass():
    records = [_record(
        eligibility_status="ineligible",
        eligibility_reasons=["profile_too_short", "no_cleaned_profile_facts"],
    )]
    _, report = gate_records(records)
    assert report["mapping_ineligible_records"] == 1


# ---------------------------------------------------------------------------
# 十、枚举与 schema 版本绑定
# ---------------------------------------------------------------------------

def test_schema_version_is_bound_to_the_reason_enum():
    """两侧共享同一个常量，所以"枚举变了但版本没变"对两侧同时隐形。

    把字面量钉在测试里，是让这件事必须被显式决定：加第五个 reason 时这条会红，
    改测试的人不得不同时回答"schema_version 要不要升"。
    """
    assert MAPPING_ELIGIBILITY_SCHEMA_VERSION == "a1_mapping_eligibility_v0.1"
    assert MAPPING_ELIGIBILITY_REASONS == (
        "profile_too_short",
        "missing_character_name",
        "no_cleaned_profile_facts",
        "unsupported_profile_shape",
    )
