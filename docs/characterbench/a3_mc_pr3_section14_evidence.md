# `#37` §14 合并前门禁清单 —— 58 项逐条证据绑定

> **原则：每个 checkbox 必须指向一个独立、可复查的证据来源。**
> 不因为「附近有很多测试」就勾。找不到直接证据的一律标 `PARTIAL` / `GAP` 报出来，
> 本轮**不为了让表变绿而新增测试或修改实现**。

**证据优先级**（同一项有多层证据时取最强的作主证据）：

```
真实 RC evidence  >  behavior test + mutation evidence  >  static/AST gate  >  代码阅读
```

代码阅读不作为唯一关闭依据。

**状态定义**

| 状态 | 含义 |
| --- | --- |
| `PASS` | 合同要求被直接证明，可勾 `[x]` |
| `PARTIAL` | 只证明了其中一部分，**不可**勾 `[x]` |
| `SKIPPED` | 合同要求该测试，环境阻止执行且无等价证明 |
| `GAP` | 发现未覆盖的合同/治理风险 |

**证据来源缩写**

| 缩写 | 指向 |
| --- | --- |
| `T:<file>::<node>` | `tests/evaluation/characterbench/calibration/<file>` 中的测试节点 |
| `T2:<file>::<node>` | `tests/evaluation/characterbench/<file>` 中的测试节点（与 `gate_analysis` 同目录的门禁） |
| `M:<id>` | 该项 GREEN commit 消息里登记的缺陷注入编号（如 `E2-8`） |
| `RC:<§>` | [`a3_mc_pr3_release_candidate_evidence.md`](a3_mc_pr3_release_candidate_evidence.md) 对应章节，commit `6432d7a` |
| `G:<file>` | 静态 / AST 门禁 |

---

## A. 字节确定性（11）

| # | §14 item | Status | Evidence type | Exact evidence | Note |
| --- | --- | --- | --- | --- | --- |
| 1 | 三类产物均通过 `calibration_artifact_json_bytes_v1` 单一入口写出 | PASS | test + mutation + RC | `T:test_prepare_release.py::test_serializer_is_called_exactly_four_times`、`::test_the_four_serializer_inputs_are_four_distinct_payloads`；`M:E1-3`；`RC:§6.1` | spy 包真实生产函数而非假实现，所以「4 次」同时证明了四份 bytes 确实出自该 serializer。`E1-3`（batch1 序列化两次、batch2 漏掉）仍恰好 4 次，靠实参映射抓住 |
| 2 | 输出不含 `b"\r"` | PASS | test | `T:test_artifact_bytes.py::test_has_no_carriage_return`；`T:test_writer_lifecycle.py::test_bytes_are_written_in_binary_mode` | 后者用 `b"a\nb\n"` 探针，文本模式会翻成 `\r\n`，`read_bytes()` 立刻分叉；`M:E2-6` 文本模式注入 11 红 |
| 3 | 输出不以 UTF-8 BOM 开头 | PASS | test | `T:test_artifact_bytes.py::test_has_no_bom` | |
| 4 | 恰好一个尾随 LF | PASS | test + RC | `T:test_artifact_bytes.py::test_ends_with_exactly_one_lf`；`T:test_prepare_release.py::test_every_artifact_ends_with_exactly_one_lf` | 后者覆盖四份真实产物 |
| 5 | 同一 payload 重复生成字节完全一致 | PASS | RC + test | `RC:§6.3`（RC-A vs RC-B 四份 byte-for-byte identical）；`T:test_artifact_bytes.py::test_repeated_calls_are_byte_identical`；`T:test_prepare_release.py::test_repeated_preparation_is_byte_identical` | **主证据取 RC**：两次完全独立 generation、两个 fresh root，比合成 golden 强 |
| 6 | 文件 SHA 等于对 `read_bytes()` 直接计算的 SHA | PASS | RC | `RC:§5.1` | 本次之前只有内存侧证据；RC 首次在真实落盘字节上闭合 |
| 7 | 门禁禁止受哈希产物使用未指定 `newline` 的文本模式写入 | PASS | static gate + mutation | 静态门禁：`T2:test_calibration_io_write_gate.py::test_every_calibration_io_module_writes_binary_only`、`::test_the_gate_discovers_modules_automatically`、`::test_a_new_module_would_be_covered_without_editing_any_list`、`::test_pinned_newline_text_write_is_rejected_here_although_35_accepts_it`；commit `2366586`（`M:A7-1`…`A7-4`）；行为侧：`T:test_writer_lifecycle.py::test_open_uses_exclusive_binary_mode`、`::test_bytes_are_written_in_binary_mode`、`::test_write_bytes_is_not_used`；`M:E2-6` | A14-7 补齐。门禁**自动发现** `calibration/io/*.py`，不再依赖手工名单。`M:A7-4` 是关键证据：新建一个此前不存在的 `future_module.py` 写 `p.open("w", newline="")`，**未改任何名单**即转红。`M:A7-1` 另证裁决映射的分界线——该形态在 `#35` 的 `gate_analysis` 下判 `OK`，本门禁仍拒 |
| 8 | 6.2 的 **17 组**键序常量每一组都有字面量断言；改任一层键序 golden 转红（红绿双证） | PASS | test + mutation | 字面量断言：`T:test_frozen_key_orders.py::test_all_seventeen_groups_are_frozen`、`::test_frozen_constant_matches_its_documented_count`；17/17 synthetic golden 与重排证伪：`T:test_key_order_goldens.py::test_group_matches_its_transcribed_golden`、`::test_reordering_the_group_breaks_the_golden`（各参数化 16 组）、`::test_distribution_matches_its_transcribed_golden`、`::test_lexicographic_distribution_order_breaks_the_golden`（第 17 组）、`::test_every_frozen_group_has_a_golden`、`::test_the_goldens_are_transcribed_not_recomputed`；commit `9327b42`（`M:A8-1`…`A8-4`）；生产输出侧仍有 `T:test_private_batch_assembly.py::test_wrapper_key_order_is_frozen`/`::test_envelope_key_order_is_frozen`、`T:test_public_manifest.py::test_top_level_key_order_is_frozen`、`T:test_annotation_preview0.py::test_top_level_key_order_is_frozen` 等 | A14-8 补齐。此前「改键序转红」只对 12/16 个常量成立，四个没有生产消费者。改用 synthetic miniature 独立物化后 **17/17 全部可证伪**，产物合同一动不动。`M:A8-1`（改 `OWNER_ANNOTATION_KEYS`）与 `M:A8-2`（改 `CORRECTED_CONSTRAINT_KEYS`）各 1 红——**本档之前这两处改动不会让任何测试转红** |
| 9 | `occurrence_count_distribution` 的键按整数值升序，且键序被断言 | PASS | test + RC | `T:test_frozen_key_orders.py::test_occurrence_count_distribution_keys_sort_numerically`、`::test_occurrence_count_distribution_string_sort_would_be_wrong`、`::test_occurrence_count_distribution_ignores_insertion_order`；`T:test_public_manifest.py::test_occurrence_count_distribution_uses_numeric_key_order`；`RC:§3` | 真实分布 `{"1":1803,"2":79}` 与 `#37` §3:391 冻结示例逐字相同。真实数据上数值序与字符串序同解，`test_current_real_distribution_cannot_falsify_the_contract` 已登记该事实，鉴别力由 2/10 合成夹具提供 |
| 10 | annotation 状态产物顶层不含 `covers_full_batch` / `covered_candidate_count` | PASS | test + RC | `T:test_annotation_preview0.py::test_covers_full_batch_is_absent_from_the_top_level`、`::test_top_level_has_exactly_ten_keys`；`T:test_privacy_schema_gate.py::test_preview_rejects_manifest_only_fields`；`RC:§3`（preview 顶层 10 键） | |
| 11 | preview.0 的 `source_decision_artifact` 为 `null` | PASS | test + RC | `T:test_annotation_preview0.py::test_source_decision_artifact_is_none`、`::test_source_decision_artifact_is_not_an_empty_object`；`T:test_privacy_schema_gate.py::test_preview0_requires_a_null_source_decision_artifact`；`RC:§5.3` | 空对象 `{}` 单独被拒——它等于声称「有来源、只是内容空」 |

## B. 摘要（11）

| # | §14 item | Status | Evidence type | Exact evidence | Note |
| --- | --- | --- | --- | --- | --- |
| 12 | `candidate_id_digest_v1` 空集 golden 等于 `e3b0c442…` | PASS | test | `T:test_candidate_id_digest.py::test_empty_collection_matches_sha256_of_empty_bytes`、`::test_empty_collection_accepts_any_empty_container` | |
| 13 | 重复 ID 输入转红 | PASS | test | `T:test_candidate_id_digest.py::test_duplicate_ids_raise`、`::test_duplicate_check_runs_before_shape_validation`、`::test_set_input_can_never_trigger_the_duplicate_check` | 最后一条登记了「`set` 是合法 `Collection`，它没有能力发现调用方已经丢掉重复信息」 |
| 14 | 非法格式 ID 输入转红 | PASS | test | `T:test_candidate_id_digest.py::test_illegal_shape_is_rejected`、`::test_illegal_shape_is_rejected_even_among_legal_ids`、`::test_trailing_newline_id_is_rejected` | |
| 15 | `batch_bundle_digest_v1` 拒绝路径集合不等于 `{batch1.json, batch2.json}` | PASS | test | `T:test_batch_bundle_entries.py::test_entry_count_must_be_exactly_two`、`::test_frozen_path_tuple_is_exported_and_ordered`、`::test_path_is_a_logical_name_not_a_filesystem_path` | |
| 16 | 拒绝重复 path、额外键、缺失键 | PASS | test | `T:test_batch_bundle_entries.py::test_duplicate_paths_are_rejected_before_the_set_check`、`::test_entry_keys_must_be_exactly_three`；`T:test_batch_bundle_payload.py::test_extra_keys_are_rejected_not_silently_dropped` | |
| 17 | 拒绝 `record_count` 为 bool | PASS | test | `T:test_batch_bundle_entries.py::test_bool_record_count_is_rejected`、`::test_bool_would_serialize_differently` | 后者证明这条不是洁癖：`True` 会序列化成 `true`，摘要因此不同 |
| 18 | `record_count != len(records)` 转红 | PASS | test + RC | `T:test_bundle_identity.py::test_declared_count_must_equal_actual_records`、`::test_declared_count_mismatch_is_checked_on_both_files`；`RC:§5.1`（三层 count 逐条相等） | `T:test_batch_bundle_entries.py::test_record_count_is_not_cross_checked_against_any_batch_content` 登记了分层：entry 校验层**不该**做这条交叉核对 |
| 19 | 条目内键序变化不改变摘要（`sort_keys=True` 生效的证明） | PASS | test | `T:test_batch_bundle_payload.py::test_entry_internal_key_order_does_not_change_the_payload`、`::test_without_sort_keys_the_bytes_would_differ`、`::test_fixture_entry_key_order_is_not_alphabetical` | 第三条是前两条的可证伪前提 |
| 20 | `sha256` 反向门禁四条（短于 64 / 大写 / 非十六进制 / 非 `str`），四条各自必须抛错 | PASS | test | `T:test_batch_bundle_entries.py::test_sha256_must_be_64_lowercase_hex`（参数化覆盖前三类）、`::test_sha256_must_be_str`、`::test_sha256_uses_fullmatch_not_search`、`::test_without_the_check_these_would_serialize_silently` | 最后一条正面证明「不得只是产出不同摘要」——去掉校验后这些值会静默序列化 |
| 21 | 条目非 `dict` 时抛 `TypeError`，且错误信息指向条目类型而非索引失败 | PASS | test | `T:test_batch_bundle_entries.py::test_entry_must_be_a_dict`、`::test_list_entry_fails_at_the_type_check_not_at_indexing`、`::test_subclass_of_dict_is_rejected` | |
| 22 | `path` 非 `str` 时拒绝 | PASS | test | `T:test_batch_bundle_entries.py::test_path_must_be_str` | |

## C. 结构与交叉一致性（7）

| # | §14 item | Status | Evidence type | Exact evidence | Note |
| --- | --- | --- | --- | --- | --- |
| 23 | `wrapper.batch_id` == 公开 `batch` == `calibration_record.batch`，三层逐条相等 | PASS | test | `T:test_private_batch_assembly.py::test_three_layer_batch_attribution_agrees`、`::test_batch_ids_are_batch1_and_batch2`；`T:test_public_manifest.py::test_group_batch_attribution` | |
| 24 | envelope 的 `selection_group` 与内存中唯一组归属逐条相等 | PASS | test | `T:test_private_batch_assembly.py::test_every_selection_group_is_in_the_frozen_enum`、`::test_envelope_carries_the_full_record_to_dict` | |
| 25 | `batch1.json` 只含 `batch1_context_dependent` | PASS | test + RC | `T:test_private_batch_assembly.py::test_batch1_contains_only_the_context_dependent_group`；`RC:§3`（batch1 = 58 = 该组 selected_count） | |
| 26 | `batch2.json` 只含其余六组 | PASS | test + RC | `T:test_private_batch_assembly.py::test_batch2_groups_follow_the_frozen_order`、`::test_the_two_files_do_not_share_any_candidate_id`；`RC:§3`（91 = 34+17+10+10+10+10） | |
| 27 | 两文件 ID 并集 == 七组 ID 并集 == `total_count` == 149 | PASS | RC | `RC:§3`；辅助 `T:test_private_batch_assembly.py::test_candidate_ids_are_unique_within_each_file`、`T:test_public_manifest.py::test_total_count_agrees_with_the_identity_and_the_groups` | **主证据取 RC**：149 是固定输入基线，合成夹具永远给不出这个数 |
| 28 | `sum(batch_files.record_count)` == `sum(selected_count)` == `total_count` | PASS | RC + test | `RC:§3`（58+91=149，七组和 149）；`T:test_bundle_identity.py::test_total_candidate_count_is_the_sum_of_file_counts` | |
| 29 | PR3 接收手工构造的 `CalibrationCoreBuild` 时仍调用 core 不变量断言 | PASS | test + mutation | `T:test_private_batch_assembly.py::test_core_invariants_run_before_anything_is_assembled`、`::test_invariant_violation_stops_assembly`、`::test_requires_a_full_core_build_not_a_record_list`；`T:test_prepare_release.py::test_core_invariants_are_enforced_on_a_hand_built_build`；`T:test_release_diagnostics.py::test_the_overlap_path_really_leaks_when_called_directly` | 最后一条用真实 overlap 走通了这条不变量 |

## D. Schema（7）

| # | §14 item | Status | Evidence type | Exact evidence | Note |
| --- | --- | --- | --- | --- | --- |
| 30 | A3-MC release boundary 对从 `CalibrationCoreBuild` **当前对象图**机械可达的 strict-int positions 执行 exact-int current-state validation；wire ingestion boundary 独立保持 exact-type validation | PASS<br>`#65` 判 `PASS`（误判 / 命题过宽）<br>`2026-08-14` `#67` 改判 `FAIL`<br>`2026-08-15` `#68` B2-A（PR `#72`，merge commit `cb16441`）凭新证据恢复 | test + mutation | `T:test_strict_int_closure.py::test_case_table_equals_mechanical_closure`、`::test_closure_reaches_both_owning_packages`、`::test_the_closure_is_not_empty`、`::test_every_reachable_field_identity_rejects_bool`、`::test_dict_keys_are_walked_too`、`::test_optional_int_allows_none`、`::test_optional_int_allows_real_int`、`::test_optional_int_rejects_bool`、`::test_required_int_rejects_bool`、`::test_int_kind_recognises_both_forms`、`::test_prepare_release_rejects_contaminated_build`、`::test_no_payload_is_assembled_before_the_gate`、`::test_every_production_entry_reaches_the_strict_int_subgate`、`::test_valid_build_still_passes`、`::test_diagnostic_carries_types_not_values`、`::test_no_path_echoes_a_dict_key`；PR `#72` 登记的 8 条互不重复 mutation | **本行是当前状态，不是 `#67` 重审快照。** 改写的是**量词与层次**，不是把标准放低：`#65` 原措辞「全部整数字段拒绝 bool」量词错、层次错，`#67` 的运行时反例 `RuleOutput.occurrence_count = True` 与 `SourceOccurrence.segment_index = True` **ACCEPTED** 证伪的正是那句外推。B2-A 后门禁挂在 `assert_calibration_core_invariants()` 第一条而**不**挂 `__post_init__`——`MappingCandidate` 是 mutable 且 `_dedup()` 在构造后回写 `occurrence_count`，构造瞬间合法证明不了产物装配时仍合法。**本项不声称所有 mutable core 对象永远无法持有 bool**：`MappingCandidate(occurrence_count=True)` 现在仍能作为普通 Python 对象构造出来。闭包口径为 11 个可达结构类型 → 8 个 strict-int 位置，另有 **7 个**位置 `not present at this validation boundary`（**登记不是豁免**）。详见「§B2-A 修复后」与 [`a3_mc_b2a_strict_int_inventory.md`](a3_mc_b2a_strict_int_inventory.md)；`#67` 的改判理由见 §重审 |
| 31 | `CalibrationRecord` 的**正常构造与 `dataclasses.replace()` 路径**要求 `mapping_risk_flags` 为 exact tuple、成员为 exact str，并且序列属于 `#37` §7.2 冻结的四种 canonical forms | PASS<br>`#65` 判 `PASS`（误判 / 命题过宽）<br>`2026-08-14` `#67` 改判 `FAIL`<br>`2026-08-15` `#68` B2-B（PR `#75`，merge commit `1a15cac`）凭新证据恢复 | test + mutation | `T:test_risk_flags_canonical_form.py::test_canonical_forms_are_derived_from_production_append_order`、`::test_canonical_forms_are_exactly_four_tuples`、`::test_every_canonical_form_is_accepted`、`::test_non_canonical_sequences_are_rejected`、`::test_list_container_is_rejected`、`::test_tuple_subclass_is_rejected`、`::test_str_subclass_member_is_rejected`、`::test_unknown_flag_is_still_rejected`、`::test_mr0_and_flags_must_still_agree`、`::test_replace_reruns_the_canonical_gate`、`::test_scan_recovers_source_order_across_nesting_depths`、`::test_diagnostic_does_not_echo_flag_values`、`::test_diagnostic_does_not_leak_the_member_count`、`::test_mr0_mismatch_diagnostic_does_not_echo_flag_values`；`M:N1`–`M:N13`（PR `#75`；`N13` 针对测试侧 AST 扫描器，**不计作 production mutation**） | **本行是当前状态，不是 `#67` 重审快照。** 改的是**路径范围**：`#65` 原措辞「只接受四种规范序列」不带路径限定，读起来像「任何时刻内存里的 flags 一定规范」；`#67` 的运行时反例（重复项与真逆序均 **ACCEPTED**）证伪的正是那句无限定量词。**本项不声称任意内存状态保持规范**——`object.__setattr__` 仍能绕过 frozen 与 `__post_init__`，B2-A 的 release boundary 门禁只走严格整数位、不看 flags。裁决权威是单一精确闭域 `CANONICAL_RISK_FLAG_FORMS`；闭域**不蕴含** exact 类型（`str` 子类与 `tuple` 子类都会等值命中），因此前置两道**恒等**类型闸 `type(flags) is tuple` 与每个 `type(flag) is str`。`2026-08-15` 另有一处引用订正：`#67` 原记录把 §7.2 已冻结的第四种规范形式误标为「逆序」，**判决不受影响**（重复项反例独立成立），`#67` 保持 `CLOSED / COMPLETED`。详见「§B2-B 修复后」；`#67` 的改判理由见 §重审 |
| 32 | `candidate_id_digest_v1()` 只调用 `parse_mapping_candidate_id()`，不接收也不需要 `record_persona_id` | PASS | test + mutation | 前半（只调用 parse）：`T:test_candidate_id_digest.py::test_shape_parser_is_the_production_one`、`::test_every_id_passes_through_the_shape_parser`（spy 证明）；后半（不接收）：`T:test_digest_api_boundary.py::test_the_forbidden_keyword_is_not_accepted`、`::test_the_function_takes_exactly_one_input`、`::test_there_is_no_second_positional_slot`、`::test_no_var_positional_or_var_keyword`、`::test_any_unexpected_keyword_is_rejected`、`::test_the_single_input_is_required`；commit `066471e`（`M:A32-1`…`A32-3`） | A14-32 补齐。`M:A32-1` 正是此前能让全部现有测试保持绿的那个错误 API——加一个**未被使用**的可选 `record_persona_id=None`，3 红。冻结的是**能力**不是命名：`::test_any_unexpected_keyword_is_rejected` 确保改叫 `persona_id` 也绕不开 |
| 33 | `CalibrationRecord` 的正常构造与 `dataclasses.replace()` 路径通过 `__post_init__` 调用 `validate_mapping_candidate_binding()`；`CalibrationCoreBuild` 的 current-state / release 校验在产物装配之前对全部当前记录再次调用**同一个** binding authority | PASS<br>`#65` 判 `PASS`（误判）<br>`2026-08-14` `#67` 改判 `FAIL`<br>`2026-08-15` `#68` B2-C 恢复 | test + mutation | `T:test_candidate_binding_wiring.py::test_both_gates_call_the_same_validator`、`::test_the_core_helper_does_not_reimplement_parsing`、`::test_direct_construction_rejects_mismatched_binding`、`::test_pending_from_candidate_rejects_mismatched_binding`、`::test_replace_reruns_the_binding_gate`、`::test_from_dict_fails_closed_as_wire_decode_error`、`::test_core_invariants_reject_a_tampered_build`、`::test_prepare_release_rejects_a_tampered_build`、`::test_no_payload_is_assembled_before_the_binding_gate`、`::test_the_failure_is_an_assertion_error_not_a_value_error`、`::test_an_exact_type_violation_also_lands_as_assertion_error`、`::test_the_diagnostic_locates_by_ordinal_and_leaks_no_identifier`；反证矩阵 `P0`–`P8` **登记于 PR `#79` 正文**（`P0` 是 zero-mutation 基线，**不是** mutation；`P1`–`P8` 为 8 次生产注入。这里不用 `M:` 前缀：本文件的 `M:` 指 GREEN commit 消息里登记的注入编号，而 `P1`–`P8` 未进入任何 commit 消息） | `#67` 证伪的实测：`validate_mapping_candidate_binding` **生产侧零调用点**，只有定义、延期登记注释与直接调它的单测；被证伪的不是「少调一次函数」，而是 `#37` §7.3 冻结的**两层设计整体未接线**。B2-C 后直接接线点由 `0` 变为 `2`（`schema.py`、`build_calibration_set.py`），core gate 的生产执行入口为 `3`，semantic authority 仍只有 `1` 个函数（身份相等断言钉死）。`P1`/`P2` 双向互不遮蔽，`P8` 精确隔离 `TypeError` 支，零 mutation 基线 `total=0` 故计数无减法。**本项不声称任意构造后内存状态始终合法**——保证的是这类状态在 current-state / release trust boundary 处 fail closed。与第 34 项的区别见 §重审；详见「§B2-C 修复后」 |
| 34 | 「形状合法但属于另一个 persona」的 ID：绑定层拒绝、形状层放行——两条各有测试 | PASS | test | `T:test_candidate_id_contract.py::test_shape_legal_but_wrong_persona_passes_shape_layer`、`::test_shape_legal_but_wrong_persona_fails_binding_layer`、`::test_layers_are_not_the_same_function` | 第三条正面证明分层未退化成同一个函数 |
| 35 | 含换行的 ID 在形状层即被拒 | PASS | test | `T:test_candidate_id_contract.py::test_parse_rejects_embedded_newlines`、`::test_shape_layer_uses_fullmatch_not_search`；`T:test_candidate_id_digest.py::test_newline_collision_is_real_and_is_blocked_by_the_shape_layer` | 最后一条先证明 `["a","b"]`/`["a\nb"]` 碰撞真实存在，再证明它被形状层挡住 |
| 36 | 未排序 `source_occurrences` 被拒 | PASS | test + mutation | `T:test_occurrence_order_gate.py::test_unsorted_occurrences_in_batch1_are_rejected`、`::test_unsorted_occurrences_in_batch2_are_rejected`、`::test_the_gate_rejects_instead_of_silently_sorting`、`::test_core_record_still_accepts_unsorted_occurrences`；`M:E0-A`（静默排序 5 红）、`M:E0-B`（只扫 batch1 1 红） | 2E-0 新增。`test_core_record_still_accepts_unsorted_occurrences` 是「不扩大 core validator 语义」的可证伪形式 |

## E. Writer（9）

| # | §14 item | Status | Evidence type | Exact evidence | Note |
| --- | --- | --- | --- | --- | --- |
| 37 | 使用 `open("xb")`，不使用 `Path.write_bytes()` | PASS | test + mutation | `T:test_writer_lifecycle.py::test_open_uses_exclusive_binary_mode`、`::test_write_bytes_is_not_used`；`M:E2-4`（`wb` 2 红）、`M:E2-5b`（真正改用 `write_bytes` 14 红） | `E2-5` 初版注入无效（只加 helper 未改调用点），重做后才有信号 |
| 38 | 短写检测 | PASS | test + mutation | `T:test_writer_lifecycle.py::test_short_write_is_detected`；`M:E2-9` | |
| 39 | created 登记发生在 `open("xb")` 成功的瞬间 | PASS | test + mutation | `T:test_writer_lifecycle.py::test_write_failure_removes_the_file_created_this_call`、`::test_close_failure_removes_it_too`；`M:E2-7`（挪到 write 后 3 红）、`M:E2-8`（挪到 with 后 4 红） | **两条注入都必须存在才盖全**：只注入 write 失败抓不到「登记挪到 `write()` 成功之后」，close 失败才能 |
| 40 | 预检查发现任一目标存在时，零字节被写出 | PASS | test + mutation + RC | `T:test_writer_lifecycle.py::test_precheck_is_one_pass_before_any_open`、`::test_retry_with_residual_writes_nothing`；`M:E2-1`/`E2-2`/`E2-3`；`RC:§6.2` | 夹具让**第四个**目标预先存在——只让第一个存在时「一次性预检查」与「边写边查」同解 |
| 41 | 失败时清理本次创建的文件，不动既有文件 | PASS | test + mutation | `T:test_writer_lifecycle.py::test_a_file_appearing_after_the_precheck_still_fails`、`::test_a_foreign_file_is_never_removed`、`::test_failure_on_a_later_file_cleans_up_the_earlier_ones`；`M:E2-10`（删整个 plan 4 红）、`M:E2-11` | 竞态夹具让 plan 里出现一个**不是**本次创建的目标，「删本次创建」与「删整个 plan」立刻分叉 |
| 42 | 清理异常与原始异常分别报告 | PASS | test + mutation | `T:test_writer_lifecycle.py::test_the_original_exception_is_reraised_unchanged`、`::test_dual_failure_keeps_both_exceptions`、`::test_a_cleanup_error_does_not_abort_the_remaining_cleanup`、`::test_a_base_exception_is_not_wrapped_even_when_cleanup_fails`；`M:E2-12`/`E2-13`/`E2-14`/`E2-15b` | `is boom` 而非类型断言：重包装成 `RuntimeError(str(boom))` 在类型断言下可能仍通过 |
| 43 | 生产入口拒绝解析后不等于 `data/characterbench/calibration/` 的私有输出目录（含 `..`、子目录与符号链接逃逸） | PASS | test + mutation + CI 实跑 | `T:test_release_policy.py::test_the_exact_private_root_is_accepted`、`::test_a_subdirectory_of_the_private_root_is_rejected`、`::test_a_dot_dot_escape_is_rejected`、`::test_a_path_outside_the_repository_is_rejected`、`::test_the_public_manifests_dir_is_rejected_as_a_private_root`、`::test_a_hijacked_private_canonical_root_is_rejected`、`::test_a_real_symlinked_private_root_is_rejected`（**CI 上实际执行并通过**）；`M:E3-7`/`E3-8`/`E3-10`；CI run `31599941472`（ubuntu-latest） | 本地 Windows 因 `WinError 1314` 跳过真实 OS symlink 用例，该缺口已由 GitHub Actions ubuntu-latest 的 `workflow_dispatch` 实跑关闭，详见文末「跨平台实跑」。resolve 层语义另有 `E3-10` / `E3-11` 注入证明 |
| 44 | 公开产物固定写到 `evaluation/characterbench/calibration/manifests/`，CLI 无法重定向 | PASS | test + mutation + RC | `T:test_release_policy.py::test_canonical_roots_are_the_frozen_relative_paths`、`::test_cli_rejects_a_public_output_dir`、`::test_cli_exposes_no_option_naming_a_public_location`、`::test_a_hijacked_public_root_is_rejected`；`M:E3-11`/`E3-16`；`RC:§6.1` | CLI 拒绝写成**行为测试**（argparse 退出）而非查 help 文本——后者抓不到用 `dest=` 改名的选项 |
| 45 | 私有与公开两套路径判据是两份实现，不共用一个校验函数 | PASS | test + mutation | `T:test_release_policy.py::test_the_public_manifests_dir_is_rejected_as_a_private_root` + `::test_the_exact_private_root_is_accepted`（happy path）；`M:E3-9`（共用一个 7 红） | 共用时公开产物当场无处可写 |

## F. 隐私（9）

| # | §14 item | Status | Evidence type | Exact evidence | Note |
| --- | --- | --- | --- | --- | --- |
| 46 | 每种公开产物各有精确 allowlist | PASS | test + RC | `T:test_privacy_schema_gate.py::test_real_manifest_passes`、`::test_real_preview_passes`、`::test_manifest_gate_rejects_a_preview_and_vice_versa`、`::test_extra_top_level_key_is_rejected`、`::test_top_level_key_order_is_part_of_the_schema`；`RC:§7`（2D-1 对磁盘产物 PASS） | 两套独立 schema，互不接受对方产物 |
| 47 | 五类哨兵在最终字节中零命中 | PASS | test + RC | `T:test_privacy_sentinel_gate.py::test_every_sentinel_class_is_caught_in_a_plain_value`（参数化五类）；`T:test_prepare_release.py::test_public_bytes_contain_no_sentinel`、`::test_private_bytes_keep_the_sentinels`；`M:E1-5`/`E1-6`/`E1-7`；`RC:§7` | 私有侧保留哨兵是**正向**要求：对四份一起跑哨兵门禁会在真实数据上拒掉合法产物（`E1-7` 11 红） |
| 48 | 递归扫描覆盖 key 与 value，使用 `search` 而非 `fullmatch` | PASS | test | `T:test_privacy_structural_gate.py::test_candidate_shape_as_a_dict_key`、`::test_embedded_candidate_requires_search_not_fullmatch`、`::test_candidate_shape_deeply_nested`、`::test_tuple_is_traversed_like_a_list` | |
| 49 | 公开产物中不存在 ID 形状字符串构成的 list | PASS | test + RC | `T:test_privacy_structural_gate.py::test_candidate_shape_inside_a_list`、`::test_digest_must_not_be_a_collection`；`T:test_privacy_schema_gate.py::test_candidate_digest_list_is_rejected`；`RC:§7` | 挡的是「回退到公开 `candidate_ids` 列表」那个已被否决的设计 |
| 50 | `contains_source_text is False`（不是 `not value`） | PASS | test + RC | `T:test_privacy_schema_gate.py::test_contains_source_text_zero_is_rejected`；`T:test_public_manifest.py::test_contains_source_text_is_literally_false`；`RC:§3` | |
| 51 | `private_payload_location` 等于固定值 | PASS | test + RC | `T:test_privacy_schema_gate.py::test_private_payload_location_must_be_the_frozen_constant`；`T:test_public_manifest.py::test_private_payload_location_is_the_frozen_constant`；`RC:§3` | RC 用 staging root 而非在正式目录反复试，因此该声明在 RC 中仍然真实 |
| 52 | stdout / stderr / 异常文本零泄漏 | PASS | test + mutation + RC | `T:test_release_diagnostics.py::test_the_overlap_path_really_leaks_when_called_directly`、`::test_the_overlap_path_is_sanitised_by_the_release_boundary`、`::test_the_duplicate_path_really_leaks_when_called_directly`、`::test_the_duplicate_path_is_sanitised_by_the_boundary`、`::test_the_original_is_suppressed_from_the_traceback`、`::test_the_boundary_prints_nothing`；`M:E4-1`…`E4-12`；`RC:§6.2` | **双运行**：先证明同一条真实 core 调用裸跑确实泄漏，再证明只因跨过 boundary 而不再泄漏。`E4-3`（正则只删 candidate ID）仍 3 红，证明黑名单清洗不成立 |
| 53 | 仓库内 golden 全部为合成数据，无 CharacterBench 内容 | PASS | static gate + mutation | `T:test_synthetic_provenance.py::test_no_test_reads_real_characterbench_data`、`::test_every_sensitive_literal_is_registered`、`::test_every_candidate_id_literal_is_registered`、`::test_every_golden_digest_is_registered`、`::test_no_registered_sensitive_literal_has_disappeared`、`::test_the_scan_actually_found_something`、`::test_the_registry_module_excludes_itself`、`::test_the_calibration_output_dir_literal_stays_legal`；commit `066471e`（`M:A53-1`…`A53-5`） | A14-53 补齐。注册表 + 五道门，双向精确相等（未登记的新值红；登记了却已不存在也红，防注册表只增不减地腐化）。**门禁不声称能证明「没有任何 CharacterBench 字符串碰巧等于某个已登记值」**——那是假强度，且 CI 里没有 `data/`；它建立的是可审计 provenance：新增必须先登记。`M:A53-1`（粘一个未登记角色名）1 红 |
| 54 | 生成命令返回四个 artifact 的完整路径清单，测试枚举两个目录并断言无额外文件 | PASS | test + mutation + RC | `T:test_release_policy.py::test_the_returned_paths_are_exactly_the_files_that_exist`、`::test_four_files_land_in_two_directories`、`::test_no_extra_file_appears_in_either_directory`、`::test_the_returned_list_is_the_writer_result_not_the_plan`；`M:E3-14`；`RC:§6.1` | 返回值必须原样来自 writer：`tuple(w.target for w in plan.writes)` 在 writer 只写三份时仍会报告四条 |

## G. 真实输入验收（4）

| # | §14 item | Status | Evidence type | Exact evidence | Note |
| --- | --- | --- | --- | --- | --- |
| 55 | 58 / 91 / 149 | PASS | RC | `RC:§3`（commit `6432d7a`） | 输入身份先经 `RC:§1` 八项核对；SHA 直接算原始文件字节，并附 roundtrip 反证 |
| 56 | 七组计数 58 / 34 / 17 / 10 / 10 / 10 / 10 | PASS | RC | `RC:§3` | |
| 57 | `selected_unique_persona_count` 29 / 3 / 17 / 10 / 5 / 10 / 8 | PASS | RC | `RC:§3` | |
| 58 | `second_round_used` 仅 `batch2_mr3`、`batch2_mr4` 为 true | PASS | RC | `RC:§3` | |

---

## 计数

**当前汇总（`2026-08-15` `#68` B2-C 合并后）。** 合并 PR `#65` 时本表记录为 `PASS 58`；
第 30 / 31 / 33 项于 `2026-08-14` 改判 `FAIL`（`PASS 55`），见下方「§重审」；
第 30 项于 `2026-08-15` 凭 `#68` B2-A（PR `#72`，merge commit `cb16441`）的新证据恢复
`PASS`（`PASS 56`），见「§B2-A 修复后」；第 31 项于同日凭 `#68` B2-B（PR `#75`，
merge commit `1a15cac`）的新证据恢复 `PASS`（`PASS 57`），见「§B2-B 修复后」；
第 33 项于同日凭 `#68` B2-C（PR `#79`，merge commit `86db9c1`）的新证据恢复 `PASS`，
见「§B2-C 修复后」。

```
A 字节确定性     11    PASS 11    FAIL 0    PARTIAL 0
B 摘要           11    PASS 11    FAIL 0    PARTIAL 0
C 结构交叉        7    PASS  7    FAIL 0    PARTIAL 0
D Schema          7    PASS  7    FAIL 0    PARTIAL 0   ← 30 / 31 / 33 已全部恢复
E Writer          9    PASS  9    FAIL 0    PARTIAL 0
F 隐私            9    PASS  9    FAIL 0    PARTIAL 0
G 真实输入        4    PASS  4    FAIL 0    PARTIAL 0
------------------------------------------------------
合计             58    PASS 58    FAIL 0    PARTIAL 0
                       SKIPPED 0   GAP 0（GAP 单列，不占 checkbox）
```

`PASS + FAIL + PARTIAL + SKIPPED + GAP = 58 + 0 + 0 + 0 + 0 = 58` ✓

**可勾 `[x]` 的数量 = PASS 数 = 58。**

> **`58 / 0` 是本表这 58 条的状态，不是 `#68` 的生命周期状态；两者互不蕴含。**
> B2-D（`require_valid_calibration_record()` 的 release production wiring）**不属于**
> 这 58 条，因此它无论完成与否都不影响本表计数——**不得由「0 FAIL」推断 `#68` 的
> 任何生命周期状态**，两个方向都不行。`#68` 的开闭取决于它自己的验收清单。
>
> B2-D 的实际进展另行记录，不写进本表计数：`2026-08-16` 由 PR `#82`（merge commit
> `da272d1`）完成接线；此前 B2-C 合并当时实测其生产调用点为 `0`。

三项的正确状态演进是 `FAIL → 修复（#68）→ 新证据 → PASS`，**不是把历史误判覆盖掉**。
在对应修复**合并进 `dev-persona`** 并交付新证据之前，任何地方都不得把该项重新写成
`PASS`；`#68` 已拆成四个独立 PR，因此**逐项回填、不等四档齐备**：

```
#68 B2-A（PR #72，已合并 cb16441）   第 30 项 → PASS      当时 56 / 2
#68 B2-B（PR #75，已合并 1a15cac）   第 31 项 → PASS      当时 57 / 1
#68 B2-C（PR #79，已合并 86db9c1）   第 33 项 → PASS      当前 58 / 0
#68 B2-D（PR #82，已合并 da272d1）   不在 30/31/33 之内，不是这三项的阻塞条件，
                                     也不进本表计数；它是 #68 的验收内容
```

**恢复 `PASS` 时必须同时改写命题，不能只翻状态。** 第 30 项原措辞「全部整数字段拒绝
bool」本身就是被 `#67` 证伪的那句过宽命题；只翻状态而保留原措辞，等于宣称它已被证明，
会把刚纠正的 overclaim 原样复活。第 31 项同理：原措辞「只接受四种规范序列」不带路径
限定，读起来像「任何时刻内存里的 flags 一定规范」，而 `#75` 证明的范围是构造与
`replace()` 路径级。

`#43` 是最后关闭的一项：本地 Windows 拿不到 symlink 权限，该缺口由 ubuntu-latest 上的
实跑关闭，而不是由「语义等价所以算过」关闭。达成条件已经满足，见下节。

---

## 重审（`2026-08-14`）—— 第 30 / 31 / 33 项由 `PASS` 改判 `FAIL`

跟踪 Issue `#67`（记录订正，不改生产代码）；三项对应的代码缺陷收在 `#68`。

### 判据

```
普遍命题 = 接线证据（所有 X 都走 F）+ 性质证据（F 具备该性质）
两半缺一不可。缺哪一半，命题就没有被证明。
```

三项的失败分**两支**，性质不同，不混记：第 30 / 31 项是**性质那半被直接证伪**，
第 33 项是**接线那半被直接证伪**。

### 第 30 项 —— 性质证据被证伪

| | |
| --- | --- |
| 命题声称 | **全部**整数字段拒绝 bool（`type(v) is int`） |
| 原证据实际证明 | `bundle entry.record_count`、私有批次 wrapper `record_count`、annotation preview 四个计数——**共三处**拒绝 bool |
| 运行时反例 | `RuleOutput.occurrence_count = True` → ACCEPTED；`SourceOccurrence.segment_index = True` → ACCEPTED |
| 缺口 | 有限样本被外推成「全部整数字段」。记录域与 occurrence 域的其余整数字段从未被覆盖 |

### 第 31 项 —— 性质证据被证伪

| | |
| --- | --- |
| 命题声称 | `mapping_risk_flags` **只**接受四种规范序列 |
| 原证据实际证明 | 某些非法 flags 会被拒绝；且 mapping 侧可产出集合与 calibration 侧副本未漂移 |
| 运行时反例 | 重复项 `("context_dependent", "context_dependent")` → ACCEPTED；真逆序 `("context_dependent", "persona_resolution_pending")` → ACCEPTED（`2026-08-15` 订正，原记录此处有误，见下方订正说明） |
| 缺口 | `CalibrationRecord.__post_init__` 只做两件事：拒绝**未知取值**、强制 `MR0 ⟺ flags 非空`。它**从不检查规范形式**。「某些非法被拒」不蕴含「所有非规范表示被拒」 |

> **`2026-08-15` B2-B 开工复核的事实订正 —— 判决不变，只订正被引用的反例。**
>
> 本节原先写「逆序 `("persona_resolution_pending", "context_dependent")` → ACCEPTED」。
> 那个 tuple 是 `#37` §7.2 冻结的**第四种规范形式**，不是逆序——§7.2 的顺序取自生产实现
> （`mapping_risk_tier()` 先 append `persona_resolution_pending`、后 `context_dependent`），
> 它本身合法，被接受是正确行为。
>
> 真实逆序是 `("context_dependent", "persona_resolution_pending")`，在
> `dev-persona@9971b69` 上实测同样 **ACCEPTED**。
>
> **第 31 项的 `FAIL` 判决因此不变**，且不依赖这一处订正：重复项反例独立成立，
> `#37` §7.2 正文自己也写了「当前实现只检查未知集合，实测接受
> `("context_dependent", "context_dependent")`」。
>
> 这是订正引用事实，**不是翻案，也不是覆盖重审结论**。`#67` 保持 `CLOSED / COMPLETED`，
> 不重开；§7.2 合同不改。原表述保留在本说明里，不静默替换。

### 第 33 项 —— 接线证据缺失

| | |
| --- | --- |
| 命题声称 | `CalibrationRecord` 的校验路径**会调用** `validate_mapping_candidate_binding()` |
| 原证据实际证明 | **该函数自身行为正确**（形状层委托、错 persona 被拒） |
| 反例 | 全仓搜索：生产侧**零调用点**，只有定义、模块注释与直接调用它的单元测试 |
| 缺口 | 被证伪的不是「少调一次函数」，而是 `#37` §7.3 冻结的**两层设计整体未接线**。形状层 `parse_mapping_candidate_id` 在摘要路径上确实被调用；绑定层在生产中不存在调用者——设计里那条箭头是空的 |

> **与第 34 项对照可以看清区别。** 第 34 项的命题是「绑定层拒绝、形状层放行——两条各有
> 测试」，那是一个**关于两个函数行为**的命题，直接单测即充分证据，因此维持 `PASS`。
> 第 33 项把「函数正确」当成了「路径接了」。

### 重审方法（供后续复用）

最初尝试用危险措辞词表（「走」/「调用」/「通过」/「生产路径」…）筛选接线命题，只圈出
4 条，其中 3 条本就带 mutation 证据。**措辞不是可靠判别器。** 真正有效的是按**证据类型**
切分：

```
test                    20   ← 唯一的弱类
test + RC               12
test + mutation         10
RC                       6
test + mutation + RC     5
RC + test                2
static gate + mutation   2
test + mutation + CI     1
```

带 mutation 的条目按构造已删过东西看它转红，带 RC 的有真实产物字节——两者都能覆盖接线
命题。弱点精确落在 20 条纯 `test` 上，其中只有**普遍量化命题**与**接线命题**危险；纯函数
行为命题（如「非法格式 ID 输入转红」）直接单测即强证据。

对照第 2 / 3 项（「输出不含 CR / BOM」）：它们用单条 golden 载荷测序列化函数，形式上像
第 33 项，**实际不是**——第 1 项已以 `test + mutation + RC` 证明四类产物都走同一个
`calibration_artifact_json_bytes_v1`，接线那半有独立证据，两半合起来成立，维持 `PASS`。

### 本次重审的边界

**本次重审没有逐条重新执行其余 17 条纯 `test` 项。** 它们根据命题类型被判定为局部纯函数
性质，当前未发现与 30 / 31 / 33 相同的「有限样本外推为普遍命题」或「callee 单测代替
production wiring」证据错配。

**38 条带 mutation / RC 证据的条目亦未逐条复验**，理由是其证据类别在结构上覆盖接线
——**这是论证，不是实测。**

因此本次结论应读作：**55 / 58 当前可维持；其中一部分属于证据结构审查结论，而非本轮重新
实跑。** 若出现下列任一情形，应扩大重审：

- `#68` 的修复触碰相邻模块；
- reviewer 对其中某条提出质疑；
- 发现第四条同类证据错配。

---

---

## B2-A 修复后（`2026-08-15`）—— 第 30 项恢复 `PASS`，命题同时收紧

`#68` B2-A（PR `#72`，merge commit `cb16441`）已合并进 `dev-persona`。第 30 项据此恢复
`PASS`。**恢复不是回到原命题**——原命题就是被证伪的那一句。

### 命题的改写

```
原命题（#65 登记，#67 证伪）
    全部整数字段拒绝 bool（type(v) is int）

新命题（#72 交付并证明）
    A3-MC release boundary 对从 CalibrationCoreBuild 当前对象图机械可达的
    strict-int positions 执行 exact-int current-state validation；
    wire ingestion boundary 独立保持 exact-type validation
```

改的是**量词与层次**，不是把验收标准悄悄放低：原措辞的量词（「全部整数字段」）与层次
（跨 wire / core 两层）本身就是错的，`MappingCandidate(occurrence_count=True)` 现在**仍能**
作为普通 Python 对象构造出来。本项**不**声称所有 mutable core 对象永远无法持有 bool。
历史必须完整保留，才看得出这次改写的理由。

### 新证据

| | |
| --- | --- |
| 闭包口径 | root = `CalibrationCoreBuild`，两级机械派生 → 11 个可达结构类型 → **8 个** strict-int 位置。派生用 `typing.get_type_hints()` 而非 `field.type` |
| 闭合断言 | `test_case_table_equals_mechanical_closure`：case 集合与活对象图逐字相等。少一个是漏测，多一个是清单没跟上删改，两个方向都红 |
| 逐位置证据 | 8 个字段身份**逐一**在构造之后污染，每次重建干净 build；不抽样——抽样正是第 30 项的病根 |
| 门禁位置 | `assert_calibration_core_invariants()` 第一条。**不**挂 `__post_init__`：`MappingCandidate` 是 mutable 且 `_dedup()` 在构造后回写 `occurrence_count`，构造瞬间合法证明不了产物装配时仍合法 |
| fail-stop | `test_no_payload_is_assembled_before_the_gate`：非法对象图在产生**任何** payload 之前被截断，不是「最终某处会发现」 |
| 反证矩阵 | 八条互不重复的 mutation 全部转红，还原后基线全绿 |
| 未覆盖面 | 另有 **7 个** strict-int 位置 `not present at this validation boundary`——成因分三类（晚于门禁生成 / 早于门禁消费 / 反方向管线），**是登记不是豁免**，也未验证其应属边界的守卫强度 |

口径与逐条依据见 [`a3_mc_b2a_strict_int_inventory.md`](a3_mc_b2a_strict_int_inventory.md)。

### B2-A 合并当时：第 31 / 33 项仍为 `FAIL`

B2-A 不触碰这两项：第 31 项是 `mapping_risk_flags` 规范形式（`#68` B2-B），第 33 项是
`validate_mapping_candidate_binding()` 的生产接线（`#68` B2-C）。**不得**因为第 30 项恢复
就顺势推断另外两项也已改善——三项当初被分成「性质证据被证伪 ×2 / 接线证据缺失 ×1」两支，
正是为了防止这种连带推断。

> 本节记录的是 **B2-A 合并当时**的边界，不回改。后续：第 31 项已于同日由 B2-B（PR `#75`）
> 凭新证据恢复 `PASS`，见下一节；第 33 项已于同日由 B2-C（PR `#79`）凭新证据恢复 `PASS`，
> 见「§B2-C 修复后」。

---

## B2-B 修复后（`2026-08-15`）—— 第 31 项恢复 `PASS`，命题同时收紧

`#68` B2-B（PR `#75`，merge commit `1a15cac`）已合并进 `dev-persona`。第 31 项据此恢复
`PASS`。与第 30 项同理，**恢复不是回到原命题**。

### 命题的改写

```
原命题（#65 登记，#67 证伪）
    mapping_risk_flags 只接受四种规范序列

新命题（#75 交付并证明）
    CalibrationRecord 的构造与 dataclasses.replace() 路径要求 mapping_risk_flags
    为 exact tuple、成员为 exact str，并且序列属于 §7.2 冻结的四种 canonical forms
```

改的是**路径范围**：原措辞不带路径限定，读起来像「任何时刻内存里的 flags 一定规范」。
`object.__setattr__` 仍能绕过 frozen 与 `__post_init__` 装进非规范 flags，B2-A 的 release
boundary 门禁又只走严格整数位、不看 flags。因此本项**不**声称任意内存状态保持规范。

### 新证据

| | |
| --- | --- |
| 缺口实测 | `dev-persona@9971b69` 上真逆序 `("context_dependent", "persona_resolution_pending")`、重复项 ×2、超长元数、`list` 容器**五种全部 ACCEPTED** |
| 裁决权威 | 单一精确闭域 `CANONICAL_RISK_FLAG_FORMS`（四个 exact tuple）。分类器 `_non_canonical_category()` 只在判定非法**之后**调用，不参与裁决——否则会退化成四条各自演化的散规则 |
| 闭域不蕴含 exact 类型 | 实测 `(FlagStr("context_dependent"),)` 与 `FlagTuple(("context_dependent",))` **都**等值命中闭域（`in` 走 `==`，子类等值且同 hash），与 `True == 1` 同类。因此前置两道**恒等**类型闸：`type(flags) is tuple`、每个 `type(flag) is str`，不用 `isinstance` |
| 判别性输入 | 成员类型闸的反例必须**同时**满足三条：`type(x) is not str`、`x == 合法 flag`、`hash(x) == hash(合法 flag)`——前者是待证违规，后两条让它绕过既有 unknown-value gate 与闭域 equality。`str` 子类 sentinel 是最直接的一类构造，**不是唯一**一类（实测一个自定义 `__eq__` / `__hash__` 的非 `str` 类同样成立）。`(True,)` 不满足该条件：它会先被 unknown-value gate 顺带拒掉，删掉真正的成员类型检查后仍绿——那是 collateral green |
| 闭合断言 | AST 扫描 `mapping_risk_tier()` 的 `flags.append()` **源码顺序**，断言闭域等于该顺序的保序子序列全集。顺序取自 `(lineno, col_offset)` 而非 `ast.walk()` 的产出顺序——实测 CPython 3.13.5 的 BFS 在两条 append 深度不同时会给出倒序 |
| 门禁位置 | `CalibrationRecord.__post_init__`。这次可以挂构造瞬间：该类型 frozen、生产侧零构造后回写、`dataclasses.replace()` 会重跑 `__post_init__`（`io/ingestion.py` 的 annotation 回填走的正是这条） |
| 反证矩阵 | 共 **13 次反证注入**：N1–N12 针对被验收的行为 / 实现，N13 专门针对测试侧的 AST 顺序扫描器，**N13 不计作 production mutation**。全部按预期转红，还原后基线全绿。其中扩域型 N7 / N8 分别证明 canonical order 与 duplicate rejection **有区分度**——删除型 mutation 会让两者同时转红，证明不了各自有效 |
| 诊断卫生 | 非法 flags 只报字段名 / 非规范类别 / 实得容器或成员类型名，不回显取值，也不回显成员数 |

`list` 容器的口径要精确：`to_dict()` 走 `list(self.mapping_risk_flags)`，list 与 tuple 产出
**相同**的 JSON，**不造成字节差异**。它违反的是 `CalibrationRecord` 的 canonical in-memory
representation；序列化时的 `list(...)` 归一化恰好**掩盖**了这个非法 core 状态——正因为字节层
发现不了，才必须在 core canonicality gate 处 fail closed。

逐条用例见 `tests/evaluation/characterbench/calibration/test_risk_flags_canonical_form.py`。

### 顺带订正的一处引用事实

`#67` 重审记录（本文件第 31 项条目）曾把 §7.2 已冻结的**第四种规范形式**
`("persona_resolution_pending", "context_dependent")` 标作「逆序」。那是错的，已在 `#75`
的第一个 commit 订正并留痕。**第 31 项当时的 `FAIL` 判决不受影响**：重复项反例独立成立。
`#67` 保持 `CLOSED / COMPLETED` 不重开，§7.2 合同不改。

### B2-B 合并当时：第 33 项仍为 `FAIL`

第 33 项是 `validate_mapping_candidate_binding()` 的生产接线（`#68` B2-C），B2-B 不触碰它。
**不得**因为第 30 / 31 两项相继恢复就推断接线支也已改善——那正是当初把三项分成两支要防的
连带推断。

> 本节记录的是 **B2-B 合并当时**的边界，不回改。后续：第 33 项已于同日由 B2-C（PR `#79`，
> merge commit `86db9c1`）凭新证据恢复 `PASS`，见下一节。当时的「不得连带推断」在当时成立，
> 且它要防的正是**未经接线证据就翻状态**——B2-C 交付的恰恰是接线证据本身，不是连带推断。

## B2-C 修复后（`2026-08-15`）—— 第 33 项恢复 `PASS`，命题同时收紧

`#68` B2-C（PR `#79`，merge commit `86db9c1`）已合并进 `dev-persona`。第 33 项据此恢复
`PASS`，`§14` 汇总变为 **58 PASS / 0 FAIL**。与第 30 / 31 项同理，**恢复不是回到原命题**。

### 命题的改写

```
原命题（#65 登记，#67 证伪）
    CalibrationRecord 校验走 validate_mapping_candidate_binding()

新命题（#79 交付并证明）
    CalibrationRecord 的正常构造与 dataclasses.replace() 路径通过 __post_init__ 调用
    validate_mapping_candidate_binding()；CalibrationCoreBuild 的 current-state /
    release 校验在产物装配之前对全部当前记录再次调用同一个 binding authority。
    删除任一条生产接线，对应的验收组独立转红。
```

原措辞只说「走 validator」，既没说**哪条路径**走，也没说**什么时候**走；`#67` 实测生产侧
零调用点，整句因此落空。新措辞把两个 trust boundary 写死，并且是**边界级**而不是时刻级的。

**否定范围（与命题同等重要）**：本项**不**声称任意构造后内存状态始终合法。绕过正常构造
机制产生的非法状态可以存在；本项保证的是这些状态在进入 `CalibrationCoreBuild` 的
current-state / release trust boundary 时被重新校验并 fail closed。已实测的绕过方式见下方
evidence note——**那是举例，不是穷举**，主命题不依赖「绕过方式只有这几种」。

### 三个数字必须分开记

```
semantic authority                    = 1
    validate_mapping_candidate_binding()

直接 binding production wiring points = 2
    CalibrationRecord.__post_init__
    _assert_record_candidate_bindings()

current-state gate 的生产执行入口     = 3
    build_calibration_core()                  构建后自检
    prepare_release_artifacts()               release 入口
    build_private_batch_payloads_v1()         payload 装配内部复检
```

不要合并成「5 个接线点」或读成「3 个 validator」。后两个执行入口都经过同一道 core gate，
属于加强的防线；authority 始终只有一个函数，由 `T:test_candidate_binding_wiring.py::test_both_gates_call_the_same_validator`
以**对象身份相等**（`is`）钉死，而不是「两边行为看起来一样」。

### 新证据

| | |
| --- | --- |
| 缺口实测 | `dev-persona@77f6056` 上全仓搜索 `validate_mapping_candidate_binding`：**生产侧调用点 = 0**，只有定义、延期登记注释与直接调它的单元测试。`io/candidate_authority.py:40` 与 `io/ingestion.py:46/172` 的提及是明确留给 `#68` 的职责登记，不是接线 |
| 接线后实测 | 直接生产接线点 = 2（`schema.py`、`build_calibration_set.py`），由 `#79` 的第三 commit 一并订正过前态措辞 |
| 单一权威 | `T:test_candidate_binding_wiring.py::test_both_gates_call_the_same_validator` 断 `build_calibration_set.validate_mapping_candidate_binding is schema_module.validate_mapping_candidate_binding`；`::test_the_core_helper_does_not_reimplement_parsing` 用 AST + 源码扫描禁止当前状态门禁自带正则或 ID 切分 |
| C1 四条构造路径 | 直接构造 / `pending_from_candidate` / `dataclasses.replace` / `from_dict`。`from_dict` 的外部预期断 `WireDecodeError` 而**不**断底层文本——core 的 `ValueError` 在 wire 边界被统一包装，断文本等于把 wire 诊断合同焊死在 core 消息上 |
| C2 当前状态 | 反例必须**先合法构造、再篡改**：直接构造非法记录测的是 C1，证明不了 build / release 自己承重。`::test_no_payload_is_assembled_before_the_binding_gate` 用 spy 证明被污染的 build 在门禁之前没有进入任何 payload 装配 |
| 错误类别归一 | validator 抛 `ValueError`（`mapping_candidate_id` 非 exact `str` 时抛 `TypeError`），C2 统一重抛 `AssertionError` 与本层其余 11 处一致。两条捕获分支**各有判别性用例**：`ValueError` 支断 `ValueError`，`TypeError` 支由 `str` 子类 sentinel 驱动——它保持 `==` 与 `hash`，只破坏 `type(x) is str`，因此能且只能在最后那道门上失败（改取值会先被「记录顺序不一致」拒掉，根本走不到绑定门禁） |
| 反证矩阵 | `P0`–`P8` 共 **8 次生产注入**（`P1`–`P8`）**+ 1 次零 mutation 基线**（`P0`，本身不是 mutation），登记于 PR `#79` 正文——未进入 commit 消息，因此逐项表不用 `M:` 前缀引用它们。**零 mutation 基线 `total=0`**，因此全部计数未经任何减法。互不遮蔽两个方向都实测：`P1` 删 C1 → 转红的 4 条全在构造组、C2 那 6 条全绿；`P2` 删 C2 → 转红的 6 条全在 C2 组、构造组 4 条全绿。`P8` 从捕获里去掉 `TypeError` → **只**红 sentinel 那一条 |
| 诊断卫生 | 只报序数 `[index]`，不附 `mapping_candidate_id` / `persona_id` / 记录内容——ID 内嵌明文角色名。chained `__cause__` 同样受约束：只含字段名、类型名与段数，不回显取值 |

> **evidence note（举例，非穷举）**：已实测可绕过正常构造机制的方式包括
> `object.__setattr__`、直接写 `record.__dict__`（`CalibrationRecord` 无 `__slots__`）、
> `copy.deepcopy` 与 pickle（dataclass 走 `__reduce_ex__` 恢复 `__dict__`，不经 `__init__`）。
> 列出它们是为了说明**残留面真实存在**，不是为了声称只有这四种——主命题按 trust boundary
> 表述，正是为了不依赖这类否定全称。

### 一条测试的强度要降级登记

`::test_a_legal_build_still_passes` 是**正向回归 / 幂等确认**，不计入 C2 独立承重的用例数。
理由：`build_calibration_core()` 在 `:266` 已经跑过同一道门禁，fixture 返回时必然已通过，
显式的第二次调用不可能失败。真正承重的是 `P2` 删除 C2 接线后转红的那 6 条负向证据。

### B2-C 合并当时：`#68` 仍为 `OPEN`

B2-C 不触碰 B2-D。`require_valid_calibration_record()` 所需的 release production wiring
尚未建立——B2-C 合并后实测其生产调用点仍为 `0`。B2-D 不属于 §14 的 58 条，因此
**`58 / 0` 不能被读成 `#68` 已完成**。

## B2-D 完成（`2026-08-16`）—— 不属于本表 58 条，只登记不计数

PR `#82`（merge commit `da272d1`）把 `require_valid_calibration_record()` 接进
`prepare_release_artifacts()`，位置在 core 不变量之后、payload 装配之前：

```
assert_calibration_core_invariants(build)        core / current-state
for record in build.all_records:                 逐条完整业务校验   ← B2-D
    require_valid_calibration_record(record)
payloads = build_private_batch_payloads_v1(build)
```

**这一项不进 §14 计数。** 本表 58 条在 B2-D 之前之后都是 `58 PASS / 0 FAIL`，
第 30 / 31 / 33 项的命题一字未改。这里登记它，只是因为本文件此前把「B2-D 未完成」
写成了当前状态的一部分，而那句现在已经过期。

### 与 B2-C 的判据差别

```
B2-C   非法状态不该存在一个正常构造出的 record（身份不自洽）
B2-D   非法状态可以是结构完全合法的 CalibrationRecord，只是业务不合法
```

因此 B2-D 的反例不需要 `object.__setattr__`：`dataclasses.replace()` 就能造出
`decision=pending` 且 `note` 非 null 的记录，它通过构造门禁、通过 core 不变量，
只被完整业务 validator 拒绝。这类记录不能依赖构造或 core 不变量拒绝，必须由
release path 自己的 business-state gate 在 payload 装配前 fail closed。

### 反证矩阵（bash 驱动，`PYTHONDONTWRITEBYTECODE=1`，零 mutation 基线 `total=0`）

```
D0  零 mutation 基线                                   total=0   本档 0   其他 0
D1  删除 release 业务校验接线                           total=3   本档 3   其他 0
D2  只校验第一条记录                                    total=3   本档 3   其他 0
D3  业务校验挪到 payload 之后                            total=1   本档 1   其他 0
D4  改调 validate_calibration_record 并忽略 problems     total=3   本档 3   其他 0
```

`D1` / `D2` / `D4` 红集相同，`D3` 只红 fail-stop 那条——ordering 证据有独立区分度。
另有测试侧反事实 `D2′`（按 B2-B `N13` 先例，不计作 production mutation）：`D2` 加上
「夹具改成污染第一条」后，主拒绝用例与 fail-stop 用例**双双转绿**，证明「污染最后一条」
是承重设计而不是风格。

### 同轮的 validator 诊断修复

B2-D 的接线让 `validate_calibration_record()` 兜底分支里一处既有的 value-echo 诊断
第一次成为 release 可达行为。该性质缺口由前置 PR `#83`（merge commit `9629203`）单独
修掉——诊断改为只报类型名，不回显值——B2-D 的 PR 因此保持「只做接线、`validation.py`
不在其 diff 中」的边界。

### 冻结产物字节

```
PR3 冻结产物字节    99 passed    unchanged
键序 golden        135 passed   unchanged
```

这两档钉的是写死的 `GOLDEN_SHA256` / `GOLDEN_BYTES` / `GOLDEN_LENGTH` 常量，且实测
这五份档案在整个 `#68` 期间**一字未改**（`git diff` 为空），所以「全绿」在这里等价于
「字节未变」，而不只是「测试通过」。

## Non-blocking gaps discovered during PR3 acceptance

以下缺口在验收过程中发现。**四个已在 A14-7 / A14-8 / A14-32 / A14-53 尾档关闭**，
标 RESOLVED 而不是删除——审计链要能看出「发现过、怎么关的」。`ENV-SYMLINK-1314` 已由
ubuntu-latest 实跑关闭；唯一仍开放的 `GAP-A1-VERSION-AUTHORITY` 已由 `#66` 承接，不阻塞 PR3。

### `GAP-A1-VERSION-AUTHORITY` —— **已由 `#66` 承接**

- **内容**：`mapping_pipeline_version = 4.17`、`layer1_rule_version = 4.1`、
  `mapping_risk_schema_version = a3_mc_v0.1` 三个字段在代码里没有权威常量，
  当前 authority 是 `layer1_v4_17/manifest.json`。
- **本次验证**：raw input SHA、250 records、241/9、1882 candidates、MR0–MR5 分布
  与该 frozen audit manifest 全部一致（`RC:§1`）。
- **未覆盖风险**：生产流水线语义变化而未同步发布新 A1 audit 时，calibration 侧没有
  独立 freshness gate 能发现这三个版本字段陈旧。
- **措辞约束**：只能写「本次 RC 使用 frozen A1 audit manifest 中的 4.17」，
  **不得**写成「已验证代码版本就是 4.17」。
- **PR3 disposition**：non-blocking。Owner/scope：upstream A1 版本 / audit 治理。
  Follow-up required：yes。No PR3 implementation change。
- **Follow-up**：`#66`。发现与风险说明原样保留——本条从「无主 gap」升级为
  「已由 Issue 承接」，不是被删除或降级。

### `GAP-NEWLINE-GATE-SCOPE`（§14 #7）—— **RESOLVED，commit `2366586`**

- **内容**：静态 newline 门禁 `test_artifact_io_gate.py` 的 `_GUARDED_MODULES` 是
  **显式枚举**的三个 `#35` 模块，不含 `calibration/io/writer.py`。
- **现状**：PR3 唯一写出路径的二进制模式由行为测试 + 注入 `E2-6` 证明；但没有静态门禁
  能拦住「将来别处新增受哈希产物的文本模式写」。
- **处置结果**：A14-7 另设了一份**自动发现**式门禁（`calibration/io/*.py`），而不是往
  `#35` 的手工枚举里再加一个名字——后者会留下同一类缺口。`M:A7-4` 证明新增模块无需
  改任何名单即被覆盖。`#35` 那份门禁的范围未动。

### `GAP-KEYORDER-UNCONSUMED`（§14 #8）—— **RESOLVED，commit `9327b42`**

- **内容**：16 个冻结键序常量中 4 个没有生产输出消费者——
  `CORRECTED_CONSTRAINT_KEYS`（键序另有独立字面量断言但不走该常量，两份真相源）、
  `OWNER_ANNOTATION_KEYS` / `EVIDENCE_ANNOTATION_KEYS`（PR3 产物里恒为 `null`，
  键序不物化）、`SOURCE_DECISION_ARTIFACT_KEYS`（PR4 形状）。
- **处置结果**：A14-8 用 synthetic miniature 让 17/17 全部独立物化并可证伪，产物合同
  未动、未新增生产消费者。`CORRECTED_CONSTRAINT_KEYS` 的两份真相源仍然存在
  （`test_schema.py` 那条独立字面量断言未合并），但两边现在都有重排证伪，
  合并属于整洁性改进而非验收缺口。

### `GAP-DIGEST-SIGNATURE`（§14 #32）—— **RESOLVED，commit `066471e`**

- **内容**：「`candidate_id_digest_v1()` 不接收 `record_persona_id`」没有任何断言。
  「只调用 `parse_mapping_candidate_id()`」有 spy 证明，签名那一半只有代码阅读。
- **处置结果**：A14-32 冻结的是**能力**不是命名——单必需输入、无第二位置参数、
  无任何关键字入口、无 `*args`/`**kwargs`。`M:A32-1` 证明此前那个「加一个未被使用的
  可选 `record_persona_id`」的错误 API 现在会红。

### `GAP-SYNTHETIC-GOLDEN-GATE`（§14 #53）—— **RESOLVED，commit `066471e`**

- **内容**：「仓库内 golden 全部为合成数据」这个性质成立，但没有任何门禁扫描受跟踪
  文件来证明它——判定依据只有代码阅读。同类门禁只覆盖 persona_schema。
- **处置结果**：A14-53 建立 provenance registry + 五道门（敏感 kwarg 字面量、
  candidate ID 形状串、64 位 golden 三类必须已登记，双向精确相等；不得出现真实数据
  位置标记）。**门禁明写它不能做到什么**：不声称能证明「没有任何 CharacterBench
  字符串碰巧等于某个已登记值」，CI 里也没有 `data/` 可供 diff；它建立的是可审计
  provenance——新增必须先登记，登记即一次显式人工确认。

### `ENV-SYMLINK-1314`（§14 #43）—— **RESOLVED，CI run `31599941472`**

- **内容**：本机 `Path.symlink_to` 抛 `OSError [WinError 1314] 客户端没有所需的特权`，
  真实 OS symlink 用例 SKIPPED。
- **等价覆盖**：`resolve` 层劫持模拟，且经 `E3-10` / `E3-11` 注入证明有牙齿。
- **记法**：`real symlink OS case: SKIPPED — WinError 1314` +
  `resolve-level escape semantics: tested and mutation-proven`。
  **不得记为「完全通过」。**
- **处置结果**：

  ```
  Local Windows:
    real OS symlink case skipped — WinError 1314

  GitHub Actions / ubuntu-latest (run 31599941472):
    real symlink test executed and passed

  resolve-level escape semantics:
    mutation-proven (E3-10 / E3-11)
  ```

  关闭点是**实跑**，不是「语义等价所以算过」。

---

## 引用的 commit

```
b162194  RED-1 17 组冻结键序           f3a35bf/9185b49  ID 两层校验
8d370a2/702204a  candidate_id_digest    f28385d/10e572a  产物字节 §1.5
fedc9f0/15aec6e  entries 校验 §1.4      e35e050/477bc24  摘要载荷 §1.4
66713ca  fixture 流经路径迁移            4eff2ad/e40f0bf  2A 私有装配 §2
ddb3915/075a196  2B-1 bundle 骨架       cc086b9/d1bac37  2B-2 行为红
9cef30f/aff8419  2C-1 公开 manifest     1b0fcc5/19b27c6  2C-2 preview.0
9fb5514/cff9480  2B-FIX 五字段          eff089f/61542c0  2C-3 共享 identity
bbaa52d/5b29cd8  2D-1 schema 门禁       ac82ca7/82580c9  2D-2 哨兵门禁
479df6a/ec3e102  2D-3 结构扫描          0716975/a9edd11  2D-4 独立投影
bf9e913/44a99c8  2E-0 occurrence 顺序   75c2d18/c862acf  2E-1 纯内存 preparation
2ca0ee5/e59aa14  2E-2 独占 writer       e14f2f8  §9.2 一致性补正
267cff1/7cc4594  2E-3 双 root + CLI     3a44571/adeef0c  2E-4 诊断边界
6432d7a  真实 149 RC 实跑证据           fd4113f  §14 首轮回填（PASS 53 / PARTIAL 5）
56f278e/2366586  A14-7 二进制写出门禁    9327b42  A14-8 17 组键序 golden
066471e  A14-32 digest API 边界 + A14-53 golden provenance 门禁
```

---

## 最终验收实跑（无 mutation）

```
全量 pytest                  1909 passed, 1 skipped
tests/evaluation/characterbench  1852 passed, 1 skipped
  其中 calibration               1007 passed, 1 skipped
compileall                   exit=0
```

唯一 skip 即 `#43` 的真实 OS symlink 用例（`WinError 1314`），条数与原因见上表与
`ENV-SYMLINK-1314`。

机器核对（脚本实测）：

```
§14 表格行数            58        编号 1..58 齐全
状态计数                PASS 57 / PARTIAL 1 / SKIPPED 0 / GAP 0
PASS + PARTIAL + SKIPPED + GAP == 58
可勾 [x] 数 == PASS 数 == 57
引用 test node          167 去重   全部存在于 pytest --collect-only
引用 commit SHA         49         全部 git cat-file 可解析
```

> **本块是带时间语义的历史快照，`2026-08-14` 重审时刻意未改，也不得"顺手订正"。**
> 这里的 `PASS 57 / PARTIAL 1` 在测量当时是正确的——那 1 条 `PARTIAL` 即第 43 项，
> 后由 ubuntu-latest 上的 `workflow_dispatch` 实跑关闭（见下节），本表随之到达
> `PASS 58`。它与上方「计数」块记录的**不是同一时刻**的状态：
>
> ```
> 首轮回填        PASS 53 / PARTIAL 5      commit fd4113f
> 本块（机器核对） PASS 57 / PARTIAL 1      #43 关闭前
> #65 合并时      PASS 58 / FAIL 0
> 当前            PASS 55 / FAIL 3         2026-08-14 重审后
> ```
>
> 把这四个数字统一成同一个，会把演进过程抹平成一句无法复查的断言。

## 跨平台实跑（`workflow_dispatch`，关闭 `#43`）

```
run          31599941472        workflow_dispatch on feat/issue-24-pr3-serialization
runner       ubuntu-latest      Python 3.13
步骤         compileall + pytest 全绿
结果         1903 passed, 7 skipped
```

**skip 逐条核对，不只看绿灯**：7 条全部归属 `tests/evaluation/characterbench/preprocessing/`
的本地资产用例（`test_a1_artifact_bytes` ×2、`test_manifest_bindings` ×1、
`test_pipeline_regression` ×1、`test_private_asset_registry` ×3），即「CI 零 `data/`」
那一档——CharacterBench 无明确再分发许可，原始数据与私有词表都不进仓库。
**calibration 全档在 CI 上零 skip。**

`#43` 的真实 symlink 用例**实际执行并通过**，三条独立证据：

```
1  该用例的 skip 原因串在 -ra 全量输出里命中 0 次
   （-ra 会打印每一条 skip 及原因，若跳过必然出现）
2  calibration 目录在 CI 的 skip 清单里零命中
3  计数对账：本地 1909 passed − 7（data 资产转 skip）+ 1（symlink 转 pass）= 1903
   与 CI 实测精确一致；两侧用例总数同为 1910
```

**这次 `workflow_dispatch` 不替代正式 PR 的 CI。** 按 AGENTS.md §5，业务链 PR 仍须由
其自身触发的 CI 全绿 + 非作者正式 APPROVED 之后才可合并，且作者不自行合并。本次运行
的唯一定位是取得 `#43` 的 Linux 环境证据。

---

RC-A / RC-B 在删除前做过一次**只读**复核（未重新 generation）：两个 root 各自
private 2 文件 / public 2 文件 / 递归总数 4；四文件 RC-A == RC-B 逐字节；两条 SHA
闭环与 preview 绑定仍成立；58 / 91 / 149 不变。随后由操作者显式删除，见
[`a3_mc_pr3_release_candidate_evidence.md`](a3_mc_pr3_release_candidate_evidence.md) §8。
