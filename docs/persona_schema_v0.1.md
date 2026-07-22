# persona_schema_v0.1 设计说明

对应 GitHub Issue 3 / B1。

## 1. 定位

`persona_schema/` 是**共享契约层**（shared contract package），不是"第三方共享包"——
它是项目内部的，被 `persona_consistency`（一致性检测消费方）和 `dialogue_strategy`
（策略管理消费方）共同只读依赖，不属于其中任何一个。

它负责：
- 定义一个角色的人设由哪五类约束构成；
- 定义约束如何序列化到 YAML；
- 定义 constraint_id 如何生成；
- 加载时做基本的完整性校验。

它不负责：
- 判断一段回复是否跑偏（`persona_consistency/checker.py` 的职责）；
- 选择用什么对话策略（`dialogue_strategy/manager.py` 的职责）。

## 2. 目录位置

```
digital-human-persona-strategy/
├─ persona_schema/              # 本包：schema定义本身
│  ├─ __init__.py
│  ├─ models.py                 # 约束的"形状"
│  ├─ id_generator.py           # constraint_id 确定性生成
│  └─ loader.py                 # 读写 + 反序列化时的完整性校验
│
├─ personas/                    # 具体角色的实例数据（数据，不是代码）
│  ├─ README.md
│  └─ examples/                 # 示例/测试用角色，不是正式上线角色
│     └─ persona_bai_zhantang.yaml
│
├─ persona_consistency/         # 消费方①：import persona_schema
├─ dialogue_strategy/           # 消费方②：import persona_schema
│
├─ evaluation/characterbench/   # 离线数据集/评测工具，独立生命周期，不进本PR
│
├─ tests/persona_schema/
│  └─ test_persona_schema.py
│
└─ docs/persona_schema_v0.1.md  # 本文档
```

`persona_consistency/models.py` 和 `dialogue_strategy/models.py` 放的是**各自模块特有**
的数据结构（检测结果、策略指令卡等），不是人设本身的schema——同名文件放不同内容，
不冲突。

## 3. 运行时依赖方式：组合根加载一次，两个模块各自只读注入

**不要**让 `persona_consistency` 和 `dialogue_strategy` 各自调用 `load_persona()`。
两次独立加载可能读到不同版本，而且两个模块本不需要知道人设数据存在文件里。

```python
from persona_schema.loader import load_persona

persona = load_persona(persona_path)                          # 只加载一次

strategy_manager = DialogueStrategyManager(persona_constraints=persona)
consistency_checker = PersonaConsistencyChecker(persona_constraints=persona)
```

```
personas/*.yaml
      ↓
persona_schema.loader
      ↓
PersonaConstraints对象（frozen，不可变）
      ↓
pipeline.py 统一注入
      ├─→ dialogue_strategy
      └─→ persona_consistency
```

两个业务模块因此：
- 都不知道 YAML 文件放在哪里，都不处理文件 IO；
- 都只依赖 `PersonaConstraints` 这一个接口；
- 不会加载出两个不同版本的人设；
- 以后把 YAML 换成数据库，不需要改这两个模块。

## 4. 五类约束结构

两层：`identity_facts`/`relationships` 必须可直接支撑 A3 映射；`value_boundaries`
基础结构；`prohibited_items`/`language_style` 扩展结构（形状已定，完整判定逻辑留到后续）。

| 约束类型 | 子类型/受控词表 | 说明 |
|---|---|---|
| `identity_facts` | `IdentitySubtype`: background/experience/achievement/interest/personality | |
| `relationships` | `RelationType`（19值，见下）+ `RelationStatus`: current/former/unknown | 原始 CharacterBench 措辞保留在 `source_relation` |
| `value_boundaries` | `strength`: soft/hard | |
| `prohibited_items` | `severity`: soft/hard | |
| `language_style` | — | 至少一个属性非空才允许创建 |

**`RelationType` 词表**（基于对250条 `attribute_consistency_bot` 真实数据中全部43条
`relationship_setting` 记录的核验确定，不是凭空猜的）：

基础13类：`spouse` `parent` `child` `sibling` `friend` `colleague` `teacher` `student`
`employer` `employee` `partner` `rival` `other`

数据驱动新增6类：`classmate`（同班同学，≥3条真实样本）`family_member`（"视为家人"等
非血缘家人关系）`in_law`（姻亲：妹夫、大舅子等）`teammate`（教练/队友复合关系）
`ally`（结盟/同伴关系）`authority`（君主/统治者与臣民关系）

明确不单独开类型的近义词（归入更通用类型，原文进 `source_relation`）：
`confidant`→friend；`coach`→teacher；`fan`→other；`companion`→视上下文归入 friend/partner/ally

**`RelationStatus`** 处理"前女友""前妻"这类关系：不为每个"前-"关系单独开
`RelationType`值，而是用正交的 `status` 字段（`RelationType.PARTNER` +
`RelationStatus.FORMER`），避免枚举过度膨胀。

`RelationType`/`RelationStatus` 冻结前必须确定；后续扩表会导致已生成的
`constraint_id` 变化（哈希payload包含relation/status取值），扩表前评估好影响面。

## 4.1 A3 映射提醒：不能盲信原始 domain

250条真实数据核验发现：即使原始 domain 标注是"社会关系"，也有记录语义上不该
进 `relationships`——例如"想完全控制网络舆论、成为网络女皇"（更接近
value_boundary/aspiration）、"在E.L. Medical公司工作"（更接近
identity_fact.background）、"穿越前家庭贫困"（identity_fact.background）。

Issue 4（A3 Layer1）不能写成简单的 `domain → constraint_type` 静态映射表，
应该是"原始domain提供候选类型 → 结合query/answer/目标事实做语义判断 → 输出最终
constraint_type"，且要保留 `mapping_confidence` 和 `unsupported_in_schema_v0.1`
这两个已经规划的字段——这几条真实反例正好证明它们不是过度设计。

## 5. constraint_id：确定性、非自由文本哈希、且与内容强绑定

规则：`<persona_id>:<constraint_type>:<subtype>:<content_hash>`

`content_hash` 不是哈希调用方随手拼的字符串，而是哈希一个**结构化 payload**（按key排序
的canonical JSON，SHA-256截断12位）。好处：

- 同一逻辑约束不会因为不同人拼字符串的习惯不同得到不同ID；
- 同一输入重复运行得到相同ID；
- 数据重排序不改变ID；
- 不同 persona 之间不碰撞（`persona_id` 是哈希payload之外、ID本身的前缀）；
- 空内容在构造阶段直接抛 `ValueError`，不会生成"看起来合法"的假ID。

**哪些字段进ID哈希、哪些不进，是明确的产品决策，不是随手漏掉**：

| 约束类型 | 进ID（内容语义的一部分） | 不进ID（附属配置，靠persona_version追踪） |
|---|---|---|
| `IdentityFact` | subtype, value | — |
| `Relationship` | subject, relation, value, **status** | — |
| `ValueBoundary` | topic, preferred_position, **strength** | exceptions |
| `ProhibitedItem` | scenario, prohibited_behavior（severity通过ID的subtype槊位体现） | fallback_action, trigger_patterns |
| `LanguageStyle` | formality, sentence_length, empathy_level, preferred_phrases, **avoided_phrases** | — |

粗体是相对第一版修正的地方：`strength`/`avoided_phrases`/`status` 之前漏了，
会导致"软性倾向"和"硬性规则"、"避免说A"和"避免说B"、"现任"和"前任"在其余
字段相同时得到同一个ID——这些都是内容语义层面的问题，必须参与哈希。
`exceptions`/`fallback_action`/`trigger_patterns` 则是有意排除：调整豁免场景、
兜底话术或触发词不代表"变成另一条约束"，只通过 `persona_version` 追踪。

**每个类都提供 `expected_constraint_id(persona_id)`**，用当前字段值重新计算一遍ID。
`PersonaConstraints.validate()` 会用它核对"存的ID"和"按当前内容应该是的ID"是否
一致——只改内容不改ID（篡改，或者migration脚本半途改了一半）会被直接抓出来，
不会像纯粹的"ID非空+不重复+前缀对"这类结构检查那样被放过。

## 6. 只读约束：运行时保证，不是口头约定

`PersonaConstraints` 及五类叶子结构全部 `@dataclass(frozen=True)`，集合字段全部是
`tuple` 不是 `list`。`persona.identity_facts.append(...)` 会直接抛异常，而不是"两个
模块说好不改"这种依赖自觉的约定。

当前选择保留标准库 `dataclasses` 而不是引入 Pydantic——项目还没有在别处统一采用
Pydantic 之前，不为这一个包单独引入新依赖。如果以后项目整体转向 Pydantic，把这些
`@dataclass(frozen=True)` 换成 `BaseModel(frozen=True)` 是对下游调用方透明的小改动。

## 7. 反序列化时的完整性校验（fail-fast）

`load_persona(path, strict=True)`（默认）：

1. `schema_version` 必须与包内 `SCHEMA_VERSION` 完全一致，不一致直接抛异常——
   本包只实现了 v0.1，不接受声称是别的版本的文件，真正需要兼容旧版时应该做
   显式的 migration 层，不能让 loader 自己猜。
2. 每条记录的 `constraint_type` 字段必须与它所在的数组一致（`identity_facts` 数组里
   的记录必须标 `identity_fact`……），不一致直接抛 `PersonaSchemaValidationError`，
   不会静默按数组位置纠正——文件损坏了就是损坏了，不能假装没看见。
3. 每个约束类自己的 `__post_init__` 无条件校验必填字段非空——不管是 `.create()`、
   loader直接构造、还是别的路径，都逃不掉，不存在"某条路径比较严格、某条路径
   比较宽松"的情况。
4. 构造完成后自动跑 `PersonaConstraints.validate()`：重复ID / persona前缀不匹配 /
   **`constraint_id` 与当前内容重新计算出的ID是否一致**（检测内容被篡改但ID
   没跟着更新的情况），有问题直接抛异常。

`strict=False` 只允许离线调试工具使用（比如"先加载看看具体哪里有问题"这种场景），
不应该出现在正式 pipeline 里。

## 8. 已知限制 / 下一步

- `value_boundaries`/`prohibited_items`/`language_style` 目前只保证结构合法，完整
  判定逻辑（B2硬红线检测器等）留到后续周期。
- `RelationType`/`RelationStatus` 词表基于250条真实数据核验，但只是v0.1；随A3
  实际映射过程可能还需要补充，补充前评估对已生成 `constraint_id` 的影响。
- 本包不提供批量迁移工具——CharacterBench 250条数据到 `PersonaConstraints` 的映射
  是 Issue 4（A3 Layer1）的范围，不在本PR内。A3映射时注意不能盲信原始domain
  字段，见4.1节的真实反例。

## 9. 策略管理负责人 review 清单

策略管理负责人不需要审查哈希实现细节，重点确认以下几点，可直接复制进 Issue 3 评论：

```markdown
## dialogue_strategy 字段评审

已从对话策略管理模块视角检查 persona_schema_v0.1：

- [ ] dialogue_strategy 仅依赖 PersonaConstraints，不依赖 persona_consistency
- [ ] 人设实例由组合根统一加载，manager.py 不直接读 YAML
- [ ] value_boundaries 能支持策略候选硬约束过滤
- [ ] prohibited_items 能支持禁止行为短路和兜底动作选择
- [ ] language_style 能支持策略指令卡的语气与避免事项生成
- [ ] RelationType / RelationStatus 能覆盖当前策略所需的关系判断

评审结论：

- [ ] APPROVE
- [ ] REQUEST CHANGES

修改意见：
（填写具体字段和原因）
```
