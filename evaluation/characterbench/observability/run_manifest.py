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

## 严格公共 envelope：校验通过必须意味着后续处理不会因形状失败

原实现只查「字段在不在」，不查「是不是那个类型」。于是一份**通过校验**的
manifest 仍然能让比较器在 `_walk()` 里抛 `TypeError`——而退出码合同写明非法
输入返回 2，不是崩溃。「校验通过」这句话必须能兑现，否则校验器只是装饰。

同一批检查还承担隐私职责（见 `redaction.py` 的两层分工）：

    inputs / outputs    键白名单。禁的不是 `absolute_path` 这个名字——换成
                        `src` / `origin` / `file` 一样泄露，逐个禁名字追不完
    warnings / errors    只收 {code, path} 结构化条目。异常消息夹带原始记录
                        内容是常态，自由文本是最容易泄露来源正文的地方
    contracts            值必须是版本 token，不是描述
    stage_summary.payload 只收聚合量。角色名、来源正文、candidate ID 全是
                        字符串，v1 因此整个拒绝 `str`

**要放行阶段专属枚举，必须在 `_check_payload` 里显式登记**，而不是把 `str`
类型放开——那等于把这层防线整个撤掉。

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

#: `inputs[*]` / `outputs[*]` 的键全集。
#:
#: 用**键白名单**而不是「禁止 absolute_path 这个名字」：换个键名叫 `src`、
#: `origin`、`file` 一样能泄露本机路径，逐个禁名字追不完。默认拒绝才收敛。
_ARTIFACT_FIELDS = frozenset({"artifact_type", "sha256", "record_count", "byte_count"})

#: `warnings[*]` / `errors[*]` 的键全集。只收结构化条目，不收自由文本——
#: 异常消息里夹带原始记录内容是常态，那正是最容易泄露来源正文的地方。
_DIAGNOSTIC_FIELDS = frozenset({"code", "path"})

#: `environment` 的键全集。前三个由 `non_identity` 剔除，不参与比较也不会被
#: 渲染；后两个是短 token，渲染器登记为可打印。
_ENVIRONMENT_FIELDS = frozenset({
    "hostname", "working_directory", "process_id", "python_version", "platform",
})

#: 短安全 token：阶段名、artifact_type、schema_id。不含空格与 CJK。
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

#: 版本 token：`4.17`、`a3_mc_v0.1`、`characterbench_pipeline_json_bytes_v1`。
_VERSION_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:+-]{0,63}$")

#: 短 commit 与全长 commit 都接受，大写不接受——同一个 commit 两种写法会让
#: 比较器开始做归一化，那是把问题推给下游。
_GIT_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")

#: payload 键：允许大写（`MR0` 这类分档名是真实用法），但不含空格与 CJK。
_PAYLOAD_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

#: `warnings[*].path` / `errors[*].path` 的形状：JSON 点路径，不是自由文本。
_JSON_PATH_RE = re.compile(r"^\$[A-Za-z0-9_.\[\]]{0,127}$")

#: payload 键数上限（含嵌套）。
#:
#: 单条键名可能长得像合法字段——`persona_0042` 就能过字符集检查——所以字符集
#: 拦不住「逐记录明细」。但键数爆炸是它最可靠的特征：没有哪个阶段摘要需要
#: 几百个键。上限把整类写法挡在门外。
MAX_PAYLOAD_KEYS = 64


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


def _check_string(value: Any, path: str) -> str:
    # bool 先挡：isinstance(True, str) 为假，但别处的同类检查会踩 int 的坑，
    # 这里保持写法一致，读的人不必逐个回想哪个类型有陷阱。
    if not isinstance(value, str):
        raise RunManifestError("field_not_string", path, type(value).__name__)
    return value


def _check_token(value: Any, path: str, error_code: str,
                 pattern: "re.Pattern[str]" = _SAFE_TOKEN_RE) -> None:
    """校验一个短 token。

    **detail 里不放原值。** 校验器的报错会被打印，而「非法值」恰恰是最可能
    含有不该外发内容的那个值——把它塞进异常消息等于绕过渲染层的投影。
    """
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise RunManifestError(error_code, path, type(value).__name__)


def _check_count(value: Any, path: str) -> None:
    """非负整数。

    `True` 必须被拒：`isinstance(True, int)` 为真，而 `record_count = True`
    在报告里会显示成 1，把一个错误的产出静默说成「1 条记录」。
    """
    if type(value) is not int or value < 0:
        raise RunManifestError("invalid_count", path, type(value).__name__)


def _check_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RunManifestError("field_not_object", path, type(value).__name__)
    return value


def _check_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise RunManifestError("field_not_list", path, type(value).__name__)
    return value


def _check_payload(payload: Any, path: str) -> int:
    """校验 `stage_summary.payload`，返回键数（含嵌套）。

    只接受聚合量：`int` / `float` / `bool` / `None`，以及由它们构成的嵌套
    对象（`mr_distribution` 这类分档计数是真实用法）。**字符串一律拒绝**——
    角色名、来源正文、candidate ID 全都是字符串，而 v1 没有「登记过的安全
    枚举」这套机制。将来要放行阶段枚举，必须在这里显式登记，而不是把整个
    `str` 类型放开。

    列表也拒绝：它承载顺序与逐项身份，是逐记录明细最自然的载体。
    """
    obj = _check_object(payload, path)
    count = 0
    for key, value in obj.items():
        if not _PAYLOAD_KEY_RE.fullmatch(key):
            # 键本身也会被打印，所以键的字符集同样要约束。
            raise RunManifestError("unsafe_payload_key", path, "键字符集不合规")
        count += 1
        child = f"{path}.{key}"
        if isinstance(value, dict):
            count += _check_payload(value, child)
        elif not (value is None or isinstance(value, (bool, int, float))):
            raise RunManifestError("payload_value_not_aggregate", child,
                                   type(value).__name__)
    return count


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

    _check_string(manifest["run_id"], "$.run_id")
    _check_token(manifest["stage"], "$.stage", "unsafe_stage")

    code = _check_object(manifest["code"], "$.code")
    _check_token(_require(code, "git_commit", "$.code"), "$.code.git_commit",
                 "malformed_git_commit", _GIT_COMMIT_RE)
    dirty = _require(code, "dirty", "$.code")
    # 严格布尔：dirty 决定一次运行能否作为 release evidence，而 "false" 是真值。
    # isinstance(True, int) 也为真，所以必须用 type() 而不是 isinstance()。
    if type(dirty) is not bool:
        raise RunManifestError("dirty_not_bool", "$.code.dirty", repr(dirty))
    # `code` 的键刻意不做白名单：将来会加构建标识、依赖锁 SHA 等字段，
    # 而确定性谓词比的是整个 code 对象。未登记键的**值**由渲染层投影兜底。

    contracts = _check_object(manifest["contracts"], "$.contracts")
    for key, value in contracts.items():
        _check_token(key, "$.contracts", "unsafe_contract_key")
        _check_token(value, f"$.contracts.{key}", "contract_value_not_token",
                     _VERSION_TOKEN_RE)

    for group in ("inputs", "outputs"):
        entries = _check_list(manifest[group], f"$.{group}")
        for i, entry in enumerate(entries):
            path = f"$.{group}[{i}]"
            _check_object(entry, path)
            for key in entry:
                if key not in _ARTIFACT_FIELDS:
                    raise RunManifestError("unknown_artifact_field", f"{path}.{key}")
            _check_token(_require(entry, "artifact_type", path),
                         f"{path}.artifact_type", "unsafe_artifact_type")
            _check_sha256(_require(entry, "sha256", path), f"{path}.sha256")
            for optional in ("record_count", "byte_count"):
                if optional in entry:
                    _check_count(entry[optional], f"{path}.{optional}")

    for group in ("warnings", "errors"):
        entries = _check_list(manifest[group], f"$.{group}")
        for i, entry in enumerate(entries):
            path = f"$.{group}[{i}]"
            if not isinstance(entry, dict):
                # detail 不带原值：自由文本条目正是最可能夹带来源正文的那个。
                raise RunManifestError("diagnostic_entry_not_object", path,
                                       type(entry).__name__)
            for key in entry:
                if key not in _DIAGNOSTIC_FIELDS:
                    raise RunManifestError("unknown_diagnostic_field", f"{path}.{key}")
            _check_token(_require(entry, "code", path), f"{path}.code",
                         "unsafe_diagnostic_code")
            _check_token(_require(entry, "path", path), f"{path}.path",
                         "unsafe_diagnostic_path", _JSON_PATH_RE)

    parents = _check_list(manifest["parent_run_ids"], "$.parent_run_ids")
    for i, pid in enumerate(parents):
        if not isinstance(pid, str):
            raise RunManifestError("parent_run_id_not_string",
                                   f"$.parent_run_ids[{i}]", type(pid).__name__)

    if "environment" in manifest:
        env = _check_object(manifest["environment"], "$.environment")
        for key in env:
            if key not in _ENVIRONMENT_FIELDS:
                raise RunManifestError("unknown_environment_field", f"$.environment.{key}")

    summary = _check_object(manifest["stage_summary"], "$.stage_summary")
    for field in _STAGE_SUMMARY_FIELDS:
        _require(summary, field, "$.stage_summary")
    _check_token(summary["schema_id"], "$.stage_summary.schema_id", "unsafe_schema_id")
    _check_token(summary["schema_version"], "$.stage_summary.schema_version",
                 "unsafe_schema_version", _VERSION_TOKEN_RE)
    if _check_payload(summary["payload"], "$.stage_summary.payload") > MAX_PAYLOAD_KEYS:
        raise RunManifestError("payload_too_many_keys", "$.stage_summary.payload",
                               f"> {MAX_PAYLOAD_KEYS}")
