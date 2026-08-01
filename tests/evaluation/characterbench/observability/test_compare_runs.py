"""`compare-runs` 单阶段比较器（#42 一阶段）。

## 它解决的具体问题

一份诊断稿记录 human_test 候选数 1322，复测得 1393。查明原因（原数字来自
**不同代码版本**生成的产物）靠的是人工翻十几个文件。这个工具把那件事压缩
成一条命令。

## 一阶段不理解业务含义

只做确定性的结构化比较：验证 → 排除非身份字段 → 分层报告。
业务判断（哪个阶段该有哪些指标）留给 `stage_summary.schema_id`。

## 退出码是合同

    0 = 排除 non-identity 字段后完全相同
    1 = 存在有效差异
    2 = 输入或 schema 非法

「存在差异」不是工具失败，所以不能和解析错误共用退出码——否则 CI 里
`compare-runs || echo fail` 会把正常的差异报告当成崩溃。
"""
from __future__ import annotations

import json
from pathlib import Path

from evaluation.characterbench.observability.compare_runs import (
    EXIT_DIFFERENT,
    EXIT_INVALID,
    EXIT_SAME,
    compare,
    main,
)
from evaluation.characterbench.observability.run_manifest import RUN_MANIFEST_VERSION


def _manifest(**over) -> dict:
    """合成 manifest。占位符显然虚构，不仿真真实 ID 形状。"""
    m = {
        "run_manifest_version": RUN_MANIFEST_VERSION,
        "run_id": "synthetic-run-a",
        "stage": "a3_layer1",
        "status": "success",
        "code": {"git_commit": "1" * 16, "dirty": False},
        "contracts": {"mapping_pipeline_version": "4.16"},
        "inputs": [{"artifact_type": "synthetic_input", "sha256": "a" * 64, "record_count": 250}],
        "outputs": [{"artifact_type": "synthetic_output", "sha256": "b" * 64, "record_count": 1899}],
        "stage_summary": {
            "schema_id": "a3_layer1_run_summary",
            "schema_version": "v1",
            "payload": {"eligible": 250, "candidates": 1899, "auto_mapped": 34},
        },
        "parent_run_ids": [],
        "warnings": [],
        "errors": [],
    }
    m.update(over)
    return m


def _write(tmp_path, name, obj):
    p = tmp_path / name
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


# --------------------------------------------------------------------- 相同


def test_identical_manifests_compare_equal():
    r = compare(_manifest(), _manifest())
    assert r.exit_code == EXIT_SAME
    assert not r.differences


def test_only_non_identity_fields_differ_is_still_equal():
    """仅时间/机器信息不同 -> 视为同一次业务运行。

    这条是 non_identity_fields 存在的全部理由：不排除它们的话，任何两次
    运行都必然不同，比较器第一次使用就会被时间戳刷屏而失去价值。
    """
    a = _manifest(run_id="synthetic-run-a", started_at="2026-01-01T00:00:00Z", duration_ms=1000)
    b = _manifest(run_id="synthetic-run-b", started_at="2026-07-31T09:00:00Z", duration_ms=9999)
    r = compare(a, b)
    assert r.exit_code == EXIT_SAME, f"应视为相同，实际差异：{r.differences}"


def test_non_identity_exclusion_is_path_scoped_not_name_scoped():
    """排除按路径而非字段名。

    `$.run_id` 被排除，但如果实现按字段名匹配，`stage_summary.payload.run_id`
    这类同名字段会被一起吃掉——那是静默丢失真实差异。

    取值用整数而不是字符串：收紧后的 payload 只承载聚合量（评审阻断 1），
    字符串会先被 validator 拒掉，测不到本条要测的东西。同名冲突这件事与
    值的类型无关。
    """
    a, b = _manifest(), _manifest()
    a["stage_summary"]["payload"]["run_id"] = 1
    b["stage_summary"]["payload"]["run_id"] = 2
    r = compare(a, b)
    assert r.exit_code == EXIT_DIFFERENT
    assert any("stage_summary" in d.path for d in r.differences)


def test_parent_run_ids_exclusion_is_also_path_scoped():
    """同理，`$.parent_run_ids` 被排除不等于 payload 里的同名键也被排除。"""
    a, b = _manifest(), _manifest()
    a["stage_summary"]["payload"]["parent_run_ids"] = 1
    b["stage_summary"]["payload"]["parent_run_ids"] = 2
    r = compare(a, b)
    assert r.exit_code == EXIT_DIFFERENT
    assert any("stage_summary" in d.path for d in r.differences)


# --------------------------------------------------------------------- 差异


def test_git_commit_difference_reported_under_identity():
    r = compare(_manifest(), _manifest(code={"git_commit": "2" * 16, "dirty": False}))
    assert r.exit_code == EXIT_DIFFERENT
    assert any(d.layer == "IDENTITY" and d.path == "$.code.git_commit" for d in r.differences)


def test_input_sha_difference_reported_under_inputs():
    b = _manifest()
    b["inputs"][0]["sha256"] = "c" * 64
    r = compare(_manifest(), b)
    assert r.exit_code == EXIT_DIFFERENT
    assert any(d.layer == "INPUTS" for d in r.differences)


def test_contract_version_difference_reported_under_contracts():
    r = compare(_manifest(), _manifest(contracts={"mapping_pipeline_version": "4.17"}))
    assert r.exit_code == EXIT_DIFFERENT
    assert any(d.layer == "CONTRACTS" for d in r.differences)


def test_stage_summary_difference_reported_separately():
    b = _manifest()
    b["stage_summary"]["payload"]["candidates"] = 1882
    r = compare(_manifest(), b)
    assert r.exit_code == EXIT_DIFFERENT
    assert any(d.layer == "STAGE SUMMARY" and d.path.endswith("candidates")
               for d in r.differences)


def test_unchanged_metrics_are_reported_too():
    """不变的关键指标也要列出来。

    排障时「哪些没变」和「哪些变了」同样重要：#35 那次正是靠「1899/34/1865
    一个都没变」证明了纯字节修复的业务中性。
    """
    b = _manifest()
    b["stage_summary"]["payload"]["candidates"] = 1882
    r = compare(_manifest(), b)
    assert "auto_mapped" in r.unchanged


# ------------------------------------------------------------- 两个命名状态


def test_same_contract_different_output_is_flagged():
    """相同输入 SHA + 相同 commit + 相同合同版本，输出却不同。

    这说明确定性合同可能已被破坏，是最值得单独命名的一种差异。
    """
    b = _manifest()
    b["outputs"][0]["sha256"] = "d" * 64
    r = compare(_manifest(), b)
    assert r.exit_code == EXIT_DIFFERENT
    assert "same_contract_different_output" in r.flags


def test_contract_changed_output_unchanged_is_flagged():
    """合同版本变了但输出字节没变——不一定是错误（#35 就是这样），
    但必须显式展示，不能让它混在一堆差异里。"""
    r = compare(_manifest(), _manifest(contracts={"mapping_pipeline_version": "4.17"}))
    assert "contract_changed_output_unchanged" in r.flags


def test_same_contract_flag_requires_contract_to_actually_be_same():
    """合同版本变了 + 输出也变了 -> **不得**报 same_contract_different_output。

    这条是变异测试补出来的：把判据放宽成 `if outputs_changed:` 时，原有测试
    全绿。而那样一来，每一次正常的合同升级（输出本就该变）都会被报成
    "确定性合同可能被破坏"，告警立刻失去意义。
    """
    b = _manifest(contracts={"mapping_pipeline_version": "4.17"})
    b["outputs"][0]["sha256"] = "d" * 64
    r = compare(_manifest(), b)
    assert r.exit_code == EXIT_DIFFERENT
    assert "same_contract_different_output" not in r.flags


def test_same_contract_flag_requires_input_to_actually_be_same():
    """输入 SHA 变了 + 输出变了 -> 同理不得报警：输入变了输出当然会变。"""
    b = _manifest()
    b["inputs"][0]["sha256"] = "c" * 64
    b["outputs"][0]["sha256"] = "d" * 64
    r = compare(_manifest(), b)
    assert "same_contract_different_output" not in r.flags


def test_same_contract_flag_requires_commit_to_actually_be_same():
    """代码变了 + 输出变了 -> 同理不得报警。"""
    b = _manifest(code={"git_commit": "2" * 16, "dirty": False})
    b["outputs"][0]["sha256"] = "d" * 64
    r = compare(_manifest(), b)
    assert "same_contract_different_output" not in r.flags


def test_flags_are_mutually_exclusive_here():
    """两个状态不应同时出现在同一次比较里——它们的前提互斥。"""
    b = _manifest()
    b["outputs"][0]["sha256"] = "d" * 64
    r = compare(_manifest(), b)
    assert "contract_changed_output_unchanged" not in r.flags


# --------------------------------------------------------------------- dirty


def test_dirty_run_is_compared_but_warned():
    """dirty run 仍可比较——排查本地实验时它有价值——但不得作为 release evidence。"""
    r = compare(_manifest(), _manifest(code={"git_commit": "1" * 16, "dirty": True}))
    assert "not_release_eligible" in r.warnings
    assert r.exit_code != EXIT_INVALID, "dirty 不是非法输入，不能拒绝比较"


def test_clean_runs_have_no_release_warning():
    assert "not_release_eligible" not in compare(_manifest(), _manifest()).warnings


# --------------------------------------------------------------------- 非法


def test_invalid_manifest_exits_with_invalid_not_different():
    bad = _manifest()
    del bad["stage_summary"]
    r = compare(_manifest(), bad)
    assert r.exit_code == EXIT_INVALID
    assert r.error_code == "missing_required_field"


def test_mismatched_stage_is_rejected_by_default():
    """比较两个不同阶段的 manifest 默认拒绝——那几乎总是用错了文件。"""
    r = compare(_manifest(), _manifest(stage="a1_preprocessing"))
    assert r.exit_code == EXIT_INVALID
    assert r.error_code == "stage_mismatch"


def test_mismatched_stage_allowed_when_explicitly_requested():
    r = compare(_manifest(), _manifest(stage="a1_preprocessing"), allow_stage_mismatch=True)
    assert r.exit_code != EXIT_INVALID


# --------------------------------------------------------------------- 隐私


def test_diff_output_never_contains_identifiers_or_paths(tmp_path, capsys):
    """错误与 diff 不得输出 persona ID / candidate ID / 角色名 / 正文 / 绝对路径。

    这个工具的输出会被贴进 issue 和聊天记录，是最容易泄漏的一环。
    """
    b = _manifest()
    b["stage_summary"]["payload"]["candidates"] = 1882
    pa, pb = _write(tmp_path, "a.json", _manifest()), _write(tmp_path, "b.json", b)
    main([str(pa), str(pb)])
    out = capsys.readouterr().out
    assert "cand:" not in out
    assert "persona_" not in out
    assert str(tmp_path) not in out, "输出里出现了绝对路径"


# --------------------------------------------------------------------- CLI


def test_cli_returns_zero_for_identical(tmp_path):
    pa = _write(tmp_path, "a.json", _manifest())
    pb = _write(tmp_path, "b.json", _manifest())
    assert main([str(pa), str(pb)]) == EXIT_SAME


def test_cli_returns_one_for_differences(tmp_path):
    pa = _write(tmp_path, "a.json", _manifest())
    pb = _write(tmp_path, "b.json", _manifest(contracts={"mapping_pipeline_version": "4.17"}))
    assert main([str(pa), str(pb)]) == EXIT_DIFFERENT


def test_cli_returns_two_for_malformed_json(tmp_path):
    pa = _write(tmp_path, "a.json", _manifest())
    pb = tmp_path / "b.json"
    pb.write_text("{not json", encoding="utf-8")
    assert main([str(pa), str(pb)]) == EXIT_INVALID


def test_cli_returns_two_for_missing_file(tmp_path):
    pa = _write(tmp_path, "a.json", _manifest())
    assert main([str(pa), str(tmp_path / "nope.json")]) == EXIT_INVALID


def test_committed_fixtures_reproduce_the_a3_gate_scenario(capsys):
    """对两份提交进仓库的合成 fixture 跑完整 CLI。

    这两份 fixture 复刻的是 `#39` 门禁生效前后的形状：记录 250→241、
    候选 1899→1882、`auto_mapped` 与 MR0 不变。**全部为合成占位符**，
    SHA 是显然虚构的重复字符，不含任何真实数据。

    它同时是 PR 里可直接演示的用例——不需要本地 `data/`。
    """
    base = Path(__file__).parent / "fixtures"
    code = main([str(base / "run_a_synthetic.json"), str(base / "run_b_synthetic.json")])
    out = capsys.readouterr().out

    assert code == EXIT_DIFFERENT
    assert "CONTRACTS" in out and "STAGE SUMMARY" in out
    # auto_mapped 与 MR0 在门禁前后不变——"哪些没变"是这次比较最重要的结论
    assert "auto_mapped = 34" in out
    assert "MR0 = 92" in out


def test_cli_json_format_is_machine_readable(tmp_path, capsys):
    pa = _write(tmp_path, "a.json", _manifest())
    pb = _write(tmp_path, "b.json", _manifest(contracts={"mapping_pipeline_version": "4.17"}))
    main([str(pa), str(pb), "--format", "json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["exit_code"] == EXIT_DIFFERENT
    assert isinstance(payload["differences"], list)
    assert "flags" in payload


# ============================== dirty 与父运行 ID（#42 评审阻断 3 / 4）


def test_dirty_run_does_not_get_the_determinism_flag():
    """`dirty = true` 时不得报 `same_contract_different_output`。

    评审指出的误判：commit 相同、输入相同、合同相同，但其中一次是脏工作区，
    输出不同——原谓词会同时给出

        not_release_eligible          （对）
        same_contract_different_output（错）

    后者的语义是「确定性合同可能已被破坏，优先排查」。而未提交的改动**完全
    可以解释**输出差异，此时把人引向排查确定性 bug 是纯浪费。
    """
    a = _manifest(code={"git_commit": "1" * 16, "dirty": True})
    b = _manifest(
        code={"git_commit": "1" * 16, "dirty": False},
        outputs=[{"artifact_type": "synthetic_output", "sha256": "c" * 64,
                  "record_count": 1882}],
    )
    r = compare(a, b)
    assert "not_release_eligible" in r.warnings
    assert "same_contract_different_output" not in r.flags


def test_determinism_flag_still_fires_when_both_runs_are_clean():
    """两边都干净时该报还得报——否则上一条测试可以靠「永不报」满足。"""
    a = _manifest()
    b = _manifest(outputs=[{"artifact_type": "synthetic_output", "sha256": "c" * 64,
                            "record_count": 1882}])
    r = compare(a, b)
    assert "same_contract_different_output" in r.flags


def test_determinism_flag_requires_the_whole_code_object_to_match():
    """谓词看的是整个 `code` 对象，不只是 `git_commit`。

    `code` 将来会增加字段（构建标识、依赖锁 SHA）。只比 commit 的话，新增
    字段一变就会被当成「代码没变」。
    """
    a = _manifest()
    b = _manifest(
        code={"git_commit": "1" * 16, "dirty": False, "build_id": "x2"},
        outputs=[{"artifact_type": "synthetic_output", "sha256": "c" * 64,
                  "record_count": 1882}],
    )
    r = compare(a, b)
    assert "same_contract_different_output" not in r.flags


def test_determinism_flag_not_raised_across_mismatched_stages():
    """`--allow-stage-mismatch` 下比较两个不同阶段时不得报确定性破坏。

    不同阶段的输出本来就该不同，这个告警在那里毫无意义。
    """
    a = _manifest()
    b = _manifest(stage="a3_mc",
                  outputs=[{"artifact_type": "synthetic_output", "sha256": "c" * 64,
                            "record_count": 1882}])
    r = compare(a, b, allow_stage_mismatch=True)
    assert "same_contract_different_output" not in r.flags


def test_parent_run_ids_do_not_affect_run_identity():
    """`parent_run_ids` 与 `run_id` 的身份语义必须一致。

    `run_id` 已经是 non-identity，而父 ID 本质上就是别人的 `run_id`——同样是
    运行定位符，不是业务产物身份。两次业务完全相同的运行，只因各自父运行 ID
    不同就被判定不同，会让「相同」这个结论在实际链路上几乎不可能出现。

    二阶段沿 `parent_run_ids` 遍历 lineage；真正比较父阶段时比较父 manifest 的
    输入 / 输出 SHA 与合同，而不是比较随机 run ID。
    """
    a = _manifest(parent_run_ids=["synthetic-parent-1"])
    b = _manifest(parent_run_ids=["synthetic-parent-2", "synthetic-parent-3"])
    r = compare(a, b)
    assert r.exit_code == EXIT_SAME, [d.path for d in r.differences]


def test_parent_run_ids_are_still_validated_even_though_not_compared():
    """排除出身份比较，不等于不再校验形状。"""
    from evaluation.characterbench.observability.run_manifest import (
        RunManifestError,
        validate_run_manifest,
    )

    m = _manifest(parent_run_ids="not-a-list")
    try:
        validate_run_manifest(m)
    except RunManifestError as e:
        assert e.error_code == "field_not_list"
    else:
        raise AssertionError("parent_run_ids 形状非法却通过了校验")


def test_two_dirty_runs_with_identical_code_do_not_get_the_determinism_flag():
    """两边**都**脏且 `code` 对象完全相同时，仍然不得报确定性破坏。

    这条是补出来的，原因值得写下来：上一条 dirty 测试里 a 的 `dirty=True`、
    b 的 `dirty=False`，于是 `code` 对象本来就不相等，`same_code` 先把 flag
    拦住了——**把 `both_clean` 整个删掉，那条测试照样全绿**（已实测）。

    真正只由 `both_clean` 守住的是这里：同一个脏工作区跑两次，代码记录完全
    一致，输出却不同。未提交的改动完全可以解释它，此时报「确定性合同可能已
    被破坏」是纯误导。
    """
    dirty_code = {"git_commit": "1" * 16, "dirty": True}
    a = _manifest(code=dict(dirty_code))
    b = _manifest(code=dict(dirty_code),
                  outputs=[{"artifact_type": "synthetic_output", "sha256": "c" * 64,
                            "record_count": 1882}])
    r = compare(a, b)
    assert r.warnings == ["not_release_eligible"]
    assert "same_contract_different_output" not in r.flags
