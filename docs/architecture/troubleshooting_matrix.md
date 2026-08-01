# Troubleshooting Matrix

**状态：参考性，非规范性。** 随排障经验更新，不冻结。

排障顺序建议：

1. `compare-runs run_a.json run_b.json` —— 定位第一个发生分叉的字段
2. `system_map.md` 对应节点的「出错先看」
3. 本表

## 表

| 现象 | 第一检查点 | 第二检查点 | 常见归属 |
| --- | --- | --- | --- |
| A1 全部 `exclude` | `adapter_id`、required field path | quality reason 分布 | `#6` |
| A3 候选异常增减 | mapping eligibility 计数 | `input_sha256` / pipeline version | `#39` |
| Windows/Linux SHA 不同 | `artifact_serialization_version` | CRLF / trailing LF | `#35` |
| MR0 激增 | persona 同名率、context flags | adapter / source composition | `#24` / A3-ID |
| 校准组构造失败 | `population_count` | source applicability | `#37` / `#24` |
| audit 对不上 | auto_mapped ID 集合 | `reused_audit_artifact_sha256` | `#9` |
| P snapshot 少记录 | decision counts | release scope / pending | `#10` |
| benchmark 少样本 | quality / classification / target 三门禁 | snapshot version | `#12` / `#22` |
| 在线误判 | `constraint_id` / snapshot version | detector version / evidence | `#15` |

## 三个已经踩过的坑

写在这里是因为它们各自浪费过可观的时间，而且都不会被任何测试发现。

### 数字对不上时，先确认两边跑的是同一份代码

一份诊断稿记录 human_test 候选数 **1322**，复测得 **1393**。同一次复测里 bot_test 逐格重现，说明复测方法没问题。原因是原数字取自一份由**不同代码版本**生成的产物文件。

**排查动作：** 先比 `code.git_commit` 与 `input_sha256`，再比业务数字。`compare-runs` 的 IDENTITY 层就是为此排在最前面的。

### 门禁「通过」不等于「被验证过」

A1 曾把 human_test 全部 250 条判为 `exclude`，而 `map_dataset()` 从不读 `quality_status`，于是照常产出一份**看起来完全正常**的候选集与 MR 分布。

**错误的 adapter 不会让系统失败，只会让它产出假阳性结果。**

**排查动作：** 看某个门禁「命中 0 条」时，先确认它**有没有被调用**，而不是断定输入干净。

### 空集合上的断言恒为真

一次比对脚本把 `quality_status` 的字段路径写错，250 条全取到 `None`，过滤后记录集为空——而逐字段比对仍然打印出「完全相同」。

**排查动作：** 任何「两边一致」的结论，先断言两边**非空**。CI 里的 skip 同理：绿灯不等于验证过，要核对 skip 条数与原因。

## 退出码

```
compare-runs → 0  排除 non-identity 字段后完全相同
               1  存在有效差异
               2  输入或 schema 非法
```

`1` 不是失败。`compare-runs || handle_error` 会把正常的差异报告当成崩溃。

## 三个值得单独警惕的状态

| 状态 | 含义 | 该做什么 |
| --- | --- | --- |
| `same_contract_different_output` | 同一阶段、`code` 对象完全相同、**两边都 `dirty = false`**、输入与合同全部相同，输出却不同 | **确定性合同可能已被破坏**，优先排查 |
| `contract_changed_output_unchanged` | 合同版本变了但产物字节没变 | 要么升级确实是纯元数据，要么产物没被重新生成——必须确认是哪一种 |
| `not_release_eligible` | 参与比较的某次运行 `dirty = true` | 可以用于排查，**不得引用为 release evidence** |

第一条的条件写得这么长是有原因的：它是本工具最强的一条断言，误报的代价是把人送去排查一个不存在的确定性 bug。`dirty = true` 时未提交的改动**完全可以解释**输出差异，此时 commit 相同并不意味着代码相同；跨阶段比较（`--allow-stage-mismatch`）下两个阶段的输出本来就该不同。两种情形都不该触发它。

**`#35` 不是第二条的例子。** 它改的正是序列化字节，产物 SHA 随之改变，属于「合同变了 + 产物变了 + 业务统计没变」。它对应的是报告里的 `UNCHANGED KEY METRICS`（1899 / 34 / 1865 一个没变），不是 `contract_changed_output_unchanged`。把它写成后者的例子会让人以为「合同升级不该改 SHA」——那正好是反的。
