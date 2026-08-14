# A3-MC PR4 决策摄入合同（Issue #24 第二阶段 PR4）

**状态：** contract excavation 产物，写在实现之前。本文档冻结 PR4 的输入合同、
摄入判据、产物 seam 与验收面分层；**不包含实现**。

**适用范围：** `completed_decisions.json` 的摄入、校验、计数派生，以及由此产生的
`annotation preview.N` / `final`。不适用于公开 `calibration_manifest` 自身 SHA 的
外部载体（属 [`#32`](https://github.com/digital-human-control/digital-human-persona-strategy/issues/32)），
也不适用于 A1 版本字段 authority（属 [`#66`](https://github.com/digital-human-control/digital-human-persona-strategy/issues/66)）。

**引用而不复制。** 已由 `#37`、设计文档 §6、PR2 实现冻结的内容，本文档只给出指针。
复制一份就是第二事实源——那正是本合同一路在防的东西。

---

## 0. 本次 excavation 发现的三处既有合同缺口

三处都是**开工前发现的既有冲突/缺口**，不是 PR4 实现自行选择 schema。按 PR3 §9.2
双 root 补正的先例，先改合同再写代码。

### 0.1 数组键名：`records` → `decisions`

| 出处 | 原文 | 处置 |
| --- | --- | --- |
| `#24` 正文 JSON 示例 | `"decisions": []` | **保留，裁定为正式 wire key** |
| design §6.5:764 | `decisions.records` | **改为 `decisions.decisions`** |

全仓各一处，互相矛盾；仓库内不存在任何 `completed_decisions.json`，因此无向后兼容成本。

裁定理由不是「`#24` 级别更高」，而是 authority 分工：decision entry 若使用
`records[]` 并携带 `rule_output` / `source_occurrences`，就复制了一份本应以 PR3
私有批次为权威的机器事实。随后 `batch.source_occurrences` 与
`decisions[].source_occurrences` 之间**无法判定信谁**，且被篡改的副本可以自己证明
自己合法（`evidence_span` 对着副本做子串校验必然通过）。

**不兼容两种键名。** 不写 `payload.get("decisions", payload.get("records"))`。

### 0.2 顶层字段：六个 → 七个

design §6.5:723-730 的字段表缺 `decision_schema_version`，而 `#37`:572 已要求
`preview.N.source_decision_artifact` 暴露该字段。缺口的后果：PR4 只能凭实现硬填
`"a3_mc_completed_decisions_v0.1"`，该字段便无法证明**本次实际摄入的文件是什么
schema**——它会在任何输入下都报同一个值，退化成一句自我复述。

**裁定：`decision_schema_version` 为第七个必填顶层字段，不允许缺省推断。**

### 0.3 `pending` 不得出现在 `completed_decisions.json`

`#24` 两处文本的适用域原先不清楚：`#24`:106 说 `completed` 表示「文件内每条记录都
已完成审核」，而验收清单又说「决策状态允许 `human_confirmed` / `rejected` /
`unsupported` / `pending`」。

**裁定：按 artifact domain 分层，两句话各自适用于不同的域。**

```text
CalibrationRecord / HumanAnnotation 域（内存与私有批次）
    human_confirmed / rejected / unsupported / pending        ← 四态，不收窄

           │ 人工完成审核后写入
           ▼

completed_decisions.json.decisions[] 域（摄入输入）
    human_confirmed / rejected / unsupported                  ← 仅三种终态
```

`pending` **不得显式写入** `completed_decisions.json`；未覆盖 candidate 由 PR4 按
「批次 candidate 集合 − `decisions[]` 覆盖集合」之差派生为 `pending`。

**不删除 `pending` 枚举，不收窄 PR2 的 `AnnotationDecision`。** PR3 批次初始记录
必须能表达 `pending`（`HumanAnnotation.pending()` 与冻结的 8 键 wire shape 都需要它）。
修的是 `#24` 那句验收文字的适用域，不是 PR2 的模型。

---

## 1. Authority chain

```text
PR4 支持的 schema authority
    │   生产常量 DECISION_SCHEMA_VERSION = "a3_mc_completed_decisions_v0.1"
    │   回答「当前 PR4 能理解哪一版 wire schema」
    ↓ exact equality，缺失 / 非 str / 未知版本一律 fail closed
completed_decisions.json.decision_schema_version
    │   回答「这份文件声称自己是哪一版」
    ↓ 验证通过后的 parsed artifact
preview.N.source_decision_artifact.decision_schema_version
        投影已验证的输入值
```

两个 authority 职责不同，不构成第二事实源：一个是 **parser capability**，一个是
**artifact 自我版本绑定**。

**投影不得替换为常量。** `preview.N` 写的必须是从输入读到并已通过校验的那个值，
不是模块常量。当前唯一合法版本只有一个，两种写法**在当前 fixture 上同解**——这正是
PR3 反复踩到的缺陷族，因此必须用 sentinel 而非相等性证明（见 §8.2）。

**未来 v0.2 走显式 version dispatch。** 不得把未知版本按 v0.1 尝试解析。

### 1.1 机器事实的唯一权威

```text
decision.mapping_candidate_id
        ↓ 查找
PR3 私有批次中匹配的 CalibrationRecord   ← 机器事实唯一权威
        ↓
source_occurrences  →  验 evidence（子串、occurrence 归属）
rule_output         →  验 matches_rule_output
persona_id / batch / selection_group  →  业务校验
```

**永远不从 decision 文件读取上述机器字段。** 实测确认该路径可执行：
`schema.py:395` 序列化 `source_occurrences`；`SOURCE_OCCURRENCE_TO_DICT_KEYS`（12 键）
含 `source_fact_text`，`validation.py:84` 的精确子串校验可直接对批次权威运行。

> design §4.2「`source_occurrences` 不进主产物」指的是 **A3-L1 的
> `layer1_candidates.json`**，不是校准批次。批次含该字段，已由
> `CALIBRATION_RECORD_KEYS`（10 键）冻结。

---

## 2. 顶层 exact schema

```json
{
  "decision_schema_version": "a3_mc_completed_decisions_v0.1",
  "calibration_batch_version": "a3_mc_batch_v0.1",
  "private_batch_bundle_sha256": "...",
  "batch_bundle_digest_version": "batch_bundle_digest_v1",
  "covers_full_batch": false,
  "covered_candidate_count": 58,
  "batch_total_candidate_count": 149,
  "decisions": []
}
```

**七个必填字段 + `decisions`，exact schema，未知顶层键 fail closed。**

### 2.1 键序不进字节合同

`completed_decisions.json` 是**输入**，由本仓库之外的人工标注流程产生。对输入强制
键序既无法执行也无意义。

**但身份仍然是字节身份：**

```text
source_decision_artifact.sha256 = sha256(completed_decisions.json 的 read_bytes())
```

**绝不 `json.loads → dumps → hash`。** 与 A1 `input_sha256` 对原始文件字节取值同源。
PR3 已有的反证（对同一真实输入，raw SHA `08044c9c…` vs roundtrip SHA `485ddb50…`）
原样复用为方法论证据，PR4 不需要重新构造这个反例，只需在自己的路径上钉一次。

因此键序重排会改变 SHA，从而改变已发布 preview 的绑定——这是正确行为，不是缺陷。

---

## 3. `decisions[]` entry exact wire

```json
{
  "mapping_candidate_id": "...",
  "annotation": { "…": "HUMAN_ANNOTATION_KEYS 8 键，PR2 已冻结" }
}
```

### 3.1 恰好两个键

`mapping_candidate_id` + `annotation`。**多一个键 fail closed，少一个键 fail closed。**

尤其：出现 `rule_output` / `source_occurrences` / `persona_id` / `character_name` /
`mapping_risk_tier` / `mapping_risk_flags` / `batch` / `sampling_reason` 中任意一个
即拒绝——**不是忽略**。忽略会让一份携带被篡改机器事实的文件"看起来被接受了"，
而拒绝把「这里不该有第二份权威」变成可执行判据。

### 3.2 `annotation` 复用 PR2 冻结形状

`HUMAN_ANNOTATION_KEYS`（8）：`decision` / `matches_rule_output` / `owner` /
`corrected_constraint` / `evidence` / `reviewer` / `review_timestamp` / `note`。
嵌套结构同样 exact：`OWNER_ANNOTATION_KEYS`（2）、`CORRECTED_CONSTRAINT_KEYS`（8）、
`EVIDENCE_ANNOTATION_KEYS`（2）。

**PR4 不重新定义单条 decision 的语义规则。** `validation.py:102-159` 已实现并测过：
`human_confirmed` → `owner.role == persona` + `corrected_constraint` 必填 +
`matches_rule_output` 与 `rule_output.semantic_tuple()` 派生比较；
`rejected` / `unsupported` → `corrected_constraint` 必须为 `null`；
`evidence.occurrence_id` 必须属于当前候选；`evidence_span` 必须是来源原文精确子串；
重复 `occurrence_id` fail closed。

### 3.3 摄入路径：嫁接而非重写

```text
批次 JSON  →  反序列化 CalibrationRecord（机器事实）
                        │
decision.annotation ────┤ 替换 annotation 字段
                        ↓
            validate_calibration_record(grafted)   ← 复用 PR2 已冻结校验
```

**PR4 不得复制 `validation.py` 的任何判据。** 复制出来的第二份会各自漂移，而
漂移的那条正好会是出事的那条。

### 3.4 terminal-decision 域门禁（已冻结，见 §0.3）

`decisions[].annotation.decision` 只允许 `human_confirmed` / `rejected` /
`unsupported`。出现 `pending` 即 fail closed。

#### 3.4.1 这道门禁是承重的，不是补强

**实测：一条格式良好的 `pending` 会完整通过 PR2 校验且不产生任何问题。**

```python
# validation.py:113-119
if annotation.decision is AnnotationDecision.PENDING:
    fields = (matches_rule_output, owner, corrected_constraint,
              evidence, reviewer, review_timestamp, note)
    return [] if all(v is None for v in fields) else ["pending 时全部人工字段必须为 null"]
```

第 119 行是**提前 return**：七个人工字段全为 `null` 时直接返回 `[]`，下游
`_required_review_fields` / `_validate_evidence` / 三分支状态矩阵**一行都不执行**。

而"七个字段全为 null"正是 `HumanAnnotation.pending()` 的输出，也正是任何人从
PR3 批次模板导出、只填了一部分条目时会留下的形态。

因此**若不设专门门禁，最可能出现的真实错误文件会被静默接受**：那些 candidate 被
计入 `covered`，而实际上没有任何人看过它们——正是 design §6.5:784 点名为最危险的
那一种（「有一条候选从未被人看过」）。

> 这比"靠 `pending` + `reviewer` 非空间接炸掉"更严重：间接炸掉至少还会红，
> 而格式良好的 `pending` 连红都不会红。

#### 3.4.2 必须是独立的错误类别

门禁要有自己的断言与可唯一定位的诊断（例如
`completed_decisions.decisions[] 不接受 pending`），**不得依赖把整条 annotation
喂给现有 validator 时"碰巧"失败**。理由见上：格式良好时根本不会失败；而即使在
格式不良的情形下靠间接失败，日后有人把字段补成合法 pending 形状，它又会通过。

#### 3.4.3 反向证明：域分层，不是删枚举

```text
同一个 HumanAnnotation.pending()
    在 CalibrationRecord 域   → 合法    （已有 test_validation.py:44
                                          test_pending_record_is_valid 断言 == []）
    在 ingestion 域           → 非法    （PR4 新增门禁）
```

两条断言并置，直接证明这是 **artifact domain 分层**，而不是收窄了 PR2 的枚举。
缺了前一半，门禁看起来就像"`pending` 到处都非法"，日后极易被"顺手"改成删枚举。

---

## 4. 批次读取器（全仓第一个）

实测：`grep from_dict` 全仓为空；`calibration/` 内仅有的两处 `json.loads` 都明确
声明不参与身份计算（`serialize_batches.py:352`「只用于交叉核对计数，**不得**参与
SHA」；`privacy_gate.py:188`「不 `json.loads`、不重序列化」）。

**没有任何既有代码把批次读回来过。** 这是 PR4 新增的最大风险面，也是第二事实源
最容易长出来的地方。

### 4.1 两层严格分层

```text
第一层  字节身份层
        raw = path.read_bytes()
        build_bundle_identity_v1(batch1_raw, batch2_raw)   ← 复用 PR3 冻结实现
        用途：验证 decisions.private_batch_bundle_sha256

第二层  语义反序列化层
        json.loads(raw) → CalibrationRecord
        用途：取机器事实供 §3.3 嫁接校验
```

**第二层的产物永不回流到第一层。** 不得出现
`sha256(json.dumps(json.loads(raw)))`——那会绕掉 PR3 刚冻结的字节合同。

#### 第一层并非"完全不碰 JSON"

实测 `serialize_batches._file_identity`：SHA 取 `hashlib.sha256(raw)`（纯字节），
但同一函数**确实**做一次 `json.loads(raw.decode("utf-8"))`，用于取
`calibration_batch_version` 并交叉核对 `record_count` 声明值与 `len(records)`。
这是 PR3 已冻结的行为，PR4 复用它而不改它。

因此第一层的准确表述是：

```text
身份        sha256(raw)                            纯字节，永不重序列化
第一层附带   最小结构读取（version + record_count） PR3 冻结的交叉核对
第二层      完整语义反序列化 → 领域对象            PR4 新增
```

推论：**语法损坏的 JSON 在第一层就会失败**，不会留到第二层。所以"字节身份 vs 语义
身份"的可证伪形式**不是**「坏 JSON 也能过第一层」，而是这两条：

- `records[]` 里塞结构非法的对象、但 `record_count` 与 version 正确 → **第一层通过**
  （证明第一层不做语义校验）；
- 只改空白字符、JSON 语义完全等价 → **bundle SHA 必须改变**
  （证明身份是字节身份，直接证伪 `sha256(json.dumps(json.loads(raw)))`）。

### 4.2 「不重算 batch SHA」需要精确化

用户裁定中的这一表述要区分两种重算，二者性质相反：

| | 判定 |
| --- | --- |
| **verifier 重算**：从磁盘原始字节重新计算 bundle digest，与文件声明值比对 | **必须做。** design §6.5:762 的断言就是这个；这是 verifier 存在的理由 |
| **producer 重算**：把重序列化/内存对象作为摘要输入 | **禁止。** 这才是第二事实源 |

PR4 属于前者。摘要算法仍只有一个实现——`build_bundle_identity_v1`，它只收 bytes
并拒绝调用方传入 `sha256` / `record_count`。

### 4.3 文件→字节映射必须钉住

`build_bundle_identity_v1` 内部按 `BATCH_BUNDLE_PATHS_V1` 与传入字节 `zip`。
读取器若把 `batch2.json` 的字节传到第一个位置，摘要会静默地按错误 path 标注。
该错误会导致摘要不匹配（fail closed，行为正确），但需要一条测试证明读取器的
映射方向，而不是依赖"恰好会失败"。

### 4.4 `occurrence_id`：磁盘声明值 vs 派生重算值

序列化产物是 `{"occurrence_id": …, **11 个 canonical 字段}`（`SOURCE_OCCURRENCE_TO_DICT_KEYS`
12 键），而 `occurrence_id()` 是**派生属性**——重建时只能传 11 个 canonical 字段。

```text
磁盘声明的 occurrence_id
        ↓  exact compare  ↑
                          从 canonical 11 字段重建 SourceOccurrence
                                  ↓
                          调用冻结的 occurrence_id()
```

**不一致即 fail closed。** 直接丢弃磁盘上那个值，被篡改的 `occurrence_id` 就静默无效；
更糟的是 decision 文件里的 `evidence.occurrence_id` 若引用的正是被篡改值，会以一个
与真实原因无关的理由被拒（"不属于当前候选"）。

职责边界：

    SourceOccurrence.from_canonical_payload()   什么输入能够构成我（只收 11 字段）
    batch reader                                磁盘声明的派生 ID 是否与重建对象一致

**`occurrence_id` 不进 `from_canonical_payload()` 的入参。** 它不是构造输入；让 mapping
层知道"某个 calibration batch 的 wire 额外带 occurrence_id"，等于把 calibration 的
序列化关切泄漏进 mapping core。

### 4.5 `from_dict()` 是结构反序列化，不是业务有效性证明

```text
CalibrationRecord.from_dict()      exact keys / 类型 / enum 解析 / nested 恢复
                                   结构上不可能构造的状态（未知 enum 值）fail closed
validate_calibration_record()      pending/terminal 字段矩阵、evidence、owner、
                                   corrected_constraint 等既有业务不变量
```

**不要在 `from_dict()` 里把 `validate_calibration_record()` 跑一遍。** 那会把「解析
失败」与「解析成功但业务非法」两个阶段重新混在一起，而 PR4 的整条链路正是靠这两个
阶段可区分才能定位问题。

### 4.6 LIMITATION-PR4-BATCH-RELEASE-AUTHENTICITY

```text
private_batch_bundle_sha256 的重算与比对**证明**：
    completed_decisions.json 所声明的目标批次
    与本次实际摄入的私有 batch bytes 一致。

它**不证明**：
    这些 batch bytes 就是该 calibration release 的权威发布批次。

若 batch bytes 与 decision artifact 被同时替换、并重新生成互相匹配的摘要，
PR4 的局部绑定检查仍然自洽。

外部真实性 / freshness 由 #32（calibration_manifest 外部哈希与一致性门禁）负责。
PR4 不复制该 authority。
```

验收措辞因此受限：只能写
**`PR4 proves decision ↔ supplied private batch content binding`**，
不得写成 `PR4 proves authentic calibration batch`。两者差别很大。

沿用 provenance registry 与 §6.2 的先例——**写清楚不假装能做到的事**。

### 4.7 批次一律只读

`#23` sidecar 不写回批次正文（design §6.6:827），**PR4 同样不写回**。任何写回都会
改变 `batch1.json` / `batch2.json` 字节，使 `private_batch_bundle_sha256` 失效，
进而让所有已产生的 decision 文件失配。

---

## 5. 摄入判据与计数派生

### 5.1 直接沿用 design §6.5:760-800

不重新裁定，只列指针：批次版本一致、digest 版本一致、bundle 摘要一致；
decision ID 无重复（`len(ids) == len(set(ids))`）；无外批次混入（`⊆ batch_id_set`）；
`covered_candidate_count` 与 `batch_total_candidate_count` 派生后断言；
`covers_full_batch == (decision_id_set == batch_id_set)`；envelope 组归属与所在文件
一致（`BATCH1_GROUPS` / `BATCH2_GROUPS`）。

**覆盖按 ID 集合判定，不比数量**（§6.5:784 的三种反例论证原样有效）。

### 5.2 「缺失候选」不是错误

**missing ≠ fail closed。** design §6.5:807：阶段性摄入是合法状态，未覆盖候选继续
计为 `pending`。只有 duplicate 与 unknown 才 fail closed。

### 5.3 计数口径已冻结为 candidate 口径

`#37`:587 `sum(source_decision_counts.values()) == batch_total_candidate_count`
（= 149）。**不是 occurrence 口径**——1882 候选 / 1961 occurrence 是不同的数。

### 5.4 完整派生公式

`pending` 域非法（§3.4）后，公式唯一：

```text
covered_ids               = decisions[] 中的 candidate ID 集合
human_confirmed/rejected/unsupported = covered_ids 中对应终态的计数
pending                   = batch_total_candidate_count - len(covered_ids)
covers_full_batch         = (covered_ids == batch_id_set)
source_annotation_complete = (pending == 0)
```

四项全部**派生**，均不读输入声明值；输入声明的
`covers_full_batch` / `covered_candidate_count` 只作为**待核对的声明**，
与派生值比对后失配即 fail closed（design §6.5:778-781）。

`source_decision_counts` 仍是四键（`#37`:586「不多不少」），`pending` 在**这里**
合法——它是 annotation state 域的计数，不是 decision 文件域的条目。

### 5.5 一个新出现的等价关系：是交叉校验，不是可省略的冗余

已断言 `covered_ids ⊆ batch_id_set`（§6.5:776），因此在 §3.4 冻结之后：

```text
covers_full_batch  ⟺  covered_ids == batch_id_set
                   ⟺  len(covered_ids) == len(batch_id_set)     （因为是子集）
                   ⟺  pending == 0
                   ⟺  source_annotation_complete
```

**两者恒等。** 这不是缺陷——两个布尔量由**不同来源独立派生**（一个来自 ID 集合
相等，一个来自计数相减），二者必须始终一致，因此应当**显式断言其相等**：一旦
不等，说明集合运算与计数派生之间出了问题。

**但测试不得拿它们相等当作任一方计算正确的证据。** `covers_full_batch == true and
source_annotation_complete == true` 这种断言在正确实现与多种错误实现上**同解**，
正是 PR3 反复踩到的缺陷族。区分两者必须靠构造二者本应不等的注入
（例如篡改 `batch_id_set` 或 `covered_ids` 其一）并证明断言转红。

---

## 6. 累计 snapshot 与一条明文登记的能力缺口

### 6.1 每份 decision 文件是累计快照，不是 delta

当前合同中 `source_decision_artifact` 是**单个文件引用**（`#37`:570-577），不是
artifact 列表；也不存在 `previous_decision_artifact` 或链式状态。因此若文件是
delta，preview.2 就无法用单一引用证明它报告的 35 completed 从何而来——前 20 条的
authority 会凭空消失。

```text
第一次   decisions = 20 条
第二次   decisions = 前 20 + 新 15 = 35 条      ← 累计，不是只写新增的 15
最终     decisions = 全 149 条
```

这是现有 schema 唯一自洽的解释，不是新增需求。

### 6.2 明文登记：跨 snapshot 单调性当前不可验证

```text
LIMITATION-PR4-SNAPSHOT-MONOTONICITY

单次 snapshot   自洽可验证（§5 全部判据）
跨 snapshot     单调性不可验证

原因：不存在 previous_decision_artifact / decision_artifacts[] / 链式状态。
      PR4 读到的只有「这一份文件」与「批次」，看不见上一次 preview 引用了什么。

后果：覆盖集合收缩（preview.3 少于 preview.2）、
      source_annotation_complete 由 true 退回 false，PR4 无法检测。

处置：登记，不伪造链式保证。为一个尚未冻结的历史单调性要求把 PR4 扩成
      decision registry / version-chain 系统，是把范围换成了另一个问题。
```

沿用 provenance registry 的先例——**写清楚不假装能做到的事**，而不是让实现默默决定。

---

## 7. `preview.N` / `final` builder seam

### 7.1 不把 preview.0 builder 改成 optional-argument 巨函数

PR3 的 `build_annotation_preview0_v1` 带有 preview.0 **特有**不变量
（`#37`:590-593：`source_decision_artifact is None`；三个已决计数为 0；
`pending == batch_total_candidate_count`）。加可选参数会把这些已 58/58 冻结的语义
松掉。

```text
        共享纯函数：annotation state 公共字段的构造与校验
              ↑                              ↑
   PR3 preview.0 strict wrapper      PR4 preview.N / final builder
   （保留 preview.0 特有不变量）      （消费已验证的 decision artifact）
```

### 7.2 `final` 的产生条件

design 已冻结：仅当 `source_decision_artifact.covers_full_batch == true`
且 `source_decision_counts["pending"] == 0`。

### 7.3 不可覆盖，只新增

`#37`:599。PR4 复用 PR3 的 exclusive no-overwrite writer（`io/writer.py`），
新增 `preview.1` / `preview.2` / … / `final`，旧状态文件继续保留。
**这与 writer 的 `open("xb")` 语义天然一致，不需要新的写出模式。**

### 7.4 decision 文件永远是私有产物

`privacy_gate.py:224` 把 `evidence` / `source_occurrences` / `source_fact_text` /
`raw_fact_text` 列为公开产物禁止结构键；decision 文件携带
`evidence.evidence_span` = 真实原文精确子串。因此它**不得进入公开 root**，
PR4 的写出边界要挡住。`preview.N` 中的 `source_decision_artifact.sha256` 是摘要
不是正文，可以公开。

---

## 8. 验收面分层

### 8.1 分层表

| 验收层 | PR4 merge 前 | 用途 |
| --- | --- | --- |
| 合成 partial / full | **必须** | 证明算法全部分支 |
| 合成 mutation / fail-closed | **必须** | duplicate / wrong bundle / wrong IDs / wrong counts / unknown key / 缺字段 |
| 真实批次 identity 与 binding | **必须**（本地私有） | 证明 PR4 真能消费 PR3 已发布格式 |
| 真实 partial 成功摄入 | **条件性** | 仅当存在真正由人完成的判断 |
| 真实 full 149 | **NOT TRIGGERED** | 人工审核完成后才执行 |

### 8.2 合成规模必须避开真实数字

PR3 已建立此纪律：`test_annotation_preview0.py:72` 原文即要求同时抓「硬编码 149、
从 manifest 读值、从 batch payload 重算、沿用……」四种走样，合成规模用 13。

**PR4 应选一个既非 149 也非 13 的规模**（例如 total = 7，partial = 3），否则
跨文件复制粘贴这一档抓不到。真实环境负责证明 `batch total == 149` 与 bundle
identity；合成环境负责证明算法不依赖 149 这个数字。**两层不混。**

### 8.3 不为验收伪造真实标签

若尚不存在真正由人完成判断的 candidate，**不得**给真实 CharacterBench candidate
填 `human_confirmed` / `rejected` 以让测试跑通。那会制造「真实 candidate ID +
看似合法的人工 decision + 实际是测试造的」——极易在日后被误当作真实校准资产。

无真实人工决定时，真实环境仍可完整验证**拒绝路径**：wrong bundle、wrong candidate、
duplicate、wrong total、wrong schema version。成功路径由合成 fixture 覆盖。

### 8.4 `REAL-FULL-149` 登记格式

```text
REAL-FULL-149: NOT TRIGGERED

Trigger:
  canonical human completed_decisions for a3_mc_batch_v0.1
  covers all 149 candidates.

Required before:
  - calibration_annotation_v0.1-final publication
  - #24 final calibration completion
```

沿用 `#6B-4` 的 NOT TRIGGERED 先例：没有触发条件就登记没触发，不伪造一次触发。

### 8.5 前置：canonical 私有批次目前不在磁盘上

实测 `data/characterbench/` 只有 `private/` `processed/` `raw/`，
**无 `calibration/`**——canonical release 从未执行过（PR3 的 RC 写在 staging，
已按裁定删除）。真实层验收前需先执行一次 canonical release。

该步骤是确定性的（RC-A / RC-B 逐字节相同），重新生成必得同一 bundle SHA，
因此不构成新的不确定性。

---

## 9. 明确不做

- **不建 decision registry / version chain**（§6.2 已登记为能力缺口）。
- **不把真实 149 完成作为 PR4 merge gate**——那等于让代码能否合并取决于人工标注
  业务是否完成，依赖方向错误。
- **不修改 PR3 已冻结的 artifact schema**（`#37` §14 58/58 的验收面）。
- **不实现 `#32` 的 verifier 与外部载体**。
- **不处理 A1 版本字段 authority**（`#66`）。
- **不把真实数据传进 CI。**

---

## 10. 冻结状态

本文档全部内容已冻结，可据以进入 RED。

excavation 期间提出的唯一开放问题 **Q1**（`pending` 在 `completed_decisions.json`
中是否合法）已裁定为**非法**，见 §0.3 与 §3.4；`#24` 那句「四态允许」的适用域
一并澄清为 `CalibrationRecord` / `HumanAnnotation` 域，PR2 的枚举不收窄。
