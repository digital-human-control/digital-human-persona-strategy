"""candidate authority index（`#24` PR4 RED-4C）。

## 本档只做两件事

    build_candidate_authority_index(batch1, batch2)   唯一性 —— 重复即 FAIL
    require_authoritative_candidate(index, cid)       存在性 —— 未绑定即 FAIL

输入**只接受 4B-3 的解析结果**，不接受 raw bytes、文件路径、decision artifact 或
manifest——那样会重新侵入 4A / 4B 的职责。

## 索引值不扁平化

4B-3 特意返回 envelope 对，就是为了不丢 `selection_group ↔ calibration_record`。
若这里做成 `mapping_candidate_id -> CalibrationRecord`，`selection_group` 与 `batch_id`
又丢了，后面已冻结的 group/file consistency 检查还得重新找回来，甚至制造第二张平行表。

    mapping_candidate_id
            ↓
    AuthoritativeCandidateEntry(batch_id, selection_group, calibration_record)

## duplicate 必须在**建索引时**失败，不是查找时

错误实现容易写成 dict comprehension（last-wins）或 `if cid not in index`（first-wins），
两者都不行。而且**即使没有任何 decision 引用那个重复 candidate，也必须失败**——本档
建立的是 candidate authority，不是在回答"当前几个 decision 恰好能不能查到"。

## unknown ≠ pending

    pending   batch 里存在，但 completed snapshot 没覆盖它
    unknown   decision 引用了 batch 根本不存在的 candidate

两种完全不同的状态。unknown 必须 fail closed，不得跳过、不得当成 pending、
不得 `index.get(cid)` 返回 `None` 让下游处理。

## 三条不做（各有过严正向控制）

    group / file ownership 判定    属摄入语义层（design §6.5:789-800）
    annotation / 业务校验          属 4D，在 graft 之后
    validate_mapping_candidate_binding 接线   属 #68

最后一条尤其要克制：本档手里有 candidate ID，很容易顺手把绑定校验接进来，那会造成
「PR4 路径有 binding、其他 CalibrationRecord 路径没有」，反而让 #68 的职责变模糊。
本档只把 `mapping_candidate_id` 当作已从 authoritative batch wire 恢复出的 **opaque
lookup key**。
"""
from __future__ import annotations

import dataclasses

import pytest

from evaluation.characterbench.calibration.io.batch_reader import (
    PrivateBatchRead,
    ReadRecordEnvelope,
)
from evaluation.characterbench.calibration.io.candidate_authority import (
    AuthoritativeCandidateEntry,
    build_candidate_authority_index,
    require_authoritative_candidate,
)
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
    HumanAnnotation,
    RuleOutput,
)
from evaluation.characterbench.calibration.validation import validate_calibration_record
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence
from evaluation.characterbench.wire_decode import WireDecodeError

LEAK_CANARY = "LEAK_CANARY_9f2c"

#: 合成候选 ID。规模与形状均为手写常量，不来自任何真实产物。
CID_A = "cand:persona_auth_00aa01:0000000000000001"
CID_B = "cand:persona_auth_00aa02:0000000000000002"
CID_C = "cand:persona_auth_00aa03:0000000000000003"
CID_MISSING = "cand:persona_auth_00aa09:0000000000000009"


def occurrence(**overrides) -> SourceOccurrence:
    payload = {
        "record_uid": "uid_auth_a", "source_domain": "domain_a", "annotation_score": 3,
        "semantic_support_review_pending": False, "source_fact_text": "合成来源原文",
        "segment_index": 0, "raw_fact_text": "合成原始原文", "mapping_method": "rule",
        "mapping_confidence": 0.75, "mapping_status": "auto_mapped",
        "context_dependent": False,
    }
    payload.update(overrides)
    return SourceOccurrence(**payload)


def record(candidate_id: str, *, persona_id: str | None = None, **overrides):
    occ = overrides.pop("occurrences", (occurrence(),))
    payload = {
        "mapping_candidate_id": candidate_id,
        "batch": "batch1",
        "sampling_reason": "batch1_context_dependent",
        "persona_id": persona_id if persona_id is not None else candidate_id.split(":")[1],
        "character_name": "合成角色",
        "mapping_risk_tier": "MR0",
        "mapping_risk_flags": ("context_dependent",),
        "rule_output": RuleOutput(
            "identity_fact", None, None, None, "合成主语", "合成取值", None, None,
            "rule", 0.75, "auto_mapped", len(occ),
        ),
        "source_occurrences": tuple(occ),
        "annotation": HumanAnnotation.pending(),
    }
    payload.update(overrides)
    return CalibrationRecord(**payload)


def mismatched_binding_record(candidate_id: str, *, persona_id: str) -> CalibrationRecord:
    """先合法构造、再篡改绑定。

    B2-C 把 `validate_mapping_candidate_binding()` 接进了 `CalibrationRecord.__post_init__`，
    因此「ID 内嵌 persona ≠ 顶层 `persona_id`」的记录**不再能由正常构造路径得到**；原先直接传
    `persona_id=` 的写法现在会在构造期就被拒。本函数改用 `object.__setattr__` 作为**显式、
    受控的构造后篡改方式**——不声称它是唯一的绕过手段：`CalibrationRecord` 没有 `__slots__`，
    `record.__dict__[...] = ...` 就能得到同一形态，反序列化与低层对象构造同理。测试能证明的
    只是「正常构造路径已挡住」，不是「不存在任何绕过」。

    用 `object.__setattr__` 越过 frozen 写入，正是 B2-C 明确登记为「不在本档修」的那个残留面。
    在这里用它是合适的：本组测试要证的命题是**这一层自己不跑绑定校验**，而不是"这种记录构造
    得出来"。命题没变，只是构造路径必须换。
    """
    legal = record(candidate_id)
    object.__setattr__(legal, "persona_id", persona_id)
    return legal


def batch(batch_id: str, pairs) -> PrivateBatchRead:
    envelopes = tuple(
        ReadRecordEnvelope(selection_group=group, calibration_record=rec)
        for group, rec in pairs
    )
    return PrivateBatchRead(
        calibration_batch_version="a3_mc_batch_v0.1",
        batch_id=batch_id, record_count=len(envelopes), envelopes=envelopes,
    )


@pytest.fixture
def batches():
    one = batch("batch1", [("batch1_context_dependent", record(CID_A))])
    two = batch("batch2", [
        ("batch2_persona_resolution_pending", record(CID_B, batch="batch2")),
        ("batch2_mr1", record(CID_C, batch="batch2")),
    ])
    return one, two


# ---------------------------------------------------------------------------
# 正向
# ---------------------------------------------------------------------------

def test_index_covers_every_candidate_from_both_batches(batches):
    index = build_candidate_authority_index(*batches)
    assert set(index) == {CID_A, CID_B, CID_C}
    assert len(index) == 3


def test_entries_preserve_batch_id_and_selection_group(batches):
    """索引值不扁平化——4B-3 特意保住的关系不能在这里丢掉。"""
    index = build_candidate_authority_index(*batches)
    entry = require_authoritative_candidate(index, CID_C, where="probe")
    assert isinstance(entry, AuthoritativeCandidateEntry)
    assert entry.batch_id == "batch2"
    assert entry.selection_group == "batch2_mr1"
    assert entry.calibration_record.mapping_candidate_id == CID_C


def test_entry_shape_is_exactly_three_fields():
    assert {f.name for f in dataclasses.fields(AuthoritativeCandidateEntry)} == {
        "batch_id", "selection_group", "calibration_record",
    }


def test_the_index_is_read_only(batches):
    """索引建成后不得被就地改写——authority 一旦建立就是事实，不是可变缓存。"""
    index = build_candidate_authority_index(*batches)
    with pytest.raises(TypeError):
        index[CID_MISSING] = None


# ---------------------------------------------------------------------------
# duplicate：建索引时失败
# ---------------------------------------------------------------------------

def test_duplicate_within_the_same_file_and_group_is_red():
    one = batch("batch1", [
        ("batch1_context_dependent", record(CID_A)),
        ("batch1_context_dependent", record(CID_A)),
    ])
    with pytest.raises(WireDecodeError, match="重复"):
        build_candidate_authority_index(one, batch("batch2", []))


def test_duplicate_across_groups_in_the_same_file_is_red():
    two = batch("batch2", [
        ("batch2_mr1", record(CID_B, batch="batch2")),
        ("batch2_mr2", record(CID_B, batch="batch2")),
    ])
    with pytest.raises(WireDecodeError, match="重复"):
        build_candidate_authority_index(batch("batch1", []), two)


def test_duplicate_across_batch1_and_batch2_is_red():
    """跨文件重复——最容易被漏掉的一种。

    错误实现若对两个文件各建一份索引再合并/并存，可能保证每个文件内部唯一却允许跨
    batch 重复。authority 必须针对整个 calibration batch version 的候选全集唯一。
    """
    one = batch("batch1", [("batch1_context_dependent", record(CID_A))])
    two = batch("batch2", [("batch2_mr1", record(CID_A, batch="batch2"))])
    with pytest.raises(WireDecodeError, match="重复"):
        build_candidate_authority_index(one, two)


def test_duplicate_fails_even_when_no_decision_references_it():
    """**本档最重要的行为。**

    重复必须在建索引时立即失败，而不是等到某条 decision 恰好查到它。本档建立的是
    candidate authority，不是在回答"当前几个 decision 恰好能不能查到"。

    这条不涉及任何 decision——若实现把去重推迟到 lookup，它就绿了。
    """
    one = batch("batch1", [
        ("batch1_context_dependent", record(CID_A)),
        ("batch1_context_dependent", record(CID_A)),
    ])
    with pytest.raises(WireDecodeError):
        build_candidate_authority_index(one, batch("batch2", []))


def test_a_duplicate_is_not_resolved_by_last_wins_or_first_wins():
    """两条记录内容不同但 ID 相同——任何"选一条"的实现都是错的。

    dict comprehension 是 last-wins，`if cid not in index` 是 first-wins；
    两者都会静默产出一个**看起来正常**的索引。
    """
    one = batch("batch1", [
        ("batch1_context_dependent", record(CID_A, character_name="甲")),
        ("batch1_context_dependent", record(CID_A, character_name="乙")),
    ])
    with pytest.raises(WireDecodeError):
        build_candidate_authority_index(one, batch("batch2", []))


# ---------------------------------------------------------------------------
# unknown：查找时 fail closed
# ---------------------------------------------------------------------------

def test_an_unknown_candidate_fails_closed(batches):
    index = build_candidate_authority_index(*batches)
    with pytest.raises(WireDecodeError) as excinfo:
        require_authoritative_candidate(index, CID_MISSING, where="decisions[3]")
    message = str(excinfo.value)
    assert "decisions[3]" in message
    assert "mapping_candidate_id" in message


def test_lookup_never_returns_none(batches):
    """不得写成 `index.get(cid)` 让下游处理 `None`。

    返回 `None` 会把"decision 引用了不存在的候选"这个错误一路推到下游，而下游最可能
    的处理是"跳过"——那正是 unknown 与 pending 被混同的路径。
    """
    index = build_candidate_authority_index(*batches)
    with pytest.raises(WireDecodeError):
        require_authoritative_candidate(index, CID_MISSING, where="probe")
    assert require_authoritative_candidate(index, CID_A, where="probe") is not None


def test_unknown_is_not_silently_treated_as_pending(batches):
    """`unknown` 与 `pending` 是两种状态，本层不得把前者降级成后者。

        pending   batch 里存在，但 completed snapshot 没覆盖
        unknown   decision 引用了 batch 根本不存在的 candidate

    诊断措辞必须指向"未绑定到候选全集"，而不是任何暗示它只是尚未覆盖的说法。
    """
    index = build_candidate_authority_index(*batches)
    with pytest.raises(WireDecodeError) as excinfo:
        require_authoritative_candidate(index, CID_MISSING, where="probe")
    assert AnnotationDecision.PENDING.value not in str(excinfo.value)


# ---------------------------------------------------------------------------
# 三条职责边界的过严正向控制
# ---------------------------------------------------------------------------

def test_group_file_ownership_is_not_judged_here():
    """batch1 文件里出现 batch2 组名，仍应进入 authority index。

    group/file consistency 属摄入语义层（design §6.5:789-800）。4C 只保存 metadata。
    """
    one = batch("batch1", [("batch2_mr1", record(CID_A))])
    index = build_candidate_authority_index(one, batch("batch2", []))
    entry = require_authoritative_candidate(index, CID_A, where="probe")
    assert entry.batch_id == "batch1"
    assert entry.selection_group == "batch2_mr1"


def test_business_invalid_records_still_enter_the_authority_index():
    """`human_confirmed` 且人工字段全为 null —— 业务非法，但仍是批次里的一条候选。

    业务校验属 4D（graft 之后）。4C 顺手跑 validator，两档就无法各自证明自己。
    """
    invalid = record(CID_A, annotation=HumanAnnotation(
        AnnotationDecision.HUMAN_CONFIRMED, None, None, None, None, None, None, None,
    ))
    assert validate_calibration_record(invalid) != []      # 第三层确实会拒它

    index = build_candidate_authority_index(
        batch("batch1", [("batch1_context_dependent", invalid)]), batch("batch2", []),
    )
    assert require_authoritative_candidate(index, CID_A, where="probe") is not None


def test_candidate_binding_validation_is_not_wired_here():
    """**#68 的边界**：本档不得顺手接 `validate_mapping_candidate_binding`。

    一条 candidate ID 内嵌 persona 与记录顶层 `persona_id` 不一致的记录，在本层必须
    仍能建索引——`mapping_candidate_id` 在这里只是已从 authoritative batch wire 恢复
    出的 **opaque lookup key**。

    顺手接进来会造成「PR4 路径有 binding、其他 CalibrationRecord 路径没有」，
    反而让 #68 的职责变模糊。core/business validity 由 #68 统一修。

    **`#68` B2-C 后的更新（命题不变）**：统一修已经到位——绑定校验接在
    `CalibrationRecord.__post_init__`，因此不一致的记录不再构造得出来，被测形态改由
    `mismatched_binding_record()` 篡改产生。本层依然**不自己**校验绑定，这条断言因此仍然
    承重：它挡的是有人后来在这一层"顺手补一道"，制造第二个 authority。
    """
    mismatched = mismatched_binding_record(CID_A, persona_id="persona_auth_00aa02")
    assert mismatched.mapping_candidate_id.split(":")[1] != mismatched.persona_id

    index = build_candidate_authority_index(
        batch("batch1", [("batch1_context_dependent", mismatched)]), batch("batch2", []),
    )
    assert require_authoritative_candidate(index, CID_A, where="probe") is not None


# ---------------------------------------------------------------------------
# 输入面与诊断
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [b"{}", "path/to/batch1.json", {"records": []}, None])
def test_only_parsed_batches_are_accepted(bad, batches):
    """不接受 raw bytes / 路径 / 裸 dict —— 那会重新侵入 4A / 4B 的职责。"""
    with pytest.raises((WireDecodeError, TypeError)):
        build_candidate_authority_index(bad, batches[1])


def test_duplicate_diagnostics_give_structural_positions_not_identifiers():
    one = batch("batch1", [
        ("batch1_context_dependent", record(CID_A)),
        ("batch1_context_dependent", record(CID_A)),
    ])
    with pytest.raises(WireDecodeError) as excinfo:
        build_candidate_authority_index(one, batch("batch2", []))
    message = str(excinfo.value)
    assert CID_A not in message
    assert "persona_auth_00aa01" not in message
    assert "合成角色" not in message
    # 结构位置是允许的，也是定位所必需的。
    assert "batch1" in message and "records[1]" in message


def test_lookup_diagnostics_never_echo_the_candidate_id(batches):
    index = build_candidate_authority_index(*batches)
    with pytest.raises(WireDecodeError) as excinfo:
        require_authoritative_candidate(index, CID_MISSING, where="decisions[0]")
    assert CID_MISSING not in str(excinfo.value)
    assert CID_MISSING not in repr(excinfo.value)


def test_diagnostics_never_echo_a_canary_bearing_candidate_id(batches):
    index = build_candidate_authority_index(*batches)
    with pytest.raises(WireDecodeError) as excinfo:
        require_authoritative_candidate(index, LEAK_CANARY, where="decisions[0]")
    assert LEAK_CANARY not in str(excinfo.value)
