"""发布的失败原子性（`#10` Phase 1）。

## 冻的是最终性质，不是某个内部调用顺序

```
任一 eligibility / provenance / serialization / manifest 校验失败后，
目标发布目录不得处于「看起来像成功发布」的部分状态。
```

## staging + promote，不是「边写边清理」

cleanup 是补偿逻辑：它要在失败路径上正确执行才有效，而失败路径恰恰是最难覆盖的。
staging + rename 把原子性变成结构性质——目标目录要么不存在，要么是完整的一份。

这一点补上了既有 writer 明确**不**声称的东西：`write_resolved_plan_v1` 的合同原话是
「本合同明确不声称整组原子提交，进程被强杀仍可能留下半套产物」。写进 staging 再改名，
目标目录就不会出现半套。

## 没有第二个 writer、第二个 serializer、第二份摘要实现

```
persona 字节   serialize_persona_yaml_v1()      #41 / #53
落盘           write_resolved_plan_v1()         #37 §9，独占写 xb
成员摘要        hashlib 对已定稿字节直接算       不委派上游
目录操作        mkdir / rename / rmtree          不写任何字节
```
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.io import writer
from persona_schema.loader import load_persona, serialize_persona_yaml_v1
from persona_snapshot.manifest import MANIFEST_KEYS_V1
from persona_snapshot.member_index import (
    PERSONA_SNAPSHOT_MANIFEST_FILENAME,
    PersonaSnapshotContractError,
)
from persona_snapshot.publication import (
    STAGING_DIR_PREFIX,
    persona_snapshot_manifest_bytes_v1,
    publish_persona_snapshot_v1,
)

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "personas" / "examples" / "persona_synthetic_island_meteorologist.yaml"
)


@pytest.fixture
def persona():
    return load_persona(FIXTURE)


def _manifest_for(members):
    """最小合法 manifest：本文件测的是原子性，不是 manifest 内容。"""
    payload = dict.fromkeys(MANIFEST_KEYS_V1, "x")
    payload["persona_snapshot_artifact_sha256"] = "0" * 64
    payload["included_constraint_count"] = 1
    payload["included_source_candidate_count"] = 1
    payload["included_personas"] = sorted(m["path"].removesuffix(".yaml") for m in members)
    return payload


def _publish(personas, target, build_manifest=_manifest_for):
    return publish_persona_snapshot_v1(
        tuple(personas), target=target, build_manifest=build_manifest,
    )


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------

def test_成功时成员与manifest作为完整集合出现(persona, tmp_path):
    target = tmp_path / "snapshot-0.1.0"
    published = _publish([persona], target)

    assert target.is_dir()
    assert sorted(p.name for p in target.iterdir()) == sorted(
        [f"{persona.persona_id}.yaml", PERSONA_SNAPSHOT_MANIFEST_FILENAME]
    )
    assert published.target == target


def test_成员字节复用既有序列化合同(persona, tmp_path):
    target = tmp_path / "snapshot-0.1.0"
    _publish([persona], target)
    written = (target / f"{persona.persona_id}.yaml").read_bytes()
    assert written == serialize_persona_yaml_v1(persona)


def test_成员摘要对已定稿字节直接计算(persona, tmp_path):
    target = tmp_path / "snapshot-0.1.0"
    published = _publish([persona], target)
    expected = hashlib.sha256(serialize_persona_yaml_v1(persona)).hexdigest()
    assert published.members[0]["sha256"] == expected


def test_成功后不残留staging(persona, tmp_path):
    _publish([persona], tmp_path / "snapshot-0.1.0")
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(STAGING_DIR_PREFIX)] == []


def test_manifest摘要即15消费的snapshot_manifest_sha256(persona, tmp_path):
    """`#15` 的 `PersonaSnapshotRef.snapshot_manifest_sha256` 引用的就是这份字节。"""
    target = tmp_path / "snapshot-0.1.0"
    published = _publish([persona], target)
    on_disk = (target / PERSONA_SNAPSHOT_MANIFEST_FILENAME).read_bytes()
    assert published.manifest_sha256 == hashlib.sha256(on_disk).hexdigest()


# ---------------------------------------------------------------------------
# manifest 字节合同
# ---------------------------------------------------------------------------

def test_manifest字节无BOM无CR恰好一个尾随LF():
    data = persona_snapshot_manifest_bytes_v1({"a": "合成", "b": 1})
    assert not data.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in data
    assert data.endswith(b"\n") and not data.endswith(b"\n\n")


def test_manifest字节不转义非ASCII():
    assert "合成".encode("utf-8") in persona_snapshot_manifest_bytes_v1({"a": "合成"})


def test_manifest字节保持给定键序():
    """键序是 manifest schema 的一部分；重排会改变 snapshot_manifest_sha256。"""
    data = persona_snapshot_manifest_bytes_v1({"b": 1, "a": 2})
    assert json.loads(data.decode("utf-8"), object_pairs_hook=list) == [("b", 1), ("a", 2)]


# ---------------------------------------------------------------------------
# 失败原子性
# ---------------------------------------------------------------------------

def test_目标已存在时拒绝且不动既有内容(persona, tmp_path):
    target = tmp_path / "snapshot-0.1.0"
    target.mkdir()
    (target / "existing.txt").write_text("原有内容", encoding="utf-8")

    with pytest.raises(PersonaSnapshotContractError):
        _publish([persona], target)

    assert (target / "existing.txt").read_text(encoding="utf-8") == "原有内容"
    assert sorted(p.name for p in target.iterdir()) == ["existing.txt"]


def test_序列化失败时目标不存在(tmp_path):
    class _Broken:
        persona_id = "persona_synthetic_broken"

        def to_dict(self):
            raise RuntimeError("合成序列化失败")

    target = tmp_path / "snapshot-0.1.0"
    with pytest.raises(Exception):
        _publish([_Broken()], target)
    assert not target.exists()


def test_manifest构建失败时目标不存在(persona, tmp_path):
    def _boom(members):
        raise RuntimeError("合成 manifest 失败")

    target = tmp_path / "snapshot-0.1.0"
    with pytest.raises(RuntimeError):
        _publish([persona], target, build_manifest=_boom)
    assert not target.exists()


def test_写到第二个成员时失败不留下第一个(persona, tmp_path, monkeypatch):
    """writer 的 docstring 把 `_open_exclusive` 明确留成测试接缝。"""
    calls = {"n": 0}
    real = writer._open_exclusive

    def _flaky(path):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("合成写盘失败")
        return real(path)

    monkeypatch.setattr(writer, "_open_exclusive", _flaky)

    target = tmp_path / "snapshot-0.1.0"
    other = load_persona(FIXTURE)
    object.__setattr__(other, "persona_id", "persona_synthetic_second")
    with pytest.raises(OSError):
        _publish([persona, other], target)

    assert not target.exists()
    assert [p.name for p in tmp_path.iterdir()] == []


def test_失败后不残留staging(persona, tmp_path):
    def _boom(members):
        raise RuntimeError("合成 manifest 失败")

    with pytest.raises(RuntimeError):
        _publish([persona], tmp_path / "snapshot-0.1.0", build_manifest=_boom)
    assert list(tmp_path.iterdir()) == []


def test_staging目录名不会被误认为快照():
    """以点开头：既不会被目录列举当成发布版本，也不会被 loader 当成 snapshot 根。"""
    assert STAGING_DIR_PREFIX.startswith(".")


def test_manifest键序不符时拒绝(persona, tmp_path):
    def _wrong(members):
        return {"unexpected": 1}

    target = tmp_path / "snapshot-0.1.0"
    with pytest.raises(PersonaSnapshotContractError):
        _publish([persona], target, build_manifest=_wrong)
    assert not target.exists()


def test_同一批里persona_id重复时拒绝(persona, tmp_path):
    target = tmp_path / "snapshot-0.1.0"
    with pytest.raises(PersonaSnapshotContractError):
        _publish([persona, persona], target)
    assert not target.exists()


def test_父目录不存在时拒绝(persona, tmp_path):
    with pytest.raises(PersonaSnapshotContractError):
        _publish([persona], tmp_path / "missing" / "snapshot-0.1.0")
