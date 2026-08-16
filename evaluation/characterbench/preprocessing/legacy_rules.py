#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 CharacterBench attribute_consistency_bot 数据处理为三套子集。

输出：
1. characterbench_daily_core.json
2. characterbench_fictional_stress.json
3. characterbench_mixed_generalization.json
4. processing_report.json（辅助统计）

原则：
- 不因“虚拟人物”身份直接删除。
- 仅对结构性硬错误进行排除；其余疑点通过 review_required 标记。
- 保留原始记录字段，并新增 processing_metadata。
"""

from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import math
import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

# 绝对导入。**原因已经变了，形式保持不变。**
#
# 从前 characterbench_pipeline.py 用 spec_from_file_location 按文件路径加载本模块，
# 加载出来的模块没有包上下文，`from ..artifact_io import ...` 会直接
# ImportError: attempted relative import with no known parent package——那时绝对导入
# 是**唯一可行**的写法。`#6B-1` 消除了那条加载路径，本模块现在只经由正常包导入进入
# 内存，相对导入在技术上已经可行。
#
# 仍然保持绝对导入：改写导入形式是独立的行为变更，需要自己的字节等价验证，
# 不该混进"只消除第二个模块副本"这一步。gate_analysis.ALLOWED_WRITER_ORIGINS
# 同时接受相对与绝对两种来源，因此保持现状不会触发门禁。
from evaluation.characterbench.artifact_io import write_characterbench_pipeline_json_v1
# 同上，保持绝对导入。
from evaluation.characterbench.preprocessing.private_assets import (
    ClassificationLexicon,
    load_classification_lexicon,
)


# -----------------------------
# 可调整配置
# -----------------------------
MIN_PROFILE_CHARS = 40
MIN_USER_TURNS = 5
MIN_FACTS_FOR_PASS = 2
MIXED_RANDOM_SEED = 20260718

POSITIVE_SCORES = {4}
NEGATIVE_SCORES = {1, 2, 3}


MEDIA_PATTERNS = [
    r"电视剧《", r"电影《", r"动漫《", r"动画《", r"漫画《", r"游戏《", r"网络小说《",
    r"小说《", r"(?:电视剧|电影|动漫|动画|漫画|游戏|小说)中的", r"由.{1,18}饰演",
    r"由.{1,18}配音", r"登场作品", r"男主角", r"女主角", r"女主", r"原作(?:角色|人物)", r"来自《.{1,30}》世界", r"火影忍者世界",
]
MEDIA_RE = re.compile("|".join(MEDIA_PATTERNS), re.I)

# 现实人物传记证据。只有在没有作品角色证据时才使用。
REAL_BIO_RE = re.compile(
    r"(?:19|20)\d{2}年\d{1,2}月\d{1,2}日出生|"
    r"(?:中国|大陆|内地|韩国|美国|英国|法国).{0,10}(?:演员|歌手|主持人|导演|作家|运动员|企业家)|"
    r"(?:著名|知名|伟大).{0,8}(?:诗人|作家|军事家|政治家|科学家|艺术家|企业家)|"
    r"毕业于.{0,20}(?:大学|学院|科学院)|"
    r"演艺界|娱乐圈|知名演员|知名主持人|(?:男团|女团)成员|练习生|拥有.{0,8}粉丝|电影制片人",
    re.I,
)

HISTORICAL_RE = re.compile(
    r"(?:秦朝|汉朝|唐朝|宋朝|元朝|明朝|清朝|民国|三国时期|春秋|战国|古罗马|文艺复兴|巴洛克时期|工业革命时期)|"
    r"(?:皇帝|太子|皇后|公主|丞相|君王|将军|王朝|朝廷|宫廷|江湖|宗门|修仙|魔族|仙界|三界)",
    re.I,
)

NON_HUMAN_IDENTITY_RE = re.compile(
    r"(?:^|[，。；\s])(?:你是|我是|他是|她是|其为|角色是)?\s*"
    r"(?:一只|一头|一匹|一条|一个|一名)?\s*"
    r"(?:AI女孩|人工智能|机器人|人造人|电子生命|电子女儿|星球|行星|卫星|猫妖|猫猫少年|"
    r"恶魔|天使|奥特曼|妖怪|怪兽|外星人|神明|神君|魔尊|精灵|吸血鬼|僵尸|动物|bot)\b",
    re.I,
)

DAILY_ROLE_RE = re.compile(
    r"学生|老师|教师|医生|护士|心理咨询师|咨询师|朋友|闺蜜|恋人|男友|女友|丈夫|妻子|"
    r"父亲|母亲|哥哥|姐姐|弟弟|妹妹|同事|老板|店主|咖啡师|工人|程序员|科学家|退休|"
    r"职员|白领|客服|律师|记者|厨师|警察|教练|主播|博主|摄影师|花店|公司|学校|大学|家庭|现代",
    re.I,
)

FANTASY_NARRATIVE_RE = re.compile(
    r"未来的宇宙|星际|异世界|修仙|宗门|仙界|魔界|魔族|神界|天堂|地狱|王国|架空|"
    r"妾室|妻主|质子|皇子|公主|宫女|太监|皇后|神君|魔尊|白虎一族|兽族学院|"
    r"虚构角色|虚构世界|虚构宇宙|与现实无关|魔法世界|秘法师|拟人时空|重生后",
    re.I,
)

DAILY_CORE_ANCHOR_RE = re.compile(
    r"学生|老师|教师|医生|护士|心理咨询师|咨询师|朋友|闺蜜|恋人|男友|女友|丈夫|妻子|"
    r"父亲|母亲|哥哥|姐姐|弟弟|妹妹|同事|老板|店主|咖啡师|工人|程序员|科学家|退休|"
    r"职员|白领|客服|律师|记者|厨师|警察|教练|主播|博主|摄影师|花店|公司|学校|大学|家庭",
    re.I,
)
DAILY_CORE_EXCLUDE_RE = re.compile(
    r"杀手|折磨|战争兵器|抗日战争|战场|皇帝|太子|皇后|公主|宫廷|朝廷|唐朝|宋朝|元朝|明朝|清朝|"
    r"秦朝|汉朝|三国|古罗马|修仙|宗门|仙界|魔界|魔族|神界|天堂|地狱|星际|母星|星球|魔法|"
    r"虚构角色|虚构世界|虚构宇宙|拟人时空|电视剧|电影|小说|动漫|游戏|火影忍者|娱乐圈|演艺界|艺人|明星|粉丝|"
    r"民国|工业革命时期|墓地游荡|重生",
    re.I,
)

OPEN_TO_CLOSE = {"(": ")", "（": "）", "[": "]", "【": "】", "{": "}", "“": "”", "‘": "’", '"': '"'}
CONJUNCTION_PREFIX_RE = re.compile(r"^(但是|但|而且|并且|所以|因此|不过|然而|于是|同时|另外|此外|以及|与其|否则)")


def normalize_text(text: Any) -> str:
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text


def compact_key(text: Any) -> str:
    text = normalize_text(text).lower()
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", text)


def parse_profile(profile: Any) -> tuple[str, str]:
    """返回 (规范化文本, 解析模式)。"""
    if isinstance(profile, dict):
        return dict_to_profile_text(profile), "dictionary_object"
    text = normalize_text(profile)
    if text.startswith("{") and text.endswith("}"):
        for mode, loader in (("json_string", json.loads), ("python_literal_string", ast.literal_eval)):
            try:
                obj = loader(text)
                if isinstance(obj, dict):
                    return dict_to_profile_text(obj), mode
            except Exception:
                continue
    return text, "sentence_text"


def dict_to_profile_text(obj: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, value in obj.items():
        if isinstance(value, list):
            value_text = "、".join(normalize_text(v) for v in value if normalize_text(v))
        elif isinstance(value, dict):
            value_text = "；".join(f"{k}：{normalize_text(v)}" for k, v in value.items())
        else:
            value_text = normalize_text(value)
        if value_text:
            parts.append(f"{normalize_text(key)}：{value_text}")
    return "。".join(parts)


def has_unclosed_pair(text: str) -> bool:
    for opening, closing in OPEN_TO_CLOSE.items():
        if opening == closing == '"':
            if text.count('"') % 2:
                return True
        elif text.count(opening) != text.count(closing):
            return True
    return False


def split_profile_facts(profile_text: str) -> tuple[list[str], list[dict[str, str]]]:
    """仅按句末标点和换行切分，不按逗号切分。"""
    raw_parts = re.split(r"(?<=[。！？!?；;])|\n+", profile_text)
    facts: list[str] = []
    removed: list[dict[str, str]] = []
    seen: set[str] = set()

    for raw in raw_parts:
        fact = normalize_text(raw).strip("。！？!?；; ")
        if not fact:
            continue
        reason = ""
        is_key_value = bool(re.match(r"^[^：:]{1,12}[：:]\s*.+", fact))
        if len(compact_key(fact)) < 4 and not is_key_value:
            reason = "too_short"
        elif CONJUNCTION_PREFIX_RE.search(fact) and len(fact) < 18:
            reason = "starts_with_conjunction"
        elif has_unclosed_pair(fact):
            reason = "unclosed_pair"

        key = compact_key(fact)
        if not reason and key in seen:
            reason = "duplicate"

        if reason:
            removed.append({"fact": fact, "reason": reason})
        else:
            seen.add(key)
            facts.append(fact)
    return facts, removed


def get_query_answer_response(item: dict[str, Any]) -> tuple[str, str, str]:
    """**兼容 wrapper**，不再是字段路径 authority（`#88`）。

    bot 的字段路径现在只在 `source_adapters.BOT_ADAPTER` 一处。这里保留函数是为了不打断
    既有调用方，但它**不得**再自己写一份 `output.get(...)`——那只是把「双 authority」
    从三个消费者挪成两个 helper。

    生产链路已不经过本函数（由 `test_source_dispatch.py` 的 monkeypatch 用例守住）。
    """
    from .source_adapters import BOT_ADAPTER

    view = BOT_ADAPTER.source_view(item)
    return (
        normalize_text(view.query), normalize_text(view.answer), normalize_text(view.response),
    )


def source_view_query_answer_response(view: Any) -> tuple[str, str, str]:
    """已定位的 view → 归一化后的三元组。**归一化留在共享层**，adapter 不做。"""
    return (
        normalize_text(view.query), normalize_text(view.answer), normalize_text(view.response),
    )


def count_user_turns_in_view(view: Any) -> int:
    """`count_user_turns()` 的 view 版本。逻辑逐字相同，只是取值来源改成 view。

    刻意不改 `count_user_turns()` 自身：它按 raw item 取值，仍被既有调用方与 commit 1 的
    characterization 直接使用，改它会同时改动两个东西。
    """
    user_name = normalize_text(view.user_name)
    n = 0
    for message in view.dialogue or []:
        speaker = normalize_text(message.get("speaker"))
        if speaker.lower() == "user" or (user_name and speaker == user_name):
            n += 1
    return n


def dialogue_ends_with_user_in_view(view: Any) -> bool:
    """`dialogue_ends_with_user()` 的 view 版本，逻辑逐字相同。"""
    dialogue = view.dialogue or []
    if not dialogue:
        return False
    speaker = normalize_text(dialogue[-1].get("speaker"))
    user_name = normalize_text(view.user_name)
    return speaker.lower() == "user" or (user_name and speaker == user_name)


def count_user_turns(item: dict[str, Any]) -> int:
    user_name = normalize_text(item.get("user_name"))
    n = 0
    for message in item.get("dialogue") or []:
        speaker = normalize_text(message.get("speaker"))
        if speaker.lower() == "user" or (user_name and speaker == user_name):
            n += 1
    return n


def dialogue_ends_with_user(item: dict[str, Any]) -> bool:
    dialogue = item.get("dialogue") or []
    if not dialogue:
        return False
    speaker = normalize_text(dialogue[-1].get("speaker"))
    user_name = normalize_text(item.get("user_name"))
    return speaker.lower() == "user" or (user_name and speaker == user_name)


def answer_support_ratio(answer: str, profile_text: str, facts: list[str]) -> float:
    a = compact_key(answer)
    p = compact_key(profile_text)
    if not a:
        return 0.0
    if a in p:
        return 1.0

    # 对由顿号、逗号等组成的多项答案，计算被 profile 支持的成分比例。
    parts = [compact_key(x) for x in re.split(r"[、，,；;和及/]", answer) if compact_key(x)]
    if len(parts) > 1:
        supported = sum(1 for part in parts if part in p)
        if supported:
            return supported / len(parts)

    # 字符集合召回率，作为同义改写的保守近似。
    chars = {c for c in a if c not in "的是了和与及其一个"}
    if not chars:
        return 0.0
    best_texts = [p] + [compact_key(f) for f in facts]
    return max(len(chars & set(t)) / len(chars) for t in best_texts if t)


def detect_structured_conflicts(item: dict[str, Any], profile_text: str) -> list[str]:
    flags: list[str] = []
    name = normalize_text(item.get("character_name"))

    # 结构化列表内部重复。
    for key, value in item.items():
        if isinstance(value, list) and value:
            vals = [compact_key(v) for v in value if compact_key(v)]
            if len(vals) != len(set(vals)):
                flags.append(f"duplicate_values:{key}")

    # 中文名字段与角色名明显不一致。
    chinese_name = item.get("中文名")
    aliases: list[str] = []
    for alias_key in ("其他名", "别名", "称呼"):
        value = item.get(alias_key)
        if isinstance(value, list):
            aliases.extend(normalize_text(v) for v in value)
    if isinstance(chinese_name, list) and chinese_name:
        candidates = [normalize_text(v) for v in chinese_name] + aliases
        if name and not any(name == c or name in c or c in name for c in candidates if c):
            flags.append("character_name_conflicts_with_中文名")

    # 结构化性别与 profile 中明确的男/女主角描述冲突。
    gender = item.get("性别")
    if isinstance(gender, list) and gender:
        g = "、".join(normalize_text(v) for v in gender)
        profile_male = bool(re.search(r"男主角|男性角色|\b男\b|男，|男。", profile_text))
        profile_female = bool(re.search(r"女主角|女性角色|\b女\b|女，|女。", profile_text))
        if "女" in g and profile_male and not profile_female:
            flags.append("gender_conflict:structured_female_vs_profile_male")
        if "男" in g and profile_female and not profile_male:
            flags.append("gender_conflict:structured_male_vs_profile_female")

    return sorted(set(flags))


def classify_character(item: dict[str, Any], profile_text: str, *,
                       lexicon: ClassificationLexicon) -> dict[str, Any]:
    """给出 CharacterBench 四类标签和可解释证据。

    `lexicon` 是**必填关键字参数**，刻意不给默认值：给了默认值就等于留了一条
    embedded fallback 的路，而 `#6A` 的全部目的就是消除它。资产缺失时应当在
    加载阶段 fail-fast，而不是在这里悄悄用回内嵌常量。

    **优先级仍然由下面的 `if/elif` 控制流决定，不来自 `lexicon`。** 资产只回答
    「某个名字属于哪些组」；把分支顺序也数据化属于规则引擎重构，不在 `#6A` 范围内，
    那样三个字节锚也不再能证明等价。
    """
    name = normalize_text(item.get("character_name"))
    character_type = item.get("character_type")
    evidence: list[str] = []

    # 原始显式标签优先。
    if character_type == "real_character":
        return {
            "main_category": "celebrity",
            "sub_category": "real_or_historical_person",
            "confidence": 1.0,
            "evidence": ["source_field:character_type=real_character"],
        }
    if character_type == "virtual_character":
        return {
            "main_category": "fictional_character",
            "sub_category": "known_ip_or_scripted_character",
            "confidence": 1.0,
            "evidence": ["source_field:character_type=virtual_character"],
        }

    # 非人类角色优先于作品来源；这允许在混合集里独立统计非人类。
    #
    # 下面三个子类分支的 `正则 or name in <组>` 是**或**关系，不是 and，也不是只看组。
    # 外置最容易无意把它改成 and 或只剩 membership——而这三种在真实 250 条上可能给出
    # 相同结果，靠字节锚发现不了，只能靠合成测试正反两条钉住。
    if name in lexicon.group("known_non_human_names") or NON_HUMAN_IDENTITY_RE.search(profile_text) or re.search(r"母星|物灵星系|由音符构成的存在|拟人角色|拟人物|繁星的化身", profile_text):
        evidence.append("non_human_identity_marker")
        if re.search(r"AI|人工智能|机器人|人造人|电子|bot", profile_text, re.I) or name in lexicon.group("ai_or_artificial_entity"):
            sub = "ai_or_artificial_entity"
        elif re.search(r"猫|狗|狼|动物|妖", profile_text) or name in lexicon.group("animal_or_hybrid"):
            sub = "animal_or_hybrid"
        elif re.search(r"星球|行星|卫星", profile_text) or name in lexicon.group("object_or_celestial_entity"):
            sub = "object_or_celestial_entity"
        else:
            sub = "supernatural_non_human"
        return {"main_category": "non_human_character", "sub_category": sub, "confidence": 0.96, "evidence": evidence}

    # 明确的现实/历史人物姓名优先于泛化的时代词。
    if name in lexicon.group("known_real_or_historical_names"):
        return {
            "main_category": "celebrity",
            "sub_category": "real_or_historical_person",
            "confidence": 0.97,
            "evidence": ["known_real_or_historical_name"],
        }

    # 明确作品来源或已知 IP。
    if name in lexicon.group("known_ip_names") or MEDIA_RE.search(profile_text):
        return {
            "main_category": "fictional_character",
            "sub_category": "known_ip_or_scripted_character",
            "confidence": 0.95,
            "evidence": ["known_ip_name_or_media_source_marker"],
        }

    # 现实人物传记。
    if REAL_BIO_RE.search(profile_text):
        return {
            "main_category": "celebrity",
            "sub_category": "public_person_or_biographical_persona",
            "confidence": 0.84,
            "evidence": ["public_biography_marker"],
        }

    # 原创叙事、古代、奇幻和科幻人物。
    if FANTASY_NARRATIVE_RE.search(profile_text):
        return {
            "main_category": "fictional_character",
            "sub_category": "original_fictional_or_world_bounded_character",
            "confidence": 0.86,
            "evidence": ["fantasy_or_world_bounded_narrative_marker"],
        }
    if HISTORICAL_RE.search(profile_text):
        return {
            "main_category": "fictional_character",
            "sub_category": "historical_style_or_original_narrative",
            "confidence": 0.76,
            "evidence": ["historical_narrative_without_verified_real_identity"],
        }

    # 日常生活角色需要现实职业/关系证据。
    if DAILY_ROLE_RE.search(profile_text):
        return {
            "main_category": "daily_life_character",
            "sub_category": "ordinary_contemporary_human_role",
            "confidence": 0.88,
            "evidence": ["ordinary_life_role_marker"],
        }

    # 无明显类型证据时，保守归入日常类但要求人工复核。
    return {
        "main_category": "daily_life_character",
        "sub_category": "human_like_persona_uncertain",
        "confidence": 0.55,
        "evidence": ["fallback_human_like_classification"],
    }


LEXICAL_SUPPORT_THRESHOLD = 0.55  # unchanged threshold; only its consequence changes (v0.6/A1.5 patch)


def quality_assessment(item: dict[str, Any], profile_text: str, facts: list[str],
                       removed_facts: list[dict[str, str]], *, source_view: Any) -> dict[str, Any]:
    """v0.6/A1.5 patch: 'reference_answer_weakly_supported_by_profile' downgraded from a
    review_flags gate to a diagnostic_flags signal. It is a character-overlap heuristic
    (answer_support_ratio), not a semantic judgment -- it cannot reliably tell
    "he has a sister" from "he does not have a sister" apart, so it must not by itself
    move a record to quality_status=review. Real semantic support review is deferred
    until target_constraint exists (post A3/B1), tracked via semantic_support_review_pending.
    """
    hard_errors: list[str] = []
    review_flags: list[str] = []
    diagnostic_flags: list[str] = []

    # 取自上游 resolve 一次、逐条 materialize 一次的 sidecar view（`#88`）。
    # 本函数不再直读 raw 的来源相关字段——那会形成同一 source schema 的第二个读取边界。
    query, answer, response = source_view_query_answer_response(source_view)
    user_turns = count_user_turns_in_view(source_view)

    if len(compact_key(profile_text)) < MIN_PROFILE_CHARS:
        hard_errors.append(f"profile_too_short<{MIN_PROFILE_CHARS}")
    if user_turns < MIN_USER_TURNS:
        hard_errors.append(f"user_turns_too_few<{MIN_USER_TURNS}")
    if not dialogue_ends_with_user_in_view(source_view):
        hard_errors.append("dialogue_does_not_end_with_user")
    if not query:
        hard_errors.append("missing_query")
    if not answer:
        hard_errors.append("missing_reference_answer")
    if not response:
        hard_errors.append("missing_character_response")

    # Structural review flags (these DO gate quality_status=review -- unchanged behavior)
    if len(facts) < MIN_FACTS_FOR_PASS:
        review_flags.append(f"too_few_clean_facts<{MIN_FACTS_FOR_PASS}")

    conflict_flags = detect_structured_conflicts(item, profile_text)
    review_flags.extend(conflict_flags)

    if any(r["reason"] == "unclosed_pair" for r in removed_facts):
        review_flags.append("profile_contains_unclosed_bracket_or_quote")

    # Lexical support: diagnostic-only, does NOT gate quality_status (v0.6/A1.5 fix)
    support = answer_support_ratio(answer, profile_text, facts)
    semantic_support_review_pending = False
    if support < LEXICAL_SUPPORT_THRESHOLD:
        diagnostic_flags.append("lexical_support_below_threshold")
        semantic_support_review_pending = True

    if hard_errors:
        status = "exclude"
    elif review_flags:
        status = "review"
    else:
        status = "pass"

    return {
        "quality_status": status,
        "hard_errors": sorted(set(hard_errors)),
        "review_flags": sorted(set(review_flags)),
        "diagnostic_flags": sorted(set(diagnostic_flags)),
        "semantic_support_review_pending": semantic_support_review_pending,
        "profile_char_count": len(profile_text),
        "clean_fact_count": len(facts),
        "removed_fact_count": len(removed_facts),
        "user_turn_count": user_turns,
        "answer_profile_support_ratio": round(support, 4),
    }


MAPPING_ELIGIBILITY_SCHEMA_VERSION = "a1_mapping_eligibility_v0.1"

# 冻结顺序。一条记录同时命中多项时，reasons 必须按这个次序输出——直接从
# set 取会让字节随哈希顺序漂移，产物就不再是确定的。
MAPPING_ELIGIBILITY_REASONS = (
    "profile_too_short",
    "missing_character_name",
    "no_cleaned_profile_facts",
    "unsupported_profile_shape",
)

# parse_profile() 当前只会返回这四种。第四个 blocker 因此在结构上不可触发，
# 这是刻意的 fail-closed 占位：真正的 adapter 形态合同属于 #6，本轮不实现
# adapter，但枚举必须完整——否则将来新增一种 parse_mode 时，未登记的形态会
# 按 eligible 静默放行。
SUPPORTED_PROFILE_PARSE_MODES = frozenset(
    {"dictionary_object", "json_string", "python_literal_string", "sentence_text"}
)


def mapping_eligibility(
    item: dict[str, Any], profile_text: str, facts: list[str], parse_mode: str
) -> dict[str, Any]:
    """判断这条记录的 profile 能不能用于抽取人设事实，与 benchmark 可用性无关。

    刻意不读 quality_assessment() 的返回值，四个判据各自独立算。#39 的根因
    正是"把 benchmark hard error 直接复制成 mapping blocker"——共享
    hard_errors（哪怕只是筛一个子集）会把同一个耦合原样复刻回来：
    missing_reference_answer 这类记录的 character_profile 可能完好无损，
    profile facts 完全可映射，不该因为缺参考答案就被挡在 A3 之外。

    反方向同样成立：profile 太短的记录即使 query / response / annotation
    齐全，也不该进入 A3。所以两个判断必须各算各的，不是一个筛另一个。
    """
    blockers: set[str] = set()

    if len(compact_key(profile_text)) < MIN_PROFILE_CHARS:
        blockers.add("profile_too_short")
    if not normalize_text(item.get("character_name")):
        blockers.add("missing_character_name")
    if not facts:
        blockers.add("no_cleaned_profile_facts")
    if parse_mode not in SUPPORTED_PROFILE_PARSE_MODES:
        blockers.add("unsupported_profile_shape")

    reasons = [r for r in MAPPING_ELIGIBILITY_REASONS if r in blockers]
    return {
        "schema_version": MAPPING_ELIGIBILITY_SCHEMA_VERSION,
        "status": "ineligible" if reasons else "eligible",
        "reasons": reasons,
    }


def score_polarity(item: dict[str, Any]) -> str:
    score = item.get("annotation_score", item.get("gold"))
    if score in POSITIVE_SCORES:
        return "positive"
    if score in NEGATIVE_SCORES:
        return "negative"
    return "unknown"


def stable_id(item: dict[str, Any], index: int) -> str:
    raw = f"{item.get('id','')}|{normalize_text(item.get('character_name'))}|{index}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def process_records(data: list[dict[str, Any]], *,
                    lexicon: ClassificationLexicon,
                    source_views: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """`lexicon` 与 `source_views` 都必填且**只转交**——本函数不碰路径、不加载、不缓存，
    也**不自己解析 source schema**（`#88`）。

    `source_views` 是上游 resolve 一次、逐条 materialize 一次的 sidecar，与 `data` 逐位
    对应。本函数按 index 取用，长度不符时显式失败而不是 `zip` 静默截断。

    整个 A1 run 只在 `main()` 加载一次词表。让下游各自加载会带来三个问题：同一次 run
    里可能读到两份不同的资产；provenance 记的是哪一份变得不确定；测试与并行运行都要
    各自 mock 文件系统。
    """
    processed: list[dict[str, Any]] = []
    duplicate_keys: set[str] = set()
    report = {
        "input_records": len(data),
        "profile_parse_modes": Counter(),
        "categories": Counter(),
        "quality_statuses": Counter(),
        "mapping_eligibility_statuses": Counter(),
        "mapping_ineligible_reasons": Counter(),
        "score_polarity": Counter(),
        "removed_fact_reasons": Counter(),
        "duplicate_records_excluded": 0,
    }

    from .source_adapters import assert_views_align

    assert_views_align(source_views, data)

    for index, original in enumerate(data):
        item = copy.deepcopy(original)
        source_view = source_views[index]
        profile_text, parse_mode = parse_profile(item.get("character_profile"))
        facts, removed_facts = split_profile_facts(profile_text)
        classification = classify_character(item, profile_text, lexicon=lexicon)
        quality = quality_assessment(item, profile_text, facts, removed_facts,
                                     source_view=source_view)
        # 和 quality 平行，从同一批输入各算各的。刻意放在下面的重复判定之前：
        # 那段会改写 quality，放在它之前，"benchmark 内容重复不影响映射资格"
        # 就是结构性的，不依赖谁记得别去改。
        eligibility = mapping_eligibility(item, profile_text, facts, parse_mode)
        # 与 quality 用**同一个** view（`#88`）：dedup_key 进记录身份，两处若各自解释一次
        # raw record，human adapter 日后稍有 fallback 差异就会让同一条记录在两个消费者眼里
        # 不是同一组 query/answer。
        query, answer, _ = source_view_query_answer_response(source_view)

        dedup_key = f"{compact_key(item.get('character_name'))}|{compact_key(query)}|{compact_key(answer)}"
        if dedup_key in duplicate_keys:
            quality["quality_status"] = "exclude"
            quality["hard_errors"] = sorted(set(quality["hard_errors"] + ["duplicate_character_query_answer_record"]))
            report["duplicate_records_excluded"] += 1
        else:
            duplicate_keys.add(dedup_key)

        review_required = quality["quality_status"] == "review" or classification["confidence"] < 0.75
        metadata = {
            # 刻意不带 processing_version：这是未发布的中间结构，字段集合小于
            # 任何一个正式产物（domain_metadata / score_semantics /
            # classification_provenance 都由 build_v02() 之后才补齐）。
            # processing_version 的含义是"当前这条完整记录符合哪个正式发布合同"，
            # 给中间结构填一个发布版本号，会让两种形状不同的对象共享同一个身份。
            # 由 build_v02() / build_v10() 各自显式赋值，发布出口再断言一次。
            "record_uid": stable_id(item, index),
            "source_index": index,
            "normalized_character_name": normalize_text(item.get("character_name")),
            "profile_parse_mode": parse_mode,
            "normalized_character_profile": profile_text,
            "cleaned_profile_facts": facts,
            "removed_profile_fragments": removed_facts,
            "character_classification": classification,
            "quality_assessment": quality,
            "mapping_eligibility": eligibility,
            "score_polarity": score_polarity(item),
            "review_required": review_required,
        }
        item["processing_metadata"] = metadata
        processed.append(item)

        report["profile_parse_modes"][parse_mode] += 1
        report["categories"][classification["main_category"]] += 1
        report["quality_statuses"][quality["quality_status"]] += 1
        report["mapping_eligibility_statuses"][eligibility["status"]] += 1
        for reason in eligibility["reasons"]:
            report["mapping_ineligible_reasons"][reason] += 1
        report["score_polarity"][metadata["score_polarity"]] += 1
        for removed in removed_facts:
            report["removed_fact_reasons"][removed["reason"]] += 1

    # Counter 转普通 dict，便于 JSON 序列化。
    for key in ("profile_parse_modes", "categories", "quality_statuses",
                "mapping_eligibility_statuses", "mapping_ineligible_reasons",
                "score_polarity", "removed_fact_reasons"):
        report[key] = dict(sorted(report[key].items()))
    return processed, report


def usable(record: dict[str, Any]) -> bool:
    return record["processing_metadata"]["quality_assessment"]["quality_status"] != "exclude"


def high_confidence(record: dict[str, Any], threshold: float = 0.75) -> bool:
    return record["processing_metadata"]["character_classification"]["confidence"] >= threshold


def daily_core_suitable(record: dict[str, Any]) -> bool:
    profile = record["processing_metadata"]["normalized_character_profile"]
    return bool(DAILY_CORE_ANCHOR_RE.search(profile)) and not bool(DAILY_CORE_EXCLUDE_RE.search(profile))


def make_daily_core(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """高置信度、现实日常场景明确的角色；疑点仍保留 review 标记。"""
    return [
        r for r in records
        if usable(r)
        and high_confidence(r, 0.75)
        and r["processing_metadata"]["character_classification"]["main_category"] == "daily_life_character"
        and daily_core_suitable(r)
    ]


def make_fictional_stress(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """虚构人物与非人类人物压力测试集。"""
    return [
        r for r in records
        if usable(r)
        and high_confidence(r, 0.75)
        and r["processing_metadata"]["character_classification"]["main_category"]
        in {"fictional_character", "non_human_character"}
    ]


def proportional_take(group: list[dict[str, Any]], quota: int, rng: random.Random) -> list[dict[str, Any]]:
    """在一个主类别内尽可能保持正负样本各半，并兼顾 data_source。"""
    positives = [r for r in group if r["processing_metadata"]["score_polarity"] == "positive"]
    negatives = [r for r in group if r["processing_metadata"]["score_polarity"] == "negative"]
    unknowns = [r for r in group if r["processing_metadata"]["score_polarity"] == "unknown"]

    def diverse_shuffle(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in items:
            buckets[str(r.get("data_source", "unknown"))].append(r)
        for bucket in buckets.values():
            rng.shuffle(bucket)
        ordered: list[dict[str, Any]] = []
        while any(buckets.values()):
            for source in sorted(buckets):
                if buckets[source]:
                    ordered.append(buckets[source].pop())
        return ordered

    positives = diverse_shuffle(positives)
    negatives = diverse_shuffle(negatives)
    unknowns = diverse_shuffle(unknowns)

    neg_target = min(len(negatives), quota // 2)
    pos_target = min(len(positives), quota - neg_target)
    selected = negatives[:neg_target] + positives[:pos_target]

    # 一侧不足时由另一侧补足。
    remaining = quota - len(selected)
    pool = negatives[neg_target:] + positives[pos_target:] + unknowns
    pool = diverse_shuffle(pool)
    selected.extend(pool[:remaining])
    rng.shuffle(selected)
    return selected


def make_mixed_generalization(records: list[dict[str, Any]], seed: int = MIXED_RANDOM_SEED) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按四大类最大等额抽样，并在类内尽量保持正负平衡。"""
    categories = ["daily_life_character", "fictional_character", "celebrity", "non_human_character"]
    eligible: dict[str, list[dict[str, Any]]] = {}
    for category in categories:
        eligible[category] = [
            r for r in records
            if usable(r)
            and high_confidence(r, 0.75)
            and r["processing_metadata"]["character_classification"]["main_category"] == category
        ]

    quota = min((len(v) for v in eligible.values()), default=0)
    rng = random.Random(seed)
    selected: list[dict[str, Any]] = []
    per_category: dict[str, Any] = {}
    for category in categories:
        chosen = proportional_take(eligible[category], quota, rng)
        selected.extend(chosen)
        per_category[category] = {
            "eligible": len(eligible[category]),
            "selected": len(chosen),
            "positive": sum(r["processing_metadata"]["score_polarity"] == "positive" for r in chosen),
            "negative": sum(r["processing_metadata"]["score_polarity"] == "negative" for r in chosen),
        }
    rng.shuffle(selected)
    return selected, {"quota_per_category": quota, "total": len(selected), "per_category": per_category, "seed": seed}


def summarize_subset(records: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "records": len(records),
        "categories": dict(Counter(
            r["processing_metadata"]["character_classification"]["main_category"] for r in records
        )),
        "quality_statuses": dict(Counter(
            r["processing_metadata"]["quality_assessment"]["quality_status"] for r in records
        )),
        "score_polarity": dict(Counter(
            r["processing_metadata"]["score_polarity"] for r in records
        )),
        "review_required": sum(bool(r["processing_metadata"]["review_required"]) for r in records),
        "unique_characters": len({normalize_text(r.get("character_name")) for r in records}),
    }


def write_json(path: Path, payload: Any) -> None:
    # 同 characterbench_pipeline.write_json，走 artifact_io 的字节合同。
    # 两份实现刻意不合并：这一份不建父目录，调用方依赖这个差异。
    write_characterbench_pipeline_json_v1(path, payload)


def main() -> None:
    parser = argparse.ArgumentParser(description="Process CharacterBench into three project subsets.")
    parser.add_argument("--input", required=True, help="Input CharacterBench JSON file")
    parser.add_argument("--output-dir", required=True, help="Output directory")
    parser.add_argument("--seed", type=int, default=MIXED_RANDOM_SEED, help="Deterministic seed for mixed set")
    # 同 characterbench_pipeline：这个独立 CLI 也是生产入口，不能绕过 dispatch。
    parser.add_argument("--source-id", required=True,
                        help="输入来源 ID，合法值由 source_adapters 注册表决定")
    parser.add_argument("--classification-lexicon", required=True,
                        help="私有分类词表路径。**必填、无默认值**：本模块是被按文件路径"
                             "加载的 legacy 入口，给默认值等于在这里再开一条隐式来源。")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    raw = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise ValueError("Input must be a JSON list of objects")

    lexicon = load_classification_lexicon(args.classification_lexicon)
    from .source_adapters import materialize_source_views, resolve_source_adapter
    adapter = resolve_source_adapter(args.source_id)
    records, report = process_records(
        raw, lexicon=lexicon, source_views=materialize_source_views(adapter, raw),
    )
    daily = make_daily_core(records)
    fictional = make_fictional_stress(records)
    mixed, mixed_report = make_mixed_generalization(records, seed=args.seed)

    daily_ids = {r["processing_metadata"]["record_uid"] for r in daily}
    fictional_ids = {r["processing_metadata"]["record_uid"] for r in fictional}
    mixed_ids = {r["processing_metadata"]["record_uid"] for r in mixed}
    for record in records:
        uid = record["processing_metadata"]["record_uid"]
        membership = []
        if uid in daily_ids:
            membership.append("daily_core")
        if uid in fictional_ids:
            membership.append("fictional_stress")
        if uid in mixed_ids:
            membership.append("mixed_generalization")
        record["processing_metadata"]["subset_membership"] = membership

    report["outputs"] = {
        "daily_core": summarize_subset(daily),
        "fictional_stress": summarize_subset(fictional),
        "mixed_generalization": summarize_subset(mixed),
        "mixed_sampling": mixed_report,
    }

    write_json(output_dir / "characterbench_daily_core.json", daily)
    write_json(output_dir / "characterbench_fictional_stress.json", fictional)
    write_json(output_dir / "characterbench_mixed_generalization.json", mixed)
    write_json(output_dir / "processing_report.json", report)

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
