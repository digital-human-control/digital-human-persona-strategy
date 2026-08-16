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
  --source-id attribute_consistency_bot_test \
  --output-root layer1_output/characterbench_cleaning
```

`--source-id` **必填**（`#88`）：它是 dispatch authority，决定用哪个 source adapter 读取
输入的字段结构。刻意不提供默认值——猜错来源不会报错，只会产出一份**看起来正常、实则来自
错误结构假设**的产物，而这正是 `attribute_consistency_human_test` 曾被整批判成
`missing_reference_answer` 的成因。合法值由 `source_adapters` 注册表决定，当前为：

```text
attribute_consistency_bot_test      本目录记述的清洗规则针对它
attribute_consistency_human_test    #88 阶段 A 接入，其参考答案位于 messages.reference
```

**`human` 目前只完成了阶段 A**：adapter 与字段合同已由合成夹具验证，但**尚未在真实
受控输入上复跑过**（`#88` 阶段 B）。所以「已注册」不等于「已验收」——本节第 3 行描述的
清洗规则仍是从 bot 语料推导的，未声称对 human 同等适用。

注意 `--source-id` 与报告里的 `source_scope` 是两件事：后者由输入文件名派生、只进报告，
**不参与决定用哪个 adapter**。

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
## 输入变化后的下游动作：默认重跑，迁移是受控例外

A1 输入或审核任务队列一旦变化，**下游的默认动作是重跑，不是重新验证**。逐个下游的
默认动作见 Issue #6 的「输入变化的全链失效矩阵」。

受控例外分**两级**，粒度不同、**互不替代**，各有自己的四条件：

| 级别 | 控制的动作 | 四条件在 |
| --- | --- | --- |
| 整轮结果复用 | 整个下游运行结果能否直接沿用、**跳过重跑** | 下文「下游整轮结果复用」 |
| 决定级迁移 | 已经进入重跑 / reconciliation 之后，**某条历史人工决定**能否搬到新任务上 | 下文「决定级迁移例外」 |

一个最能说明区别的场景：

```text
review_task_queue_sha256 变化
  → 整轮复用的条件 2 失败 → 整轮下游必须重跑
  → 但重建任务后，某些 (record_uid, task_type) 对应的任务仍完全相同
  → 这些单条旧人工决定仍可按决定级四条件逐条迁移
```

反过来，若只是上游多了一个消费者根本不读的字段——完整 artifact SHA 变了，而 consumer
projection、生产规则、队列、consumer contract 全都没变——就可以走整轮复用例外，根本不
需要进入决定级 reconciliation。

**两套四条件同时有效，不是新版取代旧版。**

### 决定级迁移例外

> 权威在 Issue `#6`「迁移旧结果的显式例外」。此处**落库**，不重新发明语义。

旧人工决定只有**同时**满足以下四条，才能在 reconciliation 中迁移：

1. `record_uid` 不变；
2. `task_type` 不变；
3. task payload hash 不变；
4. 来源文本及审核问题语义不变。

任一条不成立**或无法证明** → 不迁移该决定，**重新审核**。

#### 第 3、4 条 fail closed：缺证据不是 GREEN

`task payload hash` **必须引用对应任务生产者已有的确定性 payload identity 及其生成
规则**。若无法定位它的字段集合、序列化规则或身份派生方式，该条件即判 **not proven**，
不得迁移旧决定。**不允许为了迁移临时发明一个新的 hash 算法**——那等于让被迁移方自己
定义迁移是否合法。

> **现状实测：仓库里目前没有这样一个任务级 payload identity。** 因此在建立它之前，
> 第 3 条恒为 not proven，决定级迁移**不可用**。这不是笔误，是当前的真实状态。
>
> ```text
> 队列条目按「记录」产出（每条 25 键），而 §370 的任务粒度是 (record_uid, task_type)；
>   从条目投影到某个 task_type 的字段子集 —— 该投影在仓库里不存在
>
> 条目含 source_index         —— `#6` 验收已明文不再以它作为稳定标识，
>                                含它的哈希天然随输入顺序漂移
> 条目含 human_*_decision     —— 待人工填写的槽位，一记录裁决就变；
>     与 human_notes             把它们计入任务身份会自相矛盾
>
> 现有的相关确定性身份只有两个，都不是任务 payload identity：
>   review_task_queue_sha256                整份队列文件
>   stable_key_digest(record_uid, task_type) 只覆盖键、不覆盖 payload，且截断至 12 位
> ```

第 4 条同理：拿不出审计证据就判 **not proven → 不迁移**，不能靠 reviewer 主观说
「看起来一样」。

### 下游整轮结果复用：独立于决定级迁移的受控例外

本节控制「是否允许跳过整个下游重跑」；上一节的决定级四条件控制「已经进入重跑 /
reconciliation 之后，某条历史人工决定是否可迁移」。**两套条件粒度不同，互不替代。**

沿用旧的下游结果（不重跑）**只在下列四条同时成立时**才被允许，否则一律重跑：

1. **下游可见输入等价。** 对该下游**实际消费**的 A1 投影做确定性比较：记录集合、
   `record_uid`、顺序（若下游依赖顺序）以及全部被读取字段，在新旧两侧逐值等价，
   或其确定性 projection SHA 完全相同。

   > 这里**刻意不要求** `processed_records_sha256` 相同。若完整 artifact SHA 都没变，
   > 下游绑定的输入身份根本没变，也就不需要启动例外——那样这条例外会退化成非例外。
   > 它真正的用途是：**完整 SHA 因新增无关字段等原因变了，而消费者实际看到的东西
   > 没变**。
   >
   > 消费字段列不出来、或投影无法确定性生成时，**例外不可用，直接重跑**。
   > 「新增了一个字段，下游应该不读」不能靠口头判断。
   >
   > projection SHA 要能当证据，还必须满足**本节条件 4** 对「投影定义本身可定位、
   > 可版本化、可复算」的要求；一个来历不明的 SHA 不构成等价证明。

2. **生产规则与任务宇宙未变。** `preprocessing_pipeline_version` 与
   `review_task_queue_sha256` 都与旧运行一致。**任一变化即关闭例外**，fail closed：

   ```text
   preprocessing_pipeline_version 变了  →  不允许迁移，重跑
   review_task_queue_sha256 变了        →  不允许迁移，重跑
   ```

   队列变化会改变 A2 / A3 / A6 / A5 的整串任务集合，因此**队列变化目前没有受控迁移
   例外**。`preprocessing_pipeline_version` 是 `#6B-3c` 建立的独立 authority，正是为
   「规则是否变了」提供判据——不用 `0.3.0` / `1.2.0` 这类 artifact release 版本冒充。

3. **下游消费合同未变。** 不只是「字段集合未增删」——下面这种变化字段集合完全相同、
   语义却已经不同：

   ```text
   quality_status:  "review" → "pass"
   ```

   所以要求的是：下游代码 / 版本，及其读取字段、过滤条件、ID 派生、排序与抽样规则、
   seed、任务选择等**消费语义**均未变化。要登记哪些字段见**本节条件 4** 的登记表——
   最小字段集只在那一处维护，不在这里另开一份会各自漂移的副本。

   上游**新增**字段可以不构成变化，但必须能证明 `新增字段 ∉ consumer read-set`，
   而不是「看起来没用」。

4. **迁移显式登记，且不改写历史 provenance。** 每次受控迁移至少记录：

   ```text
   downstream / consumer
   consumer version / commit
   consumer 的 declared read-set
   consumer config / seed（若消费语义依赖它们）

   producer artifact name / manifest binding key
   old / new producer artifact SHA

   projection definition / version
   projection serializer + hash algorithm
   old / new consumer-visible projection SHA

   preprocessing_pipeline_version
   review_task_queue_sha256

   为何符合前三条 · evidence command / script / path · 迁移决定与责任人
   ```

   其中两项最容易被写成几年后无法复算的孤证，单独点名：

   - **producer artifact SHA 必须连同 artifact 名（或 manifest binding key）一起登记。**
     一次 A1 release 里不止一个产物；若干年后只剩一串 SHA，无从判断它说的是
     `all_processed_records.json`、review queue 还是别的文件。
   - **projection SHA 必须连同它的生成规则一起登记。** 否则后来者可以改动投影字段
     顺序、记录排序规则、serializer、hash 算法乃至投影脚本本身，而结果照样叫
     "projection SHA"，新旧两个值早已不可比。

   > **projection identity 只有在 projection 定义本身可定位、可版本化、可复算时才算
   > 证据；临时脚本算出的孤立 SHA 不足以启用受控例外。**

   这**不要求**先建一套 projection framework。一个受版本控制的一次性脚本就够，
   只要生成规则跟着结果一起落库：

   ```text
   script     = <repo 内受版本控制的投影脚本路径>   # 示例；当前仓库尚无此文件
   commit     = <执行该脚本时的 commit>
   serializer = characterbench_pipeline_json_bytes_v1
   algorithm  = sha256
   ```

   重点不在工具形态，在于**不能只有结果、没有生成规则**。

   登记位置放 migration / reconciliation ledger；**不要为这一条临时扩 artifact
   schema**——现有 manifest 没有表达「治理例外」的结构。

   **旧结果原本的 provenance 不得覆盖。** 不允许把旧产物的 `source = old SHA` 直接
   改成 `source = new SHA` 再假装它本来就是新数据跑出来的。正确形态是显式登记：

   ```text
   reused_from = old run
   bound_to    = new run
   mode        = controlled_migration
   ```

**这条例外的意义**：允许完整 artifact 因新增无关字段等原因改变 SHA，但**绝不允许
消费者实际看到的东西发生变化**。
