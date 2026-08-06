"""
Layer1.5接口的测试。全部是纯代码校验，不涉及任何模型调用——
用docs/characterbench/layer1_5_design.md自己的例子做测试数据，顺便确认文档里的例子
本身能通过它自己描述的校验规则（上一轮文档里evidence_span写错过，
这次直接用代码验证，不再靠人眼检查markdown里的字符串是不是精确子串）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import pytest

from evaluation.characterbench.mapping.layer1_5_types import (
    EntityRef,
    Layer15Output,
    RelationProposal,
    relations_owned_by_persona,
    validate_llm_output,
)

_SOURCE_FACT_TEXT = "在他的生活中，最为重要的人是他的妻子合成乙，也是他的挚爱，她的大哥是合成丙，父亲是合成丁"


def _design_doc_example_output() -> Layer15Output:
    """跟docs/characterbench/layer1_5_design.md第5节的例子完全一致。"""
    return Layer15Output(
        entities=(
            EntityRef("E0", "合成甲", "persona"),
            EntityRef("E1", "合成乙", "other"),
            EntityRef("E2", "合成丙", "other"),
            EntityRef("E3", "合成丁", "other"),
        ),
        relations=(
            RelationProposal("E0", "spouse", "E1", "current", "他的妻子合成乙"),
            RelationProposal("E1", "sibling", "E2", "current", "她的大哥是合成丙"),
            RelationProposal("E1", "parent", "E3", "current", "父亲是合成丁"),
        ),
    )


def test_design_doc_example_passes_its_own_validator():
    """设计文档自己的例子，必须能通过自己描述的校验规则——
    上一轮evidence_span写错(多了一个"是"字)导致校验会失败，这次直接
    用代码验证过，不是靠人眼再读一遍markdown。"""
    output = _design_doc_example_output()
    problems = validate_llm_output(_SOURCE_FACT_TEXT, output)
    assert problems == [], f"设计文档的例子应该能通过自己的校验，实际问题: {problems}"


def test_only_persona_owned_relations_are_kept():
    """"父亲是合成丁"的owner是合成乙(E1)，不是persona合成甲(E0)——
    这条relation不应该被当成合成甲自己的人设约束。"""
    output = _design_doc_example_output()
    owned = relations_owned_by_persona(output)
    assert len(owned) == 1
    assert owned[0].relation == "spouse"
    assert owned[0].target_entity_id == "E1"  # 只有"合成甲的妻子是合成乙"这条真正属于persona


def test_fabricated_evidence_span_is_rejected():
    output = Layer15Output(
        entities=(EntityRef("E0", "测试", "persona"), EntityRef("E1", "某人", "other")),
        relations=(RelationProposal("E0", "friend", "E1", "current", "这段文字原文里根本没有"),),
    )
    problems = validate_llm_output("原文只有这几个字，没有别的内容", output)
    assert any("找不到" in p for p in problems)


def test_relation_type_outside_enum_is_rejected():
    output = Layer15Output(
        entities=(EntityRef("E0", "测试", "persona"), EntityRef("E1", "某人", "other")),
        relations=(RelationProposal("E0", "神秘关系类型", "E1", "current", "他是某人"),),
    )
    problems = validate_llm_output("他是某人", output)
    assert any("不在" in p and "枚举内" in p for p in problems)


def test_missing_or_multiple_persona_entities_is_rejected():
    no_persona = Layer15Output(entities=(EntityRef("E0", "某人", "other"),), relations=())
    assert any("恰好有1个" in p for p in validate_llm_output("...", no_persona))

    two_personas = Layer15Output(
        entities=(EntityRef("E0", "甲", "persona"), EntityRef("E1", "乙", "persona")), relations=(),
    )
    assert any("恰好有1个" in p for p in validate_llm_output("...", two_personas))


def test_abstain_output_has_no_problems_and_no_relations_kept():
    """模型选择弃权时，不算校验失败，但也不应该有任何relation被采信。"""
    output = Layer15Output(entities=(), relations=(), abstain_reason="信息不足，无法判断归属")
    assert validate_llm_output("...", output) == []
    assert relations_owned_by_persona(output) == ()


def test_task_id_is_deterministic_and_persona_scoped():
    from evaluation.characterbench.mapping.layer1_5_types import Layer15Input

    input_a = Layer15Input(persona_id="persona_x", persona_name="X", source_fact_text="同样的原文")
    input_b = Layer15Input(persona_id="persona_x", persona_name="X", source_fact_text="同样的原文")
    input_c = Layer15Input(persona_id="persona_y", persona_name="Y", source_fact_text="同样的原文")

    assert input_a.task_id() == input_b.task_id()  # 相同输入，相同task_id
    assert input_a.task_id() != input_c.task_id()  # 不同persona，不同task_id，不会撞


# ---------- v4.13：四个非阻塞接口修正 ----------

def test_entity_id_and_name_cannot_be_empty():
    with pytest.raises(ValueError):
        EntityRef(entity_id="", name="某人", role="other")
    with pytest.raises(ValueError):
        EntityRef(entity_id="E1", name="", role="other")


def test_duplicate_entity_id_is_rejected():
    output = Layer15Output(
        entities=(EntityRef("E0", "甲", "persona"), EntityRef("E0", "乙", "other")),  # 重复E0
        relations=(),
    )
    problems = validate_llm_output("...", output)
    assert any("重复" in p for p in problems)


def test_abstain_with_nonempty_relations_is_rejected():
    """弃权时不应该同时给出关系建议——这是矛盾状态。"""
    output = Layer15Output(
        entities=(EntityRef("E0", "测试", "persona"), EntityRef("E1", "某人", "other")),
        relations=(RelationProposal("E0", "friend", "E1", "current", "某人"),),
        abstain_reason="不确定",
    )
    problems = validate_llm_output("某人", output)
    assert any("矛盾" in p for p in problems)


def test_relations_owned_by_persona_ignores_relations_even_if_present_during_abstain():
    """即使relations字段（不知怎么）非空，只要abstain_reason非空，
    relations_owned_by_persona()也必须返回空——不依赖调用方先做校验。"""
    output = Layer15Output(
        entities=(EntityRef("E0", "测试", "persona"), EntityRef("E1", "某人", "other")),
        relations=(RelationProposal("E0", "friend", "E1", "current", "某人"),),
        abstain_reason="不确定",
    )
    assert relations_owned_by_persona(output) == ()


def test_allowed_relation_enums_stay_in_sync_with_persona_schema():
    """layer1_5_types.py故意不import persona_schema（保持这个纯数据模块独立），
    但取值必须手动保持同步——这个测试文件可以import两边来确认没有漂移，
    真的漂移了在这里能第一时间发现，不用等到真正接入模型时才发现枚举对不上。
    """
    from persona_schema import RelationStatus, RelationType

    from evaluation.characterbench.mapping.layer1_5_types import (
        ALLOWED_RELATION_STATUS,
        ALLOWED_RELATION_TYPES,
    )

    assert ALLOWED_RELATION_TYPES == {item.value for item in RelationType}
    assert ALLOWED_RELATION_STATUS == {item.value for item in RelationStatus}


# ---------- v4.14：两个非阻塞接口修正 ----------

def test_empty_evidence_span_is_rejected_not_vacuously_true():
    """Python里"" in "任何字符串"永远是True——之前没有单独检查evidence_span
    是不是空字符串，导致空evidence_span会被''in source_fact_text''这个检查
    悄悄放过。"""
    output = Layer15Output(
        entities=(EntityRef("E0", "测试", "persona"), EntityRef("E1", "某人", "other")),
        relations=(RelationProposal("E0", "friend", "E1", "current", ""),),
    )
    problems = validate_llm_output("这是原文", output)
    assert any("不能为空" in p for p in problems)


def test_empty_string_abstain_reason_is_illegal():
    """abstain_reason的三态契约：None=未弃权，非空字符串=明确弃权，
    空字符串=非法（"弃权但没给理由"不该是一个能构造出来的状态）。"""
    with pytest.raises(ValueError):
        Layer15Output(entities=(), relations=(), abstain_reason="")


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
