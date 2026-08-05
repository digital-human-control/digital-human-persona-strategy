# CharacterBench A1 数据预处理

本目录保存 `attribute_consistency_bot_test` 250 条记录的离线清洗规则、审核任务生成逻辑和回归检查。

该流程生成 **A1 可复现规则基线**，不等于人工审核冻结版，也不负责 persona constraint 映射。

## 输入

```text
data/characterbench/raw/attribute_consistency_bot_test.json
```

## 运行清洗

**官方入口是 `python -m ...`，从仓库根目录执行。不承诺直接文件路径执行**
（`python evaluation/characterbench/preprocessing/xxx.py`）。

原因：本包的模块会从仓库根导入共享组件（如 `evaluation.characterbench.artifact_io`
的字节序列化合同，见 `#35`）。以文件路径直接执行时 `sys.path[0]` 是脚本所在目录、
不含仓库根，导入会失败。`-m` 形式没有这个问题。

这条约定由 `tests/evaluation/characterbench/test_module_entrypoints.py` 钉住——
导入方式将来若再变动，唯一被承诺的入口会立刻转红。

从仓库根目录执行：

```bash
python -m evaluation.characterbench.preprocessing.characterbench_pipeline \
  --input data/characterbench/raw/attribute_consistency_bot_test.json \
  --output-root layer1_output/characterbench_cleaning
```

`--output-root` 是本次运行的**导出目录**，按产物版本分子目录：

```text
<output-root>/v0.3/all_processed_records.json
```

它不是 A3 的正式输入。**A3-L1 消费的 canonical 输入固定在：**

```text
data/characterbench/processed/all_processed_records.json
```

导出目录里的文件必须**提升**到这个路径才生效，同目录的 `manifest.json` 记录被提升那一份的身份。提升后以下**四个** SHA-256 锚必须相等，否则说明有一份没跟上：

```text
<output-root>/v0.3/all_processed_records.json     导出产物
data/characterbench/processed/all_processed_records.json   canonical 输入
data/characterbench/processed/manifest.json 的 sha256 字段  canonical 登记
evaluation/characterbench/audits/layer1_v4_17/manifest.json 的 input_sha256  发布合同
```

**4.17 目标冻结值**（v0.3 / `processing_version = 0.3.0`）：

```text
sha256 = 08044c9c956d6bf8e193a06ae469406e2858e72501be1fc40827a49465c6d3a1
bytes  = 4463156
```

> 提升这一步目前是手工的，没有生成器也没有自动的一致性门禁。所以改动 A1 之后
> 必须记得重新导出并提升，否则 A3 会拿着旧产物跑。**不会静默出错**：v0.2 及更早
> 的产物没有 `mapping_eligibility` 字段，A3 的输入门禁会直接 fail-fast
> （见 `mapping/eligibility_gate.py`）。补上自动门禁属于后续项。

## 回归验证

```bash
python -m evaluation.characterbench.preprocessing.regression_check \
  data/characterbench/raw/attribute_consistency_bot_test.json
```

或运行：

```bash
python -m pytest tests/evaluation/characterbench/preprocessing -q -p no:cacheprovider
```

## 当前职责边界

A1 负责：

- 原始数据清洗和稳定 `record_uid`；
- 数据质量与角色分类审核任务生成；
- 规则基线、任务队列和 provenance 的可复现性；
- 为 A2、A6 和 A3-L1 提供稳定输入。

A1 不负责：

- A2/A6 的最终人工或 LLM 审核结论；
- A3 的关系 owner、constraint type 或映射风险判断；
- A5 的 benchmark target constraint 关联。

## 已知待重构项

- `characterbench_pipeline.py` 与 `legacy_rules.py` 仍包含历史人工审核字典；
- 人工决定需要按 Issue #6 外置为独立 decision 文件；
- decision 匹配应使用 `record_uid + task_type`，不能继续依赖 `source_index`；
- 词面弱支持只属于 A2/A6 数据质量诊断，不得参与 A3 映射风险定级。

A3-L1 必须读取 canonical 路径 `data/characterbench/processed/all_processed_records.json`，不得读取历史内置人工审核输出。

4.17 正式运行**要求**该 canonical 路径在部署后承载 v0.3 产物。**在部署提升完成前，该路径可能仍是 v0.2**；此时 4.17 的输入门禁会 fail-fast，**不得把这种门禁失败解释为代码回归**——它恰恰说明门禁在起作用。提升是一个本地受控部署动作，仓库无法证明它已完成，因此这里描述的是要求与部署状态边界，不是既成事实。

v0.3 相对 v0.2 的唯一结构变化是 `processing_metadata.mapping_eligibility`（#39）——A3 据它决定映射准入，缺失即 fail-fast，不得当作 eligible 放行。旧冻结 SHA `e24c9256…` 对应 v0.2，属 4.16 及之前的历史身份，不再是当前输入。