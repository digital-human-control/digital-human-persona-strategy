"""Phase A production release entrypoint wiring（Issue #24）。

这组测试只用合成输入，并把 ``release._repo_root`` 指向 ``tmp_path`` 下的假仓库。
它验证的是两个生产调用方式的真实接线，而不是再实现一份 writer：

``calibration release CLI``
    → A1 processed records bytes + 具名冻结 release manifest
    → ``build_calibration_core``
    → ``release_calibration_artifacts_v1``
    → 既有 privacy gates / binder / writer → 四类真实落盘字节

``annotation-state CLI``
    → 当前 canonical A1 operation anchor
    → completed decision + 两份私有 batch 的原始 bytes
    → ``ingest_completed_decision_artifact``
    → ``release_annotation_state_v1``
    → 同一 binder / writer → 真实 annotation state 字节

测试 fixture 会在临时假仓库内建立规范的 ``data/...`` 输出位置，但不会读取、创建或
恢复工作树的 gitignored ``data/``，也不会触碰真实 CharacterBench 输入。
"""
from __future__ import annotations

import ast
import importlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import pytest

from evaluation.characterbench.calibration.io import prepare_release, release
from evaluation.characterbench.calibration.io.annotation_state import (
    build_annotation_state_v1,
)
from evaluation.characterbench.calibration.io.decision_snapshot import (
    ingest_completed_decision_artifact,
)
from evaluation.characterbench.calibration.io.prepare_release import (
    prepare_release_artifacts,
)
from evaluation.characterbench.calibration.io.serialize_batches import (
    calibration_artifact_json_bytes_v1,
)
from evaluation.characterbench.mapping.eligibility_gate import (
    MAPPING_ELIGIBILITY_GATE_VERSION,
)
from evaluation.characterbench.preprocessing.characterbench_pipeline import (
    sha256_file,
)
from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
)

from tests.evaluation.characterbench.calibration.test_artifact_ingestion import (
    artifact,
    batch_bytes,  # noqa: F401 -- imported pytest fixture
    first_record,  # noqa: F401 -- imported pytest fixture
    total,  # noqa: F401 -- imported pytest fixture
)
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_decision_graft_ingestion import (
    confirmed,
    entry,
)


CALIBRATION_ENTRY_MODULE = "evaluation.characterbench.calibration.io.release"
ANNOTATION_ENTRY_MODULE = (
    "evaluation.characterbench.calibration.io.release_annotation_state"
)

PRIVATE_RELATIVE = ("data", "characterbench", "calibration")
PUBLIC_RELATIVE = (
    "evaluation", "characterbench", "calibration", "manifests",
)
AUDITS_RELATIVE = ("evaluation", "characterbench", "audits")

PRIVATE_NAMES = ("batch1.json", "batch2.json")
PUBLIC_NAMES = (
    "calibration_annotation_v0.1-preview.0.json",
    "calibration_batch_v0.1.json",
)

# 三个值刻意与仓库当前真实 release manifest 不同。happy path 最后从实际公开产物
# 读回它们，证明入口使用的是本次显式指定的冻结 manifest，而不是源码默认值。
AUDIT_ONLY_METADATA = {
    "layer1_rule_version": "synthetic-layer1-rule-v9",
    "mapping_pipeline_version": "synthetic-mapping-pipeline-v9",
    "mapping_risk_schema_version": "synthetic-risk-schema-v9",
}

RETIRED_AUDIT_ONLY_METADATA = {
    "layer1_rule_version": "retired-layer1-rule-v8",
    "mapping_pipeline_version": "retired-mapping-pipeline-v8",
    "mapping_risk_schema_version": "retired-risk-schema-v8",
}


@dataclass
class CalibrationScene:
    root: Path
    input_path: Path
    manifest_path: Path
    manifest: dict[str, Any]
    stale_manifest_path: Path
    stale_manifest: dict[str, Any]
    private_root: Path
    public_root: Path

    @property
    def metadata(self) -> dict[str, str]:
        return {
            "input_sha256": self.manifest["input_sha256"],
            "layer1_rule_version": self.manifest["layer1_rule_version"],
            "mapping_pipeline_version": self.manifest["mapping_pipeline_version"],
            "mapping_eligibility_version": MAPPING_ELIGIBILITY_GATE_VERSION,
            "mapping_eligibility_record_schema_version": (
                MAPPING_ELIGIBILITY_SCHEMA_VERSION
            ),
            "mapping_risk_schema_version": self.manifest[
                "mapping_risk_schema_version"
            ],
        }


@dataclass
class AnnotationScene:
    root: Path
    decision_path: Path
    batch1_path: Path
    batch2_path: Path
    decision_bytes: bytes
    batch1_bytes: bytes
    batch2_bytes: bytes
    manifest_path: Path
    manifest: dict[str, Any]
    stale_manifest_path: Path
    stale_manifest: dict[str, Any]
    public_root: Path


def calibration_entry():
    return importlib.import_module(CALIBRATION_ENTRY_MODULE)


def annotation_entry():
    # 测试提交先于实现提交：把 import 放在测试体内，RED 是普通 failed，而不是
    # collection error；第二笔实现提交创建模块后，同一断言直接转绿。
    return importlib.import_module(ANNOTATION_ENTRY_MODULE)


def _write_manifest(scene: CalibrationScene) -> None:
    _write_manifest_data(scene.manifest_path, scene.manifest)


def _write_manifest_data(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def _same_input_authority_pair(
    root: Path, *, input_file: str, input_sha256: str,
) -> tuple[Path, dict[str, Any], Path, dict[str, Any]]:
    """合成同-input v4_17/v4_18；真实 audits namespace 永远不参与测试。"""
    audits_root = root.joinpath(*AUDITS_RELATIVE)
    stale_path = audits_root / "layer1_v4_17" / "manifest.json"
    current_path = audits_root / "layer1_v4_18" / "manifest.json"
    common = {
        "artifact_type": "mapping_pipeline_release_manifest",
        "input_file": input_file,
        "input_sha256": input_sha256,
        "mapping_eligibility_version": MAPPING_ELIGIBILITY_GATE_VERSION,
        "mapping_eligibility_record_schema_version": (
            MAPPING_ELIGIBILITY_SCHEMA_VERSION
        ),
    }
    stale = {
        "artifact_version": "layer1_v4.17",
        **common,
        **RETIRED_AUDIT_ONLY_METADATA,
        "previous_input_sha256": "0" * 64,
    }
    current = {
        "artifact_version": "layer1_v4.18",
        **common,
        **AUDIT_ONLY_METADATA,
        # A1 canonical identity may remain unchanged across releases. This is the
        # exact split that a comparison of input_sha256 alone cannot detect.
        "previous_input_sha256": input_sha256,
    }
    _write_manifest_data(stale_path, stale)
    _write_manifest_data(current_path, current)
    return current_path, current, stale_path, stale


def _calibration_args(
    scene: CalibrationScene,
    *,
    manifest_path: Path | None = None,
    private_root: Path | None = None,
) -> list[str]:
    return [
        "--input",
        str(scene.input_path),
        "--a1-audit-manifest",
        str(scene.manifest_path if manifest_path is None else manifest_path),
        "--private-output-dir",
        str(scene.private_root if private_root is None else private_root),
    ]


def _annotation_args(
    scene: AnnotationScene, *, manifest_path: Path | None = None,
) -> list[str]:
    return [
        "--a1-audit-manifest",
        str(scene.manifest_path if manifest_path is None else manifest_path),
        "--decision-artifact",
        str(scene.decision_path),
        "--batch1",
        str(scene.batch1_path),
        "--batch2",
        str(scene.batch2_path),
        "--sequence",
        "3",
    ]


def _assert_no_calibration_output(scene: CalibrationScene) -> None:
    assert not scene.private_root.exists()
    assert not scene.public_root.exists()


def _wrap_call(
    monkeypatch,
    module: object,
    name: str,
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> Callable[..., Any]:
    real = getattr(module, name)

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, spy)
    return real


@pytest.fixture
def calibration_scene(tmp_path, monkeypatch, make_candidate):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(release, "_repo_root", lambda: root)
    patch_context(monkeypatch, synthetic_context(make_candidate))

    input_path = root / "synthetic" / "records_fixture.json"
    input_path.parent.mkdir(parents=True)
    input_path.write_bytes(b"[]")

    manifest_path, manifest, stale_manifest_path, stale_manifest = (
        _same_input_authority_pair(
            root,
            input_file="synthetic/records_fixture.json",
            input_sha256=sha256_file(input_path),
        )
    )
    scene = CalibrationScene(
        root=root,
        input_path=input_path,
        manifest_path=manifest_path,
        manifest=manifest,
        stale_manifest_path=stale_manifest_path,
        stale_manifest=stale_manifest,
        private_root=root.joinpath(*PRIVATE_RELATIVE),
        public_root=root.joinpath(*PUBLIC_RELATIVE),
    )
    _write_manifest(scene)
    return scene


@pytest.fixture
def annotation_scene(
    tmp_path, monkeypatch, batch_bytes, first_record, total,
):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(release, "_repo_root", lambda: root)

    decision_bytes = artifact(
        batch_bytes,
        [entry(first_record.mapping_candidate_id, confirmed(first_record))],
        covered=1,
        total=total,
    )
    inputs = root / "synthetic-inputs"
    inputs.mkdir()
    decision_path = inputs / "completed_decisions.json"
    batch1_path = inputs / "batch1.json"
    batch2_path = inputs / "batch2.json"
    decision_path.write_bytes(decision_bytes)
    batch1_path.write_bytes(batch_bytes[0])
    batch2_path.write_bytes(batch_bytes[1])

    a1_input_path = root / "synthetic" / "records_fixture.json"
    a1_input_path.parent.mkdir(parents=True)
    a1_input_path.write_bytes(b"[]")
    manifest_path, manifest, stale_manifest_path, stale_manifest = (
        _same_input_authority_pair(
            root,
            input_file="synthetic/records_fixture.json",
            input_sha256=sha256_file(a1_input_path),
        )
    )

    return AnnotationScene(
        root=root,
        decision_path=decision_path,
        batch1_path=batch1_path,
        batch2_path=batch2_path,
        decision_bytes=decision_bytes,
        batch1_bytes=batch_bytes[0],
        batch2_bytes=batch_bytes[1],
        manifest_path=manifest_path,
        manifest=manifest,
        stale_manifest_path=stale_manifest_path,
        stale_manifest=stale_manifest,
        public_root=root.joinpath(*PUBLIC_RELATIVE),
    )


def test_calibration_entrypoint_runs_the_full_existing_release_chain(
    calibration_scene, monkeypatch,
):
    """入口到四类磁盘字节一次跑通，并钉住所有关键 seam 的生产调用。"""
    module = calibration_entry()

    parser_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    authority_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    build_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    release_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    bind_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    structural_gate_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    sentinel_gate_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    _wrap_call(monkeypatch, module, "build_arg_parser", parser_calls)
    _wrap_call(
        monkeypatch,
        release,
        "_load_current_a1_release_authority",
        authority_calls,
    )
    _wrap_call(monkeypatch, module, "build_calibration_core", build_calls)
    _wrap_call(
        monkeypatch,
        module,
        "release_calibration_artifacts_v1",
        release_calls,
    )
    _wrap_call(monkeypatch, release, "bind_to_output_roots", bind_calls)
    _wrap_call(
        monkeypatch,
        prepare_release,
        "assert_no_structural_leak_v1",
        structural_gate_calls,
    )
    _wrap_call(
        monkeypatch,
        prepare_release,
        "assert_no_privacy_sentinels_v1",
        sentinel_gate_calls,
    )

    assert module.main(_calibration_args(calibration_scene)) == 0

    assert len(parser_calls) == 1, "生产 main() 没有真实调用 build_arg_parser()"
    assert len(authority_calls) == 1
    assert authority_calls[0][0] == (calibration_scene.manifest_path,)
    assert len(build_calls) == 1 and build_calls[0][0] == ([],)
    assert len(release_calls) == 1, "CLI 没有抵达既有 calibration release API"
    assert release_calls[0][0][1] == calibration_scene.metadata
    assert release_calls[0][0][2] == calibration_scene.private_root
    assert len(bind_calls) == 1, "既有 visibility→root binder 被绕开"
    assert structural_gate_calls, "既有 structural privacy gate 被绕开"
    assert sentinel_gate_calls, "既有 byte sentinel privacy gate 被绕开"

    expected = {
        artifact.logical_name: artifact.final_bytes
        for artifact in prepare_release_artifacts(
            release_calls[0][0][0], calibration_scene.metadata
        ).artifacts
    }
    actual_paths = tuple(calibration_scene.private_root.iterdir()) + tuple(
        calibration_scene.public_root.iterdir()
    )
    assert sorted(path.name for path in actual_paths) == sorted(
        PRIVATE_NAMES + PUBLIC_NAMES
    )
    assert {path.name: path.read_bytes() for path in actual_paths} == expected

    public_manifest = json.loads(
        (calibration_scene.public_root / "calibration_batch_v0.1.json").read_bytes()
    )
    for field, value in AUDIT_ONLY_METADATA.items():
        assert public_manifest[field] == value


@pytest.mark.parametrize(
    "option",
    [
        "--mapping-pipeline-version",
        "--layer1-rule-version",
        "--mapping-risk-schema-version",
    ],
)
def test_calibration_cli_rejects_every_version_override(
    calibration_scene, option,
):
    parser = calibration_entry().build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([*_calibration_args(calibration_scene), option, "operator-value"])
    _assert_no_calibration_output(calibration_scene)


def test_calibration_cli_rejects_public_output_redirection(calibration_scene):
    parser = calibration_entry().build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                *_calibration_args(calibration_scene),
                "--public-output-dir",
                str(calibration_scene.root / "elsewhere"),
            ]
        )
    _assert_no_calibration_output(calibration_scene)


def test_calibration_cli_requires_an_explicit_named_a1_audit_manifest(
    calibration_scene,
):
    parser = calibration_entry().build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "--input",
                str(calibration_scene.input_path),
                "--private-output-dir",
                str(calibration_scene.private_root),
            ]
        )
    _assert_no_calibration_output(calibration_scene)


def test_calibration_rejects_retired_v4_17_with_the_same_input_as_v4_18(
    calibration_scene,
):
    assert (
        calibration_scene.stale_manifest["input_sha256"]
        == calibration_scene.manifest["input_sha256"]
    )
    assert calibration_scene.stale_manifest_path.parent.name == "layer1_v4_17"
    assert calibration_scene.manifest_path.parent.name == "layer1_v4_18"

    assert calibration_entry().main(
        _calibration_args(
            calibration_scene,
            manifest_path=calibration_scene.stale_manifest_path,
        )
    ) == 1
    _assert_no_calibration_output(calibration_scene)


def test_calibration_does_not_fall_back_when_same_input_v4_18_is_invalid(
    calibration_scene,
):
    del calibration_scene.manifest["previous_input_sha256"]
    _write_manifest(calibration_scene)

    assert calibration_entry().main(
        _calibration_args(
            calibration_scene,
            manifest_path=calibration_scene.stale_manifest_path,
        )
    ) == 1
    _assert_no_calibration_output(calibration_scene)


def test_calibration_consumes_only_the_verified_authority_object(
    calibration_scene, monkeypatch,
):
    authority_module = importlib.import_module(
        "evaluation.characterbench.release_manifest_authority"
    )
    verified = authority_module.authority(
        calibration_scene.root.joinpath(*AUDITS_RELATIVE)
    )
    monkeypatch.setattr(
        release,
        "_load_current_a1_release_authority",
        lambda manifest_path: verified,
    )

    # authority() 已返回不可变选择结果后破坏磁盘上的第二事实源。入口若重新解析显式
    # manifest 就会失败；只消费 ReleaseManifest.data 则仍能完成合成发布。
    calibration_scene.manifest_path.write_text("{not-json", encoding="utf-8")
    assert calibration_entry().main(_calibration_args(calibration_scene)) == 0


def test_a_missing_a1_audit_manifest_fails_closed_without_output(
    calibration_scene,
):
    missing = calibration_scene.manifest_path.with_name("missing.json")
    assert calibration_entry().main(
        _calibration_args(calibration_scene, manifest_path=missing)
    ) == 1
    _assert_no_calibration_output(calibration_scene)


def test_an_unreadable_a1_audit_manifest_fails_closed_without_output(
    calibration_scene,
):
    calibration_scene.manifest_path.write_text("{not-json", encoding="utf-8")
    assert calibration_entry().main(_calibration_args(calibration_scene)) == 1
    _assert_no_calibration_output(calibration_scene)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("input_sha256", "f" * 64),
        ("artifact_type", "not-a-release-manifest"),
        ("artifact_version", "layer1_v4.98"),
    ],
)
def test_an_a1_audit_manifest_identity_mismatch_fails_closed_without_output(
    calibration_scene, field, bad_value,
):
    calibration_scene.manifest[field] = bad_value
    _write_manifest(calibration_scene)
    assert calibration_entry().main(_calibration_args(calibration_scene)) == 1
    _assert_no_calibration_output(calibration_scene)


@pytest.mark.parametrize("field", tuple(AUDIT_ONLY_METADATA))
def test_each_audit_only_version_is_required_and_has_no_default(
    calibration_scene, field,
):
    del calibration_scene.manifest[field]
    _write_manifest(calibration_scene)
    assert calibration_entry().main(_calibration_args(calibration_scene)) == 1
    _assert_no_calibration_output(calibration_scene)


@pytest.mark.parametrize("field", tuple(AUDIT_ONLY_METADATA))
def test_missing_a1_pipeline_metadata_raises_the_domain_error(
    calibration_scene, field,
):
    del calibration_scene.manifest[field]
    _write_manifest(calibration_scene)
    current = release._load_current_a1_release_authority(
        calibration_scene.manifest_path
    )

    with pytest.raises(release.A1AuditManifestError, match=field):
        release._load_a1_release_pipeline_metadata(
            calibration_scene.input_path,
            current,
        )

    _assert_no_calibration_output(calibration_scene)


@pytest.mark.parametrize(
    "field",
    [
        "mapping_eligibility_version",
        "mapping_eligibility_record_schema_version",
    ],
)
def test_the_manifest_must_match_the_two_existing_code_authorities(
    calibration_scene, field,
):
    calibration_scene.manifest[field] = "manifest-disagrees-with-code"
    _write_manifest(calibration_scene)
    assert calibration_entry().main(_calibration_args(calibration_scene)) == 1
    _assert_no_calibration_output(calibration_scene)


def test_calibration_cli_preserves_exact_private_root_equality(
    calibration_scene,
):
    child = calibration_scene.private_root / "run-123"
    assert calibration_entry().main(
        _calibration_args(calibration_scene, private_root=child)
    ) == 1
    assert not child.exists()
    _assert_no_calibration_output(calibration_scene)


def test_calibration_cli_does_not_mkdir_before_release_business_gates(
    calibration_scene, monkeypatch,
):
    def reject(*args, **kwargs):
        raise ValueError("synthetic business-gate rejection")

    monkeypatch.setattr(release, "prepare_release_artifacts", reject)
    assert calibration_entry().main(_calibration_args(calibration_scene)) == 1
    _assert_no_calibration_output(calibration_scene)


def test_annotation_entrypoint_ingests_raw_artifacts_and_publishes_real_bytes(
    annotation_scene, monkeypatch,
):
    module = annotation_entry()
    parser_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    authority_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    ingest_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    release_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    bind_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    _wrap_call(monkeypatch, module, "build_arg_parser", parser_calls)
    _wrap_call(
        monkeypatch,
        release,
        "_load_current_a1_release_authority",
        authority_calls,
    )
    _wrap_call(
        monkeypatch,
        module,
        "ingest_completed_decision_artifact",
        ingest_calls,
    )
    _wrap_call(
        monkeypatch,
        release,
        "release_annotation_state_v1",
        release_calls,
    )
    _wrap_call(monkeypatch, release, "bind_to_output_roots", bind_calls)

    assert module.main(_annotation_args(annotation_scene)) == 0

    assert len(parser_calls) == 1
    assert len(authority_calls) == 1
    assert authority_calls[0][0] == (annotation_scene.manifest_path,)
    assert len(ingest_calls) == 1, "annotation CLI 绕过了 raw-byte ingestion authority"
    assert ingest_calls[0][0] == (annotation_scene.decision_bytes,)
    assert ingest_calls[0][1]["batch1_bytes"] == annotation_scene.batch1_bytes
    assert ingest_calls[0][1]["batch2_bytes"] == annotation_scene.batch2_bytes
    assert len(release_calls) == 1, "annotation CLI 没有抵达既有 state release API"
    assert release_calls[0][1] == {"sequence": 3}
    assert len(bind_calls) == 1, "annotation state 绕开了共用 binder seam"

    snapshot = ingest_completed_decision_artifact(
        annotation_scene.decision_bytes,
        batch1_bytes=annotation_scene.batch1_bytes,
        batch2_bytes=annotation_scene.batch2_bytes,
        where="expected",
    )
    state = build_annotation_state_v1(snapshot, sequence=3, where="expected")
    expected = calibration_artifact_json_bytes_v1(state)
    target = annotation_scene.public_root / (
        "calibration_annotation_v0.1-preview.3.json"
    )
    assert target.read_bytes() == expected
    assert sorted(path.name for path in annotation_scene.public_root.iterdir()) == [
        target.name
    ]


def test_annotation_cli_rejects_public_output_redirection(annotation_scene):
    parser = annotation_entry().build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                *_annotation_args(annotation_scene),
                "--public-output-dir",
                str(annotation_scene.root / "elsewhere"),
            ]
        )
    assert not annotation_scene.public_root.exists()


def test_annotation_cli_requires_an_explicit_a1_operation_anchor(annotation_scene):
    parser = annotation_entry().build_arg_parser()
    args = _annotation_args(annotation_scene)
    option_index = args.index("--a1-audit-manifest")
    del args[option_index:option_index + 2]
    with pytest.raises(SystemExit):
        parser.parse_args(args)
    assert not annotation_scene.public_root.exists()


def test_annotation_rejects_retired_v4_17_with_the_same_input_as_v4_18(
    annotation_scene,
):
    assert (
        annotation_scene.stale_manifest["input_sha256"]
        == annotation_scene.manifest["input_sha256"]
    )
    assert annotation_entry().main(
        _annotation_args(
            annotation_scene,
            manifest_path=annotation_scene.stale_manifest_path,
        )
    ) == 1
    assert not annotation_scene.public_root.exists()


def test_annotation_does_not_fall_back_when_same_input_v4_18_is_invalid(
    annotation_scene,
):
    del annotation_scene.manifest["previous_input_sha256"]
    _write_manifest_data(annotation_scene.manifest_path, annotation_scene.manifest)

    assert annotation_entry().main(
        _annotation_args(
            annotation_scene,
            manifest_path=annotation_scene.stale_manifest_path,
        )
    ) == 1
    assert not annotation_scene.public_root.exists()


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("--private-output-dir", "somewhere"),
        ("--input", "records.json"),
    ],
)
def test_annotation_cli_has_no_optional_calibration_lifecycle(
    annotation_scene, option, value,
):
    parser = annotation_entry().build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([*_annotation_args(annotation_scene), option, value])
    assert not annotation_scene.public_root.exists()


def test_invalid_decision_bytes_fail_before_the_public_directory_is_created(
    annotation_scene,
):
    annotation_scene.decision_path.write_bytes(b"{not-json")
    assert annotation_entry().main(_annotation_args(annotation_scene)) == 1
    assert not annotation_scene.public_root.exists()


def _call_names(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            names.append(node.func.id)
        elif isinstance(node.func, ast.Attribute):
            names.append(node.func.attr)
    return names


def test_phase_a_adds_no_second_writer_serializer_or_digest_path():
    """新 CLI 只可读文件并调用既有 API；写盘/序列化/摘要仍只有既有实现。"""
    release_path = Path(release.__file__)
    annotation_path = release_path.with_name("release_annotation_state.py")
    assert annotation_path.is_file(), "第二条独立生产入口尚未实现"

    release_calls = _call_names(release_path)
    assert release_calls.count("write_resolved_plan_v1") == 2
    assert release_calls.count("bind_to_output_roots") == 2
    assert release_calls.count("mkdir") == 3
    assert not (
        {"open", "write_text", "write_bytes", "dump", "dumps", "sha256"}
        & set(release_calls)
    )

    annotation_source = annotation_path.read_text(encoding="utf-8")
    annotation_calls = _call_names(annotation_path)
    assert ".writer" not in annotation_source
    assert ".bind_output" not in annotation_source
    assert ".serialize_batches" not in annotation_source
    assert "hashlib" not in annotation_source
    assert not (
        {
            "open", "write_text", "write_bytes", "mkdir", "dump", "dumps",
            "sha256", "write_resolved_plan_v1", "bind_to_output_roots",
        }
        & set(annotation_calls)
    )


def test_a1_release_authority_is_production_owned_without_a_test_mirror():
    project_root = Path(release.__file__).resolve().parents[4]
    production_authority = (
        project_root / "evaluation" / "characterbench"
        / "release_manifest_authority.py"
    )
    test_mirror = (
        project_root / "tests" / "evaluation" / "characterbench"
        / "release_manifest_authority.py"
    )

    assert production_authority.is_file()
    assert not test_mirror.exists()
    for production_entrypoint in (
        Path(release.__file__),
        Path(annotation_entry().__file__),
    ):
        assert "tests." not in production_entrypoint.read_text(encoding="utf-8")
