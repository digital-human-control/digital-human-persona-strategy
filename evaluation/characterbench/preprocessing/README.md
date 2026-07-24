# CharacterBench A1.5 数据清洗

本目录保存 `attribute_consistency_bot_test` 250条记录的离线清洗规则和回归检查。
该流程生成A1.5规则基线，不等于人工审核冻结版。

## 输入

```text
data/characterbench/raw/attribute_consistency_bot_test.json
```

## 运行清洗

从仓库根目录执行：

```bash
python -m evaluation.characterbench.preprocessing.characterbench_pipeline \
  --input data/characterbench/raw/attribute_consistency_bot_test.json \
  --output-root layer1_output/characterbench_cleaning
```

清洗后的A3输入位于：

```text
layer1_output/characterbench_cleaning/v0.2/all_processed_records.json
```

其预期SHA-256为：

```text
e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f
```

## 回归验证

```bash
python -m evaluation.characterbench.preprocessing.regression_check \
  data/characterbench/raw/attribute_consistency_bot_test.json
```

或运行pytest：

```bash
python -m pytest tests/evaluation/characterbench/preprocessing -q -p no:cacheprovider
```

## 当前边界

- `characterbench_pipeline.py`与`legacy_rules.py`是A1.5可复现基线；
- 词面弱支持仅作为诊断信号，不单独触发`quality_status=review`；
- 当前源码仍包含历史人工审核字典，完整A1审核溯源外置重构仍属于后续任务；
- A3 Layer1应读取v0.2的`all_processed_records.json`，不要读取v1.0目录的审核后输出。
