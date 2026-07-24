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


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
