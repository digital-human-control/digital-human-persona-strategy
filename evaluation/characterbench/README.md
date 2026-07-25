# CharacterBench 离线评测与数据建设

本目录承载 CharacterBench 的离线数据预处理、A3 人设约束构建、审计和发布元数据，不进入 `pipeline.py` 的在线对话调用链。

## 目录

```text
characterbench/
├─ preprocessing/             # A1：数据预处理与审核任务生成
├─ mapping/                   # A3-L1 规则映射与 A3-L1.5 数据契约
├─ audits/                    # 与输入、规则和映射版本绑定的审计资产
│  ├─ layer1_v4_14/           # 34 条 auto_mapped 审计记录 + 该版本 manifest
│  └─ layer1_v4_15/           # 仅 manifest：4.15 流水线发布，复用 v4.14 审计记录
└─ artifacts/                 # P snapshot / benchmark 发布说明
```

审计记录留在 `layer1_v4_14/` 不动。#24 没有改动规则层、`dedup_key()` 或 candidate ID，34 条记录逐条仍然有效，`layer1_v4_15/manifest.json` 通过 `reused_audit_artifact` 加 SHA-256 指向它，而不是复制一份。`verify_release_csv.py` 的 `_AUDIT_FILE` 仍指向 v4.14 那份，未改动。

## 离线链路

```text
A1 preprocessing
  ├─→ A2 / A6 数据质量与角色分类审核
  └─→ A3-L1 规则候选
             ↓
          A3-MC 映射风险校准
             ↓
          A3-L1.5 LLM 关系归属预标注（可选）
             ↓
          A3-L2 人工确认并发布 P snapshot
             ↓
       A5-Target / B2-SIGNAL
```

A3-L1.5 不进入在线调用链，也不读取 benchmark 标签。

## 本地输入

处理后数据不提交到 Git。将输入放在：

```text
data/characterbench/processed/all_processed_records.json
data/characterbench/processed/manifest.json
```

仓库通过 `/data/` 忽略整个本地数据目录。当前固定输入 SHA-256：

```text
e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f
```

当前统计：

```text
input_records = 250
mapping_candidates = 1899
auto_mapped = 34
needs_review = 1865
```

这些统计只适用于上述固定输入。A1 产物变化后必须重新生成 manifest 和下游统计。

## 运行 A3-L1

```bash
python -m evaluation.characterbench.mapping.run_layer1 \
  data/characterbench/processed/all_processed_records.json \
  layer1_output
```

运行发布审计校验：

```bash
python -m evaluation.characterbench.mapping.verify_release_csv \
  data/characterbench/processed/all_processed_records.json \
  --audit-file evaluation/characterbench/audits/layer1_v4_14/auto_mapped_audit.json
```

## 发布审计边界

发布审计池始终定义为全部：

```text
mapping_status == auto_mapped
```

不得使用 MR5 或其他 `mapping_risk_tier` 缩小审计范围。风险分层与发布门禁正交。

## 产物状态

- `layer1_output/`：可重建临时结果，默认不提交；
- `audits/`：版本化规则审计与 manifest；
- P snapshot：由 #10 A3-L2 按 preview / rc1 / v1.0 发布；
- target linking：由 #22 A5-Target 按阶段发布；
- benchmark：由 #12 A5-Bench 按阶段发布。

详细说明：

- [`preprocessing/README.md`](preprocessing/README.md)
- [`mapping/README.md`](mapping/README.md)
- [`../../docs/characterbench/layer1_5_design.md`](../../docs/characterbench/layer1_5_design.md)
- [`../../docs/architecture.md`](../../docs/architecture.md)