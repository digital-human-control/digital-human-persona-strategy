"""
evaluation.characterbench.mapping.relation_keywords

v4.2修正（这轮真实数据抽检发现：关键词匹配和实体抽取是两个独立步骤，各自在
整句范围内搜索，没有绑定同一个关系词出现的位置，导致关键词来自作品名/别称
列表，实体却抽到句子里完全无关的另一段文字）。

改成位置绑定：每个关键词出现的具体位置，先做否定信号检查（是否在《书名号》
里、是否在"称为/称呼为"这类别称罗列语境里），通过了才在这个具体位置附近
（不是整句范围）抽实体。任何一步不满足就跳过这次出现，继续找关键词表里
下一个候选，而不是"随便在整句里找到一个是字句就凑合用"。
"""
from __future__ import annotations

import re

from persona_schema import RelationStatus, RelationType

_KEYWORD_TABLE: list[tuple[str, RelationType, RelationStatus]] = [
    ("前女友", RelationType.PARTNER, RelationStatus.FORMER),
    ("前男友", RelationType.PARTNER, RelationStatus.FORMER),
    ("前妻", RelationType.SPOUSE, RelationStatus.FORMER),
    ("前夫", RelationType.SPOUSE, RelationStatus.FORMER),
    ("曾经的恋人", RelationType.PARTNER, RelationStatus.FORMER),

    ("父母", RelationType.PARENT, RelationStatus.CURRENT),
    ("妈妈", RelationType.PARENT, RelationStatus.CURRENT),
    ("母亲", RelationType.PARENT, RelationStatus.CURRENT),
    ("爸爸", RelationType.PARENT, RelationStatus.CURRENT),
    ("父亲", RelationType.PARENT, RelationStatus.CURRENT),
    ("双亲", RelationType.PARENT, RelationStatus.CURRENT),

    ("爷爷", RelationType.FAMILY_MEMBER, RelationStatus.CURRENT),
    ("奶奶", RelationType.FAMILY_MEMBER, RelationStatus.CURRENT),
    ("外公", RelationType.FAMILY_MEMBER, RelationStatus.CURRENT),
    ("外婆", RelationType.FAMILY_MEMBER, RelationStatus.CURRENT),

    ("儿子", RelationType.CHILD, RelationStatus.CURRENT),
    ("女儿", RelationType.CHILD, RelationStatus.CURRENT),

    ("哥哥", RelationType.SIBLING, RelationStatus.CURRENT),
    ("姐姐", RelationType.SIBLING, RelationStatus.CURRENT),
    ("弟弟", RelationType.SIBLING, RelationStatus.CURRENT),
    ("妹妹", RelationType.SIBLING, RelationStatus.CURRENT),
    ("兄弟", RelationType.SIBLING, RelationStatus.CURRENT),
    ("姐妹", RelationType.SIBLING, RelationStatus.CURRENT),

    ("妹夫", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("姐夫", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("嫂子", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("大舅子", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("小姨子", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("岳父", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("岳母", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("公公", RelationType.IN_LAW, RelationStatus.CURRENT),
    ("婆婆", RelationType.IN_LAW, RelationStatus.CURRENT),

    ("视为家人", RelationType.FAMILY_MEMBER, RelationStatus.CURRENT),
    ("家族成员", RelationType.FAMILY_MEMBER, RelationStatus.CURRENT),

    ("妻子", RelationType.SPOUSE, RelationStatus.CURRENT),
    ("丈夫", RelationType.SPOUSE, RelationStatus.CURRENT),
    ("老公", RelationType.SPOUSE, RelationStatus.CURRENT),
    ("老婆", RelationType.SPOUSE, RelationStatus.CURRENT),
    ("配偶", RelationType.SPOUSE, RelationStatus.CURRENT),

    ("女友", RelationType.PARTNER, RelationStatus.CURRENT),
    ("男友", RelationType.PARTNER, RelationStatus.CURRENT),
    ("女朋友", RelationType.PARTNER, RelationStatus.CURRENT),
    ("男朋友", RelationType.PARTNER, RelationStatus.CURRENT),
    ("恋人", RelationType.PARTNER, RelationStatus.CURRENT),
    ("伴侣", RelationType.PARTNER, RelationStatus.CURRENT),

    ("同班同学", RelationType.CLASSMATE, RelationStatus.CURRENT),
    ("同学", RelationType.CLASSMATE, RelationStatus.CURRENT),

    ("师父", RelationType.TEACHER, RelationStatus.CURRENT),
    ("导师", RelationType.TEACHER, RelationStatus.CURRENT),
    ("徒弟", RelationType.STUDENT, RelationStatus.CURRENT),

    ("队友", RelationType.TEAMMATE, RelationStatus.CURRENT),

    ("上司", RelationType.EMPLOYER, RelationStatus.CURRENT),
    ("雇主", RelationType.EMPLOYER, RelationStatus.CURRENT),
    ("下属", RelationType.EMPLOYEE, RelationStatus.CURRENT),
    ("同事", RelationType.COLLEAGUE, RelationStatus.CURRENT),

    ("同伴", RelationType.ALLY, RelationStatus.CURRENT),
    ("盟友", RelationType.ALLY, RelationStatus.CURRENT),

    ("统治者", RelationType.AUTHORITY, RelationStatus.CURRENT),
    ("君主", RelationType.AUTHORITY, RelationStatus.CURRENT),
    ("陛下", RelationType.AUTHORITY, RelationStatus.CURRENT),

    ("敌人", RelationType.RIVAL, RelationStatus.CURRENT),
    ("对手", RelationType.RIVAL, RelationStatus.CURRENT),
    ("宿敌", RelationType.RIVAL, RelationStatus.CURRENT),

    ("朋友", RelationType.FRIEND, RelationStatus.CURRENT),
    ("好友", RelationType.FRIEND, RelationStatus.CURRENT),
    ("闺蜜", RelationType.FRIEND, RelationStatus.CURRENT),
    ("死党", RelationType.FRIEND, RelationStatus.CURRENT),
    ("知己", RelationType.FRIEND, RelationStatus.CURRENT),

    ("老板", RelationType.EMPLOYER, RelationStatus.CURRENT),
    ("员工", RelationType.EMPLOYEE, RelationStatus.CURRENT),
    ("老师", RelationType.TEACHER, RelationStatus.CURRENT),
    ("学生", RelationType.STUDENT, RelationStatus.CURRENT),
    ("教练", RelationType.TEAMMATE, RelationStatus.CURRENT),
    ("国王", RelationType.AUTHORITY, RelationStatus.CURRENT),
    ("女王", RelationType.AUTHORITY, RelationStatus.CURRENT),
]

_AMBIGUOUS_KEYWORDS = {"老板", "员工", "老师", "学生", "教练", "国王", "女王"}
_OTHER_PARTY_MARKERS = ("我的", "你的", "他的", "她的", "咱们的", "我们的", "角色的", "对方的")
_FORMER_MARKERS = ("曾经", "以前", "过去的", "已故")

_ALIAS_LIST_MARKERS = ("称为", "称呼为", "又叫", "别称", "昵称", "外号")

_DISQUALIFYING_ENTITY_WORDS = (
    "一个", "一位", "一名", "角色", "关系", "电影", "电视剧", "小说", "作品",
    "演员", "歌手", "主角", "女主角", "男主角", "由", "饰演", "剧中",
)

_FUNCTION_WORD_ENTITIES = {"既", "也", "又", "还", "则", "但", "而", "并", "都", "就", "才",
                            "无论", "不管", "即使", "虽然", "尽管"}

# "A与B""你和X"这类结构里，A如果是这些自指代词，说明A就是角色本人，
# 应该被过滤掉，只保留真正的另一方；如果A不是代词（是个真实名字），
# 说明这是"两个并列实体"，两个都要保留，不能只留最后一个
_SELF_REFERENCE_PRONOUNS = {"你", "我", "他", "她", "它", "他们", "她们", "咱们", "我们", "对方"}

_FORWARD_ENTITY = re.compile(r"^(?:是|叫|名叫)\s*([^\s,，。！!？?是叫]{1,14})")
_BACKWARD_ENTITY = re.compile(r"([^\s,，。！!？?是叫]{1,14})是$")


def _entity_ok(entity: str) -> bool:
    if not entity or entity in _FUNCTION_WORD_ENTITIES:
        return False
    return not any(w in entity for w in _DISQUALIFYING_ENTITY_WORDS)


def _strip_leading_self_reference(raw: str, self_refs: set[str]) -> str:
    """"他与合成戌、合成亥是队友""你和合成午是闺蜜"这类，先把开头的"自指+连词"
    整体去掉，剩下的部分再决定要不要按顿号继续拆——不能对整串直接按连词无脑
    切，"和珅"里的"和"不是连词，但"他与"里的"与"是。"""
    for ref in sorted(self_refs, key=len, reverse=True):
        for connector in ("与", "和"):
            prefix = ref + connector
            if raw.startswith(prefix):
                return raw[len(prefix):].strip()
    return raw


def _split_entities(raw: str, character_name: str = "") -> tuple[list[str], bool]:
    """返回 (实体列表, confident)。

    confident=True：可以直接给auto_mapped置信度——顿号分隔（中文人名基本不会
    含顿号），或者连词一侧明确是自指（角色本人/代词），过滤掉后只剩单一实体，
    这两种情况足够确定。

    confident=False：这次拆分本身不确定，两种可能都算——(a) 连词两侧看起来
    都是独立实体("仙乐国主和仙乐王后")，为了不重蹈"只留最后一个"覆辙，两个
    都保留，但不敢打包票一定该拆；(b) 连词一侧是空的("和珅"分成""和"珅")，
    这种情况下大概率连接字符本身就是名字的一部分，不当成连词处理，整体保留
    为一个实体，但同样不确定这就是完整、正确的人名。两种都应该被调用方降级
    为needs_review，不能直接auto_mapped。
    """
    self_refs = set(_SELF_REFERENCE_PRONOUNS)
    if character_name:
        self_refs.add(character_name.strip())

    raw = _strip_leading_self_reference(raw, self_refs)

    dun_parts = [p.strip() for p in raw.split("、") if p.strip()]
    if len(dun_parts) > 1:
        kept = [p for p in dun_parts if _entity_ok(p)]
        kept = kept if kept else dun_parts
        # 顿号拆出来的每一段，自己内部还可能藏着没处理的与/和/及/以及
        # ("张三、李四和王五"顿号拆完，"李四和王五"这一段本身还没解决)——
        # 只要有一段这样，整体就不能算confident，否则"李四和王五"会被当成
        # 一个人名直接auto_mapped。
        has_unresolved_connector = any(
            connector in part for part in kept for connector in ("以及", "与", "和", "及")
        )
        return kept, not has_unresolved_connector

    for connector in ("以及", "与", "和", "及"):  # 更长的词先匹配，避免"以及"被"及"截断
        idx = raw.find(connector)
        if idx == -1:
            continue
        left = raw[:idx].strip()
        right = raw[idx + len(connector):].strip()
        if not left or not right:
            # 连词一侧是空的：大概率连接字符本身是名字的一部分（"和珅""及川彻"），
            # 不当成连词拆，整体保留，但不确定，不能给auto_mapped置信度
            whole = raw.strip()
            return ([whole] if _entity_ok(whole) else []), False
        if left in self_refs and right not in self_refs:
            return ([right] if _entity_ok(right) else []), True
        if right in self_refs and left not in self_refs:
            return ([left] if _entity_ok(left) else []), True
        # 两侧都不是自指、都非空：两个真实实体并列，两个都保留，
        # 但这也可能是名字本身带连接字符的巧合，不确定，降级处理
        entities = [p for p in (left, right) if _entity_ok(p)]
        return entities, False

    single = raw.strip()
    return ([single] if _entity_ok(single) else []), True


def _is_inside_title_brackets(text: str, pos: int) -> bool:
    before = text[:pos]
    last_open = before.rfind("《")
    if last_open == -1:
        return False
    return "》" not in before[last_open:]


def _has_alias_marker_before(text: str, pos: int, window: int = 8) -> bool:
    context = text[max(0, pos - window):pos]
    return any(m in context for m in _ALIAS_LIST_MARKERS)


def _has_other_party_marker_nearby(text: str, pos: int, window: int = 6) -> bool:
    context = text[max(0, pos - window):pos]
    return any(m in context for m in _OTHER_PARTY_MARKERS)


def _has_former_marker_near(text: str, keyword_pos: int, window: int = 5) -> bool:
    context = text[max(0, keyword_pos - window):keyword_pos]
    return any(m in context for m in _FORMER_MARKERS)


def _extract_entities_near(text: str, keyword: str, pos: int, character_name: str = "") -> tuple[list[str], bool]:
    """只在keyword这一次具体出现的位置附近找实体，不搜整句。
    返回 (实体列表, confident)，confident语义见_split_entities()。"""
    keyword_end = pos + len(keyword)
    forward_window = text[keyword_end:keyword_end + 20]
    m = _FORWARD_ENTITY.match(forward_window)
    if m:
        entities, confident = _split_entities(m.group(1), character_name)
        if entities:
            return entities, confident

    backward_window = text[max(0, pos - 16):pos]
    m2 = _BACKWARD_ENTITY.search(backward_window)
    if m2:
        entities, confident = _split_entities(m2.group(1), character_name)
        if entities:
            return entities, confident

    return [], True


def match_relation(
    text: str, character_name: str = "",
) -> tuple[RelationType, RelationStatus, str, list[str], bool] | None:
    """返回 (RelationType, RelationStatus, 命中的关键词原文, 实体列表, confident)。
    实体列表为空不代表"不是关系"，代表"关键词命中了但这次附近没找到可信实体"——
    调用方应该据此给低置信度。
    confident=False表示实体拆分本身不确定（两个并列实体，或连接字符可能是
    名字一部分），调用方不应该直接给auto_mapped置信度，即使实体列表非空。
    完全没有关键词命中（或所有出现都被否定信号排除）才返回None。
    """
    for keyword, rel_type, status in _KEYWORD_TABLE:
        pos = text.find(keyword)
        while pos != -1:
            disqualified = (
                _is_inside_title_brackets(text, pos)
                or _has_alias_marker_before(text, pos)
                or (keyword in _AMBIGUOUS_KEYWORDS and not _has_other_party_marker_nearby(text, pos))
            )
            if not disqualified:
                entities, confident = _extract_entities_near(text, keyword, pos, character_name)
                final_status = status
                if status == RelationStatus.CURRENT and _has_former_marker_near(text, pos):
                    final_status = RelationStatus.FORMER
                return rel_type, final_status, keyword, entities, confident
            pos = text.find(keyword, pos + 1)
    return None


def starts_with_relation_keyword(text: str) -> bool:
    """检测text（连接词已剥离后）是不是紧邻以"关键词+是/叫/名叫"开头——
    "父亲是合成丁"这种省略主语、承接前文的裸关系陈述。跟match_relation()
    不同：这里只关心关键词是不是恰好在最前面，不做书名号/别称语境过滤，
    调用方(map_record_facts的风险传播逻辑)自己决定要不要采信，这个函数
    只负责"看起来像不像一个省略主语的关系陈述"。
    """
    for keyword, _, _ in _KEYWORD_TABLE:
        if text.startswith(keyword) and text[len(keyword):].startswith(("是", "叫", "名叫")):
            return True
    return False
