# 五种 manifest 的命名与权威边界

**状态：规范性。** `#42` 一阶段冻结；二阶段新增 `persona_snapshot_manifest` 与 `persona_snapshot_lineage_manifest`（后者依 `#115` 验收点 12 登记）。

项目里同时存在五种 manifest。它们职责不同、生命周期不同、隐私级别不同。五个都叫 "manifest" 时，「manifest 对不上」这句话会有五种意思，排障第一步就要先花时间确认在说哪一个。**因此五个名字必须分开写，任何文档、代码、issue 与提交信息都不得只写 "manifest"。**

## 对照

| 名称 | 位置 | 回答什么问题 | 生命周期 | 进版本库 | 归属 |
| --- | --- | --- | --- | --- | --- |
| `release_manifest` | `evaluation/characterbench/audits/layer1_v4_*/manifest.json` | 这次**发布**冻结了哪些版本与统计 | 人工维护，一次发布一份，长期保存 | ✅ 是 | `#9` / `#35` |
| `calibration_manifest` | A3-MC 校准批次目录 | 这个**人工校准批次**的身份与哈希 | 随批次生成，长期保存 | ✅ 是 | `#24` PR3 / `#32` |
| `persona_snapshot_manifest` | A3-L2 Persona Snapshot 发布目录；精确路径由 `#10` 冻结 | 这个 **Persona Snapshot** 是由哪些已发布上游资产与已验证人工决定编译出来的 | 每个 Snapshot 发布版本一份，长期保存 | ✅ 是 | `#10` |
| `persona_snapshot_lineage_manifest` | 受控输出侧，**不进 persona YAML 目录**；精确路径由 `#115` 冻结 | 发布时每条约束由**哪些**人工确认支持（`constraint_id` → source candidates[]） | 每个 Snapshot 发布版本一份，长期保存 | ❌ 否（受控侧） | `#115` |
| `run_manifest` | `data/characterbench/runs/<run_id>/run_manifest.json` | **这一次运行**用了什么输入、代码和合同，产出了什么 | 每次运行一份，可丢弃 | ❌ 否 | `#42` |

> **`lineage` 一词在本项目有两个不同对象，不得混用。**
> 
> ```
> run lineage / 跨阶段血缘        沿 parent_run_ids 跨多次运行定位首个分叉节点
>                                 时间轴维度      载体 run_manifest        归属 #42
> 
> constraint lineage              单次快照内「这条约束由哪几条人工确认支持」
>                                 单快照维度      载体 persona_snapshot_lineage_manifest
>                                 归属 #115
> ```
> 
> 两者维度不同、载体不同、归属不同。裸写 `lineage` 与裸写 `manifest` 是同一种失效，本文件开篇那条规则同样适用于它。

> **「位置」列是描述性的，不属于本文件冻结的权威。** 权威只有下一节列的六项，其中不含位置与文件命名——那两项归对应业务 Issue。前三行填的是各自业务 Issue 已经定下的既有事实，`persona_snapshot_manifest` 的精确路径尚未冻结，因此写成待 `#10` 决定。

## 本文件冻结什么、不冻结什么

**本文件冻结的是 manifest 类型边界，不冻结各类型的 payload 合同。**

本文件对每种 manifest 只具有以下权威：

1. 类型名称；
2. 回答的问题；
3. 生命周期；
4. 是否进入版本库；
5. 责任归属；
6. 隐私级别。

具体 payload 字段、schema version、序列化格式、摘要算法、validator、文件命名与业务验收条件，**由对应业务 Issue 冻结**。

对应业务 Issue 不得自行改名或重新定义本文件已经冻结的 manifest 权威边界；本文件也不得反向替代业务 Issue 定义 payload。

> 这条分工是为了消除一种具体的失败模式：类型名与字段合同同时被两处定义时，一处先动、另一处不知情，于是「同一个 manifest」在两份文档里指的不是同一个东西。分开之后关系是——**`#42` 管它叫什么、负责什么；业务 Issue 管里面具体装什么、怎么生成、怎么验证。**

## 暂不定义 `runtime_release_manifest`

`runtime_release_manifest` 属于未来 Runtime Release / Asset Registry 阶段。本阶段对应 Runtime 合同尚未启动，因此暂不将其纳入本规范；**待真实 Runtime Release owner 与执行窗口建立后再新增，不预先建立占位类型。**

预先建类型要么得猜未来的路径与生命周期，要么得给一个尚不存在的模块分配归属编号——两种都会让本文件在真正启动时先自我推翻一次。宁可到时候加一行。

## 各自的权威性

**`release_manifest` 是版本与冻结统计的唯一权威。** `mapping_pipeline_version`、`layer1_rule_version`、`mapping_risk_schema_version`、`artifact_serialization_version` 以及 1899 / 34 / 1865 这类冻结数字，以它为准。`run_manifest` 里的同名字段只是**这次运行观察到的值**，两者不一致时以 `release_manifest` 为准并视为一次需要排查的偏差。

**`calibration_manifest` 是批次身份的唯一权威。** `calibration_batch_version`、批次字节与 `private_batch_bundle_sha256` 以它为准。

**`persona_snapshot_manifest` 是某个 Persona Snapshot 发布身份及其上游来源链的唯一权威。** 「这个 Snapshot 由哪些已发布上游资产与已验证人工决定编译而来」以它为准；`release_manifest` 与 `calibration_manifest` 各自仍是自己那一段的权威，被本 manifest **引用**而不是被它取代。**它具体绑定哪些上游、用什么字段名绑定，由 `#10` 冻结，不在本文件范围内。**

**`persona_snapshot_lineage_manifest` 是发布时 provenance 视图的唯一权威。** 「这条约束由哪几条人工确认支持」以它为准。它**不是**第二份人工事实源——decision artifact 仍是上游 authority，本 manifest 是编译完成那一刻的 materialized view。它自己确定性序列化、自己有 SHA-256，**不是** `canonical_member_index_v1` 的成员，因此不进 `persona_snapshot_artifact_sha256`；由 `persona_snapshot_manifest` 引用（需显式升 v2）。**它具体装什么字段、怎么排序、怎么摘要，由 `#115` 冻结，不在本文件范围内。**

**`run_manifest` 对任何合同都没有权威性。** 它是观察记录，不是声明。它的价值全部在于「两次运行之间发生了什么变化」，而不在于「什么是对的」。

## 一条硬规则

**`dirty = true` 的 `run_manifest` 不得成为 release evidence。**

允许存在、允许比较（排查本地实验时它有价值），但不得被引用进 `release_manifest`、issue 结论或 PR 证据。`compare-runs` 遇到它会输出 `not_release_eligible` 告警。

## 隐私级别

| | 可含真实数据 |
| --- | --- |
| `release_manifest` | 只含聚合计数与哈希。不含角色名、`persona_id`、`mapping_candidate_id`、来源正文。 |
| `calibration_manifest` | 公开部分同上；私有批次内容不进版本库。 |
| `persona_snapshot_manifest` | 只允许版本、计数、摘要与来源引用等**发布元数据**；不得包含 CharacterBench 原文、RawEvidence 或私有审核正文。 |
| `persona_snapshot_lineage_manifest` | 含逐条 `mapping_candidate_id` / `reviewer` / `review_timestamp` / evidence，**只存在于受控侧**。公开层只允许暴露它的单个聚合 SHA、版本号与计数。 |
| `run_manifest` | 位于被 gitignore 的 `data/` 下。**公开仓库只允许合成 fixture 或脱敏聚合 manifest。** |

## 为什么 `run_manifest` 不进版本库

它每次运行都变，进版本库会产生大量无意义 diff；而且它记录的输入 SHA 与产出 SHA 对应的是本地 `data/`，那些数据本身因再分发许可问题不能进仓库。需要长期保存的结论应当固化进 `release_manifest`。
