import dataclasses
import inspect
from dataclasses import FrozenInstanceError

import pytest

from evaluation.characterbench.calibration import build_calibration_set as build_module
from evaluation.characterbench.calibration import sampling as sampling_module
from evaluation.characterbench.calibration import schema as schema_module
from evaluation.characterbench.calibration import validation as validation_module
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
    RuleOutput,
    source_occurrence_to_dict,
)


def test_pending_annotation_is_exactly_all_null():
    annotation = HumanAnnotation.pending()
    assert annotation.decision is AnnotationDecision.PENDING
    assert annotation.to_dict() == {
        "decision": "pending",
        "matches_rule_output": None,
        "owner": None,
        "corrected_constraint": None,
        "evidence": None,
        "reviewer": None,
        "review_timestamp": None,
        "note": None,
    }


def test_rule_output_and_annotation_are_separate(make_candidate):
    candidate = make_candidate(
        constraint_type_candidate="relationship",
        subtype_candidate=None,
        relation="parent",
        status="current",
        subject="李红",
        value=None,
    )
    record = CalibrationRecord.pending_from_candidate(
        candidate,
        batch="batch1",
        sampling_reason="context_dependent 全覆盖",
    )
    assert record.rule_output.relation == "parent"
    assert record.annotation.corrected_constraint is None
    assert record.annotation.matches_rule_output is None


def test_record_to_dict_is_exactly_the_frozen_template(make_candidate):
    # 唯一一条把 to_dict() 整体逐字比对的断言。逐键 assert "x" in payload 的写法
    # 抓不到四类真实会发生的错误：annotation 的八个键被摊平到顶层（rule_output 与
    # 人工判断就此混在一起，PR3 再也分不出哪些是规则给的）、mapping_risk_flags
    # 整键消失、rule_output 少一个键、risk flags 恒空。相等比较四类一起抓。
    #
    # 夹具刻意给了两个 risk flag 而不是用默认的空列表：flags 为空时，
    # "tuple(candidate.mapping_risk_flags)" 与写死的 "()" 产出完全相同的 []，
    # 这一条就退化成永远看不出差别的断言。persona_id 与 character_name 也刻意
    # 不同——它们相等时，把这两个字段对调是不可观测的，而 persona_id 正是 PR3
    # 要哈希后发布的那个字段，写成角色名等于把角色名单公开出去。
    candidate = make_candidate(
        mapping_risk_tier="MR0",
        mapping_risk_flags=["context_dependent", "persona_resolution_pending"],
        context_dependent=True,
        persona_resolution_pending=True,
    )
    record = CalibrationRecord.pending_from_candidate(
        candidate, batch="batch1", sampling_reason="context_dependent 全覆盖"
    )
    assert record.to_dict() == {
        "mapping_candidate_id": "cand:persona_test_000001:0000000000000001",
        "batch": "batch1",
        "sampling_reason": "context_dependent 全覆盖",
        "persona_id": "persona_test_000001",
        "character_name": "测试角色",
        "mapping_risk_tier": "MR0",
        "mapping_risk_flags": ["context_dependent", "persona_resolution_pending"],
        "rule_output": {
            "constraint_type_candidate": "identity_fact",
            "subtype_candidate": "personality",
            "relation": None,
            "status": None,
            "subject": None,
            "value": "性格开朗",
            "topic": None,
            "preferred_position": None,
            "mapping_method": "content_keyword_match",
            "mapping_confidence": 0.6,
            "mapping_status": "needs_review",
            "occurrence_count": 1,
        },
        # occurrence 的十二键内容由 test_source_occurrence_payload_order_is_stable
        # 与 PR1 的 canonical_payload 契约测试负责；这里比的是"记录里的 occurrences
        # 就是候选带过来的那批"，所以基准取自候选而不是取自记录自己。
        "source_occurrences": [
            source_occurrence_to_dict(occurrence)
            for occurrence in candidate.source_occurrences
        ],
        "annotation": {
            "decision": "pending",
            "matches_rule_output": None,
            "owner": None,
            "corrected_constraint": None,
            "evidence": None,
            "reviewer": None,
            "review_timestamp": None,
            "note": None,
        },
    }


def test_pending_record_serializes_occurrence_id_plus_eleven_fields(make_candidate):
    record = CalibrationRecord.pending_from_candidate(
        make_candidate(),
        batch="batch2",
        sampling_reason="MR3 subtype_candidate two_per_group",
    )
    payload = record.to_dict()
    occurrence = payload["source_occurrences"][0]
    assert occurrence["occurrence_id"].startswith("occ:")
    assert len(occurrence) == 12
    assert "record_uid" in occurrence
    assert "mapping_status" in occurrence


def test_source_occurrence_payload_order_is_stable(make_candidate):
    occurrence = make_candidate().source_occurrences[0]
    payload = source_occurrence_to_dict(occurrence)
    assert list(payload) == ["occurrence_id", *occurrence.canonical_payload().keys()]


def test_pending_record_sorts_occurrences_by_pr1_sort_key(make_candidate):
    first = make_candidate(
        candidate_id="cand:x:1",
        source_record_uid="uid_b",
        segment_index=10,
    ).source_occurrences[0]
    second = make_candidate(
        candidate_id="cand:x:2",
        source_record_uid="uid_a",
        segment_index=2,
    ).source_occurrences[0]
    record = CalibrationRecord.pending_from_candidate(
        make_candidate(source_occurrences=[first, second]),
        batch="batch1",
        sampling_reason="测试",
    )
    assert list(record.source_occurrences) == [second, first]


@pytest.mark.parametrize("batch", ["", "Batch 1", "batch3"])
def test_record_rejects_unknown_batch(make_candidate, batch):
    with pytest.raises(ValueError, match="batch1 或 batch2"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(), batch=batch, sampling_reason="测试"
        )


def test_pending_record_requires_id_tier_and_occurrence(make_candidate):
    with pytest.raises(ValueError, match="mapping_candidate_id"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(candidate_id=""), batch="batch1", sampling_reason="测试"
        )
    with pytest.raises(ValueError, match="mapping_risk_tier"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(mapping_risk_tier=None), batch="batch1", sampling_reason="测试"
        )
    with pytest.raises(ValueError, match="source_occurrences"):
        CalibrationRecord.pending_from_candidate(
            make_candidate(source_occurrences=[]), batch="batch1", sampling_reason="测试"
        )


def _direct_record(record, **overrides):
    # 显式走 CalibrationRecord(...) 构造器，绕开 pending_from_candidate()。
    fields = {field.name: getattr(record, field.name) for field in dataclasses.fields(record)}
    fields.update(overrides)
    return CalibrationRecord(**fields)


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"batch": "batch3"}, "batch1 或 batch2"),
        ({"mapping_candidate_id": ""}, "mapping_candidate_id"),
        ({"mapping_risk_tier": ""}, "mapping_risk_tier"),
        ({"source_occurrences": ()}, "source_occurrences"),
    ],
)
def test_direct_construction_enforces_post_init_guards(make_candidate, overrides, fragment):
    # 上面那条走的是 pending_from_candidate()，而它对 id / tier / occurrences
    # 各有一份**自己的**前置检查，__post_init__ 里的同名守卫因此被完全遮住——
    # 三条整条删掉，全套仍然全绿。PR3 的反序列化器会直接构造 CalibrationRecord，
    # 那条路径上只剩 __post_init__ 这一道门，必须单独钉住。
    valid = CalibrationRecord.pending_from_candidate(
        make_candidate(), batch="batch1", sampling_reason="测试"
    )
    with pytest.raises(ValueError, match=fragment):
        _direct_record(valid, **overrides)


def _calibration_dataclasses():
    found = []
    for module in (schema_module, validation_module, sampling_module, build_module):
        for obj in vars(module).values():
            if not inspect.isclass(obj):
                continue
            if getattr(obj, "__module__", None) != module.__name__:
                continue
            if dataclasses.is_dataclass(obj):
                found.append(obj)
    return found


_CALIBRATION_DATACLASSES = _calibration_dataclasses()
_CALIBRATION_DATACLASS_IDS = [
    f"{cls.__module__.rsplit('.', 1)[-1]}.{cls.__name__}" for cls in _CALIBRATION_DATACLASSES
]


@pytest.mark.parametrize(
    "dataclass_type", _CALIBRATION_DATACLASSES, ids=_CALIBRATION_DATACLASS_IDS
)
def test_every_calibration_dataclass_is_frozen(dataclass_type):
    # 枚举出来逐个钉，而不是挑一个代表：原本只有 OwnerAnnotation 被钉住，
    # CalibrationRecord 与 HumanAnnotation 去掉 frozen=True 全套仍然全绿——那意味着
    # 一条已经校验通过的标注可以在事后被就地改写，而校验结果不会跟着重算。
    # 收的是"全部 dataclass"而不是"全部 frozen dataclass"：将来新加一个忘了加
    # frozen 的 dataclass 也会当场落进这条断言。
    assert dataclass_type.__dataclass_params__.frozen is True


def test_frozen_sweep_covers_every_known_dataclass():
    # 守的是上面那条 parametrize 自己：枚举写错时它会退化成 0 个用例并全绿。
    assert len(_CALIBRATION_DATACLASSES) >= 9


def test_schema_objects_are_frozen(make_candidate):
    # 行为侧的另一半：上面查的是 __dataclass_params__ 这个标志位，这里证明标志位
    # 真的换来了 setattr 拦截。三个实例分别覆盖最里层、中层和最外层。
    owner = OwnerAnnotation(role="persona", entity_name="测试角色")
    with pytest.raises(FrozenInstanceError):
        owner.role = "other"
    annotation = HumanAnnotation.pending()
    with pytest.raises(FrozenInstanceError):
        annotation.reviewer = "reviewer_a"
    record = CalibrationRecord.pending_from_candidate(
        make_candidate(), batch="batch1", sampling_reason="测试"
    )
    with pytest.raises(FrozenInstanceError):
        record.batch = "batch2"


@pytest.mark.parametrize("role", ["invalid", "unknown", "system", "npc", "", "Persona", "PERSONA"])
def test_owner_role_enum_is_exactly_persona_or_other(role):
    # 逐个列出"可能被顺手放进白名单"的取值，而不是只试一个明显非法的字符串：
    # role 白名单被悄悄扩成三档时，只试 "invalid" 的测试照样全绿。
    with pytest.raises(ValueError, match="persona 或 other"):
        OwnerAnnotation(role=role, entity_name="测试")


def test_owner_and_evidence_local_shape_validation():
    with pytest.raises(ValueError, match="entity_name"):
        OwnerAnnotation(role="persona", entity_name=" ")
    with pytest.raises(ValueError, match="occ:"):
        EvidenceAnnotation(occurrence_id="bad", evidence_span="证据")
    with pytest.raises(ValueError, match="64 位"):
        EvidenceAnnotation(occurrence_id="occ:abcd", evidence_span="证据")


@pytest.mark.parametrize(
    "digest",
    [
        "z" * 64,          # 全非十六进制字符
        "A" * 64,          # 大写十六进制：合同写明必须是小写
        "0123456789abcdef" * 3 + "0123456789abcdeg",  # 只有最后一位越界
    ],
)
def test_evidence_digest_must_be_lowercase_hex_not_just_64_chars(digest):
    # 只查长度的话，"occ:" 后面跟 64 个任意字符都会被当成合法 sha256。
    # occurrence_id 是 evidence 唯一的锚点，锚错了整条标注就挂在别处。
    with pytest.raises(ValueError, match="64 位"):
        EvidenceAnnotation(occurrence_id=f"occ:{digest}", evidence_span="证据")


def test_corrected_constraint_has_stable_field_order():
    corrected = CorrectedConstraint(
        "relationship", None, "sibling", "current", "虚构角色乙", None, None, None
    )
    assert list(corrected.to_dict()) == [
        "constraint_type", "subtype", "relation", "status", "subject",
        "value", "topic", "preferred_position",
    ]


def test_rule_output_copies_every_field_from_the_candidate(make_candidate):
    # 原来只比 mapping_status 与 occurrence_count 两个字段，十二个里剩下的十个
    # 随便写死一个值都不会被发现——mapping_method 恒为 "fallback_default"、
    # mapping_confidence 恒为 0.0 都能全绿，而这两个值正是 PR3 判断"规则当时有
    # 多确定"的依据。
    #
    # 夹具刻意给出一个语义上不可能同时成立的形状（relationship 却又带 value /
    # topic / preferred_position）：十二个字段必须两两取值不同，否则字段之间
    # 互相对调是不可观测的。from_candidate() 是纯搬运，不做语义校验，所以这个
    # 形状对它是合法输入。
    candidate = make_candidate(
        constraint_type_candidate="relationship",
        subtype_candidate="personality",
        relation="parent",
        status="current",
        subject="李红",
        value="值",
        topic="承诺",
        preferred_position="重视承诺",
        mapping_method="content_keyword_match",
        mapping_confidence=0.6,
        mapping_status="needs_review",
    )
    output = RuleOutput.from_candidate(candidate)
    fields = dataclasses.fields(RuleOutput)
    assert len(fields) == 12
    for field in fields:
        assert getattr(output, field.name) == getattr(candidate, field.name), field.name
    # 逐字段循环用的是同名属性对拷，两边同时改名它看不出来；这两个是被写死风险
    # 最高的字段，另外钉住绝对值。
    assert output.mapping_method == "content_keyword_match"
    assert output.mapping_confidence == 0.6


def test_record_persona_id_and_character_name_are_not_swapped(make_candidate):
    # 单独拎出来是因为后果不对称：persona_id 是 PR3 要哈希后公开发布的字段，
    # character_name 是必须留在私有产物里的角色名。两者对调之后记录结构完好、
    # 序列化正常，泄漏的是角色名单。
    candidate = make_candidate(persona_id="persona_alpha", character_name="测试角色")
    record = CalibrationRecord.pending_from_candidate(
        candidate, batch="batch1", sampling_reason="测试"
    )
    assert record.persona_id == "persona_alpha"
    assert record.character_name == "测试角色"
