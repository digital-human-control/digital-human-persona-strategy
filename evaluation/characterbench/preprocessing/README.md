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

清洗后的 A3-L1 输入位于：

```text
layer1_output/characterbench_cleaning/v0.3/all_processed_records.json
```

其当前冻结 SHA-256 为：

```text
08044c9c956d6bf8e193a06ae469406e2858e72501be1fc40827a49465c6d3a1
```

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

A3-L1 必须读取 v0.3 的 `all_processed_records.json`，不得读取历史内置人工审核输出。

v0.3 相对 v0.2 的唯一结构变化是 `processing_metadata.mapping_eligibility`（#39）——A3 据它决定映射准入，缺失即 fail-fast，不得当作 eligible 放行。旧冻结 SHA `e24c9256…` 对应 v0.2，属 4.16 及之前的历史身份，不再是当前输入。