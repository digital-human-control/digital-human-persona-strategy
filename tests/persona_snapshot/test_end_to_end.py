"""四段接线：摄入结果 → 编译 → 发布 → 产物投影（`#10` Phase 1）。

各段自己的性质已由 `test_compile_eligibility` / `test_compiler` / `test_manifest` /
`test_publication` / `test_artifact_projection` 分别覆盖。**那些全绿并不说明它们接得上。**
本文件钉的是接线本身，以及只有在真实产出的 manifest 上才成立的那条边界：

```
project_persona_snapshot_manifest_for_artifact(实际产出的 manifest)
    整段 JSON 里搜不到任何 persona_id
```

用的是合成 persona 与合成决策，且只写 `tmp_path`——**不调用任何发布根入口**，
因此不产生「可发布 preview」身份。发布身份属 release 层，与本文件无关。
"""

from __future__ import annotations

import hashlib
import json

import pytest

from evaluation.characterbench.calibration.schema import AnnotationDecision
from persona_snapshot import (
    PERSONA_SNAPSHOT_MANIFEST_FILENAME,
    ReleaseScope,
    build_persona_snapshot_manifest_v1,
    compile_persona_snapshot,
    excluded_by_reason_counts,
    persona_snapshot_artifact_sha256,
    project_persona_snapshot_manifest_for_artifact,
    publish_persona_snapshot_v1,
    unavailable_provenance,
)
from tests.persona_snapshot.conftest import (
    calibration_record,
    confirmed_annotation,
    ingested_snapshot,
    plain_annotation,
)

PERSONA_A = "persona_synthetic_island_0a1b2c"
PERSONA_B = "persona_synthetic_harbor_0d4e5f"

SCOPE = ReleaseScope(
    persona_ids=frozenset({PERSONA_A, PERSONA_B}),
    constraint_types=frozenset({"identity_fact"}),
)
VERSIONS = {PERSONA_A: "1.0.0", PERSONA_B: "2.3.1"}

RECORDS = [
    calibration_record(
        PERSONA_A, "0000000000000001",
        confirmed_annotation(subtype="background", value="合成取值甲"),
    ),
    calibration_record(
        PERSONA_A, "0000000000000002",
        confirmed_annotation(subtype="experience", value="合成取值乙"),
    ),
    calibration_record(
        PERSONA_B, "0000000000000003",
        confirmed_annotation(subtype="personality", value="合成取值丙"),
    ),
    calibration_record(
        PERSONA_A, "0000000000000004", plain_annotation(AnnotationDecision.PENDING),
    ),
    calibration_record(
        PERSONA_A, "0000000000000005", plain_annotation(AnnotationDecision.REJECTED),
    ),
]


def _run(target, records=None):
    snapshot = ingested_snapshot(records if records is not None else RECORDS)
    compiled = compile_persona_snapshot(
        snapshot, release_scope=SCOPE, persona_versions=VERSIONS,
    )

    def _build(members):
        return build_persona_snapshot_manifest_v1(
            snapshot,
            release_scope=SCOPE,
            compiled=compiled,
            members=members,
            persona_snapshot_version="0.1.0-preview.1",
            excluded_by_reason_counts=excluded_by_reason_counts(
                snapshot, release_scope=SCOPE,
            ),
            source_layer1_release_manifest=unavailable_provenance(
                "PRODUCER_NOT_IMPLEMENTED"
            ),
            source_calibration_manifest=unavailable_provenance(
                "PRODUCER_NOT_IMPLEMENTED"
            ),
        )

    return compiled, publish_persona_snapshot_v1(
        compiled.personas, target=target, build_manifest=_build,
    )


@pytest.fixture
def published(tmp_path):
    return _run(tmp_path / "snapshot-0.1.0-preview.1")


def test_目录里恰好是两份persona加一份manifest(published, tmp_path):
    _, result = published
    assert sorted(p.name for p in result.target.iterdir()) == sorted(
        [f"{PERSONA_A}.yaml", f"{PERSONA_B}.yaml", PERSONA_SNAPSHOT_MANIFEST_FILENAME]
    )


def test_产物摘要与成员清单一致(published):
    _, result = published
    assert result.manifest["persona_snapshot_artifact_sha256"] == (
        persona_snapshot_artifact_sha256(result.members)
    )


def test_manifest摘要取自实际落盘字节(published):
    _, result = published
    on_disk = (result.target / PERSONA_SNAPSHOT_MANIFEST_FILENAME).read_bytes()
    assert result.manifest_sha256 == hashlib.sha256(on_disk).hexdigest()


def test_计数贯通三段(published):
    compiled, result = published
    assert result.manifest["included_constraint_count"] == 3
    assert result.manifest["included_source_candidate_count"] == 3
    assert compiled.included_constraint_count == 3
    assert result.manifest["excluded_by_reason_counts"] == {
        "outside_release_scope": 0, "rejected": 1, "unsupported": 0, "pending": 1,
    }
    assert result.manifest["source_annotation_complete"] is False


def test_产物投影里没有任何persona身份(published):
    _, result = published
    projected = project_persona_snapshot_manifest_for_artifact(result.manifest)
    dumped = json.dumps(projected, ensure_ascii=False)
    assert PERSONA_A not in dumped
    assert PERSONA_B not in dumped
    assert "persona_synthetic" not in dumped


def test_未投影的manifest确实含persona身份(published):
    """反面：证明上一条不是因为 manifest 本来就没有这些字段而恒真。"""
    _, result = published
    assert PERSONA_A in json.dumps(result.manifest, ensure_ascii=False)


def test_整条链重复运行产出同一身份(tmp_path):
    _, first = _run(tmp_path / "a")
    _, second = _run(tmp_path / "b", list(reversed(RECORDS)))
    assert first.manifest["persona_snapshot_artifact_sha256"] == (
        second.manifest["persona_snapshot_artifact_sha256"]
    )
    assert first.manifest_sha256 == second.manifest_sha256
