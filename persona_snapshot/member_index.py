"""`canonical_member_index_v1`：snapshot 目录 → 一段确定的字节 → 产物摘要（`#10`）。

`#10` 裁定 `persona_snapshot_preview` 的形状是「一组 persona YAML 的目录」，复用已进
基线的 `persona_yaml_bytes_v1`（`#41` / `#53`）。目录本身没有字节，而
`persona_snapshot_artifact_sha256` 是单数——所以必须先冻结这个算法。

## 为什么每一条都是 fail closed 而不是「跳过」或「规整」

成员清单是产物身份的唯一来源。放行一个形状可疑的成员，得到的仍然是一个外观完全合法的
64 位摘要；错误不在这里暴露，而在「两份内容不同的 snapshot 撞出同一个
`artifact_sha256`」时才暴露，那时已经无法区分是内容变了还是算法变了。

## 摘要不委派上游

成员的 `sha256` 由调用方对**文件字节**直接计算传入，本模块不复用任何上游摘要，也不
接受「上游说它是多少」。委派出去的摘要一旦上游换了算法，这里的产物身份会静默改变。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Iterable, Mapping

CANONICAL_MEMBER_INDEX_VERSION = "canonical_member_index_v1"

PERSONA_SNAPSHOT_MANIFEST_FILENAME = "persona_snapshot_manifest.json"

# 键序是合同的一部分，不是实现细节：改动它会静默改变 artifact_sha256。
_MEMBER_KEYS: tuple[str, ...] = ("path", "sha256")

_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")

_FORBIDDEN_SEGMENTS = frozenset({"", ".", ".."})


class PersonaSnapshotContractError(ValueError):
    """违反 `#10` 冻结的 snapshot 合同。"""


def _assert_path(path: object) -> str:
    if not isinstance(path, str) or not path:
        raise PersonaSnapshotContractError(f"成员 path 必须是非空字符串，实得 {path!r}")
    if "\\" in path:
        raise PersonaSnapshotContractError(
            f"成员 path 只接受 POSIX 分隔符，实得 {path!r}——"
            "反斜杠会让同一份 snapshot 在两个平台上得到不同的 artifact_sha256"
        )
    if path.startswith("/"):
        raise PersonaSnapshotContractError(f"成员 path 必须相对 snapshot 根，实得 {path!r}")
    for segment in path.split("/"):
        if segment in _FORBIDDEN_SEGMENTS:
            raise PersonaSnapshotContractError(
                f"成员 path 含空段或上级引用，实得 {path!r}"
            )
    if path == PERSONA_SNAPSHOT_MANIFEST_FILENAME:
        raise PersonaSnapshotContractError(
            f"{PERSONA_SNAPSHOT_MANIFEST_FILENAME} 不得进入成员清单：manifest 记录产物"
            "摘要，而产物摘要又会包含 manifest 的摘要，构成自指"
        )
    return path


def _assert_sha256(value: object, *, path: str) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise PersonaSnapshotContractError(
            f"成员 {path!r} 的 sha256 必须是 64 位小写十六进制，实得 {value!r}"
        )
    return value


def _normalize(members: Iterable[Mapping[str, object]]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for member in members:
        if not isinstance(member, Mapping):
            raise PersonaSnapshotContractError(
                f"成员必须是映射，实得 {type(member).__name__}"
            )
        actual = set(member)
        expected = set(_MEMBER_KEYS)
        if actual != expected:
            raise PersonaSnapshotContractError(
                f"成员键集合必须恰好是 {list(_MEMBER_KEYS)}，实得 {sorted(actual)}；"
                "新字段必须先在 #10 合同里确定它是否进入产物身份，再决定索引行为"
            )
        path = _assert_path(member["path"])
        if path in seen:
            raise PersonaSnapshotContractError(f"成员 path 重复：{path!r}")
        seen.add(path)
        normalized.append({"path": path, "sha256": _assert_sha256(member["sha256"], path=path)})

    if not normalized:
        raise PersonaSnapshotContractError(
            "成员清单为空：空目录同样能算出一个外观合法的 64 位摘要，"
            "那是最危险的一种「成功」"
        )
    # str 比较即码位比较；不使用任何 locale 相关排序。
    normalized.sort(key=lambda member: member["path"])
    return normalized


def canonical_member_index_v1(members: Iterable[Mapping[str, object]]) -> bytes:
    """成员清单 → 冻结字节。UTF-8、无 BOM、无尾随换行。"""
    return json.dumps(
        _normalize(members), ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")


def persona_snapshot_artifact_sha256(members: Iterable[Mapping[str, object]]) -> str:
    """`persona_snapshot_manifest.persona_snapshot_artifact_sha256` 的取值。"""
    return hashlib.sha256(canonical_member_index_v1(members)).hexdigest()
