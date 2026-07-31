# System Map：CharacterBench 离线链

**状态：规范性（节点身份与合同字段）。** `#42` 一阶段冻结。

首版**只覆盖 CharacterBench 离线链**。在线链、`system_map.json` 机器可读 schema 均属二阶段——当前最需要解决的是运行差异定位，不是机器可读拓扑。

> **本文件刻意不登记 issue 编号。** 每开一个 issue 都要回来改文件，而漏改不会被任何检查发现，那会变成第二个事实源并持续漂移（与仓库用 `CLAUDE.md` 指向 `AGENTS.md`、拒绝维护第二份规则同理）。**issue 关联留在 GitHub 里单向引用下面的 `node_id`。**

## 链路

```
cb_raw
  ↓ adapter_id / source SHA
a1_preprocessing
  ↓ all_processed_records / preprocessing version
mapping_eligibility
  ↓ eligibility schema
a3_layer1
  ↓ candidates / mapping pipeline version
a3_mc
  ↓ calibration manifest / batch version
human_decision
  ↓ decision artifact
a3_l2
  ↓ persona snapshot
a5_target
  ↓ target linking
a5_bench
  ↓ benchmark artifact
b2_offline_evaluation
```

## 节点

每个节点只回答四件事：**输入是什么 / 输出是什么 / 由哪个合同控制 / 出错先看什么。**

`privacy_level` 取值：`private`（含真实角色信息，不出本地）、`private_payload_public_aggregate`（正文私有，聚合计数可公开）、`public`。

**合同冻结 ≠ 实现落地。** 本文件是规范性的，描述的是链路**应该**是什么；其中一部分节点的合同已冻结但生产代码尚未落地。这类节点显式标注 `contract_status` 与 `implementation_status`，否则读者会把「文档里写了」当成「仓库里有了」。未标注的节点即为二者皆已落地。

---

### `cb_raw`
- **输入**：CharacterBench 上游 13 个子集 JSON
- **输出**：原始记录
- **合同**：上游 commit + 文件 SHA-256 与字节数
- **出错先看**：文件 SHA 是否与登记值一致；是否用了未声明的子集
- **owner**：A-line · **privacy**：`private`（无明确再分发许可，不进仓库）

### `a1_preprocessing`
- **输入**：`cb_raw`
- **输出**：`all_processed_records.json`、三个子集与审核队列
- **合同**：`preprocessing_pipeline_version`、`artifact_serialization_version`、`input_sha256`
- **出错先看**：**`adapter_id` 与 required field path**——这一层的字段抽取按子集写死，换子集时不会失败、只会静默产出空值
- **owner**：A-line · **privacy**：`private_payload_public_aggregate`

### `mapping_eligibility`
- **输入**：`a1_preprocessing` 的 processed record —— 具体是 adapter 声明的 profile shape、归一化后的角色名、`cleaned_profile_facts`，以及 mapping 专属校验结果
- **输出**：每条记录的 `eligible` / `ineligible` + 固定 reason 枚举
- **合同**：`mapping_eligibility_version`
- **出错先看**：eligible / ineligible 计数与 reason 分布；确认它**没有**被实现成 `quality_status != "exclude"`
- **owner**：A-line · **privacy**：`private_payload_public_aggregate`
- **状态**：`contract_status = frozen` · `implementation_status = planned`（合同已冻结，生产实现属 `#39`）

> **输入刻意不是 `quality_assessment`。** 本节曾把输入写成它，那正好与下面这条独立性说明自相矛盾——规范性文件里一旦这么写，就等于暗示 eligibility 是 quality 的派生状态。
>
> 与 `quality_status` **相互独立**：benchmark 可用性与可映射性是两回事。一条缺参考答案的记录不适合做评测样本，但 profile 完好、完全可映射。反过来，一条 profile 形状不受支持的记录 quality 可能完全正常，却映射不了。

### `a3_layer1`
- **输入**：`mapping_eligibility` 放行的记录
- **输出**：`layer1_candidates.json` / `.csv`、`layer1_summary.json`、`personas_preview/*.yaml`
- **合同**：`layer1_rule_version`、`mapping_pipeline_version`、`mapping_risk_schema_version`、`artifact_serialization_version`
- **出错先看**：候选总数与 MR 分布；再看 `input_sha256` 与 pipeline version 是否同时变化
- **owner**：A-line · **privacy**：`private_payload_public_aggregate`

### `a3_mc`
- **输入**：`a3_layer1` 候选（按 MR 分层）
- **输出**：人工校准批次与 `calibration_manifest`
- **合同**：`calibration_schema_version`、`calibration_batch_version`、`calibration_artifact_json_bytes_v1`
- **出错先看**：某组 `population_count`；构造不出时先判定输入适用范围与身份模型，**不要默认归因于抽样器缺陷**
- **owner**：A-line · **privacy**：`private`

### `human_decision`
- **输入**：`a3_mc` 批次
- **输出**：decision artifact
- **合同**：decision schema 版本、仲裁规则
- **出错先看**：decision 计数与批次 bundle SHA 是否对得上
- **owner**：A-line · **privacy**：`private`

### `a3_l2`
- **输入**：`human_decision` + 静态 P
- **输出**：persona snapshot
- **合同**：`persona_schema_version`、snapshot 版本
- **出错先看**：decision 计数 vs snapshot 记录数；发布范围与 pending 项
- **owner**：A-line · **privacy**：`private`

### `a5_target`
- **输入**：`a3_l2` snapshot
- **输出**：评测记录 → P 约束的绑定
- **合同**：target schema、`target_constraint_id`
- **出错先看**：空 `target_constraint_id` 是否混入主 benchmark
- **owner**：A-line · **privacy**：`private_payload_public_aggregate`

### `a5_bench`
- **输入**：`a5_target`
- **输出**：benchmark artifact（`benchmark_main` / `diagnostic_sidecar`）
- **合同**：`label_schema` id + version、`benchmark_role`
- **出错先看**：quality / classification / target 三道门禁各自过滤掉多少；snapshot 版本
- **owner**：A-line · **privacy**：`private_payload_public_aggregate`

### `b2_offline_evaluation`
- **输入**：`a5_bench`
- **输出**：一致性检测评测结果
- **合同**：detector 版本、signal schema
- **出错先看**：`constraint_id` 与 snapshot 版本是否匹配；evidence 是否可回指
- **owner**：B-line · **privacy**：`private_payload_public_aggregate`

---

## 边上传递的是合同，不只是箭头

每条边至少要说明四件事。以 `a1_preprocessing → a3_layer1` 为例：

```
artifact: all_processed_records.json
identity: input_sha256
schema:   preprocessing_pipeline_version
gate:     mapping_eligibility_version
```

排障时「上下游对不上」几乎总是这四项里某一项两端不一致。

## 与 `run_manifest` 的关系

本文件描述**应该是什么**（静态拓扑），`run_manifest` 记录**这次实际是什么**（运行血缘）。`compare-runs` 比较两份 `run_manifest`，定位第一个发生分叉的位置；本文件告诉你那个位置归谁管、先查什么。

两者一起用：先 `compare-runs` 找到分叉点，再查本文件的「出错先看」，再对照 `troubleshooting_matrix.md`。
