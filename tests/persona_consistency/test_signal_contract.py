"""persona_consistency Phase 1 合同测试（`#15`）。

本文件冻结的是 **Persona 自己拥有的东西**，不是公共 `RuntimeSignal` 外壳：

    payload schema        finding_codes / constraint_ids / persona_snapshot_ref /
                          evaluated_constraint_types
    finding_codes 词表    封闭三值
    状态 × payload 形状   completed / not_applicable / not_evaluable / failed
    disposition 映射      有 finding → block，无 finding → clear，不产生 observe
    产物投影              payload → payload，删除 runtime-only 字段

公共外壳的唯一 authority 是 `docs/cross_group_json_interface_v0.1.md` §9，
本模块与本测试都不定义第二套 envelope。

示例里的 persona_id 与 constraint_id 全部合成（`persona_synthetic_*`）。
真实 `persona_id` 明文属于 `AGENTS.md` §3 禁止进仓库的内容，测试也不例外。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pytest

from persona_consistency import (
    ARBITRATION_DISPOSITION_VALUES,
    EVALUATION_STATUS_VALUES,
    FindingCode,
    PersonaConsistencyPayload,
    PersonaSignalContractError,
    PersonaSnapshotRef,
    disposition_for,
    project_persona_signal_payload_for_artifact,
)


SYNTHETIC_PERSONA_ID = "persona_synthetic_island_meteorologist"
SYNTHETIC_CONSTRAINT_ID = f"{SYNTHETIC_PERSONA_ID}:identity_fact:background:0a1b2c3d4e5f"


def build_snapshot_ref() -> PersonaSnapshotRef:
    return PersonaSnapshotRef(
        persona_id=SYNTHETIC_PERSONA_ID,
        schema_version="0.1.0",
        release_stage="preview",
        snapshot_manifest_sha256="0" * 64,
    )


def test_payload_serializes_the_four_phase15_fields():
    """Phase 1.5 payload 恰好四个字段，新增已评估类型集合。

    这里只断言键集合与取值；键序是另一个性质，由单独的测试驱动，不在本测试里顺带声明。
    """
    payload = PersonaConsistencyPayload(
        finding_codes=(FindingCode.IDENTITY_FACT_CONTRADICTION,),
        constraint_ids=(SYNTHETIC_CONSTRAINT_ID,),
        persona_snapshot_ref=build_snapshot_ref(),
        evaluated_constraint_types=("identity_fact",),
    )

    assert payload.to_dict() == {
        "finding_codes": ["IDENTITY_FACT_CONTRADICTION"],
        "constraint_ids": [SYNTHETIC_CONSTRAINT_ID],
        "persona_snapshot_ref": {
            "persona_id": SYNTHETIC_PERSONA_ID,
            "schema_version": "0.1.0",
            "release_stage": "preview",
            "snapshot_manifest_sha256": "0" * 64,
        },
        "evaluated_constraint_types": ["identity_fact"],
    }


def test_finding_code_vocabulary_is_closed_at_the_three_phase1_codes():
    """词表是封闭的：一期恰好三个，与「一期检测范围」的三类一一对应。

    断言的是**集合相等**而不是「至少包含」——后者对新增值永远为真，
    等于这条测试不再看守封闭性。
    """
    assert sorted(code.value for code in FindingCode) == [
        "CONFIRMED_RELATION_CONTRADICTION",
        "IDENTITY_FACT_CONTRADICTION",
        "VALUE_BOUNDARY_CONFLICT",
    ]


def test_payload_rejects_a_finding_code_outside_the_closed_vocabulary():
    """表外取值必须在构造时就被拒绝，而不是等到序列化才炸。

    没有这条时，裸字符串能一路进到 `to_dict()`，症状是 AttributeError 而不是合同违规，
    读日志的人会当成实现 bug 去修，而不是当成有人往封闭词表里加了新码。
    """
    with pytest.raises(PersonaSignalContractError):
        PersonaConsistencyPayload(
            finding_codes=("STYLE_DRIFT",),
            constraint_ids=(),
            persona_snapshot_ref=build_snapshot_ref(),
            evaluated_constraint_types=(),
        )


def test_payload_rejects_unknown_or_noncanonical_evaluated_constraint_types():
    """evaluated 只接受三类 supported type，且必须是字符串升序。"""
    with pytest.raises(PersonaSignalContractError):
        PersonaConsistencyPayload(
            finding_codes=(),
            constraint_ids=(),
            persona_snapshot_ref=build_snapshot_ref(),
            evaluated_constraint_types=("language_style",),
        )

    with pytest.raises(PersonaSignalContractError):
        PersonaConsistencyPayload(
            finding_codes=(),
            constraint_ids=(),
            persona_snapshot_ref=build_snapshot_ref(),
            evaluated_constraint_types=("value_boundary", "identity_fact"),
        )


def test_evaluated_constraint_types_serialize_in_string_sort_order():
    """序列只能是 constraint_type 字符串升序。

    当前三值的字符串序恰好也是 PersonaConstraints 的字段声明序
    （i < r < v），所以此测试只能钉住结果序列，不能单独证明生产代码的
    authority 究竟是字符串排序还是字段遍历序。
    """
    payload = PersonaConsistencyPayload(
        finding_codes=(),
        constraint_ids=(),
        persona_snapshot_ref=build_snapshot_ref(),
        evaluated_constraint_types=(
            "identity_fact",
            "relationship",
            "value_boundary",
        ),
    )

    assert payload.to_dict()["evaluated_constraint_types"] == [
        "identity_fact",
        "relationship",
        "value_boundary",
    ]


CONTRACT_DOC = (
    Path(__file__).resolve().parent.parent.parent
    / "docs"
    / "cross_group_json_interface_v0.1.md"
)


def _values_declared_in_contract(field: str) -> list[str]:
    """从已合并的跨组合同正文里取出某个外壳字段的合法取值。

    刻意去读文档而不是再抄一份常量：`evaluation_status` 与 `arbitration_disposition`
    属于**共享外壳**，其 authority 是 §9，不是本模块。独立 oracle 与生产常量交叉绑定，
    文档一改这里就红——这比在两个地方各写一份、指望它们不漂移要可靠。
    """
    text = CONTRACT_DOC.read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith(f"`{field}`："):
            body = line.split("：", 1)[1]
            body = body.split("，")[0].strip().strip("`")
            return [v.strip() for v in body.split("|")]
    raise AssertionError(f"合同正文里找不到 `{field}` 的取值声明")


def test_evaluation_status_values_are_bound_to_the_merged_contract():
    """本模块推理所用的四个状态，必须与 §9 声明的逐字相同。"""
    assert list(EVALUATION_STATUS_VALUES) == _values_declared_in_contract(
        "evaluation_status"
    )


def test_arbitration_disposition_values_are_bound_to_the_merged_contract():
    """三个 disposition 同理。一期只产生其中两个，但合法集合仍以 §9 为准。"""
    assert list(ARBITRATION_DISPOSITION_VALUES) == _values_declared_in_contract(
        "arbitration_disposition"
    )


def test_completed_with_findings_maps_to_block():
    assert disposition_for("completed", (FindingCode.VALUE_BOUNDARY_CONFLICT,)) == "block"


def test_completed_without_findings_maps_to_clear():
    assert disposition_for("completed", ()) == "clear"


def test_phase1_never_produces_observe():
    """`observe` 是 §9 的合法取值，但一期没有 producer。

    中间档要求一个已校准的阈值，而阈值校准是阶段二的对象；一期若产生 observe，
    等于在 Phase 1 凭感觉发明阈值。这条测试看守的是「不产生」，不是「不存在」。
    """
    produced = {
        disposition_for("completed", ()),
        disposition_for("completed", (FindingCode.IDENTITY_FACT_CONTRADICTION,)),
    }
    assert "observe" not in produced


def test_non_completed_statuses_carry_no_disposition():
    """§9：`arbitration_disposition` 只允许在 completed 时存在。"""
    for status in ("not_applicable", "not_evaluable", "failed"):
        assert disposition_for(status, ()) is None


def test_clear_and_not_applicable_are_not_distinguishable_by_payload():
    """「检查过、没问题」与「根本没检查」的 payload 可以完全相同。

    这条测试**断言的是一个缺陷不存在的前提**：既然 payload 同形，下游就必须读
    `evaluation_status` 才能区分二者。若哪天有人往 payload 里塞一个判别字段来"方便区分"，
    这条会红——那正是要拦的改动，因为它会让只读 payload 的下游把两件事合并。
    """
    ref = build_snapshot_ref()
    completed_clear = PersonaConsistencyPayload(
        finding_codes=(),
        constraint_ids=(),
        persona_snapshot_ref=ref,
        evaluated_constraint_types=(),
    )
    not_applicable = PersonaConsistencyPayload(
        finding_codes=(),
        constraint_ids=(),
        persona_snapshot_ref=ref,
        evaluated_constraint_types=(),
    )

    assert completed_clear.to_dict() == not_applicable.to_dict()
    assert disposition_for("completed", ()) != disposition_for("not_applicable", ())


def test_projector_removes_the_two_runtime_only_fields():
    """`constraint_ids` 与 `persona_snapshot_ref.persona_id` 不得进入产物。

    两者都撞 `AGENTS.md` §3：constraint_id 形如 `<persona_id>:...`（见
    `persona_schema/models.py` 对前缀的强制校验），既是明文 persona_id 又是逐条 ID 列表。
    """
    payload = PersonaConsistencyPayload(
        finding_codes=(FindingCode.IDENTITY_FACT_CONTRADICTION,),
        constraint_ids=(SYNTHETIC_CONSTRAINT_ID,),
        persona_snapshot_ref=build_snapshot_ref(),
        evaluated_constraint_types=("identity_fact",),
    )

    projected = project_persona_signal_payload_for_artifact(payload.to_dict())

    assert projected == {
        "finding_codes": ["IDENTITY_FACT_CONTRADICTION"],
        "persona_snapshot_ref": {
            "schema_version": "0.1.0",
            "release_stage": "preview",
            "snapshot_manifest_sha256": "0" * 64,
        },
        "evaluated_constraint_types": ["identity_fact"],
    }


def test_projector_fails_closed_on_an_unknown_payload_key():
    """payload 长出新字段时，投影必须失败，而不是默默放行。

    只写「删除这两个字段」的白名单在 payload 扩展时会把新字段合法带出去——
    边界规则要挡住的正是这种「完全合规却泄露」的路径。
    """
    payload = {
        "finding_codes": [],
        "constraint_ids": [],
        "persona_snapshot_ref": build_snapshot_ref().to_dict(),
        "matched_reply_span": "候选回复里命中的原文片段",
    }

    with pytest.raises(PersonaSignalContractError):
        project_persona_signal_payload_for_artifact(payload)


def test_projector_fails_closed_on_an_unknown_snapshot_ref_key():
    """嵌套对象同理：只查顶层的白名单挡不住嵌套正文。"""
    ref = build_snapshot_ref().to_dict()
    ref["source_fact_text"] = "原始语料逐字正文"
    payload = {
        "finding_codes": [],
        "constraint_ids": [],
        "persona_snapshot_ref": ref,
    }

    with pytest.raises(PersonaSignalContractError):
        project_persona_signal_payload_for_artifact(payload)
