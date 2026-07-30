# A3-MC PR2 Calibration Core Implementation Plan

## 执行状态与 rebase 修订（2026-07-30）

**本计划已执行完毕，是执行记录，不是待执行指令。**

PR #29 在 #28 合并后重新 rebase 到 `dev-persona@3294aff`，只重放 PR2 自身的提交。原先作为比较基线的 PR1 头 `0fba966bdd4ea78012c87a80794a8274d6dbc764`，以及本分支最前面的两个设计文档提交 `8fc297e` / `e7673f6`，**都已不在当前历史中**（`git merge-base --is-ancestor` 三者均返回非零）。下文所有以这三个 SHA 为基线的命令已就地改写为 `origin/dev-persona`；未改写的旧 SHA 一律视为失效。

同时修正两处会误导执行者的环境判断和目录清单：

- Global Constraints 里 `--basetemp` / `-p no:cacheprovider` 的故障归因（原文归给 OneDrive 中文路径，实测不成立，见该条）。
- File Map 补上计划外新增的 `test_calibration_boundary.py`，并冻结 `calibration/*.py` 与未来 `calibration/io/` 的边界合同。

**当前合同以最终 PR diff 和 `docs/characterbench/a3_mc_calibration_design.md` 为准**，不以本文件的任务步骤为准。后续修改者请读设计文档；下文 Task 1–5 的逐步指令只反映 2026-07-26 当时的实现路径，不要重跑。

---

> **For agentic workers:** 本计划已完成执行（见上方「执行状态与 rebase 修订」），**不要重新执行任何 Task**。历史执行方式为 superpowers:subagent-driven-development 或 superpowers:executing-plans 逐任务实现，步骤使用 checkbox (`- [ ]`) 语法跟踪。

**Goal:** 实现 A3-MC 人工校准的内存内核心：标注数据合同、四态校验、确定性分层抽样、七个 selection group 与两批 pending 校准记录构建；本 PR 不写任何批次文件或公开 manifest。

**Architecture:** `schema.py` 只定义不可变数据结构和从 `MappingCandidate` 构造 pending 记录的纯转换；`validation.py` 负责人工标注的跨字段与 evidence 校验；`sampling.py` 提供不带业务层知识的确定性语义组轮转；`build_calibration_set.py` 调用 PR1 的 `prepare_risk_calibrated_candidates()`，把 MR0 全覆盖组、MR1-MR4 分层组和 auto control 组合为内存对象。文件写入、聚合哈希、公开 manifest 和固定 250 条输入回归全部留给 PR3。

**Tech Stack:** Python 3.13、标准库 `dataclasses` / `enum` / `itertools`、pytest；复用 `persona_schema`、`evaluation.characterbench.mapping.layer1_5_types`、PR1 的 `SourceOccurrence` / `MappingCandidate` / `MappingRunContext` / `prepare_risk_calibrated_candidates()` / `auto_mapped_audit_pool()`。

## Global Constraints

- **Python 解释器一律用项目 uv 环境 `.venv/Scripts/python.exe`**（WSL 下通过 interop 调用的 Windows Python）。绝不使用 `python`、`python3` 或 `uv`；不新建虚拟环境、不安装任何包。下文命令块为了简洁写作 `python`，执行时一律替换为 `.venv/Scripts/python.exe`。
- **每次 pytest 调用必须带 `--basetemp=.pytest_tmp -p no:cacheprovider`，跑完 `rm -rf .pytest_tmp`。** 两个参数各治一件互不相干的事，都是环境问题，不要为此改代码：
  - `--basetemp=.pytest_tmp`——不带它时 pytest 默认 basetemp 是 `C:\Users\<user>\AppData\Local\Temp\pytest-of-<user>`，本机上该目录不可枚举，pytest 在 `os.scandir()` 处直接抛 `PermissionError: [WinError 5] 拒绝访问`，所有使用 `tmp_path` 的测试集体 ERROR（本仓库为 `tests/persona_schema/test_persona_schema.py`、`tests/evaluation/characterbench/mapping/test_verify_release_csv.py`、`tests/evaluation/characterbench/mapping/test_run_layer1_determinism.py` 三个文件）。**这条与 OneDrive 和中文路径无关**，默认 temp 根本不在 OneDrive 下。calibration 自身的测试不用 `tmp_path`，单跑时不带此参数也能通过——但仓库级命令必须带。
  - `-p no:cacheprovider`——阻止 `.pytest_cache/` 写进 OneDrive 同步的仓库目录。不带它不会报错，属于卫生要求。
- 工作目录是 worktree `.worktrees/pr2`，不是主仓库路径。命令块里若出现主仓库路径，以本约束为准。
- 分支必须是 `feature/issue-24-pr2-calibration-core`，父提交必须包含 `origin/dev-persona`（rebase 后为 `3294aff`，即已含 #28 的 dev-persona 头；旧基线 `0fba966` 已失效，见文首「执行状态与 rebase 修订」）。
- 本 PR 只实现内存内逻辑；不得创建或写入 `batch1.json`、`batch2.json`、`completed_decisions.json`、`calibration_v0.1.json`。
- 不修改 `evaluation/characterbench/mapping/`、`persona_schema/`、A3-L1 抽取规则、`dedup_key()`、`mapping_candidate_id`、`mapping_status` 或主 JSON/CSV 字段契约。
- `SourceOccurrence` 继续保持 11 个来源字段；`occurrence_id()` 是五字段来源身份的派生属性，不是第 12 个字段。
- evidence 只能保存 `occurrence_id + evidence_span`；不得重复保存 `record_uid` 或 `segment_index`。
- evidence 只在当前候选的 `source_occurrences` 内定位；候选内重复 `occurrence_id` 必须直接报错，不得“取第一条”；不得要求全局唯一。
- `rule_output` 和 `annotation` 必须是两个独立对象；人工结论不得覆盖机器输出。
- `pending` 记录的 `owner` / `evidence` / `corrected_constraint` / `matches_rule_output` / `reviewer` / `review_timestamp` / `note` 全部为 `None`。
- `human_confirmed` 必须有 `owner.role == "persona"`、evidence、完整 corrected constraint、布尔 `matches_rule_output`、reviewer 和 review timestamp。
- `rejected` / `unsupported` 必须有 owner、evidence、reviewer 和 review timestamp；`corrected_constraint` 与 `matches_rule_output` 必须为 `None`。
- corrected constraint 只支持 `identity_fact` / `relationship` / `value_boundary`；relationship 的 relation/status 必须与 `layer1_5_types` 枚举一致。
- 抽样不得使用 `source_annotation_score`、`source_semantic_support_review_pending`、`occurrence_count` 或复合键。
- 抽样全过程不使用随机数；组内按 `mapping_candidate_id`；第一轮优先未使用 persona，但语义组覆盖优先；第二轮按剩余候选数降序，再按规范化组键。
- `used_persona_ids` 必须在每个 selection group 的抽样调用内重新创建。
- MR4 是唯一带显式预算的层，规则为 `one_per_group_then_fill_to(10)`；其余层条数由语义组数量派生。
- 七个 selection group 必须两两不重叠；内部集合比较始终使用原始 candidate ID，聚合哈希属于 PR3。
- builder 必须调用 `prepare_risk_calibrated_candidates()`，不得复制 persona 冲突标记或 MR 定级逻辑。
- `auto_control` 必须从完整 `auto_mapped_audit_pool()` 出发并排除全部 MR0 ID；不得用 MR5 代替审计池定义。
- 生产代码不得写死固定输入的 `58/34/17/10/10/10/10/149`；这些数字只可出现在固定数据回归说明中，PR3 才运行真实 250 条数据验收。
- 每个任务遵循红灯 → 最小实现 → 绿灯 → 自审 → 提交；不得跳过任务级 review。
- PR2 最终 diff 中不得出现对 `evaluation/characterbench/mapping/` 或 `persona_schema/` 的修改。

## File Map

```text
evaluation/characterbench/calibration/
├── __init__.py                  # 对外导出稳定的 calibration-core 接口
├── schema.py                    # 不可变数据合同、pending 记录构造、纯 to_dict()
├── validation.py                # 四态矩阵、corrected constraint、owner、evidence 校验
├── sampling.py                  # 通用确定性语义组轮转
└── build_calibration_set.py     # 七组 selection group 与 Batch 1/2 的内存构建

tests/evaluation/characterbench/calibration/
├── conftest.py
├── test_pr1_contract.py
├── test_schema.py
├── test_validation.py
├── test_sampling.py
├── test_build_calibration_set.py
└── test_calibration_boundary.py  # 计划外新增：无写盘门禁 + core→io 依赖方向门禁
```

**目录边界合同（#29 冻结，由 `test_calibration_boundary.py` 执行）：**

```text
calibration/*.py     纯内存 core——不得出现写盘调用，也不得依赖 calibration.io
calibration/io/      PR3/PR4 的持久化适配层——PR2 不创建
```

方向只允许 `calibration.io → core`，禁止 `core → calibration.io`。门禁靠 `Path.glob("*.py")` 非递归这一性质实现：根目录新增模块自动进入无写盘门禁，未来 `io/` 子包则不被误杀。这不是 glob 的偶然行为，而是本 PR 明确选定的边界机制。

非递归 glob 排除的是**所有**子包，不只是 `io/`，所以另有一条门禁断言 `io/` 是唯一含 Python 文件的子包——否则 `storage/writer.py` 可以把写盘藏进去再由根模块调用，全套门禁会静默全绿。反向依赖检查不按源码形状枚举，而是用 `importlib.util.resolve_name` 归一到绝对模块名后单一判断，并额外覆盖「先 `from .. import calibration` 绑定自身包、再走 `calibration.io.x` 属性链」这条不经过导入节点的通路。根包 `__init__.py` 同样不得重新导出 I/O 能力。

---

### Task 1: 冻结 PR1 输入合同与建立 calibration 测试夹具

**Files:**
- Create: `evaluation/characterbench/calibration/__init__.py`
- Create: `tests/evaluation/characterbench/calibration/conftest.py`
- Create: `tests/evaluation/characterbench/calibration/test_pr1_contract.py`

**Interfaces:**
- Consumes: `SourceOccurrence.canonical_payload()` / `sort_key()` / `occurrence_id()`；`prepare_risk_calibrated_candidates(records)`。
- Produces: `make_candidate`、`make_processed_record` 测试工厂，以及空的 calibration package 边界。

- [ ] **Step 1: 确认分支、父提交和工作树**

```bash
git branch --show-current
git merge-base --is-ancestor origin/dev-persona HEAD
git status --short
```

Expected: 当前分支为 `feature/issue-24-pr2-calibration-core`；第二条命令 exit=0；没有未预期改动。

- [ ] **Step 2: 创建测试共享工厂**

Create `tests/evaluation/characterbench/calibration/conftest.py`:

```python
from __future__ import annotations

from typing import Any

import pytest

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence


@pytest.fixture
def make_candidate():
    def factory(
        *,
        candidate_id: str = "cand:persona_test_000001:0000000000000001",
        persona_id: str = "persona_test_000001",
        character_name: str = "测试角色",
        source_record_uid: str = "uid_001",
        source_domain: str = "身份背景",
        raw_fact_text: str = "性格开朗",
        source_fact_text: str = "性格开朗",
        segment_index: int = 0,
        constraint_type_candidate: str = "identity_fact",
        subtype_candidate: str | None = "personality",
        relation: str | None = None,
        status: str | None = None,
        subject: str | None = None,
        value: str | None = "性格开朗",
        topic: str | None = None,
        preferred_position: str | None = None,
        mapping_method: str = "content_keyword_match",
        mapping_confidence: float = 0.6,
        mapping_status: str = "needs_review",
        mapping_reason: str = "测试候选",
        mapping_risk_tier: str | None = "MR3",
        mapping_risk_reason: str = "测试风险",
        mapping_risk_flags: list[str] | None = None,
        persona_resolution_pending: bool = False,
        context_dependent: bool = False,
        annotation_score: int | None = 3,
        semantic_support_review_pending: bool = False,
        source_occurrences: list[SourceOccurrence] | None = None,
    ) -> MappingCandidate:
        candidate = MappingCandidate(
            persona_id=persona_id,
            character_name=character_name,
            source_record_uid=source_record_uid,
            source_domain=source_domain,
            raw_fact_text=raw_fact_text,
            constraint_type_candidate=constraint_type_candidate,
            mapping_method=mapping_method,
            mapping_confidence=mapping_confidence,
            mapping_status=mapping_status,
            mapping_reason=mapping_reason,
            mapping_risk_tier=mapping_risk_tier,
            mapping_risk_reason=mapping_risk_reason,
            mapping_risk_flags=list(mapping_risk_flags or []),
            subtype_candidate=subtype_candidate,
            value=value,
            subject=subject,
            relation=relation,
            status=status,
            topic=topic,
            preferred_position=preferred_position,
            occurrence_count=1,
            source_record_uids=[source_record_uid],
            persona_resolution_pending=persona_resolution_pending,
            source_annotation_score=annotation_score,
            source_annotation_scores=[] if annotation_score is None else [annotation_score],
            source_domains=[source_domain],
            source_semantic_support_review_pending=semantic_support_review_pending,
            source_fact_text=source_fact_text,
            segment_index=segment_index,
            source_fact_texts=[source_fact_text],
            segment_indices=[segment_index],
            context_dependent=context_dependent,
            mapping_candidate_id=candidate_id,
        )
        candidate.source_occurrences = (
            list(source_occurrences)
            if source_occurrences is not None
            else [SourceOccurrence.from_candidate(candidate)]
        )
        return candidate

    return factory


@pytest.fixture
def make_processed_record():
    def factory(
        *,
        character_name: str,
        record_uid: str,
        facts: list[str],
        raw_domain: str = "身份背景",
        annotation_score: int = 3,
        profile_text: str | None = None,
        semantic_support_review_pending: bool = False,
    ) -> dict[str, Any]:
        return {
            "character_profile": profile_text or f"{character_name}的简介",
            "annotation_score": annotation_score,
            "processing_metadata": {
                "normalized_character_name": character_name,
                "record_uid": record_uid,
                "domain_metadata": {"raw_domain": raw_domain},
                "cleaned_profile_facts": list(facts),
                "quality_assessment": {
                    "semantic_support_review_pending": semantic_support_review_pending,
                },
            },
        }

    return factory
```

- [ ] **Step 3: 写 PR1 合同回归测试**

Create `tests/evaluation/characterbench/calibration/test_pr1_contract.py`:

```python
from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext,
    prepare_risk_calibrated_candidates,
)


def test_source_occurrence_contract_is_ready_for_calibration(make_candidate):
    occurrence = make_candidate(segment_index=10).source_occurrences[0]
    assert len(occurrence.canonical_payload()) == 11
    assert occurrence.sort_key()[:3] == (
        occurrence.record_uid,
        10,
        occurrence.raw_fact_text,
    )
    assert occurrence.occurrence_id().startswith("occ:")
    assert len(occurrence.occurrence_id()) == 68


def test_prepare_returns_fully_graded_candidates_with_occurrences(
    make_processed_record,
):
    records = [
        make_processed_record(
            character_name="同名角色",
            record_uid="uid_a",
            facts=["背景甲"],
            profile_text="甲甲甲甲甲甲甲甲",
        ),
        make_processed_record(
            character_name="同名角色",
            record_uid="uid_b",
            facts=["妈妈是李红,他的爸爸是王强"],
            profile_text="乙乙乙乙乙乙乙乙",
        ),
    ]
    context = prepare_risk_calibrated_candidates(records)
    assert isinstance(context, MappingRunContext)
    assert context.all_candidates
    assert all(c.mapping_risk_tier is not None for c in context.all_candidates)
    assert all(c.mapping_candidate_id for c in context.all_candidates)
    assert all(c.source_occurrences for c in context.all_candidates)


def test_calibration_contract_does_not_depend_on_audit_sample_flag(
    make_processed_record,
):
    context = prepare_risk_calibrated_candidates([
        make_processed_record(
            character_name="测试角色",
            record_uid="uid_only",
            facts=["妈妈是李红"],
        )
    ])
    assert context.all_candidates
    assert all(c.audit_sample_selected is False for c in context.all_candidates)
```

- [ ] **Step 4: 创建 package 文件**

Create `evaluation/characterbench/calibration/__init__.py`:

```python
"""A3-MC 人工校准的内存内核心。

PR2 只提供 schema、validator、确定性抽样和 selection-group 构建。
文件写入、公开 manifest 与 completed_decisions 回收分别属于 PR3/PR4。
"""

__all__: list[str] = []
```

- [ ] **Step 5: 运行合同测试并确认未修改上游模块**

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_pr1_contract.py -q
git diff --name-only origin/dev-persona -- \
  evaluation/characterbench/mapping persona_schema
```

Expected: `3 passed`；第二条命令无输出。

- [ ] **Step 6: 提交**

```bash
git add evaluation/characterbench/calibration/__init__.py \
  tests/evaluation/characterbench/calibration/conftest.py \
  tests/evaluation/characterbench/calibration/test_pr1_contract.py
git commit -m "test(characterbench): freeze PR1 contracts for calibration core"
```

---

### Task 2: 实现 calibration schema 与 pending 记录构造

**Files:**
- Create: `evaluation/characterbench/calibration/schema.py`
- Modify: `evaluation/characterbench/calibration/__init__.py`
- Create: `tests/evaluation/characterbench/calibration/test_schema.py`

**Interfaces:**
- Produces: `AnnotationDecision`、`OwnerAnnotation`、`EvidenceAnnotation`、`CorrectedConstraint`、`RuleOutput`、`HumanAnnotation`、`CalibrationRecord`、`source_occurrence_to_dict()`。

- [ ] **Step 1: 写 schema 红灯测试**

Create `tests/evaluation/characterbench/calibration/test_schema.py`:

```python
from dataclasses import FrozenInstanceError

import pytest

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


def test_schema_objects_are_frozen():
    owner = OwnerAnnotation(role="persona", entity_name="测试角色")
    with pytest.raises(FrozenInstanceError):
        owner.role = "other"


def test_owner_and_evidence_local_shape_validation():
    with pytest.raises(ValueError, match="persona 或 other"):
        OwnerAnnotation(role="invalid", entity_name="测试")
    with pytest.raises(ValueError, match="entity_name"):
        OwnerAnnotation(role="persona", entity_name=" ")
    with pytest.raises(ValueError, match="occ:"):
        EvidenceAnnotation(occurrence_id="bad", evidence_span="证据")
    with pytest.raises(ValueError, match="64 位"):
        EvidenceAnnotation(occurrence_id="occ:abcd", evidence_span="证据")


def test_corrected_constraint_has_stable_field_order():
    corrected = CorrectedConstraint(
        "relationship", None, "sibling", "current", "虚构角色乙", None, None, None
    )
    assert list(corrected.to_dict()) == [
        "constraint_type", "subtype", "relation", "status", "subject",
        "value", "topic", "preferred_position",
    ]


def test_rule_output_copies_candidate(make_candidate):
    candidate = make_candidate()
    output = RuleOutput.from_candidate(candidate)
    assert output.mapping_status == candidate.mapping_status
    assert output.occurrence_count == candidate.occurrence_count
```

- [ ] **Step 2: 运行红灯**

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_schema.py -q
```

Expected: `ModuleNotFoundError` for `calibration.schema`。

- [ ] **Step 3: 实现 `schema.py`**

Create `evaluation/characterbench/calibration/schema.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence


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


def source_occurrence_to_dict(occurrence: SourceOccurrence) -> dict[str, object]:
    return {"occurrence_id": occurrence.occurrence_id(), **occurrence.canonical_payload()}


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
```

- [ ] **Step 4: 精确更新 `__init__.py` 并运行测试**

Replace `evaluation/characterbench/calibration/__init__.py` with:

```python
"""A3-MC 人工校准的内存内核心。"""

from .schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
    RuleOutput,
    source_occurrence_to_dict,
)

__all__ = [
    "AnnotationDecision",
    "CalibrationRecord",
    "CorrectedConstraint",
    "EvidenceAnnotation",
    "HumanAnnotation",
    "OwnerAnnotation",
    "RuleOutput",
    "source_occurrence_to_dict",
]
```

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_schema.py -q
```

Expected: `13 passed`。本文件有 11 个测试函数，其中 `test_record_rejects_unknown_batch` 被 `@pytest.mark.parametrize("batch", ["", "Batch 1", "batch3"])` 展开成 3 项，所以 11 - 1 + 3 = 13。

- [ ] **Step 5: AST 检查无文件写入并提交**

```bash
python - <<'PY'
import ast
from pathlib import Path
path = Path("evaluation/characterbench/calibration/schema.py")
tree = ast.parse(path.read_text(encoding="utf-8"))
for node in ast.walk(tree):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        assert node.func.attr not in {"write_text", "write_bytes", "open"}
print("schema.py contains no file-write calls")
PY
git add evaluation/characterbench/calibration/__init__.py \
  evaluation/characterbench/calibration/schema.py \
  tests/evaluation/characterbench/calibration/test_schema.py
git commit -m "feat(characterbench): add A3-MC calibration schema"
```

---

### Task 3: 实现四态 annotation validator 与 occurrence evidence 校验

**Files:**
- Create: `evaluation/characterbench/calibration/validation.py`
- Modify: `evaluation/characterbench/calibration/__init__.py`
- Create: `tests/evaluation/characterbench/calibration/test_validation.py`

**Interfaces:**
- Consumes: Task 2 的全部 schema 类型；`IdentitySubtype`；`ALLOWED_RELATION_TYPES` / `ALLOWED_RELATION_STATUS`。
- Produces: `CalibrationValidationError`、`validate_calibration_record(record) -> list[str]`、`require_valid_calibration_record(record) -> None`。

- [ ] **Step 1: 写完整 validator 红灯测试**

Create `tests/evaluation/characterbench/calibration/test_validation.py`:

```python
from dataclasses import replace

import pytest

from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
    OwnerAnnotation,
)
from evaluation.characterbench.calibration.validation import (
    CalibrationValidationError,
    require_valid_calibration_record,
    validate_calibration_record,
)


def pending_record(make_candidate, **candidate_kwargs):
    return CalibrationRecord.pending_from_candidate(
        make_candidate(**candidate_kwargs), batch="batch1", sampling_reason="测试"
    )


def completed_annotation(record, decision, owner_role="persona", corrected=None, matches=None):
    occurrence = record.source_occurrences[0]
    return HumanAnnotation(
        decision,
        matches,
        OwnerAnnotation(owner_role, record.character_name),
        corrected,
        EvidenceAnnotation(occurrence.occurrence_id(), occurrence.raw_fact_text),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )


def test_pending_record_is_valid(make_candidate):
    assert validate_calibration_record(pending_record(make_candidate)) == []


def test_pending_rejects_any_non_null_human_field(make_candidate):
    record = pending_record(make_candidate)
    invalid = replace(record, annotation=replace(record.annotation, note="不应填写"))
    assert any("全部人工字段必须为 null" in p for p in validate_calibration_record(invalid))


@pytest.mark.parametrize(
    ("candidate_kwargs", "corrected"),
    [
        (
            {},
            CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None),
        ),
        (
            {
                "constraint_type_candidate": "relationship",
                "subtype_candidate": None,
                "relation": "sibling",
                "status": "current",
                "subject": "虚构角色乙",
                "value": None,
                "raw_fact_text": "大哥是虚构角色乙",
                "source_fact_text": "大哥是虚构角色乙",
            },
            CorrectedConstraint("relationship", None, "sibling", "current", "虚构角色乙", None, None, None),
        ),
        (
            {
                "constraint_type_candidate": "value_boundary",
                "subtype_candidate": None,
                "value": None,
                "topic": "承诺",
                "preferred_position": "重视承诺",
                "raw_fact_text": "他重视承诺",
                "source_fact_text": "他重视承诺",
            },
            CorrectedConstraint("value_boundary", None, None, None, None, None, "承诺", "重视承诺"),
        ),
    ],
)
def test_human_confirmed_accepts_three_constraint_types(make_candidate, candidate_kwargs, corrected):
    record = pending_record(make_candidate, **candidate_kwargs)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=True
    )
    assert validate_calibration_record(replace(record, annotation=annotation)) == []


def test_human_confirmed_requires_persona_owner(make_candidate):
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None)
    annotation = completed_annotation(
        record,
        AnnotationDecision.HUMAN_CONFIRMED,
        owner_role="other",
        corrected=corrected,
        matches=True,
    )
    assert any("owner.role 必须是 persona" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_matches_rule_output_must_equal_semantic_comparison(make_candidate):
    record = pending_record(
        make_candidate,
        constraint_type_candidate="relationship",
        subtype_candidate=None,
        relation="parent",
        status="current",
        subject="李红",
        value=None,
        raw_fact_text="妈妈是李红",
        source_fact_text="妈妈是李红",
    )
    corrected = CorrectedConstraint("relationship", None, "sibling", "current", "李红", None, None, None)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=True
    )
    assert any("matches_rule_output" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


@pytest.mark.parametrize("decision", [AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED])
def test_rejected_and_unsupported_require_review_fields(make_candidate, decision):
    record = pending_record(make_candidate)
    annotation = HumanAnnotation(decision, None, None, None, None, None, None, None)
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("owner 必填" in p for p in problems)
    assert any("evidence 必填" in p for p in problems)
    assert any("reviewer 必填" in p for p in problems)
    assert any("review_timestamp 必填" in p for p in problems)


def test_rejected_forbids_corrected_constraint_and_matches(make_candidate):
    record = pending_record(make_candidate)
    corrected = CorrectedConstraint("identity_fact", "personality", None, None, None, "性格开朗", None, None)
    annotation = completed_annotation(
        record, AnnotationDecision.REJECTED, corrected=corrected, matches=False
    )
    problems = validate_calibration_record(replace(record, annotation=annotation))
    assert any("corrected_constraint 必须为 null" in p for p in problems)
    assert any("matches_rule_output 必须为 null" in p for p in problems)


def test_duplicate_occurrence_id_fails_without_first_match_fallback(make_candidate):
    occurrence = make_candidate().source_occurrences[0]
    record = pending_record(make_candidate, source_occurrences=[occurrence, occurrence])
    problems = validate_calibration_record(record)
    assert problems == [
        "当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"
    ]


def test_evidence_must_belong_to_current_candidate(make_candidate):
    record = pending_record(make_candidate)
    foreign = make_candidate(
        source_record_uid="uid_foreign",
        source_fact_text="外部原文",
        raw_fact_text="外部原文",
    ).source_occurrences[0]
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(foreign.occurrence_id(), "外部原文"),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert any("不属于当前候选" in p for p in validate_calibration_record(replace(record, annotation=annotation)))


@pytest.mark.parametrize(("span", "fragment"), [("", "不能为空"), ("不存在的证据", "精确子串")])
def test_evidence_span_is_nonempty_exact_substring(make_candidate, span, fragment):
    record = pending_record(make_candidate)
    occurrence = record.source_occurrences[0]
    annotation = HumanAnnotation(
        AnnotationDecision.REJECTED,
        None,
        OwnerAnnotation("other", "其他实体"),
        None,
        EvidenceAnnotation(occurrence.occurrence_id(), span),
        "reviewer_a",
        "2026-08-01T10:30:00+08:00",
        None,
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


@pytest.mark.parametrize(
    ("corrected", "fragment"),
    [
        (CorrectedConstraint("identity_fact", "bad", None, None, None, "值", None, None), "subtype"),
        (CorrectedConstraint("relationship", None, "bad", "current", "某人", None, None, None), "relation"),
        (CorrectedConstraint("relationship", None, "friend", "bad", "某人", None, None, None), "status"),
        (CorrectedConstraint("value_boundary", None, None, None, None, None, "", "立场"), "topic"),
    ],
)
def test_corrected_constraint_rejects_invalid_shape(make_candidate, corrected, fragment):
    record = pending_record(make_candidate)
    annotation = completed_annotation(
        record, AnnotationDecision.HUMAN_CONFIRMED, corrected=corrected, matches=False
    )
    assert any(fragment in p for p in validate_calibration_record(replace(record, annotation=annotation)))


def test_require_valid_raises_joined_problems(make_candidate):
    record = pending_record(make_candidate)
    invalid = replace(record, annotation=replace(record.annotation, note="不应填写"))
    with pytest.raises(CalibrationValidationError, match="pending"):
        require_valid_calibration_record(invalid)
```

- [ ] **Step 2: 运行红灯**

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_validation.py -q
```

Expected: `ModuleNotFoundError` for `calibration.validation`。

- [ ] **Step 3: 实现 `validation.py`**

Create `evaluation/characterbench/calibration/validation.py`:

```python
from __future__ import annotations

from typing import Optional

from persona_schema import IdentitySubtype
from evaluation.characterbench.mapping.layer1_5_types import (
    ALLOWED_RELATION_STATUS,
    ALLOWED_RELATION_TYPES,
)
from .schema import (
    AnnotationDecision,
    CalibrationRecord,
    CorrectedConstraint,
    EvidenceAnnotation,
    HumanAnnotation,
)


class CalibrationValidationError(ValueError):
    """人工校准记录没有满足冻结 schema。"""


def _nonblank(value: Optional[str]) -> bool:
    return bool(value and value.strip())


def _validate_corrected_constraint(corrected: CorrectedConstraint) -> list[str]:
    problems: list[str] = []
    if corrected.constraint_type not in {"identity_fact", "relationship", "value_boundary"}:
        return ["corrected_constraint.constraint_type 非法"]
    if corrected.constraint_type == "identity_fact":
        if corrected.subtype not in {item.value for item in IdentitySubtype}:
            problems.append("identity_fact.subtype 不在枚举内")
        if not _nonblank(corrected.value):
            problems.append("identity_fact.value 不能为空")
        if any(v is not None for v in (
            corrected.relation, corrected.status, corrected.subject,
            corrected.topic, corrected.preferred_position,
        )):
            problems.append("identity_fact 不得填写其他类型字段")
    elif corrected.constraint_type == "relationship":
        if corrected.relation not in ALLOWED_RELATION_TYPES:
            problems.append("relationship.relation 不在枚举内")
        if corrected.status not in ALLOWED_RELATION_STATUS:
            problems.append("relationship.status 不在枚举内")
        if not _nonblank(corrected.subject):
            problems.append("relationship.subject 不能为空")
        if any(v is not None for v in (
            corrected.subtype, corrected.value, corrected.topic,
            corrected.preferred_position,
        )):
            problems.append("relationship 不得填写其他类型字段")
    else:
        if not _nonblank(corrected.topic):
            problems.append("value_boundary.topic 不能为空")
        if not _nonblank(corrected.preferred_position):
            problems.append("value_boundary.preferred_position 不能为空")
        if any(v is not None for v in (
            corrected.subtype, corrected.relation, corrected.status,
            corrected.subject, corrected.value,
        )):
            problems.append("value_boundary 不得填写其他类型字段")
    return problems


def _validate_evidence(record: CalibrationRecord, evidence: EvidenceAnnotation) -> list[str]:
    occurrence_by_id = {o.occurrence_id(): o for o in record.source_occurrences}
    if len(occurrence_by_id) != len(record.source_occurrences):
        return ["当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"]
    occurrence = occurrence_by_id.get(evidence.occurrence_id)
    if occurrence is None:
        return ["evidence.occurrence_id 不属于当前候选"]
    if not evidence.evidence_span.strip():
        return ["evidence.evidence_span 不能为空"]
    if evidence.evidence_span not in occurrence.source_fact_text:
        return ["evidence.evidence_span 必须是来源原文的精确子串"]
    return []


def _required_review_fields(annotation: HumanAnnotation) -> list[str]:
    problems: list[str] = []
    if annotation.owner is None:
        problems.append("owner 必填")
    if annotation.evidence is None:
        problems.append("evidence 必填")
    if not _nonblank(annotation.reviewer):
        problems.append("reviewer 必填")
    if not _nonblank(annotation.review_timestamp):
        problems.append("review_timestamp 必填")
    return problems


def validate_calibration_record(record: CalibrationRecord) -> list[str]:
    ids = [o.occurrence_id() for o in record.source_occurrences]
    if len(ids) != len(set(ids)):
        return ["当前候选存在重复 occurrence_id，无法唯一定位 evidence；禁止取第一条"]

    annotation = record.annotation
    if annotation.decision is AnnotationDecision.PENDING:
        fields = (
            annotation.matches_rule_output, annotation.owner,
            annotation.corrected_constraint, annotation.evidence,
            annotation.reviewer, annotation.review_timestamp, annotation.note,
        )
        return [] if all(v is None for v in fields) else ["pending 时全部人工字段必须为 null"]

    problems = _required_review_fields(annotation)
    if annotation.evidence is not None:
        problems.extend(_validate_evidence(record, annotation.evidence))

    if annotation.decision is AnnotationDecision.HUMAN_CONFIRMED:
        if annotation.owner is not None and annotation.owner.role != "persona":
            problems.append("human_confirmed 时 owner.role 必须是 persona")
        if annotation.corrected_constraint is None:
            problems.append("human_confirmed 时 corrected_constraint 必填")
        else:
            problems.extend(_validate_corrected_constraint(annotation.corrected_constraint))
        if not isinstance(annotation.matches_rule_output, bool):
            problems.append("human_confirmed 时 matches_rule_output 必须是布尔值")
        elif annotation.corrected_constraint is not None:
            expected = record.rule_output.semantic_tuple() == annotation.corrected_constraint.semantic_tuple()
            if annotation.matches_rule_output != expected:
                problems.append("matches_rule_output 与语义字段比较结果不一致")
    elif annotation.decision in {AnnotationDecision.REJECTED, AnnotationDecision.UNSUPPORTED}:
        if annotation.corrected_constraint is not None:
            problems.append(f"{annotation.decision.value} 时 corrected_constraint 必须为 null")
        if annotation.matches_rule_output is not None:
            problems.append(f"{annotation.decision.value} 时 matches_rule_output 必须为 null")
    else:
        problems.append(f"未知 decision: {annotation.decision!r}")
    return problems


def require_valid_calibration_record(record: CalibrationRecord) -> None:
    problems = validate_calibration_record(record)
    if problems:
        raise CalibrationValidationError("\n".join(problems))
```

- [ ] **Step 4: 精确更新 `__init__.py`**

Add:

```python
from .validation import (
    CalibrationValidationError,
    require_valid_calibration_record,
    validate_calibration_record,
)
```

Add to `__all__`:

```python
"CalibrationValidationError",
"require_valid_calibration_record",
"validate_calibration_record",
```

- [ ] **Step 5: 运行测试并提交**

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_validation.py -q
python -m pytest \
  tests/evaluation/characterbench/mapping/test_layer1_5_types.py::test_empty_evidence_span_is_rejected_not_vacuously_true \
  tests/evaluation/characterbench/mapping/test_layer1_5_types.py::test_fabricated_evidence_span_is_rejected \
  -q
git add evaluation/characterbench/calibration/__init__.py \
  evaluation/characterbench/calibration/validation.py \
  tests/evaluation/characterbench/calibration/test_validation.py
git commit -m "feat(characterbench): validate A3-MC human annotations"
```

Expected: all selected tests pass。

---

### Task 4: 实现确定性语义组抽样原语

**Files:**
- Create: `evaluation/characterbench/calibration/sampling.py`
- Modify: `evaluation/characterbench/calibration/__init__.py`
- Create: `tests/evaluation/characterbench/calibration/test_sampling.py`

**Interfaces:**
- Produces: `SamplingResult`、`one_per_group()`、`two_per_group()`、`one_per_group_then_fill_to()`。

- [ ] **Step 1: 写完整 sampling 红灯测试**

Create `tests/evaluation/characterbench/calibration/test_sampling.py`:

```python
import pytest

from evaluation.characterbench.calibration.sampling import (
    one_per_group,
    one_per_group_then_fill_to,
    two_per_group,
)


def ids(result):
    return [candidate.mapping_candidate_id for candidate in result.selected]


def test_one_per_group_covers_every_group(make_candidate):
    result = one_per_group([
        make_candidate(candidate_id="cand:a:2", relation="parent"),
        make_candidate(candidate_id="cand:a:1", relation="parent"),
        make_candidate(candidate_id="cand:b:1", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:a:1", "cand:b:1"]
    assert result.semantic_group_count == 2
    assert result.second_round_used is False


def test_first_round_prefers_unused_persona(make_candidate):
    result = one_per_group([
        make_candidate(candidate_id="cand:01", persona_id="persona_shared", relation="parent"),
        make_candidate(candidate_id="cand:02", persona_id="persona_shared", relation="sibling"),
        make_candidate(candidate_id="cand:03", persona_id="persona_unique", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:01", "cand:03"]


def test_group_coverage_wins_over_persona_uniqueness(make_candidate):
    result = one_per_group([
        make_candidate(candidate_id="cand:01", persona_id="persona_same", relation="parent"),
        make_candidate(candidate_id="cand:02", persona_id="persona_same", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:01", "cand:02"]


def test_two_per_group_selects_two_each(make_candidate):
    result = two_per_group([
        make_candidate(candidate_id="cand:p1", relation="parent"),
        make_candidate(candidate_id="cand:p2", relation="parent"),
        make_candidate(candidate_id="cand:s1", relation="sibling"),
        make_candidate(candidate_id="cand:s2", relation="sibling"),
    ], group_key=lambda c: c.relation)
    assert ids(result) == ["cand:p1", "cand:s1", "cand:p2", "cand:s2"]
    assert result.second_round_used is True


def test_second_round_uses_remaining_count_then_group_key(make_candidate):
    candidates = [
        *[make_candidate(candidate_id=f"cand:a{i}", relation="a") for i in range(1, 5)],
        *[make_candidate(candidate_id=f"cand:b{i}", relation="b") for i in range(1, 3)],
        *[make_candidate(candidate_id=f"cand:c{i}", relation="c") for i in range(1, 4)],
    ]
    result = one_per_group_then_fill_to(
        candidates, group_key=lambda c: c.relation, target_total=5
    )
    assert ids(result) == ["cand:a1", "cand:b1", "cand:c1", "cand:a2", "cand:c2"]


def test_input_reversal_is_identical(make_candidate):
    candidates = [
        make_candidate(candidate_id="cand:a2", relation="a"),
        make_candidate(candidate_id="cand:a1", relation="a"),
        make_candidate(candidate_id="cand:b2", relation="b"),
        make_candidate(candidate_id="cand:b1", relation="b"),
    ]
    assert ids(two_per_group(candidates, group_key=lambda c: c.relation)) == ids(
        two_per_group(list(reversed(candidates)), group_key=lambda c: c.relation)
    )


def test_used_persona_ids_reset_between_calls(make_candidate):
    candidates = [
        make_candidate(candidate_id="cand:a", persona_id="persona_same", relation="a"),
        make_candidate(candidate_id="cand:b", persona_id="persona_same", relation="b"),
    ]
    assert ids(one_per_group(candidates, group_key=lambda c: c.relation)) == ids(
        one_per_group(candidates, group_key=lambda c: c.relation)
    )


def test_empty_one_and_two_per_group_are_valid_empty_results():
    assert one_per_group([], group_key=lambda c: c.relation).selected == ()
    assert two_per_group([], group_key=lambda c: c.relation).selected == ()


def test_explicit_positive_budget_rejects_empty_pool():
    with pytest.raises(ValueError, match="显式目标"):
        one_per_group_then_fill_to([], group_key=lambda c: c.relation, target_total=10)


def test_duplicate_candidate_ids_are_rejected(make_candidate):
    with pytest.raises(ValueError, match="重复 mapping_candidate_id"):
        one_per_group([
            make_candidate(candidate_id="cand:dup", relation="a"),
            make_candidate(candidate_id="cand:dup", relation="b"),
        ], group_key=lambda c: c.relation)


def test_empty_group_key_is_rejected(make_candidate):
    with pytest.raises(ValueError, match="非空字符串"):
        one_per_group([make_candidate(relation=None)], group_key=lambda c: c.relation)


def test_two_per_group_requires_two_candidates_in_every_group(make_candidate):
    with pytest.raises(ValueError, match="至少需要 2 条"):
        two_per_group([
            make_candidate(candidate_id="cand:a1", relation="a"),
            make_candidate(candidate_id="cand:b1", relation="b"),
            make_candidate(candidate_id="cand:b2", relation="b"),
        ], group_key=lambda c: c.relation)


def test_fill_budget_bounds_are_rejected(make_candidate):
    candidates = [
        make_candidate(candidate_id="cand:a", relation="a"),
        make_candidate(candidate_id="cand:b", relation="b"),
    ]
    with pytest.raises(ValueError, match="不能小于语义组数"):
        one_per_group_then_fill_to(candidates, group_key=lambda c: c.relation, target_total=1)
    with pytest.raises(ValueError, match="不能大于候选池"):
        one_per_group_then_fill_to(candidates, group_key=lambda c: c.relation, target_total=3)
```

- [ ] **Step 2: 运行红灯**

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_sampling.py -q
```

Expected: `ModuleNotFoundError` for `calibration.sampling`。

- [ ] **Step 3: 实现 `sampling.py`**

Create `evaluation/characterbench/calibration/sampling.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate

GroupKey = Callable[[MappingCandidate], str]


@dataclass(frozen=True)
class SamplingResult:
    selected: tuple[MappingCandidate, ...]
    semantic_group_count: int
    second_round_used: bool

    @property
    def selected_unique_persona_count(self) -> int:
        return len({candidate.persona_id for candidate in self.selected})


def _group_candidates(
    candidates: Iterable[MappingCandidate], *, group_key: GroupKey
) -> dict[str, list[MappingCandidate]]:
    grouped: dict[str, list[MappingCandidate]] = {}
    seen_ids: set[str] = set()
    for candidate in candidates:
        candidate_id = candidate.mapping_candidate_id
        if not candidate_id:
            raise ValueError("候选缺少 mapping_candidate_id")
        if candidate_id in seen_ids:
            raise ValueError(f"候选池存在重复 mapping_candidate_id: {candidate_id}")
        seen_ids.add(candidate_id)
        key = group_key(candidate)
        if not isinstance(key, str) or not key:
            raise ValueError("多样性键必须是非空字符串")
        grouped.setdefault(key, []).append(candidate)
    for group in grouped.values():
        group.sort(key=lambda c: c.mapping_candidate_id)
    return {key: grouped[key] for key in sorted(grouped)}


def _first_round(grouped: dict[str, list[MappingCandidate]]) -> list[MappingCandidate]:
    selected: list[MappingCandidate] = []
    used_persona_ids: set[str] = set()
    for key in sorted(grouped):
        remaining = grouped[key]
        chosen_index = next(
            (
                index for index, candidate in enumerate(remaining)
                if candidate.persona_id not in used_persona_ids
            ),
            0,
        )
        candidate = remaining.pop(chosen_index)
        selected.append(candidate)
        used_persona_ids.add(candidate.persona_id)
    return selected


def _fill_to_target(
    grouped: dict[str, list[MappingCandidate]],
    selected: list[MappingCandidate],
    *,
    target_total: int,
) -> None:
    while len(selected) < target_total:
        ordered_keys = sorted(
            (key for key, remaining in grouped.items() if remaining),
            key=lambda key: (-len(grouped[key]), key),
        )
        if not ordered_keys:
            raise ValueError("候选池耗尽，无法达到目标条数")
        for key in ordered_keys:
            if len(selected) >= target_total:
                break
            selected.append(grouped[key].pop(0))


def _sample(
    candidates: Iterable[MappingCandidate],
    *,
    group_key: GroupKey,
    target_total: int,
    minimum_per_group: int,
) -> SamplingResult:
    grouped = _group_candidates(candidates, group_key=group_key)
    if not grouped:
        if target_total == 0:
            return SamplingResult((), 0, False)
        raise ValueError("空候选池无法满足显式目标条数")
    if target_total < len(grouped):
        raise ValueError("target_total 不能小于语义组数")
    pool_size = sum(len(group) for group in grouped.values())
    if target_total > pool_size:
        raise ValueError("target_total 不能大于候选池大小")
    undersized = [key for key, group in grouped.items() if len(group) < minimum_per_group]
    if undersized:
        raise ValueError(f"语义组 {undersized} 每组至少需要 {minimum_per_group} 条候选")
    selected = _first_round(grouped)
    second_round_used = target_total > len(selected)
    _fill_to_target(grouped, selected, target_total=target_total)
    return SamplingResult(tuple(selected), len(grouped), second_round_used)


def one_per_group(
    candidates: Iterable[MappingCandidate], *, group_key: GroupKey
) -> SamplingResult:
    candidate_list = list(candidates)
    group_count = len(_group_candidates(candidate_list, group_key=group_key))
    return _sample(
        candidate_list,
        group_key=group_key,
        target_total=group_count,
        minimum_per_group=1,
    )


def two_per_group(
    candidates: Iterable[MappingCandidate], *, group_key: GroupKey
) -> SamplingResult:
    candidate_list = list(candidates)
    group_count = len(_group_candidates(candidate_list, group_key=group_key))
    return _sample(
        candidate_list,
        group_key=group_key,
        target_total=group_count * 2,
        minimum_per_group=2,
    )


def one_per_group_then_fill_to(
    candidates: Iterable[MappingCandidate],
    *,
    group_key: GroupKey,
    target_total: int,
) -> SamplingResult:
    return _sample(
        list(candidates),
        group_key=group_key,
        target_total=target_total,
        minimum_per_group=1,
    )
```

- [ ] **Step 4: 做红绿变异验证**

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_sampling.py -q
```

临时把 `_fill_to_target()` 的排序改成 `key=lambda key: key`，单独运行 `test_second_round_uses_remaining_count_then_group_key`，必须失败；还原后必须通过。

- [ ] **Step 5: 精确更新 `__init__.py` 并提交**

Add:

```python
from .sampling import (
    SamplingResult,
    one_per_group,
    one_per_group_then_fill_to,
    two_per_group,
)
```

Add to `__all__`:

```python
"SamplingResult",
"one_per_group",
"one_per_group_then_fill_to",
"two_per_group",
```

```bash
git add evaluation/characterbench/calibration/__init__.py \
  evaluation/characterbench/calibration/sampling.py \
  tests/evaluation/characterbench/calibration/test_sampling.py
git commit -m "feat(characterbench): add deterministic calibration sampling"
```

---

### Task 5: 实现七个 selection group 与 Batch 1/2 内存构建

**Files:**
- Create: `evaluation/characterbench/calibration/build_calibration_set.py`
- Modify: `evaluation/characterbench/calibration/__init__.py`
- Create: `tests/evaluation/characterbench/calibration/test_build_calibration_set.py`

**Interfaces:**
- Consumes: `prepare_risk_calibrated_candidates()`、`auto_mapped_audit_pool()`、Task 2 schema、Task 4 sampling。
- Produces: `SelectionGroup`、`CalibrationCoreBuild`、`build_calibration_core(records)`、`assert_calibration_core_invariants(build)`。

- [ ] **Step 1: 写 synthetic context 和完整红灯测试**

Create `tests/evaluation/characterbench/calibration/test_build_calibration_set.py`:

```python
from dataclasses import replace

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    SELECTION_GROUP_ORDER,
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
    build_calibration_core,
)
from evaluation.characterbench.mapping.run_layer1 import MappingRunContext


def synthetic_context(make_candidate, reverse=False):
    candidates = [
        make_candidate(
            candidate_id="cand:mr0:context",
            persona_id="persona_context",
            mapping_risk_tier="MR0",
            mapping_risk_flags=["context_dependent"],
            context_dependent=True,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
        ),
        make_candidate(
            candidate_id="cand:mr0:persona",
            persona_id="persona_collision",
            mapping_risk_tier="MR0",
            mapping_risk_flags=["persona_resolution_pending"],
            persona_resolution_pending=True,
        ),
        make_candidate(
            candidate_id="cand:mr1:parent",
            persona_id="persona_mr1_a",
            mapping_risk_tier="MR1",
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
        ),
        make_candidate(
            candidate_id="cand:mr1:sibling",
            persona_id="persona_mr1_b",
            mapping_risk_tier="MR1",
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="sibling",
            status="current",
            subject="乙",
            value=None,
        ),
        make_candidate(candidate_id="cand:mr2:a", source_domain="domain_a", mapping_risk_tier="MR2", constraint_type_candidate="unknown", subtype_candidate=None, value=None),
        make_candidate(candidate_id="cand:mr2:b", source_domain="domain_b", mapping_risk_tier="MR2", constraint_type_candidate="unknown", subtype_candidate=None, value=None),
        make_candidate(candidate_id="cand:mr3:bg1", mapping_risk_tier="MR3", subtype_candidate="background"),
        make_candidate(candidate_id="cand:mr3:bg2", mapping_risk_tier="MR3", subtype_candidate="background"),
        make_candidate(candidate_id="cand:mr3:int1", mapping_risk_tier="MR3", subtype_candidate="interest"),
        make_candidate(candidate_id="cand:mr3:int2", mapping_risk_tier="MR3", subtype_candidate="interest"),
    ]
    for index in range(1, 7):
        candidates.append(make_candidate(
            candidate_id=f"cand:mr4:a{index}",
            persona_id=f"persona_mr4_a_{index}",
            source_domain="domain_a",
            mapping_risk_tier="MR4",
            constraint_type_candidate="value_boundary",
            subtype_candidate=None,
            value=None,
            topic="topic",
            preferred_position="position",
        ))
    for index in range(1, 5):
        candidates.append(make_candidate(
            candidate_id=f"cand:mr4:b{index}",
            persona_id=f"persona_mr4_b_{index}",
            source_domain="domain_b",
            mapping_risk_tier="MR4",
            constraint_type_candidate="value_boundary",
            subtype_candidate=None,
            value=None,
            topic="topic",
            preferred_position="position",
        ))
    candidates.extend([
        make_candidate(
            candidate_id="cand:auto:parent",
            persona_id="persona_auto_a",
            mapping_risk_tier="MR5",
            mapping_status="auto_mapped",
            mapping_confidence=0.9,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="parent",
            status="current",
            subject="甲",
            value=None,
        ),
        make_candidate(
            candidate_id="cand:auto:sibling",
            persona_id="persona_auto_b",
            mapping_risk_tier="MR5",
            mapping_status="auto_mapped",
            mapping_confidence=0.9,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="sibling",
            status="current",
            subject="乙",
            value=None,
        ),
        make_candidate(
            candidate_id="cand:auto:mr0",
            persona_id="persona_auto_mr0",
            mapping_risk_tier="MR0",
            mapping_status="auto_mapped",
            mapping_confidence=0.9,
            mapping_risk_flags=["context_dependent"],
            context_dependent=True,
            constraint_type_candidate="relationship",
            subtype_candidate=None,
            relation="friend",
            status="current",
            subject="丙",
            value=None,
        ),
    ])
    if reverse:
        candidates.reverse()
    grouped = {}
    for candidate in candidates:
        grouped.setdefault(candidate.persona_id, []).append(candidate)
    return MappingRunContext(grouped, candidates, {}, {"persona_collision"})


def patch_context(monkeypatch, context):
    monkeypatch.setattr(
        "evaluation.characterbench.calibration.build_calibration_set.prepare_risk_calibrated_candidates",
        lambda records: context,
    )


def test_build_creates_exactly_seven_groups_in_fixed_order(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert isinstance(build, CalibrationCoreBuild)
    assert tuple(group.name for group in build.selection_groups) == SELECTION_GROUP_ORDER


def test_mr0_is_fully_covered_once(make_candidate, monkeypatch):
    context = synthetic_context(make_candidate)
    patch_context(monkeypatch, context)
    build = build_calibration_core([])
    all_mr0 = {c.mapping_candidate_id for c in context.all_candidates if c.mapping_risk_tier == "MR0"}
    batch1 = set(build.group("batch1_context_dependent").candidate_ids)
    batch2_core = set(build.group("batch2_persona_resolution_pending").candidate_ids)
    assert batch1 | batch2_core == all_mr0
    assert not (batch1 & batch2_core)


def test_selection_rules_and_mr4_budget(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert build.group("batch2_mr1").selected_count == 2
    assert build.group("batch2_mr2").selected_count == 2
    assert build.group("batch2_mr3").selected_count == 4
    assert build.group("batch2_mr3").second_round_used is True
    assert build.group("batch2_mr4").selected_count == 10
    assert build.group("batch2_mr4").second_round_used is True
    assert build.group("auto_control").selected_count == 2


def test_auto_control_excludes_mr0_auto_candidate(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert set(build.group("auto_control").candidate_ids) == {
        "cand:auto:parent", "cand:auto:sibling"
    }


def test_groups_are_pairwise_disjoint(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    seen = set()
    for group in build.selection_groups:
        assert not (seen & set(group.candidate_ids))
        seen |= set(group.candidate_ids)


def test_records_are_pending_and_order_is_deterministic(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate, reverse=False))
    forward = build_calibration_core([])
    patch_context(monkeypatch, synthetic_context(make_candidate, reverse=True))
    backward = build_calibration_core([])
    assert all(r.annotation.decision.value == "pending" for r in forward.all_records)
    assert [r.mapping_candidate_id for r in forward.all_records] == [
        r.mapping_candidate_id for r in backward.all_records
    ]


def test_invariant_checker_rejects_cross_group_duplicate(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    first, second = build.selection_groups[:2]
    corrupted = replace(
        build,
        selection_groups=(
            first,
            replace(second, candidates=second.candidates + (first.candidates[0],)),
            *build.selection_groups[2:],
        ),
    )
    with pytest.raises(AssertionError, match="两两不重叠"):
        assert_calibration_core_invariants(corrupted)


def test_empty_optional_mr2_layer_produces_empty_group(make_candidate, monkeypatch):
    context = synthetic_context(make_candidate)
    context.all_candidates[:] = [c for c in context.all_candidates if c.mapping_risk_tier != "MR2"]
    context.grouped_candidates.clear()
    for candidate in context.all_candidates:
        context.grouped_candidates.setdefault(candidate.persona_id, []).append(candidate)
    patch_context(monkeypatch, context)
    group = build_calibration_core([]).group("batch2_mr2")
    assert (group.population_count, group.semantic_group_count, group.selected_count) == (0, 0, 0)


def test_mr4_population_below_explicit_budget_is_error(make_candidate, monkeypatch):
    context = synthetic_context(make_candidate)
    mr4_seen = 0
    kept = []
    for candidate in context.all_candidates:
        if candidate.mapping_risk_tier == "MR4":
            mr4_seen += 1
            if mr4_seen > 9:
                continue
        kept.append(candidate)
    context.all_candidates[:] = kept
    context.grouped_candidates.clear()
    for candidate in kept:
        context.grouped_candidates.setdefault(candidate.persona_id, []).append(candidate)
    patch_context(monkeypatch, context)
    with pytest.raises(ValueError, match="不能大于候选池"):
        build_calibration_core([])


def test_production_builder_does_not_require_real_fixed_counts(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    build = build_calibration_core([])
    assert len(build.all_records) != 149
```

- [ ] **Step 2: 运行红灯**

```bash
python -m pytest tests/evaluation/characterbench/calibration/test_build_calibration_set.py -q
```

Expected: `ModuleNotFoundError` for `calibration.build_calibration_set`。

- [ ] **Step 3: 实现 `build_calibration_set.py`**

Create `evaluation/characterbench/calibration/build_calibration_set.py`:

```python
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any, Optional

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext,
    auto_mapped_audit_pool,
    prepare_risk_calibrated_candidates,
)
from .sampling import (
    SamplingResult,
    one_per_group,
    one_per_group_then_fill_to,
    two_per_group,
)
from .schema import CalibrationRecord

SELECTION_GROUP_ORDER = (
    "batch1_context_dependent",
    "batch2_persona_resolution_pending",
    "batch2_mr1",
    "batch2_mr2",
    "batch2_mr3",
    "batch2_mr4",
    "auto_control",
)

_SAMPLING_REASONS = {
    "batch1_context_dependent": "context_dependent 全覆盖",
    "batch2_persona_resolution_pending": "persona_resolution_pending 剩余全覆盖",
    "batch2_mr1": "MR1 relation one_per_group",
    "batch2_mr2": "MR2 source_domain one_per_group",
    "batch2_mr3": "MR3 subtype_candidate two_per_group",
    "batch2_mr4": "MR4 source_domain one_per_group_then_fill_to(10)",
    "auto_control": "auto_mapped relation one_per_group",
}


@dataclass(frozen=True)
class SelectionGroup:
    name: str
    batch: str
    diversity_key: Optional[str]
    target_rule: str
    population_count: int
    semantic_group_count: Optional[int]
    candidates: tuple[MappingCandidate, ...]
    second_round_used: bool

    @property
    def candidate_ids(self) -> tuple[str, ...]:
        return tuple(c.mapping_candidate_id for c in self.candidates)

    @property
    def selected_count(self) -> int:
        return len(self.candidates)

    @property
    def selected_unique_persona_count(self) -> int:
        return len({c.persona_id for c in self.candidates})


@dataclass(frozen=True)
class CalibrationCoreBuild:
    context: MappingRunContext
    selection_groups: tuple[SelectionGroup, ...]
    batch1_records: tuple[CalibrationRecord, ...]
    batch2_records: tuple[CalibrationRecord, ...]

    def group(self, name: str) -> SelectionGroup:
        matches = [g for g in self.selection_groups if g.name == name]
        if len(matches) != 1:
            raise KeyError(f"selection group 不唯一或不存在: {name}")
        return matches[0]

    @property
    def all_records(self) -> tuple[CalibrationRecord, ...]:
        return self.batch1_records + self.batch2_records


def _full_group(name: str, batch: str, target_rule: str, candidates: list[MappingCandidate]) -> SelectionGroup:
    ordered = tuple(sorted(candidates, key=lambda c: c.mapping_candidate_id))
    return SelectionGroup(name, batch, None, target_rule, len(candidates), None, ordered, False)


def _sampled_group(
    name: str,
    batch: str,
    diversity_key: str,
    target_rule: str,
    population: list[MappingCandidate],
    result: SamplingResult,
) -> SelectionGroup:
    return SelectionGroup(
        name, batch, diversity_key, target_rule, len(population),
        result.semantic_group_count, result.selected, result.second_round_used,
    )


def _records_for_group(group: SelectionGroup) -> tuple[CalibrationRecord, ...]:
    return tuple(
        CalibrationRecord.pending_from_candidate(
            candidate,
            batch=group.batch,
            sampling_reason=_SAMPLING_REASONS[group.name],
        )
        for candidate in group.candidates
    )


def build_calibration_core(records: list[dict[str, Any]]) -> CalibrationCoreBuild:
    context = prepare_risk_calibrated_candidates(records)
    candidates = list(context.all_candidates)
    all_mr0_ids = {
        c.mapping_candidate_id for c in candidates if c.mapping_risk_tier == "MR0"
    }
    batch1_pool = [c for c in candidates if c.context_dependent]
    batch2_mr0_pool = [
        c for c in candidates
        if c.persona_resolution_pending and not c.context_dependent
    ]
    mr1_pool = [c for c in candidates if c.mapping_risk_tier == "MR1"]
    mr2_pool = [c for c in candidates if c.mapping_risk_tier == "MR2"]
    mr3_pool = [c for c in candidates if c.mapping_risk_tier == "MR3"]
    mr4_pool = [c for c in candidates if c.mapping_risk_tier == "MR4"]
    auto_pool = [
        c for c in auto_mapped_audit_pool(candidates)
        if c.mapping_candidate_id not in all_mr0_ids
    ]

    groups = (
        _full_group("batch1_context_dependent", "batch1", "all", batch1_pool),
        _full_group(
            "batch2_persona_resolution_pending",
            "batch2",
            "all_remaining_mr0",
            batch2_mr0_pool,
        ),
        _sampled_group(
            "batch2_mr1", "batch2", "relation", "one_per_group", mr1_pool,
            one_per_group(mr1_pool, group_key=lambda c: c.relation),
        ),
        _sampled_group(
            "batch2_mr2", "batch2", "source_domain", "one_per_group", mr2_pool,
            one_per_group(mr2_pool, group_key=lambda c: c.source_domain),
        ),
        _sampled_group(
            "batch2_mr3", "batch2", "subtype_candidate", "two_per_group", mr3_pool,
            two_per_group(mr3_pool, group_key=lambda c: c.subtype_candidate),
        ),
        _sampled_group(
            "batch2_mr4", "batch2", "source_domain",
            "one_per_group_then_fill_to(10)", mr4_pool,
            one_per_group_then_fill_to(
                mr4_pool, group_key=lambda c: c.source_domain, target_total=10
            ),
        ),
        _sampled_group(
            "auto_control", "batch2", "relation", "one_per_group", auto_pool,
            one_per_group(auto_pool, group_key=lambda c: c.relation),
        ),
    )
    build = CalibrationCoreBuild(
        context,
        groups,
        _records_for_group(groups[0]),
        tuple(record for group in groups[1:] for record in _records_for_group(group)),
    )
    assert_calibration_core_invariants(build)
    return build


def assert_calibration_core_invariants(build: CalibrationCoreBuild) -> None:
    if tuple(g.name for g in build.selection_groups) != SELECTION_GROUP_ORDER:
        raise AssertionError("selection group 顺序或集合不符合冻结合同")
    candidates = build.context.all_candidates
    all_mr0_ids = {c.mapping_candidate_id for c in candidates if c.mapping_risk_tier == "MR0"}
    context_ids = {c.mapping_candidate_id for c in candidates if c.context_dependent}
    pending_ids = {c.mapping_candidate_id for c in candidates if c.persona_resolution_pending}
    batch1_ids = set(build.group("batch1_context_dependent").candidate_ids)
    batch2_core_ids = set(build.group("batch2_persona_resolution_pending").candidate_ids)
    if batch1_ids != context_ids:
        raise AssertionError("batch1 必须等于全部 context_dependent")
    if batch1_ids | batch2_core_ids != all_mr0_ids:
        raise AssertionError("两个 MR0 组必须覆盖全部 MR0")
    if batch1_ids & batch2_core_ids:
        raise AssertionError("两个 MR0 组不得重叠")
    if batch2_core_ids != pending_ids - context_ids:
        raise AssertionError("Batch 2 core 必须等于 pending - context")
    for first, second in itertools.combinations(build.selection_groups, 2):
        overlap = set(first.candidate_ids) & set(second.candidate_ids)
        if overlap:
            raise AssertionError(
                f"全部 selection group 必须两两不重叠: {first.name}/{second.name}/{sorted(overlap)}"
            )
    audit_ids = {c.mapping_candidate_id for c in auto_mapped_audit_pool(candidates)}
    auto_ids = set(build.group("auto_control").candidate_ids)
    if not auto_ids <= audit_ids - all_mr0_ids:
        raise AssertionError("auto_control 必须来自完整 audit pool 并排除 MR0")
    record_ids = [r.mapping_candidate_id for r in build.all_records]
    group_ids = [cid for group in build.selection_groups for cid in group.candidate_ids]
    if record_ids != group_ids:
        raise AssertionError("记录顺序必须与 selection group 顺序一致")
    if len(record_ids) != len(set(record_ids)):
        raise AssertionError("校准记录 candidate ID 不得重复")
```

- [ ] **Step 4: 精确更新 `__init__.py`**

Add:

```python
from .build_calibration_set import (
    SELECTION_GROUP_ORDER,
    CalibrationCoreBuild,
    SelectionGroup,
    assert_calibration_core_invariants,
    build_calibration_core,
)
```

Add to `__all__`:

```python
"SELECTION_GROUP_ORDER",
"CalibrationCoreBuild",
"SelectionGroup",
"assert_calibration_core_invariants",
"build_calibration_core",
```

- [ ] **Step 5: 运行全套与边界门禁**

```bash
python -m pytest tests/evaluation/characterbench/calibration/ -q
python -m pytest tests/ persona_schema/ -q
python -m compileall -q .
python - <<'PY'
import ast
from pathlib import Path
# 同时拦 x.open() 这类 Attribute 调用和裸 open() 这类 Name 调用。
# 只查 Attribute 会让 open("batch1.json", "w") 整个溜过去——而
# build_calibration_set.py 正是唯一可能写批次文件的模块，这道门禁必须能拦住它。
_BANNED = {"write_text", "write_bytes", "write", "open"}
for path in sorted(Path("evaluation/characterbench/calibration").glob("*.py")):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = (node.func.attr if isinstance(node.func, ast.Attribute)
                else node.func.id if isinstance(node.func, ast.Name) else None)
        assert name not in _BANNED, f"{path}: {name}"
print("PR2 file-output boundary verified")
PY
git diff --name-only origin/dev-persona -- \
  evaluation/characterbench/mapping persona_schema
git diff --check
```

Expected: pytest 0 failed；compileall exit=0；输出 `PR2 file-output boundary verified`；上游模块 diff 无输出；`git diff --check` exit=0。

- [ ] **Step 6: 提交**

```bash
git add evaluation/characterbench/calibration/__init__.py \
  evaluation/characterbench/calibration/build_calibration_set.py \
  tests/evaluation/characterbench/calibration/test_build_calibration_set.py
git commit -m "feat(characterbench): build in-memory A3-MC calibration groups"
```

---

## Whole-Branch Review Gate

完成 Task 5 及每一轮最终审查修复后，重新运行：

```bash
git status --short
python -m pytest tests/ persona_schema/ -q
python -m compileall -q .
git diff --name-only origin/dev-persona -- \
  evaluation/characterbench/mapping persona_schema
git diff --check
git diff --stat origin/dev-persona...HEAD
git diff --name-only origin/dev-persona...HEAD
```

Required outcomes:

```text
working tree clean
pytest: 0 failed
compileall: exit=0
mapping/persona_schema diff: empty
git diff --check: exit=0
```

允许的生产路径只有：

```text
evaluation/characterbench/calibration/__init__.py
evaluation/characterbench/calibration/schema.py
evaluation/characterbench/calibration/validation.py
evaluation/characterbench/calibration/sampling.py
evaluation/characterbench/calibration/build_calibration_set.py
```

允许的其他路径只有：

```text
tests/evaluation/characterbench/calibration/
docs/superpowers/plans/2026-07-26-a3-mc-pr2-calibration-core.md
docs/characterbench/a3_mc_calibration_design.md
```

设计文档在名单里，是因为它记录的正是 PR2 要实现的那些设计决定，必须与实现同步。

> **rebase 修订：** 原文此处写的是「改它的两个提交（`8fc297e` / `e7673f6`）是本分支最前面的两个提交……由本 PR 一并带上，不重写历史」。这段已经不成立——#29 rebase 到 `dev-persona@3294aff` 时**这两个提交被丢弃了**。它们写于三轮口径同步之前，会把 dev-persona 已合入的 `source_*` 字段语义、PR1–PR4 划分、阶段性覆盖语义和 `private_batch_bundle_sha256` 一并打回旧版。设计文档的当前修改是在 rebase 之后重新落到本分支的，只保留了 dev-persona 尚不具备的那一条论据（`_slugify_persona_id` 逐字保留 CJK 角色名，故公开 candidate ID 等于公开角色名单）。

不得出现 `data/`、manifest、README、CLI、workflow 或 completed-decisions 代码。

## Self-Review Checklist

- [ ] 计划正好五个任务，每个任务有独立可审查交付。
- [ ] 没有任务写 batch 或 manifest。
- [ ] 所有业务构建都调用 `prepare_risk_calibrated_candidates()`。
- [ ] evidence 只含 `occurrence_id + evidence_span`。
- [ ] duplicate occurrence ID 只在候选内判错；无全局唯一断言。
- [ ] 无“第一条匹配”兜底。
- [ ] `used_persona_ids` 在 `_first_round()` 内创建，每次抽样重置。
- [ ] MR4 是唯一显式预算；空 MR4 池或不足 10 条必须报错。
- [ ] 内部不变量使用原始 candidate ID。
- [ ] 生产代码不含固定真实数据计数。
- [ ] Tasks 2-5 的函数名与签名一致。
- [ ] 全文无 `TBD`、`TODO`、未定义 helper 或省略的生产代码。

## Execution Handoff

计划文件提交后先由用户审阅，不立即实现。

执行方式：

1. **Subagent-Driven（推荐）**：每个 Task 派一个全新 implementer，完成后分别做 spec compliance 和 code quality review，再进入下一 Task。
2. **Inline Execution**：使用 `superpowers:executing-plans`，分批执行并在检查点停下。
