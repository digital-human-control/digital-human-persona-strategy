"""`#10` A3-L2：`persona_snapshot_preview` 的编译与发布。"""

from .artifact_projection import (
    ARTIFACT_EXCLUDED_REASONS,
    ARTIFACT_SAFE_MANIFEST_KEYS,
    project_persona_snapshot_manifest_for_artifact,
)
from .eligibility import (
    COMPILE_ELIGIBLE_DECISIONS,
    EXCLUDED_BY_REASON_KEYS,
    ReleaseScope,
    effective_constraint_type,
    excluded_by_reason_counts,
    select_compilable_records,
)
from .compiler import (
    CompiledPersonas,
    ConstraintLineage,
    LineageEdge,
    compile_persona_snapshot,
)
from .manifest import (
    MANIFEST_KEYS_V1,
    PERSONA_COMPILER_VERSION,
    PERSONA_SNAPSHOT_MANIFEST_VERSION,
    PERSONA_SNAPSHOT_RELEASE_STAGES,
    PERSONA_SNAPSHOT_SERIALIZATION_VERSION,
    PROVENANCE_UNAVAILABLE_REASONS,
    build_persona_snapshot_manifest_v1,
    unavailable_provenance,
)
from .member_index import (
    CANONICAL_MEMBER_INDEX_VERSION,
    PERSONA_SNAPSHOT_MANIFEST_FILENAME,
    PersonaSnapshotContractError,
    canonical_member_index_v1,
    persona_snapshot_artifact_sha256,
)
from .publication import (
    STAGING_DIR_PREFIX,
    PublishedSnapshot,
    persona_snapshot_manifest_bytes_v1,
    publish_persona_snapshot_v1,
)

__all__ = [
    "ARTIFACT_EXCLUDED_REASONS",
    "ARTIFACT_SAFE_MANIFEST_KEYS",
    "CANONICAL_MEMBER_INDEX_VERSION",
    "COMPILE_ELIGIBLE_DECISIONS",
    "EXCLUDED_BY_REASON_KEYS",
    "MANIFEST_KEYS_V1",
    "PERSONA_COMPILER_VERSION",
    "PERSONA_SNAPSHOT_MANIFEST_FILENAME",
    "PERSONA_SNAPSHOT_MANIFEST_VERSION",
    "PERSONA_SNAPSHOT_RELEASE_STAGES",
    "PERSONA_SNAPSHOT_SERIALIZATION_VERSION",
    "PROVENANCE_UNAVAILABLE_REASONS",
    "STAGING_DIR_PREFIX",
    "CompiledPersonas",
    "ConstraintLineage",
    "LineageEdge",
    "PersonaSnapshotContractError",
    "PublishedSnapshot",
    "ReleaseScope",
    "build_persona_snapshot_manifest_v1",
    "canonical_member_index_v1",
    "compile_persona_snapshot",
    "effective_constraint_type",
    "excluded_by_reason_counts",
    "persona_snapshot_artifact_sha256",
    "persona_snapshot_manifest_bytes_v1",
    "project_persona_snapshot_manifest_for_artifact",
    "publish_persona_snapshot_v1",
    "select_compilable_records",
    "unavailable_provenance",
]
