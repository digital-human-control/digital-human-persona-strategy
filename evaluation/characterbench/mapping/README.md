# A3 Layer1 自动映射（Issue #9，内部版本 4.1–4.14）

对应 GitHub Issue #9。把 A1.5 修复后的 250 条 `all_processed_records.json`
按角色分组，自动映射成 `persona_schema` 候选约束，供 Layer2 人工复核。
**内部版本 4.1（Layer1 规则层）
已冻结**，这部分不再变化。本轮的三处修改全部在Layer1.5接口（尚未接入真实模型）
和发布校验脚本上，不影响Layer1的分类结果。

## 用法

```bash
python -m evaluation.characterbench.mapping.run_layer1 \
  <corrected_dataset>/all_processed_records.json \
  <输出目录>

python -m evaluation.characterbench.mapping.verify_release_csv \
  data/characterbench/processed/all_processed_records.json \
  --audit-file evaluation/characterbench/audits/layer1_v4_14/auto_mapped_audit.json
```

## v4.14：Layer1.5接口的两个校验漏洞 + 审计门禁的一个可选加固

**1. 空`evidence_span`会被校验放过**：Python里`"" in "任何字符串"`永远是
`True`，之前没有单独检查`evidence_span`是不是空字符串，导致
`RelationProposal(evidence_span="")`这种输出不会被`validate_llm_output()`
拒绝。修复：先检查非空，再检查是不是`source_fact_text`的子串。

**2. 空字符串`abstain_reason`被当成合法弃权**：`abstain_reason=""`之前会
被判定为"已弃权"，但没有真实弃权理由。修复：把三态契约做成硬约束，写进
`Layer15Output.__post_init__()`——`None`=未弃权，非空字符串=明确弃权，
空字符串直接在构造时报错，不留到`validate_llm_output()`才发现。

**3. 审计文件里可能残留过时记录**：门禁严格检查每条auto_mapped候选必须有
一条approved审计记录，但没有检查审计文件里是否有"当前已经不再是
auto_mapped"的旧记录。这类旧记录不是安全问题（规则收紧后候选变成
needs_review了，不代表现在有风险被隐藏），所以做成**warning，不拦发布**——
`verify_release_csv.py`现在会分别输出"提示"和"问题"两类信息，只有后者
影响退出码。当前34条审计记录跟34条auto_mapped候选完全对应，没有触发这个
警告。

**顺带清理**：设计文档第6节之前手写了一份`validate_llm_output()`的伪代码，
跟`layer1_5_types.py`里真实实现的内容会独立演进——上一轮"示例自相矛盾"
那个bug根源就是这种重复维护导致的脱节。这次把伪代码删掉，改成指向真实
实现+测试文件，只列当前覆盖了哪些校验点，不再维护第二份会漂移的拷贝。

## 验证记录

```
$ python -m compileall -q .
$ python -m pytest tests/ persona_schema/ -q
79 passed
$ python -m evaluation.characterbench.mapping.verify_release_csv <真实数据路径>
发布前校验全部通过：CSV列表字段可解析、auto_mapped候选均有审计记录、正反序输出字节级一致。
```

新增测试：`test_empty_evidence_span_is_rejected_not_vacuously_true`、
`test_empty_string_abstain_reason_is_illegal`，以及`verify_release_csv.py`
本身的一整套pytest用例
（`tests/evaluation/characterbench/mapping/test_verify_release_csv.py`，
7个测试，包含显式审计文件参数校验，并用
`monkeypatch`替换审计文件路径，不用像之前几轮那样手动改真实审计文件再改
回来）——包括专门验证"过时审计记录是warning不拦发布"这条新加的宽容路径。

## 架构问题：Layer1.5该不该进运行时对话流程

明确结论：**不该**。Layer1.5产出的是运行时架构图里`P`（共享人设画像/约束库）
这个只读资源本身，不是运行时流程里的一个节点——`P`在任何架构图里都没有
入边，因为它是已经离线准备好、直接被读取的东西。二期对话策略管理组给
意图/情绪识别加的"小模型主判+大模型教师/兜底"模式，跟
`docs/characterbench/layer1_5_design.md`
第10节设想的未来蒸馏路径是同一个模式，但即便真的做了蒸馏，产物也是让离线
流水线本身更快重跑，不会变成实时对话链路上的一环。

## 实际跑在250条真实数据上的最终结果（Layer1，未变化）

```
input_records: 250, unique_personas: 240
mapping_status: auto_mapped=34, needs_review=1865
```

## Issue #9 准确性收口阶段（内部版本 4.1–4.14）已冻结的边界

- [x] 真实250条数据全量运行，覆盖全部record
- [x] 34条自动候选全部完成AI辅助代码与规则审计，结构化记录在
  `auto_mapped_audit.json`；`reviewer_type=ai_assisted_code_review`，
  该审计结论不等于`human_confirmed`
- [x] 裸代词、连接词+代词、省略主语、命名续接（含最小场景）的跨分句风险
  统一降级
- [x] 去重时任何一个来源存在上下文风险，最终候选不得自动通过
- [x] 正序/倒序输入的candidates.json/csv/summary/预览YAML全部字节级一致
- [x] candidate_id不受字段分隔符、输入顺序影响
- [x] 发布前校验脚本：CSV可解析、审计门禁严格核对、确定性覆盖全部产物

不再继续为语言变体扩规则。后续同类问题统一转入Layer1.5（设计已完成，
接口已编码并测试，模型调用未接入）。

## 已知、明确不在Layer1规则范围内的问题

- 真正的语义共指消解——转Layer1.5
- 多关系长句拆分——转Layer1.5
- 实体规范化（带描述性前缀的实体名）——转Layer1.5
- P0/P1按target constraint精确匹配收敛范围——转后续校准 Issue
- `RelationType`词表覆盖动词性关系表达——转Layer1.5或人工扩表
- `value_boundary`的topic/preferred_position语义抽取——转Layer1.5
- persona同名冲突的精确判断（当前是启发式阈值）
- 失败运行的原子性（临时目录+成功后替换）
