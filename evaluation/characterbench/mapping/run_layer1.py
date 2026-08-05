"""
evaluation.characterbench.mapping.run_layer1

跑 A3-L1：读取A1预处理产出的250条记录 -> 自动映射候选（去重后）-> 导出：
  - layer1_candidates.json / .csv   全部候选，按mapping_risk_tier排序，
                                     供A3-MC风险校准和A3-L2人工确认使用
  - layer1_summary.json             统计（含MR分层与风险flag计数）+ persona同名冲突报告
  - personas_preview/*.yaml         仅用auto_mapped候选生成的预览（非正式产出，
                                     同名冲突未解决的persona不生成预览）

用法：
    python -m evaluation.characterbench.mapping.run_layer1 <all_processed_records.json路径> <输出目录>

A3-L1.5扩展点（未实现，见 docs/characterbench/layer1_5_design.md 和
layer1_5_types.py）：
    未来A3-L1.5会读取这里产出的 layer1_candidates.json，按mapping_risk_tier
    筛选（MR0优先，其次MR1），把结果写到一个新的 layer1_5_proposals.json
    文件里——不会修改这个模块产出的任何文件，这个模块本身保持纯规则、
    确定性、不依赖网络。

    筛选口径刻意不写成"只挑needs_review"：persona_resolution_pending是映射
    完成后追加的标记，不改变mapping_status，所以auto_mapped的候选同样可能
    落进MR0，按状态筛会把这类候选漏掉。
"""
from __future__ import annotations

import csv
import json
import math
import random
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from persona_schema.loader import save_persona

from ..artifact_io import write_characterbench_pipeline_json_v1
from .layer1_mapper import (
    _AUTO_MAPPED_THRESHOLD,
    _RISK_TIERS,
    MappingCandidate,
    apply_mapping_risk,
    map_dataset_gated,
    validate_mapping_risk_assignment,
)
from .promote import PromotionError, promote_auto_mapped

# 等级表本身定义在layer1_mapper，这里只派生排序权重，不重列一遍MR0-MR5
_RISK_TIER_ORDER = {tier: i for i, tier in enumerate(_RISK_TIERS)}
_AUDIT_SAMPLE_RATE = 0.10
_AUDIT_SAMPLING_SEED = 20260723


def auto_mapped_audit_pool(candidates: list[MappingCandidate]) -> list[MappingCandidate]:
    """发布审计池：全部mapping_status==auto_mapped的候选，与mapping_risk_tier正交。

    刻意不按MR等级筛选。auto_mapped且persona_resolution_pending的候选会落进
    MR0（归属未解决属于发布阻塞级风险），但它依然是auto_mapped，依然必须有
    审计记录——verify_release_csv的门禁核对的是全部auto_mapped候选，用MR5
    推导审计范围会让这类候选悄悄漏出门禁。
    """
    return [c for c in candidates if c.mapping_status == "auto_mapped"]

_OWNED_OUTPUT_FILES = (
    "layer1_candidates.json",
    "layer1_candidates.csv",
    "layer1_summary.json",
    "promotion_failures.json",
)


def _prepare_output_dir(output_dir: Path) -> None:
    """重复用同一个output_dir跑，之前不会清理上一次的产物——第二次运行如果
    没有任何auto候选，summary会正确写0，但上一次残留的personas_preview/*.yaml
    还在磁盘上，造成"summary说的是这次，目录里混着上次"。只清理这个工具自己
    管理的文件/目录，不动output_dir里其他人放的东西（比如说明文档）。"""
    output_dir.mkdir(parents=True, exist_ok=True)

    preview_dir = output_dir / "personas_preview"
    if preview_dir.exists():
        shutil.rmtree(preview_dir)

    for filename in _OWNED_OUTPUT_FILES:
        (output_dir / filename).unlink(missing_ok=True)


def _char_bigrams(text: str) -> set[str]:
    text = text or ""
    return {text[i:i + 2] for i in range(len(text) - 1)} or {text}


def _profile_overlap_ratio(a: str, b: str) -> float:
    ba, bb = _char_bigrams(a), _char_bigrams(b)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


def _detect_persona_name_collisions(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        by_name[r["processing_metadata"]["normalized_character_name"]].append(r)

    duplicate_names = {name: recs for name, recs in by_name.items() if len(recs) > 1}
    profiles_needing_merge_review = []
    for name, recs in duplicate_names.items():
        profiles = [r["character_profile"] if isinstance(r["character_profile"], str)
                    else json.dumps(r["character_profile"], ensure_ascii=False) for r in recs]
        min_overlap = min(
            _profile_overlap_ratio(profiles[i], profiles[j])
            for i in range(len(profiles)) for j in range(i + 1, len(profiles))
        )
        if min_overlap < 0.3:
            profiles_needing_merge_review.append({
                "character_name": name,
                "record_count": len(recs),
                "record_uids": sorted(r["processing_metadata"]["record_uid"] for r in recs),
                "min_profile_overlap_ratio": round(min_overlap, 3),
            })

    # 输入记录顺序不该影响这份报告的行顺序——按character_name排序，
    # 保证倒序重跑同一批记录也能得到完全一样的报告
    profiles_needing_merge_review.sort(key=lambda x: x["character_name"])

    return {
        "duplicate_character_names": len(duplicate_names),
        "profiles_needing_merge_review_count": len(profiles_needing_merge_review),
        "profiles_needing_merge_review": profiles_needing_merge_review,
    }


@dataclass
class MappingRunContext:
    """一次映射链运行的完整结果。run()和校准builder共用。

    grouped_candidates和all_candidates里存的是同一批MappingCandidate对象，
    不是拷贝：run()拿到context之后会继续原地修改它们——按审计抽样结果
    原地标记audit_sample_selected，并对all_candidates原地排序。这是有意
    为之（风险聚合等原地修改必须同时反映到分组视图和扁平视图），但也意味着
    一个context只应该喂给一个消费方；喂给run()之后，它就不再代表刚从
    prepare_risk_calibrated_candidates()拿到时的状态，不要再复用给第二个
    消费方。"""

    grouped_candidates: dict[str, list[MappingCandidate]]
    all_candidates: list[MappingCandidate]
    collision_report: dict[str, Any]
    pending_persona_ids: set[str]
    eligible_records: tuple[dict[str, Any], ...]
    eligibility_report: dict[str, Any]


def prepare_risk_calibrated_candidates(records: list[dict[str, Any]]) -> MappingRunContext:
    """映射 -> persona同名冲突标记 -> 风险定级。

    抽出来是因为run()和A3-MC校准builder都要走这条链。两边各写一份的话，
    persona冲突阈值或传播方式一调整，很容易出现
        run_layer1的MR0集合 != calibration builder的MR0集合
    而这种不一致不会被任何现有检查发现——两边各自都"自洽"。

    只重构编排，不改抽取规则和候选ID。

    这条共享链刻意不包含审计抽样和发布排序：audit_sample_selected的赋值
    （auto_mapped_audit_pool + 固定种子抽样）和all_candidates按
    mapping_risk_tier/persona_id/mapping_candidate_id的最终排序都只在
    run()里发生，不在这里。直接调用本函数拿到的候选，
    audit_sample_selected恒为False——未来如果有校准builder直接读这个
    标记来筛审计样本，会静默拿到空集。
    """
    # 门禁在map_dataset内部执行：ineligible记录不进入候选生成，非法/缺失的
    # mapping_eligibility直接fail-fast。已经去重，candidate_id顺序无关。
    result = map_dataset_gated(records)
    grouped = result.grouped_candidates
    eligibility_report = result.eligibility_report

    # ---- persona同名冲突：先判定，再传播成候选级别的pending标记 ----
    # 只喂eligible记录，不是全量records。喂全量会让门禁形同虚设：同名检测按
    # character_profile算重叠率，profile_too_short那类记录profile极短，与同名
    # eligible记录的重叠率必然低于0.3阈值，于是一条从未产出任何候选的记录，
    # 反而把对方整个persona标成persona_resolution_pending并推进MR0。
    # 不在这里另写一遍status过滤——eligible集合由门禁一处产出，取用即可。
    collision_report = _detect_persona_name_collisions(list(result.eligible_records))
    pending_names = {item["character_name"] for item in collision_report["profiles_needing_merge_review"]}
    # persona_id是名字+hash生成的，同名的两条record会产出同一个persona_id，
    # 所以按名字判定出的pending状态可以直接对应到persona_id粒度
    pending_persona_ids = {
        pid for pid, candidates in grouped.items()
        if candidates and candidates[0].character_name in pending_names
    }
    for pid in pending_persona_ids:
        for c in grouped[pid]:
            c.persona_resolution_pending = True

    apply_mapping_risk(grouped)  # 依赖上面的pending标记，所以放在标记之后调用

    all_candidates = [c for candidates in grouped.values() for c in candidates]
    # 定级必须在这里就完成，下游（写文件、抽样、校准集）都不再补
    validate_mapping_risk_assignment(all_candidates)

    return MappingRunContext(
        grouped_candidates=grouped,
        all_candidates=all_candidates,
        collision_report=collision_report,
        pending_persona_ids=pending_persona_ids,
        eligible_records=result.eligible_records,
        eligibility_report=eligibility_report,
    )


def run(input_path: Path, output_dir: Path) -> dict[str, Any]:
    # 先清目录再算。放在门禁之后的话，门禁fail-fast会让本次命令失败却把上一轮
    # 成功运行的layer1_candidates.json / layer1_summary.json / personas_preview/
    # 原样留在目录里——自动化和人都会把那套旧产物当成本次的结果。宁可失败后
    # 什么都没有，也不能留下一套看起来完整、实则版本不明的产物。
    # _prepare_output_dir()只删本工具自己产出的文件，目录里的无关文件不受影响。
    _prepare_output_dir(output_dir)
    records = json.loads(input_path.read_text(encoding="utf-8"))
    ctx = prepare_risk_calibrated_candidates(records)
    grouped = ctx.grouped_candidates
    all_candidates = ctx.all_candidates
    collision_report = ctx.collision_report
    pending_persona_ids = ctx.pending_persona_ids

    # ---- 审计抽样：池子口径是mapping_status==auto_mapped，跟mapping_risk_tier
    # 正交。不能用MR5推导——auto_mapped且persona_resolution_pending的候选会落
    # MR0，但它仍然要进审计池，否则verify_release_csv的发布门禁会漏项。
    # 固定随机种子保证可复现，抽中的标audit_sample_selected=True ----
    audit_pool = sorted(auto_mapped_audit_pool(all_candidates),
                        key=lambda c: c.mapping_candidate_id)  # 排序保证抽样跟枚举顺序无关
    rng = random.Random(_AUDIT_SAMPLING_SEED)
    sample_size = max(1, math.ceil(len(audit_pool) * _AUDIT_SAMPLE_RATE)) if audit_pool else 0
    for c in rng.sample(audit_pool, min(sample_size, len(audit_pool))):
        c.audit_sample_selected = True

    # 直接下标取权重，不用.get()兜底——上面validate已经拒掉了非法等级，
    # 再留一个静默默认值只会把漏网的错误藏到排序末尾
    all_candidates.sort(key=lambda c: (
        _RISK_TIER_ORDER[c.mapping_risk_tier], c.persona_id, c.mapping_candidate_id,
    ))

    candidates_json = [c.to_dict() for c in all_candidates]
    write_characterbench_pipeline_json_v1(
        output_dir / "layer1_candidates.json", candidates_json
    )
    csv_path = output_dir / "layer1_candidates.csv"
    fieldnames = list(candidates_json[0].keys()) if candidates_json else []
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        # 列表字段统一用JSON编码，不用"|".join()——record_uid/domain/score理论上
        # 不太可能真的含"|"字符，但既然candidate_id那次已经吃过"拼字符串当分隔符
        # 不可靠"的教训，这里三个列表字段(source_record_uids/source_domains/
        # source_annotation_scores)统一处理，不要只修被点名的那一个，留着另外
        # 两个同样的隐患。JSON能保证CSV这一列能被完整、无歧义地解析回原始列表。
        # mapping_risk_flags 是本轮新增的列表字段，必须一起进来：漏了它，
        # csv.DictWriter 会退回 str(list)，非空时写出 ['context_dependent']
        # ——单引号不是合法 JSON，这一列就再也解析不回原始列表。
        # 空列表恰好写成 []（碰巧合法），所以只用空 flags 测是看不出来的。
        _list_fields = ("source_record_uids", "source_domains", "source_annotation_scores",
                        "source_fact_texts", "segment_indices", "mapping_risk_flags")
        for row in candidates_json:
            row = dict(row)
            for field_name in _list_fields:
                row[field_name] = json.dumps(row[field_name], ensure_ascii=False)
            writer.writerow(row)

    status_counts = Counter(c.mapping_status for c in all_candidates)
    method_counts = Counter(c.mapping_method for c in all_candidates)
    type_counts = Counter(c.constraint_type_candidate for c in all_candidates)
    risk_tier_counts = Counter(c.mapping_risk_tier for c in all_candidates)
    # MR0只给出一个合计数，看不出它由哪种风险构成，而两批人工校准集的划分
    # 恰恰按这两个flag走。前两项是各自的总数（都含交集那部分），不是互斥计数；
    # 三者满足 persona_resolution_pending + context_dependent - both == MR0。
    risk_flag_counts = {
        "persona_resolution_pending": sum(1 for c in all_candidates if c.persona_resolution_pending),
        "context_dependent": sum(1 for c in all_candidates if c.context_dependent),
        "both": sum(1 for c in all_candidates
                    if c.persona_resolution_pending and c.context_dependent),
    }
    confidence_buckets = Counter()
    for c in all_candidates:
        if c.mapping_confidence >= 0.8:
            confidence_buckets["high(>=0.8)"] += 1
        elif c.mapping_confidence >= 0.5:
            confidence_buckets["medium(0.5-0.8)"] += 1
        else:
            confidence_buckets["low(<0.5)"] += 1

    records_with_any_candidate = {c.source_record_uid for c in all_candidates} | {
        uid for c in all_candidates for uid in c.source_record_uids
    }
    # 只统计进了映射却没抽出候选的记录。被门禁挡住的记录压根没进映射，把它们
    # 混进来会让这个数从"抽取规则没命中"变成"抽取没命中 + 门禁挡掉"两件事的和，
    # 而这两件事的处理方式完全不同。
    #
    # 直接用 ctx.eligible_records，不在这里重读 mapping_eligibility 字段：那会
    # 形成第二个门禁消费点，将来准入规则一调整，候选链和 summary 可能静默分叉。
    eligible_record_uids = {
        record["processing_metadata"]["record_uid"]
        for record in ctx.eligible_records
    }
    records_without_candidates = eligible_record_uids - records_with_any_candidate
    total_occurrences_before_dedup = sum(c.occurrence_count for c in all_candidates)

    # ---- 预览：只用auto_mapped候选；persona_resolution待定的角色整个跳过，
    #      不生成预览、不计入"已完成"统计，即使它有auto_mapped候选也不算数 ----
    preview_dir = output_dir / "personas_preview"
    clean_persona_count = 0
    partial_persona_count = 0
    empty_persona_count = 0
    resolution_pending_persona_count = 0
    total_duplicate_skipped = 0
    promotion_failures: list[str] = []

    for persona_id, candidates in grouped.items():
        if persona_id in pending_persona_ids:
            resolution_pending_persona_count += 1
            continue
        try:
            preview, report = promote_auto_mapped(persona_id, candidates)
        except PromotionError as e:
            promotion_failures.append(str(e))
            continue
        total_duplicate_skipped += report["duplicate_skipped_count"]
        has_needs_review = any(c.mapping_status == "needs_review" for c in candidates)
        if not preview.identity_facts and not preview.relationships:
            empty_persona_count += 1
            continue
        if has_needs_review:
            partial_persona_count += 1
        else:
            clean_persona_count += 1
        problems = preview.validate()
        if problems:
            promotion_failures.append(f"{persona_id}: validate()未通过 {problems}")
            continue
        save_persona(preview, preview_dir)

    promotion_failure_count = len(promotion_failures)
    promotion_failures_file = None
    if promotion_failures:
        promotion_failures_file = "promotion_failures.json"
        write_characterbench_pipeline_json_v1(
            output_dir / promotion_failures_file, promotion_failures
        )

    summary = {
        "input_records": len(records),
        "mapping_eligibility_gate": ctx.eligibility_report,
        "unique_personas": len(grouped),
        "total_candidates_after_dedup": len(all_candidates),
        "total_occurrences_before_dedup": total_occurrences_before_dedup,
        "duplicates_merged_count": total_occurrences_before_dedup - len(all_candidates),
        "mapping_status_counts": dict(status_counts),
        "mapping_method_counts": dict(method_counts),
        "constraint_type_candidate_counts": dict(type_counts),
        "confidence_bucket_counts": dict(confidence_buckets),
        "mapping_risk_tier_counts": dict(risk_tier_counts),
        "mapping_risk_flag_counts": risk_flag_counts,
        "audit_sampling": {
            "rate": _AUDIT_SAMPLE_RATE,
            "seed": _AUDIT_SAMPLING_SEED,
            "audit_pool_size": len(audit_pool),
            "sampled_count": sum(1 for c in all_candidates if c.audit_sample_selected),
        },
        "auto_mapped_threshold": _AUTO_MAPPED_THRESHOLD,
        "records_without_any_candidate": sorted(records_without_candidates),
        "personas_fully_auto_mapped_no_pending_review": clean_persona_count,
        "personas_partially_auto_mapped_some_pending_review": partial_persona_count,
        "personas_with_zero_auto_mapped_candidates": empty_persona_count,
        "personas_resolution_pending_excluded_from_preview": resolution_pending_persona_count,
        "promotion_duplicate_skipped_count": total_duplicate_skipped,
        "promotion_failure_count": promotion_failure_count,
        "promotion_failures_file": promotion_failures_file,
        "persona_resolution": collision_report,
    }
    write_characterbench_pipeline_json_v1(output_dir / "layer1_summary.json", summary)

    if promotion_failures:
        raise PromotionError(
            f"{promotion_failure_count} 个auto_mapped候选构造失败，详情见 {promotion_failures_file}，"
            f"summary已写入promotion_failure_count，不应该忽略继续跑。"
        )
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        raise SystemExit(2)
    result = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps(result, ensure_ascii=False, indent=2))
