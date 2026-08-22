"""发布 persona snapshot：staging 构建 + 全量校验 + 目录级原子提交（`#10` Phase 1）。

## 冻结的是最终性质

```
任一 serialization / manifest 校验失败后，
目标发布目录不得处于「看起来像成功发布」的部分状态。
```

## 为什么是 staging + rename，不是「边写边清理」

cleanup 是补偿逻辑，只在失败路径被正确执行时才有效，而失败路径恰恰最难覆盖。
staging + rename 把原子性变成结构性质：目标目录要么不存在，要么是完整的一份。

这补上了既有 writer 明确**不**声称的东西——`write_resolved_plan_v1` 的合同原话是
「本合同明确不声称整组原子提交，进程被强杀仍可能留下半套产物」。写进 staging 再改名，
**目标**目录就不会出现半套；被强杀时残留的是一个以点开头、不会被当成快照的 staging 目录。

staging 必须与 target **同父目录**：跨文件系统的 rename 会退化成复制 + 删除，那不是原子的。

## 没有第二个 writer / serializer / 摘要实现

```
persona 字节   serialize_persona_yaml_v1()   `#41` / `#53`
manifest 字节  本模块的 canonical JSON        由 persona_snapshot_manifest_v1 一并冻结
落盘           write_resolved_plan_v1()      `#37` §9，独占写 `xb`
成员摘要        hashlib 对已定稿字节直接算     不委派上游
目录操作        mkdir / rename / rmtree       不写任何字节
```

`persona_snapshot_manifest_version` 同时命名 manifest 的**键集合与键序**和它的**字节
编码**——`#15` 的 `PersonaSnapshotRef.snapshot_manifest_sha256` 引用的就是这份字节，
两者分开版本化只会多出一根没人维护的轴。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping

from evaluation.characterbench.calibration.io.writer import (
    PlannedWrite,
    ResolvedWritePlan,
    write_resolved_plan_v1,
)
from persona_schema.loader import serialize_persona_yaml_v1

from .manifest import MANIFEST_KEYS_V1
from .member_index import (
    PERSONA_SNAPSHOT_MANIFEST_FILENAME,
    PersonaSnapshotContractError,
)

#: 以点开头：既不会被目录列举当成发布版本，也不会被 loader 当成 snapshot 根。
STAGING_DIR_PREFIX = ".staging-persona-snapshot-"


@dataclass(frozen=True)
class PublishedSnapshot:
    """一次成功发布的结果。路径清单是枚举与核验的唯一起点。"""

    target: Path
    members: tuple[Mapping[str, str], ...]
    manifest: dict
    manifest_sha256: str
    paths: tuple[Path, ...]


def persona_snapshot_manifest_bytes_v1(manifest: Mapping[str, object]) -> bytes:
    """manifest → 冻结字节。UTF-8 无 BOM、只有 LF、恰好一个尾随 LF、保持给定键序。

    保持键序而不是 `sort_keys=True`：键序由 `MANIFEST_KEYS_V1` 决定，重排会改变
    `snapshot_manifest_sha256`，而那正是 `#15` 用来引用这份快照的东西。
    """
    text = json.dumps(dict(manifest), ensure_ascii=False, separators=(",", ":"))
    data = text.encode("utf-8") + b"\n"
    if b"\r" in data:
        raise PersonaSnapshotContractError(
            "manifest 字节中出现 CR：只允许 LF，否则同一份 manifest 在两个平台上"
            "会得到不同的 snapshot_manifest_sha256"
        )
    return data


def _planned_members(
    personas: Iterable[object], staging: Path,
) -> tuple[list[PlannedWrite], list[dict[str, str]]]:
    writes: list[PlannedWrite] = []
    members: list[dict[str, str]] = []
    seen: set[str] = set()
    for persona in personas:
        persona_id = persona.persona_id
        if persona_id in seen:
            raise PersonaSnapshotContractError(
                f"同一批里 persona_id 重复：{persona_id!r}；重复的第二份会覆盖第一份，"
                "而覆盖之后无法判定留下的是哪一份"
            )
        seen.add(persona_id)
        data = serialize_persona_yaml_v1(persona)
        name = f"{persona_id}.yaml"
        writes.append(PlannedWrite(target=staging / name, final_bytes=data))
        members.append({"path": name, "sha256": hashlib.sha256(data).hexdigest()})
    if not writes:
        raise PersonaSnapshotContractError("发布批次为空")
    return writes, members


def publish_persona_snapshot_v1(
    personas: tuple[object, ...],
    *,
    target: Path,
    build_manifest: Callable[[tuple[Mapping[str, str], ...]], Mapping[str, object]],
) -> PublishedSnapshot:
    """构建 → 全量校验 → 原子提交。失败时目标目录保持原样（不存在或原有内容）。"""
    target = Path(target)
    if target.exists():
        raise PersonaSnapshotContractError(
            f"目标已存在，拒绝发布：{target.name}。快照不得原地覆盖——"
            "内容修改必须提升 persona_snapshot_version 并发布到新目录"
        )
    parent = target.parent
    if not parent.is_dir():
        raise PersonaSnapshotContractError(
            f"目标的父目录不存在：{parent}。发布根由调用方拥有，本函数不创建它"
        )

    staging = parent / f"{STAGING_DIR_PREFIX}{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        writes, members = _planned_members(personas, staging)

        manifest = build_manifest(tuple(members))
        if tuple(manifest) != MANIFEST_KEYS_V1:
            raise PersonaSnapshotContractError(
                "build_manifest 返回的顶层键序不符合冻结合同"
            )
        manifest_bytes = persona_snapshot_manifest_bytes_v1(manifest)
        writes.append(
            PlannedWrite(
                target=staging / PERSONA_SNAPSHOT_MANIFEST_FILENAME,
                final_bytes=manifest_bytes,
            )
        )

        # 全部字节在此刻已定稿；写盘之后不再有任何计算。
        write_resolved_plan_v1(ResolvedWritePlan(writes=tuple(writes)))
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return PublishedSnapshot(
        target=target,
        members=tuple(members),
        manifest=dict(manifest),
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        paths=tuple(target / planned.target.name for planned in writes),
    )
