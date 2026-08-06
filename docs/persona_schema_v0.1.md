# persona_schema v0.1 共享人设约束契约

## 1. 定位

`persona_schema/` 是项目内部共享契约层，被以下模块只读消费：

- A3 离线 P 资产建设；
- B2 人设一致性检测；
- 对话策略管理；
- A5 benchmark target linking；
- 公共编排与日志追溯。

它负责：

- 定义角色人设由哪些约束构成；
- 定义约束如何序列化；
- 定义 `constraint_id` 如何生成；
- 加载时执行 fail-fast 完整性校验。

它不负责：

- 判断回复是否跑偏；
- 选择对话策略；
- 从 CharacterBench 自动生成正式 P；
- 决定 benchmark 样本关联哪条约束。

## 2. 目录与消费方式

```text
persona_schema/
├─ models.py
├─ id_generator.py
└─ loader.py

personas/
└─ examples/

persona_consistency/   # 只读消费
 dialogue_strategy/    # 只读消费
 evaluation/           # 离线构建与评测
```

运行时由组合根统一加载一次，再注入两个业务模块：

```python
from persona_schema.loader import load_persona

persona = load_persona(persona_path)
strategy_manager = DialogueStrategyManager(persona_constraints=persona)
consistency_checker = PersonaConsistencyChecker(persona_constraints=persona)
```

两个业务模块不直接读取 YAML，也不各自加载不同版本。

## 3. 五类约束

### 3.1 `identity_facts`

表达角色自身可核验的稳定事实，例如背景、经历、成就、兴趣和人格特征。

### 3.2 `relationships`

表达目标 persona 与其他实体之间的关系。

必须保留：

- relation type；
- target entity；
- relation status；
- source relation；
- evidence；
- owner 是否确实为目标 persona。

复杂 owner 归属不得仅凭词面关键词直接确认，应进入 A3-MC、A3-L1.5 或 A3-L2。

当前 `RelationType` 包含基础关系和由真实数据补充的 classmate、family_member、in_law、teammate、ally、authority 等类型；`RelationStatus` 使用 current/former/unknown 表达关系状态。

### 3.3 `value_boundaries`

表达角色对明确主题的稳定立场、偏好与价值边界。

只有原始证据足以支持 topic 和 preferred position 时，才允许进入正式 P snapshot。

### 3.4 `prohibited_items`

v0.1 提供结构占位，用于未来表达明确禁止、拒绝或不可接受的内容。

当前 CharacterBench A3-L1 不能稳定产出此类约束。没有可靠 evidence 和 `human_confirmed` 结论时必须标记 unsupported，不得为了 B2 检测范围补造约束。

### 3.5 `language_style`

v0.1 提供语言风格结构，但当前离线数据只支持有限维度。无法稳定映射的风格描述不得直接进入正式 P snapshot。

## 4. A3 映射提醒

原始 domain 只能作为候选提示，不能直接静态映射为 constraint type。

例如，原始“社会关系”记录可能实际属于：

- identity fact；
- value boundary；
- aspiration；
- unsupported。

A3-L1 必须保留 mapping confidence、mapping method 和 unsupported 状态。复杂关系归属进入 A3-MC/A3-L1.5/A3-L2，不继续扩充词面规则。

## 5. 状态分层

不同阶段的状态不能混用：

```text
A3-L1 mapping_status:
  auto_mapped | needs_review

A3-L1.5:
  llm_proposed | abstain

A3-L2 human decision:
  human_confirmed | rejected | unsupported | pending
```

只有 `human_confirmed` 可以进入 P snapshot。

- `auto_mapped` 不等于 `human_confirmed`；
- `llm_proposed` 不等于 `human_confirmed`；
- `pending` 不得进入 preview、rc1 或 v1.0；
- `rejected` 和 `unsupported` 必须与正式约束隔离。

## 6. 映射风险与 Issue 优先级

A3 映射风险使用：

```text
mapping_risk_tier = MR0-MR5
```

GitHub Issue 业务优先级使用：

```text
P0 / P1 / P2
```

两者必须严格区分。旧 `review_priority=P0-P6` 不再作为正式 A3 风险口径。

## 7. constraint_id

格式：

```text
<persona_id>:<constraint_type>:<subtype>:<content_hash>
```

`content_hash` 基于排序后的 canonical JSON 计算，并截断 SHA-256。

要求：

- 同一逻辑约束重复运行得到相同 ID；
- 数据重排序不改变 ID；
- 内容变化必须反映在 ID 中；
- schema 或 ID 规则变化必须提升版本；
- A5 target linking 必须绑定具体 P snapshot 和 constraint ID。

语义字段进入 ID；附属运行配置通过 persona version 追踪。

## 8. 只读与完整性校验

`PersonaConstraints` 及叶子约束使用不可变结构。

`load_persona(path, strict=True)` 必须检查：

- schema version 完全匹配；
- constraint type 与所在数组一致；
- 必填字段非空；
- ID 不重复；
- persona 前缀正确；
- 存储的 ID 与当前内容重新计算结果一致。

`strict=False` 只允许离线诊断，不用于正式运行链。

## 9. P snapshot 分阶段发布

A3-L2 按以下阶段发布：

```text
persona_snapshot_preview
persona_snapshot_rc1
persona_snapshot_v1.0
```

每个阶段都只能包含 `human_confirmed` 约束，但覆盖范围和冻结程度不同。

每个 snapshot 至少记录：

- release stage；
- persona snapshot version；
- persona schema version；
- mapping/risk/review version；
- input SHA-256；
- artifact SHA-256；
- included personas；
- included constraint types；
- unresolved counts。

## 10. 与 B2-SIGNAL 的关系

B2-SIGNAL 读取指定版本 P snapshot，并输出 `PersonaConsistencySignal`。

一期检测范围只包含当前数据能够稳定支撑的：

- identity facts；
- confirmed relationships；
- explicit value boundaries。

`prohibited_items` 和部分 `language_style` 在有稳定 P 来源前不进入一期检测范围。

## 11. 与 A5 的关系

A5-Target 只能把评测样本关联到指定版本 P snapshot 中已经存在的 constraint ID。

A5 不得：

- 反向新增 P 约束；
- 修改 P 内容；
- 用 annotation score 决定约束是否进入 P；
- 把 A3-L1 自动候选当作正式 P。

## 11bis. 落盘字节合同 `persona_yaml_bytes_v1`（`#41`）

**与 `schema_version` 是两个正交的轴。** schema 版本描述字段含义；字节合同版本描述
同一份内容如何落成确定的字节。字段没变而字节规则变了，该升的是后者。

| 项 | 规则 |
| --- | --- |
| 编码 | UTF-8，**无 BOM** |
| 行尾 | **只有 LF**，任何位置不得出现 CR |
| 文件结尾 | **恰好一个 LF** |
| 字段顺序 | `PersonaConstraints.to_dict()` 的顺序（`sort_keys=False`） |
| 非 ASCII | `allow_unicode=True`，中文落字面量，不转 `\uXXXX` |
| PyYAML | 由 `constraints/serialization-py313.txt` 钉死 `6.0.3` |
| canonical writer | `persona_schema.loader.save_persona()` — **二进制写** |

### 为什么必须二进制写

旧实现用 `path.open("w", encoding="utf-8")`。实测：同一个 persona 在 Windows 上落盘
**2008 字节**，LF 基准是 **1959 字节**，差值 **49** 恰好等于文件里的 LF 总数——文本模式
把每个 `\n` 翻成 `\r\n`。内容一模一样，两个平台 SHA-256 完全不同。身份必须以字节为准。

### 尾随换行：仓库里三份字节合同规则不一致，这是刻意的

```
characterbench_pipeline_json_bytes_v1   无尾随 LF
calibration_artifact_json_bytes_v1      恰好一个尾随 LF
persona_yaml_bytes_v1                   恰好一个尾随 LF
```

第一条那个「不加尾随 LF」是由既有身份锚 `input_sha256` 倒推出来的，persona YAML 没有
对应锚点，不能照抄。选「恰好一个尾随 LF」的理由是实测：`yaml.dump()` 本来就以单个 LF
结尾，冻结现状**不改变仓库内既有示例的 SHA-256**，比创造一次无谓的字节迁移好。

### 违规只抛不改

实测 PyYAML 6.0.3 从不吐裸 CR（值里的 `\r` 被转义成双引号标量里的两个字符，round-trip
相等）。因此出现裸 CR 只可能意味着 emitter 行为变了或 writer 被改坏——两种都必须让人
看见。静默替换还会在「值本身含 CR」时损坏数据。

### PyYAML 版本与 golden bytes 绑定

`constraints/serialization-py313.txt` 头部已写明：**改动 PyYAML 版本号必须同时重新生成
`tests/persona_schema/fixtures/persona_full_example_golden.yaml` 并核对差异，不得单独升级。**

## 12. v0.1 冻结边界

v0.1 不继续承载以下扩展：

- conversation memory 与稳定人设的完整分离模型；
- 更细的 behavior/style 约束；
- knowledge boundary；
- safety override metadata；
- 多模态角色约束。

确有需求时应创建新的 schema 版本 Issue，并提供迁移规则与兼容性测试。

## 13. 对话策略负责人评审清单

对话策略负责人重点确认：

- [ ] dialogue_strategy 仅依赖 `PersonaConstraints`；
- [ ] 人设实例由组合根统一加载；
- [ ] value boundaries 能支持策略候选约束过滤；
- [ ] prohibited items 的结构不会阻塞未来短路与 fallback；
- [ ] language style 能支持策略指令卡；
- [ ] relation type/status 能覆盖当前策略需要；
- [ ] 当前 v0.1 契约不会阻塞首版 StrategyExecutionSignal。