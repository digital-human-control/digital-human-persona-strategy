"""
verify_release_csv.py 的测试，重点是审计门禁的严格性——这部分之前只用
bash手动改文件、跑脚本、看输出验证过，这次改成正式的pytest用例，用
monkeypatch替换_AUDIT_FILE指向临时文件，不用每次手改真实的
auto_mapped_audit.json再改回来。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.characterbench.mapping import verify_release_csv as vrc


def _write_audit(path: Path, records: list[dict]) -> None:
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")


def _write_candidates(output_dir: Path, candidates: list[dict]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "layer1_candidates.json").write_text(
        json.dumps(candidates, ensure_ascii=False), encoding="utf-8"
    )


_GOOD_RECORD = {
    "mapping_candidate_id": "cand:persona_x:aaa",
    "audit_decision": "approved",
    "reviewer_type": "ai_assisted_code_review",
    "reviewer": "claude",
    "review_timestamp": "2026-01-01",
    "note": "测试记录",
}


def test_approved_audit_record_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    _write_audit(vrc._AUDIT_FILE, [_GOOD_RECORD])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [{"mapping_candidate_id": "cand:persona_x:aaa", "mapping_status": "auto_mapped"}])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert problems == []
    assert warnings == []


def test_decision_not_exactly_approved_is_a_blocking_problem(tmp_path, monkeypatch):
    """审计记录存在，但decision不是精确的'approved'——之前的版本只查
    "在不在审计文件里"，这种情况会被放过。"""
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    bad_record = dict(_GOOD_RECORD, audit_decision="needs_review")
    _write_audit(vrc._AUDIT_FILE, [bad_record])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [{"mapping_candidate_id": "cand:persona_x:aaa", "mapping_status": "auto_mapped"}])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert any("不是'approved'" in p for p in problems)


def test_missing_audit_record_is_a_blocking_problem(tmp_path, monkeypatch):
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    _write_audit(vrc._AUDIT_FILE, [])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [{"mapping_candidate_id": "cand:persona_x:aaa", "mapping_status": "auto_mapped"}])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert any("应恰好有1条审计记录" in p for p in problems)


def test_duplicate_audit_records_is_a_blocking_problem(tmp_path, monkeypatch):
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    _write_audit(vrc._AUDIT_FILE, [_GOOD_RECORD, dict(_GOOD_RECORD)])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [{"mapping_candidate_id": "cand:persona_x:aaa", "mapping_status": "auto_mapped"}])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert any("实际有2条" in p for p in problems)


def test_disallowed_reviewer_type_is_a_blocking_problem(tmp_path, monkeypatch):
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    bad_record = dict(_GOOD_RECORD, reviewer_type="some_random_typo")
    _write_audit(vrc._AUDIT_FILE, [bad_record])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [{"mapping_candidate_id": "cand:persona_x:aaa", "mapping_status": "auto_mapped"}])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert any("不在允许枚举" in p for p in problems)


def test_stale_audit_record_is_a_warning_not_a_blocking_problem(tmp_path, monkeypatch):
    """审计文件里有一条候选已经不在当前auto_mapped集合里——不安全（规则
    收紧后这条候选变成needs_review了，不代表现在有风险被隐藏），只是账目
    不干净，应该是warning，不应该拦发布。"""
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    stale_record = dict(_GOOD_RECORD, mapping_candidate_id="cand:persona_stale:zzz")
    _write_audit(vrc._AUDIT_FILE, [_GOOD_RECORD, stale_record])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [{"mapping_candidate_id": "cand:persona_x:aaa", "mapping_status": "auto_mapped"}])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert problems == []  # 不阻塞
    assert any("cand:persona_stale:zzz" in w for w in warnings)  # 但要被提示


# ---------- MR0 与发布门禁正交（#24） ----------

_MR0_AUTO_CANDIDATE = {
    "mapping_candidate_id": "cand:persona_x:mr0auto",
    "mapping_status": "auto_mapped",
    "mapping_risk_tier": "MR0",
    "mapping_risk_flags": ["persona_resolution_pending"],
    "persona_resolution_pending": True,
}


def test_mr0_auto_mapped_still_requires_audit(tmp_path, monkeypatch):
    """auto_mapped + persona_resolution_pending 会被定级成 MR0，但门禁的口径
    是 mapping_status，不是 MR 等级——它依然必须有审计记录。如果哪天有人把
    审计范围改成"按 MR5 推导"，这条会红。

    注意这是构造数据：当前固定输入的 1899 条真实候选里，auto_mapped 与 MR0
    的交集为 0，真实数据跑不到这个组合。"""
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    _write_audit(vrc._AUDIT_FILE, [])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [_MR0_AUTO_CANDIDATE])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert any("cand:persona_x:mr0auto" in p for p in problems)


def test_mr0_auto_mapped_passes_with_approved_audit(tmp_path, monkeypatch):
    """反向确认：MR0 本身不是门禁失败的理由，有 approved 审计记录就应该放行，
    否则这条门禁会变成"MR0 一律拦死"，跟等级与审计池正交的口径相反。"""
    monkeypatch.setattr(vrc, "_AUDIT_FILE", tmp_path / "audit.json")
    record = dict(_GOOD_RECORD, mapping_candidate_id="cand:persona_x:mr0auto")
    _write_audit(vrc._AUDIT_FILE, [record])
    output_dir = tmp_path / "out"
    _write_candidates(output_dir, [_MR0_AUTO_CANDIDATE])

    problems, warnings = vrc._verify_auto_mapped_against_audit(output_dir)
    assert problems == []
    assert warnings == []


def test_cli_accepts_explicit_audit_file(tmp_path):
    audit_file = tmp_path / "custom-audit.json"

    args = vrc._parse_args([
        "data/characterbench/processed/all_processed_records.json",
        "--audit-file",
        str(audit_file),
    ])

    assert args.input_path == Path(
        "data/characterbench/processed/all_processed_records.json"
    )
    assert args.audit_file == audit_file


def _write_csv(output_dir: Path, rows: list[dict]) -> None:
    import csv

    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "layer1_candidates.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _csv_row(**overrides) -> dict:
    base = {name: "[]" for name in vrc._LIST_FIELDS}
    base.update(overrides)
    return base


def test_release_verifier_checks_mapping_risk_flags(tmp_path):
    """门禁的 _LIST_FIELDS 必须与 run_layer1 写 CSV 时的名单同步。

    这两处名单原本各写各的，mapping_risk_flags 只加进了 to_dict()，两边都没登记，
    于是它既没被 JSON 编码，也没被门禁检查——门禁对着一个 str(list) 的单元格
    报告"通过"。名单不同步时，门禁失效的方式是静默误报通过，而不是报错。

    用 str(["context_dependent"]) 的实际产物做输入：单引号，json.loads 会失败。
    空列表在这里同样验不出问题（"[]" 恰好合法），所以必须用非空值。"""
    output_dir = tmp_path / "output"
    _write_csv(output_dir, [_csv_row(mapping_risk_flags=str(["context_dependent"]))])

    problems = vrc._verify_csv_list_fields(output_dir)

    assert any("mapping_risk_flags" in p for p in problems), (
        f"门禁应当拦下非 JSON 的 mapping_risk_flags 单元格，实际 problems={problems}"
    )


def test_release_verifier_accepts_json_encoded_mapping_risk_flags(tmp_path):
    """正例：正确 JSON 编码的非空 flags 必须放行。

    只有上面那条反例的话，把 _verify_csv_list_fields 改成"永远报错"也能过，
    等于没有真正验证门禁的判别能力。"""
    output_dir = tmp_path / "output"
    _write_csv(output_dir, [_csv_row(mapping_risk_flags=json.dumps(["context_dependent"]))])

    assert vrc._verify_csv_list_fields(output_dir) == []


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
