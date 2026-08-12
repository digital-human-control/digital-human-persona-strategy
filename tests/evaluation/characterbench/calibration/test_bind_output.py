"""visibility → root 的映射（`#24` PR3 RED-2E-3，底层 library seam）。

## 这一层只做映射

    PreparedArtifactSet + private_root + public_root  →  ResolvedWritePlan

    PRIVATE → private_root / logical_name
    PUBLIC  → public_root  / logical_name

它**不**解析路径、不做 containment 判断、不认识仓库、不 `mkdir`、不碰 writer。
生产位置策略（§9.2 补正后的私有精确目录与公开固定目录）全部属于 `release.py`。

## `private_root == public_root` 必须被接受

只要四个逻辑名仍然唯一，从 binder 的角度这是一个合法映射。「正式生产中私有与公开
绝不能同目录」是 **release policy**，不是 binder 的判断。让 library seam 偷偷承担
production 语义，就再也没有一层可以在临时目录上被独立测试了——2E-2 的 writer 已经
为同一条理由把 §9.2 留在外面。

## visibility 是唯一的路由 authority

`logical_name` 只是 basename，不得参与路由判断。最容易写出来的错误实现是

    private if name.startswith("batch") else public

在真实的四个文件名上它**碰巧完全正确**。所以本文件另造两个反向命名的合成条目：
一个 `visibility=public` 却叫 `batch-…`，一个 `visibility=private` 却叫 `manifest-…`。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import bind_output
from evaluation.characterbench.calibration.io.bind_output import bind_to_output_roots
from evaluation.characterbench.calibration.io.prepare_release import (
    PreparedArtifact,
    PreparedArtifactSet,
    prepare_release_artifacts,
)

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)

BATCH1 = "batch1.json"
BATCH2 = "batch2.json"
MANIFEST = "calibration_batch_v0.1.json"
PREVIEW = "calibration_annotation_v0.1-preview.0.json"


@pytest.fixture
def prepared(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return prepare_release_artifacts(build_calibration_core([]), PIPELINE_METADATA)


@pytest.fixture
def roots(tmp_path):
    return tmp_path / "private", tmp_path / "public"


def plan_index(plan) -> dict[str, Path]:
    return {planned.target.name: planned.target for planned in plan.writes}


#: 顺序刻意打乱，且 private / public 交错。顺序若是 private 两条在前、public 两条在后，
#: 「按前两条切 root」这种实现会碰巧全对。
SHUFFLED = PreparedArtifactSet(artifacts=(
    PreparedArtifact("public", PREVIEW, b"preview\n"),
    PreparedArtifact("private", BATCH2, b"batch2\n"),
    PreparedArtifact("public", MANIFEST, b"manifest\n"),
    PreparedArtifact("private", BATCH1, b"batch1\n"),
))

#: 名字与归属**互相矛盾**的合成条目：按文件名猜 visibility 的实现在这里当场分叉。
MISLEADING = PreparedArtifactSet(artifacts=(
    PreparedArtifact("public", "batch-looking-public.json", b"public\n"),
    PreparedArtifact("private", "manifest-looking-private.json", b"private\n"),
))


# ---------------------------------------------------------------- 映射本身

def test_four_artifacts_become_four_targets(prepared, roots):
    plan = bind_to_output_roots(prepared, *roots)
    assert len(plan.writes) == 4


def test_private_and_public_go_to_their_own_root(prepared, roots):
    private_root, public_root = roots
    index = plan_index(bind_to_output_roots(prepared, *roots))
    assert index[BATCH1] == private_root / BATCH1
    assert index[BATCH2] == private_root / BATCH2
    assert index[MANIFEST] == public_root / MANIFEST
    assert index[PREVIEW] == public_root / PREVIEW


def test_bytes_pass_through_unchanged(prepared, roots):
    plan = bind_to_output_roots(prepared, *roots)
    by_name = {a.logical_name: a.final_bytes for a in prepared.artifacts}
    for planned in plan.writes:
        assert planned.final_bytes == by_name[planned.target.name]


def test_prepared_order_is_preserved(prepared, roots):
    plan = bind_to_output_roots(prepared, *roots)
    assert [planned.target.name for planned in plan.writes] == [
        a.logical_name for a in prepared.artifacts
    ]


def test_concrete_targets_are_unique(prepared, roots):
    targets = [planned.target for planned in bind_to_output_roots(prepared, *roots).writes]
    assert len(set(targets)) == len(targets)


# ---------------------------------------------------------------- visibility 是唯一路由依据

def test_interleaved_order_is_routed_and_preserved(roots):
    """交错顺序：既证明路由按 visibility，也证明整体顺序不被重排。"""
    private_root, public_root = roots
    plan = bind_to_output_roots(SHUFFLED, *roots)
    assert [planned.target for planned in plan.writes] == [
        public_root / PREVIEW,
        private_root / BATCH2,
        public_root / MANIFEST,
        private_root / BATCH1,
    ]


def test_routing_ignores_the_logical_name(roots):
    """`private if name.startswith("batch") else public` 在真实四个名字上碰巧全对。

    这两个反向命名的合成条目让它当场分叉。
    """
    private_root, public_root = roots
    index = plan_index(bind_to_output_roots(MISLEADING, *roots))
    assert index["batch-looking-public.json"] == public_root / "batch-looking-public.json"
    assert index["manifest-looking-private.json"] == (
        private_root / "manifest-looking-private.json"
    )


def test_an_unknown_visibility_is_rejected(roots):
    """未知归属必须抛错，不得静默落到某一个默认 root。"""
    strange = PreparedArtifactSet(artifacts=(
        PreparedArtifact("internal", "x.json", b"x\n"),
    ))
    with pytest.raises(ValueError, match="visibility"):
        bind_to_output_roots(strange, *roots)


# ---------------------------------------------------------------- 输入域防御

def test_a_logical_name_with_a_directory_component_is_rejected(roots):
    """2E-1 已保证真实四个名字无目录成分，但 binder 收的是任意集合。

    `private_root / "a/b.json"` 会静默产生一层子目录——那正是 §9.2 补正里明确
    拒绝的形态。
    """
    nested = PreparedArtifactSet(artifacts=(
        PreparedArtifact("private", "sub/batch1.json", b"x\n"),
    ))
    with pytest.raises(ValueError, match="目录成分"):
        bind_to_output_roots(nested, *roots)


def test_duplicate_concrete_targets_are_rejected(roots):
    """同 visibility 下重名 → 同一个 concrete path 出现两次。"""
    duplicated = PreparedArtifactSet(artifacts=(
        PreparedArtifact("private", BATCH1, b"one\n"),
        PreparedArtifact("private", BATCH1, b"two\n"),
    ))
    with pytest.raises(ValueError, match="唯一"):
        bind_to_output_roots(duplicated, *roots)


def test_identical_roots_are_accepted(prepared, tmp_path):
    """`private_root == public_root` 在这一层**合法**。

    四个逻辑名仍然唯一，映射本身没有矛盾。「正式生产中两者绝不能同目录」是 release
    policy——写进 binder 会让这个 library seam 开始承担 production 语义，那时它就再也
    不能在临时目录上独立测试了。
    """
    shared = tmp_path / "shared"
    plan = bind_to_output_roots(prepared, shared, shared)
    targets = [planned.target for planned in plan.writes]
    assert len(set(targets)) == 4
    assert all(target.parent == shared for target in targets)


# ---------------------------------------------------------------- 不做 policy、不碰盘

def test_binder_creates_no_directory(prepared, roots):
    private_root, public_root = roots
    bind_to_output_roots(prepared, *roots)
    assert not private_root.exists() and not public_root.exists()


def test_binder_accepts_roots_that_do_not_exist(prepared, roots):
    """存在性属于 writer 的预检查与 release 的 mkdir，不属于映射。"""
    assert len(bind_to_output_roots(prepared, *roots).writes) == 4


# ---------------------------------------------------------------- 窄门禁：只做映射

_MODULE_PATH = Path(bind_output.__file__)

#: 路径策略与文件系统动作的调用名。`/` 拼接不是调用，天然不受影响。
_FORBIDDEN_CALL_NAMES = frozenset({
    "resolve", "is_relative_to", "exists", "mkdir", "makedirs",
    "unlink", "symlink_to", "open", "write_bytes", "write_text",
    "write_resolved_plan_v1", "_open_exclusive",
    "getattr", "setattr", "__import__", "eval", "exec", "compile",
})

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def offenders(tree: ast.AST) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else None
        )
        if name is None:
            found.append(f"第 {node.lineno} 行间接派发")
        elif name in _FORBIDDEN_CALL_NAMES:
            found.append(f"第 {node.lineno} 行越权调用: {name}")
    return found


def test_binder_does_no_path_policy_and_no_io():
    tree = ast.parse(_MODULE_PATH.read_text(encoding="utf-8"))
    assert offenders(tree) == [], offenders(tree)


@pytest.mark.parametrize("source", [
    "requested.resolve()",
    "resolved.is_relative_to(base)",
    "root.mkdir(parents=True)",
    "target.exists()",
    "write_resolved_plan_v1(plan)",
    'path.open("xb")',
    "target.write_bytes(payload)",
])
def test_binder_gate_catches_every_overreach(source):
    assert offenders(ast.parse(source)) != [], source


@pytest.mark.parametrize("source", [
    "target = root / name",
    "ResolvedWritePlan(writes=tuple(writes))",
    "PlannedWrite(target=target, final_bytes=artifact.final_bytes)",
    "raise ValueError('未知 visibility')",
])
def test_binder_gate_does_not_over_reach(source):
    assert offenders(ast.parse(source)) == [], source
