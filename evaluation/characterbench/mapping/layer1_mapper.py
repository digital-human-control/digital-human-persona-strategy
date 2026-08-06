"""
evaluation.characterbench.mapping.layer1_mapper

A3 Layer1：把 attribute_consistency_bot 的250条已处理记录，按角色分组后
自动映射成 persona_schema 的候选约束。产出的是**候选**，不是最终定论。

v4.2修正（这轮真实数据抽检发现的问题）：
  1. 关系抽取改用位置绑定的match_relation()（见relation_keywords.py），不再
     用_extract_subject()对整句独立搜索——关键词来自作品名/别称列表、实体
     抓到无关分句这类错配现在会被过滤或正确降级为needs_review。
  2. mapping_candidate_id之前由"第一个见到的source_record_uid+文本+片段序号"
     生成，去重时保留哪条候选是字典迭代顺序决定的，导致同样的逻辑内容因为
     输入记录顺序不同得到不同ID。改成去重完成后，用dedup_key()本身（不含
     任何来源信息）生成最终ID，跟输入顺序无关。
  3. 新增mapping_risk_tier/mapping_risk_reason/mapping_risk_flags（A3-MC，#24），
     供A3-L2直接按映射风险筛选，不需要自己重新整理CSV。该字段取代了早期的
     review_priority/review_reason——旧口径把benchmark严重性
     （annotation_score）和数据质量疑点（semantic_support_review_pending）
     混进了映射风险，导致"构建P"和"构建benchmark"两条链纠缠在一起。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from persona_schema import IdentitySubtype

from .eligibility_gate import gate_records
from .relation_keywords import match_relation, starts_with_relation_keyword
from .source_occurrence import SourceOccurrence


class DuplicateSourceOccurrenceError(ValueError):
    """同一逻辑候选内出现了重复的occurrence身份（#39）。

    刻意做成异常而不是第五个mapping_eligibility原因：eligibility描述的是
    "这条记录的profile能不能抽取人设事实"，是正常的数据判断；occurrence身份
    重复描述的是"同一个来源被数了两遍"，是结构错误。把它包装成正常业务状态，
    运行报告上只会多出一条ineligible，真正的摄入错误被藏起来了。
    """


def _candidate_locator(dedup_key: tuple) -> str:
    """给异常消息用的稳定候选摘要，不是mapping_candidate_id本身。

    candidate ID会出现在校准产物里，本项目一律不写进日志和异常（#39 数据边界）。
    这里输出它的二次摘要：同一条候选每次都得到同一个值，足够把两条报错关联到
    同一个候选；要定位到具体哪条，在受控环境里对候选全集重算本函数即可。
    """
    return hashlib.sha256(_stable_candidate_id(dedup_key).encode("utf-8")).hexdigest()[:12]


_AUTO_MAPPED_THRESHOLD = 0.8
# MR3（中置信度规则命中）的下界。上界直接引用_AUTO_MAPPED_THRESHOLD，
# 不重复硬编码0.8——阈值调整时两处必须一起变。
_MR3_MIN_CONFIDENCE = 0.5

# mapping_risk_tier()接受的全部mapping_status。_status()当前只产出这两种，
# 单列出来是为了让"合法状态"有一个唯一定义处：定级函数开头据此fail-fast，
# 状态枚举将来扩展时，漏改这里会立刻炸在定级入口，而不是让新状态顺着某条
# 分支静默拿到一个等级。
_VALID_MAPPING_STATUSES = frozenset({"needs_review", "auto_mapped"})

# A3-MC等级表的唯一定义处。run_layer1的排序权重从这里派生，不要在别处
# 重新列一遍MR0-MR5——等级增删时只应该有一个地方需要改。
# 顺序即风险从高到低，下标直接用作排序权重。
_RISK_TIERS = ("MR0", "MR1", "MR2", "MR3", "MR4", "MR5")
_VALID_RISK_TIERS = frozenset(_RISK_TIERS)

_EMPLOYMENT_MARKERS = ("公司", "任职", "就职", "工作单位", "供职")
_ASPIRATION_MARKERS = ("想要", "想成为", "希望", "渴望", "梦想", "追求", "立志", "目标是",
                        "认为", "觉得", "坚信", "信奉", "崇尚", "看重", "在乎")

_PERSONALITY_MARKERS = ("性格", "脾气", "行为特点", "为人", "内向", "外向", "冷静", "急躁",
                         "善良", "固执", "乐观", "悲观", "害羞", "胆小", "勇敢", "自信", "谨慎",
                         "温柔", "开朗", "幽默", "耐心", "热情", "有礼貌")
_INTEREST_MARKERS = ("爱好", "喜欢", "兴趣", "擅长", "热爱", "痴迷")
_ACHIEVEMENT_MARKERS = ("获得", "荣获", "冠军", "奖项", "成就", "荣誉", "夺得", "打破记录")
_BACKGROUND_MARKERS = ("出生", "毕业", "职业", "身份", "是一名", "是一位", "籍贯", "国籍", "生于")
_EXPERIENCE_MARKERS = ("经历", "曾经", "曾任", "曾在", "曾是", "曾担任", "从事过")

_BOILERPLATE_MARKERS = ("以下是一段", "之间的对话", "以下对话")


def _status(confidence: float) -> str:
    return "auto_mapped" if confidence >= _AUTO_MAPPED_THRESHOLD else "needs_review"


def _slugify_persona_id(character_name: str) -> str:
    normalized = re.sub(r"\s+", "", character_name)
    short_hash = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:6]
    safe_name = re.sub(r"[^\w\u4e00-\u9fff]", "_", normalized)
    return f"persona_{safe_name}_{short_hash}"


def _is_boilerplate(text: str) -> bool:
    return any(marker in text for marker in _BOILERPLATE_MARKERS)


def _split_compound_fact(text: str) -> list[str]:
    """v4.11修正：之前只在"整句至少2个分句各自命中关系关键词"时才拆分——
    "他认识合成己,她的丈夫是合成庚"里"认识"不在关系词表，relation_hits只有1，
    整句不拆，后续的"非首段代词开头"风险检测根本没有机会运行，"合成庚"
    就这样绕过了检测直接auto_mapped。现在只要有任意非首分句本身满足"代词
    （去掉连接词后）开头 + 自己能命中关系关键词"，也触发拆分，让风险检测
    有机会介入——这不是新增更多关键词去覆盖"认识/帮助/遇到"之类的动词，
    是修拆分条件和风险检测之间脱节的结构问题。

    v4.13再修一次同类问题："妹妹是小baby,名叫合成寅"单独出现时（不像合成
    新之助那条真实数据一样前面还有妈妈/爸爸凑够relation_hits>=2）同样不会
    被拆分——命名续接门控只有在拆分已经发生的前提下才生效，最小场景反而
    漏网。补第三个触发条件：非首分句本身是命名续接（名叫/叫/名字是开头），
    且紧邻的前一分句能命中关系关键词，也触发拆分。
    """
    segments = re.split(r"[,，]", text)
    segments = [s.strip() for s in segments if s.strip()]
    if len(segments) <= 1:
        return [text]
    relation_hits = sum(1 for s in segments if match_relation(s) is not None)
    has_anaphoric_relation_segment = any(
        idx > 0
        and _LEADING_CONNECTOR.sub("", s).startswith(_ANAPHORIC_PRONOUNS)
        and match_relation(s) is not None
        for idx, s in enumerate(segments)
    )
    has_naming_continuation_segment = any(
        idx > 0
        and _is_naming_continuation(s)
        and match_relation(segments[idx - 1]) is not None
        for idx, s in enumerate(segments)
    )
    if relation_hits >= 2 or has_anaphoric_relation_segment or has_naming_continuation_segment:
        return segments
    return [text]


@dataclass
class MappingCandidate:
    persona_id: str
    character_name: str
    source_record_uid: str
    source_domain: str
    raw_fact_text: str
    constraint_type_candidate: str  # "identity_fact" | "relationship" | "value_boundary" | "unknown"
    mapping_method: str
    mapping_confidence: float
    mapping_status: str
    mapping_reason: str
    # A3-MC（#24）：纯映射风险分层，取代旧的review_priority/review_reason。
    # 旧字段把benchmark严重性和数据质量疑点混进了映射风险，已整体移除。
    # tier默认None而不是某个合法等级——定级要看persona同名冲突这类跨persona
    # 信息，只能由apply_mapping_risk()在map_dataset()之后补齐。给它一个合法
    # 默认值会让"跳过定级直接序列化"的产物看起来完全正常，实际是伪装的。
    # 未定级只用tier is None表达，reason/flags保持""和[]，不做三套判空。
    mapping_risk_tier: Optional[str] = None
    mapping_risk_reason: str = ""
    mapping_risk_flags: list[str] = field(default_factory=list)
    subtype_candidate: Optional[str] = None
    value: Optional[str] = None
    subject: Optional[str] = None
    relation: Optional[str] = None
    status: Optional[str] = None
    topic: Optional[str] = None
    preferred_position: Optional[str] = None
    occurrence_count: int = 1
    source_record_uids: list[str] = field(default_factory=list)
    persona_resolution_pending: bool = False
    # 单值兼容字段：同一逻辑候选全部来源里最低的annotation score。CharacterBench
    # 里分数越低越严重，所以取最小值＝取最严重的那个来源，不是"代表候选自己的
    # 分数"——代表候选只按source_record_uid字典序选，跟严重程度无关。
    # 完整分布在source_annotation_scores，下游要判断分布请读那个字段。
    source_annotation_score: Optional[int] = None
    source_annotation_scores: list[int] = field(default_factory=list)  # 完整分数分布
    source_domains: list[str] = field(default_factory=list)  # 完整来源domain分布
    source_semantic_support_review_pending: bool = False
    audit_sample_selected: bool = False
    # 拆分来源追溯：source_fact_text是拆分前的完整原文，segment_index是这一段
    # 在拆分结果里的位置（0=第一段）。context_dependent=True表示这一段以代词
    # 开头且不是第一段——代词很可能指代前一分句里的另一个实体，不是persona
    # 本人，这种情况不能直接auto_mapped，即使关键词匹配和实体抽取本身没问题。
    source_fact_text: str = ""  # 代表来源的原文，保留兼容
    segment_index: int = 0  # 代表来源的片段位置，保留兼容
    source_fact_texts: list[str] = field(default_factory=list)  # 全部来源原文
    segment_indices: list[int] = field(default_factory=list)  # 全部来源片段位置
    context_dependent: bool = False
    # A3-MC（#24）内部字段：去重前每个来源的完整快照，由_dedup()在保守聚合
    # 之前填充。刻意不进to_dict()——见下方to_dict()和
    # docs/characterbench/a3_mc_calibration_design.md 4.2。
    # compare=False：来源快照是追溯信息，不是候选身份的一部分。
    source_occurrences: list[SourceOccurrence] = field(
        default_factory=list, repr=False, compare=False,
    )
    # 最终由dedup阶段填充，不在构造时决定——见_dedup()里的说明
    mapping_candidate_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        # A3-MC内部字段，只在内存里给校准builder用，不进A3-L1产物。
        # 这里用的是dict(self.__dict__)，新增字段会自动混进来，所以必须显式
        # pop——1820/1899(95.8%)的候选只有一个occurrence，序列化等于把顶层
        # 字段逐字复制一遍，candidates.json会涨33%，还会连带改CSV列、产物
        # SHA和v4.15 manifest基线。
        d.pop("source_occurrences", None)
        d["source_record_uids"] = list(self.source_record_uids)
        d["mapping_risk_flags"] = list(self.mapping_risk_flags)
        return d

    def dedup_key(self) -> tuple:
        """决定"两条候选算不算同一个逻辑约束"的口径。value_boundary专属的
        topic字段必须包含在内——之前漏了，"自由观/自由很重要"和"个人权利/
        自由很重要"这两个topic不同、preferred_position恰好相同的候选，
        会被判成同一个逻辑候选，拿到同一个candidate ID。"""
        normalized_value = re.sub(r"\s+", "", (self.value or self.preferred_position or "")).strip()
        normalized_topic = re.sub(r"\s+", "", (self.topic or "")).strip()
        return (
            self.persona_id, self.constraint_type_candidate, self.subtype_candidate,
            self.relation, self.status, (self.subject or "").strip(), normalized_topic, normalized_value,
        )


def _classify_segment_content(
    persona_id: str, character_name: str, record_uid: str, source_domain: str, segment: str,
    annotation_score: Optional[int] = None, semantic_support_review_pending: bool = False,
) -> list[MappingCandidate]:
    """核心分类逻辑，不关心这个segment是不是拆分产生的、拆分后排第几——
    那部分由外层的_classify_segment()处理，见其docstring。"""
    common = dict(persona_id=persona_id, character_name=character_name,
                  source_record_uid=record_uid, source_domain=source_domain, raw_fact_text=segment,
                  source_record_uids=[record_uid], source_annotation_score=annotation_score,
                  source_semantic_support_review_pending=semantic_support_review_pending)

    matched = match_relation(segment, character_name)
    if matched:
        rel_type, rel_status, keyword, entities, confident = matched
        if not entities:
            confidence = 0.5
            return [MappingCandidate(
                **common, constraint_type_candidate="relationship",
                value=segment, subject="（待人工确认）", relation=rel_type.value, status=rel_status.value,
                mapping_method="content_keyword_match", mapping_confidence=confidence,
                mapping_status=_status(confidence),
                mapping_reason=f"内容匹配关系关键词'{keyword}'->{rel_type.value}，"
                               f"关键词附近未能锚定出可信实体，需人工补全",
            )]
        # confident=False：连接字符可能是名字一部分（"和珅"），或者是两个并列的
        # 真实实体但不完全确定——两种都不给auto_mapped置信度，只是不确定的原因
        # 在mapping_reason里说清楚，不能一概而论说"没有实体"
        if confident:
            confidence = 0.8
            multi_note = f"（原句包含{len(entities)}个并列实体，已拆分）" if len(entities) > 1 else ""
            reason_suffix = multi_note
        else:
            confidence = 0.6
            reason_suffix = ("（连接字符前后皆有内容，无法确定是两个并列实体还是同一个名字的一部分，"
                              "已保守保留全部候选，需人工确认）" if len(entities) > 1 else
                              "（连接字符一侧为空，可能是名字本身包含该字符，如'和珅'/'及川彻'，"
                              "已整体保留，需人工确认）")
        return [
            MappingCandidate(
                **common, constraint_type_candidate="relationship",
                value=segment, subject=entity, relation=rel_type.value, status=rel_status.value,
                mapping_method="content_keyword_match", mapping_confidence=confidence,
                mapping_status=_status(confidence),
                mapping_reason=f"内容匹配关系关键词'{keyword}'->{rel_type.value}，实体锚定抽取为'{entity}'{reason_suffix}",
            )
            for entity in entities
        ]

    for markers, subtype, label in (
        (_PERSONALITY_MARKERS, IdentitySubtype.PERSONALITY, "性格"),
        (_INTEREST_MARKERS, IdentitySubtype.INTEREST, "兴趣"),
        (_ACHIEVEMENT_MARKERS, IdentitySubtype.ACHIEVEMENT, "成就"),
        (_BACKGROUND_MARKERS, IdentitySubtype.BACKGROUND, "背景"),
        (_EXPERIENCE_MARKERS, IdentitySubtype.EXPERIENCE, "经历"),
    ):
        if any(m in segment for m in markers):
            confidence = 0.75
            return [MappingCandidate(
                **common, constraint_type_candidate="identity_fact", subtype_candidate=subtype.value,
                value=segment, mapping_method="content_keyword_match", mapping_confidence=confidence,
                mapping_status=_status(confidence),
                mapping_reason=f"内容含{label}相关措辞，判定为identity_fact.{subtype.value}",
            )]

    if any(m in segment for m in _ASPIRATION_MARKERS):
        confidence = 0.45
        return [MappingCandidate(
            **common, constraint_type_candidate="value_boundary",
            topic="未分类志向/观点", preferred_position=segment,
            mapping_method="content_keyword_match", mapping_confidence=confidence, mapping_status=_status(confidence),
            mapping_reason="内容含志向/期望措辞，归入value_boundary候选，topic/position需人工确认",
        )]

    if any(m in segment for m in _EMPLOYMENT_MARKERS):
        confidence = 0.6
        return [MappingCandidate(
            **common, constraint_type_candidate="identity_fact", subtype_candidate=IdentitySubtype.BACKGROUND.value,
            value=segment, mapping_method="content_keyword_match", mapping_confidence=confidence,
            mapping_status=_status(confidence), mapping_reason="内容含职业相关措辞，判定为identity_fact.background，建议抽检确认",
        )]

    return [MappingCandidate(
        **common, constraint_type_candidate="unknown", subtype_candidate=None,
        value=segment, mapping_method="fallback_default", mapping_confidence=0.3, mapping_status="needs_review",
        mapping_reason="no_reliable_type_signal：内容未匹配任何已知关键词类别，需人工判断",
    )]


_ANAPHORIC_PRONOUNS = ("他", "她", "他们", "她们", "其")
# "且她的丈夫是合成庚"这类，代词前面挂了个连接词，裸代词开头的检测捕捉不到。
# 先剥掉最多一个句首连接词（和外层空白/逗号），再检查剩下的是不是代词开头。
_LEADING_CONNECTOR = re.compile(r"^(?:且|并且|而且|而|然后|随后|同时|另外|此外)?[\s,，]*")

# "妹妹是小baby,名叫合成寅"——前一段给了关系候选的实体名"小baby"，下一段
# 紧接着又给了一个名字"合成寅"，说明前一段抽到的很可能是昵称/称呼而不是
# 正式姓名，这条关系候选的实体名不可靠，需要人工看后一段再确认真正该用
# 哪个名字。
_NAMING_CONTINUATION_MARKERS = ("名叫", "叫", "名字是")


def _is_naming_continuation(segment: str) -> bool:
    normalized = _LEADING_CONNECTOR.sub("", segment.strip())
    return normalized.startswith(_NAMING_CONTINUATION_MARKERS)


def _classify_segment(
    persona_id: str, character_name: str, record_uid: str, source_domain: str, segment: str,
    annotation_score: Optional[int] = None, semantic_support_review_pending: bool = False,
    source_fact_text: str = "", segment_index: int = 0, inherited_risk: bool = False,
    naming_continuation_follows: bool = False,
) -> list[MappingCandidate]:
    """在_classify_segment_content()算出的结果之上，处理"这一段是不是拆分
    产生的、拆分后排第几"这件事——"他有一个妹妹合成己,她的丈夫是合成庚"拆开后
    第二段"她的丈夫是合成庚"单独看，关键词和实体抽取都没问题（"丈夫"->
    spouse，实体"合成庚"），但"她"实际指代前一分句的"合成己"，不是persona
    本人——这条候选如果直接auto_mapped，就会把"合成己的丈夫"错误写成
    "persona的配偶"。

    不做真正的共指消解，保守处理：segment_index>0（不是拆分后的第一段）且
    以"他/她/他们/她们/其"开头的，不管前面算出来多高的置信度，一律降到
    needs_review，因为代词的指代对象不可靠。这个规则不区分候选类型——
    identity_fact/value_boundary如果落进这种segment，同样可能把"别人的属性"
    错误安在persona身上，不是只有relationship会中招。

    inherited_risk：v4.11新增。"她的大哥是合成丙,父亲是合成丁"里，第二段
    "父亲是合成丁"自己不以代词开头，但紧接在被判定为代词风险的前一段之后，
    很可能承接的还是前一段引入的那个人（合成乙），不是persona本人——这个
    继承关系由map_record_facts()按segment顺序算好后传进来，不在这里重新算。

    naming_continuation_follows：v4.12新增。"妹妹是小baby,名叫合成寅"里，
    "妹妹是小baby"被单独抽出实体名"小baby"，但紧接着的下一段"名叫合成寅"
    表明真正的名字是"合成寅"——"小baby"更像是昵称/描述而不是正式姓名。不去
    猜两段该怎么合并，只把前一段的置信度降下来，交给人工确认到底该用哪个
    名字。这个"下一段是不是命名续接"由map_record_facts()往前看一步算好后
    传进来。
    """
    candidates = _classify_segment_content(
        persona_id, character_name, record_uid, source_domain, segment,
        annotation_score=annotation_score, semantic_support_review_pending=semantic_support_review_pending,
    )

    normalized_segment = _LEADING_CONNECTOR.sub("", segment.strip())
    starts_with_pronoun = segment_index > 0 and normalized_segment.startswith(_ANAPHORIC_PRONOUNS)
    is_context_dependent = starts_with_pronoun or (segment_index > 0 and inherited_risk)
    for c in candidates:
        c.source_fact_text = source_fact_text
        c.segment_index = segment_index
        if is_context_dependent:
            c.context_dependent = True
            if c.mapping_confidence > 0.6:
                c.mapping_confidence = 0.6
            c.mapping_status = _status(c.mapping_confidence)
            reason_suffix = (
                "；此片段由拆分产生且以代词开头，代词可能指代前一分句中的其他实体而非persona本人"
                if starts_with_pronoun else
                "；此片段承接前一个被判定为代词风险的分句，可能仍在描述前一分句引入的其他实体而非persona本人"
            )
            c.mapping_reason += reason_suffix + "，需人工确认真实指代对象后再判断是否可用"
        if naming_continuation_follows and c.constraint_type_candidate == "relationship":
            # 只对relationship类型生效——命名续接关心的是"这个名字对不对"，
            # 只有带subject字段的关系候选才有"名字"这个概念。identity_fact/
            # value_boundary这类没有subject，跟"下一段在澄清名字"这件事
            # 没有直接关系，不应该被无关地牵连降级。
            c.context_dependent = True
            if c.mapping_confidence > 0.6:
                c.mapping_confidence = 0.6
            c.mapping_status = _status(c.mapping_confidence)
            c.mapping_reason += ("；naming_continuation_requires_review：下一分句以"
                                  "名叫/叫/名字是开头，很可能给出了更准确的名字，"
                                  "本段抽取到的实体名可能只是昵称或描述，需人工确认")
    return candidates


def map_record_facts(record: dict[str, Any]) -> list[MappingCandidate]:
    pm = record["processing_metadata"]
    character_name = pm["normalized_character_name"]
    persona_id = _slugify_persona_id(character_name)
    record_uid = pm["record_uid"]
    raw_domain = pm["domain_metadata"]["raw_domain"]
    facts = pm["cleaned_profile_facts"]
    annotation_score = record.get("annotation_score")
    semantic_support_review_pending = pm.get("quality_assessment", {}).get("semantic_support_review_pending", False)

    candidates: list[MappingCandidate] = []
    for fact_text in facts:
        if _is_boilerplate(fact_text):
            continue
        segments = _split_compound_fact(fact_text)
        risk_active = False  # 每条fact_text重新开始，不跨fact传播
        for idx, segment in enumerate(segments):
            if _is_boilerplate(segment):
                continue
            normalized = _LEADING_CONNECTOR.sub("", segment.strip())
            starts_with_pronoun = idx > 0 and normalized.startswith(_ANAPHORIC_PRONOUNS)
            inherited_risk = idx > 0 and risk_active and not starts_with_pronoun
            next_segment = segments[idx + 1] if idx + 1 < len(segments) else None
            naming_continuation_follows = bool(next_segment and _is_naming_continuation(next_segment))

            candidates.extend(_classify_segment(
                persona_id, character_name, record_uid, raw_domain, segment,
                annotation_score=annotation_score,
                semantic_support_review_pending=semantic_support_review_pending,
                source_fact_text=fact_text, segment_index=idx, inherited_risk=inherited_risk,
                naming_continuation_follows=naming_continuation_follows,
            ))

            # 更新下一段要不要继续继承风险：这一段自己是代词开头 -> 风险确立；
            # 这一段是继承来的风险、且自己是"裸关系称谓开头"（省略主语的
            # 陈述句），风险继续往后传；除此之外（不是代词开头、也不是
            # 承接风险的裸称谓句），链条在这里断开，风险清零——不能让风险
            # 无限传播到fact末尾，那样会连"回到persona自己"之后的内容也
            # 一起误伤。
            starts_with_bare_relation = starts_with_relation_keyword(normalized)
            risk_active = starts_with_pronoun or (risk_active and starts_with_bare_relation)
    return candidates


def _stable_candidate_id(dedup_key: tuple) -> str:
    """跟输入顺序无关：只由逻辑内容（dedup_key本身）决定，不掺入
    source_record_uid/segment_index这类"谁先被处理到"的信息。

    用canonical JSON而不是"|".join()——後者存在分隔符碰撞风险：
    (subject="张|三", value="李四") 和 (subject="张", value="三|李四")
    用"|"拼接会得到完全相同的字符串，进而得到相同ID，即使它们是两个不同的
    逻辑候选。JSON序列化每个字段自带引号定界，不会有这个问题（persona_schema
    的id_generator.py本来就是这么做的，这里统一成同一套做法）。
    """
    payload = json.dumps(list(dedup_key), ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    persona_id = dedup_key[0]
    return f"cand:{persona_id}:{digest}"


def mapping_risk_tier(c: MappingCandidate) -> tuple[str, str, list[str]]:
    """纯映射风险定级，返回(mapping_risk_tier, mapping_risk_reason, mapping_risk_flags)。

    只回答"这条候选的映射归属有多不确定"。来源元数据里的
    source_annotation_score（benchmark严重性，属A5链）和
    source_semantic_support_review_pending（数据质量疑点，属A2/A6链）
    一律不参与定级——把它们混进来正是旧review_priority的问题。

    MR0是发布阻塞级：persona归属或跨分句关系owner未解决，可能把别的实体的
    事实写进当前persona的约束库。MR0优先于其余所有等级判定，且与
    mapping_status正交——auto_mapped的候选同样可能是MR0（persona_resolution_pending
    是映射完成后按同名冲突追加的标记，不改变mapping_status）。

    注意：本函数不定义发布审计池。审计池永远是全部mapping_status==auto_mapped
    的候选，见run_layer1的auto_mapped_audit_pool()——MR5只是"未命中MR0的
    auto_mapped"，不能用来推导审计范围。
    """
    # 状态校验必须放在最前面，早于flags计算和MR0返回。
    # 之前这个检查在函数末尾，于是"非法状态"与"命中MR0"是两条互相遮蔽的路径：
    # 只要候选带上persona_resolution_pending或context_dependent，函数在第一段
    # 就return "MR0"了，末尾的raise根本走不到——非法的mapping_status会被静默
    # 放行，而后面的validate_mapping_risk_assignment()只看mapping_risk_tier
    # 是否合法，看到"MR0"同样放行，最终产物就能带着非法状态落盘。
    # 合同是"除这两种状态外一律报错"，那就不能让任何一条正常返回路径排在它前面。
    if c.mapping_status not in _VALID_MAPPING_STATUSES:
        raise ValueError(
            f"unsupported mapping_status: {c.mapping_status!r} "
            f"(candidate={c.mapping_candidate_id or c.raw_fact_text!r})"
        )

    flags = []
    if c.persona_resolution_pending:
        flags.append("persona_resolution_pending")
    if c.context_dependent:
        flags.append("context_dependent")
    if flags:
        reasons = {
            "persona_resolution_pending": "所属persona存在同名冲突，需先确认合并或拆分",
            "context_dependent": "候选来自跨分句代词/省略主语/裸关系称谓承接，真实指代对象未确认",
        }
        return "MR0", "；".join(reasons[f] for f in flags), flags

    if c.mapping_status == "needs_review":
        if c.constraint_type_candidate == "relationship":
            return "MR1", "关系候选待确认关系主体、目标或关系类型", flags
        if c.constraint_type_candidate == "unknown":
            return "MR2", "无可靠类型信号，建议按角色批量复核", flags
        if (c.mapping_method == "content_keyword_match"
                and _MR3_MIN_CONFIDENCE <= c.mapping_confidence < _AUTO_MAPPED_THRESHOLD):
            return "MR3", "中置信度规则命中已知类型，确认成本低，优先处理", flags
        return "MR4", "常规待复核候选", flags

    if c.mapping_status == "auto_mapped":
        return "MR5", "未命中MR0风险的高置信度自动映射候选", flags

    # 走到这里说明状态合法（开头已校验）却没被任何分支接住，属于分支表本身漏了
    # 情况，而不是输入非法。之前这里是无条件return MR5，等于"不是needs_review
    # 就当成风险最低的一档"，新状态会被静默定级成MR5并直接进发布流程。宁可炸。
    raise AssertionError(
        f"mapping_status {c.mapping_status!r} 合法但未被任何定级分支覆盖 "
        f"(candidate={c.mapping_candidate_id or c.raw_fact_text!r})"
    )


def validate_mapping_risk_assignment(candidates: list["MappingCandidate"]) -> None:
    """写文件前的合同断言：每条候选都必须有合法的mapping_risk_tier。

    apply_mapping_risk()正常跑完就一定满足，所以这里拦的是"有人挪动了调用
    顺序/在定级之后又追加了候选"这类回归——那种情况下产物会带着None或非法
    等级流进下游，而下游（排序、统计、A3-L2筛选）没有任何一处会主动发现。
    """
    invalid = [
        c.mapping_candidate_id or repr(c.raw_fact_text)
        for c in candidates
        if c.mapping_risk_tier not in _VALID_RISK_TIERS
    ]
    if invalid:
        raise RuntimeError(
            f"{len(invalid)} candidates do not have a valid mapping risk tier: "
            f"{sorted(invalid)[:5]}{' ...' if len(invalid) > 5 else ''}"
        )


def _dedup(candidates: list[MappingCandidate]) -> list[MappingCandidate]:
    """去重后单值字段（source_record_uid/source_domain/source_annotation_score）
    之前取"字典迭代顺序里先遇到的那条"，导致输入记录顺序变了这些字段跟着变。
    改成按source_record_uid排序后取字典序最小的那条作代表——同一组候选不管
    输入顺序如何，代表候选永远是同一条。source_annotation_score取组内最小值
    （分数越低代表越严重的冲突，理应保留更"紧急"的信号，不是任选一个）。

    单值字段（source_domain/source_annotation_score）只反映"代表候选"那一条，
    看不出这组候选实际来自几个不同domain、几个不同分数——真实数据里45组
    候选横跨多个source_domain、22组横跨多个annotation_score。补充
    source_domains/source_annotation_scores两个完整分布字段，单值字段保留
    不动，不破坏已有消费方。

    "代表候选"选取只保证顺序无关，不保证选中的就是风险最低/最高的那条——
    如果同一逻辑候选一个来源是干净的独立陈述（auto_mapped），另一个来源是
    跨分句代词指代（context_dependent, needs_review），代表候选究竟是谁，
    只取决于哪个source_record_uid字典序更小，跟这条候选到底可不可信没有
    关系。所以context_dependent/mapping_confidence/mapping_status这三个
    "可信度相关"字段不能只用代表候选自己的值，要在整个group里做保守聚合：
    只要有一个来源风险高，合并后的结论就不能比那个风险更低。
    """
    groups: dict[tuple, list[MappingCandidate]] = defaultdict(list)
    for c in candidates:
        groups[c.dedup_key()].append(c)

    result = []
    for key, group in groups.items():
        # 必须在任何聚合之前快照。下面的保守聚合会把代表候选的
        # mapping_confidence/mapping_status/context_dependent改成整组最差的值，
        # 聚合之后再快照就会把合并结论错误地写回单来源记录，
        # "是哪个来源导致降级"也就查不出来了。
        occurrences = sorted(
            (SourceOccurrence.from_candidate(c) for c in group),
            key=lambda o: o.sort_key(),
        )

        # 同一occurrence身份在一组里出现两次，意味着同一个来源对象被摄入或
        # 拼接了两遍——这是流水线不变式被破坏，不是"内容相似"的脏数据。
        # 折叠掉它会让occurrence_count看起来正常，而"这条候选有多少独立来源
        # 支持"正是人工校准判断可信度的主要依据；静默折叠等于掩盖上游bug。
        # 刻意不先set()再计数：那个写法本身就是折叠。
        occurrence_ids = [o.occurrence_id() for o in occurrences]
        unique_ids = set(occurrence_ids)
        if len(occurrence_ids) != len(unique_ids):
            duplicated = sorted({i for i in occurrence_ids if occurrence_ids.count(i) > 1})
            raise DuplicateSourceOccurrenceError(
                "同一逻辑候选内出现重复的occurrence身份："
                f"error_code=duplicate_source_occurrence "
                f"candidate_digest={_candidate_locator(key)} "
                f"duplicate_occurrence_ids={duplicated} "
                f"duplicate_count={len(occurrence_ids) - len(unique_ids)}"
            )

        representative = min(group, key=lambda c: c.source_record_uid)
        representative.source_occurrences = occurrences
        representative.occurrence_count = len(group)
        representative.source_record_uids = sorted({c.source_record_uid for c in group})
        representative.source_domains = sorted({c.source_domain for c in group})
        representative.source_fact_texts = sorted({c.source_fact_text for c in group if c.source_fact_text})
        representative.segment_indices = sorted({c.segment_index for c in group})
        representative.source_semantic_support_review_pending = any(
            c.source_semantic_support_review_pending for c in group
        )
        scores = sorted({c.source_annotation_score for c in group if c.source_annotation_score is not None})
        representative.source_annotation_scores = scores
        representative.source_annotation_score = scores[0] if scores else None

        # 保守聚合可信度相关字段，不能只看代表候选自己的
        any_context_dependent = any(c.context_dependent for c in group)
        any_needs_review = any(c.mapping_status == "needs_review" for c in group)
        min_confidence = min(c.mapping_confidence for c in group)
        if (any_context_dependent and not representative.context_dependent) or (
            any_needs_review and representative.mapping_status != "needs_review"
        ):
            representative.mapping_reason += (
                "；同一逻辑候选的其他来源存在更高风险（跨分句代词指代或本身需人工复核），"
                "已按最谨慎的来源保守合并结论"
            )
        representative.context_dependent = any_context_dependent
        representative.mapping_confidence = min_confidence
        representative.mapping_status = "needs_review" if any_needs_review else _status(min_confidence)

        representative.mapping_candidate_id = _stable_candidate_id(key)
        result.append(representative)
    return result


@dataclass(frozen=True)
class MappingDatasetResult:
    """一次带门禁的映射结果。

    `eligible_records` 必须随候选一起交出去，不能让下游自己再按 status 过滤
    一遍：#39 的整改目标是"门禁只有一处"，下游每多写一处过滤，就多一处可能
    与门禁口径漂开的地方。实测过一个真实后果——persona 同名冲突检测如果拿到
    全量 records，一条 profile_too_short 的不可映射记录会因为 profile 极短而
    与同名 eligible 记录的重叠率必然低于阈值，把对方整个 persona 拖进 MR0。
    """

    grouped_candidates: dict[str, list[MappingCandidate]]
    eligible_records: tuple[dict[str, Any], ...]
    eligibility_report: dict[str, Any]


def _map_eligible_records(
    eligible_records: tuple[dict[str, Any], ...],
) -> dict[str, list[MappingCandidate]]:
    grouped: dict[str, list[MappingCandidate]] = {}
    for record in eligible_records:
        candidates = map_record_facts(record)
        if not candidates:
            continue
        persona_id = candidates[0].persona_id
        grouped.setdefault(persona_id, []).extend(candidates)
    return {pid: _dedup(candidates) for pid, candidates in grouped.items()}


def map_dataset_gated(records: list[dict[str, Any]]) -> MappingDatasetResult:
    """映射入口，先过 A1→A3 输入门禁再抽取候选（#39）。

    门禁放在这里而不是放在prepare_risk_calibrated_candidates()里：map_dataset
    由mapping/__init__.py导出为公开API，任何直接调用它的路径都会绕过更外层的
    门禁。放在这一层，四条已知路径（run_layer1.run、verify_release_csv、
    prepare_risk_calibrated_candidates、A3-MC builder）全部覆盖，将来新增的
    调用方也不需要记得自己补一道。
    """
    eligible_records, eligibility_report = gate_records(records)
    return MappingDatasetResult(
        grouped_candidates=_map_eligible_records(eligible_records),
        eligible_records=eligible_records,
        eligibility_report=eligibility_report,
    )


def map_dataset(records: list[dict[str, Any]]) -> dict[str, list[MappingCandidate]]:
    return map_dataset_gated(records).grouped_candidates


def apply_mapping_risk(grouped: dict[str, list["MappingCandidate"]]) -> None:
    """就地填充mapping_risk_tier/mapping_risk_reason/mapping_risk_flags。
    放在map_dataset()之外调用，因为定级要看persona_resolution_pending这类
    跨persona的信息，map_dataset()本身按persona独立处理，不掌握这个全局信息。"""
    for candidates in grouped.values():
        for c in candidates:
            c.mapping_risk_tier, c.mapping_risk_reason, c.mapping_risk_flags = mapping_risk_tier(c)
