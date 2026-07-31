# 三种 manifest 的命名与权威边界

**状态：规范性。** `#42` 一阶段冻结。

项目里同时存在三种 manifest。它们职责不同、生命周期不同、隐私级别不同。三个都叫 "manifest" 时，「manifest 对不上」这句话会有三种意思，排障第一步就要先花时间确认在说哪一个。**因此三个名字必须分开写，任何文档、代码、issue 与提交信息都不得只写 "manifest"。**

## 对照

| 名称 | 位置 | 回答什么问题 | 生命周期 | 进版本库 | 归属 |
| --- | --- | --- | --- | --- | --- |
| `release_manifest` | `evaluation/characterbench/audits/layer1_v4_*/manifest.json` | 这次**发布**冻结了哪些版本与统计 | 人工维护，一次发布一份，长期保存 | ✅ 是 | `#9` / `#35` |
| `calibration_manifest` | A3-MC 校准批次目录 | 这个**人工校准批次**的身份与哈希 | 随批次生成，长期保存 | ✅ 是 | `#24` PR3 / `#32` |
| `run_manifest` | `data/characterbench/runs/<run_id>/run_manifest.json` | **这一次运行**用了什么输入、代码和合同，产出了什么 | 每次运行一份，可丢弃 | ❌ 否 | `#42` |

## 各自的权威性

**`release_manifest` 是版本与冻结统计的唯一权威。** `mapping_pipeline_version`、`layer1_rule_version`、`mapping_risk_schema_version`、`artifact_serialization_version` 以及 1899 / 34 / 1865 这类冻结数字，以它为准。`run_manifest` 里的同名字段只是**这次运行观察到的值**，两者不一致时以 `release_manifest` 为准并视为一次需要排查的偏差。

**`calibration_manifest` 是批次身份的唯一权威。** `calibration_batch_version`、批次字节与 `private_batch_bundle_sha256` 以它为准。

**`run_manifest` 对任何合同都没有权威性。** 它是观察记录，不是声明。它的价值全部在于「两次运行之间发生了什么变化」，而不在于「什么是对的」。

## 一条硬规则

**`dirty = true` 的 `run_manifest` 不得成为 release evidence。**

允许存在、允许比较（排查本地实验时它有价值），但不得被引用进 `release_manifest`、issue 结论或 PR 证据。`compare-runs` 遇到它会输出 `not_release_eligible` 告警。

## 隐私级别

| | 可含真实数据 |
| --- | --- |
| `release_manifest` | 只含聚合计数与哈希。不含角色名、`persona_id`、`mapping_candidate_id`、来源正文。 |
| `calibration_manifest` | 公开部分同上；私有批次内容不进版本库。 |
| `run_manifest` | 位于被 gitignore 的 `data/` 下。**公开仓库只允许合成 fixture 或脱敏聚合 manifest。** |

## 为什么 `run_manifest` 不进版本库

它每次运行都变，进版本库会产生大量无意义 diff；而且它记录的输入 SHA 与产出 SHA 对应的是本地 `data/`，那些数据本身因再分发许可问题不能进仓库。需要长期保存的结论应当固化进 `release_manifest`。
