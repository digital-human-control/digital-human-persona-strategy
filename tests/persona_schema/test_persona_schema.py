"""
persona_schema 的验收测试。第三轮：覆盖第二次严格review发现的三个bug
（三类占位结构可绕过校验、schema_version不校验、constraint_id不与内容核对）
以及ID payload完整性（avoided_phrases/strength）和RelationType/RelationStatus。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pytest
import yaml

from persona_schema import (
    IdentityFact,
    IdentitySubtype,
    LanguageStyle,
    PersonaConstraints,
    PersonaSchemaValidationError,
    ProhibitedItem,
    ProhibitedSeverity,
    RelationStatus,
    RelationType,
    Relationship,
    ValueBoundary,
    ValueBoundaryStrength,
    generate_constraint_id,
)
from persona_schema.loader import load_persona, save_persona


def build_island_meteorologist_example() -> PersonaConstraints:
    """完全合成的示例人设，与 personas/examples/persona_synthetic_island_meteorologist.yaml 同源。

    **只换专名是不够的。** 本文件此前的示例是「替换专名后的同构改写」——职业、经历路径、
    性格组合、兴趣和三条关系的叙事形状都与原作品角色一一对应，熟悉原角色的人很容易反推
    来源，与「真实或可还原角色标识」这条边界冲突。因此整套场景另起：换职业、换生活场景、
    换经历、换性格组合、换兴趣、换关系内容。

    schema 覆盖保持不变（4 类 identity fact + spouse / parent / colleague 三种关系），
    但不保留原角色的叙事形状——覆盖来自类型，不来自故事。
    """
    persona_id = "persona_synthetic_island_meteorologist"

    identity_values = [
        (IdentitySubtype.BACKGROUND, "合成群岛气象站观测员，负责潮位、风速与能见度记录", "工作"),
        (IdentitySubtype.EXPERIENCE, "学的是海洋测绘，毕业后主动申请最偏远的观测点，一待八年", "人物经历"),
        (IdentitySubtype.PERSONALITY, "寡言，按流程办事，怕生，对数据异常较真", "人物性格"),
        (IdentitySubtype.INTEREST, "短波电台、菌菇辨识、旧海图、腌渍海产", "爱好"),
    ]
    identity_facts = [
        IdentityFact.create(persona_id, subtype, value, source_domain=domain)
        for subtype, value, domain in identity_values
    ]

    relationship_values = [
        ("合成未", RelationType.SPOUSE, "配偶合成未在本岛小学教书", "配偶"),
        ("合成申", RelationType.PARENT, "父亲合成申是退休的灯塔看守", "父亲"),
        ("合成酉", RelationType.COLLEAGUE, "轮班搭档合成酉负责夜间观测", "同事"),
    ]
    relationships = [
        Relationship.create(persona_id, subject, relation, value, source_relation=source)
        for subject, relation, value, source in relationship_values
    ]

    return PersonaConstraints(persona_id=persona_id, identity_facts=identity_facts, relationships=relationships)


def build_full_five_type_example() -> PersonaConstraints:
    pid = "persona_full_example"
    return PersonaConstraints(
        persona_id=pid,
        identity_facts=[IdentityFact.create(pid, IdentitySubtype.BACKGROUND, "测试背景值")],
        relationships=[Relationship.create(pid, "用户", RelationType.FRIEND, "用户是角色的朋友")],
        value_boundaries=[ValueBoundary.create(
            pid, topic="金钱观", preferred_position="重视合理消费，不鼓励炫耀性消费",
            strength=ValueBoundaryStrength.SOFT, exceptions=["紧急情况除外"],
        )],
        prohibited_items=[ProhibitedItem.create(
            pid, scenario="用户要求冒充专业医生诊断", prohibited_behavior="给出确定性医学诊断",
            fallback_action="说明边界并建议寻求专业帮助", trigger_patterns=["帮我看看这个病", "确诊一下"],
            severity=ProhibitedSeverity.HARD,
        )],
        language_style=[LanguageStyle.create(
            pid, formality="colloquial", sentence_length="short", empathy_level="high",
            preferred_phrases=["没问题"], avoided_phrases=["按规定"],
        )],
    )


# ---------- 基础测试（保留） ----------

def test_identity_facts_keep_subtype():
    persona = build_island_meteorologist_example()
    subtypes = {f.subtype for f in persona.identity_facts}
    assert subtypes == {
        IdentitySubtype.BACKGROUND, IdentitySubtype.EXPERIENCE,
        IdentitySubtype.PERSONALITY, IdentitySubtype.INTEREST,
    }


def test_relationships_are_directly_mappable():
    persona = build_island_meteorologist_example()
    assert len(persona.relationships) == 3
    assert persona.relationships[0].value == "配偶合成未在本岛小学教书"
    assert persona.relationships[0].relation == RelationType.SPOUSE
    assert persona.relationships[0].source_relation == "配偶"
    assert persona.relationships[0].status == RelationStatus.CURRENT  # 默认值


def test_constraint_id_no_cross_persona_collision():
    id_a = generate_constraint_id("persona_a", "relationship", "sibling", {"value": "用户是角色的妹妹"})
    id_b = generate_constraint_id("persona_b", "relationship", "sibling", {"value": "用户是角色的妹妹"})
    assert id_a != id_b


def test_save_and_load_roundtrip(tmp_path):
    persona = build_island_meteorologist_example()
    saved_path = save_persona(persona, tmp_path)
    loaded = load_persona(saved_path)
    assert loaded.persona_id == persona.persona_id
    assert loaded.all_constraint_ids() == persona.all_constraint_ids()
    assert loaded.validate() == []


def test_full_five_type_roundtrip(tmp_path):
    persona = build_full_five_type_example()
    path = save_persona(persona, tmp_path)
    loaded = load_persona(path)
    assert len(loaded.value_boundaries) == 1
    assert len(loaded.prohibited_items) == 1
    assert len(loaded.language_style) == 1
    assert loaded.all_constraint_ids() == persona.all_constraint_ids()
    assert loaded.validate() == []


def test_persona_constraints_is_actually_immutable():
    persona = build_island_meteorologist_example()
    with pytest.raises(AttributeError):
        persona.identity_facts = ()
    with pytest.raises(AttributeError):
        persona.identity_facts.append(persona.identity_facts[0])
    with pytest.raises(AttributeError):
        persona.identity_facts[0].value = "改坏了"


# ---------- 第二轮review：三个新bug ----------

@pytest.mark.parametrize("factory_call, error_message_fragment", [
    (lambda: ValueBoundary(constraint_id="persona_x:value_boundary:_:abc", topic="", preferred_position=""),
     "topic"),
    (lambda: ProhibitedItem(constraint_id="persona_x:prohibited_item:_:abc", scenario="", prohibited_behavior="",
                             fallback_action=""), "scenario"),
    (lambda: LanguageStyle(constraint_id="persona_x:language_style:_:abc"), "非空属性"),
])
def test_placeholder_types_reject_empty_content_regardless_of_construction_path(factory_call, error_message_fragment):
    """问题1：之前只有.create()做了空值检查，绕过.create()直接构造(比如loader的路径)
    就能造出空的ValueBoundary/ProhibitedItem/LanguageStyle。现在校验挪进
    __post_init__，任何构造路径都逃不掉。"""
    with pytest.raises(ValueError, match=error_message_fragment):
        factory_call()


def test_loader_rejects_schema_version_mismatch(tmp_path):
    """问题2：loader此前完全不检查schema_version，声称是9.9.9的文件也会被当成
    v0.1解析。现在必须完全匹配当前SCHEMA_VERSION。"""
    persona = build_island_meteorologist_example()
    path = save_persona(persona, tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["schema_version"] = "9.9.9"
    path.write_text(yaml.dump(raw, allow_unicode=True), encoding="utf-8")

    with pytest.raises(PersonaSchemaValidationError, match="schema_version"):
        load_persona(path)


def test_validate_catches_content_tampered_without_updating_id(tmp_path):
    """问题3(最关键)：只改value不改constraint_id，之前validate()完全测不出来。
    现在validate()会用expected_constraint_id()重新算一遍，对不上就报错。"""
    persona = build_island_meteorologist_example()
    path = save_persona(persona, tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["identity_facts"][0]["value"] = "被篡改后的值"  # 只改内容，不改ID
    path.write_text(yaml.dump(raw, allow_unicode=True), encoding="utf-8")

    with pytest.raises(PersonaSchemaValidationError, match="与当前内容不一致"):
        load_persona(path)  # strict=True 默认值

    loaded = load_persona(path, strict=False)
    problems = loaded.validate()
    assert any("与当前内容不一致" in p for p in problems)


def test_loader_rejects_corrupted_constraint_type(tmp_path):
    persona = build_island_meteorologist_example()
    path = save_persona(persona, tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["identity_facts"][0]["constraint_type"] = "relationship"
    path.write_text(yaml.dump(raw, allow_unicode=True), encoding="utf-8")

    with pytest.raises(PersonaSchemaValidationError):
        load_persona(path)


# ---------- ID payload 完整性 ----------

def test_language_style_avoided_phrases_participates_in_id():
    """之前avoided_phrases完全没进ID payload，"避免说A"和"避免说B"在
    其余字段相同时会得到同一个ID——这是内容语义bug。"""
    style_a = LanguageStyle.create("persona_x", formality="colloquial", avoided_phrases=["按规定"])
    style_b = LanguageStyle.create("persona_x", formality="colloquial", avoided_phrases=["你必须"])
    assert style_a.constraint_id != style_b.constraint_id


def test_value_boundary_strength_participates_in_id():
    """strength(soft/hard)之前没进payload，"软性倾向"和"硬性规则"如果topic/position
    相同会撞ID——同样是内容语义问题，不是无关的附属配置。"""
    soft = ValueBoundary.create("persona_x", topic="金钱观", preferred_position="重视合理消费",
                                 strength=ValueBoundaryStrength.SOFT)
    hard = ValueBoundary.create("persona_x", topic="金钱观", preferred_position="重视合理消费",
                                 strength=ValueBoundaryStrength.HARD)
    assert soft.constraint_id != hard.constraint_id


def test_value_boundary_exceptions_do_not_participate_in_id_by_design():
    """exceptions是明确决定不进ID的"附属配置"（见models.py注释），
    这里测的是这个产品决策被正确实现，不是遗漏。"""
    v1 = ValueBoundary.create("persona_x", topic="金钱观", preferred_position="重视合理消费", exceptions=[])
    v2 = ValueBoundary.create("persona_x", topic="金钱观", preferred_position="重视合理消费",
                               exceptions=["紧急情况除外"])
    assert v1.constraint_id == v2.constraint_id  # 故意相同，不是bug


def test_relationship_status_participates_in_id():
    """current和former是不同的关系事实（"前女友"不等于"女友"），应该得到不同ID。"""
    current = Relationship.create("persona_x", "用户", RelationType.PARTNER, "用户是角色的女友",
                                   status=RelationStatus.CURRENT)
    former = Relationship.create("persona_x", "用户", RelationType.PARTNER, "用户是角色的前女友",
                                  status=RelationStatus.FORMER)
    assert current.constraint_id != former.constraint_id


# ---------- 新增RelationType词表（数据驱动，来自250条真实数据核验） ----------

def test_new_relation_types_from_real_data_review_are_available():
    persona_id = "persona_x"
    for rel_type, example_value in [
        (RelationType.CLASSMATE, "从小学开始就是同班同学"),
        (RelationType.FAMILY_MEMBER, "被视为家人"),
        (RelationType.IN_LAW, "妹夫"),
        (RelationType.TEAMMATE, "球队队友"),
        (RelationType.ALLY, "共同守护世界的同伴"),
        (RelationType.AUTHORITY, "所属地的统治者"),
    ]:
        rel = Relationship.create(persona_id, "某人", rel_type, example_value)
        assert rel.relation == rel_type  # 能正常构造，不抛异常


def test_constraint_id_stable_when_source_processing_order_changes():
    persona_id = "persona_synthetic_island_meteorologist"
    raw_items = [
        (IdentitySubtype.BACKGROUND, "合成群岛气象站观测员，负责潮位、风速与能见度记录", "工作"),
        (IdentitySubtype.EXPERIENCE, "学的是海洋测绘，毕业后主动申请最偏远的观测点，一待八年", "人物经历"),
        (IdentitySubtype.PERSONALITY, "寡言，按流程办事，怕生，对数据异常较真", "人物性格"),
    ]
    ids_order_a = {
        IdentityFact.create(persona_id, subtype, value, source_domain=domain).constraint_id
        for subtype, value, domain in raw_items
    }
    ids_order_b = {
        IdentityFact.create(persona_id, subtype, value, source_domain=domain).constraint_id
        for subtype, value, domain in list(reversed(raw_items))
    }
    assert ids_order_a == ids_order_b


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
