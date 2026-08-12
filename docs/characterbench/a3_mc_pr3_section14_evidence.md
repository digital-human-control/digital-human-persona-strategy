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
| 7 | 门禁禁止受哈希产物使用未指定 `newline` 的文本模式写入 | **PARTIAL** | test + mutation（缺 static gate） | 行为侧：`T:test_writer_lifecycle.py::test_open_uses_exclusive_binary_mode`、`::test_bytes_are_written_in_binary_mode`、`::test_write_bytes_is_not_used`；`M:E2-6` | 已有的静态 newline 门禁 `tests/evaluation/characterbench/test_artifact_io_gate.py` 用**显式枚举**的 `_GUARDED_MODULES`，只含 `#35` 范围的三个模块，**不含** `calibration/io/writer.py`。PR3 侧只有行为证明（对唯一写出路径成立），没有能拦住「将来别处新增文本模式写」的静态门禁。见 §D `GAP-NEWLINE-GATE-SCOPE` |
| 8 | 6.2 的 **17 组**键序常量每一组都有字面量断言；改任一层键序 golden 转红（红绿双证） | **PARTIAL** | test | 字面量断言：`T:test_frozen_key_orders.py::test_all_seventeen_groups_are_frozen`（16 常量 + 1 动态 = 17）、`::test_frozen_constant_matches_its_documented_count`（参数化 16 组）、`::test_key_order_assertion_is_order_sensitive`；红绿双证：`::test_mutated_record_key_order_is_rejected`、`T:test_private_batch_assembly.py::test_wrapper_key_order_is_frozen`/`::test_envelope_key_order_is_frozen`、`T:test_public_manifest.py::test_top_level_key_order_is_frozen`/`::test_batch_file_entry_key_order_is_frozen`/`::test_each_group_has_the_nine_frozen_fields_in_order`、`T:test_annotation_preview0.py::test_top_level_key_order_is_frozen`/`::test_source_decision_counts_key_order_is_frozen`、`T:test_schema.py::test_record_to_dict_is_exactly_the_frozen_template` | 17/17 有字面量断言。**「改任一层键序转红」只对 12/16 个常量成立**——它们被生产输出比对消费。四个常量没有生产消费者：`CORRECTED_CONSTRAINT_KEYS`（键序另有独立字面量断言 `T:test_schema.py::test_corrected_constraint_has_stable_field_order`，但**不走该常量**，形成两份真相源）、`OWNER_ANNOTATION_KEYS` 与 `EVIDENCE_ANNOTATION_KEYS`（PR3 产物里恒为 `null`，键序不物化）、`SOURCE_DECISION_ARTIFACT_KEYS`（PR4 形状，preview.0 中为 `null`）。见 §D `GAP-KEYORDER-UNCONSUMED` |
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
| 30 | 全部整数字段拒绝 bool（`type(v) is int`） | PASS | test | `T:test_batch_bundle_entries.py::test_bool_record_count_is_rejected`；`T:test_private_batch_assembly.py::test_record_count_is_a_real_int_not_bool`；`T:test_annotation_preview0.py::test_counts_are_real_ints_not_bools`；`T:test_privacy_schema_gate.py`（`_require_exact_keys` 路径） | |
| 31 | `mapping_risk_flags` 只接受四种规范序列 | PASS | test | `T:test_schema.py::test_valid_risk_flags_matches_what_mapping_risk_tier_can_emit`、`::test_direct_construction_enforces_post_init_guards` | 前者反向核对「mapping 侧能产出的」与「calibration 侧的副本」未漂移 |
| 32 | `candidate_id_digest_v1()` 只调用 `parse_mapping_candidate_id()`，不接收也不需要 `record_persona_id` | **PARTIAL** | test（前半）；无证据（后半） | 前半：`T:test_candidate_id_digest.py::test_shape_parser_is_the_production_one`、`::test_every_id_passes_through_the_shape_parser`（spy 证明） | 「只调用 parse」有 spy 证明。**「不接收 `record_persona_id`」没有任何断言**——当前签名确实只收 `candidate_ids`，但这是代码阅读结论，不是门禁。见 §D `GAP-DIGEST-SIGNATURE` |
| 33 | `CalibrationRecord` 校验走 `validate_mapping_candidate_binding()` | PASS | test | `T:test_candidate_id_contract.py::test_binding_goes_through_the_shape_layer`、`::test_binding_delegates_shape_rejection`；`T:test_build_calibration_set.py::test_every_synthetic_candidate_satisfies_the_id_contract` | |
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
| 43 | 生产入口拒绝解析后不等于 `data/characterbench/calibration/` 的私有输出目录（含 `..`、子目录与符号链接逃逸） | **PARTIAL** | test + mutation（真实 symlink SKIPPED） | `T:test_release_policy.py::test_the_exact_private_root_is_accepted`、`::test_a_subdirectory_of_the_private_root_is_rejected`、`::test_a_dot_dot_escape_is_rejected`、`::test_a_path_outside_the_repository_is_rejected`、`::test_the_public_manifests_dir_is_rejected_as_a_private_root`、`::test_a_hijacked_private_canonical_root_is_rejected`；`M:E3-7`/`E3-8`/`E3-10` | 精确相等、子目录、`..`、仓库外、`manifests/` 全部 PASS 并经注入证明。**符号链接逃逸的语义**由 `resolve` 层劫持模拟覆盖并经 `E3-10` 证明有牙齿；**真实 OS symlink 用例 SKIPPED**（`::test_a_real_symlinked_private_root_is_rejected`，`OSError [WinError 1314]`）。合同要求的是语义而非「必须真实调用 Windows symlink API」，但证据表按原样保留 skip，**不得记为「真实 symlink PASS」** |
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
| 53 | 仓库内 golden 全部为合成数据，无 CharacterBench 内容 | **PARTIAL** | 代码阅读（无门禁） | PR3 各 golden 均为手写合成值（`T:test_artifact_bytes.py`、`T:test_batch_bundle_payload.py`、`T:test_candidate_id_digest.py` 的 golden）；`T:test_build_calibration_set.py::test_every_synthetic_candidate_satisfies_the_id_contract` | 性质成立，但**没有任何门禁扫描受跟踪文件以证明它**。`tests/persona_schema/test_persona_yaml_bytes.py::test_public_fixture_is_fully_synthetic` 是同类门禁，但只覆盖 persona_schema，未覆盖 calibration。按证据优先级，代码阅读不足以关闭。见 §D `GAP-SYNTHETIC-GOLDEN-GATE` |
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

```
A 字节确定性     11    PASS  9    PARTIAL 2   （#7 #8）
B 摘要           11    PASS 11    PARTIAL 0
C 结构交叉        7    PASS  7    PARTIAL 0
D Schema          7    PASS  6    PARTIAL 1   （#32）
E Writer          9    PASS  8    PARTIAL 1   （#43）
F 隐私            9    PASS  8    PARTIAL 1   （#53）
G 真实输入        4    PASS  4    PARTIAL 0
------------------------------------------------
合计             58    PASS 53    PARTIAL 5
                       SKIPPED 0   GAP 0（GAP 单列，不占 checkbox）
```

`PASS + PARTIAL + SKIPPED + GAP = 53 + 5 + 0 + 0 = 58` ✓

**可勾 `[x]` 的数量 = PASS 数 = 53。** 5 项 `PARTIAL` **不勾**。

---

## Non-blocking gaps discovered during PR3 acceptance

以下缺口在验收过程中发现，**均不阻塞 PR3**，但不塞进某个 checkbox 的 note 里消失。
编号与后续 issue 范围待 58 项全部回填后再定。

### `GAP-A1-VERSION-AUTHORITY`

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

### `GAP-NEWLINE-GATE-SCOPE`（§14 #7）

- **内容**：静态 newline 门禁 `test_artifact_io_gate.py` 的 `_GUARDED_MODULES` 是
  **显式枚举**的三个 `#35` 模块，不含 `calibration/io/writer.py`。
- **现状**：PR3 唯一写出路径的二进制模式由行为测试 + 注入 `E2-6` 证明；但没有静态门禁
  能拦住「将来别处新增受哈希产物的文本模式写」。
- **PR3 disposition**：non-blocking。Follow-up：把 PR3 的写出模块纳入该门禁枚举，
  或为 calibration 侧另设一份同形状门禁。

### `GAP-KEYORDER-UNCONSUMED`（§14 #8）

- **内容**：16 个冻结键序常量中 4 个没有生产输出消费者——
  `CORRECTED_CONSTRAINT_KEYS`（键序另有独立字面量断言但不走该常量，两份真相源）、
  `OWNER_ANNOTATION_KEYS` / `EVIDENCE_ANNOTATION_KEYS`（PR3 产物里恒为 `null`，
  键序不物化）、`SOURCE_DECISION_ARTIFACT_KEYS`（PR4 形状）。
- **PR3 disposition**：non-blocking。后两类在 PR4 摄入 decision 后自然获得消费者；
  `CORRECTED_CONSTRAINT_KEYS` 的两份真相源应合并成一份。

### `GAP-DIGEST-SIGNATURE`（§14 #32）

- **内容**：「`candidate_id_digest_v1()` 不接收 `record_persona_id`」没有任何断言。
  「只调用 `parse_mapping_candidate_id()`」有 spy 证明，签名那一半只有代码阅读。
- **PR3 disposition**：non-blocking。一条签名断言即可关闭，本轮按规矩不新增测试。

### `ENV-SYMLINK-1314`（§14 #43）

- **内容**：本机 `Path.symlink_to` 抛 `OSError [WinError 1314] 客户端没有所需的特权`，
  真实 OS symlink 用例 SKIPPED。
- **等价覆盖**：`resolve` 层劫持模拟，且经 `E3-10` / `E3-11` 注入证明有牙齿。
- **记法**：`real symlink OS case: SKIPPED — WinError 1314` +
  `resolve-level escape semantics: tested and mutation-proven`。
  **不得记为「完全通过」。**
- **PR3 disposition**：non-blocking，除非 §14 明文要求必须在当前 CI OS 上实际创建 symlink
  （现文本要求的是语义）。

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
6432d7a  真实 149 RC 实跑证据
```
