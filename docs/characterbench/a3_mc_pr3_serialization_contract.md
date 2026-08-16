# A3-MC PR3 字节序列化与摘要合同

> **本文件是 PR3 实施前的冻结合同，不是设计讨论稿。** 它冻结「产出什么字节」这一层；「产出什么内容」由 [`a3_mc_calibration_design.md`](a3_mc_calibration_design.md) 冻结。两份文档不得分叉：本文件只在设计文档已冻结的结构上补齐字节级细节，凡与设计文档冲突之处以设计文档为准并视为本文件的缺陷。
>
> 冻结原因：设计文档 §7.2 用 `canonical_json(...)` 描述 bundle 摘要，而仓库里唯一同名实体是 `SourceOccurrence.canonical_json(self)` 方法，不是能接收 list 的自由函数。这不是「省略实现细节」，而是摘要算法尚未定义——两个实现者会算出不同的 `private_batch_bundle_sha256`，而那个值要写进公开 manifest 作为承诺。

**适用范围：** PR3（私有批次序列化、公开 manifest、annotation preview.0）与 PR4（decision 摄入）。不适用于 A3-L1 的三个 JSON 产物，那部分由 [`#35`](https://github.com/digital-human-control/digital-human-persona-strategy/issues/35) 承接，见第 13 章。

---

## 1. 五份独立的序列化与摘要合同

**五份合同彼此独立，不得复用一个含义模糊的 canonical serializer。** 其中 candidate 集合摘要、bundle 摘要和产物字节序列化**具有显式产物版本字段**；两个 occurrence 合同**仅作为算法名称与测试标签**，其变化通过 `mapping_pipeline_version` 与 `calibration_batch_version` 对外表达（详见 1.6）。

把它们合并是本项目已经踩过的坑：设计文档曾用同一个名字 `canonical_json` 指代了两件不同的事，导致 bundle 摘要无法实现。

| 合同 | 用途 | 是否写盘 | 显式产物版本字段 |
| --- | --- | --- | --- |
| `source_occurrence_identity_v1` | 5 字段来源身份 → `occurrence_id` | 否，仅内存哈希 | 无，见 1.6 |
| `source_occurrence_sort_tiebreak_v1` | 11 字段 → `sort_key()` 决胜位 | 否，仅内存比较 | 无，见 1.6 |
| `candidate_id_digest_v1` | 一组 candidate ID → 聚合摘要 | 否 | `candidate_id_digest_version` |
| `batch_bundle_digest_v1` | 两个私有批次文件身份 → bundle 摘要 | 否 | `batch_bundle_digest_version` |
| `calibration_artifact_json_bytes_v1` | 任意 payload → 最终文件字节 | **是** | `artifact_serialization_version` |

**拆成五份的价值是防止算法复用与语义混淆**——身份哈希、排序决胜、集合摘要、bundle 摘要、文件序列化各有不同的输入域与不变量，共用一个 serializer 会让其中任何一个的「顺手优化」静默改变另外四个。**它不是为了避免作废下游产物**：旧 decision 是否失配，由版本矩阵、批次字节与 bundle SHA 决定，与合同拆成几份无关。

### 1.1 `source_occurrence_identity_v1`（已实现，本合同只是冻结）

```python
payload = {name: getattr(self, name) for name in _SOURCE_IDENTITY_FIELDS}
canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
occurrence_id = "occ:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
```

实现在 `evaluation/characterbench/mapping/source_occurrence.py`。冻结内容是**五个身份字段的集合**与**上述四个 `json.dumps` 参数**。

**它管的不是字段顺序。** `sort_keys=True` 会在序列化时重排键，所以调整 `canonical_payload()` 的插入顺序对 `occurrence_id` 零影响。实测：把插入序完全颠倒后 `sort_keys=True` 的输出字节不变。

`occurrence_id` 的**输出字符串**会作为普通字段写进私有批次（见第 2 章），这是正常且必需的——PR2 的 evidence 靠它回指来源。本合同禁止的是**把这套紧凑序列化算法复用为产物文件的字节序列化器**，不是禁止其结果落盘。

### 1.2 `source_occurrence_sort_tiebreak_v1`（已实现，本合同只是冻结）

`sort_key()` 返回四元组 `(record_uid, segment_index, raw_fact_text, canonical_json)`，末项使用与 1.1 相同的四个 `json.dumps` 参数，但载荷是 **11 字段**而非 5 字段。

冻结内容是**四元组的构成**与**11 字段的集合及序列化参数**。同样不管插入顺序。

**与选中结果的关系已实测：** 改变排序决胜规则**不会**改变被选中的 149 条——抽样按 `mapping_candidate_id` 排序（`sampling.py`），`sort_key()` 只用于记录内 occurrence 排序（`schema.py`）与 `_dedup()`（`layer1_mapper.py`）。但在决胜冲突发生时会改变记录内 occurrence 顺序，进而改变产物字节。固定输入下触发数为 0，**这不构成豁免**，见第 1.6 节。

### 1.3 `candidate_id_digest_v1`

```python
def candidate_id_digest_v1(candidate_ids: Collection[str]) -> str:
    ids = tuple(candidate_ids)

    if len(ids) != len(set(ids)):
        raise ValueError("candidate IDs must be unique")

    for candidate_id in ids:
        parse_mapping_candidate_id(candidate_id)         # 见 7.3，形状层，是本合同的组成部分

    payload = "\n".join(sorted(ids))                     # Unicode 码位升序
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
```

与设计文档 §7.0 已冻结的算法一致，本节只补齐合法输入域：

- **允许空集合。** `candidate_id_digest_v1([])` 固定为 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`（即 `sha256(b"")`），冻结为 golden vector。理由：抽样核心自己把空结果定义为合法（`sampling.py` 中空池且 `target_total == 0` 返回空结果），摘要原语不应比它更严格。
- **拒绝重复，不静默去重。** 签名刻意不用 `AbstractSet[str]`：调用方先执行 `set(list_with_duplicates)` 会把上游 selection group 构建错误吞掉，而那正是最该炸出来的缺陷。实测重复输入确实改变摘要（`["a","b"]` 与 `["a","b","a"]` 结果不同），所以静默去重等于让错误输入产出一个看起来正常的值。
- **ID 格式校验是本合同的组成部分，不是额外检查。** 不做校验时存在真实碰撞：`["a", "b"]` 与 `["a\nb"]` 的 payload 都是 `b"a\nb"`，摘要完全相同。已实测。摘要路径**只调用形状层** `parse_mapping_candidate_id()`——它没有 `record_persona_id` 可传（输入只是一组 ID，不是记录）。形状层的三段 `fullmatch` 已经拒绝换行，因此上述碰撞防护在拆层后完整保留；跨字段绑定由 `validate_mapping_candidate_binding()` 在记录校验路径承担，见 7.3。
- 不做 NFC/NFKC 或大小写归一化，按现有 code point 原样排序、UTF-8 原样编码。

**「当前七组必须非空」不属于本合同**，那是 `a3_mc_batch_v0.1` 的发布验收（第 14 章），两者分层。

### 1.4 `batch_bundle_digest_v1`

```python
def batch_bundle_digest_payload_v1(entries: Collection[dict]) -> bytes:
    validate_batch_bundle_entries_v1(entries)            # 见下
    normalized = sorted(
        [
            {
                "path": entry["path"],
                "sha256": entry["sha256"],
                "record_count": entry["record_count"],
            }
            for entry in entries
        ],
        key=lambda entry: entry["path"],
    )
    text = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return text.encode("utf-8")


private_batch_bundle_sha256 = hashlib.sha256(
    batch_bundle_digest_payload_v1(entries)
).hexdigest()
```

**`sort_keys=True` 不可省略。** 条目列表按 `path` 排序只解决条目间顺序，条目**内部**三个键的顺序仍未定义。实测：相同值、不同键序会产生不同字节与不同摘要；加上 `sort_keys=True` 后一致。仅写「compact JSON」等于把一个未定义术语换成另一个。

冻结：

- UTF-8，无 BOM，**无尾随 LF**，摘要 payload 不写盘。
- 条目按 `path` 升序；条目内键序由 `sort_keys=True` 消除影响。
- `sha256` 必须是 64 位小写十六进制。

`validate_batch_bundle_entries_v1` 冻结为：

```python
BATCH_BUNDLE_PATHS_V1 = ("batch1.json", "batch2.json")
SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")

def validate_batch_bundle_entries_v1(entries: Collection[dict]) -> None:
    if len(entries) != 2:
        raise ValueError("batch bundle must contain exactly two entries")

    for entry in entries:
        if type(entry) is not dict:                      # 见下：list 能骗过键集合检查
            raise TypeError("batch bundle entry must be a dict")
        if set(entry) != {"path", "sha256", "record_count"}:
            raise ValueError("batch bundle entry keys must be exactly path/sha256/record_count")
        if type(entry["path"]) is not str:
            raise TypeError("path must be str")
        if type(entry["sha256"]) is not str:
            raise TypeError("sha256 must be str")
        if not SHA256_HEX_RE.fullmatch(entry["sha256"]):  # 64 位小写十六进制
            raise ValueError("sha256 must be 64 lowercase hex characters")
        if type(entry["record_count"]) is not int:       # bool 是 int 子类，必须排除
            raise TypeError("record_count must be int, not bool")
        if entry["record_count"] < 0:
            raise ValueError("record_count must be non-negative")

    paths = [entry["path"] for entry in entries]
    if len(paths) != len(set(paths)):
        raise ValueError("batch bundle paths must be unique")
    if set(paths) != set(BATCH_BUNDLE_PATHS_V1):
        raise ValueError("batch bundle paths must be exactly {'batch1.json', 'batch2.json'}")
```

**`sha256` 的类型与格式检查不是形式主义，缺了它是静默错值而不是异常。** 实测三种非法输入的实际行为：

| `sha256` 取值 | 没有该检查时的行为 |
| --- | --- |
| 64 位**大写**十六进制 | `json.dumps` 正常，产出**不同的 bundle 摘要**，无异常 |
| `123`（int） | 序列化成 `"sha256":123`，合法 JSON，无异常 |
| `null` | 序列化成 `null`，合法 JSON，无异常 |

三者都不会在序列化阶段抛错，而是产出一个**看起来正常的错误 `private_batch_bundle_sha256`**——那个值要写进公开 manifest 当作承诺，并且是全部 `completed_decisions.json` 的绑定锚。这正是本合同存在的理由。

**`type(entry) is not dict` 同样必要。** `entry = ["path", "sha256", "record_count"]` 能通过 `set(entry) != {...}` 那道检查（`set()` 接受任意可迭代对象），要到下一行索引时才炸成 `TypeError: list indices must be integers`——错误信息指向错误的位置。

另外强制 `record_count == len(decoded_batch["records"])`——否则从错误来源取计数仍能通过上述全部检查，却产出不同 bundle 摘要。

**`path` 是 bundle 内的逻辑名称，不是操作系统路径。** 磁盘位置由公开 manifest 的 `private_payload_location` 表达，不参与摘要。因此禁止 `./batch1.json`、`data/characterbench/calibration/batch1.json`，也禁止 `str(Path(...))` 在 Windows 上产出的 `batch1.json` 反斜杠变体——实测 `str(Path("batches") / "batch1.json")` 在本机是 `'batches\\batch1.json'`，这不是理论担忧。

`record_count` 必须 `type(v) is int`：实测 `record_count=True` 会序列化成 `true` 而非 `1`，字节不同，而 `isinstance(True, int)` 为真，挡不住它。

### 1.5 `calibration_artifact_json_bytes_v1`

```python
def calibration_artifact_json_bytes_v1(value: object) -> bytes:
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=False,
        indent=2,
        separators=(",", ": "),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")
```

冻结：UTF-8、无 BOM、仅 LF、**恰好一个尾随 LF**、字段顺序由第 6 章的冻结键序决定、文件 SHA 对最终 `read_bytes()` 结果计算。

**`sort_keys=False` 是有意的。** 私有批次要给人读，按业务语义排列比字母序有价值得多。代价是每一层的键顺序都成为 schema 的一部分，必须按第 6 章逐层冻结。

**`indent=2` 与 `separators=(",", ": ")` 同时写出不是冗余。** 实测在 CPython 3.13.5 上二者输出字节完全相同——`indent` 非 `None` 时默认 item separator 本就是 `","`。显式写出的价值在于把依赖的默认值纳入 v1 合同；若误写成不带 indent 时的默认 `(", ", ": ")`，会在逗号与换行之间留下尾随空格，字节改变。已实测。

**禁止用于身份计算。** 本序列化器不得参与 `occurrence_id`、`sort_key()`、`candidate_id_digest_v1` 或 `batch_bundle_digest_v1` 的任何一步。

### 1.6 版本递增矩阵

**这张表是本合同最重要的部分。** 没有它，五份版本只是五个名字。

#### 先冻结总原则：`calibration_batch_version` 只对**已发布**的批次身份递增

**首批 `a3_mc_batch_v0.1` 批次身份发布之前，合同修订与冻结基线修正仍归入待发布的 v0.1，不预先递增。** 首批真实批次发布之后，任何会改变私有批次字节、公开 manifest 或 bundle 摘要的修改才递增批次版本。

> **订正记录：** 本句原写作「首个 `a3_mc_batch_v0.1` **产物生成**之前」。该节小标题、下一句与结论句用的都是「**已发布** / 发布」，只有这一处写成「产物生成」——**是本节内部的措辞不一致，不是两套判据**。按本节自己的结论句「判据是有没有已发布的身份被破坏」对齐为「发布」，并在 1.6.1 冻结「发布」的定义。

#### 1.6.1 三层语义：generation ≠ release candidate ≠ published identity

不定义这三层，会出现两种相反的错误：把本地第一次试跑当成发布（版本立刻冻死，review 阶段修一个真实 bug 就被迫升 v0.2，**版本沦为 PR 尝试次数计数器**），或者反过来为了方便开发而放松 §9.1 的不覆盖门禁。**两者都不接受。**

| 层 | 定义 | `calibration_batch_version` |
| --- | --- | --- |
| **generation** | 任意一次产物生成，含开发期试跑 | 不受影响 |
| **release candidate** | 在 fresh staging root 上生成、并通过全部 schema / bytes / privacy / 149 / digest 门禁的一组产物 | 仍是 v0.1；candidate 可丢弃重生 |
| **published identity** | 已进入正式基线的不可变身份 | 一旦成立即冻结，此后改动必须递增 |

**「published」冻结为这个可审计事件：**

> 当 PR3 的正式 `calibration_batch_v0.1.json` **随 PR 合入 `dev-persona`**，且对应的真实 private bundle identity 与 release evidence **已登记**时，`a3_mc_batch_v0.1` 首次成为 published batch identity。

```text
PR3 merge 之前     v0.1 是 release candidate version
                   可以重新生成 candidate，但**永不原地覆盖**
PR3 merge + evidence 登记后
                   v0.1 published / frozen
                   此后若必须改变 batch1 / batch2 / manifest / 批次身份 → v0.2
                   不允许改写 v0.1
```

**推到 GitHub PR branch 上不等于 publication**，那是 review candidate。否则 reviewer 要求修一个真实 bug，就被迫因为一次未合并的候选升 v0.2。

#### 1.6.2 这三层**不放松** §9.1 的任何一条

```text
writer 的 no-overwrite 从第一天成立：目标路径已存在 → writer fail，永不自动覆盖

开发期反复测试   每次使用**新的** tmp / staging output root
                 不要反复往 data/characterbench/calibration/ 正式目录试跑
                 → 每次都是干净目录，永远撞不上残留

失败的未发布 scratch   可以由**操作者显式删除**
                       writer 自己不得帮忙清理、覆盖或「修正」
                       （§9.1 第 5 条的「尽力清理」只清**本次调用创建**的文件，
                         不是清理上一次运行的遗留）

正式发布         写入正式目录，**一生只写一次**
```

release candidate 因 review 变更而需要重生时：**丢弃旧 candidate，换一个 fresh staging root 重新生成**，不在原地重跑。版本仍是 v0.1——因为还没有任何 published identity 被破坏，这与本节判据完全一致。

没有这条原则，下表最后几行会立刻自相矛盾。实际已经发生过一次：`#39` 收紧 mapping eligibility 后，第 4 章三组 `population_count` 由 247 / 994 / 472 变为 **244 / 983 / 469**，而这三个数直接出现在公开 manifest 的 `selection_groups` 里；按「导致 manifest 产物变化即递增」的字面读法，`calibration_batch_version` 当时就该升到 v0.2。实际裁决是保持 `a3_mc_batch_v0.1`——因为第一份真实批次尚未生成，没有任何已发布身份会被这次修改破坏（第 3 章已按同一理由说明 `calibration_schema_version` 升到 v0.2 而批次版本不动）。

判据是**「有没有已发布的身份被破坏」**，不是「数字有没有变」。发布前改数字改的是尚未生效的基线；发布后改数字会让已产出的 decision 文件失配，两者不是同一件事。

| 变化 | 必须递增 |
| --- | --- |
| occurrence 身份载荷、编码或 `occurrence_id` 算法变化 | `mapping_pipeline_version` + `calibration_batch_version` |
| occurrence 排序/决胜规则变化 | `mapping_pipeline_version` + `calibration_batch_version` |
| selection group、抽样规则或组内候选顺序变化 | `selection_algorithm_version` + `calibration_batch_version` |
| `CalibrationRecord` / `HumanAnnotation` / `RuleOutput` / `SourceOccurrence` **写盘字段结构**变化 | `calibration_schema_version` + `calibration_batch_version` |
| 私有 batch wrapper 或 record envelope 结构变化 | `calibration_schema_version` + `calibration_batch_version` |
| 枚举合法集合变化 | `calibration_schema_version` + `calibration_batch_version` |
| validator 接受集合、精确类型规则或跨字段约束变化 | `calibration_schema_version` + `calibration_batch_version` |
| 公开 manifest 必填字段集合或 selection group 结构变化 | `calibration_schema_version` + `calibration_batch_version` |
| annotation 状态产物顶层 schema 变化 | `annotation_state_schema_version` + `calibration_batch_version` |
| JSON 缩进、键序、LF、尾随换行等文件字节规则变化 | `artifact_serialization_version` + `calibration_batch_version` |
| bundle 摘要算法变化 | `batch_bundle_digest_version` + `calibration_batch_version` |
| candidate 集合摘要算法变化 | `candidate_id_digest_version` + `calibration_batch_version` |
| mapping eligibility 判据、reason 枚举或 A3 输入纳入规则变化 | `mapping_pipeline_version`；**当且仅当**所绑定的 calibration batch 已经发布、且重新生成会改变其私有批次或公开产物时，同时递增 `calibration_batch_version` |
| A1 产物字段集合变化（如新增 `mapping_eligibility`） | A1 产物版本（`processing_version`）+ 新的 `input_sha256`；A3 侧按上一行判断 |
| 只改错误信息文字，不改变接受/拒绝集合 | 不递增 |
| 纯重构，算法、语义与全部产物字节均不变 | 不递增 |

两条容易被绕过的规则：

**即使当前固定输入的 149 条字节恰好没变，修改排序算法仍必须递增。** 不能因为这一次没触发决胜冲突，就把算法合同的变化隐藏起来。

**validator 收紧属于 schema 变化，不是实现细节。** 例如把 `review_timestamp` 从「非空字符串即可」收紧为「必须 RFC 3339」，会改变 PR4 对同一份 decision 的接受/拒绝结果，而批次字节、occurrence 身份、selection、JSON 格式、两种摘要全都不变——若不专门列出，这类变化会一行都不触发。

**两个 occurrence 合同不作为公开字段出现在任何产物里。** 它们是算法名称与测试标签。理由：没有消费方需要独立协商它们；真正约束下游的是 `mapping_pipeline_version`、`calibration_batch_version` 和 `private_batch_bundle_sha256`。一个不落入产物的版本号没有消费价值，独立公开版本化属于多余维度。

---

## 2. 私有批次 `batch1.json` / `batch2.json` 完整 schema

**顶层是 wrapper，不是裸记录数组。** 每个批次文件必须能独立判断自己属于哪个批次版本、哪个逻辑文件，以及声明数量是否与正文一致。

```json
{
  "calibration_batch_version": "a3_mc_batch_v0.1",
  "batch_id": "batch1",
  "record_count": 58,
  "records": [
    {
      "selection_group": "batch1_context_dependent",
      "calibration_record": { "…": "CalibrationRecord.to_dict() 的完整输出" }
    }
  ]
}
```

`batch2.json` 同构，`batch_id` 为 `"batch2"`、`record_count` 为 `91`。

### 2.1 record envelope

`records[]` 的每一项是 envelope，**不是**裸 `CalibrationRecord.to_dict()`：

```json
{
  "selection_group": "batch2_mr1",
  "calibration_record": { "…" }
}
```

**存在理由：** 公开 manifest 的七组聚合摘要必须能从私有批次复算，而 `CalibrationRecord` 本身没有 `selection_group` 字段，只有人类可读的 `sampling_reason`。没有 envelope，复算只能靠「按 manifest 计数切连续片段」或「从 `sampling_reason` 文本反推」——两者都是把合同交给实现者去猜。

**PR4 只能消费稳定的 `selection_group` 字段**，禁止按连续片段推断，禁止解析 `sampling_reason`。

envelope 不修改 PR2 的 `CalibrationRecord` core schema；它在 `calibration/io/` 层构造，core 保持纯内存不变。

### 2.2 强制不变量

```
batch1.json.batch_id == "batch1"
batch2.json.batch_id == "batch2"

两文件的 calibration_batch_version 完全相同
record_count == len(records)
batch1.record_count + batch2.record_count == manifest.total_count == 149

两文件内 candidate ID 均唯一
两文件之间 candidate ID 不相交

records 顺序保持 builder 已冻结的输出顺序，serializer 不得二次排序
```

**三层批次归属必须一致：**

```
wrapper.batch_id
  == 公开 manifest 中该 selection_group 的 batch 字段
  == calibration_record.batch
```

`selection_group` 必须属于冻结七组枚举，且与所在文件一致：

- `batch1.json` 只允许 `batch1_context_dependent`
- `batch2.json` 只允许 `batch2_persona_resolution_pending`、`batch2_mr1`、`batch2_mr2`、`batch2_mr3`、`batch2_mr4`、`auto_control`

Batch 2 的组顺序保持 `SELECTION_GROUP_ORDER`：`batch2_persona_resolution_pending` → `batch2_mr1` → `batch2_mr2` → `batch2_mr3` → `batch2_mr4` → `auto_control`。

### 2.3 顶层禁止字段

不得出现 `generated_at`、任何时间戳、本机绝对路径、公开 manifest 的 SHA、文件自身的 SHA。前两类引入非确定性，后两类引入自引用（文件不能包含自己的哈希）。文件 SHA 与磁盘位置统一由公开 manifest 记录。

### 2.4 serializer 的输入

serializer 必须接收完整的 `CalibrationCoreBuild`，**不能只接收 `records` 列表**——`selection_group` 归属只能从完整 build 唯一推导。builder 成功返回时保证七组两两不相交（`build_calibration_set.py` 的不变量断言），因此每条记录的组归属唯一；实测固定输入下每条记录归属数均为 1。

---

## 3. 公开 manifest 完整 schema

**基线是设计文档 §7.0 已冻结的结构，本章只做加法，不整体替换。** 原有字段一项不丢。

由于新增了必填的 wrapper、record envelope、`batch_files`、bundle 摘要和更严格的 schema 语义，不能继续冒充 `v0.1`：`calibration_schema_version` 升至 **`a3_mc_calibration_v0.2`**。

`calibration_batch_version` 仍从 `a3_mc_batch_v0.1` 开始——第一份真实批次尚未生成。文件名保持 `manifests/calibration_batch_v0.1.json`：**文件名跟随批次版本，不跟随 schema 版本。**

```json
{
  "calibration_schema_version": "a3_mc_calibration_v0.2",
  "calibration_batch_version": "a3_mc_batch_v0.1",

  "github_issues": [24],

  "input_sha256": "08044c9c…d3a1",
  "layer1_rule_version": "4.1",
  "mapping_pipeline_version": "4.17",
  "mapping_eligibility_version": "a3_in_v1",
  "mapping_eligibility_record_schema_version": "a1_mapping_eligibility_v0.1",
  "mapping_risk_schema_version": "a3_mc_v0.1",

  "selection_algorithm_version": "semantic_group_round_robin_v1",
  "candidate_id_digest_version": "candidate_id_digest_v1",
  "artifact_serialization_version": "calibration_artifact_json_bytes_v1",
  "batch_bundle_digest_version": "batch_bundle_digest_v1",

  "all_mr0_count": 92,
  "total_count": 149,

  "batch_files": [
    { "path": "batch1.json", "sha256": "<64 位小写十六进制>", "record_count": 58 },
    { "path": "batch2.json", "sha256": "<64 位小写十六进制>", "record_count": 91 }
  ],

  "private_batch_bundle_sha256": "<64 位小写十六进制>",

  "selection_groups": { "…见第 4 节…" },

  "occurrence_count_distribution": { "1": 1803, "2": 79 },
  "max_occurrence_count": 2,

  "contains_source_text": false,
  "private_payload_location": "data/characterbench/calibration/"
}
```

### 3.1 新增字段说明

`batch_files[]` 的三个字段**正好就是 `batch_bundle_digest_v1` 的输入**。实现时禁止从其他隐含状态另拼一份 entries——否则 manifest 展示的内容与实际参与摘要的输入会分叉，而消费方无从发现。

`selection_algorithm_version` 保持已冻结值 `semantic_group_round_robin_v1`。当前抽样器没有算法升级，不制造第二个名称。

### 3.2 隐私常量必须按常量校验

```python
assert manifest["contains_source_text"] is False        # 不得写成 not value
assert manifest["private_payload_location"] == "data/characterbench/calibration/"
```

`contains_source_text` 用 `is False` 而不是 `not value`：后者会把 `0`、`""`、`None`、空列表一并放过，而这个字段是隐私边界声明，取值必须是布尔假本身。

`private_payload_location` 不是可有可无的说明文字，它声明「原文在哪里、不在这里」，必须保留。

---

## 4. selection_groups 结构

**保持对象，以组名为键，不改数组。**

理由：已冻结设计就是以组名作为对象键；改数组后组名会同时存在于「数组元素的 `selection_group` 字段」和「文档描述」两处，产生双重事实源，而「对象键是 `auto_control`、内部字段却写成别的值」正是这类结构最典型的失败。`sort_keys=False` 下七个对象键的插入顺序直接按 `SELECTION_GROUP_ORDER` 冻结，数组能提供的顺序保证它同样具备。

每组**九个字段**，顺序固定。前八项来自设计文档 §7.1，新增 `batch` 排在首位：

```
batch
diversity_key
target_rule
population_count
semantic_group_count
selected_count
selected_unique_persona_count
second_round_used
candidate_id_digest
```

**新增 `batch` 的理由：** `auto_control` 属于 Batch 2（builder 中显式设为 `"batch2"`），但组名没有 `batch2_` 前缀，而私有文件的 `batch_id` 对公开 manifest 的消费方不可见。没有这个字段，公开消费方无法判断 `auto_control` 的批次归属——「批次归属由组名和 wrapper 的 `batch_id` 表达」对这一个组不成立。不改已合并的组名，也不把 groups 嵌进 batch 对象，加一个字段是代价最小的修法。

`target_rule` 的合法取值仅限：`all`、`all_remaining_mr0`、`one_per_group`、`two_per_group`、`one_per_group_then_fill_to(N)`。

### 4.1 固定输入下的完整冻结值

以下每一格都由本机 `./.venv/Scripts/python.exe` 实跑 `build_calibration_core()` 并通过全部不变量断言后得出，设计文档 §7.1 中标注「运行时」的项在此填实。

```json
"selection_groups": {
  "batch1_context_dependent": {
    "batch": "batch1",
    "diversity_key": null,
    "target_rule": "all",
    "population_count": 58,
    "semantic_group_count": null,
    "selected_count": 58,
    "selected_unique_persona_count": 29,
    "second_round_used": false,
    "candidate_id_digest": "<sha256>"
  },
  "batch2_persona_resolution_pending": {
    "batch": "batch2",
    "diversity_key": null,
    "target_rule": "all_remaining_mr0",
    "population_count": 34,
    "semantic_group_count": null,
    "selected_count": 34,
    "selected_unique_persona_count": 3,
    "second_round_used": false,
    "candidate_id_digest": "<sha256>"
  },
  "batch2_mr1": {
    "batch": "batch2",
    "diversity_key": "relation",
    "target_rule": "one_per_group",
    "population_count": 244,
    "semantic_group_count": 17,
    "selected_count": 17,
    "selected_unique_persona_count": 17,
    "second_round_used": false,
    "candidate_id_digest": "<sha256>"
  },
  "batch2_mr2": {
    "batch": "batch2",
    "diversity_key": "source_domain",
    "target_rule": "one_per_group",
    "population_count": 983,
    "semantic_group_count": 10,
    "selected_count": 10,
    "selected_unique_persona_count": 10,
    "second_round_used": false,
    "candidate_id_digest": "<sha256>"
  },
  "batch2_mr3": {
    "batch": "batch2",
    "diversity_key": "subtype_candidate",
    "target_rule": "two_per_group",
    "population_count": 469,
    "semantic_group_count": 5,
    "selected_count": 10,
    "selected_unique_persona_count": 5,
    "second_round_used": true,
    "candidate_id_digest": "<sha256>"
  },
  "batch2_mr4": {
    "batch": "batch2",
    "diversity_key": "source_domain",
    "target_rule": "one_per_group_then_fill_to(10)",
    "population_count": 60,
    "semantic_group_count": 7,
    "selected_count": 10,
    "selected_unique_persona_count": 10,
    "second_round_used": true,
    "candidate_id_digest": "<sha256>"
  },
  "auto_control": {
    "batch": "batch2",
    "diversity_key": "relation",
    "target_rule": "one_per_group",
    "population_count": 34,
    "semantic_group_count": 10,
    "selected_count": 10,
    "selected_unique_persona_count": 8,
    "second_round_used": false,
    "candidate_id_digest": "<sha256>"
  }
}
```

`selected_count` 合计 149，其中 `batch1` 58、`batch2` 91。

**七组两两不相交仍然不能从公开 manifest 自证**，它由 builder 内部断言和持有私有批次一侧的回归测试保证。设计文档 §7.0 已明确承认这是隐私边界带来的真实损失，本合同不改变这个结论。

---

## 5. annotation preview.0 完整 schema

文件：`manifests/calibration_annotation_v0.1-preview.0.json`

```json
{
  "annotation_state_schema_version": "a3_mc_annotation_state_v0.1",
  "annotation_state_version": "preview.0",

  "calibration_batch_version": "a3_mc_batch_v0.1",
  "artifact_serialization_version": "calibration_artifact_json_bytes_v1",

  "batch_bundle_digest_version": "batch_bundle_digest_v1",
  "private_batch_bundle_sha256": "<与公开 batch manifest 完全一致>",

  "batch_total_candidate_count": 149,

  "source_decision_artifact": null,

  "source_decision_counts": {
    "human_confirmed": 0,
    "rejected": 0,
    "unsupported": 0,
    "pending": 149
  },

  "source_annotation_complete": false
}
```

### 5.1 三个刻意的取舍

**不保存 `covers_full_batch`。** 它描述的是某个 `completed_decisions.json` 是否覆盖整批候选，属于**输入 decision 文件的属性**。annotation state 是整批的公共状态快照，天然统计全部 149 条，不应把 decision 文件的覆盖语义复制到顶层。

**`source_decision_artifact` 在 preview.0 中为 `null`。** PR3 尚未摄入任何人工决策，没有合法的来源 decision 文件。preview.1 起该字段变为：

```json
{
  "decision_schema_version": "a3_mc_completed_decisions_v0.1",
  "sha256": "<decision 文件字节 SHA>",
  "covers_full_batch": false,
  "covered_candidate_count": 58
}
```

而 annotation state 自身仍统计完整批次，例如 `{"human_confirmed": 40, "rejected": 12, "unsupported": 6, "pending": 91}`。

**不含任何时间戳。** 没有 `generated_at`、`updated_at`、`review_timestamp`——否则同一输入重复生成不会保持相同字节。发布时间由外部 release record 或 Git 提交时间承担，不进入受哈希的确定性状态文件。

### 5.2 强制不变量

```
source_decision_counts 四个键必须完整，不多不少
sum(source_decision_counts.values()) == batch_total_candidate_count
source_annotation_complete == (source_decision_counts["pending"] == 0)

preview.0 特有：
  source_decision_artifact is None
  human_confirmed == rejected == unsupported == 0
  pending == batch_total_candidate_count

calibration_batch_version / private_batch_bundle_sha256 / batch_bundle_digest_version
  必须与公开 batch manifest 完全一致
```

**preview.0 一旦生成即不可覆盖。** 之后只能新增 `preview.1`、`preview.2`……直至 `final`，旧状态文件继续保留。

---

## 6. 键序、数组序与 golden bytes

`calibration_artifact_json_bytes_v1` 使用 `sort_keys=False`，因此**每一层的键顺序都是 schema 的一部分**，必须用字面量期望列表断言，**不得从被测对象动态生成**。

### 6.1 现有自指测试必须替换

```python
# tests/evaluation/characterbench/calibration/test_schema.py（现状）
assert list(payload) == ["occurrence_id", *occurrence.canonical_payload().keys()]
```

生产代码与期望值从同一个 `canonical_payload()` 取序，内部重排时两边一起变，测试仍绿——它只钉住了 `occurrence_id` 排在第一位。必须替换为下面 6.2 的字面量列表。

同理，现有的整字典相等断言不冻结顺序：Python 字典相等比较忽略键序。

### 6.2 冻结键序（本机 CPython 3.13.5 实跑得出）

```python
SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS = [
    "record_uid", "source_domain", "annotation_score",
    "semantic_support_review_pending", "source_fact_text", "segment_index",
    "raw_fact_text", "mapping_method", "mapping_confidence", "mapping_status",
    "context_dependent",
]                                                                        # 11

SOURCE_OCCURRENCE_TO_DICT_KEYS = ["occurrence_id", *SOURCE_OCCURRENCE_CANONICAL_PAYLOAD_KEYS]   # 12

CALIBRATION_RECORD_KEYS = [
    "mapping_candidate_id", "batch", "sampling_reason", "persona_id",
    "character_name", "mapping_risk_tier", "mapping_risk_flags",
    "rule_output", "source_occurrences", "annotation",
]                                                                        # 10

RULE_OUTPUT_KEYS = [
    "constraint_type_candidate", "subtype_candidate", "relation", "status",
    "subject", "value", "topic", "preferred_position", "mapping_method",
    "mapping_confidence", "mapping_status", "occurrence_count",
]                                                                        # 12

HUMAN_ANNOTATION_KEYS = [
    "decision", "matches_rule_output", "owner", "corrected_constraint",
    "evidence", "reviewer", "review_timestamp", "note",
]                                                                        # 8

OWNER_ANNOTATION_KEYS = ["role", "entity_name"]                          # 2

CORRECTED_CONSTRAINT_KEYS = [
    "constraint_type", "subtype", "relation", "status",
    "subject", "value", "topic", "preferred_position",
]                                                                        # 8

EVIDENCE_ANNOTATION_KEYS = ["occurrence_id", "evidence_span"]            # 2

BATCH_WRAPPER_KEYS = ["calibration_batch_version", "batch_id", "record_count", "records"]
RECORD_ENVELOPE_KEYS = ["selection_group", "calibration_record"]
BATCH_FILE_ENTRY_KEYS = ["path", "sha256", "record_count"]
SELECTION_GROUP_KEYS = [
    "batch", "diversity_key", "target_rule", "population_count",
    "semantic_group_count", "selected_count", "selected_unique_persona_count",
    "second_round_used", "candidate_id_digest",
]                                                                        # 9

PUBLIC_MANIFEST_KEYS = [
    "calibration_schema_version", "calibration_batch_version",
    "github_issues",
    "input_sha256", "layer1_rule_version", "mapping_pipeline_version",
    "mapping_eligibility_version", "mapping_eligibility_record_schema_version",
    "mapping_risk_schema_version",
    "selection_algorithm_version", "candidate_id_digest_version",
    "artifact_serialization_version", "batch_bundle_digest_version",
    "all_mr0_count", "total_count",
    "batch_files", "private_batch_bundle_sha256", "selection_groups",
    "occurrence_count_distribution", "max_occurrence_count",
    "contains_source_text", "private_payload_location",
]                                                                        # 22

OCCURRENCE_COUNT_DISTRIBUTION_KEYS = ["1", "2"]                          # 见下

ANNOTATION_STATE_PREVIEW0_KEYS = [
    "annotation_state_schema_version", "annotation_state_version",
    "calibration_batch_version", "artifact_serialization_version",
    "batch_bundle_digest_version", "private_batch_bundle_sha256",
    "batch_total_candidate_count",
    "source_decision_artifact", "source_decision_counts",
    "source_annotation_complete",
]                                                                        # 10

SOURCE_DECISION_COUNTS_KEYS = [
    "human_confirmed", "rejected", "unsupported", "pending",
]                                                                        # 4

SOURCE_DECISION_ARTIFACT_KEYS = [                    # preview.1 起非 null
    "decision_schema_version", "sha256",
    "covers_full_batch", "covered_candidate_count",
]                                                                        # 4
```

**不写成「按第 3、5 章的 JSON 书写顺序冻结」。** 6.1 已经要求期望值必须是字面量、不得从被测对象动态生成；把这几层留给「照示例抄」等于让实现者人工重建合同，而消除这种隐式合同正是第 6 章存在的理由。

`OCCURRENCE_COUNT_DISTRIBUTION_KEYS` 单列的原因：它的键是**数字字符串**，`sort_keys=False` 下顺序取决于插入顺序。从 `Counter` 直接迭代得到的顺序是首次出现顺序，不是数值升序——两者在当前固定输入下恰好都是 `["1", "2"]`，因此这个缺陷在本批次上不可见。冻结为**按整数值升序**插入，并对键序做字面量断言；键集合随输入的 `max_occurrence_count` 变化，断言应按实际分布生成期望列表后再逐项比较，不得跳过顺序检查。

`SOURCE_DECISION_ARTIFACT_KEYS` 属于 PR4 范围（preview.0 中该字段为 `null`），但本合同适用范围含 PR4，且它的键序同样进最终字节，因此在此一并冻结。

### 6.3 冻结数组顺序

```
batch_files[]           batch1.json, batch2.json
selection_groups 键序   SELECTION_GROUP_ORDER 七项
records[]               builder 输出顺序，serializer 不得二次排序
source_occurrences[]    sort_key() 四元组升序
mapping_risk_flags      四种规范序列之一，见 7.2
```

### 6.4 测试形态

必须同时具备：

1. 每层 `list(payload)` 对字面量键名列表的断言；
2. 完全合成的 miniature fixture 的**最终字节 golden**；
3. 字节层断言：无 BOM、无 `\r\n`、恰好一个尾随 LF；
4. **改任一层键序后 golden 必须转红**（红绿验证，不是声称）。

---

## 7. Schema 精确类型合同

### 7.1 整数字段一律禁止 bool

```python
type(value) is int          # 不是 isinstance(value, int)
```

适用于至少：`occurrence_count`、`segment_index`、`record_count`、`population_count`、`semantic_group_count`、`selected_count`、`selected_unique_persona_count`、`batch_total_candidate_count`、`source_decision_counts` 的每一个值、`covered_candidate_count`。通过类型检查后再分别检查 `>= 0` 或 `> 0`。

**这不是防御性编程，是已实证的缺口。** 当前 `RuleOutput` 只检查 `occurrence_count <= 0`，而 `True > 0` 为真，实测 `occurrence_count=True` 被构造器接受并序列化成 JSON 的 `true`；随后 `True == 1` 又能通过 occurrence 长度一致性检查。

### 7.2 `mapping_risk_flags` 只允许四种规范序列

```python
()
("persona_resolution_pending",)
("context_dependent",)
("persona_resolution_pending", "context_dependent")
```

顺序取自生产实现：`mapping_risk_tier()` 先 append `persona_resolution_pending`、后 append `context_dependent`。拒绝重复、逆序、未知值、非字符串成员。当前实现只检查未知集合，实测接受 `("context_dependent", "context_dependent")`。

### 7.3 `mapping_candidate_id` 校验分两层，签名不同

与生成器合同一致的校验，不能只检查非空或 `cand:` 前缀。当前实现只要求非空，实测接受任意字符串。

**只写「与生成器一致」不够，必须冻结跨字段关系。** 否则实现者会写一个宽松正则，它仍然接受「结构看起来像 ID、但属于另一个 persona」的记录——那正是最危险的一类，因为它能一路通过摘要与覆盖检查。

**但跨字段关系不能塞进同一个函数。** 摘要函数 `candidate_id_digest_v1()` 的输入是一组 ID，没有、也不应该有 `record_persona_id`；如果只冻结一个两参数的 `validate_mapping_candidate_id(cid, record_persona_id)`，实现者只能四选一：改摘要函数签名、给 validator 加可选参数、让摘要路径绕开校验、或者写两个同名不同行为的函数。四条路都会让「统一 validator」名存实亡。

因此冻结**两个名字不同、职责不同**的函数：

| 函数 | 输入 | 校验范围 | 调用方 |
| --- | --- | --- | --- |
| `parse_mapping_candidate_id(cid)` | 单个 ID | **形状**：三段结构、合法 persona ID、16 位小写 digest、无换行 | `candidate_id_digest_v1()`（见 1.3） |
| `validate_mapping_candidate_binding(cid, record_persona_id)` | ID + 记录顶层 persona | 形状 **＋** 跨字段：ID 内嵌 persona == 记录顶层 persona | `CalibrationRecord` 校验 |

绑定层内部调用形状层，不复制正则——两套正则各自演化正是本节要防的事。

生成器的确定结构（`layer1_mapper.py` 的 `_slugify_persona_id()` 与 `_stable_candidate_id()`）：

```python
persona_id           = f"persona_{safe_name}_{short_hash}"   # short_hash = sha1(去空白角色名)[:6]
mapping_candidate_id = f"cand:{persona_id}:{digest}"         # digest    = sha256(dedup_key)[:16]
```

据此冻结：

```python
PERSONA_ID_RE = re.compile(r"^persona_[\w一-鿿]*_[0-9a-f]{6}$")
DIGEST_RE     = re.compile(r"^[0-9a-f]{16}$")


class ParsedCandidateId(NamedTuple):
    persona_id: str
    digest: str


def parse_mapping_candidate_id(cid: str) -> ParsedCandidateId:
    """形状层。不接触记录，因此摘要路径可以调用。"""
    if type(cid) is not str:
        raise TypeError(...)
    parts = cid.split(":")
    if len(parts) != 3:                          # 恰好三段，不多不少
        raise ValueError(...)
    prefix, persona_id, digest = parts
    if prefix != "cand":
        raise ValueError(...)
    if not PERSONA_ID_RE.fullmatch(persona_id):  # 冻结 _slugify_persona_id() 的输出形状
        raise ValueError(...)
    if not DIGEST_RE.fullmatch(digest):          # 16 位小写十六进制
        raise ValueError(...)
    return ParsedCandidateId(persona_id, digest)


def validate_mapping_candidate_binding(cid: str, record_persona_id: str) -> None:
    """绑定层。形状层 + 跨字段一致性，供 CalibrationRecord 校验调用。"""
    parsed = parse_mapping_candidate_id(cid)
    if parsed.persona_id != record_persona_id:   # 跨字段：必须与记录顶层完全一致
        raise ValueError(...)
```

五条要点：

1. **恰好三段。** `persona_id` 不可能含 `:`——`safe_name` 由 `re.sub(r"[^\w一-鿿]", "_", ...)` 产生，冒号会被替换成 `_`，所以按 `:` 切分无歧义。
2. **内嵌 `persona_id` 必须等于记录顶层 `persona_id`**，用 `fullmatch` 而不是 `search`。这一条**只在绑定层**，形状层不做。
3. **不得含 CR、LF、冒号或其他生成器不可能产生的字符。** 角色名先经 `re.sub(r"\s+", "", ...)` 去掉全部空白，因此 CR/LF 在合法 ID 中不可能出现；`fullmatch` 天然拒绝尾随换行。
4. `safe_name` 允许为空（角色名全空白时 `persona__<6hex>`），故用 `*` 而非 `+`。
5. **`record.persona_id` 与 `record.character_name` 的一致性不属于本节范围。** 绑定层锁的是「ID 内嵌 persona == 记录顶层 persona」，它挡不住「两者一致但共同错误」——即 `persona_id != _slugify_persona_id(character_name)` 的记录。该关系由 builder 在生成时保证（两个字段同源产出），PR3 的 serializer 不重复验证；**如果将来出现 builder 之外的记录构造路径，必须在那条路径上补这条校验，不得默认继承本节的保证。**

**实测**（项目 uv 环境，仅记聚合计数，不输出任何 ID）：真实候选全集 1882 条、校准集 149 条**全部通过**；12 条反向构造（缺段、多段、digest 大小写与长度错误、短哈希非法、内嵌换行、形状合法但属于另一个 persona）**全部被拒**。其中最后一类只有绑定层能拒，形状层按设计放行。

形状层是 `candidate_id_digest_v1` 的前置条件（见 1.3），因此 `["a","b"]` 与 `["a\nb"]` 的换行拼接碰撞不可能进入摘要函数——**这条保证由形状层单独提供，不依赖跨字段绑定**。

### 7.4 序列化前拒绝未排序的 occurrences

直接构造路径当前不验证 `source_occurrences` 已按 `sort_key()` 排序，实测可接受乱序。序列化前必须拒绝——否则同一批语义相同的记录会产出不同字节。

---

## 8. Bundle identity 与生成顺序

**bundle identity 在一次生成过程中只计算一次并冻结，公开 manifest 与 preview.0 消费同一组冻结值，不得各自重算，不得读取对方产物来取得摘要。**

```
CalibrationCoreBuild
  ↓  构造 batch1 / batch2 wrapper payload（含 record envelope）
  ↓  calibration_artifact_json_bytes_v1 → 两份最终文件 bytes（仍在内存）
  ↓  对最终 bytes 计算 sha256，取 record_count
  ↓  构造固定 entries：
     [{"path": "batch1.json", "sha256": …, "record_count": 58},
      {"path": "batch2.json", "sha256": …, "record_count": 91}]
  ↓  batch_bundle_digest_v1 → private_batch_bundle_sha256
  ↓  冻结 BundleIdentity（深不可变）
  ├──→ 独立构建 public batch manifest bytes
  └──→ 独立构建 annotation preview.0 bytes
  ↓  全部 schema、隐私与交叉一致性校验
  ↓  独占写出（第 9 章）
```

建议结构：

```python
@dataclass(frozen=True)
class BatchFileIdentity:
    path: str
    sha256: str
    record_count: int

@dataclass(frozen=True)
class BundleIdentity:
    calibration_batch_version: str
    batch_bundle_digest_version: str
    private_batch_bundle_sha256: str
    batch_files: tuple[BatchFileIdentity, BatchFileIdentity]
    total_candidate_count: int
```

**必须是深不可变。** `frozen=True` 只阻止重新绑定字段名；若字段里放 `list[dict]`，外部仍可修改内部条目。用 `tuple[BatchFileIdentity, ...]` 且元素本身 frozen。构造时校验路径全集、SHA 格式、count 与摘要一致性。

**合同不要求两个消费者收到同一个 Python 对象实例。** `is` 判等属于实现细节。合同是「只算一次、值深不可变、两个消费者都不重算、都不读对方产物」。

**没有自引用。** 所有字段都能在写盘前算出：wrapper 的计数来自内存记录；文件 SHA 来自最终内存 bytes；bundle 只含两个私有批次条目；manifest 与 preview 都不进入 bundle；manifest 自身的 SHA 由 `#32` 的外部载体记录。manifest 与 preview.0 的写盘先后不属于公共合同。

`input_sha256` 是**原始输入文件字节的摘要**，不是 `json.loads()` 后重序列化的摘要。

---

## 9. Writer 不覆盖生命周期

```python
with path.open("xb") as stream:
    created_paths.append(path)          # 登记必须在此，见下
    written = stream.write(final_bytes)

if written != len(final_bytes):
    raise IOError("short write")
```

**不使用 `Path.write_bytes()`。** 它内部以 `mode='wb'` 打开，会截断既有文件，与「冻结产物不得原地覆盖」直接冲突。二者不可兼得。

**登记时机是硬要求。** 必须在 `open("xb")` 成功返回的瞬间把路径加入本次调用的 `created_paths`，不能等 `write` 或 `close` 成功后再登记——`open("xb")` 成功时文件已经由本次调用创建，此后的短写、flush 异常或 close 异常都会留下一个**不在清理清单里**的文件。

### 9.1 准确的保证

```
1  所有 payload、bytes、摘要与交叉校验先在内存完成
2  写前一次性检查全部目标路径均不存在
3  预检查发现任一目标已存在 → 在写第一个字节前失败
4  实际写入仍用 "xb"，防止预检查之后的竞态覆盖
5  任一步失败时，尽力删除**本次调用创建**的文件
6  绝不删除本次调用之前就已存在的任何文件
7  清理过程中的异常必须与原始异常分开报告，不得吞掉原始异常
```

**合同明确不声称整组原子提交。** 进程被强杀仍可能留下半套产物。私有产物与公开产物跨两个目录，没有天然的多文件原子提交。

**再次运行遇到残留文件必须失败**，并提示先执行显式清理——不得「存在就跳过」，不得自动覆盖。

> **开发期不靠放松本条来解决，靠换目录。** 每次试跑使用新的 tmp / staging output root，
> 就永远撞不上残留；正式目录一生只写一次。上面第 5 条的「尽力清理」只清**本次调用创建**
> 的文件，**不清理上一次运行的遗留**——那属于操作者的显式动作。三层发布语义见 1.6.1 / 1.6.2。

PR3 之后可再决定是否引入同卷 staging + 目录 rename，或由最后写入的 commit marker 表示整组可消费。本合同先冻结「预检查 + 独占创建 + 不覆盖 + 尽力清理」。

### 9.2 私有输出目录与公开产物固定位置

> **本节是一致性补正。** 原文写的是**单数**「生产入口必须校验解析后的输出目录位于
> `data/characterbench/calibration/` 之内」。该写法与本合同及设计文档中四处已冻结的
> authority 冲突，属于本合同的内部不一致，不是新增约束、不是范围扩大：
>
> | 出处 | 内容 |
> | --- | --- |
> | 本合同 §9.1 | 「私有产物与公开产物**跨两个目录**，没有天然的多文件原子提交」 |
> | 本合同 §3 / §5 | 公开文件名冻结为 `manifests/calibration_batch_v0.1.json` 与 `manifests/calibration_annotation_v0.1-preview.0.json` |
> | 设计 §5.1 | 公开产物画在 `evaluation/characterbench/calibration/manifests/` |
> | 设计 §5.2 | 私有批次画在 `data/characterbench/calibration/`，**不进入公开仓库** |
>
> 再加上 §1.6.1 把 published identity 定义为「正式 `calibration_batch_v0.1.json`
> **随 PR 合入 `dev-persona`**」——一个位于 gitignored `/data/` 内的文件不可能满足这条。
> 因此单 root 读法与「公开 manifest 可提交」不能同时成立，按上述 authority 补正为下面两条。

**私有输出目录：生产 CLI 显式接收，且必须解析到 `data/characterbench/calibration/` 本身。** 拒绝：

- `..` 逃逸；
- 解析后落到 `data/characterbench/calibration/` 之外的路径；
- 通过符号链接逃逸；
- 该目录的**子目录**（例如 `…/calibration/run-123/`）。公开 manifest 已冻结 `"private_payload_location": "data/characterbench/calibration/"`，设计 §5.2 也把 `batch1.json` / `batch2.json` 画成该目录的直接子文件；写进子目录会让公开 manifest 不再准确描述位置。**fresh staging 的做法是换一个 staging root（§1.6.2），在那个 root 内仍使用同一条规范相对路径**，而不是在正式目录下面加 run-id。

**公开输出目录：固定为 `evaluation/characterbench/calibration/manifests/`，不接受 CLI 重定向。** 它是仓库 schema 的一部分，不是用户的输出位置；允许 `--public-output-dir <任意路径>` 会让「正式公开 artifact 在哪里」重新变成一次运行时选择。仍需解析后检查符号链接，确保该目录本身不是一条指向仓库之外的链接——这不是隐私检查，而是保证准备提交的公开产物确实落在冻结位置。

**两套判据不得共用一个 `_validate_output_root()`。** 私有那条的目的是**隐私**（阻止把含 CharacterBench 正文的批次指向受跟踪目录），公开那条的目的是**位置固定**。共用一份实现只有两种结局：要么把公开产物一起拖进 `/data/`（回到本节补正前的矛盾），要么把 `/data/` containment 判据放松到能容纳 `manifests/`（隐私边界当场失效）。

测试可以对临时目录调用底层 serializer 与 writer，但**生产 CLI 不得让私有批次落在 `data/characterbench/calibration/` 之外**。否则「显式输出目录」本身就是一条把真实正文写进受跟踪目录的隐私逃逸路径。

---

## 10. 公开产物的隐私门禁

三层，缺一不可。

### 10.1 精确字段 allowlist（每种产物各一份）

不是类别级白名单，而是**每种公开产物的精确递归 schema**：公开 batch manifest 与 annotation preview/status 的合法键集合不同，batch manifest 明确不得含 annotation 状态。

公开产物只允许承载：版本号、计数、布尔状态、聚合摘要、selection group 统计、非识别性路径声明。

固定字符串字段必须校验**枚举或常量**，不只是类型：`contains_source_text is False`；`private_payload_location` 等于固定相对路径；组名精确等于冻结七组；`target_rule` / `diversity_key` 来自冻结枚举。

### 10.2 隐私哨兵

合成 fixture 中放入互不相似的哨兵值：

```
cand:persona_LEAK_CHARACTER_deadbe:0123456789abcdef
persona_LEAK_PERSONA
LEAK_CHARACTER_NAME
LEAK_SOURCE_FACT_TEXT
LEAK_RECORD_UID
```

生成公开产物后，直接检查最终 UTF-8 **字节**中五类哨兵均不存在（candidate ID、persona ID、character name、source fact text、record UID）。

**哨兵只能抓原样泄漏。** `.lower()`、截断、拆成多段、base64/hex 编码都能绕过。因此它是第二道门，不是唯一的门。

### 10.3 结构递归扫描

- **同时扫描 dict 的 key 和 value**——candidate ID 可以被当作对象键使用。
- 用 `re.search` 而非 `fullmatch`——否则 `"selected=cand:persona_…"` 这类子串会漏过。
- 任何位置不得出现匹配 candidate ID 格式的字符串；**尤其不得出现由 ID 形状字符串构成的 list**（这挡的是回退到「公开 candidate_ids 列表」那个已被否决的设计，哨兵抓不到它，因为那时是真 ID 而非哨兵）。
- 禁止键名（含单数形式，这是最容易漏的）：`mapping_candidate_id`、`candidate_id`、`candidate_ids`、`candidate_hashes`、`persona_id`、`persona_ids`、`character_name`、`character_names`、`source_fact_text`、`raw_fact_text`、`source_occurrences`、`evidence`、`record_uid`、`record_uids`。
- `candidate_id_digest` 只能是整组聚合摘要**单值**，不能是逐条 digest 列表。

**最强的一道门**是把公开对象与一个独立构造的「允许聚合投影」做**精确相等比较**，并从私有 selection 重新计算全部 count 与 digest——它不依赖黑名单的完整性。

### 10.4 威胁模型边界

**聚合 SHA 是完整性承诺，不是保密机制。** 摘要是无密钥 SHA-256，抽样是公开且确定性的，持有相同原始数据的人可以直接运行 builder 复现全部结果；小集合还可离线枚举验证。

若威胁模型是「公开仓库不直接再分发角色名与原文」，现方案成立；若目标是对**数据持有人**隐藏选择成员关系，现方案达不到。这个边界必须明写，不得让读者误以为摘要提供了后者。

### 10.5 失败诊断不得泄漏

生产入口不得原样透传包含 candidate ID 集合的 core 异常。当前 `build_calibration_set.py` 的组重叠异常会回显完整候选 ID 集合，`sampling.py` 的重复异常同样回显 ID，上游部分异常甚至以原文作为无 ID 时的兜底。

真实输入的 release 测试必须递归检查 **stdout、stderr 与最终异常文本**，均不含 `cand:persona_`、完整 `mapping_candidate_id`、`persona_id`、`character_name`、`source_fact_text`。

允许输出的诊断仅限：`selection_group`、期望计数、实际计数、不变量名称、错误类别。

---

## 11. Golden bytes 的两层划分

### 11.1 仓库内：只提交完全合成的 miniature golden

不含任何 CharacterBench 内容，覆盖：两个 batch 文件、public manifest、preview.0、bundle digest、selection group digest、隐私门禁、writer 生命周期。

### 11.2 受控真实环境：只记录聚合值

真实 149 条只验证并记录：58 / 91 / 149；七组计数；第二轮布尔值；每组聚合摘要；两文件 SHA；bundle 摘要；public manifest 字节；preview.0 字节。

**不能靠 `git status` 判断私有文件是否生成**——`/data/` 整体被 gitignore，生成器留下的私有文件不会出现在 `git status` 里。因此生成命令必须：

1. 接收**显式的私有输出目录**（并受 9.2 的私有边界约束）；公开产物写到 9.2 冻结的固定位置，**不由命令行指定**；
2. 返回实际生成的路径清单——**四个 artifact 全部在内**，不只是私有那两个；
3. 测试直接枚举**两个**目录的内容；
4. 断言没有额外文件；
5. 真实发布结束后由发布门禁直接读取这些路径核验。

---

## 12. 旧 decision 硬失败；不预先设计 migrator

**任何导致私有批次文件字节、批次业务版本或 bundle 摘要变化的修改，都必须发布新的 `calibration_batch_version`。** 旧 decision 文件不得通过改写顶层版本号或 SHA 继续使用；它们继续绑定旧的 `calibration_batch_version` 与旧的 `private_batch_bundle_sha256`。

**PR4 对新批次摄入旧 decision 时必须失败。**

注意这条与排序变更的关系：即使 `occurrence_id` 一个都没变，排序变化仍会改变私有文件字节 → 文件 SHA → bundle 摘要，旧 decision 依然全部失配。所以「只 bump 排序版本就能安全调整展示顺序」这个收益并不存在，第 1.6 节的矩阵据此要求同时递增 `calibration_batch_version`。

### 12.1 不在此时实现 migrator

当前没有真实迁移需求，而预先维护一份手工的等价性证明清单容易「复杂但不完整」——已实证的例子：一份看似完备的七项检查清单会漏掉 `character_name`，因为 candidate ID 的 `dedup_key()` 包含 `persona_id` 却**不包含** `character_name`，于是可以构造出「ID 集合相同、规则输出相同、occurrence 全字段相同、evidence 命中、标注原封不动，只有角色名变了」的情形，七项全过，而 `owner.role="persona"` 的人工判断已经指向另一个角色。

因此本合同只冻结**原则**，不冻结清单：

> 未来确需重绑定时，按 candidate ID 对齐后，比较旧、新记录的**全部非 annotation 规范载荷字段**，除专门列出的机械差异（例如 source-occurrence 数组顺序）外必须完全相等。任何其他差异使该候选回退 `pending`。不得用容易漏字段的人工清单证明等价。

这样 `character_name`、`persona_id`、`batch`、`sampling_reason`、`selection_group` 等自动落在比较范围内，不依赖有人记得把它们加进清单。

迁移器属于 PR4 或独立的 reconciliation 任务，不属于 PR3。迁移产物一旦存在，必须留在 `/data/` 内；公开侧只允许旧/新批次版本、bundle SHA 和聚合计数，禁止逐候选的证明结果。

---

## 13. `#31` 与 `#35` 的责任边界

设计文档曾表述「不处理跨平台 LF（已由 `#31` 完成）」，**该表述错误，已在本次合同中删除。**

| | 范围 |
| --- | --- |
| `#31` | `.gitattributes` 约束 **Git 对仓库源文件**的 checkout / commit 行尾规范化 |
| `#35` | **Python 运行时**以文本模式写出的 A3-L1 三个 JSON 产物 |

`#31` 不约束运行时写文件，因此不能用它关闭 `#35`。

`#35` 与本合同的关系：两者都要求字节级确定性，但**版本独立、实现不共用**。A1 / A3 运行时流水线 JSON 的 `characterbench_pipeline_json_bytes_v1` 与本合同的 `calibration_artifact_json_bytes_v1` 是两份合同，不得为了「统一」而合并——前者的产物已有冻结的发布审计记录，合并会一次性改变两条链的字节。两者的**结尾 LF 规则相反**：`characterbench_pipeline_json_bytes_v1` 无尾随 LF，`calibration_artifact_json_bytes_v1` 恰好一个尾随 LF。

**不要写成 `json_artifact_bytes_v1`。** 那个名字在 `#35` 中被显式否决过，理由正是避免与 `calibration_artifact_json_bytes_v1` 混淆；沿用它会让读者以为仓库里存在第三套序列化合同。

`#35` 已于 2026-08-05 关闭（COMPLETED），`characterbench_pipeline_json_bytes_v1` 已冻结并落地，因此它对 PR3 与 `#9` 均不再构成前置条件。本节保留的意义是**责任边界本身**：将来任何"统一两套 serializer"的提议都要先回到这张表。

---

## 14. PR3 合并前门禁清单

代码与测试全部就位、且下列每一条都有**实跑输出**为证之后，PR3 才可进入正式评审。

> **PR #65 合并时技术验收记录为：58 / 58 PASS。**
> **`2026-08-14` 证据重审后，第 30 / 31 / 33 项改判 `FAIL`，为 55 PASS / 3 FAIL。**
> **`2026-08-15` `#68` B2-A（PR `#72`，merge commit `cb16441`）合并后，第 30 项凭新证据
> 恢复 `PASS`，为 56 PASS / 2 FAIL。**
> **`2026-08-15` `#68` B2-B（PR `#75`，merge commit `1a15cac`）合并后，第 31 项凭新证据
> 恢复 `PASS`，为 57 PASS / 1 FAIL。**
> **`2026-08-15` `#68` B2-C（PR `#79`，merge commit `86db9c1`）合并后，第 33 项凭新证据
> 恢复 `PASS`，当前为 58 PASS / 0 FAIL。**
>
> **`58 / 0` 是 PR3 §14 这 58 条的状态，不是 `#68` 的生命周期状态；两者互不蕴含。**
> B2-D（`require_valid_calibration_record()` 的 release production wiring）**不属于**
> §14 的 58 条，因此它无论完成与否都不影响本行计数——**不得由「0 FAIL」推断 `#68`
> 的任何生命周期状态**，两个方向都不行。`#68` 的开闭取决于它自己的验收清单。
>
> B2-D 的实际进展另行记录，不写进本行计数：`2026-08-16` 由 PR `#82`（merge commit
> `da272d1`）完成接线；此前 B2-C 合并当时实测其生产调用点为 `0`。
>
> 三项按各自修复 PR 逐项回填，**不等四档齐备后统一改**——`#68` 已拆成四个独立 PR，
> 记账粒度必须跟着 PR 粒度走，否则本行在 `#72` 合并后就不再是当前事实。
>
> 改判理由（性质证据被证伪 ×2、接线证据缺失 ×1）与判据原则见
> [`a3_mc_pr3_section14_evidence.md`](a3_mc_pr3_section14_evidence.md) 的「重审」一节，
> 跟踪 Issue `#67`；三项对应的**生产代码缺陷修复**跟踪 Issue `#68`。
>
> 正确的状态演进是 `FAIL → 修复（#68）→ 新证据 → PASS`，**不是把历史误判覆盖掉**——
> 因此本行保留「合并时记录为 58 / 58」这段历史，不改写成「当时从来没有 58/58」。
>
> 逐项证据（test node / commit / release-candidate）见同一份文件。
> 项数、每个引用的 test node 与 commit SHA 均为脚本实测，非手数。
> 其中 `#43` 的真实 OS symlink 用例本地因 `WinError 1314` 跳过，由 ubuntu-latest 上的
> CI run `31599941472` 实跑关闭。

**字节确定性**

- [x] 三类产物均通过 `calibration_artifact_json_bytes_v1` 单一入口写出
- [x] 输出不含 `b"\r"`（**不是** `b"\r\n"`——合同写的是「仅 LF」，孤立 CR 同样违反。`json.dumps` 会把正文中的 `\r` 转义成 `\\r`，因此合法输出的最终字节里不可能出现裸 `0x0D`）
- [x] 输出不以 UTF-8 BOM 开头
- [x] 恰好一个尾随 LF
- [x] 同一 payload 重复生成字节完全一致
- [x] 文件 SHA 等于对 `read_bytes()` 直接计算的 SHA
- [x] 门禁禁止受哈希产物使用未指定 `newline` 的文本模式写入
- [x] 6.2 的 **17 组**键序常量每一组都有字面量断言；改任一层键序 golden 转红（红绿双证）
- [x] `occurrence_count_distribution` 的键按整数值升序，且键序被断言（不是只断言键集合）
- [x] annotation 状态产物顶层**不含** `covers_full_batch` / `covered_candidate_count`；两者只出现在 `source_decision_artifact` 内
- [x] preview.0 的 `source_decision_artifact` 为 `null`

**摘要**

- [x] `candidate_id_digest_v1` 空集 golden 等于 `e3b0c442…`
- [x] 重复 ID 输入转红
- [x] 非法格式 ID 输入转红
- [x] `batch_bundle_digest_v1` 拒绝路径集合不等于 `{batch1.json, batch2.json}`
- [x] 拒绝重复 path、额外键、缺失键
- [x] 拒绝 `record_count` 为 bool
- [x] `record_count != len(records)` 转红
- [x] 条目内键序变化不改变摘要（`sort_keys=True` 生效的证明）
- [x] **`sha256` 反向门禁四条**：短于 64 位拒绝；64 位大写拒绝；含非十六进制字符的 64 位串拒绝；非 `str`（int / None）拒绝。四条各自必须抛错，**不得只是产出不同摘要**
- [x] 条目非 `dict`（如三元素 list）时抛 `TypeError`，且错误信息指向条目类型而非索引失败
- [x] `path` 非 `str` 时拒绝

**结构与交叉一致性**

- [x] `wrapper.batch_id` == 公开 `batch` == `calibration_record.batch`，三层逐条相等
- [x] envelope 的 `selection_group` 与内存中唯一组归属逐条相等
- [x] `batch1.json` 只含 `batch1_context_dependent`
- [x] `batch2.json` 只含其余六组
- [x] 两文件 ID 并集 == 七组 ID 并集 == `total_count` == 149
- [x] `sum(batch_files.record_count)` == `sum(selected_count)` == `total_count`
- [x] PR3 接收手工构造的 `CalibrationCoreBuild` 时仍调用 core 不变量断言

**Schema**

- [x] A3-MC release boundary 对从 `CalibrationCoreBuild` 当前对象图机械可达的 strict-int positions 执行 exact-int validation（`type(v) is int`）；wire ingestion boundary 独立保持 exact-type validation —— **状态演进：`#65` 合并时 `PASS`（命题过宽，误判）→ `2026-08-14` `#67` 重审 `FAIL`（有限样本被外推成「全部整数字段」）→ `2026-08-15` `#68` B2-A（PR `#72`）修复后凭新证据 `PASS`**。本项命题已由「全部整数字段拒绝 bool」**收紧**为上述 trust-boundary 形式：`MappingCandidate(occurrence_count=True)` 现在**仍能**作为普通 Python 对象构造出来，本项**不**声称所有 mutable core 对象永远无法持有 bool。闭包为机械派生的 8 个位置，另有 7 个位置 `not present at this validation boundary`（登记不是豁免），见 [`a3_mc_b2a_strict_int_inventory.md`](a3_mc_b2a_strict_int_inventory.md)
- [x] `CalibrationRecord` 的构造与 `dataclasses.replace()` 路径要求 `mapping_risk_flags` 为 exact tuple、成员为 exact str，并且序列属于 §7.2 冻结的四种 canonical forms —— **状态演进：`#65` 合并时 `PASS`（命题过宽，误判）→ `2026-08-14` `#67` 重审 `FAIL`（实测接受真逆序、重复项、超长元数与 `list` 容器）→ `2026-08-15` `#68` B2-B（PR `#75`）修复后凭新证据 `PASS`**。本项命题已由「只接受四种规范序列」**收紧**为上述构造路径形式：**不**声称通过 `object.__setattr__` 绕过 frozen dataclass 后的任意内存状态仍保持规范。裁决权威是单一精确闭域 `CANONICAL_RISK_FLAG_FORMS`，其前另有两道恒等类型闸（`type(flags) is tuple` / 每个 `type(flag) is str`）——精确闭域用 `==` 判定，`str` / `tuple` 子类会等值命中，与 `True == 1` 同类。闭域由 AST 扫描绑回生产 `flags.append()` 的源码顺序，见 `tests/evaluation/characterbench/calibration/test_risk_flags_canonical_form.py`
- [x] `candidate_id_digest_v1()` 只调用 `parse_mapping_candidate_id()`，**不接收也不需要** `record_persona_id`
- [x] `CalibrationRecord` 的正常构造与 `dataclasses.replace()` 路径通过 `__post_init__` 调用 `validate_mapping_candidate_binding()`；`CalibrationCoreBuild` 的 current-state / release 校验在产物装配**之前**对全部当前记录再次调用**同一个** binding authority。删除任一条生产接线，对应的验收组独立转红。<br>本项**不**声称任意构造后内存状态始终合法：绕过正常构造机制产生的非法状态可以存在，本项保证的是这些状态在进入 `CalibrationCoreBuild` current-state / release trust boundary 时被重新校验并 fail closed。<br>**历史**：`#65` 合并时判 `PASS`（误判）→ `2026-08-14` `#67` 重审改判 `FAIL`（当时命题是「校验走 validator」，实测**生产侧零调用点**，§7.3 两层设计整体未接线）→ `2026-08-15` `#68` B2-C（PR `#79`，merge commit `86db9c1`）凭新证据恢复 `PASS`，直接接线点由 `0` 变为 `2`
- [x] 「形状合法但属于另一个 persona」的 ID：绑定层**拒绝**、形状层**放行**——两条各有测试，证明分层生效而非退化成同一个函数
- [x] 含换行的 ID 在形状层即被拒（证明 `["a","b"]` / `["a\nb"]` 碰撞防护不依赖绑定层）
- [x] 未排序 `source_occurrences` 被拒

**Writer**

- [x] 使用 `open("xb")`，不使用 `Path.write_bytes()`
- [x] 短写检测
- [x] created 登记发生在 `open("xb")` 成功的瞬间
- [x] 预检查发现任一目标存在时，零字节被写出
- [x] 失败时清理本次创建的文件，不动既有文件
- [x] 清理异常与原始异常分别报告
- [x] 生产入口拒绝解析后不等于 `data/characterbench/calibration/` 的私有输出目录（含 `..`、子目录与符号链接逃逸）
- [x] 公开产物固定写到 `evaluation/characterbench/calibration/manifests/`，CLI 无法重定向
- [x] 私有与公开两套路径判据是两份实现，不共用一个校验函数

**隐私**

- [x] 每种公开产物各有精确 allowlist
- [x] 五类哨兵在最终字节中零命中
- [x] 递归扫描覆盖 key 与 value，使用 `search` 而非 `fullmatch`
- [x] 公开产物中不存在 ID 形状字符串构成的 list
- [x] `contains_source_text is False`（不是 `not value`）
- [x] `private_payload_location` 等于固定值
- [x] stdout / stderr / 异常文本零泄漏
- [x] 仓库内 golden 全部为合成数据，无 CharacterBench 内容
- [x] 生成命令返回四个 artifact 的完整路径清单，测试枚举**两个**目录并断言无额外文件

**真实输入验收（本地受控环境，非公开 CI）**

> **适用范围声明（固定数字只绑定 bot_test）**
>
> 本合同中的 92、58、34、149、七组 population / selected / unique-persona 统计以及 `auto_control = 10`，**仅绑定 `attribute_consistency_bot_test.json` 经当前预处理后形成的、具有上述 `input_sha256` 的固定输入**。它们不是 CharacterBench 任意文件或任意子源的通用产出保证。
>
> 更换输入文件、数据源或 dataset version 后，**必须重新执行风险统计和抽样可行性评估，并发布新的 `calibration_batch_version`**；不得沿用本批次的七组数量。
>
> **某组无法构造时，应先判断数据构成和合同适用范围是否变化，不得默认归因于抽样器缺陷。**

- [x] 58 / 91 / 149
- [x] 七组计数 58 / 34 / 17 / 10 / 10 / 10 / 10
- [x] `selected_unique_persona_count` 29 / 3 / 17 / 10 / 5 / 10 / 8
- [x] `second_round_used` 仅 `batch2_mr3`、`batch2_mr4` 为 true
