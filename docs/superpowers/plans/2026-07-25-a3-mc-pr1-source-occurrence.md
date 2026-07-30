# A3-MC PR1：SourceOccurrence 与共享映射链 实施计划

## 执行状态与环境修订（2026-07-30）

**本计划已执行完毕，是执行记录，不是待执行指令。**

对应的 PR #28 已于 2026-07-29 合并进 `dev-persona`（合并提交 `3294aff`）。下文 Task 1–5 的逐步指令只反映 2026-07-25 当时的实现路径，**不得重新执行**；当前合同以 #28 的最终 diff 和 `docs/characterbench/a3_mc_calibration_design.md` 为准。

本次修订只改三件会误导执行者的事实，不重写实施轨迹：

- **分支名**：原文三处写作 `feature/issue-24-calibration-set`，#28 实际使用的是 `feature/issue-24-pr1-source-occurrence`。这一处尤其危险——`feature/issue-24-calibration-set` 是一个**真实存在**的分支（本地与远端都有），所以 Task 1 的分支守卫会静默通过，然后把 PR1 的工作提交到错误分支上，而不是响亮地失败。已改为实际分支名。
- **pytest 参数的故障归因**：原文把 `[WinError 5] 拒绝访问` 归给「OneDrive 中文路径」，实测不成立，已拆开重写（见 Global Constraints）。
- **agentic 抬头**：改为明确禁止重跑。

同一处 pytest 归因错误也存在于 PR2 计划 `docs/superpowers/plans/2026-07-26-a3-mc-pr2-calibration-core.md`，已在 PR #29 中一并修正，两份计划表述保持一致。

---

> **For agentic workers:** 本计划已完成执行（见上方「执行状态与环境修订」），**不要重新执行任何 Task**。历史执行方式为 superpowers:subagent-driven-development 或 superpowers:executing-plans 逐任务实现，步骤使用 checkbox (`- [ ]`) 语法跟踪。

**Goal:** 让 `MappingCandidate` 在内存中保留去重前每个来源的完整快照，并把「映射 → persona 同名冲突标记 → 风险定级」这条链抽成 `run_layer1` 与后续校准 builder 共用的单一实现，全过程不改变 A3-L1 主产物的任何字节。

**Architecture:** 新增 `mapping/source_occurrence.py` 存放 `SourceOccurrence` 数据结构；`MappingCandidate` 增加一个 `source_occurrences` 字段，由 `_dedup()` 在做保守聚合**之前**填充，并在 `to_dict()` 中显式 `pop` 掉，使其不进入 JSON/CSV 产物；`run_layer1.py` 抽出 `prepare_risk_calibrated_candidates()` 返回 `MappingRunContext`，`run()` 改为调用它。

**Tech Stack:** Python 3.13（项目 uv venv）、dataclasses、pytest。无新增第三方依赖。

## Global Constraints

- **Python 解释器一律用项目 uv 环境**：`.venv/Scripts/python.exe`。不新建环境、不额外下载 Python。
- **跑 pytest 必须带** `--basetemp=.pytest_tmp -p no:cacheprovider`，跑完删除 `.pytest_tmp`。两个参数各治一件互不相干的事，都是环境问题，不要为此改代码：
  - `--basetemp=.pytest_tmp`——不带它时 pytest 默认 basetemp 是 `C:\Users\<user>\AppData\Local\Temp\pytest-of-<user>`，本机上该目录不可枚举，pytest 在 `os.scandir()` 处直接抛 `PermissionError: [WinError 5] 拒绝访问`，所有使用 `tmp_path` 的测试集体 ERROR。**这条与 OneDrive 和中文路径无关**，默认 temp 根本不在 OneDrive 下。
  - `-p no:cacheprovider`——阻止 `.pytest_cache/` 写进 OneDrive 同步的仓库目录。不带它不会报错，属于卫生要求。
- **不得改动**：A3-L1 抽取规则、`dedup_key()`、`_stable_candidate_id()`、`mapping_status` 判定逻辑、`layer1_candidates.json` / `.csv` 的字段集合。
- **不得改动**：`verify_release_csv.py` 的 `_AUDIT_FILE`、审计记录中的 `reviewer_type`、`audits/layer1_v4_14/` 下任何文件。
- **模块依赖单向**：`calibration.* → mapping.*` 允许，`mapping.* → calibration.*` 禁止。本 PR 不创建 `calibration/` 目录。
- **固定输入基线**（`input_sha256 = e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f`）：候选 1899、auto_mapped 34、needs_review 1865、`MR0=92 MR1=247 MR2=994 MR3=472 MR4=60 MR5=34`、occurrence 分布 `{1: 1820, 2: 79}`。本 PR 后这些数字必须一字不变。
- 设计依据：`docs/characterbench/a3_mc_calibration_design.md` 第 4、5 节。
- 分支：`feature/issue-24-pr1-source-occurrence`。

---

### Task 1: 冻结变更前的主产物基线

本 PR 的核心承诺是「主产物一个字节都不变」。必须在动任何代码之前把基线固定下来，否则改完无从比对。

**Files:**
- Create: `/tmp/claude-1000/-mnt-c-Users-ning-OneDrive-------------------------/2c48e174-b6ae-47e5-a198-766e2003301a/scratchpad/pr1_baseline.txt`（临时文件，不进仓库）

**Interfaces:**
- Consumes: 无
- Produces: `pr1_baseline.txt`，供 Task 6 比对

- [ ] **Step 1: 确认工作区干净且在正确分支**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
git status --porcelain
git rev-parse --abbrev-ref HEAD
```

Expected: `git status` 无输出；分支为 `feature/issue-24-pr1-source-occurrence`。若不干净，先停下来处理。

- [ ] **Step 2: 生成变更前主产物并记录哈希与字段集合**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
cat > _tmp_baseline.py <<'PYEOF'
import hashlib, json, tempfile
from pathlib import Path
from evaluation.characterbench.mapping.run_layer1 import run

with tempfile.TemporaryDirectory() as t:
    out = Path(t) / "o"
    summary = run(Path("data/characterbench/processed/all_processed_records.json"), out)
    lines = []
    for name in ("layer1_candidates.json", "layer1_candidates.csv", "layer1_summary.json"):
        digest = hashlib.sha256((out / name).read_bytes()).hexdigest()
        lines.append(f"{name} {digest}")
    cand = json.loads((out / "layer1_candidates.json").read_text(encoding="utf-8"))
    lines.append("fieldnames " + ",".join(cand[0].keys()))
    lines.append("candidate_count " + str(len(cand)))
    lines.append("candidate_ids_sha256 " + hashlib.sha256(
        "\n".join(c["mapping_candidate_id"] for c in cand).encode()).hexdigest())
    lines.append("tier_counts " + json.dumps(summary["mapping_risk_tier_counts"], sort_keys=True))
    lines.append("flag_counts " + json.dumps(summary["mapping_risk_flag_counts"], sort_keys=True))
print("\n".join(lines))
PYEOF
.venv/Scripts/python.exe _tmp_baseline.py > "/tmp/claude-1000/-mnt-c-Users-ning-OneDrive-------------------------/2c48e174-b6ae-47e5-a198-766e2003301a/scratchpad/pr1_baseline.txt"
rm -f _tmp_baseline.py
cat "/tmp/claude-1000/-mnt-c-Users-ning-OneDrive-------------------------/2c48e174-b6ae-47e5-a198-766e2003301a/scratchpad/pr1_baseline.txt"
```

Expected: 输出 7 行，含三个产物文件的 sha256、字段名列表、`candidate_count 1899`、candidate ID 列表哈希、以及两组计数。确认 `tier_counts` 是 `{"MR0": 92, "MR1": 247, "MR2": 994, "MR3": 472, "MR4": 60, "MR5": 34}`。

- [ ] **Step 3: 确认工作区仍然干净**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
git status --porcelain
```

Expected: 无输出（`_tmp_baseline.py` 已删除）。本任务不产生提交。

---

### Task 2: SourceOccurrence 数据结构

**Files:**
- Create: `evaluation/characterbench/mapping/source_occurrence.py`
- Test: `tests/evaluation/characterbench/mapping/test_source_occurrence.py`

**Interfaces:**
- Consumes: `MappingCandidate`（仅类型标注，运行时不导入，避免循环）
- Produces:
  - `SourceOccurrence`：frozen dataclass，11 个字段，顺序为 `record_uid: str`、`source_domain: str`、`annotation_score: Optional[int]`、`semantic_support_review_pending: bool`、`source_fact_text: str`、`segment_index: int`、`raw_fact_text: str`、`mapping_method: str`、`mapping_confidence: float`、`mapping_status: str`、`context_dependent: bool`
  - `SourceOccurrence.from_candidate(c: MappingCandidate) -> SourceOccurrence`（classmethod）
  - `SourceOccurrence.sort_key(self) -> tuple[str, int, str]`，返回 `(record_uid, segment_index, raw_fact_text)`

- [ ] **Step 1: 写失败的测试**

创建 `tests/evaluation/characterbench/mapping/test_source_occurrence.py`：

```python
"""
SourceOccurrence 测试。

这个结构存在的唯一理由：_dedup() 把同一逻辑候选的多个来源聚合成代表候选时，
五个扁平列表各自去重排序，来源之间的对应关系就丢了。它必须在聚合之前捕获，
且排序与输入顺序无关。
"""
import dataclasses
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.characterbench.mapping.layer1_mapper import MappingCandidate
from evaluation.characterbench.mapping.source_occurrence import SourceOccurrence


def _candidate(**overrides) -> MappingCandidate:
    base = dict(
        persona_id="persona_test_abc123",
        character_name="测试角色",
        source_record_uid="uid_001",
        source_domain="身份背景",
        raw_fact_text="妈妈是李红",
        constraint_type_candidate="relationship",
        mapping_method="content_keyword_match",
        mapping_confidence=0.75,
        mapping_status="needs_review",
        mapping_reason="测试用候选",
    )
    base.update(overrides)
    return MappingCandidate(**base)


def test_from_candidate_copies_all_eleven_fields():
    c = _candidate(
        source_record_uid="uid_a",
        source_domain="社会关系",
        source_annotation_score=2,
        source_semantic_support_review_pending=True,
        source_fact_text="妈妈是李红,他的爸爸是王强",
        segment_index=1,
        raw_fact_text="他的爸爸是王强",
        mapping_method="fallback_default",
        mapping_confidence=0.3,
        mapping_status="needs_review",
        context_dependent=True,
    )

    o = SourceOccurrence.from_candidate(c)

    assert o.record_uid == "uid_a"
    assert o.source_domain == "社会关系"
    assert o.annotation_score == 2
    assert o.semantic_support_review_pending is True
    assert o.source_fact_text == "妈妈是李红,他的爸爸是王强"
    assert o.segment_index == 1
    assert o.raw_fact_text == "他的爸爸是王强"
    assert o.mapping_method == "fallback_default"
    assert o.mapping_confidence == 0.3
    assert o.mapping_status == "needs_review"
    assert o.context_dependent is True


def test_annotation_score_none_is_preserved_not_defaulted():
    """没有 annotation score 的来源必须保持 None，不能被填成 0——
    CharacterBench 里分数越低越严重，0 会被下游读成"最严重"。"""
    o = SourceOccurrence.from_candidate(_candidate(source_annotation_score=None))

    assert o.annotation_score is None


def test_sort_key_is_record_uid_then_segment_then_text():
    o = SourceOccurrence.from_candidate(
        _candidate(source_record_uid="uid_z", segment_index=3, raw_fact_text="文本")
    )

    assert o.sort_key() == ("uid_z", 3, "文本")


def test_sorting_is_independent_of_construction_order():
    a = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_a", segment_index=0))
    b = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_b", segment_index=0))
    c = SourceOccurrence.from_candidate(_candidate(source_record_uid="uid_a", segment_index=1))

    forward = sorted([a, b, c], key=lambda o: o.sort_key())
    backward = sorted([c, b, a], key=lambda o: o.sort_key())

    assert forward == backward
    assert [o.sort_key() for o in forward] == [("uid_a", 0, "妈妈是李红"),
                                                ("uid_a", 1, "妈妈是李红"),
                                                ("uid_b", 0, "妈妈是李红")]


def test_is_frozen():
    """来源快照是历史事实，不该被下游改写。"""
    o = SourceOccurrence.from_candidate(_candidate())

    with pytest.raises(dataclasses.FrozenInstanceError):
        o.record_uid = "uid_changed"
```

- [ ] **Step 2: 运行测试确认失败**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/evaluation/characterbench/mapping/test_source_occurrence.py -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

Expected: FAIL，`ModuleNotFoundError: No module named 'evaluation.characterbench.mapping.source_occurrence'`

- [ ] **Step 3: 写实现**

创建 `evaluation/characterbench/mapping/source_occurrence.py`：

```python
"""
evaluation.characterbench.mapping.source_occurrence

去重前每一个来源的快照。

_dedup()把同一逻辑候选的多个来源聚合成代表候选时，五个扁平列表
（source_record_uids / source_domains / source_fact_texts / segment_indices /
source_annotation_scores）各自去重排序，来源之间的对应关系就丢了——看得出
"有哪些值"，看不出哪个record_uid配哪段原文、哪个片段位置、哪个
context_dependent状态。人工判断owner时这个对应关系是必需的。

这个模块只放数据结构，不依赖calibration。依赖方向单向：
    calibration.schema -> mapping.source_occurrence      允许
    mapping.*          -> calibration.*                   禁止

见 docs/characterbench/a3_mc_calibration_design.md 第4节。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # 只为类型标注，运行时不导入，避免与layer1_mapper循环
    from .layer1_mapper import MappingCandidate


@dataclass(frozen=True)
class SourceOccurrence:
    """一条候选的单个来源在聚合之前的样子。

    frozen是有意的：这是历史事实的快照，不该被下游改写。
    """

    record_uid: str
    source_domain: str
    annotation_score: Optional[int]
    semantic_support_review_pending: bool
    source_fact_text: str
    segment_index: int
    raw_fact_text: str
    mapping_method: str
    mapping_confidence: float
    mapping_status: str
    context_dependent: bool

    @classmethod
    def from_candidate(cls, c: "MappingCandidate") -> "SourceOccurrence":
        """必须在_dedup()做保守聚合之前调用。

        聚合会把代表候选的mapping_confidence/mapping_status/context_dependent
        改成整组最差的值；聚合之后再快照，就会把合并结论错误地写回单来源记录，
        这个字段最主要的用途（定位是哪个来源导致了降级）也就没了。
        """
        return cls(
            record_uid=c.source_record_uid,
            source_domain=c.source_domain,
            annotation_score=c.source_annotation_score,
            semantic_support_review_pending=c.source_semantic_support_review_pending,
            source_fact_text=c.source_fact_text,
            segment_index=c.segment_index,
            raw_fact_text=c.raw_fact_text,
            mapping_method=c.mapping_method,
            mapping_confidence=c.mapping_confidence,
            mapping_status=c.mapping_status,
            context_dependent=c.context_dependent,
        )

    def sort_key(self) -> tuple[str, int, str]:
        """确定性排序键。同一批来源无论以什么顺序进来，排完必须一样，
        否则校准批次文件会随输入顺序变化。"""
        return (self.record_uid, self.segment_index, self.raw_fact_text)
```

- [ ] **Step 4: 运行测试确认通过**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/evaluation/characterbench/mapping/test_source_occurrence.py -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

Expected: `5 passed`

- [ ] **Step 5: 提交**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
git add evaluation/characterbench/mapping/source_occurrence.py tests/evaluation/characterbench/mapping/test_source_occurrence.py
git commit -m "feat(characterbench): 新增 SourceOccurrence 来源快照结构 (#24)

去重前每个来源的11字段快照，frozen dataclass。排序键
(record_uid, segment_index, raw_fact_text) 保证与输入顺序无关。

只放数据结构，不依赖calibration——依赖方向单向，
calibration.schema -> mapping.source_occurrence 允许，反向禁止。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 3: MappingCandidate 增加字段并在 to_dict() 中排除

**Files:**
- Modify: `evaluation/characterbench/mapping/layer1_mapper.py`（dataclass 字段区、`to_dict()` 约在 164-168 行）
- Test: `tests/evaluation/characterbench/mapping/test_source_occurrence.py`（追加）

**Interfaces:**
- Consumes: `SourceOccurrence`（Task 2）
- Produces: `MappingCandidate.source_occurrences: list[SourceOccurrence]`，默认 `[]`，`repr=False`、`compare=False`；`to_dict()` 输出中**不含**该键

- [ ] **Step 1: 写失败的测试**

在 `tests/evaluation/characterbench/mapping/test_source_occurrence.py` 末尾追加：

```python
# ---------- 字段不得污染 A3-L1 主产物 ----------

_EXPECTED_TO_DICT_KEYS = {
    "persona_id", "character_name", "source_record_uid", "source_domain",
    "raw_fact_text", "constraint_type_candidate", "mapping_method",
    "mapping_confidence", "mapping_status", "mapping_reason",
    "mapping_risk_tier", "mapping_risk_reason", "mapping_risk_flags",
    "subtype_candidate", "value", "subject", "relation", "status", "topic",
    "preferred_position", "occurrence_count", "source_record_uids",
    "persona_resolution_pending", "source_annotation_score",
    "source_annotation_scores", "source_domains",
    "source_semantic_support_review_pending", "audit_sample_selected",
    "source_fact_text", "segment_index", "source_fact_texts",
    "segment_indices", "context_dependent", "mapping_candidate_id",
}


def test_candidate_has_source_occurrences_field_defaulting_to_empty():
    c = _candidate()

    assert c.source_occurrences == []


def test_to_dict_excludes_source_occurrences():
    """95.8% 的候选只有一个 occurrence，序列化等于把顶层字段逐字复制一遍，
    会让 candidates.json 涨 33%；而且它一进 to_dict() 就会连带改 CSV 列、
    产物 SHA 和 v4.15 manifest 基线。to_dict() 用的是 dict(self.__dict__)，
    所以必须显式 pop，不能只靠"不去写它"。"""
    c = _candidate()
    c.source_occurrences = [SourceOccurrence.from_candidate(_candidate())]

    d = c.to_dict()

    assert "source_occurrences" not in d


def test_to_dict_field_set_is_unchanged():
    """A3-L1 主产物字段集合是对外契约，PR1 不得增删任何一个键。"""
    c = _candidate()

    assert set(c.to_dict().keys()) == _EXPECTED_TO_DICT_KEYS


def test_source_occurrences_does_not_participate_in_equality():
    """compare=False：来源快照是追溯信息，不是候选身份的一部分。"""
    a = _candidate()
    b = _candidate()
    b.source_occurrences = [SourceOccurrence.from_candidate(_candidate())]

    assert a == b


def test_source_occurrences_does_not_participate_in_dedup_key():
    c = _candidate()
    key_before = c.dedup_key()
    c.source_occurrences = [SourceOccurrence.from_candidate(_candidate())]

    assert c.dedup_key() == key_before
```

- [ ] **Step 2: 运行测试确认失败**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/evaluation/characterbench/mapping/test_source_occurrence.py -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

Expected: FAIL。`test_candidate_has_source_occurrences_field_defaulting_to_empty` 报 `AttributeError: 'MappingCandidate' object has no attribute 'source_occurrences'`。

> 若 `test_to_dict_field_set_is_unchanged` 也失败，说明 `_EXPECTED_TO_DICT_KEYS` 与当前实现不符——那是这份计划写错了，不是代码错了。以实际 `to_dict()` 的键为准更新常量后再继续。

- [ ] **Step 3: 加字段**

在 `evaluation/characterbench/mapping/layer1_mapper.py` 顶部 import 区加入：

```python
from .source_occurrence import SourceOccurrence
```

在 `MappingCandidate` 的 `context_dependent: bool = False` 之后、`mapping_candidate_id` 之前插入：

```python
    # A3-MC（#24）内部字段：去重前每个来源的完整快照，由_dedup()在保守聚合
    # 之前填充。刻意不进to_dict()——见下方to_dict()和
    # docs/characterbench/a3_mc_calibration_design.md 4.2。
    # compare=False：来源快照是追溯信息，不是候选身份的一部分。
    source_occurrences: list[SourceOccurrence] = field(
        default_factory=list, repr=False, compare=False,
    )
```

- [ ] **Step 4: 改 to_dict()**

把 `to_dict()` 改成：

```python
    def to_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        # A3-MC内部字段，只在内存里给校准builder用，不进A3-L1产物。
        # 这里用的是dict(self.__dict__)，新增字段会自动混进来，所以必须显式
        # pop——1820/1899(95.8%)的候选只有一个occurrence，序列化等于把顶层
        # 字段逐字复制一遍，candidates.json会涨33%，还会连带改CSV列、产物
        # SHA和v4.15 manifest基线。
        d.pop("source_occurrences", None)
        d["source_record_uids"] = list(self.source_record_uids)
        d["mapping_risk_flags"] = list(self.mapping_risk_flags)
        return d
```

- [ ] **Step 5: 运行测试确认通过**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/evaluation/characterbench/mapping/ -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

Expected: `98 passed`（原 88 + Task 2 的 5 + 本任务的 5）

- [ ] **Step 6: 提交**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
git add evaluation/characterbench/mapping/layer1_mapper.py tests/evaluation/characterbench/mapping/test_source_occurrence.py
git commit -m "feat(characterbench): MappingCandidate 增加 source_occurrences 内部字段 (#24)

字段只驻留内存，to_dict() 显式 pop 掉——序列化用的是
dict(self.__dict__)，新增字段会自动混进产物，光"不去写它"不够。

1820/1899(95.8%) 的候选只有单个 occurrence，全量序列化等于把顶层字段
逐字复制一遍，candidates.json 会涨 33%，还会连带改 CSV 列、产物 SHA
和 v4.15 manifest 基线。

compare=False：来源快照是追溯信息，不参与候选身份。测试钉住 to_dict()
的字段集合不变。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 4: _dedup() 在保守聚合之前捕获来源

**Files:**
- Modify: `evaluation/characterbench/mapping/layer1_mapper.py`（`_dedup()`，约 486 行起）
- Test: `tests/evaluation/characterbench/mapping/test_source_occurrence.py`（追加）

**Interfaces:**
- Consumes: `SourceOccurrence.from_candidate()`、`SourceOccurrence.sort_key()`（Task 2）；`MappingCandidate.source_occurrences`（Task 3）
- Produces: `_dedup()` 返回的每个代表候选，其 `source_occurrences` 已按 `sort_key()` 排序且长度等于 `occurrence_count`

- [ ] **Step 1: 写失败的测试**

在 `tests/evaluation/characterbench/mapping/test_source_occurrence.py` 末尾追加：

```python
# ---------- _dedup() 必须在保守聚合之前捕获 ----------

from evaluation.characterbench.mapping.layer1_mapper import _dedup


def _pair_sharing_one_dedup_key():
    """两条会被判成同一逻辑候选的来源：一条干净的 auto_mapped，
    一条跨分句指代的 needs_review。保守聚合会把代表候选降级。"""
    clean = _candidate(
        source_record_uid="uid_a", source_domain="身份背景",
        source_fact_text="妈妈是李红", segment_index=0, raw_fact_text="妈妈是李红",
        mapping_confidence=0.9, mapping_status="auto_mapped",
        context_dependent=False, relation="parent", subject="李红",
    )
    risky = _candidate(
        source_record_uid="uid_b", source_domain="社会关系",
        source_fact_text="张三很好,他的妈妈是李红", segment_index=1,
        raw_fact_text="他的妈妈是李红",
        mapping_confidence=0.6, mapping_status="needs_review",
        context_dependent=True, relation="parent", subject="李红",
    )
    return clean, risky


def test_occurrences_capture_pre_aggregation_state():
    """核心回归：保守聚合会把代表候选降级成 needs_review / context_dependent，
    但两条 occurrence 必须各自保留自己原本的状态。如果在聚合之后才快照，
    两条都会变成聚合后的值，"是哪个来源导致降级"就再也查不出来了。"""
    clean, risky = _pair_sharing_one_dedup_key()

    result = _dedup([clean, risky])

    assert len(result) == 1
    rep = result[0]
    assert rep.mapping_status == "needs_review"      # 代表候选已被降级
    assert rep.context_dependent is True

    by_uid = {o.record_uid: o for o in rep.source_occurrences}
    assert by_uid["uid_a"].mapping_status == "auto_mapped"     # 来源保持原状
    assert by_uid["uid_a"].context_dependent is False
    assert by_uid["uid_a"].mapping_confidence == 0.9
    assert by_uid["uid_b"].mapping_status == "needs_review"
    assert by_uid["uid_b"].context_dependent is True


def test_degrading_source_is_locatable():
    """标注人要能直接指出是哪个来源拖低了结论。"""
    clean, risky = _pair_sharing_one_dedup_key()

    rep = _dedup([clean, risky])[0]
    culprits = [o.record_uid for o in rep.source_occurrences if o.context_dependent]

    assert culprits == ["uid_b"]


def test_occurrences_are_sorted_independent_of_input_order():
    clean, risky = _pair_sharing_one_dedup_key()
    forward = _dedup([clean, risky])[0]
    clean2, risky2 = _pair_sharing_one_dedup_key()
    backward = _dedup([risky2, clean2])[0]

    assert [o.sort_key() for o in forward.source_occurrences] == \
           [o.sort_key() for o in backward.source_occurrences]
    assert [o.record_uid for o in forward.source_occurrences] == ["uid_a", "uid_b"]


def test_occurrence_count_matches_occurrences_length():
    clean, risky = _pair_sharing_one_dedup_key()

    rep = _dedup([clean, risky])[0]

    assert rep.occurrence_count == len(rep.source_occurrences) == 2


def test_five_flat_lists_are_projections_of_occurrences():
    """五个扁平列表必须能由 source_occurrences 完全推导。固定输入下实测
    1899 条零不一致，这里把它固化成通用不变量。"""
    clean, risky = _pair_sharing_one_dedup_key()
    clean.source_annotation_score = 4
    risky.source_annotation_score = 2

    rep = _dedup([clean, risky])[0]
    occ = rep.source_occurrences

    assert sorted({o.record_uid for o in occ}) == rep.source_record_uids
    assert sorted({o.source_domain for o in occ}) == rep.source_domains
    assert sorted({o.segment_index for o in occ}) == rep.segment_indices
    assert sorted({o.source_fact_text for o in occ if o.source_fact_text}) == rep.source_fact_texts
    assert sorted({o.annotation_score for o in occ
                   if o.annotation_score is not None}) == rep.source_annotation_scores


def test_single_source_candidate_gets_one_occurrence():
    c = _candidate()

    rep = _dedup([c])[0]

    assert len(rep.source_occurrences) == 1
    assert rep.source_occurrences[0].record_uid == "uid_001"
```

- [ ] **Step 2: 运行测试确认失败**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/evaluation/characterbench/mapping/test_source_occurrence.py -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

Expected: 6 个新测试 FAIL，`source_occurrences` 为空列表（`_dedup()` 还没填）。

- [ ] **Step 3: 改 _dedup()**

在 `_dedup()` 的 `for key, group in groups.items():` 循环体最开头、`representative = min(...)` **之前**插入捕获，并把结果挂到代表候选上。改完循环开头应为：

```python
    for key, group in groups.items():
        # 必须在任何聚合之前快照。下面的保守聚合会把代表候选的
        # mapping_confidence/mapping_status/context_dependent改成整组最差的值，
        # 聚合之后再快照就会把合并结论错误地写回单来源记录，
        # "是哪个来源导致降级"也就查不出来了。
        occurrences = sorted(
            (SourceOccurrence.from_candidate(c) for c in group),
            key=lambda o: o.sort_key(),
        )

        representative = min(group, key=lambda c: c.source_record_uid)
        representative.source_occurrences = occurrences
        representative.occurrence_count = len(group)
```

其余部分保持不变。

- [ ] **Step 4: 运行测试确认通过**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/evaluation/characterbench/mapping/ -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

Expected: `104 passed`

- [ ] **Step 5: 验证真实数据上的 occurrence 分布**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
cat > _tmp_occ_check.py <<'PYEOF'
import json
from collections import Counter
from pathlib import Path
from evaluation.characterbench.mapping.layer1_mapper import map_dataset

records = json.loads(Path("data/characterbench/processed/all_processed_records.json").read_text(encoding="utf-8"))
grouped = map_dataset(records)
allc = [c for v in grouped.values() for c in v]
dist = Counter(len(c.source_occurrences) for c in allc)
print("occurrence 分布 =", dict(sorted(dist.items())))
print("occurrence_count 与列表长度一致:", all(c.occurrence_count == len(c.source_occurrences) for c in allc))
bad = [c.mapping_candidate_id for c in allc
       if sorted({o.record_uid for o in c.source_occurrences}) != c.source_record_uids]
print("投影不一致的候选数 =", len(bad))
PYEOF
.venv/Scripts/python.exe _tmp_occ_check.py; rm -f _tmp_occ_check.py
```

Expected:
```
occurrence 分布 = {1: 1820, 2: 79}
occurrence_count 与列表长度一致: True
投影不一致的候选数 = 0
```

与设计文档 §4.2 的实测基线一致。任何偏差都要停下来查清楚再继续。

- [ ] **Step 6: 提交**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
git add evaluation/characterbench/mapping/layer1_mapper.py tests/evaluation/characterbench/mapping/test_source_occurrence.py
git commit -m "feat(characterbench): _dedup() 在保守聚合前捕获来源快照 (#24)

捕获必须发生在 representative 被改写之前。保守聚合会把代表候选的
confidence/status/context_dependent 降到整组最差值，聚合后再快照
就会把合并结论错误地写回单来源记录，"是哪个来源导致降级"也就查不
出来了——而那正是这个字段存在的主要理由。

测试覆盖：聚合前状态保留、降级来源可定位、排序与输入顺序无关、
occurrence_count 与列表长度一致、五个扁平列表可由 occurrences 完全
投影得到。

真实数据核对：occurrence 分布 {1: 1820, 2: 79}，投影零不一致，
与设计文档 4.2 的基线相同。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 5: 抽出共享映射链

**Files:**
- Modify: `evaluation/characterbench/mapping/run_layer1.py`（`run()`，约 132-155 行）
- Test: `tests/evaluation/characterbench/mapping/test_run_layer1_determinism.py`（追加）

**Interfaces:**
- Consumes: `map_dataset()`、`apply_mapping_risk()`、`validate_mapping_risk_assignment()`、`_detect_persona_name_collisions()`
- Produces:
  - `MappingRunContext`：dataclass，字段 `grouped_candidates: dict[str, list[MappingCandidate]]`、`all_candidates: list[MappingCandidate]`、`collision_report: dict[str, Any]`、`pending_persona_ids: set[str]`
  - `prepare_risk_calibrated_candidates(records: list[dict[str, Any]]) -> MappingRunContext`
  - 两者都从 `evaluation.characterbench.mapping.run_layer1` 导出，PR2 的 calibration builder 由此导入

- [ ] **Step 1: 写失败的测试**

在 `tests/evaluation/characterbench/mapping/test_run_layer1_determinism.py` 末尾追加：

```python
# ---------- 共享映射链 ----------

from evaluation.characterbench.mapping.run_layer1 import (
    MappingRunContext, prepare_risk_calibrated_candidates,
)


def test_prepare_returns_fully_graded_candidates():
    """校准 builder 拿到的候选必须已经定级完成，不需要自己再补一遍。"""
    ctx = prepare_risk_calibrated_candidates(_both_risk_flags_dataset())

    assert isinstance(ctx, MappingRunContext)
    assert ctx.all_candidates
    assert all(c.mapping_risk_tier is not None for c in ctx.all_candidates)
    assert all(c.source_occurrences for c in ctx.all_candidates)


def test_prepare_propagates_persona_resolution_pending():
    ctx = prepare_risk_calibrated_candidates(_both_risk_flags_dataset())

    assert ctx.pending_persona_ids
    for pid in ctx.pending_persona_ids:
        assert all(c.persona_resolution_pending for c in ctx.grouped_candidates[pid])


def test_run_and_prepare_produce_identical_mr_sets(tmp_path):
    """#19：run_layer1 和 calibration builder 必须走同一条链。两边各写一份的话，
    persona 冲突阈值或传播方式一调整，MR0 集合就会悄悄分叉，而没有任何现有
    检查会发现。"""
    records = _both_risk_flags_dataset()
    input_path = tmp_path / "in.json"
    input_path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")

    summary = run(input_path, tmp_path / "out")
    ctx = prepare_risk_calibrated_candidates(records)

    from collections import Counter
    ctx_tiers = Counter(c.mapping_risk_tier for c in ctx.all_candidates)
    assert dict(ctx_tiers) == summary["mapping_risk_tier_counts"]

    ctx_flags = {
        "persona_resolution_pending": sum(1 for c in ctx.all_candidates if c.persona_resolution_pending),
        "context_dependent": sum(1 for c in ctx.all_candidates if c.context_dependent),
        "both": sum(1 for c in ctx.all_candidates
                    if c.persona_resolution_pending and c.context_dependent),
    }
    assert ctx_flags == summary["mapping_risk_flag_counts"]


def test_prepare_is_order_independent():
    forward = prepare_risk_calibrated_candidates(_both_risk_flags_dataset())
    backward = prepare_risk_calibrated_candidates(list(reversed(_both_risk_flags_dataset())))

    assert sorted(c.mapping_candidate_id for c in forward.all_candidates) == \
           sorted(c.mapping_candidate_id for c in backward.all_candidates)
    assert forward.pending_persona_ids == backward.pending_persona_ids
```

- [ ] **Step 2: 运行测试确认失败**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/evaluation/characterbench/mapping/test_run_layer1_determinism.py -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
```

Expected: FAIL，`ImportError: cannot import name 'MappingRunContext'`

- [ ] **Step 3: 写实现**

在 `run_layer1.py` 顶部 import 区补上 `dataclass`：

```python
from dataclasses import dataclass
```

在 `def run(...)` **之前**插入：

```python
@dataclass
class MappingRunContext:
    """一次映射链运行的完整结果。run()和校准builder共用。"""

    grouped_candidates: dict[str, list[MappingCandidate]]
    all_candidates: list[MappingCandidate]
    collision_report: dict[str, Any]
    pending_persona_ids: set[str]


def prepare_risk_calibrated_candidates(records: list[dict[str, Any]]) -> MappingRunContext:
    """映射 -> persona同名冲突标记 -> 风险定级。

    抽出来是因为run()和A3-MC校准builder都要走这条链。两边各写一份的话，
    persona冲突阈值或传播方式一调整，很容易出现
        run_layer1的MR0集合 != calibration builder的MR0集合
    而这种不一致不会被任何现有检查发现——两边各自都"自洽"。

    只重构编排，不改抽取规则和候选ID。
    """
    grouped = map_dataset(records)  # 已经去重，candidate_id已经是顺序无关的稳定ID

    # ---- persona同名冲突：先判定，再传播成候选级别的pending标记 ----
    collision_report = _detect_persona_name_collisions(records)
    pending_names = {item["character_name"] for item in collision_report["profiles_needing_merge_review"]}
    # persona_id是名字+hash生成的，同名的两条record会产出同一个persona_id，
    # 所以按名字判定出的pending状态可以直接对应到persona_id粒度
    pending_persona_ids = {
        pid for pid, candidates in grouped.items()
        if candidates and candidates[0].character_name in pending_names
    }
    for pid in pending_persona_ids:
        for c in grouped[pid]:
            c.persona_resolution_pending = True

    apply_mapping_risk(grouped)  # 依赖上面的pending标记，所以放在标记之后调用

    all_candidates = [c for candidates in grouped.values() for c in candidates]
    # 定级必须在这里就完成，下游（写文件、抽样、校准集）都不再补
    validate_mapping_risk_assignment(all_candidates)

    return MappingRunContext(
        grouped_candidates=grouped,
        all_candidates=all_candidates,
        collision_report=collision_report,
        pending_persona_ids=pending_persona_ids,
    )
```

- [ ] **Step 4: 改 run() 调用共享函数**

把 `run()` 开头从 `records = json.loads(...)` 到 `validate_mapping_risk_assignment(all_candidates)` 这一整段替换为：

```python
def run(input_path: Path, output_dir: Path) -> dict[str, Any]:
    records = json.loads(input_path.read_text(encoding="utf-8"))
    ctx = prepare_risk_calibrated_candidates(records)
    grouped = ctx.grouped_candidates
    all_candidates = ctx.all_candidates
    collision_report = ctx.collision_report
    pending_persona_ids = ctx.pending_persona_ids

    _prepare_output_dir(output_dir)
```

其后从 `# ---- 审计抽样 ...` 开始的代码保持原样不动。

- [ ] **Step 5: 运行全部测试确认通过**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m pytest tests/ persona_schema/ -q --basetemp=.pytest_tmp -p no:cacheprovider; rm -rf .pytest_tmp
.venv/Scripts/python.exe -m compileall -q . > /dev/null 2>&1; echo "compileall exit=$?"
```

Expected: `127 passed`（原 107 + Task 2 的 5 + Task 3 的 5 + Task 4 的 6 + 本任务的 4），`compileall exit=0`

- [ ] **Step 6: 提交**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
git add evaluation/characterbench/mapping/run_layer1.py tests/evaluation/characterbench/mapping/test_run_layer1_determinism.py
git commit -m "refactor(characterbench): 抽出 prepare_risk_calibrated_candidates 共享映射链 (#24)

run() 和后续 A3-MC 校准 builder 都要走"映射 -> persona 同名冲突标记
-> 风险定级"这条链。两边各写一份的话，冲突阈值或传播方式一调整就会
出现 run_layer1 的 MR0 集合 != builder 的 MR0 集合，而两边各自都"自洽"，
没有任何现有检查会发现。

只重构编排，不改抽取规则和候选 ID。run() 的行为完全不变。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 6: 固定输入回归与发布门禁

PR1 的核心承诺是「主产物一个字节都不变」。这一步用 Task 1 冻结的基线做实证。

**Files:**
- 无代码改动，仅验证

**Interfaces:**
- Consumes: `pr1_baseline.txt`（Task 1）
- Produces: 无

- [ ] **Step 1: 重新生成主产物并与基线逐项比对**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
cat > _tmp_after.py <<'PYEOF'
import hashlib, json, tempfile
from pathlib import Path
from evaluation.characterbench.mapping.run_layer1 import run

with tempfile.TemporaryDirectory() as t:
    out = Path(t) / "o"
    summary = run(Path("data/characterbench/processed/all_processed_records.json"), out)
    lines = []
    for name in ("layer1_candidates.json", "layer1_candidates.csv", "layer1_summary.json"):
        digest = hashlib.sha256((out / name).read_bytes()).hexdigest()
        lines.append(f"{name} {digest}")
    cand = json.loads((out / "layer1_candidates.json").read_text(encoding="utf-8"))
    lines.append("fieldnames " + ",".join(cand[0].keys()))
    lines.append("candidate_count " + str(len(cand)))
    lines.append("candidate_ids_sha256 " + hashlib.sha256(
        "\n".join(c["mapping_candidate_id"] for c in cand).encode()).hexdigest())
    lines.append("tier_counts " + json.dumps(summary["mapping_risk_tier_counts"], sort_keys=True))
    lines.append("flag_counts " + json.dumps(summary["mapping_risk_flag_counts"], sort_keys=True))
print("\n".join(lines))
PYEOF
.venv/Scripts/python.exe _tmp_after.py > _tmp_after.txt
rm -f _tmp_after.py
diff "/tmp/claude-1000/-mnt-c-Users-ning-OneDrive-------------------------/2c48e174-b6ae-47e5-a198-766e2003301a/scratchpad/pr1_baseline.txt" _tmp_after.txt && echo "主产物完全一致" || echo "存在差异，见上"
rm -f _tmp_after.txt
```

Expected: `主产物完全一致`，`diff` 无输出。

若出现差异，**停止并排查**——最可能的原因是 `to_dict()` 的 `pop` 漏了，或 `source_occurrences` 混进了 CSV 的 `fieldnames`（后者由 `candidates_json[0].keys()` 派生）。

- [ ] **Step 2: 跑真实固定输入的发布门禁**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
.venv/Scripts/python.exe -m evaluation.characterbench.mapping.verify_release_csv \
  data/characterbench/processed/all_processed_records.json \
  --audit-file evaluation/characterbench/audits/layer1_v4_14/auto_mapped_audit.json
echo "release_gate_exit=$?"
```

Expected: `release_gate_exit=0`，输出「发布前校验全部通过」。这同时覆盖了 CSV 列表字段可解析、全量 auto_mapped 审计门禁、正序/倒序字节级一致三项。

- [ ] **Step 3: 核对 v4.15 manifest 仍然成立**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
cat > _tmp_manifest_check.py <<'PYEOF'
import json, tempfile
from pathlib import Path
from evaluation.characterbench.mapping.run_layer1 import run

M = json.loads(Path("evaluation/characterbench/audits/layer1_v4_15/manifest.json").read_text(encoding="utf-8"))
audit = json.loads(Path("evaluation/characterbench/audits/layer1_v4_14/auto_mapped_audit.json").read_text(encoding="utf-8"))
with tempfile.TemporaryDirectory() as t:
    out = Path(t) / "o"
    s = run(Path("data/characterbench/processed/all_processed_records.json"), out)
    cands = json.loads((out / "layer1_candidates.json").read_text(encoding="utf-8"))

auto_ids = sorted(c["mapping_candidate_id"] for c in cands if c["mapping_status"] == "auto_mapped")
checks = [
    ("total_candidates", s["total_candidates_after_dedup"], M["total_candidates"]),
    ("auto_mapped", s["mapping_status_counts"]["auto_mapped"], M["auto_mapped"]),
    ("needs_review", s["mapping_status_counts"]["needs_review"], M["needs_review"]),
    ("tier_counts", s["mapping_risk_tier_counts"], M["mapping_risk_tier_counts"]),
    ("flag_counts", s["mapping_risk_flag_counts"], M["mapping_risk_flag_counts"]),
    ("audit_pool_size", s["audit_sampling"]["audit_pool_size"], M["auto_mapped_audit_pool_size"]),
    ("candidate_ids", auto_ids, sorted(r["mapping_candidate_id"] for r in audit)),
]
ok = True
for name, actual, expected in checks:
    same = actual == expected
    ok &= same
    shown = actual if name != "candidate_ids" else f"{len(actual)} ids"
    print(f"[{'OK ' if same else 'MISMATCH'}] {name}: {shown}")
print("\n全部一致" if ok else "\n存在不一致")
PYEOF
.venv/Scripts/python.exe _tmp_manifest_check.py; rm -f _tmp_manifest_check.py
```

Expected: 7 项全部 `OK`，末行 `全部一致`。

- [ ] **Step 4: 确认工作区干净并推送**

```bash
cd "/mnt/c/Users/ning/OneDrive/桌面/项目开发/数字人_人设一致性与对话策略管理"
git status --porcelain
git push origin feature/issue-24-pr1-source-occurrence
```

Expected: `git status` 无输出（三个 `_tmp_*.py` 均已删除）；推送成功。

---

## 完成标准

PR1 全部完成时应满足：

```text
pytest tests/ persona_schema/ -q              127 passed
compileall -q .                               exit=0
verify_release_csv 真实固定输入                exit=0
主产物 diff vs 基线                            完全一致
v4.15 manifest 7 项核对                        全部一致
真实数据 occurrence 分布                       {1: 1820, 2: 79}
```

覆盖设计文档第 9 节测试要求的 #1 #2 #4 #5 #6 #7 #8 #9 #19。

## 不在 PR1 范围

- `calibration/` 目录下任何文件（PR2）
- 抽样算法与 selection group（PR2）
- 公开 manifest 生成（PR3）
- `completed_decisions.json` 校验（PR4）
- `SourceOccurrence` 的序列化（PR2 用 `dataclasses.asdict()`，本 PR 不加 `to_dict()`）
