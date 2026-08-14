# B2-A 严格整数 inventory（`#68`，`2026-08-15` 冻结）

本表**不是手工清单**。它是两级机械派生的固化结果，且由
`tests/…/test_strict_int_closure.py::test_case_table_equals_mechanical_closure`
与活对象图逐一比对——新增或删除一个严格整数位而不同步本表，直接转红。

```
第一层  scope closure     root = CalibrationCoreBuild（A3-MC release trust boundary 的入参）
                          沿字段注解 + 当前对象图传递可达 → 11 个结构类型
第二层  strict-int 发现   每个可达类型 → dataclasses.fields() + get_type_hints()
                          → int / Optional[int] → 8 个位置
```

派生口径：`typing.get_type_hints()` 而非 `field.type`——`from __future__ import
annotations` 下后者是字符串，`is int` 恒为假，门会静默失效。

## 命题

```
进入 A3-MC release trust boundary 的 CalibrationCoreBuild 当前对象图中，
机械可达的全部 int / Optional[int] 位置必须满足 exact-int；
任何非法当前状态都不能跨过该边界。
```

**这不是**「所有 dataclass 的直接构造都拒绝 bool」。`MappingCandidate(occurrence_count=True)`
现在仍能作为普通 Python 对象构造出来——`#37` §14 第 30 项原来的措辞过宽，`#68` 修的是
产品，不是让那句过宽的话字面重新成立。

## in scope：8 个位置

| type.field | owner 包 | annotation | nullable | 修前 bool 行为 | 验证层 |
| --- | --- | --- | --- | --- | --- |
| `RuleOutput.occurrence_count` | calibration | `int` | 否 | ACCEPTED（`__post_init__` 只查 `<= 0`，`True > 0`） | core |
| `SelectionGroup.population_count` | calibration | `int` | 否 | ACCEPTED（无 `__post_init__`） | core |
| `SelectionGroup.semantic_group_count` | calibration | `Optional[int]` | 是 | ACCEPTED（无 `__post_init__`） | core |
| `SourceOccurrence.segment_index` | mapping | `int` | 否 | ACCEPTED（无 `__post_init__`） | core |
| `SourceOccurrence.annotation_score` | mapping | `Optional[int]` | 是 | ACCEPTED（无 `__post_init__`） | core |
| `MappingCandidate.occurrence_count` | mapping | `int` | 否 | ACCEPTED（无 `__post_init__`） | core |
| `MappingCandidate.segment_index` | mapping | `int` | 否 | ACCEPTED（无 `__post_init__`） | core |
| `MappingCandidate.source_annotation_score` | mapping | `Optional[int]` | 是 | ACCEPTED（无 `__post_init__`） | core |

> **闭包里只有 `RuleOutput` 原本有 `__post_init__`。** 8 个位置中 7 个所属类型根本没有
> 构造不变量挂载点——第 30 项的层次命题因此应表述为「core 层几乎整体没有 invariant」，
> 而不是「个别字段漏了 bool 检查」。

`MappingCandidate` 的三个位置**不按 direct-consumer 做 OUT**。理由是它们属于进入
trust boundary 的 reachable object graph，而验证整个对象图代价极低、且不改变 A1 对象的
构造语义；按 direct read 做 IN/OUT 会让 inventory 的 scope 随 field-read graph 漂移。

## 修复位置：release boundary，不是 `__post_init__`

```
CalibrationCoreBuild
      ↓
assert_calibration_core_invariants(build)     ← 严格整数子门禁排在第一条
      ↓
private payload / manifest / preview / privacy verifier
```

**为什么不挂 `__post_init__`：** `MappingCandidate` 是 mutable，且
`layer1_mapper._dedup()` 在构造**之后**执行 `representative.occurrence_count = len(group)`；
`MappingRunContext` 的注释也明说 context 里存的是同一批会被继续原地修改的对象。挂在构造
瞬间的门只能证明「构造那一刻不是 bool」，证明不了「产物装配时当前值仍然合法」——而
B2-2 要修的恰恰是产物确定性。

**为什么不挂 `generate_manifest` + `privacy_gate`：** 这两处的职责分别是**纯投影**与
**独立重算**（后者刻意不共用投影算法，防 producer / verifier 一起漂移），判断
`CalibrationCoreBuild` 是否是合法对象图不属于它们；而且那会产生两个 wiring 点，将来第三个
consumer 又得记得再接一次。

门禁已接的三个生产入口：`build_calibration_set.py:263`、`prepare_release.py:115`、
`serialize_batches.py:328`，一处接线即全覆盖。

## out of scope：7 个位置（不在 `CalibrationCoreBuild` 对象图内）

早期以「calibration 包内全部结构类型」为 root 的枚举得到 15 个位置。其中 7 个**不在**
release boundary 入参的对象图里——它们所属的类型在 `assert_calibration_core_invariants(build)`
执行的那一刻尚不存在，本档的门禁在结构上无法验证它们。

| type.field | 实际所属边界 | 排除证据 |
| --- | --- | --- |
| `BundleIdentity.total_candidate_count` | 序列化产出 | 由 payload 装配产生，晚于 core 门禁 |
| `BatchFileIdentity.record_count` | 序列化产出 | 同上 |
| `PrivateBatchRead.record_count` | 摄入读回 | 读回路径的类型，由 `wire_decode` 边界覆盖 |
| `SnapshotCoverage.covered_candidate_count` | 摄入 / 覆盖投影 | 由已摄入快照派生 |
| `SnapshotCoverage.batch_total_candidate_count` | 摄入 / 覆盖投影 | 同上；另有 `decision_artifact._require_int` 把关 |
| `SnapshotCoverage.pending_count` | 摄入 / 覆盖投影 | 同上 |
| `SamplingResult.semantic_group_count` | 抽样中间态 | 不进入 build，也不进入任何产物 |

**这七条是登记，不是豁免。** 它们各自的边界是否已有等价强度的守卫，属于 B2-C / B2-D
的判断面，本档不代为结论。

## 刻意不识别的形态

`list[int]` / `tuple[int, ...]` 等容器元素**不在** helper 的识别范围内（例如
`MappingCandidate.source_annotation_scores`、`segment_indices`）。这是刻意收窄：`#68`
冻结的命题只覆盖标量严格整数位，扩到容器元素会把范围悄悄放大，而放大后的命题没有对应
证据。新增形态必须同时改 helper、改本表、改 case 集合，三者由闭合断言绑在一起。

## 两个边界的关系

```
dataclass 类型注解          ← 唯一的字段 / 类型 authority
      │
      ├── wire_decode           ingestion boundary：JSON 值必须 exact int
      │
      └── strict_int_invariants release boundary：内存对象图当前值必须 exact int
```

同一条类型事实在两个边界各执行一次是**必要的重复 enforcement，不是重复 authority**——与
`#24` PR4 在 4A / 4F 对 batch version 比较两次同理：事实相同，信任边界不同，两次都有职责。
因此本档**不重构 `wire_decode.py`**，也不让 core 反向依赖 wire 解码器。

## A1 canonical 16 的裁定

```
A1-CANONICAL-16: NOT TRIGGERED
reason: B2-A introduces no mapping/ production-code change
```

实测：`git diff dev-persona -- evaluation/characterbench/mapping/` 为**空**。
`MappingCandidate` / `SourceOccurrence` / `run_layer1` 全部只读不改。

仍然必须成立且已实跑的是 **PR3 冻结产物字节**——本档确实修改了 release 前置 invariant。
