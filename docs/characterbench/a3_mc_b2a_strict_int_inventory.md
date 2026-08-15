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

## 三个生产入口的接线证据强度不等

子门禁挂在 `assert_calibration_core_invariants()` 一处，三个生产入口各自调用它：

| 生产入口 | 调用点 | 该入口自身那次调用由谁证明承重 |
| --- | --- | --- |
| `build_calibration_core` | `build_calibration_set.py:266` | 独立 wiring case（删掉即红） |
| `build_private_batch_payloads_v1` | `serialize_batches.py:328` | 独立 wiring case（删掉即红） |
| `prepare_release_artifacts` | `prepare_release.py:115` | **不由 wiring case 证明**，见下 |

`prepare_release_artifacts` 会调 `build_private_batch_payloads_v1`，后者开头又调一次同一个
门禁。因此删掉 `prepare_release.py:115` 之后，wiring case 仍然绿——哨兵照样经由内层调用
触发。实测（B2-A 反证矩阵 M7b）转红的是 **fail-stop ordering** 那条：少了这次调用，非法
对象图会先进入 payload 装配才被拦下。

所以**不能**声称"三个入口都有同一级别的接线证据"。准确表述是：两个入口有独立 wiring
证据，第三个入口自身调用的承重性由产物装配次序证据承担。

## 诊断路径里不许有值

容器路径一律用序数，dict 用 `.keys()[i]` / `.values()[i]`。第一版用 `f"{path}[{key!r}]"`，
而 `MappingRunContext.grouped_candidates` 的 key 是 persona_id，实测诊断消息长这样：

```
…grouped_candidates['persona_context_ec2727'][0].occurrence_count 必须是 int…
```

persona_id 是值不是 schema，会随异常进日志与 CI 输出。定位能力不受影响——
`StrictIntPosition` 带 `owner` + `name` 句柄，程序不靠解析路径字符串。**也不要**为"方便
定位"塞 key 的哈希或截断值。

dict 的 key 侧同样遍历。当前闭包全部 key 都是 `str`，因此不新增严格整数位（`in scope` 仍是
8 个），但"对象图"的定义不再在 key 处静默截断。

## not present at this validation boundary：7 个位置

**刻意不叫 "out of scope"。** 叫 out of scope 会让将来 B2-C / B2-D 审计到其中某个字段时，
有人引用本档说「它已经被排除过了」。准确的说法是：它们在
`assert_calibration_core_invariants(build)` 执行的那一刻**不在该对象图里**，本档的门禁在
结构上够不到它们——不是被判定为不需要守卫。

早期以「calibration 包内全部结构类型」为 root 的分析 universe 得到 15 个位置；本档只能
覆盖其中可达的 8 个。剩下 7 个**成因分三类，不共用一句解释**：

| type.field | owner / lifecycle | 为什么此刻不在图里 | 该字段实际所属边界 |
| --- | --- | --- | --- |
| `BundleIdentity.total_candidate_count` | 序列化产出 | **晚于门禁**：由 payload 装配产生 | 产物字节层（PR3 已冻结） |
| `BatchFileIdentity.record_count` | 序列化产出 | **晚于门禁**：同上 | 产物字节层（PR3 已冻结） |
| `SamplingResult.semantic_group_count` | 抽样中间态 | **早于门禁**：在 build 组装前已被消费并丢弃，不进入 `CalibrationCoreBuild` | 抽样内部，且不进入任何产物 |
| `PrivateBatchRead.record_count` | 摄入读回 | **反方向**：属于 bytes → 对象的摄入管线，不在 release 方向上 | `wire_decode` ingestion boundary |
| `SnapshotCoverage.covered_candidate_count` | 摄入 / 覆盖投影 | **反方向**：由已摄入快照派生 | `decision_artifact._require_int` |
| `SnapshotCoverage.batch_total_candidate_count` | 摄入 / 覆盖投影 | **反方向**：同上 | `decision_artifact._require_int` |
| `SnapshotCoverage.pending_count` | 摄入 / 覆盖投影 | **反方向**：同上 | `decision_artifact._require_int` |

把这三类统一写成「尚未实例化」是不准确的：只有前两行确实是"还没生成"，`SamplingResult`
生成得**更早**，而四条摄入侧的字段**永远不会**进入 release 方向的这道门。

**这七条是登记，不是豁免，也不是已覆盖的声明。** 表格最后一列写的是它们**应当**归属的
边界，本档**未**验证那些边界的守卫强度是否等价——那属于 B2-C / B2-D 的判断面。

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

## 已知的 fail-closed 实现边界

`typing.get_type_hints()` 遇到无法解析的运行期注解（未解析的 forward ref）会抛实现层异常。
当前可达闭包里不存在这种类型。**刻意不**捕获后包装成 `ValueError`：注解解析不了是 schema
实现缺陷，不是校准数据非法，包装会把实现 bug 伪装成数据问题。其效果是 fail-closed——拿不到
类型事实就不放行，不会静默产出非法产物。

## 遍历代价

`get_type_hints()` 按**类型**记忆化一次（`_walk_plan`），不按实例。按实例调用时实测把
calibration 测试包从 3.6s 拖到 17.8s；记忆化后回到 4.2s，门禁净开销约 0.6s。类型注解在运行期
不变，两种算法同解。

## A1 canonical 16 的裁定

```
A1-CANONICAL-16: NOT TRIGGERED
reason: B2-A introduces no mapping/ production-code change
```

实测：`git diff dev-persona -- evaluation/characterbench/mapping/` 为**空**。
`MappingCandidate` / `SourceOccurrence` / `run_layer1` 全部只读不改。

仍然必须成立且已实跑的是 **PR3 冻结产物字节**——本档确实修改了 release 前置 invariant。
