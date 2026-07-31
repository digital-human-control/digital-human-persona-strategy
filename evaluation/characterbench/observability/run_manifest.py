"""`run_manifest_v1` 的 envelope 定义与校验（#42 一阶段）。

## 三种 manifest，不要混

    release_manifest      audits/layer1_v4_*/manifest.json   描述一次**发布**，人工维护，进版本库
    calibration_manifest  A3-MC 批次                         描述一个人工校准批次
    run_manifest          data/characterbench/runs/<id>/     描述**一次具体运行**，本地私有  ← 本模块

「manifest 对不上」这句话在本项目里有三种意思，所以三个名字必须分开写。

## 通用 envelope + 阶段 payload

顶层 12 个字段所有阶段统一；阶段专属数据一律走 `stage_summary.payload`，
由 `schema_id` / `schema_version` 自描述。

草案曾把 `gates.mapping_eligible` 直接放顶层——那样 run manifest 从第一天起
就只适用于 A3，每加一个阶段都要改顶层 schema。本模块显式拒绝顶层出现未知
字段，就是为了挡住这条路回来。

## 本模块不生成 manifest

一阶段只做 schema 与校验，**不接入 A1/A3 生产入口**。自动生成留到二阶段，
届时门禁语义（`#39`）已经落地，不会照着一个正在变的口径设计 payload。
"""
from __future__ import annotations

import re
from typing import Any

#: 本模块支持的 manifest 版本。比较器只接受这一个值。
RUN_MANIFEST_VERSION = "pipeline_run_v1"

#: 顶层字段全集。所有阶段统一，不含任何阶段专属字段。
REQUIRED_TOP_LEVEL_FIELDS = (
    "run_manifest_version",
    "run_id",
    "stage",
    "status",
    "code",
    "contracts",
    "inputs",
    "outputs",
    "stage_summary",
    "parent_run_ids",
    "warnings",
    "errors",
)

#: 允许出现但非必填的顶层字段。时间戳类字段在这里，它们不参与身份比较
#: （见 non_identity.py），但允许记录。
OPTIONAL_TOP_LEVEL_FIELDS = (
    "started_at",
    "finished_at",
    "duration_ms",
    "environment",
)

VALID_STATUSES = ("success", "failure", "partial")

_STAGE_SUMMARY_FIELDS = ("schema_id", "schema_version", "payload")

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class RunManifestError(Exception):
    """manifest 非法。

    带稳定 `error_code` 与 `path`，不靠消息文本区分原因——排障工具自己的
    报错如果是自由文本，第一件被破坏的就是可自动化。
    """

    def __init__(self, error_code: str, path: str, detail: str = "") -> None:
        self.error_code = error_code
        self.path = path
        self.detail = detail
        super().__init__(f"[{error_code}] {path}" + (f": {detail}" if detail else ""))


def _require(obj: dict[str, Any], field: str, path_prefix: str) -> Any:
    if field not in obj:
        raise RunManifestError("missing_required_field", f"{path_prefix}.{field}")
    return obj[field]


def _check_sha256(value: Any, path: str) -> None:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise RunManifestError("malformed_sha256", path, repr(value)[:40])


def validate_run_manifest(manifest: Any) -> None:
    """校验一份 run manifest。合法则静默返回，否则抛 `RunManifestError`。

    **不修改传入对象。** 比较器会把同一份 manifest 用于后续比对，校验顺手补
    默认值会让「两份 manifest 相同」的判断依赖调用顺序。
    """
    if not isinstance(manifest, dict):
        raise RunManifestError("manifest_not_object", "$", type(manifest).__name__)

    # 必填字段先查：删掉 run_manifest_version 时应报"字段缺失"而不是"版本不支持"
    for field in REQUIRED_TOP_LEVEL_FIELDS:
        _require(manifest, field, "$")

    known = set(REQUIRED_TOP_LEVEL_FIELDS) | set(OPTIONAL_TOP_LEVEL_FIELDS)
    for field in manifest:
        if field not in known:
            raise RunManifestError("unknown_top_level_field", f"$.{field}")

    if manifest["run_manifest_version"] != RUN_MANIFEST_VERSION:
        raise RunManifestError(
            "unsupported_manifest_version", "$.run_manifest_version",
            f"{manifest['run_manifest_version']!r} != {RUN_MANIFEST_VERSION!r}",
        )

    if manifest["status"] not in VALID_STATUSES:
        raise RunManifestError("invalid_status", "$.status", repr(manifest["status"]))

    code = manifest["code"]
    if not isinstance(code, dict):
        raise RunManifestError("field_not_object", "$.code", type(code).__name__)
    _require(code, "git_commit", "$.code")
    dirty = _require(code, "dirty", "$.code")
    # 严格布尔：dirty 决定一次运行能否作为 release evidence，而 "false" 是真值。
    # isinstance(True, int) 也为真，所以必须用 type() 而不是 isinstance()。
    if type(dirty) is not bool:
        raise RunManifestError("dirty_not_bool", "$.code.dirty", repr(dirty))

    for group in ("inputs", "outputs"):
        entries = manifest[group]
        if not isinstance(entries, list):
            raise RunManifestError("field_not_list", f"${'.'}{group}", type(entries).__name__)
        for i, entry in enumerate(entries):
            path = f"$.{group}[{i}]"
            if not isinstance(entry, dict):
                raise RunManifestError("field_not_object", path, type(entry).__name__)
            _require(entry, "artifact_type", path)
            _check_sha256(_require(entry, "sha256", path), f"{path}.sha256")

    summary = manifest["stage_summary"]
    if not isinstance(summary, dict):
        raise RunManifestError("field_not_object", "$.stage_summary", type(summary).__name__)
    for field in _STAGE_SUMMARY_FIELDS:
        _require(summary, field, "$.stage_summary")
