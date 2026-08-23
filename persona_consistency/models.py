"""persona_consistency 的 Phase 1 数据类型（`#15`）。

**本模块刻意不定义公共 `RuntimeSignal`。** 三组共用的信号外壳由
`docs/cross_group_json_interface_v0.1.md` §9 唯一定义，在这里再写一份 dataclass，
Issue 文档写着「不造第二套 envelope」而代码里恰好造了一套——两份规则漂移时，
漏掉的那条正好会是出事的那条。本模块只承载 `signal_type = "persona_consistency"`
这一档的 payload 与本组自有的枚举。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class PersonaSignalContractError(ValueError):
    """违反 `#15` Phase 1 合同。

    单独一个异常类而不是复用 `ValueError`：调用方需要把「有人往封闭词表里加了新码」
    与「值本身格式不对」区分开——前者要求人去改合同，后者是输入问题。
    """


class PersonaSignalInputError(ValueError):
    """Detector 候选输入本身不符合公共合同。"""


class ConstraintEvaluationUnavailable(RuntimeError):
    """Evaluator port 无法完成当前 constraint type 的评估。"""


class FindingCode(str, Enum):
    """一期 finding 的封闭词表，与 `#15`「一期检测范围」一一对应。"""

    IDENTITY_FACT_CONTRADICTION = "IDENTITY_FACT_CONTRADICTION"
    CONFIRMED_RELATION_CONTRADICTION = "CONFIRMED_RELATION_CONTRADICTION"
    VALUE_BOUNDARY_CONFLICT = "VALUE_BOUNDARY_CONFLICT"


class EvaluationReasonCode(str, Enum):
    """Phase 1.5 evaluation reason-code 的封闭词表。"""

    NO_APPLICABLE_CONSTRAINT_IN_SNAPSHOT = (
        "NO_APPLICABLE_CONSTRAINT_IN_SNAPSHOT"
    )
    SNAPSHOT_UNAVAILABLE = "SNAPSHOT_UNAVAILABLE"
    SNAPSHOT_SCHEMA_MISMATCH = "SNAPSHOT_SCHEMA_MISMATCH"
    EVALUATOR_UNAVAILABLE = "EVALUATOR_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


SUPPORTED_CONSTRAINT_TYPES = frozenset(
    {"identity_fact", "relationship", "value_boundary"}
)


@dataclass(frozen=True)
class PersonaSnapshotRef:
    """`docs/cross_group_json_interface_v0.1.md` §1.5 的 Persona 快照引用。

    `persona_id` 是 runtime-only 字段（`AGENTS.md` §3 明令不进仓库），
    删除它的唯一执行者是本包的产物投影函数，不由持有方各自裁剪。
    """

    persona_id: str
    schema_version: str
    release_stage: str
    snapshot_manifest_sha256: str

    def to_dict(self) -> dict:
        return {
            "persona_id": self.persona_id,
            "schema_version": self.schema_version,
            "release_stage": self.release_stage,
            "snapshot_manifest_sha256": self.snapshot_manifest_sha256,
        }


@dataclass(frozen=True)
class PersonaConsistencyPayload:
    """`RuntimeSignal.payload` 在 `signal_type = "persona_consistency"` 下的内容。"""

    finding_codes: tuple[FindingCode, ...]
    constraint_ids: tuple[str, ...]
    persona_snapshot_ref: PersonaSnapshotRef
    evaluated_constraint_types: tuple[str, ...]

    def __post_init__(self) -> None:
        for code in self.finding_codes:
            if not isinstance(code, FindingCode):
                raise PersonaSignalContractError(
                    f"finding_codes 含封闭词表之外的取值: {code!r}"
                )

        evaluated = self.evaluated_constraint_types
        if any(value not in SUPPORTED_CONSTRAINT_TYPES for value in evaluated):
            raise PersonaSignalContractError(
                "evaluated_constraint_types 含 supported types 之外的取值: "
                f"{evaluated!r}"
            )
        if len(set(evaluated)) != len(evaluated) or evaluated != tuple(
            sorted(evaluated)
        ):
            raise PersonaSignalContractError(
                "evaluated_constraint_types 必须无重复且按 constraint_type "
                "字符串升序"
            )

    def to_dict(self) -> dict:
        return {
            "finding_codes": [code.value for code in self.finding_codes],
            "constraint_ids": list(self.constraint_ids),
            "persona_snapshot_ref": self.persona_snapshot_ref.to_dict(),
            "evaluated_constraint_types": list(self.evaluated_constraint_types),
        }
