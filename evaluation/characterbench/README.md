# CharacterBench 离线评测与数据建设

本目录承载 CharacterBench 的离线映射、审计和发布元数据，不进入
`pipeline.py` 的在线对话调用链。

## 目录

```text
characterbench/
├─ mapping/                 # A3 Layer1 规则映射与发布校验
├─ audits/                  # 与输入和映射版本绑定的审计资产
│  └─ layer1_v4_14/
└─ artifacts/               # 正式发布快照说明；默认不保存可重建产物
```

## 本地输入

处理后数据不提交到 Git。将输入放在：

```text
data/characterbench/processed/all_processed_records.json
data/characterbench/processed/manifest.json
```

仓库通过 `/data/` 忽略整个本地数据目录。当前 v1 输入的 SHA-256 为：

```text
e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f
```

## 运行

```bash
python -m evaluation.characterbench.mapping.run_layer1 \
  data/characterbench/processed/all_processed_records.json \
  layer1_output

python -m evaluation.characterbench.mapping.verify_release_csv \
  data/characterbench/processed/all_processed_records.json \
  --audit-file evaluation/characterbench/audits/layer1_v4_14/auto_mapped_audit.json
```

`layer1_output/` 是可重建的临时结果，默认不提交。映射规则、验收边界与
Layer1.5 接口说明分别见
[`mapping/README.md`](mapping/README.md) 和
[`../../docs/characterbench/layer1_5_design.md`](../../docs/characterbench/layer1_5_design.md)。
