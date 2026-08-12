# A3-MC PR3 Release Candidate 实跑证据

> **本文件只记录聚合值**（`#37` §11.2）：文件名、计数、SHA、布尔状态、聚合摘要。
> 不含角色名、candidate ID、persona ID、原文片段或任何逐候选清单。
>
> 状态：**release candidate**，非 published identity。按 `#37` §1.6.1，`a3_mc_batch_v0.1`
> 只有在正式 `calibration_batch_v0.1.json` 随 PR 合入 `dev-persona` 且本证据登记之后
> 才成为 published batch identity。在那之前 candidate 可丢弃重生，但**永不原地覆盖**。

生成日期：2026-08-12　执行环境：本地受控环境（非公开 CI）　Python：CPython 3.13.5

---

## 0. 执行顺序

```
PRE-1  输入身份核对
PRE-2  全量测试 / compileall / 工作树状态
RC-A   fresh staging root A 生成 + 全部验收
RC-A-rerun  同一 root 再跑一次（必须 fail closed）
RC-B   fresh staging root B 独立生成 + 与 RC-A 逐字节比较
```

两个 staging root 都建在 gitignored 的 `data/_rc_staging/` 之下，因此**两条 canonical
相对路径原样保留**，全程未触碰受跟踪目录：

```
<staging root>/
├── data/characterbench/calibration/
│   ├── batch1.json
│   └── batch2.json
└── evaluation/characterbench/calibration/manifests/
    ├── calibration_batch_v0.1.json
    └── calibration_annotation_v0.1-preview.0.json
```

换 staging root 是 `#37` §1.6.2 指定的做法；`private_payload_location` 因此仍然真实。

---

## 1. PRE-1 输入身份

| 项 | 实测 | 冻结值 | 结果 |
| --- | --- | --- | --- |
| 输入文件 | `data/characterbench/processed/all_processed_records.json` | — | — |
| 原始 bytes | 4,463,156 | — | — |
| `sha256(raw bytes)` | `08044c9c956d6bf8e193a06ae469406e2858e72501be1fc40827a49465c6d3a1` | 同左 | 精确相等 |
| records | 250 | 250 | 相等 |
| eligible / ineligible | 241 / 9 | 241 / 9 | 相等 |
| candidates | 1882 | 1882 | 相等 |
| MR0–MR5 | 92 / 244 / 983 / 469 / 60 / 34 | 同左 | 相等（合计 1882） |

**SHA 的 authority 是原始文件字节，不是语义等价 JSON。** 反证：同一份内容经
`json.loads` → `json.dumps` → `sha256` 得到 `485ddb50e7df6cba…`，与冻结值不同。这条
反证直接对应 `#37` §8 末「`input_sha256` 是原始输入文件字节的摘要，不是 `json.loads()`
后重序列化的摘要」。

八项均与 `evaluation/characterbench/audits/layer1_v4_17/manifest.json` 交叉核对一致。

### GAP-A1-VERSION-AUTHORITY（non-blocking）

`pipeline_metadata` 六字段中三个在代码里**没有**权威常量：

| 字段 | 本次取值 | 代码常量 |
| --- | --- | --- |
| `input_sha256` | `08044c9c…` | 可直接实测 |
| `mapping_eligibility_version` | `a3_in_v1` | `eligibility_gate.py` ✓ |
| `mapping_eligibility_record_schema_version` | `a1_mapping_eligibility_v0.1` | `legacy_rules.py` ✓ |
| `mapping_pipeline_version` | `4.17` | **无** |
| `layer1_rule_version` | `4.1` | **无** |
| `mapping_risk_schema_version` | `a3_mc_v0.1` | **无** |

本次 RC 的 authority chain：

```
raw input bytes → input_sha256 实测 → layer1_v4_17 frozen audit manifest
                → pipeline_metadata → calibration manifest
```

**本次验证覆盖**：raw input SHA、250 records、241/9、1882 candidates、MR0–MR5 分布
与该 frozen audit manifest 全部一致。

**未覆盖风险**：若未来生产流水线语义变化而未同步发布新的 A1 audit manifest，
calibration 侧没有独立的 freshness gate 能发现这三个版本字段陈旧。

**措辞约束**：只能写「本次 RC 使用 frozen A1 audit manifest 中的 `4.17`」，
**不得**写成「已验证代码版本就是 4.17」——代码里根本没有这个 authority。

**PR3 处置**：non-blocking，不扩范围。属于版本发布治理 / A1 audit freshness，
不是 PR3 序列化实现缺陷。

**Follow-up：`#66`**（`[P1][CHORE] A1 版本字段 authority 与 audit freshness 门禁`）。
上面的发现与风险说明原样保留——本条从「无主 gap」升级为「已由 Issue 承接」，
不是被删除或降级。

---

## 2. PRE-2 基线

```
全量 pytest        1801 passed, 1 skipped
calibration        926 passed, 1 skipped
compileall         exit=0
工作树              clean
HEAD               adeef0c，46 commits ahead of dev-persona，未推送
```

skip 一条，条数与原因见 §7。

---

## 3. RC-A 业务结果

```
batch1 record_count    58
batch2 record_count    91
manifest total_count  149        58 + 91 == 149
all_mr0_count          92
```

| selection group | selected_count | 冻结值 | unique_persona | 冻结值 | second_round_used | 冻结值 |
| --- | --- | --- | --- | --- | --- | --- |
| `batch1_context_dependent` | 58 | 58 | 29 | 29 | false | false |
| `batch2_persona_resolution_pending` | 34 | 34 | 3 | 3 | false | false |
| `batch2_mr1` | 17 | 17 | 17 | 17 | false | false |
| `batch2_mr2` | 10 | 10 | 10 | 10 | false | false |
| `batch2_mr3` | 10 | 10 | 5 | 5 | **true** | true |
| `batch2_mr4` | 10 | 10 | 10 | 10 | **true** | true |
| `auto_control` | 10 | 10 | 8 | 8 | false | false |

`sum(selected_count) == 149`。`second_round_used` 仅 `batch2_mr3` / `batch2_mr4` 为 true。

```
occurrence_count_distribution   {"1": 1803, "2": 79}      max_occurrence_count 2
```

与 `#37` §3:391 的冻结示例**逐字相同**。该分布的域是全部 1882 个候选（1803 + 79 =
1882），与 `all_mr0_count = 92` 同域，不是选中的 149——这是合同示例本身的口径，
不是缺陷。

顶层键数：manifest 22（`#37` §6.2 冻结 22），preview.0 10。

---

## 4. RC-A 产物身份

| 文件 | bytes | sha256 |
| --- | --- | --- |
| `batch1.json` | 118,589 | `81790c758912981e35636e321897369ac71d7e795abbcc18676104c2ebf7f226` |
| `batch2.json` | 196,583 | `b759d084118ae56612e44b76330e6c8e5a2c6dd3015f256f2887afd1cb37826e` |
| `calibration_batch_v0.1.json` | 4,212 | `ee172d41e444073c59388321ed0f13fc3657e3f1bbb26a7b6edae66883460dff` |
| `calibration_annotation_v0.1-preview.0.json` | 633 | `efec4152a501f6ea24840c343fbe8c7c60676c9e9ababa73fd2870110595d0b8` |

```
private_batch_bundle_sha256   e99e8e060cd267bf22e970f3c8d5e92f47fccf341848add9afbc407f250274bd
calibration_batch_version     a3_mc_batch_v0.1
batch_bundle_digest_version   batch_bundle_digest_v1
```

七组聚合摘要（`candidate_id_digest_v1`）：

| selection group | candidate_id_digest |
| --- | --- |
| `batch1_context_dependent` | `a7bf039067877ab967a3291ec5e9901e10fd9568250ba9d520b80b34c91c31e9` |
| `batch2_persona_resolution_pending` | `85f7e4077ea760d8ea685a8e24b9edf92ac7a58382e37523005e2e2ea32b4362` |
| `batch2_mr1` | `0e61ae34fe9be3a3753b315b2e2c36455d9f8bf262ac8bc7e77d564d3c366dd4` |
| `batch2_mr2` | `e77cfcd5d38b36a431eede2f7ace82410fbae2e4568a70b7e82f405cbf45c2ed` |
| `batch2_mr3` | `db82612248de304498c48504b3a147227017856dbafdeb429f4c064caf51a9f0` |
| `batch2_mr4` | `ee0d9c11c16f90cdcbb3728a186fd70e7e9391d380633093a8db5ec3bed1ff98` |
| `auto_control` | `4b96229dcf859cd843606867bbbd40978a658978b16db84d9441cc7077c5bf47` |

---

## 5. 两条 SHA 闭环（本次之前从未在真实落盘字节上验证过）

### 5.1 磁盘 bytes → 文件 SHA

```
sha256(read_bytes("batch1.json"))  == manifest.batch_files[batch1].sha256   ✓
sha256(read_bytes("batch2.json"))  == manifest.batch_files[batch2].sha256   ✓
```

三层 `record_count` 逐条相等：

```
batch1   manifest entry 58 == 文件内 record_count 58 == len(records) 58
batch2   manifest entry 91 == 文件内 record_count 91 == len(records) 91
```

SHA 对 `read_bytes()` 直接计算，不经 decode → reserialize。

### 5.2 公开 entry → 重算 bundle 摘要

从公开 manifest 的两个 `batch_files` entry（`path` / `sha256` / `record_count`）
重新调用冻结的 `batch_bundle_digest_payload_v1`：

```
摘要载荷           235 bytes
sha256(载荷)       e99e8e060cd267bf22e970f3c8d5e92f47fccf341848add9afbc407f250274bd
manifest 声明值    e99e8e060cd267bf22e970f3c8d5e92f47fccf341848add9afbc407f250274bd
精确相等           ✓
```

### 5.3 preview 绑定

```
preview.private_batch_bundle_sha256   == manifest.private_batch_bundle_sha256   ✓
preview.batch_total_candidate_count   == manifest.total_count == 149            ✓
preview.calibration_batch_version     == manifest.calibration_batch_version     ✓
preview.batch_bundle_digest_version   == manifest.batch_bundle_digest_version   ✓
preview.source_decision_artifact      is None                                   ✓
preview.source_decision_counts        {human_confirmed 0, rejected 0, unsupported 0, pending 149}
preview.source_annotation_complete    false                                     ✓
```

**闭环完成**：真实磁盘 bytes → 文件 SHA → bundle 摘要 → public manifest → preview。

---

## 6. 目录枚举、重跑与确定性

### 6.1 四文件枚举（直接枚举 filesystem，不依赖 release 返回值推断）

```
private root  {batch1.json, batch2.json}                                   精确集合 ✓
public  root  {calibration_batch_v0.1.json,
               calibration_annotation_v0.1-preview.0.json}                 精确集合 ✓
staging root 递归文件总数  4                                                无额外文件 ✓
```

无 `.tmp` / `.bak` / lock / sidecar / debug JSON。release 返回的四条路径与枚举得到的
四个真实文件精确对应，且四条路径 `is_file()` 均为真。

### 6.2 同一 root 重跑（`#37` §9.1 最后一条）

```
异常                    SafeReleaseError（错误类别 FileExistsError）
四个已有文件字节         一个不变
文件数                  仍是 4，无第五个文件，无文件被删除
stdout                  ''（空）
stderr                  ''（空）
可见诊断面敏感关键词      零命中
```

不跳过、不覆盖。这条把 2E-2 的合成 writer 生命周期与真实 release boundary 连了起来。

### 6.3 跨 fresh root 的字节确定性

RC-B 在**第二个** fresh staging root 上完整独立生成（全新的 `build_calibration_core`
调用，不复用 RC-A 的任何对象）：

| 文件 | RC-A == RC-B |
| --- | --- |
| `batch1.json` | byte-for-byte identical |
| `batch2.json` | byte-for-byte identical |
| `calibration_batch_v0.1.json` | byte-for-byte identical |
| `calibration_annotation_v0.1-preview.0.json` | byte-for-byte identical |

这是 `#37` §14「字节确定性」的**真实输入**证据，不依赖合成 golden。

「同 root 重跑必须失败」与「跨 fresh root 字节相同」是两条独立验证，未混为一条。

---

## 7. 隐私验收

四道门在**磁盘上的**真实公开产物上重跑：

| 门禁 | manifest | preview |
| --- | --- | --- |
| 2D-1 精确递归 schema | PASS | PASS |
| 2D-2 最终字节哨兵 | PASS | PASS |
| 2D-3 结构递归扫描 | PASS | PASS |
| 2D-4 独立允许聚合投影 | PASS | 不适用（`#37` §10.3 末只要求 manifest） |

辅助关键词扫描（**不替代**上面四门，仅作 sanity）：

```
cand:persona_ / mapping_candidate_id / source_fact_text /
raw_fact_text / record_uid / source_occurrences / evidence
    manifest 零命中    preview 零命中
```

`persona_` 在 manifest 中出现 8 次，**全部由合法字段贡献**：
`selected_unique_persona_count` × 7 + `batch2_persona_resolution_pending` × 1。
这正是 2C-1 曾经的假阳性——子串扫描会在一个**正确**产物上误判，所以关键词扫描只能
作辅助，判定必须走 2D-1 的精确键比对。preview 中 `persona_` 出现 0 次。

私有两个文件的正文、ID 与候选清单**未进入本记录**，符合 `#37` §11.2。

---

## 8. Staging 处置

RC-A / RC-B 两个 staging root 在 §14 五十八项证据回填完成后，做过一次**只读**复核
（目录枚举、四文件 RC-A/RC-B 逐字节比较、两条 SHA 闭环、preview 绑定、58/91/149，
全部成立，未重新 generation），随后：

```
staging evidence inspected and then explicitly removed by operator.
No writer cleanup semantics were involved.
```

第二句是刻意加的：这次删除是**操作者的显式动作**，与 `#37` §9.1 第 5/6 条的
writer cleanup（只删本次调用创建的文件、绝不删既有文件）没有任何关系，两者不应混为
一谈。删除后从 filesystem 直接确认 `data/_rc_staging/rc-a`、`rc-b` 及其父目录均不存在
——不用 `git status` 证明，它们本来就在 gitignored 区域。

本文件记录的全部聚合值在删除前已完成转录与复核；重新取证需要按同样流程生成新的
release candidate，而非恢复这两个已删除的 root。

---

## 9. 已知缺口

| 编号 | 内容 | 处置 |
| --- | --- | --- |
| `GAP-A1-VERSION-AUTHORITY` | 三个版本字段无代码权威源，仅由 frozen A1 audit manifest 提供 | non-blocking，见 §1 |
| `real symlink OS case` | 本机 `Path.symlink_to` 抛 `OSError [WinError 1314]`，真实 symlink 用例 SKIPPED | 同一逻辑由 resolve 层劫持模拟覆盖，且经注入证明有牙齿（`E3-10` / `E3-11`）。**不得记为「完全通过」** |

全量测试 skip 计数：**1**，即上表第二行。除此之外无 skip。
