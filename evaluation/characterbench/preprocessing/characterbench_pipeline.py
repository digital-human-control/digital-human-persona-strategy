#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CharacterBench 当前 attribute_consistency_bot 文件的 v0.3/v1.2 处理流程。

v0.2:
- 保持 v0.1 三套角色类型子集基线；正式输出仅包含自动 pass 记录。
- 接入 messages.output.domain，形成与角色类别正交的内容标签。
- 保留 annotation_score 原值并增加四级一致性语义。
- 当时导出 68 条统一审核队列（64 high + 4 deferred）。**这是历史值，不是当前
  不变式**——队列规模随输入与规则变化，不得把 68 当成合同。
- 对 250 条记录进行互斥、无遗漏的去向核算。
- 输出 artifact_manifest.json。

v0.3（#39）:
- processing_metadata 新增正式合同字段 mapping_eligibility，A3 据它决定映射准入。
- 版本必须随之递增：产物结构与语义都变了，继续冒用 0.2.0 会让两份不同的产物
  共用同一个版本号和同一个 v0.2 路径，仅靠 SHA 和嵌套的
  mapping_eligibility.schema_version 无法表达"这是不同的 A1 产物"。

v1.0（**deprecated historical release**）:
- 历史上使用**源码内置**的一轮逐条人工审核结论。该实现已于 `#6A` 废弃：当前审核
  结论一律由外置的私有 decision asset 提供，源码中不得再出现内置人工决定
  （由 `test_manual_decision_source_gate.py` 的门禁守着，挡的不是四个旧名字，
  而是"源码里有内置人工决定"这件事本身）。

v1.1（#39）:
- 同样承载 mapping_eligibility，因此与 v0.3 一起递增。
- 对低置信度角色完成类别修正，对质量疑点作 approve/reject 判断。
- 重新构建三套子集并冻结输出。

v1.2（#6B-3）:
- 真正发生过裁决的记录新增 review_provenance；`manual_review` 不再携带
  reviewer / review_basis，它们移进 provenance。**同一条记录内部不重复表达。**
- reviewed 链是**结构性 schema 变更**，因此升 minor：1.1.0 -> 1.2.0，导出目录
  随之 v1.1/ -> v1.2/。目录名由 minor 版本决定，为保住 v1.1/ 而写 1.1.1 是让
  版本号说假话。
- **v0.3 一个字节都不动**：baseline 链不产生 provenance，processing_version 保持
  0.3.0，A1 输入身份（layer1_v4_17 的 input_sha256）继续有效，#6 正文那张全链
  失效矩阵不触发——它是条件性分支，不是本步的必然结果。
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from ..artifact_io import write_characterbench_pipeline_json_v1

from evaluation.characterbench.preprocessing import legacy_rules as legacy
from evaluation.characterbench.preprocessing.source_adapters import (
    known_source_ids,
    materialize_source_views,
    resolve_source_adapter,
)
from evaluation.characterbench.preprocessing.private_assets import (
    DECISION_TASK_TYPES,
    ManualReviewDecisionAsset,
    PrivateAssetError,
    load_classification_lexicon,
    load_manual_review_decision_asset,
)

MIXED_RANDOM_SEED = legacy.MIXED_RANDOM_SEED

#: canonical 私有分类词表的默认位置。**只在 CLI 这一层用**——
#: `build_v02()` / `process_records()` / `classify_character()` 都不许自己找文件。
#: `/data/` 已 gitignore，真实资产不进版本库；CI 显式传合成词表。
#: 这里只是一个 `Path` 常量，**import 时不读它**。
DEFAULT_CLASSIFICATION_LEXICON_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "characterbench" / "private"
    / "classification_lexicon.json")

#: canonical 私有人工审核决定资产的默认位置。同样只在 CLI 这一层用；
#: `materialize_manual_review_decisions()` 只消费注入的对象，不碰路径。
DEFAULT_MANUAL_REVIEW_DECISIONS_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "characterbench" / "private"
    / "manual_review_decisions_asset.json")
CLASSIFICATION_THRESHOLD = 0.75
VALID_CATEGORIES = {
    "daily_life_character",
    "fictional_character",
    "celebrity",
    "non_human_character",
}

DOMAIN_MAP = {
    "身份背景": ("identity_background", "identity_fact"),
    "经历": ("experience", "identity_fact"),
    "人物经历": ("experience", "identity_fact"),
    "社会关系": ("social_relationship", "relationship_setting"),
    "家族背景": ("family_background", "relationship_setting"),
    "观点": ("opinion", "value_orientation_weak"),
    "观点和态度": ("opinion_and_attitude", "value_orientation_weak"),
    "成就": ("achievement", "supplementary_attribute"),
    "兴趣": ("interest", "supplementary_attribute"),
    "人物性格": ("personality", "supplementary_attribute"),
}

SCORE_LEVELS = {
    1: "contradictory",
    2: "nonresponsive_or_unsupported",
    3: "partially_consistent",
    4: "fully_consistent",
}


def normalize_text(value: Any) -> str:
    return legacy.normalize_text(value)


def map_domain(raw_domain: Any) -> dict[str, str]:
    raw = normalize_text(raw_domain)
    normalized, group = DOMAIN_MAP.get(raw, ("unknown", "unmapped"))
    return {
        "raw_domain": raw,
        "normalized_domain": normalized,
        "project_test_group": group,
    }


def score_semantics(score: Any) -> dict[str, Any]:
    try:
        numeric = int(score)
    except (TypeError, ValueError):
        numeric = None
    level = SCORE_LEVELS.get(numeric, "unknown")
    return {
        "annotation_score": numeric,
        "response_consistency_level": level,
        "strict_full_match": numeric == 4,
        # 兼容 v0.1，下游迁移完成前保留。
        "response_quality_label": "high_quality" if numeric == 4 else ("low_quality" if numeric in {1, 2, 3} else "unknown"),
        "response_quality_label_deprecated": True,
    }


def classification_provenance(item: dict[str, Any], profile_text: str,
                              classification: dict[str, Any], *,
                              lexicon: "legacy.ClassificationLexicon") -> dict[str, Any]:
    """**第二条独立消费路径**，与 legacy_rules.classify_character() 不是同一段逻辑。

    这里记的是 **membership fact**（命中了哪些已知名称表），下面的 primary 才是
    **classification priority**（多组命中时谁赢）。把数据集中进一个 lexicon 对象之后，
    最容易顺手把这两件事合并——那会让 evidence 跟着优先级走、或让 primary 跟着
    membership 走。两者必须分别保持原样。

    子类 override 组**不参与主分类 membership**：它们只在已判定为 non_human_character
    之后细分 sub_category，误接进来会让仅在 override 里的名字凭空获得 known_name_list。
    """
    name = normalize_text(item.get("character_name"))
    evidence_methods: list[str] = []
    matched_evidence: list[str] = []

    character_type = item.get("character_type")
    if character_type in {"real_character", "virtual_character"}:
        evidence_methods.append("source_character_type")
        matched_evidence.append(f"character_type={character_type}")

    if any(name in lexicon.group(g) for g in ("known_non_human_names", "known_ip_names",
                                              "known_real_or_historical_names")):
        evidence_methods.append("known_name_list")
        matched_evidence.append("character_name 命中已知名称表")

    if legacy.MEDIA_RE.search(profile_text) or any(x in profile_text for x in ("英雄联盟", "奥特曼", "调查兵团", "九门", "罗德岛", "拉特兰")):
        evidence_methods.append("media_pattern")
        matched_evidence.append("profile 包含作品、世界观或系列实体证据")
    if legacy.NON_HUMAN_IDENTITY_RE.search(profile_text) or any(x in profile_text for x in ("星球", "AI女孩", "人工智能", "机器人", "人造人", "猫妖", "霸王龙", "血族", "绝色之神", "bot")):
        evidence_methods.append("non_human_pattern")
        matched_evidence.append("profile 包含非人、AI、神怪或系统身份证据")
    if legacy.REAL_BIO_RE.search(profile_text) or any(x in profile_text for x in ("歌手", "演员", "运动员", "主持人", "企业家", "男团", "女团")):
        evidence_methods.append("real_biography_pattern")
        matched_evidence.append("profile 包含现实人物职业或传记证据")
    if legacy.FANTASY_NARRATIVE_RE.search(profile_text) or legacy.HISTORICAL_RE.search(profile_text):
        evidence_methods.append("fictional_world_pattern")
        matched_evidence.append("profile 包含历史叙事、架空或奇幻世界证据")
    if legacy.DAILY_ROLE_RE.search(profile_text) or any(x in profile_text for x in ("高中生", "初中生", "小学生", "服务员", "刑侦支队", "学习和生活")):
        evidence_methods.append("daily_role_pattern")
        matched_evidence.append("profile 包含现实日常职业、关系或校园角色证据")

    # 与 legacy 分类优先级保持一致，避免改变 v0.1 基线。
    if character_type in {"real_character", "virtual_character"}:
        primary = "source_character_type"
    elif classification.get("confidence", 0) < CLASSIFICATION_THRESHOLD:
        primary = "fallback"
    elif "non_human_pattern" in evidence_methods or name in lexicon.group("known_non_human_names"):
        primary = "non_human_pattern" if "non_human_pattern" in evidence_methods else "known_name_list"
    elif name in lexicon.group("known_real_or_historical_names"):
        primary = "known_name_list"
    elif name in lexicon.group("known_ip_names"):
        primary = "known_name_list"
    elif "media_pattern" in evidence_methods:
        primary = "media_pattern"
    elif "real_biography_pattern" in evidence_methods:
        primary = "real_biography_pattern"
    elif "fictional_world_pattern" in evidence_methods:
        primary = "fictional_world_pattern"
    elif "daily_role_pattern" in evidence_methods:
        primary = "daily_role_pattern"
    else:
        primary = "fallback"

    profile_methods = [m for m in evidence_methods if m not in {"known_name_list", "source_character_type"}]
    known_name_only = primary == "known_name_list" and not profile_methods
    return {
        "primary_method": primary,
        "evidence_methods": sorted(set(evidence_methods)),
        "matched_evidence": matched_evidence,
        "known_name_only": known_name_only,
        "review_recommended": primary == "fallback" or known_name_only,
    }


def quality_status(record: dict[str, Any]) -> str:
    return record["processing_metadata"]["quality_assessment"]["quality_status"]


def category(record: dict[str, Any]) -> str:
    return record["processing_metadata"]["character_classification"]["main_category"]


def confidence(record: dict[str, Any]) -> float:
    return float(record["processing_metadata"]["character_classification"]["confidence"])


def uid(record: dict[str, Any]) -> str:
    return record["processing_metadata"]["record_uid"]


def eligible_subsets(record: dict[str, Any], use_effective: bool = False) -> list[str]:
    meta = record["processing_metadata"]
    cls_key = "effective_character_classification" if use_effective and "effective_character_classification" in meta else "character_classification"
    cls = meta[cls_key]
    cat = cls["main_category"]
    conf = float(cls.get("confidence", 1.0))
    out: list[str] = []
    if conf >= CLASSIFICATION_THRESHOLD and cat == "daily_life_character" and legacy.daily_core_suitable(record):
        out.append("daily_core")
    if conf >= CLASSIFICATION_THRESHOLD and cat in {"fictional_character", "non_human_character"}:
        out.append("fictional_stress")
    if conf >= CLASSIFICATION_THRESHOLD and cat in VALID_CATEGORIES:
        out.append("mixed_generalization")
    return out


def _candidate_subset_ids(records: list[dict[str, Any]], seed: int) -> tuple[dict[str, set[str]], dict[str, Any]]:
    candidate_records = [r for r in records if quality_status(r) != "exclude"]
    daily = legacy.make_daily_core(candidate_records)
    fictional = legacy.make_fictional_stress(candidate_records)
    mixed, mixed_report = legacy.make_mixed_generalization(candidate_records, seed=seed)
    return {
        "daily_core": {uid(r) for r in daily},
        "fictional_stress": {uid(r) for r in fictional},
        "mixed_generalization": {uid(r) for r in mixed},
    }, mixed_report


def _assign_subset_fields(records: list[dict[str, Any]], candidate_ids: dict[str, set[str]]) -> dict[str, list[dict[str, Any]]]:
    final_outputs = {"daily_core": [], "fictional_stress": [], "mixed_generalization": []}
    for record in records:
        meta = record["processing_metadata"]
        rid = uid(record)
        meta["eligible_subsets"] = eligible_subsets(record)
        meta["candidate_subsets"] = [name for name, ids in candidate_ids.items() if rid in ids]
        meta["final_subsets"] = []
        if quality_status(record) == "pass":
            for name, ids in candidate_ids.items():
                if rid in ids:
                    meta["final_subsets"].append(name)
                    final_outputs[name].append(record)
        meta["subset_membership"] = list(meta["final_subsets"])
    return final_outputs


def _domain_counts(records: Iterable[dict[str, Any]]) -> dict[str, int]:
    return dict(sorted(Counter(r["processing_metadata"]["domain_metadata"]["raw_domain"] for r in records).items()))


def _score_counts(records: Iterable[dict[str, Any]]) -> dict[str, int]:
    return dict(sorted(Counter(r["processing_metadata"]["score_semantics"]["response_consistency_level"] for r in records).items()))


def _subset_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "records": len(records),
        "unique_characters": len({normalize_text(r.get("character_name")) for r in records}),
        "categories": dict(sorted(Counter(category(r) for r in records).items())),
        "quality_statuses": dict(sorted(Counter(quality_status(r) for r in records).items())),
        "domains": _domain_counts(records),
        "response_consistency_levels": _score_counts(records),
    }


def _review_record(record: dict[str, Any], priority_sets: dict[str, set[str]],
                   source_views: Any) -> dict[str, Any]:
    meta = record["processing_metadata"]
    rid = uid(record)
    low_conf = confidence(record) < CLASSIFICATION_THRESHOLD and quality_status(record) != "exclude"
    q_review = quality_status(record) == "review"
    review_type: list[str] = []
    if q_review:
        review_type.append("quality_review")
    if low_conf:
        review_type.append("classification_review")
    if rid in priority_sets["quality_review_priority"] or rid in priority_sets["classification_review_priority"]:
        priority = "high"
        affects = True
    else:
        priority = "deferred"
        affects = False

    provisional = eligible_subsets(record)
    # 第三个消费者，同样吃 sidecar view（`#88`），按 source_index 回指同一条记录的 view。
    # 这里若重新调 adapter 解释一次，就会出现「同一条 raw record 被解释三次」。
    query, answer, response = legacy.source_view_query_answer_response(
        source_views[meta["source_index"]]
    )
    return {
        "record_uid": rid,
        "source_index": meta["source_index"],
        "character_name": record.get("character_name"),
        "review_type": review_type,
        "review_priority": priority,
        "affects_current_subsets": affects,
        "quality_status": quality_status(record),
        "quality_review_flags": meta["quality_assessment"]["review_flags"],
        "classification_category": category(record),
        "classification_confidence": confidence(record),
        "classification_method": meta["classification_provenance"]["primary_method"],
        "classification_provenance": meta["classification_provenance"],
        "eligible_subsets": meta["eligible_subsets"],
        "candidate_subsets": meta["candidate_subsets"],
        "provisional_subsets": provisional,
        "domain_metadata": meta["domain_metadata"],
        "annotation_score": record.get("annotation_score"),
        "response_consistency_level": meta["score_semantics"]["response_consistency_level"],
        "character_profile": meta["normalized_character_profile"],
        "query": query,
        "reference_answer": answer,
        "model_response": response,
        "human_classification_decision": "pending",
        "human_quality_decision": "pending" if q_review else "not_applicable",
        "human_notes": "",
    }


# 两条正式发布链的版本与导出目录。版本号和目录名必须成对抽出来——只抽版本号
# 会留下 processing_version = 0.3.0 却导出到 v0.2/ 这种半同步状态，而那种目录
# 名和内容不符的产物，事后几乎无法判断哪一边才是对的。
#
# processing_version 的含义是"当前这条完整记录符合哪个正式发布合同"，不是
# "最早由哪段代码产生"。所以 process_records() 产出的中间结构刻意不带这个字段：
# 它字段集合小于 v0.3，标成 0.3.0 会让两种不同形状的对象共享同一个发布版本。
A1_RULE_BASELINE_VERSION = "0.3.0"
A1_RULE_BASELINE_DIRNAME = "v0.3"
A1_REVIEWED_VERSION = "1.2.0"
A1_REVIEWED_DIRNAME = "v1.2"

# ---------------------------------------------------------------------------
# review_provenance（`#6B-3`）：人工裁决的结构化出处
#
# **不变式：`review_provenance` 描述的是一次已发生的裁决，不是审核资格、不是队列
# 成员身份、也不是审核状态。** 因此它只出现在真正发生过裁决的记录上；给只有
# `manual_review = {status}` 的记录挂一个字段全为 null 的块，是把"没有裁决"伪装成
# "有一条 provenance 只是内容为空"。
#
# 顶层恰好 6 个键。草稿原本是 9 个，删掉的 3 个**不是"暂时不做"，是有意禁止**：
#
#   timestamp        决定资产 schema 零个时间字段（实测）。datetime.now() 会让产物
#                    每次运行字节不同，直接作废 characterbench_pipeline_json_bytes_v1；
#                    硬编码日期则是在制造事实——审核确实发生过，但无人知道是哪天。
#   rule_version     全仓唯一的规则版本 layer1_rule_version = "4.1" 属于 A3 Layer-1
#                    映射，不是 A1 分类。A1 分类规则版本在全仓不存在，发明一个等于
#                    在没有权威的情况下先造值。
#   pipeline_version 它已存在于兄弟字段 processing_metadata.processing_version。
#                    放进 provenance 就是同一条记录里存两份——`#6B-2` 消除的正是它。
#
# prompt_version 冻结为 null 并配 prompt_applicable = False。**不写 "manual" /
# "none"**：那是审核方式不是 prompt 版本，将来真接 LLM review 时，那种字符串会让
# "没有 prompt"与"prompt 版本就叫 none"无法区分。
# ---------------------------------------------------------------------------
REVIEW_PROVENANCE_SCHEMA_VERSION = "a1_review_provenance_v0.1"
REVIEW_PROVENANCE_FIELDS = ("schema_version", "reviewer_type", "reviewer_name",
                            "prompt_applicable", "prompt_version", "decision_source")
DECISION_SOURCE_FIELDS = ("asset_type", "schema_version", "artifact_version",
                          "artifact_sha256")
REVIEW_PROVENANCE_ASSET_TYPE = "manual_review_decisions"
REVIEWER_TYPE_HUMAN = "human"

# ---------------------------------------------------------------------------
# CLI stage 合同（`#6B-3b`）
#
#   不传 --stage             → baseline          只需词表        只产 v0.3
#   --stage baseline         → 同上
#   --stage apply-decisions  → 词表 + 决定资产                   产 v0.3 + v1.2
#
# **默认是 baseline。** 产出 apply-decisions 需要私有决定资产；默认要求一份大多数
# 环境（全新 clone、CI）都没有的文件，等于让裸调用必然失败。最小、无私有依赖的那
# 条链才该做默认。
#
# **`reviewed` 不再是正式 stage，且不保留隐式别名。** 继续悄悄接受旧名等于同时维护
# 两套语言而只文档化一套。将来若确有外部脚本需要兼容，应单独立一条显式的
# deprecated alias 合同并登记移除版本，而不是这次顺手留下。
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# preprocessing pipeline version（`#6B-3c` **新建的独立 authority**）
#
# `#6` 把它定义为「清洗与结构化规则版本」，而仓库现存的 processing_version
# （0.3.0 / 1.2.0）描述的是**产物 / schema release**。拿后者填前者，等于把 artifact
# version 重新包装成 rule version——`#6B-3` 删掉 rule_version 时拒绝的正是这个。
#
# **本常量不声称恢复一个历史上本来就不存在的版本号**，它从 `#6B-3c` 起才开始存在。
# 刻意不用 semver 形状，免得与 processing_version 混读。
#
# 何时 bump（治理规则，机器无法校验）：
#   bump      清洗 / 分类 / 事实抽取 / 审核队列生成规则发生行为变化
#   不 bump   provenance 之类的记录级 schema 变化、manifest 呈现方式变化、
#             serializer 变化——那些各有自己的版本轴
PREPROCESSING_PIPELINE_VERSION = "characterbench_preprocessing_v1"

#: 两个 stage 各自携带的具名绑定。**只带能从自身 source_file / artifacts 投影出来的**：
#: v1.2 没有产出 all_processed_records.json，硬塞 processed_records_sha256 需要跨 stage
#: 传参，等于在没有产出该文件的 manifest 里放另一个 stage 值的去规范化副本。
BASELINE_MANIFEST_BINDINGS = ("input_sha256", "processed_records_sha256",
                              "review_task_queue_sha256", "preprocessing_pipeline_version")
REVIEWED_MANIFEST_BINDINGS = ("input_sha256", "reviewed_records_sha256",
                              "preprocessing_pipeline_version", "decision_source")

#: 具名绑定 → 它投影自哪个嵌套值。**投影，不是重算，更不是硬编码。**
#: `input_sha256` 是 **stage-relative** 的：它标识本 manifest 所属 stage 的直接输入。
#: 于是 `A1.processed_records_sha256 == A3.layer1_v4_N.input_sha256` 成为跨阶段合同。
_MANIFEST_BINDING_PROJECTIONS = {
    "input_sha256": lambda m: m["source_file"]["sha256"],
    "processed_records_sha256":
        lambda m: m["artifacts"]["all_processed_records.json"]["sha256"],
    "review_task_queue_sha256":
        lambda m: m["artifacts"]["characterbench_review_queue.json"]["sha256"],
    "reviewed_records_sha256":
        lambda m: m["artifacts"]["all_reviewed_records.json"]["sha256"],
    "preprocessing_pipeline_version": lambda m: PREPROCESSING_PIPELINE_VERSION,
}


def source_file_scope(source_path: Path) -> str:
    """报告里的 source scope，**由实际输入派生**。

    这里原本是两处硬编码字面量（v0.3 与 v1.2 各一处），而 manifest 的
    `source_file.name` 一直取自真实输入——同一套产物里，manifest 相信实际输入、
    report 相信源码里的历史字面量。换个输入文件名，报告就开始说谎，而 `#6` 第 9 项
    要求「新 CharacterBench 文件接入无需修改审核结论源码」。

    **公式只有这一个家。** v1.2 继承 v0.3 已确定的 scope（见 `build_v10`），不另写
    一遍——写两遍就是两个实现点，迟早各自漂移。
    """
    return f"{source_path.stem} only"


STAGE_BASELINE = "baseline"
STAGE_APPLY_DECISIONS = "apply-decisions"
STAGE_CHOICES = (STAGE_BASELINE, STAGE_APPLY_DECISIONS)
DEFAULT_STAGE = STAGE_BASELINE


def _review_provenance(asset: ManualReviewDecisionAsset) -> dict[str, Any]:
    """由**被加载的那份资产**生成 provenance，不含任何写死的身份值。

    身份写死的话，换一份资产跑，记录里仍会写着旧身份——那正是自由文本
    `review_basis` 的老毛病换了个形状。57 条记录各带一份 `decision_source`，
    但值的来源只有一个。

    键的顺序参与字节合同，`REVIEW_PROVENANCE_FIELDS` / `DECISION_SOURCE_FIELDS`
    是同一份顺序的对外声明，测试与它交叉核对。
    """
    return {
        "schema_version": REVIEW_PROVENANCE_SCHEMA_VERSION,
        "reviewer_type": REVIEWER_TYPE_HUMAN,
        "reviewer_name": asset.reviewer,
        "prompt_applicable": False,
        "prompt_version": None,
        "decision_source": {
            "asset_type": REVIEW_PROVENANCE_ASSET_TYPE,
            "schema_version": asset.schema_version,
            "artifact_version": asset.artifact_version,
            "artifact_sha256": asset.payload_sha256,
        },
    }


def build_v02(raw_data: list[dict[str, Any]], seed: int = MIXED_RANDOM_SEED, *,
              lexicon: "legacy.ClassificationLexicon",
              source_scope: str,
              source_id: str) -> dict[str, Any]:
    """`lexicon` / `source_scope` / `source_id` 均必填且只转交：builder 不做 IO、不碰路径。

    `source_scope` 由 `source_file_scope()` 从实际输入算出、经调用方注入——
    builder 拿不到也不该拿 source path（`#6A` 立的规矩）。

    `source_id` 是 **dispatch authority**（`#88`），与 `source_scope` 是两件事：后者是报告
    信息，不参与决定用哪个 adapter。**不从字段形状或文件名猜来源**——猜错会产出一份看起来
    正常、实则来自错误结构假设的产物，这正是 human_test 被判 250/250 exclude 的成因。

    adapter **resolve 一次**，每条 raw record **materialize 一个 view**，随后作为 sidecar
    下传；quality / dedup identity / review queue 三个消费者共用同一批 view。
    """
    adapter = resolve_source_adapter(source_id)
    source_views = materialize_source_views(adapter, raw_data)
    records, base_report = legacy.process_records(
        raw_data, lexicon=lexicon, source_views=source_views,
    )
    for record in records:
        meta = record["processing_metadata"]
        # 重建而不是直接赋值：process_records() 不再产出 processing_version，
        # 直接赋值会把它追加到 metadata 末尾。v0.2 起它一直是首个键，而
        # sort_keys=False 让键序进入字节——挪位置会让 SHA 变化里混进一次
        # 与本次语义改动无关的键位移动，两个版本的产物也不再可逐键对比。
        meta = record["processing_metadata"] = {
            "processing_version": A1_RULE_BASELINE_VERSION,
            **meta,
        }
        meta["automatic_character_classification"] = copy.deepcopy(meta["character_classification"])
        meta["classification_provenance"] = classification_provenance(
            record, meta["normalized_character_profile"], meta["character_classification"],
            lexicon=lexicon)
        raw_domain = ((record.get("messages") or {}).get("output") or {}).get("domain")
        meta["domain_metadata"] = map_domain(raw_domain)
        meta["score_semantics"] = score_semantics(record.get("annotation_score", record.get("gold")))
        meta["response_consistency_level"] = meta["score_semantics"]["response_consistency_level"]
        meta["strict_full_match"] = meta["score_semantics"]["strict_full_match"]
        meta["response_quality_label"] = meta["score_semantics"]["response_quality_label"]

    candidate_ids, mixed_candidate_report = _candidate_subset_ids(records, seed)
    outputs = _assign_subset_fields(records, candidate_ids)

    all_ids = {uid(r) for r in records}
    final_ids = {uid(r) for r in records if r["processing_metadata"]["final_subsets"]}
    quality_review_priority = {uid(r) for r in records if quality_status(r) == "review" and r["processing_metadata"]["candidate_subsets"]}
    classification_review_priority = {uid(r) for r in records if confidence(r) < CLASSIFICATION_THRESHOLD and quality_status(r) != "exclude"}
    deferred_review = {uid(r) for r in records if quality_status(r) == "review" and uid(r) not in quality_review_priority and uid(r) not in classification_review_priority}
    quality_excluded = {uid(r) for r in records if quality_status(r) == "exclude"}
    not_selected = all_ids - final_ids - quality_review_priority - classification_review_priority - deferred_review - quality_excluded

    partitions = [final_ids, quality_review_priority, classification_review_priority, deferred_review, quality_excluded, not_selected]
    for i, left in enumerate(partitions):
        for right in partitions[i + 1:]:
            assert left.isdisjoint(right), "record accounting partitions overlap"
    assert set().union(*partitions) == all_ids, "record accounting does not cover all input records"
    assert sum(len(x) for x in partitions) == len(raw_data)

    priority_sets = {
        "quality_review_priority": quality_review_priority,
        "classification_review_priority": classification_review_priority,
        "deferred_review": deferred_review,
    }
    review_queue = [
        _review_record(r, priority_sets, source_views)
        for r in records
        if quality_status(r) == "review" or (confidence(r) < CLASSIFICATION_THRESHOLD and quality_status(r) != "exclude")
    ]
    review_queue.sort(key=lambda x: (0 if x["review_priority"] == "high" else 1, x["source_index"]))
    # v0.6/A1 fix: hardcoded `assert len(review_queue) == 68` removed. It broke the moment
    # quality_assessment's flag logic legitimately changed (see A1.5). Replaced with a
    # generic, input-relative consistency check instead of a fixed magic number.
    expected_review_uids = {
        uid(r) for r in records
        if quality_status(r) == "review" or (confidence(r) < CLASSIFICATION_THRESHOLD and quality_status(r) != "exclude")
    }
    assert len(review_queue) == len(expected_review_uids), (
        f"review_queue length {len(review_queue)} does not match its own selection criteria "
        f"({len(expected_review_uids)}); this indicates a logic bug, not just an unexpected count."
    )

    for record in records:
        rid = uid(record)
        meta = record["processing_metadata"]
        if rid in final_ids:
            reason = "selected_into_final_subset"
        elif rid in quality_review_priority:
            reason = "quality_review_priority"
        elif rid in classification_review_priority:
            reason = "low_classification_confidence"
        elif rid in deferred_review:
            reason = "deferred_quality_review"
        elif rid in quality_excluded:
            reason = "quality_excluded"
        else:
            reason = "not_selected_by_subset_design"
        meta["selection_status"] = "selected" if rid in final_ids else "not_selected"
        meta["selection_reason"] = reason
        meta["manual_review"] = {"status": "pending" if any(q["record_uid"] == rid for q in review_queue) else "not_required"}

    report = {
        "processing_version": A1_RULE_BASELINE_VERSION,
        "source_file_scope": source_scope,
        "input_records": len(records),
        "automatic_processing": base_report,
        "candidate_subsets": {
            "daily_core": len(candidate_ids["daily_core"]),
            "fictional_stress": len(candidate_ids["fictional_stress"]),
            "mixed_generalization": len(candidate_ids["mixed_generalization"]),
            "mixed_sampling": mixed_candidate_report,
        },
        "outputs": {name: _subset_summary(value) for name, value in outputs.items()},
        "domain_distribution": _domain_counts(records),
        "domain_by_subset": {name: _domain_counts(value) for name, value in outputs.items()},
        "domain_by_annotation_score": {
            domain: dict(sorted(Counter(int(r.get("annotation_score")) for r in records if r["processing_metadata"]["domain_metadata"]["raw_domain"] == domain).items()))
            for domain in sorted({r["processing_metadata"]["domain_metadata"]["raw_domain"] for r in records})
        },
        "project_test_group_distribution": dict(sorted(Counter(r["processing_metadata"]["domain_metadata"]["project_test_group"] for r in records).items())),
        "review_queue": {
            "total": len(review_queue),
            "high": sum(r["review_priority"] == "high" for r in review_queue),
            "deferred": sum(r["review_priority"] == "deferred" for r in review_queue),
            "quality_review_records": sum("quality_review" in r["review_type"] for r in review_queue),
            "classification_review_records": sum("classification_review" in r["review_type"] for r in review_queue),
        },
        "record_accounting": {
            "input_records": len(records),
            "final_subsets_unique": len(final_ids),
            "quality_review_priority": len(quality_review_priority),
            "classification_review_priority": len(classification_review_priority),
            "deferred_review": len(deferred_review),
            "quality_excluded": len(quality_excluded),
            "not_selected_by_subset_design": len(not_selected),
            "accounted_total": sum(len(x) for x in partitions),
        },
    }
    return {
        "records": records,
        "daily_core": outputs["daily_core"],
        "fictional_stress": outputs["fictional_stress"],
        "mixed_generalization": outputs["mixed_generalization"],
        "review_queue": review_queue,
        "report": report,
    }


def _assert_decision_scope_matches_queue(
    review_queue: list[dict[str, Any]], asset: ManualReviewDecisionAsset
) -> None:
    """资产范围必须与当前审核队列**精确对应**：一条不多，一条不少。

    这是本轮 legacy 迁移资产的规则，不是永久 schema 规则。旧的索引表是**单向查表**：
    表里多出来的条目永远不会被发现——实测 42 条里躺着 3 条指向队列外记录的死条目，
    其中一整张表（`MANUAL_CATEGORY_OVERRIDE_BY_INDEX`）对当前产物零影响。双向核对
    让这种漂移在加载时就炸，而不是等到某次重跑产出静静变了样。

    > 未来 partial decision（只审一部分记录）的业务规则属于 `#6B` 与正式 CLI 合同，
    > 不在这里提前冻结。

    消息只出现计数与 `task_type`；`record_uid` 与 note 正文一律不进消息。
    """
    expected = {(entry["record_uid"], task)
                for entry in review_queue for task in DECISION_TASK_TYPES}
    actual = asset.stable_keys
    missing = expected - actual
    extra = actual - expected
    if not missing and not extra:
        return

    def _by_task(keys: set[tuple[str, str]]) -> str:
        counts = Counter(task for _, task in keys)
        return "、".join(f"task_type={t} {n} 条" for t, n in sorted(counts.items())) or "无"

    raise PrivateAssetError(
        f"决定资产范围与当前 review_queue 不符："
        f"队列需要 {len(expected)} 条、资产提供 {len(actual)} 条；"
        f"缺失 {len(missing)} 条（{_by_task(missing)}），"
        f"多余 {len(extra)} 条（{_by_task(extra)}）。"
        f"（uid 与 note 正文均不记入消息。）"
    )


def materialize_manual_review_decisions(
    review_queue: list[dict[str, Any]], asset: ManualReviewDecisionAsset
) -> list[dict[str, Any]]:
    """把私有裁决资产重建成 `manual_review_decisions.json` 的既有形状。

    **输出顺序由 `review_queue` 决定，不由资产里 entries 的顺序决定。** 资产描述的是
    一组裁决，不是一个序列；B1 的 canonical order 一直是队列顺序，外置不改变这一点。

    职责分工与第一簇一致：

    - **资产负责裁决** —— `quality_decision` / `classification_decision` 与两条 note；
    - **代码负责形状与推导** —— 字段顺序、`final_classification_category` 的推导、
      以及 `source_index` 从**当前队列**取回。

    `source_index` 不在资产里（schema 层面拒绝），因此不存在"信任资产里的陈旧行号"
    这条路径——那正是旧实现攒下 3 条死条目的原因。
    """
    _assert_decision_scope_matches_queue(review_queue, asset)

    decisions: list[dict[str, Any]] = []
    for entry in review_queue:
        rid = entry["record_uid"]
        quality = asset.decision(rid, "quality")
        classification = asset.decision(rid, "classification")
        final_category = (entry["classification_category"]
                          if classification.decision == "keep_existing"
                          else classification.decision)
        decisions.append({
            "record_uid": rid,
            "source_index": int(entry["source_index"]),
            "character_name": entry["character_name"],
            "review_priority": entry["review_priority"],
            "review_type": entry["review_type"],
            "original_classification_category": entry["classification_category"],
            "original_classification_confidence": entry["classification_confidence"],
            "classification_method": entry["classification_method"],
            "classification_decision": classification.decision,
            "final_classification_category": final_category,
            "classification_note": classification.note,
            "original_quality_status": entry["quality_status"],
            "quality_review_flags": entry["quality_review_flags"],
            "quality_decision": quality.decision,
            "quality_note": quality.note,
            "domain_metadata": entry["domain_metadata"],
            "annotation_score": entry["annotation_score"],
            "query": entry["query"],
            "reference_answer": entry["reference_answer"],
            "model_response": entry["model_response"],
            "character_profile": entry["character_profile"],
            "reviewer": asset.reviewer,
            "review_basis": asset.review_basis,
        })
    return decisions


def _effective_quality(record: dict[str, Any]) -> str:
    return record["processing_metadata"].get("effective_quality_status", quality_status(record))


def _effective_category(record: dict[str, Any]) -> str:
    meta = record["processing_metadata"]
    return meta.get("effective_character_classification", meta["character_classification"])["main_category"]


def _v10_daily_suitable(record: dict[str, Any]) -> bool:
    return legacy.daily_core_suitable(record)


def _v10_mixed_sample(records: list[dict[str, Any]], seed: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    categories = ["daily_life_character", "fictional_character", "celebrity", "non_human_character"]
    eligible: dict[str, list[dict[str, Any]]] = {}
    for cat in categories:
        eligible[cat] = [r for r in records if _effective_quality(r) == "pass" and _effective_category(r) == cat]
    quota = min((len(v) for v in eligible.values()), default=0)
    # proportional_take only depends on score_polarity and data_source; both remain available.
    rng = __import__("random").Random(seed)
    selected: list[dict[str, Any]] = []
    per_category: dict[str, Any] = {}
    for cat in categories:
        chosen = legacy.proportional_take(eligible[cat], quota, rng)
        selected.extend(chosen)
        per_category[cat] = {
            "eligible": len(eligible[cat]),
            "selected": len(chosen),
            "fully_consistent": sum(r["processing_metadata"]["strict_full_match"] for r in chosen),
            "not_fully_consistent": sum(not r["processing_metadata"]["strict_full_match"] for r in chosen),
        }
    rng.shuffle(selected)
    return selected, {"quota_per_category": quota, "total": len(selected), "per_category": per_category, "seed": seed}


def build_v10(v02: dict[str, Any], decisions: list[dict[str, Any]],
              seed: int = MIXED_RANDOM_SEED, *,
              asset: ManualReviewDecisionAsset) -> dict[str, Any]:
    """`asset` 必填：没有资产身份就产不出合法的 `review_provenance`。

    与 `#6A` 把 `build_v02(..., *, lexicon)` 改成必需关键字参数是同一模式——
    给它一个默认值，就等于允许在不知道裁决从哪来的情况下产出"已审核"记录。

    `decisions`（B1 的形状）**刻意不携带**资产身份：B1 是 `#6A` 为迁移期冻结的
    遗留导出形态，往里塞字段会改它的字节。跨 artifact 的重复（B1 的
    `reviewer` / `review_basis` 与 B2 的结构化 provenance）是有名有据的兼容边界；
    同一条 B2 记录内部的重复才是被禁止的。
    """
    records = copy.deepcopy(v02["records"])
    provenance = _review_provenance(asset)
    decision_map = {d["record_uid"]: d for d in decisions}
    assert len(decision_map) == len(v02["review_queue"])

    approved = rejected = category_overrides = 0
    for record in records:
        meta = record["processing_metadata"]
        rid = uid(record)
        original_cls = copy.deepcopy(meta["automatic_character_classification"])
        effective_cls = copy.deepcopy(original_cls)
        decision = decision_map.get(rid)
        if decision:
            cls_decision = decision["classification_decision"]
            if cls_decision in VALID_CATEGORIES:
                effective_cls["main_category"] = cls_decision
                effective_cls["sub_category"] = "human_reviewed_category"
                effective_cls["confidence"] = 1.0
                effective_cls["evidence"] = list(effective_cls.get("evidence", [])) + ["manual_review_override"]
                if cls_decision != original_cls["main_category"]:
                    category_overrides += 1
            elif cls_decision != "keep_existing":
                raise ValueError(f"invalid classification decision: {cls_decision}")

            q_decision = decision["quality_decision"]
            if q_decision == "approved":
                effective_quality = "pass"
                approved += 1
            elif q_decision == "rejected":
                effective_quality = "exclude"
                rejected += 1
            elif q_decision == "not_applicable":
                effective_quality = quality_status(record)
            else:
                raise ValueError(f"invalid quality decision: {q_decision}")
            review_status = "rejected" if q_decision == "rejected" else "approved"
            meta["manual_review"] = {
                "status": review_status,
                "review_priority": decision["review_priority"],
                "review_type": decision["review_type"],
                "classification_decision": cls_decision,
                "classification_note": decision["classification_note"],
                "quality_decision": q_decision,
                "quality_note": decision["quality_note"],
            }
            # `reviewer` / `review_basis` 不再留在这里——它们移进了 review_provenance。
            # 留在原地再加一份 provenance，就是同一条记录里存两份同样的信息。
            meta["review_provenance"] = copy.deepcopy(provenance)
        else:
            effective_quality = quality_status(record)
            meta["manual_review"] = {"status": "not_required"}

        meta["effective_character_classification"] = effective_cls
        # 为下游兼容，将主分类字段更新为人工审核后的有效分类，同时保留 automatic 字段。
        meta["character_classification"] = copy.deepcopy(effective_cls)
        meta["automatic_quality_assessment"] = copy.deepcopy(meta["quality_assessment"])
        meta["effective_quality_status"] = effective_quality
        meta["quality_assessment"]["automatic_quality_status"] = meta["automatic_quality_assessment"]["quality_status"]
        meta["quality_assessment"]["quality_status"] = effective_quality
        meta["quality_assessment"]["manual_review_resolved"] = bool(decision)
        meta["processing_version"] = A1_REVIEWED_VERSION
        meta["eligible_subsets"] = eligible_subsets(record, use_effective=True)
        meta["candidate_subsets"] = []
        meta["final_subsets"] = []
        meta["subset_membership"] = []

    usable = [r for r in records if _effective_quality(r) == "pass"]
    daily = [r for r in usable if _effective_category(r) == "daily_life_character" and _v10_daily_suitable(r)]
    fictional = [r for r in usable if _effective_category(r) in {"fictional_character", "non_human_character"}]
    mixed, mixed_report = _v10_mixed_sample(usable, seed)

    outputs = {"daily_core": daily, "fictional_stress": fictional, "mixed_generalization": mixed}
    output_ids = {name: {uid(r) for r in subset} for name, subset in outputs.items()}
    for record in records:
        rid = uid(record)
        memberships = [name for name, ids in output_ids.items() if rid in ids]
        record["processing_metadata"]["candidate_subsets"] = list(memberships)
        record["processing_metadata"]["final_subsets"] = list(memberships)
        record["processing_metadata"]["subset_membership"] = list(memberships)

    pending = sum(r["processing_metadata"]["manual_review"]["status"] == "pending" for r in records)
    assert pending == 0
    final_unique_ids = set().union(*output_ids.values())
    excluded_ids = {uid(r) for r in records if _effective_quality(r) == "exclude"}
    not_selected_ids = {uid(r) for r in records} - final_unique_ids - excluded_ids
    assert final_unique_ids.isdisjoint(excluded_ids)
    assert final_unique_ids.isdisjoint(not_selected_ids)
    assert excluded_ids.isdisjoint(not_selected_ids)
    assert final_unique_ids | excluded_ids | not_selected_ids == {uid(r) for r in records}
    report = {
        "processing_version": A1_REVIEWED_VERSION,
        # **继承 v0.3 已确定的 scope**，不在这里重算一遍——重算就是第二个实现点。
        "source_file_scope": v02["report"]["source_file_scope"],
        "input_records": len(records),
        "manual_review": {
            "reviewed_records": len(decisions),
            "quality_approved": approved,
            "quality_rejected": rejected,
            "classification_overrides": category_overrides,
            "pending": pending,
            # **审核事实的唯一权威是被加载的那份决定资产。** 这里原本是一个硬编码
            # 字面量：记录流认 `asset.reviewer`、report 认字面量，同一语义两个权威。
            # 用非 canonical 资产跑时，报告会声称一个从未参与过这次审核的 reviewer。
            # 由 `#6B-3b` 的 apply-decisions 真实路径变异测试暴露。
            "reviewer": asset.reviewer,
        },
        "effective_quality_statuses": dict(sorted(Counter(_effective_quality(r) for r in records).items())),
        "effective_categories": dict(sorted(Counter(_effective_category(r) for r in records).items())),
        "record_accounting": {
            "input_records": len(records),
            "final_subsets_unique": len(final_unique_ids),
            "effective_quality_excluded": len(excluded_ids),
            "not_selected_by_subset_design": len(not_selected_ids),
            "accounted_total": len(final_unique_ids) + len(excluded_ids) + len(not_selected_ids),
        },
        "outputs": {name: {
            **_subset_summary(value),
            "effective_categories": dict(sorted(Counter(_effective_category(r) for r in value).items())),
        } for name, value in outputs.items()},
        "mixed_sampling": mixed_report,
        "domain_distribution": _domain_counts(records),
        "domain_by_subset": {name: _domain_counts(value) for name, value in outputs.items()},
        "response_consistency_levels": _score_counts(records),
    }
    return {
        "records": records,
        "daily_core": daily,
        "fictional_stress": fictional,
        "mixed_generalization": mixed,
        "decisions": decisions,
        "report": report,
    }


def write_json(path: Path, payload: Any) -> None:
    # 走 artifact_io 的字节合同，不用 write_text：文本模式在 Windows 上会把 \n
    # 翻成 \r\n，同一份 payload 在两个平台落盘得到不同 SHA。这里产出的
    # all_processed_records.json 正是 A3-L1 的固定输入，其 sha256=e24c9256…
    # 被 #9/#24/#35/#37 共同引用为基线锚点。详见 #35 与 artifact_io 模块 docstring。
    path.parent.mkdir(parents=True, exist_ok=True)
    write_characterbench_pipeline_json_v1(path, payload)


def write_review_csv(path: Path, rows: list[dict[str, Any]], decisions: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if decisions:
        fields = [
            "source_index", "record_uid", "character_name", "review_priority", "review_type",
            "original_classification_category", "original_classification_confidence", "classification_method",
            "classification_decision", "final_classification_category", "classification_note",
            "original_quality_status", "quality_review_flags", "quality_decision", "quality_note",
            "raw_domain", "project_test_group", "annotation_score", "query", "reference_answer",
            "model_response", "character_profile", "reviewer", "review_basis",
        ]
    else:
        fields = [
            "source_index", "record_uid", "character_name", "review_type", "review_priority",
            "affects_current_subsets", "quality_status", "quality_review_flags",
            "classification_category", "classification_confidence", "classification_method",
            "eligible_subsets", "candidate_subsets", "provisional_subsets",
            "raw_domain", "project_test_group", "annotation_score", "response_consistency_level",
            "query", "reference_answer", "model_response", "character_profile",
            "human_classification_decision", "human_quality_decision", "human_notes",
        ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            if decisions:
                out = dict(row)
                out["review_type"] = "|".join(row.get("review_type", []))
                out["quality_review_flags"] = "|".join(row.get("quality_review_flags", []))
                out["raw_domain"] = row.get("domain_metadata", {}).get("raw_domain", "")
                out["project_test_group"] = row.get("domain_metadata", {}).get("project_test_group", "")
            else:
                out = dict(row)
                out["review_type"] = "|".join(row.get("review_type", []))
                out["quality_review_flags"] = "|".join(row.get("quality_review_flags", []))
                out["eligible_subsets"] = "|".join(row.get("eligible_subsets", []))
                out["candidate_subsets"] = "|".join(row.get("candidate_subsets", []))
                out["provisional_subsets"] = "|".join(row.get("provisional_subsets", []))
                out["raw_domain"] = row["domain_metadata"]["raw_domain"]
                out["project_test_group"] = row["domain_metadata"]["project_test_group"]
            writer.writerow({k: out.get(k, "") for k in fields})


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def artifact_stats(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    if path.suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            info["record_count"] = len(payload)
            if payload and isinstance(payload[0], dict) and "processing_metadata" in payload[0]:
                info["quality_status_counts"] = dict(sorted(Counter(
                    r["processing_metadata"].get("effective_quality_status", r["processing_metadata"]["quality_assessment"]["quality_status"])
                    for r in payload
                ).items()))
    return info


def write_manifest(directory: Path, source_path: Path, artifact_names: list[str],
                   version: str, *, bindings: tuple[str, ...],
                   decision_asset: ManualReviewDecisionAsset | None = None) -> Path:
    """写 manifest，并附上**具名顶层绑定**。

    绑定全部由本次构建的 `source_file` / `artifacts` **投影**得到（见
    `_MANIFEST_BINDING_PROJECTIONS`），不重算、不硬编码。它是给下游用的去规范化
    绑定接口——真实值仍在嵌套结构里，只是下游不必知道该去哪个键捞。

    这与 `#6B-2` 消除的「镜像常量」不是一回事：那里禁止的是独立于产物存在的
    `EXPECTED_INPUT_SHA = "0804…"`，而这里每一条都能与其来源做恒等交叉核对。

    `decision_asset` 只在 reviewed 链传入。**baseline 不伪造这段 lineage**——没发生
    裁决应用就不存在它，塞一块全 null 的 decision metadata 与给无裁决记录挂空
    provenance 是同一类错误。
    """
    stats = {
        "source_file": {
            "name": source_path.name,
            "record_count": len(json.loads(source_path.read_text(encoding="utf-8"))),
            "sha256": sha256_file(source_path),
        },
        "artifacts": {name: artifact_stats(directory / name) for name in artifact_names},
    }

    manifest: dict[str, Any] = {"processing_version": version}
    for key in bindings:
        if key == "decision_source":
            if decision_asset is None:
                raise ValueError("reviewed manifest 声明了 decision_source 却没有决定资产")
            manifest[key] = {
                "asset_type": REVIEW_PROVENANCE_ASSET_TYPE,
                "schema_version": decision_asset.schema_version,
                "artifact_version": decision_asset.artifact_version,
                "artifact_sha256": decision_asset.payload_sha256,
            }
            continue
        manifest[key] = _MANIFEST_BINDING_PROJECTIONS[key](stats)
    manifest.update(stats)

    path = directory / "artifact_manifest.json"
    write_json(path, manifest)
    return path


def _assert_processing_version(records: list[dict[str, Any]], expected_version: str) -> None:
    """发布出口的版本断言。

    只靠"某个读取方将来会 KeyError"不够稳：那要等到某次不确定的访问才炸，
    而产物那时已经写出去了。放在写任何文件之前，未来第三个 builder 漏设版本
    会在发布这一刻立刻失败，不会先产出一份版本不明的文件。
    """
    for index, record in enumerate(records):
        actual = record.get("processing_metadata", {}).get("processing_version")
        if actual != expected_version:
            raise ValueError(
                f"record #{index} processing_version mismatch: "
                f"expected={expected_version!r}, actual={actual!r}"
            )


def _assert_review_provenance(records: list[dict[str, Any]]) -> None:
    """`review_provenance` 的形状断言，**两个方向都查**。

    有裁决却缺 provenance，与无裁决却挂了 provenance，都是违反不变式
    （"它描述的是一次已发生的裁决，不是审核资格 / 队列成员身份 / 审核状态"）。
    只查一个方向的话，把 provenance 挂到全部 250 条也会通过。

    错误消息只带**索引与键名**，不带 record UID、角色名或任何裁决正文。
    """
    for index, record in enumerate(records):
        meta = record.get("processing_metadata", {})
        status = meta.get("manual_review", {}).get("status")
        provenance = meta.get("review_provenance")
        if status in (None, "not_required"):
            if provenance is not None:
                raise ValueError(
                    f"record #{index} 无裁决却带 review_provenance；"
                    "provenance 描述的是已发生的裁决，不是审核状态")
            continue
        if provenance is None:
            raise ValueError(f"record #{index} 有裁决却缺 review_provenance")
        if tuple(provenance) != REVIEW_PROVENANCE_FIELDS:
            raise ValueError(
                f"record #{index} review_provenance 键集合不符："
                f"{tuple(provenance)}，应为 {REVIEW_PROVENANCE_FIELDS}")
        source = provenance["decision_source"]
        if not isinstance(source, dict) or tuple(source) != DECISION_SOURCE_FIELDS:
            raise ValueError(
                f"record #{index} review_provenance.decision_source 键集合不符：应为 "
                f"{DECISION_SOURCE_FIELDS}")


def export_v02(result: dict[str, Any], output_dir: Path, source_path: Path) -> None:
    _assert_processing_version(result["records"], A1_RULE_BASELINE_VERSION)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "characterbench_daily_core.json", result["daily_core"])
    write_json(output_dir / "characterbench_fictional_stress.json", result["fictional_stress"])
    write_json(output_dir / "characterbench_mixed_generalization.json", result["mixed_generalization"])
    write_json(output_dir / "characterbench_review_queue.json", result["review_queue"])
    write_review_csv(output_dir / "characterbench_review_queue.csv", result["review_queue"])
    write_json(output_dir / "processing_report.json", result["report"])
    write_json(output_dir / "all_processed_records.json", result["records"])
    names = [
        "characterbench_daily_core.json", "characterbench_fictional_stress.json",
        "characterbench_mixed_generalization.json", "characterbench_review_queue.json",
        "characterbench_review_queue.csv", "processing_report.json", "all_processed_records.json",
    ]
    write_manifest(output_dir, source_path, names, A1_RULE_BASELINE_VERSION,
                   bindings=BASELINE_MANIFEST_BINDINGS)


def export_v10(result: dict[str, Any], output_dir: Path, source_path: Path, *,
               asset: ManualReviewDecisionAsset) -> None:
    """`asset` 必填：v1.2 manifest 的 decision lineage 只能来自被加载的那份资产。"""
    _assert_processing_version(result["records"], A1_REVIEWED_VERSION)
    # 发布出口这一层是**三层里的最后一层**，防的是绕过 main() 的调用方。
    # main() 里另有一次更早的调用——只放在这里的话，新顺序下 v0.3 已经写出去了。
    _assert_review_provenance(result["records"])
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "characterbench_daily_core.json", result["daily_core"])
    write_json(output_dir / "characterbench_fictional_stress.json", result["fictional_stress"])
    write_json(output_dir / "characterbench_mixed_generalization.json", result["mixed_generalization"])
    write_json(output_dir / "manual_review_decisions.json", result["decisions"])
    write_review_csv(output_dir / "manual_review_decisions.csv", result["decisions"], decisions=True)
    write_json(output_dir / "processing_report.json", result["report"])
    write_json(output_dir / "all_reviewed_records.json", result["records"])
    names = [
        "characterbench_daily_core.json", "characterbench_fictional_stress.json",
        "characterbench_mixed_generalization.json", "manual_review_decisions.json",
        "manual_review_decisions.csv", "processing_report.json", "all_reviewed_records.json",
    ]
    write_manifest(output_dir, source_path, names, A1_REVIEWED_VERSION,
                   bindings=REVIEWED_MANIFEST_BINDINGS, decision_asset=asset)


def main(argv: list[str] | None = None) -> None:
    """**唯一碰私有资产路径的地方。** 各加载一次，向下转交同一个对象。

    `argv` 可注入，测试才能在不 fork 进程的前提下钉住「只加载一次」。

    ## 两个阶段的依赖不同

    ```text
    不传 --stage             → baseline          词表         → v0.3
    --stage baseline         → 同上（**不需要**人工审核决定资产）
    --stage apply-decisions  → 词表 + 决定资产                → v0.3 + v1.2
    ```

    把决定资产变成整条 A1 流水线的无条件启动依赖是错的——只跑基线的人会被一份与他
    无关的私有文件挡住。反过来，一旦要产出 v1.2，资产就是硬依赖，缺失即失败。

    ## 全部校验通过之后才写盘

    ```text
    load → build v0.3 → scope check → materialize → build v1.2
         → preflight（两条链的 processing_version + provenance）
         → export v0.3 → export v1.2
    ```

    `export_v02()` 刻意排在 `build_v10()` **之后**：否则 `build_v10()` 之后才发现的
    问题会留下一份孤立的 v0.3，而"半套产物 + 一条报错"正是最难判断当前目录里那份
    v0.3 能不能用的状态。

    **保证的边界要说准**，两条都不属于这条顺序的承诺：

    1. 它保证「**本次运行**在校验失败前不写任何文件」，**不保证** output root 最终为
       空——复用一个已含旧产物的目录时，那些旧文件当然还在。
    2. 它**不保证**「永不产生半套产物」：`export_v10()` 中途的 I/O 错误仍可能留下已
       写好的 v0.3。写盘原子性需要另一套机制，不在本步范围内。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output-root", required=True)
    parser.add_argument("--seed", type=int, default=MIXED_RANDOM_SEED)
    # dispatch authority（`#88`）。**必填**：library 层显式而 CLI 层内定一个默认
    # source_id，等于留了一个能绕过 dispatch 的生产入口。合法值向 resolver 取，
    # 不在这里另抄一份 choices 列表——那就是第二份 authority。
    parser.add_argument("--source-id", required=True,
                        help=f"输入来源 ID，已注册：{known_source_ids()}")
    parser.add_argument("--classification-lexicon",
                        default=str(DEFAULT_CLASSIFICATION_LEXICON_PATH),
                        help="私有分类词表路径；默认指向 canonical gitignored 位置")
    # **默认 None，不是 canonical 路径。** 若给它一个默认路径，"显式传了决定文件但
    # 忘了 --stage apply-decisions"就会静默降级：exit 0、决定文件完全没被使用、只产
    # baseline。那比响亮地失败危险得多——尤其 `#6A` 时代恰好存在"不写 --stage、只传
    # 决定文件"这种调用方式。canonical 默认值改为**只在 apply-decisions 分支里解析**。
    parser.add_argument("--manual-review-decisions", default=None,
                        help="私有人工审核决定资产路径；仅在 --stage apply-decisions 下有效，"
                             "省略时使用 canonical gitignored 位置")
    parser.add_argument("--stage", choices=STAGE_CHOICES, default=DEFAULT_STAGE,
                        help="baseline（默认）只产出 v0.3，不需要人工审核决定资产；"
                             "apply-decisions 额外产出 v1.2，决定资产为硬依赖")
    args = parser.parse_args(argv)
    source = Path(args.input)
    root = Path(args.output_root)

    # 写了决定文件却忘了 --stage apply-decisions 时**响亮失败**，不静默降级。
    # 与"不给 reviewed 留隐式别名"同一条原则：不维护一套没被文档化的隐藏行为。
    if args.stage != STAGE_APPLY_DECISIONS and args.manual_review_decisions is not None:
        parser.error(f"--manual-review-decisions 只在 --stage {STAGE_APPLY_DECISIONS} 下有效；"
                     f"当前 --stage {args.stage}，该文件不会被使用")

    # 缺失 / schema 不合法 / 摘要不符一律在这里 fail-fast，**没有 embedded fallback**。
    lexicon = load_classification_lexicon(args.classification_lexicon)
    decision_asset = None
    if args.stage == STAGE_APPLY_DECISIONS:
        decision_path = (args.manual_review_decisions
                         if args.manual_review_decisions is not None
                         else str(DEFAULT_MANUAL_REVIEW_DECISIONS_PATH))
        decision_asset = load_manual_review_decision_asset(decision_path)

    raw = json.loads(source.read_text(encoding="utf-8"))
    v02 = build_v02(raw, args.seed, lexicon=lexicon,
                    source_scope=source_file_scope(source),
                    source_id=args.source_id)
    report = {A1_RULE_BASELINE_DIRNAME: v02["report"]}

    v10 = None
    if decision_asset is not None:
        _assert_decision_scope_matches_queue(v02["review_queue"], decision_asset)
        decisions = materialize_manual_review_decisions(v02["review_queue"], decision_asset)
        v10 = build_v10(v02, decisions, args.seed, asset=decision_asset)

    # ---- preflight：**两条链的全部发布断言都在这里跑一遍，然后才开始写盘** ----
    #
    # 只前置 provenance 是不够的：`processing_version` 若只留在 export 出口，一条错误
    # 的 v1.2 版本号会让 export_v02() 先成功（v0.3 已落地）、export_v10() 才失败，仍然
    # 留下孤立的 v0.3。实测确认过这个缺口，因此两条断言一并前置。
    #
    # export_v02 / export_v10 内部的同名断言**保留**，守的是绕过 main() 的调用方。
    _assert_processing_version(v02["records"], A1_RULE_BASELINE_VERSION)
    if v10 is not None:
        _assert_processing_version(v10["records"], A1_REVIEWED_VERSION)
        _assert_review_provenance(v10["records"])
        report[A1_REVIEWED_DIRNAME] = v10["report"]

    export_v02(v02, root / A1_RULE_BASELINE_DIRNAME, source)
    if v10 is not None:
        export_v10(v10, root / A1_REVIEWED_DIRNAME, source, asset=decision_asset)

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
