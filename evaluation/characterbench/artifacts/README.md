# CharacterBench 发布产物说明

本目录记录不可由规则代码单独重建、需要版本化冻结的发布产物约定。

当前正式产物分三类：

```text
P snapshot
A5 target linking
A5 benchmark
```

每类产物都采用：

```text
preview → rc1 → v1.0
```

## 1. P snapshot

由 #10 A3-L2 发布：

- `persona_snapshot_preview`
- `persona_snapshot_rc1`
- `persona_snapshot_v1.0`

只有 `human_confirmed` 约束可以进入任一 snapshot。

## 2. Target linking

由 #22 A5-Target 发布：

- `target_linking_preview`
- `target_linking_rc1`
- `target_linking_v1.0`

每条关联必须绑定具体 `persona_snapshot_version`。

## 3. Benchmark

由 #12 A5-Bench 发布：

- `benchmark_preview`
- `benchmark_rc1`
- `benchmark_v1.0`

benchmark 不得反向修改 P snapshot。

## 4. Manifest 最小字段

每个发布产物至少记录：

- artifact type；
- release stage；
- artifact version；
- schema version；
- upstream artifact versions；
- input SHA-256；
- artifact SHA-256；
- included scope；
- unresolved counts；
- reviewer；
- release timestamp。

## 5. 存储原则

- 可由代码和固定输入完全重建的临时产物不提交；
- 人工确认、发布 manifest 和不可重建审核结论必须版本化；
- preview 不得伪装为正式生产产物；
- rc1/v1.0 不得原地覆盖；
- 产物可用性由其 manifest 和版本决定，不由上游 Issue 是否关闭决定。