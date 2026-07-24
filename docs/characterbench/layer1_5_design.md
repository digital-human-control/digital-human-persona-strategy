# Layer1.5 设计文档（LLM结构化预标注）

**状态：设计草案；接口数据结构与确定性校验器已编码并有测试覆盖
（`layer1_5_types.py`），真实模型调用、prompt正文和API接入尚未实现。**
本文档是接口契约草稿，供后续实现时参考，
不包含任何API调用代码，也不改变Layer1/Layer0现有的确定性保证。

## 1. 为什么需要这一层

Layer1（`evaluation/characterbench/mapping/`）是纯规则实现，v4.2到v4.11的
十一轮迭代反复验证了同一件事：跨分句共指、省略主语这类问题不是"关键词表
不够全"，是任务本身超出了字符串匹配能解决的范围。每一轮修复都是"发现一个
具体反例→加一条保守规则→用真实数据验证没有引入新回归"，这个过程本身没有
问题（每一步都有测试、都在真实数据上验证过），但它的**上限**是规则能表达
的模式集合，而中文自然语言里"谁在说谁"这件事的表达方式几乎没有上限。

Layer1不应该继续朝这个方向扩：见README"Layer1规则层到此为止"。但
`needs_review`队列里因为共指/省略主语被保守降级的候选，不应该只能靠纯人工
逐条看——这正是LLM结构化预标注能提供价值的地方：**降低人工成本，不替代
人工真值**。

## 2. 不做什么（先说清楚边界）

- **不**让LLM直接生成或修改`personas_preview/*.yaml`。Layer1的
  `promote_auto_mapped()`只消费`mapping_status=="auto_mapped"`的候选，
  Layer1.5的输出无论如何都不会是这个状态，见下方状态机。
- **不**信任模型自报的置信度分数。
- **不**把已经被Layer1切碎的segment单独喂给模型。必须输入完整的
  `source_fact_text`（`_split_compound_fact()`拆分前的原文），模型才有
  可能正确判断"父亲是风行涛"这条关系到底属于谁。
- **不**在`run_layer1.py`的主流程里同步调用模型。Layer0/Layer1至今最大的
  优势是快、确定、可测试、正反序字节级一致——引入网络调用、非确定性模型
  输出、API失败重试，都不应该污染这一层。Layer1.5是**读取Layer1产出、
  另外产出一份新文件**的独立离线脚本，不修改`layer1_candidates.json`本身。

## 3. 状态机

```
        Layer1规则                Layer1.5(LLM，未实现)              Layer2(人工)
            │                            │                              │
  明确模式──►auto_mapped                 │                              │
            │                            │                              │
  不确定────►needs_review ───(可选)──────►llm_proposed ───人工确认───────►human_confirmed
            │                            │           ───人工否决───────►rejected
            │                            └──abstain──►（保持needs_review，
            │                                          不产出llm_proposed）
            └────（人工可以跳过Layer1.5，直接看needs_review原文）────────►human_confirmed
                                                                          │
                                                          schema表达不了──►unsupported
```

`llm_proposed`是一个**新的中间状态**，不是`mapping_status`枚举值的替代，是
在其基础上新增的字段（见下方schema），因为一条候选可以同时是
`mapping_status=needs_review`（Layer1的判断）和`llm_review.decision=
"mapped"`（Layer1.5的建议）——两者都要留痕，不能互相覆盖。`llm_proposed`
**不能**未经人工直接变成`human_confirmed`，这是最初就要在代码里做硬约束的
地方，不是靠文档口头约定。

## 4. 输入契约：给模型完整事实，不给切碎的segment

调用前先按`persona_id + source_fact_text`去重（同一条profile原文可能在
多个record里重复出现，见`_dedup()`已经在用的思路），避免对1835条
`needs_review`候选逐条调用模型——实际需要调用的是去重后的**原始完整fact
数量**，远小于候选数量。

```json
{
  "persona_id": "persona_丰兰息_xxxxxx",
  "persona_name": "丰兰息",
  "source_fact_text": "在他的生活中，最为重要的人是他的妻子风惜云，也是他的挚爱，她的大哥是风写月，父亲是风行涛",
  "rule_candidates": [
    {"mapping_candidate_id": "cand:...", "relation": "spouse", "subject": "风惜云", "mapping_status": "auto_mapped"},
    {"mapping_candidate_id": "cand:...", "relation": "sibling", "subject": "风写月", "mapping_status": "needs_review", "context_dependent": true},
    {"mapping_candidate_id": "cand:...", "relation": "parent", "subject": "风行涛", "mapping_status": "needs_review", "context_dependent": true}
  ],
  "allowed_relation_types": ["spouse", "parent", "child", "sibling", "..."],
  "allowed_relation_status": ["current", "former", "unknown"]
}
```

`rule_candidates`把Layer1已经算出来的东西一并给模型看——不是让模型重新
做一遍实体识别，是让模型专注在Layer1做不了的那件事：**判断每条关系到底
属于谁**。`allowed_relation_types`/`allowed_relation_status`直接来自
`persona_schema.RelationType`/`RelationStatus`，模型输出必须落在这个枚举
集合里，不能自己发明新值。

## 5. 输出契约：实体归属，不是直接的persona约束

```json
{
  "entities": [
    {"entity_id": "E0", "name": "丰兰息", "role": "persona"},
    {"entity_id": "E1", "name": "风惜云", "role": "other"},
    {"entity_id": "E2", "name": "风写月", "role": "other"},
    {"entity_id": "E3", "name": "风行涛", "role": "other"}
  ],
  "relations": [
    {
      "owner_entity_id": "E0", "relation": "spouse", "target_entity_id": "E1",
      "status": "current", "evidence_span": "他的妻子风惜云"
    },
    {
      "owner_entity_id": "E1", "relation": "sibling", "target_entity_id": "E2",
      "status": "current", "evidence_span": "她的大哥是风写月"
    },
    {
      "owner_entity_id": "E1", "relation": "parent", "target_entity_id": "E3",
      "status": "current", "evidence_span": "父亲是风行涛"
    }
  ],
  "unresolved_references": [],
  "abstain_reason": null
}
```

只有`owner_entity_id`对应`role=="persona"`的那个entity的relation，才允许
进入`llm_proposed`候选池；`owner_entity_id`是`role=="other"`的relation
（比如上面第二、三条，owner是风惜云不是丰兰息），明确记录为
"识别到了，但不属于这个persona"，**不生成任何候选**，也不能被误用。这样
"父亲是风行涛"这条会被模型正确识别成"属于风惜云的父亲"，不会进入丰兰息的
persona约束——从根子上避免"别人的父亲被写成人设角色的父亲"这类问题，而不是
像Layer1那样只能事后保守降级。

**允许模型直接放弃判断**：`abstain_reason`非空时，整条fact不产出任何
`llm_proposed`候选，原样保留在Layer1的`needs_review`状态，等人工看。"模型
每次都必须选一个答案"比"模型可以说不确定"更危险。

## 6. 强制校验：evidence_span必须能在原文里精确找到

这是让模型输出可信的关键一步，不是可选项。真实实现在
`layer1_5_types.py`的`validate_llm_output()`里，有测试覆盖
（`tests/evaluation/characterbench/mapping/test_layer1_5_types.py`），这里不再重复贴一份伪代码——上一轮
文档里手写的示例字符串和真实校验规则不一致过一次（`evidence_span`不是
`source_fact_text`的精确子串），教训是：会跟实现一起演进的内容不该在
文档里维护第二份拷贝，容易脱节。

当前覆盖的校验点（随代码变化，以`layer1_5_types.py`为准）：
- `evidence_span`不能为空字符串，且必须是`source_fact_text`的精确子串
- `relation`/`status`必须落在`persona_schema.RelationType`/`RelationStatus`
  枚举内（`tests/evaluation/characterbench/mapping/test_layer1_5_types.py`里有专门测试这两个枚举跟
  `persona_schema`保持同步，不会手动漂移）
- `entities`里恰好有且仅有1个`role=="persona"`的entity
- `entity_id`唯一、`owner_entity_id`/`target_entity_id`必须在`entities`
  里声明过
- `abstain_reason`非空时`relations`必须为空（两者同时非空是矛盾状态）；
  `abstain_reason`本身不能是空字符串（要么`None`要么非空的弃权理由）

这个函数本身**不需要LLM**，是纯代码校验，跟Layer0的其他确定性校验（比如
`persona_schema.loader`的`strict=True`）风格一致，现在就可以写、可以测试，
不依赖真的接入模型。

## 7. Provenance：和已有的review_provenance体系统一

```json
{
  "layer1_5_task_id": "l15:persona_丰兰息_xxxxxx:a1b2c3d4e5f6",
  "source_candidate_ids": ["cand:persona_丰兰息_xxxxxx:...", "cand:persona_丰兰息_xxxxxx:..."],
  "llm_review": {
    "model_provider": "...",
    "model_name": "...",
    "model_version": "...",
    "prompt_version": "a3_layer15_v0.1",
    "input_hash": "sha256(...)",
    "raw_model_output": {},
    "parsed_decision": {},
    "validation_passed": true,
    "review_timestamp": "...",
    "decision_source": "llm_proposed"
  }
}
```

`layer1_5_task_id`（`l15:<persona_id>:<sha256(source_fact_text)前12位>`）是
一次"喂完整fact给模型"的任务标识，跟`mapping_candidate_id`不是一回事——
一次任务的输出可能对应Layer1原来的多个候选（比如上面丰兰息的例子，一次
任务覆盖了风写月+风行涛两条候选）。`source_candidate_ids`记录这次任务
覆盖了哪些Layer1候选，让模型结果、人工审核结论和Layer1候选能稳定关联，
不用靠字符串模糊匹配去猜。

`decision_source`取值延续项目里已经在用的枚举风格
（`same_model_dual_prompt_consensus`/`cross_model_consensus`/
`single_llm_review`/`human_confirmed`/`human_overridden`，见A6审核的
`review_provenance`设计），不重新发明一套命名。

## 8. 双阶段建议（Extractor + Verifier），成本可控时再启用

第一遍：Extractor按上面的输出契约产出`entities`/`relations`。
第二遍：Verifier只做一件事——检查Extractor的输出是否存在"关系归属错配、
evidence_span无法回指、relation越权（比如把identity_fact类内容错误包装成
relationship）"。两遍不一致时，整条fact转`needs_human_review`，不自动选
其中一遍。

这一步在真正接入模型、看到第一批Extractor单独跑的效果之后再决定要不要做——
如果去重后的fact数量本来就不大（250条数据目前是这个规模），可能不需要
双阶段也能把成本控制住；数据规模变大之后再引入Verifier更合理。

## 9. 什么时候用这一层

不是对全部needs_review候选（当前1865条）跑模型。优先级沿用现有的
`review_priority`体系：P0（score=1）→ P1（semantic_support_review_pending）
之后，**再叠加**"这条候选是不是因为共指/省略主语被规则保守降级的"
（`context_dependent==true`，或者未来可能出现的
`mapping_method=="semantic_parse_required"`）作为是否值得调用Layer1.5的
筛选条件——不是每一种`needs_review`都值得用模型预标注，`unknown`长尾（纯粹
缺乏关键词信号的性格/背景描述）未必比人工直接按角色批量看更划算，这个判断
留给实际接入时根据效果调整，本文档不预先下定论。

## 10. 后续是否蒸馏出小模型

方向上合理，但现在不是时机，也不应该现在就下具体结论。

**前提条件没满足**：蒸馏需要先有一批数量足够、质量有保证的标注数据——这批
数据恰恰应该来自Layer1.5实际跑起来之后积累的`llm_proposed`→
`human_confirmed`记录。250条数据规模下，去重后真正需要模型判断的fact数量
不大，远不够支撑一次有意义的蒸馏/微调。合理的顺序是：先让Layer1.5真的跑
起来、积累出有代表性的量（不只是这批数据，未来CharacterBench其余12个文件
接入之后，或者线上人设文档持续产生新数据之后），再评估要不要蒸馏，不要
反过来。

**什么时候值得做**：给一个具体、可检验的触发条件，不是"以后看情况"——当
以下任一条件成立时，值得启动评估：
- 大模型调用的单次成本或延迟已经成为线上pipeline的实际瓶颈（不是理论上
  可能，是已经观测到）；
- 已经积累了足够数量（数量级由那时候的实际情况定，不在这里预先定死）、
  跨越多个persona和多种共指/省略主语模式的`human_confirmed`记录。

**蒸馏目标不一定是"缩小版通用LLM"**：这个任务本身很窄——"给一段话和几个
候选实体，判断每条关系归属于谁"——比起蒸馏一个仍然是生成式的小LLM，更可能
划算的是训练一个专门做"实体归属判别"的小模型（比如基于encoder的span分类/
匹配模型），这类模型训练数据需求量通常比蒸馏一个还保有生成能力的LLM小得多，
推理成本也低得多。这个选择本身也应该等第一批`human_confirmed`数据出来后再
定，不在这里预先假设答案。

**现在能为将来的蒸馏做的事，是现在就做好**：`llm_review`里保留
`raw_model_output`+`parsed_decision`+`input_hash`，加上人工确认结论
（`human_confirmed`/`human_overridden`），这套记录本身就是未来训练数据的
原始材料。这也是为什么第6节的校验和留痕设计要现在就做扎实——不是为了
"记录得好看"，是因为这批数据将来真的可能被拿去训练点什么，标注质量現在
打折扣，将来能拿来蒸馏的数据质量也跟着打折扣。

## 11. 现在可以留出的接口

不接入真实API，但下面这部分现在就能写、能测，不依赖任何模型调用：

- **数据结构**：本文档第4/5/7节的JSON schema，对应写成Python dataclass
  （`EntityRef`/`RelationProposal`/`Layer15Input`/`Layer15Output`），放在
  一个新模块里（比如`evaluation/characterbench/mapping/layer1_5_types.py`），
  现在就可以是真实、可以import、有测试的代码，不是只存在于markdown里的
  想法。
- **第6节的`validate_llm_output`校验函数**：纯代码，不需要模型，可以现在
  写、现在测——用构造好的"看起来像模型输出"的字典去跑，覆盖"evidence_span
  在原文里/不在原文里""relation不在枚举内""persona实体不是恰好1个"这几种
  情况。这是将来真正接入模型时第一道防线，越早写好、测好，越不会等到
  真的接入模型时才发现校验漏了什么。
- **`run_layer1.py`里的对接点**：不写任何调用逻辑，只在summary输出里加一个
  预留字段位置的注释，标明"未来Layer1.5会读取这里、把结果写到一个新的
  `layer1_5_proposals.json`，不会修改`layer1_candidates.json`本身"，让后面
  接手的人一眼看到这个模块未来要在哪里接进来，不用重新读一遍设计文档才能
  找到落点。

不做的：任何实际的网络调用代码、模型选型、API key管理、prompt正文——这些
是团队需要专门决策的事，不应该在"顺手"的时候被悄悄定下来。
