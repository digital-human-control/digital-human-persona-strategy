"""
端到端可复现性测试：同一批record，正序跑一遍、倒序跑一遍，产物文件应该
完全一致（不只是逻辑内容一致，行顺序也要一致）。这是集成测试，真的调用
run_layer1.run()写文件到磁盘，不是只测内部数据结构。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.characterbench.mapping.run_layer1 import run
from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
)


def _fake_full_record(character_name: str, record_uid: str, facts: list[str],
                       raw_domain: str = "身份背景", annotation_score: int = 3,
                       profile_text: str = "",
                       eligibility_status: str = "eligible",
                       eligibility_reasons: list[str] | None = None) -> dict:
    return {
        "character_profile": profile_text or f"{character_name}的简介文本占位",
        "annotation_score": annotation_score,
        "processing_metadata": {
            "normalized_character_name": character_name,
            "record_uid": record_uid,
            "domain_metadata": {"raw_domain": raw_domain},
            "cleaned_profile_facts": facts,
            "quality_assessment": {"semantic_support_review_pending": False},
            "mapping_eligibility": {
                "schema_version": MAPPING_ELIGIBILITY_SCHEMA_VERSION,
                "status": eligibility_status,
                "reasons": eligibility_reasons or [],
            },
        },
    }


def _build_dataset() -> list[dict]:
    return [
        _fake_full_record("张三", "uid_001", ["性格开朗热情", "妈妈是李红"], annotation_score=1),
        _fake_full_record("李四", "uid_002", ["朋友是王五", "喜欢弹吉他"]),
        _fake_full_record("重名角色", "uid_003", ["背景A"], profile_text="完全不同的简介甲"),
        _fake_full_record("重名角色", "uid_004", ["背景B"], profile_text="完全不同的简介乙,内容差异很大"),
        _fake_full_record("赵六", "uid_005", ["妻子是钱七"]),
    ]


def test_forward_and_reversed_input_produce_identical_output_files(tmp_path):
    records = _build_dataset()

    forward_input = tmp_path / "forward.json"
    forward_input.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    forward_out = tmp_path / "forward_out"

    reversed_input = tmp_path / "reversed.json"
    reversed_input.write_text(json.dumps(list(reversed(records)), ensure_ascii=False), encoding="utf-8")
    reversed_out = tmp_path / "reversed_out"

    run(forward_input, forward_out)
    run(reversed_input, reversed_out)

    forward_candidates = (forward_out / "layer1_candidates.json").read_text(encoding="utf-8")
    reversed_candidates = (reversed_out / "layer1_candidates.json").read_text(encoding="utf-8")
    assert forward_candidates == reversed_candidates, \
        "同一批记录换个输入顺序，candidates.json应该字节级一致"

    forward_summary = json.loads((forward_out / "layer1_summary.json").read_text(encoding="utf-8"))
    reversed_summary = json.loads((reversed_out / "layer1_summary.json").read_text(encoding="utf-8"))
    assert forward_summary == reversed_summary, \
        "同一批记录换个输入顺序，summary.json（含persona_resolution里的record_uids顺序）应该完全一致"


# ---------- summary 的风险统计 ----------

def _both_risk_flags_dataset() -> list[dict]:
    """专门构造三种情况都非空的数据，_build_dataset()不行——它那两条"重名角色"
    的简介bigram重合度0.375，高于0.3的判定线，实际不会触发同名冲突。
    uid_102这条同时满足两个flag：所属persona有同名冲突，且第二分句以"他的"
    承接，是跨分句指代。"""
    return [
        _fake_full_record("同名角色", "uid_101", ["背景甲"], profile_text="甲甲甲甲甲甲甲甲"),
        _fake_full_record("同名角色", "uid_102", ["妈妈是李红,他的爸爸是王强"],
                          profile_text="乙乙乙乙乙乙乙乙"),
        _fake_full_record("孙八", "uid_103", ["妻子是钱七,她的哥哥是周九"]),
    ]


def test_summary_risk_flag_counts_reconcile_with_mr0_total(tmp_path):
    """MR0 只是个合计数，看不出是同名冲突还是跨分句指代造成的，而两批人工
    校准集正是按这两个 flag 分的。这里钉住容斥关系：
    persona_resolution_pending + context_dependent - both == MR0。
    前两项各自是总数（含交集），不是互斥计数——如果哪天有人改成互斥口径，
    这条会红。三项都断言非零，避免全 0 时容斥关系恒成立、测试变成空转。"""
    records = _both_risk_flags_dataset()
    input_path = tmp_path / "in.json"
    input_path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")

    summary = run(input_path, tmp_path / "out")

    flags = summary["mapping_risk_flag_counts"]
    mr0 = summary["mapping_risk_tier_counts"].get("MR0", 0)
    assert set(flags) == {"persona_resolution_pending", "context_dependent", "both"}
    assert flags["persona_resolution_pending"] + flags["context_dependent"] - flags["both"] == mr0
    assert flags["persona_resolution_pending"] > 0
    assert flags["context_dependent"] > 0
    assert flags["both"] > 0


# ---------- 重复使用同一output_dir，不应残留上一次的产物 ----------

def test_rerun_same_output_dir_removes_stale_preview(tmp_path):
    output_dir = tmp_path / "output"

    with_relation = [_fake_full_record("测试角色", "uid_a", ["妈妈是李红"])]
    without_relation = [_fake_full_record("另一个角色", "uid_b", ["他觉得这样很好"])]

    input_1 = tmp_path / "in1.json"
    input_1.write_text(json.dumps(with_relation, ensure_ascii=False), encoding="utf-8")
    run(input_1, output_dir)
    assert list((output_dir / "personas_preview").glob("*.yaml")), "第一次运行应该产出预览文件"

    input_2 = tmp_path / "in2.json"
    input_2.write_text(json.dumps(without_relation, ensure_ascii=False), encoding="utf-8")
    run(input_2, output_dir)
    assert not list((output_dir / "personas_preview").glob("*.yaml")), \
        "第二次运行没有auto候选，不应该还留着第一次的预览文件"


def test_successful_rerun_removes_old_promotion_failures_file(tmp_path):
    output_dir = tmp_path / "output"
    (output_dir / "personas_preview").mkdir(parents=True)
    (output_dir / "promotion_failures.json").write_text("[]", encoding="utf-8")

    normal_input = tmp_path / "in.json"
    normal_input.write_text(json.dumps(_build_dataset(), ensure_ascii=False), encoding="utf-8")
    run(normal_input, output_dir)

    assert not (output_dir / "promotion_failures.json").exists(), \
        "这次运行没有promotion失败，不应该还留着上一次的promotion_failures.json"


# ---------- CSV里的列表字段必须能被无歧义地解析回原始列表 ----------

def test_csv_list_fields_round_trip_via_json_not_naive_join(tmp_path):
    """source_record_uids/source_domains/source_annotation_scores这三个列表
    字段，之前用"|".join()写CSV，理论上如果某个record_uid恰好含"|"字符就会
    解析歧义。统一改成JSON编码后，csv.DictReader读回来的每个值都应该能被
    json.loads()还原成列表，不用再自己按"|"切。"""
    import csv as csv_module

    output_dir = tmp_path / "output"
    dataset_input = tmp_path / "in.json"
    # 两条record共享同一个逻辑候选，确保跑出来的CSV里source_record_uids等
    # 字段是长度>1的真实列表，不是csv看不出区别的单元素情况
    records = [
        _fake_full_record("重复角色", "uid_x", ["性格开朗"], raw_domain="身份背景", annotation_score=2),
        _fake_full_record("重复角色", "uid_y", ["性格开朗"], raw_domain="观点", annotation_score=1),
    ]
    dataset_input.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    run(dataset_input, output_dir)

    with (output_dir / "layer1_candidates.csv").open(encoding="utf-8") as f:
        rows = list(csv_module.DictReader(f))

    target = next(r for r in rows if r["persona_id"].startswith("persona_重复角色"))
    uids = json.loads(target["source_record_uids"])
    domains = json.loads(target["source_domains"])
    scores = json.loads(target["source_annotation_scores"])
    assert uids == ["uid_x", "uid_y"]
    assert domains == ["观点", "身份背景"]
    assert scores == [1, 2]


def test_all_csv_list_fields_are_valid_json_on_every_row(tmp_path):
    """v4.10新增了source_fact_texts/segment_indices两个字段，但CSV导出当时
    漏掉了，只有前三个列表字段过了json编码——这次对全部5个列表字段做校验。
    用的是本文件里的小型构造数据集(_build_dataset())，不是真实250条数据——
    单元测试保持小而快，真实250条产出的CSV校验放在下面的
    verify_release_csv.py里单独跑，不耦合进日常跑的测试套件。"""
    import csv as csv_module

    output_dir = tmp_path / "output"
    dataset_input = tmp_path / "in.json"
    dataset_input.write_text(json.dumps(_build_dataset(), ensure_ascii=False), encoding="utf-8")
    run(dataset_input, output_dir)

    list_fields = ("source_record_uids", "source_domains", "source_annotation_scores",
                   "source_fact_texts", "segment_indices", "mapping_risk_flags")
    with (output_dir / "layer1_candidates.csv").open(encoding="utf-8") as f:
        rows = list(csv_module.DictReader(f))
    assert rows, "测试数据集应该至少产出一条候选"
    for row in rows:
        for field_name in list_fields:
            parsed = json.loads(row[field_name])
            assert isinstance(parsed, list), f"{field_name}解析结果应该是list，实际是{type(parsed)}"


def test_nonempty_mapping_risk_flags_round_trip_as_json(tmp_path):
    """mapping_risk_flags 必须用非空值验证，空列表验不出这个缺陷。

    csv.DictWriter 对没经过 json.dumps 的 list 会退回 str(list)：
        []                      -> "[]"                     恰好是合法 JSON
        ["context_dependent"]   -> "['context_dependent']"  单引号，不是合法 JSON

    也就是说只要测试数据里全是空 flags，缺陷就完全隐形。上面那条按行遍历的
    测试也一样——它能过，仅仅因为构造数据集里恰好没有非空 flags 的行。

    真实固定输入里有 92 条 MR0，其中带非空 flags，因此这不是理论问题：
    修复前真实 CSV 里已经存在解析不回来的单元格。"""
    import csv as csv_module

    # 复用 _both_risk_flags_dataset()，不用 _build_dataset()——后者实测一条非空
    # flags 都产不出来（那两条"重名角色"的简介 bigram 重合度 0.375，高于 0.3 的
    # 判定线，根本不触发同名冲突），拿它测这条会静默空转。
    output_dir = tmp_path / "output"
    dataset_input = tmp_path / "in.json"
    dataset_input.write_text(
        json.dumps(_both_risk_flags_dataset(), ensure_ascii=False), encoding="utf-8"
    )
    run(dataset_input, output_dir)

    with (output_dir / "layer1_candidates.csv").open(encoding="utf-8") as f:
        rows = list(csv_module.DictReader(f))

    # json.loads 本身就是这条测试的断言：修复前这里是 "['context_dependent']"，
    # 单引号会直接抛 JSONDecodeError。
    nonempty = [json.loads(r["mapping_risk_flags"]) for r in rows
                if json.loads(r["mapping_risk_flags"])]
    assert nonempty, "构造数据集必须产出至少一行非空 mapping_risk_flags，否则这条测试是空转"
    for flags in nonempty:
        assert isinstance(flags, list)
        assert all(isinstance(f, str) for f in flags)

    seen = {f for flags in nonempty for f in flags}
    assert "context_dependent" in seen
    assert "persona_resolution_pending" in seen


# ---------- 共享映射链 ----------

from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext, prepare_risk_calibrated_candidates,
)


def test_prepare_returns_fully_graded_candidates():
    """校准 builder 拿到的候选必须已经定级完成，不需要自己再补一遍。"""
    ctx = prepare_risk_calibrated_candidates(_both_risk_flags_dataset())

    assert isinstance(ctx, MappingRunContext)
    assert ctx.all_candidates
    assert all(c.mapping_risk_tier is not None for c in ctx.all_candidates)
    assert all(c.source_occurrences for c in ctx.all_candidates)


def test_prepare_propagates_persona_resolution_pending():
    ctx = prepare_risk_calibrated_candidates(_both_risk_flags_dataset())

    assert ctx.pending_persona_ids
    for pid in ctx.pending_persona_ids:
        assert all(c.persona_resolution_pending for c in ctx.grouped_candidates[pid])


def test_run_and_prepare_produce_identical_mr_sets(tmp_path):
    """#19：run_layer1 和 calibration builder 必须走同一条链。两边各写一份的话，
    persona 冲突阈值或传播方式一调整，MR 集合就会悄悄分叉，而没有任何现有
    检查会发现——只比较Counter总数挡不住"两条候选互换等级"这类改动
    （一条MR1→MR2、另一条MR2→MR1，每档计数都不变，集合却已经不同）。
    所以这里逐候选比对mapping_candidate_id -> mapping_risk_tier，一份来自
    ctx.all_candidates，另一份来自run()实际写盘的layer1_candidates.json。"""
    records = _both_risk_flags_dataset()
    input_path = tmp_path / "in.json"
    input_path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    output_dir = tmp_path / "out"

    summary = run(input_path, output_dir)
    ctx = prepare_risk_calibrated_candidates(records)

    ctx_tier_by_id = {c.mapping_candidate_id: c.mapping_risk_tier for c in ctx.all_candidates}
    written_candidates = json.loads((output_dir / "layer1_candidates.json").read_text(encoding="utf-8"))
    written_tier_by_id = {c["mapping_candidate_id"]: c["mapping_risk_tier"] for c in written_candidates}
    assert ctx_tier_by_id == written_tier_by_id

    ctx_flags = {
        "persona_resolution_pending": sum(1 for c in ctx.all_candidates if c.persona_resolution_pending),
        "context_dependent": sum(1 for c in ctx.all_candidates if c.context_dependent),
        "both": sum(1 for c in ctx.all_candidates
                    if c.persona_resolution_pending and c.context_dependent),
    }
    assert ctx_flags == summary["mapping_risk_flag_counts"]


def test_prepare_is_order_independent():
    forward = prepare_risk_calibrated_candidates(_both_risk_flags_dataset())
    backward = prepare_risk_calibrated_candidates(list(reversed(_both_risk_flags_dataset())))

    assert sorted(c.mapping_candidate_id for c in forward.all_candidates) == \
           sorted(c.mapping_candidate_id for c in backward.all_candidates)
    assert forward.pending_persona_ids == backward.pending_persona_ids


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
