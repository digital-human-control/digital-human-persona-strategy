"""Phase 1/1.5 一次性 grep 验收点的静态回归载体。"""
from __future__ import annotations

import ast
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PACKAGE_ROOT = REPO_ROOT / "persona_consistency"


def _python_sources() -> dict[Path, str]:
    return {
        path: path.read_text(encoding="utf-8")
        for path in sorted(PACKAGE_ROOT.rglob("*.py"))
    }


def _module_level_type_names(source: str) -> set[str]:
    tree = ast.parse(source)
    names = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else (node.target,)
            for target in targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    return names


def test_package_does_not_define_shared_runtime_or_candidate_types():
    """读源码 AST，不用导入反射，被误删的类型同样会触发。"""
    defined = set()
    for source in _python_sources().values():
        defined.update(_module_level_type_names(source))

    assert defined.isdisjoint(
        {
            "RuntimeSignal",
            "CandidateReply",
            "CandidateBinding",
            "PersonaConsistencySignal",
        }
    )


def test_package_source_contains_none_of_the_legacy_payload_fields():
    joined = "\n".join(_python_sources().values())

    for legacy_field in (
        "severity",
        "confidence",
        "abstain_reason",
        "detector_version",
        "persona_snapshot_version",
    ):
        assert legacy_field not in joined


def test_checker_has_exactly_one_public_detector_entry():
    tree = ast.parse((PACKAGE_ROOT / "checker.py").read_text(encoding="utf-8"))
    public_functions = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not node.name.startswith("_")
    ]

    assert public_functions == ["detect_persona_consistency"]


def test_package_does_not_produce_a_final_action_type_or_function():
    """FinalAction 属于 arbiter，persona detector 不得抢占 producer 责任。"""
    for path, source in _python_sources().items():
        assert "FinalAction" not in source, path
