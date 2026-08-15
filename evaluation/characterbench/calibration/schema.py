from __future__ import annotations

import re
from dataclasses import dataclass, fields
from enum import Enum
from typing import Any, NamedTuple, Optional

from evaluation.characterbench.mapping.layer1_mapper import (
    _VALID_MAPPING_STATUSES,
    _VALID_RISK_TIERS,
    MappingCandidate,
)
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence

# 刻意 import 这两个下划线名字，而不是在这里重列一遍 MR0-MR5 和两个 status。
# layer1_mapper.py 在 _RISK_TIERS 上方写着"A3-MC等级表的唯一定义处……等级增删时
# 只应该有一个地方需要改"。复制一份枚举等于给同一条规则留两个会各自漂移的实现，
# 而漂移的方向恰好是"新增的等级在 mapping 侧合法、在 calibration 侧被拒"。
# 跨模块引用私有名不好看，但比分叉便宜；把它们提升为公开 API 要动 mapping/，
# 而 PR2 的隔离要求是最终 diff 不修改 mapping/。

# flags 在 layer1_mapper 里是 mapping_risk_tier() 内部的字面量，没有可复用的
# 命名常量，只能在这里列一份。test_schema.py 用一条测试把它钉死在
# mapping_risk_tier() 真正能产出的集合上，这样这份副本不会静默漂移。
VALID_RISK_FLAGS = frozenset({"context_dependent", "persona_resolution_pending"})

#: `#37` §7.2 冻结的四种规范序列，**唯一裁决权威**。顺序取自生产实现：
#: `mapping_risk_tier()` 先 `append("persona_resolution_pending")`、后
#: `append("context_dependent")`。
#:
#: 用「必须是且只能是这四个 exact tuple」而不是「去重 + 顺序 + 未知值 + 成员类型」四条
#: 分立规则：四条规则会各自演化并漂移，闭域只有一份事实。
#: `test_risk_flags_canonical_form.py::test_canonical_forms_are_derived_from_production_append_order`
#: 用 AST 扫描把本常量绑回生产 append 顺序——生产侧调换两条 append 的先后时，本表若不同步
#: 就会静默变成描述「逆序」，那条断言先红。
#:
#: **闭域不蕴含 exact 类型。** `in` 走 `==`，实测 `str` / `tuple` 子类都会等值命中本表，
#: 因此校验必须前置 `type(v) is tuple` 与每个成员 `type(f) is str` 两道恒等类型闸。
CANONICAL_RISK_FLAG_FORMS: tuple[tuple[str, ...], ...] = (
    (),
    ("persona_resolution_pending",),
    ("context_dependent",),
    ("persona_resolution_pending", "context_dependent"),
)


def _non_canonical_category(flags: tuple[str, ...]) -> str:
    """给人看的**类别**，不回显取值。只在已判定非法之后调用，不参与裁决。

    分类器和裁决权威是两件事：能不能通过只由 `CANONICAL_RISK_FLAG_FORMS` 决定，这里
    只回答「哪一类不规范」。把分类逻辑写进裁决会立刻退化成四条各自演化的散规则——
    那正是 §7.2 采精确闭域要避免的。

    **三条分支是完备的**，不需要再附带成员数之类的输入派生量：合法取值只有两个，因此
    「取值全合法且互不重复」的 tuple 长度必 ≤ 2，这样的 tuple 里唯一落在闭域之外的就是
    真逆序。第三条分支 ⟺ 真逆序，没有兜底残余。
    """
    if set(flags) - VALID_RISK_FLAGS:
        return "含合法集合之外的取值"
    if len(set(flags)) != len(flags):
        return "含重复成员"
    return "取值合法且互不重复，但顺序不是冻结的规范顺序"


def _assert_canonical_risk_flags(flags: object) -> None:
    """`mapping_risk_flags` 必须**是且只能是** `CANONICAL_RISK_FLAG_FORMS` 里的某一个。

    三道检查，各自独立可证伪，缺一不可：

    ```
    1  type(flags) is tuple      容器形态    tuple 子类同样拒绝
    2  每个 type(flag) is str    成员类型    str 子类同样拒绝
    3  flags in 闭域             规范序列    重复 / 真逆序 / 未知取值 / 元数
    ```

    **第 3 道不蕴含前两道。** `in` 走 `==`，实测
    `(FlagStr("context_dependent"),) in CANONICAL_RISK_FLAG_FORMS` 与
    `FlagTuple(("context_dependent",)) in CANONICAL_RISK_FLAG_FORMS` **都为真**——子类
    等值且同 hash，闭域分辨不出来。这与 `True == 1` 让 bool 冒充 int 是同一类问题，
    因此用 `type(v) is T` 恒等判定，不用 `isinstance`。

    第 1 道还必须排在最前：闭域是 tuple 序列，`list not in` 虽不报错但会落到第 3 道，
    诊断就会说「顺序不对」而不是「容器形态不对」。

    容器形态这一条**不影响当前产物字节**：`to_dict()` 走 `list(self.mapping_risk_flags)`，
    list 与 tuple 序列化出同一份 JSON。正因为字节层发现不了这个非法 core 状态——
    序列化时的 `list(...)` 归一化恰好把它掩盖掉——才必须在这里 fail closed。

    **诊断只报字段名 / 非规范类别 / 实得容器或成员类型名（`#68` 冻结的边界）。** 初版第 3
    道还带了「（成员数 N）」，已删：成员数是输入派生量，不在那份 allowlist 内，而
    `_non_canonical_category()` 的三条分支本就完备，它对定位没有任何增量。第 2 道保留
    `[index]` 是另一回事——那是**定位序数**不是输入内容，与 B2-A「路径用序数而不是真实
    key」同一口径，且多成员时没有它说不清是哪一位失败。
    """
    if type(flags) is not tuple:
        raise ValueError(
            "CalibrationRecord.mapping_risk_flags 的容器形态非法：必须是 tuple，"
            f"实得 {type(flags).__name__}"
        )
    for index, flag in enumerate(flags):
        if type(flag) is not str:
            raise ValueError(
                f"CalibrationRecord.mapping_risk_flags[{index}] 的成员类型非法："
                f"必须是 str，实得 {type(flag).__name__}"
            )
    if flags not in CANONICAL_RISK_FLAG_FORMS:
        raise ValueError(
            "CalibrationRecord.mapping_risk_flags 不是 `#37` §7.2 冻结的四种规范序列之一："
            f"{_non_canonical_category(flags)}"
        )


# ---------------------------------------------------------------------------
# mapping_candidate_id 的两层校验（#37 §7.3）
# ---------------------------------------------------------------------------
#
# 为什么是两层而不是一个函数：摘要函数 candidate_id_digest_v1() 的输入是**一组 ID**，
# 没有、也不应该有 record_persona_id。若只有一个两参数 validator，实现者只能四选一
# ——改摘要签名、给 validator 加可选参数、让摘要路径绕开校验、或写两个同名不同行为的
# 函数——四条路都会让"统一 validator"名存实亡。
#
#   parse_mapping_candidate_id(cid)                   形状层  → candidate_id_digest_v1()
#   validate_mapping_candidate_binding(cid, persona)  绑定层  → CalibrationRecord 校验
#
# 绑定层**内部调用**形状层，不复制正则：两套正则各自演化正是本节要防的事。
#
# 形状取自生成器（layer1_mapper 的 _slugify_persona_id / _stable_candidate_id）：
#
#   persona_id           = f"persona_{safe_name}_{short_hash}"   short_hash = sha1(名)[:6]
#   mapping_candidate_id = f"cand:{persona_id}:{digest}"         digest = sha256(dedup_key)[:16]

#: safe_name 用 `*` 而非 `+`：角色名全空白时生成器产出 `persona__<6hex>`。
#: 这不是宽松——生成器能产出的形状，校验就必须接受，否则真实数据会被自己的门禁挡住。
#:
#: **存的是模式字符串，不是 `re.compile()` 的产物。** `#37` §7.3 的示例写的是
#: `PERSONA_ID_RE = re.compile(...)`，但无写盘门禁把 `compile` 列在
#: `_BANNED_DYNAMIC_NAMES` 里（它要拦的是内建 `compile()` 这条动态派发逃逸），
#: 而门禁的 `_called_name()` 只能拿到属性名 `compile`，分不清 `re.compile`。
#: 实测：写成 `re.compile(...)` 时 `test_module_makes_no_write_or_dynamic_dispatch_call[schema.py]`
#: 直接转红。
#:
#: `re.fullmatch(pattern, s)` 与 `re.compile(pattern).fullmatch(s)` **语义完全相同**
#: （`re` 模块内部缓存已编译对象），因此这是写法差异而非合同差异——冻结的是**模式**
#: 与 **fullmatch 语义**，不是 `re.compile` 这个调用形态。
#:
#: **没有为了迁就本模块去放松那条门禁。** 门禁的注释记录了它的枚举/前缀规则都是被真实
#: 绕过打出来的，为一次便利去松它不划算。
PERSONA_ID_PATTERN = r"^persona_[\w一-鿿]*_[0-9a-f]{6}$"
DIGEST_PATTERN = r"^[0-9a-f]{16}$"


class ParsedCandidateId(NamedTuple):
    persona_id: str
    digest: str


def parse_mapping_candidate_id(cid: str) -> ParsedCandidateId:
    """形状层。**不接触记录**，因此摘要路径可以调用。

    形状校验是 `candidate_id_digest_v1` 的前置条件而不是额外检查：不做它时存在已实测的
    真实碰撞——`["a", "b"]` 与 `["a\\nb"]` 的 `"\\n".join(sorted(...))` payload 都是
    `b"a\\nb"`，摘要完全相同。三段 `fullmatch` 拒绝换行，该防护由本层**单独**提供，
    不依赖跨字段绑定（摘要路径永远拿不到 record_persona_id）。
    """
    if type(cid) is not str:
        raise TypeError(
            f"mapping_candidate_id 必须是 str，收到 {type(cid).__name__}"
        )

    parts = cid.split(":")
    if len(parts) != 3:
        # 恰好三段：persona_id 不可能含 `:`——safe_name 由 re.sub(r"[^\w一-鿿]", "_", ...)
        # 产生，冒号会被替换成 `_`，所以按 `:` 切分无歧义。
        raise ValueError(
            f"mapping_candidate_id 必须恰好三段 cand:persona:digest，实得 {len(parts)} 段"
        )

    prefix, persona_id, digest = parts
    if prefix != "cand":
        raise ValueError("mapping_candidate_id 的第一段必须是 cand")
    if not re.fullmatch(PERSONA_ID_PATTERN, persona_id):
        raise ValueError(
            "mapping_candidate_id 内嵌的 persona_id 不符合生成器形状 "
            "persona_<safe_name>_<6 位小写十六进制>"
        )
    if not re.fullmatch(DIGEST_PATTERN, digest):
        raise ValueError(
            "mapping_candidate_id 的 digest 必须是 16 位小写十六进制"
        )
    return ParsedCandidateId(persona_id, digest)


def validate_mapping_candidate_binding(cid: str, record_persona_id: str) -> None:
    """绑定层。形状层 + 跨字段一致性，供 `CalibrationRecord` 校验调用。

    挡的是最危险的一类：**结构看起来像 ID、但属于另一个 persona** 的记录——它能一路
    通过摘要与覆盖检查。形状层按设计放行这一类（它没有记录可比），两层结论相反正是
    分层生效的证据。

    **本层挡不住「两者一致但共同错误」**，即 `persona_id != _slugify_persona_id(character_name)`
    的记录。该关系由 builder 在生成时保证（两字段同源产出）。若将来出现 builder 之外的
    记录构造路径，必须在那条路径上补这条校验，**不得默认继承本函数的保证**。
    """
    parsed = parse_mapping_candidate_id(cid)
    if parsed.persona_id != record_persona_id:
        raise ValueError(
            "mapping_candidate_id 内嵌的 persona_id 与记录顶层 persona_id 不一致"
        )


class AnnotationDecision(str, Enum):
    HUMAN_CONFIRMED = "human_confirmed"
    REJECTED = "rejected"
    UNSUPPORTED = "unsupported"
    PENDING = "pending"


@dataclass(frozen=True)
class OwnerAnnotation:
    role: str
    entity_name: str

    def __post_init__(self) -> None:
        if self.role not in {"persona", "other"}:
            raise ValueError("OwnerAnnotation.role 必须是 persona 或 other")
        if not self.entity_name.strip():
            raise ValueError("OwnerAnnotation.entity_name 不能为空")

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "entity_name": self.entity_name}

    @classmethod
    def from_dict(cls, payload: object, *, where: str = "owner") -> "OwnerAnnotation":
        """`to_dict()` 的结构逆变换（`#24` PR4 合同 §4.5）。

        只做结构恢复：exact keys、类型、enum、嵌套。**不跑 `validate_calibration_record`**
        ——结构可恢复 ≠ 业务合法，两者混在一起就无法区分"解析失败"与"解析成功但业务非法"。
        """
        from ..wire_decode import decode_dataclass_strict

        return decode_dataclass_strict(cls, payload, where=where)


@dataclass(frozen=True)
class EvidenceAnnotation:
    occurrence_id: str
    evidence_span: str

    def __post_init__(self) -> None:
        if not self.occurrence_id.startswith("occ:"):
            raise ValueError("EvidenceAnnotation.occurrence_id 必须以 occ: 开头")
        digest = self.occurrence_id[4:]
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("EvidenceAnnotation.occurrence_id 必须包含 64 位小写十六进制 sha256")

    def to_dict(self) -> dict[str, str]:
        return {"occurrence_id": self.occurrence_id, "evidence_span": self.evidence_span}

    @classmethod
    def from_dict(cls, payload: object, *, where: str = "evidence") -> "EvidenceAnnotation":
        """`to_dict()` 的结构逆变换（`#24` PR4 合同 §4.5）。

        只做结构恢复：exact keys、类型、enum、嵌套。**不跑 `validate_calibration_record`**
        ——结构可恢复 ≠ 业务合法，两者混在一起就无法区分"解析失败"与"解析成功但业务非法"。
        """
        from ..wire_decode import decode_dataclass_strict

        return decode_dataclass_strict(cls, payload, where=where)


@dataclass(frozen=True)
class CorrectedConstraint:
    constraint_type: str
    subtype: Optional[str]
    relation: Optional[str]
    status: Optional[str]
    subject: Optional[str]
    value: Optional[str]
    topic: Optional[str]
    preferred_position: Optional[str]

    def semantic_tuple(self) -> tuple[Optional[str], ...]:
        return (
            self.constraint_type, self.subtype, self.relation, self.status,
            self.subject, self.value, self.topic, self.preferred_position,
        )

    def to_dict(self) -> dict[str, Optional[str]]:
        return {
            "constraint_type": self.constraint_type,
            "subtype": self.subtype,
            "relation": self.relation,
            "status": self.status,
            "subject": self.subject,
            "value": self.value,
            "topic": self.topic,
            "preferred_position": self.preferred_position,
        }

    @classmethod
    def from_dict(cls, payload: object, *, where: str = "corrected_constraint") -> "CorrectedConstraint":
        """`to_dict()` 的结构逆变换（`#24` PR4 合同 §4.5）。

        只做结构恢复：exact keys、类型、enum、嵌套。**不跑 `validate_calibration_record`**
        ——结构可恢复 ≠ 业务合法，两者混在一起就无法区分"解析失败"与"解析成功但业务非法"。
        """
        from ..wire_decode import decode_dataclass_strict

        return decode_dataclass_strict(cls, payload, where=where)


@dataclass(frozen=True)
class RuleOutput:
    constraint_type_candidate: str
    subtype_candidate: Optional[str]
    relation: Optional[str]
    status: Optional[str]
    subject: Optional[str]
    value: Optional[str]
    topic: Optional[str]
    preferred_position: Optional[str]
    mapping_method: str
    mapping_confidence: float
    mapping_status: str
    occurrence_count: int

    def __post_init__(self) -> None:
        # 反序列化路径上这是唯一一道门：PR3 的读取器直接构造 RuleOutput，
        # from_candidate() 的任何前置检查都绕不到。
        if self.mapping_status not in _VALID_MAPPING_STATUSES:
            raise ValueError(
                f"RuleOutput.mapping_status 必须属于 {sorted(_VALID_MAPPING_STATUSES)}，"
                f"实际为 {self.mapping_status!r}"
            )
        if self.occurrence_count <= 0:
            raise ValueError(
                f"RuleOutput.occurrence_count 必须为正数，实际为 {self.occurrence_count}"
            )

    @classmethod
    def from_candidate(cls, candidate: MappingCandidate) -> "RuleOutput":
        return cls(
            candidate.constraint_type_candidate,
            candidate.subtype_candidate,
            candidate.relation,
            candidate.status,
            candidate.subject,
            candidate.value,
            candidate.topic,
            candidate.preferred_position,
            candidate.mapping_method,
            candidate.mapping_confidence,
            candidate.mapping_status,
            candidate.occurrence_count,
        )

    def semantic_tuple(self) -> tuple[Optional[str], ...]:
        return (
            self.constraint_type_candidate, self.subtype_candidate, self.relation,
            self.status, self.subject, self.value, self.topic,
            self.preferred_position,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_type_candidate": self.constraint_type_candidate,
            "subtype_candidate": self.subtype_candidate,
            "relation": self.relation,
            "status": self.status,
            "subject": self.subject,
            "value": self.value,
            "topic": self.topic,
            "preferred_position": self.preferred_position,
            "mapping_method": self.mapping_method,
            "mapping_confidence": self.mapping_confidence,
            "mapping_status": self.mapping_status,
            "occurrence_count": self.occurrence_count,
        }

    @classmethod
    def from_dict(cls, payload: object, *, where: str = "rule_output") -> "RuleOutput":
        """`to_dict()` 的结构逆变换（`#24` PR4 合同 §4.5）。

        只做结构恢复：exact keys、类型、enum、嵌套。**不跑 `validate_calibration_record`**
        ——结构可恢复 ≠ 业务合法，两者混在一起就无法区分"解析失败"与"解析成功但业务非法"。
        """
        from ..wire_decode import decode_dataclass_strict

        return decode_dataclass_strict(cls, payload, where=where)


@dataclass(frozen=True)
class HumanAnnotation:
    decision: AnnotationDecision
    matches_rule_output: Optional[bool]
    owner: Optional[OwnerAnnotation]
    corrected_constraint: Optional[CorrectedConstraint]
    evidence: Optional[EvidenceAnnotation]
    reviewer: Optional[str]
    review_timestamp: Optional[str]
    note: Optional[str]

    @classmethod
    def pending(cls) -> "HumanAnnotation":
        return cls(AnnotationDecision.PENDING, None, None, None, None, None, None, None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "matches_rule_output": self.matches_rule_output,
            "owner": None if self.owner is None else self.owner.to_dict(),
            "corrected_constraint": (
                None if self.corrected_constraint is None
                else self.corrected_constraint.to_dict()
            ),
            "evidence": None if self.evidence is None else self.evidence.to_dict(),
            "reviewer": self.reviewer,
            "review_timestamp": self.review_timestamp,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, payload: object, *, where: str = "annotation") -> "HumanAnnotation":
        """`to_dict()` 的结构逆变换（`#24` PR4 合同 §4.5）。

        只做结构恢复：exact keys、类型、enum、嵌套。**不跑 `validate_calibration_record`**
        ——结构可恢复 ≠ 业务合法，两者混在一起就无法区分"解析失败"与"解析成功但业务非法"。
        """
        from ..wire_decode import decode_dataclass_strict

        return decode_dataclass_strict(cls, payload, where=where)


def source_occurrence_to_dict(occurrence: SourceOccurrence) -> dict[str, object]:
    return {"occurrence_id": occurrence.occurrence_id(), **occurrence.canonical_payload()}


def source_occurrence_from_dict(
    payload: object, *, where: str = "source_occurrence",
) -> SourceOccurrence:
    """`source_occurrence_to_dict()` 的精确逆变换（`#24` PR4 合同 §4.4）。

    与正向函数同处一处，而不是挂到 `SourceOccurrence` 上：12 键 wire 是 **A3-MC 校准
    构建阶段的内部数据合同，不是 A3-L1 的文件合同**（design §4.2）。挂到 mapping 的
    类型上会把校准的序列化关切泄漏进 mapping core，并让依赖方向失去意义。

    除结构逆变换外，额外承担一件正向函数独有的事：

        磁盘声明的 occurrence_id
                ↓  exact compare  ↑
                                  从 11 个 canonical 字段重建后
                                  调用冻结的 occurrence_id() 重算

    比对的另一边始终来自现有派生算法，这里不新写一份。不一致即 fail closed——直接
    丢弃磁盘上那个值的话，被篡改的 `occurrence_id` 就静默无效；而 decision 文件里的
    `evidence.occurrence_id` 若引用的正是被篡改值，会以一个与真实原因无关的理由被拒
    （"不属于当前候选"）。
    """
    from ..wire_decode import WireDecodeError

    if type(payload) is not dict:
        raise WireDecodeError(
            f"{where} 必须是 JSON object，实得 {type(payload).__name__}"
        )

    # 期望键集合由 dataclass 字段派生，不复述 12 键清单。
    expected = {"occurrence_id"} | {field.name for field in fields(SourceOccurrence)}
    actual = set(payload)
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing or extra:
        raise WireDecodeError(f"{where} 的键不符合 12 键 wire：缺={missing} 多={extra}")

    restored = SourceOccurrence.from_canonical_payload(
        {key: value for key, value in payload.items() if key != "occurrence_id"},
        where=where,
    )
    if payload["occurrence_id"] != restored.occurrence_id():
        # 只报字段与类别，不回显任何一个 ID —— 两个值都由来源身份派生而来。
        raise WireDecodeError(
            f"{where}.occurrence_id 与从 canonical 字段重算的派生值不一致；"
            "磁盘声明值是待验证值，不是 occurrence 身份的来源"
        )
    return restored


@dataclass(frozen=True)
class CalibrationRecord:
    mapping_candidate_id: str
    batch: str
    sampling_reason: str
    persona_id: str
    character_name: str
    mapping_risk_tier: str
    mapping_risk_flags: tuple[str, ...]
    rule_output: RuleOutput
    source_occurrences: tuple[SourceOccurrence, ...]
    annotation: HumanAnnotation

    def __post_init__(self) -> None:
        if self.batch not in {"batch1", "batch2"}:
            raise ValueError("CalibrationRecord.batch 必须是 batch1 或 batch2")
        if not self.mapping_candidate_id:
            raise ValueError("CalibrationRecord.mapping_candidate_id 不能为空")
        if not self.mapping_risk_tier:
            raise ValueError("CalibrationRecord.mapping_risk_tier 不能为空")
        if not self.source_occurrences:
            raise ValueError("CalibrationRecord.source_occurrences 不能为空")

        # 上面四条只查"非空"，非空的**错误值**一路畅通。下面五条补的是这个缺口。
        if self.mapping_risk_tier not in _VALID_RISK_TIERS:
            raise ValueError(
                f"CalibrationRecord.mapping_risk_tier 必须属于 {sorted(_VALID_RISK_TIERS)}，"
                f"实际为 {self.mapping_risk_tier!r}"
            )

        # 精确 canonical form 闭域，取代原来「只拒未知取值」的半道门（`#68` B2-3）。
        # 原实现实测接受重复项、真逆序、超长元数与 list 容器——语义相同的记录因此
        # 存在多种 core 表示。
        _assert_canonical_risk_flags(self.mapping_risk_flags)

        # MR0 ⟺ flags 非空。mapping_risk_tier() 里 MR0 只在 `if flags:` 分支
        # 返回，其余分支走到时 flags 恒为空——两者各自合法但互相矛盾的记录，
        # 描述的是规则根本产不出来的状态，只可能来自手改或错误的反序列化。
        if (self.mapping_risk_tier == "MR0") != bool(self.mapping_risk_flags):
            # 只报两侧的**形状**，不回显 flag 取值（`#68` 冻结的诊断边界）。原消息把
            # `list(self.mapping_risk_flags)` 整个放进异常里。
            raise ValueError(
                "CalibrationRecord 的 MR0 与 mapping_risk_flags 必须同时成立："
                f"mapping_risk_tier {'是' if self.mapping_risk_tier == 'MR0' else '不是'} MR0，"
                f"mapping_risk_flags {'非空' if self.mapping_risk_flags else '为空'}"
            )

        if self.rule_output.occurrence_count != len(self.source_occurrences):
            raise ValueError(
                "CalibrationRecord.rule_output.occurrence_count 必须等于 "
                f"source_occurrences 长度：{self.rule_output.occurrence_count} != "
                f"{len(self.source_occurrences)}"
            )

        occurrence_ids = [o.occurrence_id() for o in self.source_occurrences]
        if len(occurrence_ids) != len(set(occurrence_ids)):
            raise ValueError(
                "CalibrationRecord.source_occurrences 存在重复 occurrence_id，"
                "evidence 将无法唯一定位来源"
            )

        # candidate identity binding（`#68` B2-C）。B2-C 之前
        # validate_mapping_candidate_binding() **生产侧零调用点**（`#67` 判定）：只有定义、
        # 延期登记注释与直接调用它的单元测试。io/candidate_authority.py:40 与
        # io/ingestion.py:46/172 里的提及是明确留给 `#68` 的职责登记，不是生产接线。
        # 被证伪的因此不是「少调一次函数」，而是 `#37` §7.3 冻结的两层设计整体未接线。
        #
        # 接在这里而不是 validate_calibration_record()：后者返回 problems 列表而不抛异常，
        # 且只在摄入路径运行。把一条与 annotation 无关的**对象身份**不变量降级成 problems
        # 是错配——身份不成立的记录根本不该被构造出来。
        #
        # 排在最后不影响判定：上面的 `not self.mapping_candidate_id` 已挡掉空串，
        # 因此这里拿到的一定是非空值，不会用形状错误去报告"忘了填"。
        # 覆盖四条构造路径：直接构造 / pending_from_candidate / from_dict / replace。
        validate_mapping_candidate_binding(self.mapping_candidate_id, self.persona_id)

    @classmethod
    def from_dict(
        cls, payload: object, *, where: str = "calibration_record",
    ) -> "CalibrationRecord":
        """`to_dict()` 的结构逆变换（`#24` PR4 合同 §4.5）。

        本层只负责 exact keys / exact types / enum / nested restoration。**恢复后的构造
        仍然执行 `__post_init__` 的对象构造不变量**——`decode_dataclass_strict()` 末尾是
        `cls(**decoded)`，因此非法 risk tier、非 canonical flags、MR0 矛盾，以及
        `#68` B2-C 接进来的 candidate identity binding，都会在这里 fail closed，并由
        wire 层统一包装成 `WireDecodeError`。这不是本档新加的行为，只是把一直如此的
        事实写清楚：B2-C 之前 `from_dict()` 就已经在触发前三条。

        **仍然不跑 `validate_calibration_record`。** 结构可恢复 ≠ 业务合法；混在一起就无法
        区分"解析失败"与"解析成功但业务非法"，而 PR4 整条链路正是靠这两个阶段可区分
        才能定位问题。`human_confirmed` 且人工字段全为 null 的 wire 在这里必须成功恢复，
        由第三层拒绝。annotation / business-state 校验因此仍不属于本层。

        `source_occurrences` 走**注册的专用逆函数**而不是通用递归：它的 calibration wire
        是 12 键（含 `occurrence_id`），dataclass 字段是 11 个，通用递归会按 11 个去要求
        它，正好错，且整个跳过 `occurrence_id` 的重算比对。
        """
        from ..wire_decode import decode_dataclass_strict

        return decode_dataclass_strict(
            cls, payload, where=where,
            # 在调用点从模块全局取名，而不是在导入时绑定：spy 包裹得到它，
            # "确实走了专用逆函数"这件事才可证。
            decoders={SourceOccurrence: source_occurrence_from_dict},
        )

    @classmethod
    def pending_from_candidate(
        cls,
        candidate: MappingCandidate,
        *,
        batch: str,
        sampling_reason: str,
    ) -> "CalibrationRecord":
        if not candidate.mapping_candidate_id:
            raise ValueError("candidate.mapping_candidate_id 不能为空")
        if candidate.mapping_risk_tier is None:
            raise ValueError("candidate.mapping_risk_tier 尚未定级")
        if not candidate.source_occurrences:
            raise ValueError("candidate.source_occurrences 不能为空")
        return cls(
            candidate.mapping_candidate_id,
            batch,
            sampling_reason,
            candidate.persona_id,
            candidate.character_name,
            candidate.mapping_risk_tier,
            tuple(candidate.mapping_risk_flags),
            RuleOutput.from_candidate(candidate),
            tuple(sorted(candidate.source_occurrences, key=lambda o: o.sort_key())),
            HumanAnnotation.pending(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mapping_candidate_id": self.mapping_candidate_id,
            "batch": self.batch,
            "sampling_reason": self.sampling_reason,
            "persona_id": self.persona_id,
            "character_name": self.character_name,
            "mapping_risk_tier": self.mapping_risk_tier,
            "mapping_risk_flags": list(self.mapping_risk_flags),
            "rule_output": self.rule_output.to_dict(),
            "source_occurrences": [source_occurrence_to_dict(o) for o in self.source_occurrences],
            "annotation": self.annotation.to_dict(),
        }
