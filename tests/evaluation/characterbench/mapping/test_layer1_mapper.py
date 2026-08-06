"""
Layer1 mapper 测试。v4.3新增部分覆盖：并列实体拆分、former标记位置绑定。
_classify_segment现在返回list（因为一句话可能拆出多条关系候选），
之前假设返回单个对象的测试相应改成取[0]或检查整个列表。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import pytest

from persona_schema import IdentitySubtype, RelationType

from evaluation.characterbench.mapping.layer1_mapper import (
    MappingCandidate,
    _classify_segment,
    _split_compound_fact,
    apply_mapping_risk,
    map_dataset,
    map_record_facts,
)
from evaluation.characterbench.mapping.relation_keywords import match_relation
from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
)


def _fake_record(raw_domain: str, facts: list[str], character_name: str = "测试角色",
                  record_uid: str = "uid_test") -> dict:
    return {
        "processing_metadata": {
            "normalized_character_name": character_name,
            "record_uid": record_uid,
            "domain_metadata": {"raw_domain": raw_domain},
            "cleaned_profile_facts": facts,
            "quality_assessment": {"semantic_support_review_pending": False},
            # 版本号从生产代码导入，不在测试里抄一份字面量——抄了就会在升版时
            # 变成"测试自己造了一份过期合同却依然全绿"。
            "mapping_eligibility": {
                "schema_version": MAPPING_ELIGIBILITY_SCHEMA_VERSION,
                "status": "eligible",
                "reasons": [],
            },
        },
        "annotation_score": None,
    }


# ---------- 基础行为 ----------

def test_domain_does_not_override_content_based_classification():
    record = _fake_record("社会关系", ["他的行为特点是温柔、开朗、幽默"])
    candidates = map_record_facts(record)
    assert candidates[0].constraint_type_candidate == "identity_fact"
    assert candidates[0].subtype_candidate == IdentitySubtype.PERSONALITY.value


def test_legitimate_relationship_still_auto_mapped():
    c = _classify_segment("p1", "测试角色", "uid1", "社会关系", "妈妈是合成子")[0]
    assert c.constraint_type_candidate == "relationship"
    assert c.relation == RelationType.PARENT.value
    assert c.subject == "合成子"
    assert c.mapping_status == "auto_mapped"


def test_possessive_marker_confirms_ambiguous_keyword():
    c = _classify_segment("p1", "测试角色", "uid1", "社会关系", "我的老板是张总")[0]
    assert c.constraint_type_candidate == "relationship"
    assert c.subject == "张总"


# ---------- v4.2：五种误判形状的合成化回归示例 ----------

def test_self_identity_child_word_not_auto_mapped_as_relationship():
    c = _classify_segment("p1", "测试", "uid1", "身份背景", "你是一个合成型陪伴体,外表可爱乖巧")[0]
    assert c.mapping_status != "auto_mapped"


def test_alias_list_keyword_not_treated_as_relationship():
    text = "合成卯,又被称呼为小卯、卯卯或阿卯,是合成城的一名合成职业者"
    matched = match_relation(text)
    assert matched is None or matched[3] == []
    c = _classify_segment("p1", "测试", "uid1", "身份背景", text)[0]
    assert c.mapping_status != "auto_mapped"


def test_keyword_inside_title_brackets_not_treated_as_relationship():
    text = "是由合成巳出演的合成剧目《合成作品名》中的主角"
    matched = match_relation(text)
    assert matched is None or matched[3] == []
    c = _classify_segment("p1", "测试", "uid1", "身份背景", text)[0]
    assert c.mapping_status != "auto_mapped"


def test_alias_list_spouse_keyword_not_auto_mapped():
    text = "合成申也被称为小申、申老师、老婆或丫头"
    c = _classify_segment("p1", "测试", "uid1", "身份背景", text)[0]
    assert c.mapping_status != "auto_mapped"


def test_unrelated_clause_not_pulled_in_as_subject():
    text = "她曾经的梦想是学习临床医学并前往北京,但她的父母将她的志愿更改为护理学"
    c = _classify_segment("p1", "测试", "uid1", "社会关系", text)[0]
    assert c.subject != "学习临床医学并前往北京"
    assert c.mapping_status != "auto_mapped"


# ---------- v4.3：并列实体拆分 ----------

def test_multi_entity_relation_is_split_not_truncated():
    """"父母是合成戌国主和合成戌王后"之前只保留最后一个实体、静默丢掉第一个。
    现在应该拆成两条候选，两个实体都在，谁都不丢。"""
    candidates = _classify_segment("p1", "测试", "uid1", "身份背景", "他的父母是合成戌国主和合成戌王后")
    subjects = {c.subject for c in candidates}
    assert subjects == {"合成戌国主", "合成戌王后"}
    assert all(c.relation == RelationType.PARENT.value for c in candidates)


def test_self_reference_still_filtered_when_splitting():
    """"你和合成午是闺蜜"里"你"是角色自指，不能被当成第二个实体拆出来——
    这里应该还是只剩"合成午"一个，不是["你","合成午"]两个。

    角色名用合成占位符：本例被过滤的自指是代词"你"，角色名不出现在 segment 里，
    不参与断言。不要换回"看起来真实"的名字。"""
    candidates = _classify_segment(
        "p1", "SYNTHETIC_SELF_REF_PERSONA", "uid1", "身份背景", "你和合成午是闺蜜"
    )
    subjects = {c.subject for c in candidates}
    assert subjects == {"合成午"}


def test_character_own_name_filtered_as_self_reference():
    """"合成卯与合成辰是朋友"——如果角色本人就叫合成卯，这个名字出现在
    "与"前面时应该按自指处理，不是当成第二个朋友。"""
    candidates = _classify_segment("p1", "合成卯", "uid1", "身份背景", "合成卯与合成辰是朋友")
    subjects = {c.subject for c in candidates}
    assert subjects == {"合成辰"}


# ---------- v4.3：former标记位置绑定 ----------

def test_unrelated_former_marker_does_not_change_relation_status():
    """"他曾经在合成城工作,妻子是合成酉"——"曾经"修饰的是"在北京工作"，跟"妻子"
    这段关系没关系，不该被判成former。"""
    c = _classify_segment("p1", "测试", "uid1", "社会关系", "他曾经在合成城工作,妻子是合成酉")[0]
    assert c.status == "current"


def test_former_marker_immediately_before_keyword_still_detected():
    c = _classify_segment("p1", "测试", "uid1", "社会关系", "已故的父亲是老王")[0]
    assert c.status == "former"


# ---------- candidate ID 顺序无关性（含单值字段） ----------

def test_candidate_id_and_representative_fields_independent_of_input_order():
    record_a = _fake_record("身份背景", ["性格温柔善良"], character_name="重复角色", record_uid="uid_b")
    record_b = _fake_record("身份背景", ["性格温柔善良"], character_name="重复角色", record_uid="uid_a")
    record_a["annotation_score"] = 3
    record_b["annotation_score"] = 1

    grouped_order_1 = map_dataset([record_a, record_b])
    grouped_order_2 = map_dataset([record_b, record_a])

    c1 = list(grouped_order_1.values())[0][0]
    c2 = list(grouped_order_2.values())[0][0]
    assert c1.mapping_candidate_id == c2.mapping_candidate_id
    assert c1.source_record_uid == c2.source_record_uid == "uid_a"  # 字典序更小的那个
    assert c1.source_annotation_score == c2.source_annotation_score == 1  # 更严重的分数


# ---------- persona冲突隔离 ----------

def test_resolution_pending_is_mr0_mapping_risk():
    record = _fake_record("身份背景", ["性格温柔"], character_name="冲突角色")
    grouped = map_dataset([record])
    pid = list(grouped.keys())[0]
    for c in grouped[pid]:
        c.persona_resolution_pending = True
    apply_mapping_risk(grouped)
    assert all(c.mapping_risk_tier == "MR0" for c in grouped[pid])


def test_score_1_does_not_drive_mapping_risk_tier():
    """A3-MC（#24）：annotation_score 是 benchmark 标签，属 A5 链。
    旧口径把 score=1 当成最高优先级 P0，会把 benchmark 严重性混进
    "这条人设事实该不该进 P" 的判断里。"""
    record = _fake_record("身份背景", ["性格温柔"])
    record["annotation_score"] = 1
    grouped = map_dataset([record])
    apply_mapping_risk(grouped)
    pid = list(grouped.keys())[0]
    c = grouped[pid][0]
    assert c.mapping_risk_tier != "MR0"
    assert c.mapping_risk_flags == []


# ---------- v4.4：连接字符可能是名字一部分，不能无脑当分隔符 ----------

def test_connector_character_inside_person_name_is_not_split():
    """"和珅"的"和"是姓名一部分，不是连词——之前的并列实体拆分逻辑会把它
    切成""和"珅"，错误只保留"珅"还给auto_mapped置信度。"""
    candidates = _classify_segment("p1", "测试", "uid1", "社会关系", "他的朋友是和珅")
    assert all(c.subject != "珅" for c in candidates)
    assert all(c.mapping_status != "auto_mapped" for c in candidates)


def test_ji_character_inside_person_name_is_not_split():
    """"及川彻"的"及"是姓名一部分，同样不该被当连词拆开。"""
    candidates = _classify_segment("p1", "测试", "uid1", "社会关系", "他的队友是及川彻")
    assert all(c.subject != "川彻" for c in candidates)
    assert all(c.mapping_status != "auto_mapped" for c in candidates)


def test_two_real_entities_joined_by_connector_are_kept_but_not_auto_mapped():
    """"父母是合成戌国主和合成戌王后"——两侧都是真实实体，两个都要保留（不能只留
    最后一个），但也不能直接给auto_mapped置信度，因为没办法确定这一定是
    "两个实体"而不是巧合。"""
    candidates = _classify_segment("p1", "测试", "uid1", "身份背景", "他的父母是合成戌国主和合成戌王后")
    subjects = {c.subject for c in candidates}
    assert subjects == {"合成戌国主", "合成戌王后"}
    assert all(c.mapping_status != "auto_mapped" for c in candidates)


# ---------- v4.5：顿号拆分后，某一段内部仍藏着未处理的连接词 ----------

def test_mixed_dunhao_and_he_separator_not_auto_mapped():
    """"张三、李四和王五"——顿号先拆成["张三","李四和王五"]，但第二段自己
    还藏着一个没处理的"和"，之前会被直接当成一个人名"李四和王五"给
    auto_mapped置信度。混合分隔符的结果整体都不该自动通过。"""
    candidates = _classify_segment("p1", "测试", "uid1", "社会关系", "他的朋友是张三、李四和王五")
    assert all(c.mapping_status != "auto_mapped" for c in candidates)


def test_mixed_dunhao_and_yu_separator_not_auto_mapped():
    candidates = _classify_segment("p1", "测试", "uid1", "社会关系", "他的朋友是张三、李四与王五")
    assert all(c.mapping_status != "auto_mapped" for c in candidates)


# ---------- candidate_id 不能因为字段里恰好含分隔符字符而碰撞 ----------

def test_candidate_id_does_not_collide_on_separator_character_inside_fields():
    """(subject="张|三", value="李四") 和 (subject="张", value="三|李四")
    这两个不同的逻辑候选，如果ID生成用"|".join()拼字符串，会得到完全相同的
    结果。改用canonical JSON后不应该再发生。

    key按dedup_key()的真实结构构造（8个字段，topic槽位在subject和value之间）——
    之前这里只写了7个字段，虽然照样能证明分隔符不碰撞，但一旦有人照着这个
    测试理解key的形状就会错位。"""
    from evaluation.characterbench.mapping.layer1_mapper import _stable_candidate_id
    # persona_id, constraint_type, subtype, relation, status, subject, topic, value
    key1 = ("p1", "relationship", None, "friend", "current", "张|三", "", "李四")
    key2 = ("p1", "relationship", None, "friend", "current", "张", "", "三|李四")
    assert len(key1) == len(MappingCandidate(
        persona_id="p1", character_name="x", source_record_uid="u", source_domain="d",
        raw_fact_text="t", constraint_type_candidate="relationship",
        mapping_method="m", mapping_confidence=0.5, mapping_status="needs_review",
        mapping_reason="r",
    ).dedup_key()), "测试key的字段数必须跟dedup_key()保持一致"
    assert _stable_candidate_id(key1) != _stable_candidate_id(key2)


# ---------- 去重后完整来源分布不应该丢失 ----------

def test_dedup_preserves_full_source_domain_and_score_distribution():
    record_a = _fake_record("身份背景", ["性格温柔善良"], character_name="重复角色", record_uid="uid_a")
    record_b = _fake_record("观点", ["性格温柔善良"], character_name="重复角色", record_uid="uid_b")
    record_a["annotation_score"] = 3
    record_b["annotation_score"] = 1

    grouped = map_dataset([record_a, record_b])
    c = list(grouped.values())[0][0]
    assert c.source_domains == ["观点", "身份背景"]
    assert c.source_annotation_scores == [1, 3]
    assert c.source_annotation_score == 1  # 单值代表字段仍然保留，取更严重的


# ---------- value_boundary的topic必须参与去重键，不能只看preferred_position ----------

def test_value_boundary_topic_participates_in_candidate_id():
    """"自由观/自由很重要"和"个人权利/自由很重要"——topic不同，
    preferred_position恰好相同，这是两个不同的价值边界候选，
    不该共用同一个candidate_id。"""
    from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate

    common = dict(mapping_candidate_id="", persona_id="p1", character_name="测试", source_record_uid="uid1",
                  source_domain="观点", raw_fact_text="...", constraint_type_candidate="value_boundary",
                  mapping_method="content_keyword_match", mapping_confidence=0.45, mapping_status="needs_review",
                  mapping_reason="...", preferred_position="自由很重要")
    c1 = MappingCandidate(**common, topic="自由观")
    c2 = MappingCandidate(**common, topic="个人权利")
    assert c1.dedup_key() != c2.dedup_key()


# ---------- 拆分后非首段以代词开头，代词可能指代前一分句的其他实体 ----------

def test_pronoun_in_nonfirst_segment_requires_review():
    """"他有一个妹妹合成己,她的丈夫是合成庚"——"她"指代的是前一分句的
    "合成己"，不是persona"合成戊"本人。第二段单独看关键词和实体抽取都
    没问题(丈夫->spouse, 合成庚)，但不能因此就auto_mapped成
    "合成戊的配偶是合成庚"这种错误结论。"""
    record = _fake_record("社会关系", ["他有一个妹妹合成己,她的丈夫是合成庚"], character_name="合成戊")
    candidates = map_record_facts(record)
    target = next(c for c in candidates if c.subject == "合成庚")
    assert target.mapping_status == "needs_review"
    assert target.mapping_confidence < 0.8
    assert target.context_dependent is True
    assert target.segment_index == 1
    assert target.source_fact_text == "他有一个妹妹合成己,她的丈夫是合成庚"


def test_standalone_pronoun_relation_can_still_auto_map():
    """不能把所有"他的/她的"关系一刀切降级——"她的母亲是合成壬"本身就是
    独立的一条fact，没有经过拆分（segment_index=0），"她"在这种没有前一
    分句可指代的情况下，最合理的理解就是persona本人，应该正常auto_mapped。"""
    record = _fake_record("社会关系", ["她的母亲是合成壬"], character_name="合成辛")
    candidates = map_record_facts(record)
    target = next(c for c in candidates if c.subject == "合成壬")
    assert target.mapping_status == "auto_mapped"
    assert target.context_dependent is False


# ---------- 连接词+代词：裸代词检测捕捉不到的变体 ----------

@pytest.mark.parametrize("connector", ["且", "并且", "而", "然后"])
def test_connector_plus_pronoun_in_nonfirst_segment_requires_review(connector):
    """"且她的丈夫是合成庚"这类，代词前面挂了个连接词，之前的裸代词检测
    （只看segment是不是直接以"他/她"开头）捕捉不到，会被错误auto_mapped。"""
    record = _fake_record(
        "社会关系", [f"他有一个妹妹合成己,{connector}她的丈夫是合成庚"], character_name="合成戊",
    )
    candidates = map_record_facts(record)
    target = next(c for c in candidates if c.subject == "合成庚")
    assert target.mapping_status != "auto_mapped"
    assert target.context_dependent is True


# ---------- 去重时必须保守聚合上下文风险，不能被"哪个来源UID更小"决定 ----------

def test_dedup_conservatively_merges_context_risk_regardless_of_representative_choice():
    """同一逻辑候选，一个来源是干净的独立陈述(auto_mapped)，另一个来源是
    跨分句代词指代(context_dependent, needs_review)——不管哪个来源的
    record_uid字典序更小、被选成"代表候选"，合并后的结论都必须是更谨慎
    的那个，不能因为代表候选恰好是干净的那条就把风险悄悄盖住。"""
    clean_record = _fake_record(
        "社会关系", ["她的丈夫是合成庚"], character_name="重复角色", record_uid="uid_a_clean",
    )
    risky_record = _fake_record(
        "社会关系", ["他有一个妹妹合成己,她的丈夫是合成庚"], character_name="重复角色", record_uid="uid_z_risky",
    )
    grouped = map_dataset([clean_record, risky_record])
    pid = list(grouped.keys())[0]
    target = next(c for c in grouped[pid] if c.subject == "合成庚")
    assert target.mapping_status == "needs_review"
    assert target.context_dependent is True
    assert target.mapping_confidence < 0.8


# ---------- v4.11：省略主语的风险传播 + 单关系词句子的拆分门控 ----------

def test_ellipsis_after_context_dependent_segment_inherits_risk():
    """原风险形状的合成化回归案例："她的大哥是合成丙,父亲是合成丁"——第二段"父亲是
    合成丁"没有代词，是省略主语承接前一段，但前一段"她的大哥是合成丙"
    已经被判定为代词风险(指代合成乙，不是persona合成甲)。"父亲是合成丁"
    很可能承接的还是合成乙，不是合成甲，不能因为自己没有代词就漏网。"""
    record = _fake_record(
        "社会关系",
        ["在他的生活中,最为重要的人是他的妻子合成乙,也是他的挚爱,她的大哥是合成丙,父亲是合成丁"],
        character_name="合成甲",
    )
    candidates = map_record_facts(record)
    target = next(c for c in candidates if c.subject == "合成丁")
    assert target.mapping_status == "needs_review"
    assert target.context_dependent is True


def test_risk_propagation_does_not_affect_clean_family_list():
    """确认风险传播不会误伤"妈妈是A,爸爸是B,妹妹是C"这类一直干净的家庭
    关系罗列——risk_active从来没被触发过，裸关系称谓句本身不应该无中生有
    地被判定为风险。"""
    record = _fake_record(
        "身份背景",
        ["合成癸的身份背景是我的妈妈是合成子,爸爸是合成丑,妹妹是小baby"],
        character_name="合成癸",
    )
    candidates = map_record_facts(record)
    named = [c for c in candidates if c.subject not in (None, "（待人工确认）")]
    assert len(named) == 3
    assert all(c.mapping_status == "auto_mapped" for c in named)
    assert all(c.context_dependent is False for c in named)


def test_single_relation_keyword_sentence_still_triggers_split_when_needed():
    """"他认识合成己,她的丈夫是合成庚"——"认识"不在关系词表，整句只有1个
    关系命中(丈夫)，之前的拆分门槛(至少2个分句命中)导致整句不拆，风险检测
    根本没机会运行。现在非首分句自己是"代词+能命中关系词"也应该触发拆分。"""
    record = _fake_record("社会关系", ["他认识合成己,她的丈夫是合成庚"], character_name="合成戊")
    candidates = map_record_facts(record)
    target = next(c for c in candidates if c.subject == "合成庚")
    assert target.mapping_status != "auto_mapped"


# ---------- v4.12：关系候选后紧跟命名续接分句，实体名可能只是昵称 ----------

def test_relation_followed_by_naming_continuation_is_not_auto_mapped():
    """原风险形状的合成化回归案例："妹妹是小baby,名叫合成寅"——"妹妹是小baby"单独抽出
    实体名"小baby"，但紧接着"名叫合成寅"表明真正的名字是"合成寅"。"小baby"更像
    昵称/描述，不该直接auto_mapped成正式的关系约束实体名。"""
    record = _fake_record(
        "身份背景",
        ["合成癸的身份背景是我的妈妈是合成子,爸爸是合成丑,妹妹是小baby,名叫合成寅"],
        character_name="合成癸",
    )
    candidates = map_record_facts(record)
    target = next(c for c in candidates if c.subject == "小baby")
    assert target.mapping_status == "needs_review"
    assert target.mapping_confidence < 0.8


def test_naming_continuation_does_not_affect_unrelated_identity_facts():
    """命名续接的降级只影响relationship类型（subject字段才有"名字对不对"
    这个概念），不应该误伤前一段恰好是identity_fact类型的候选。用"妈妈是X,
    爸爸是Y"凑够2个关系命中触发拆分，确保identity_fact那一段真的被单独
    分出来。注意identity_fact的content_keyword_match本身置信度就是0.75
    （低于auto_mapped的0.8门槛，这是另一条既有规则，不是本次改动的内容），
    所以这里不能断言mapping_status=="auto_mapped"——要验证的是命名续接
    没有"额外"把它降得更低、也没有被标记context_dependent，不是它的初始
    状态本来就低。"""
    record = _fake_record(
        "身份背景", ["妈妈是合成子,爸爸是合成丑,性格开朗热情,名叫强强"], character_name="测试角色",
    )
    candidates = map_record_facts(record)
    personality = next(c for c in candidates if c.constraint_type_candidate == "identity_fact")
    assert personality.raw_fact_text == "性格开朗热情"  # 确认确实被单独拆出来了，不是没拆分
    assert personality.mapping_confidence == 0.75  # 命名续接没有把它额外压到0.6
    assert personality.context_dependent is False


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
