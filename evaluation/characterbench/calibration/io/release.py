"""生产边界：仓库根、路径策略、目录创建、写出（`#37` §9.2 补正后 / §11.2）。

    release_calibration_artifacts_v1()
      ├─ 解析仓库根（唯一 authority）
      ├─ 校验私有输出目录：解析后必须**精确等于** <repo>/data/characterbench/calibration
      ├─ 校验公开固定位置：<repo>/evaluation/characterbench/calibration/manifests
      ├─ prepare（纯内存，全部门禁）
      ├─ mkdir —— 只在全部策略通过之后
      ├─ bind
      ├─ writer
      └─ 返回 **writer 的**实际路径清单

## 两条边界目的不同，实现必须分开

    私有   隐私：阻止把含 CharacterBench 正文的批次指向受跟踪目录
    公开   位置固定：保证准备提交的公开产物确实落在冻结位置

共用一个 `_validate_output_root()` 只有两种结局：要么把公开产物一起拖进 `/data/`
（回到 §9.2 补正前的矛盾），要么把 containment 判据放松到能容纳 `manifests/`
（隐私边界当场失效）。所以下面是两个函数，判据也不同——私有是**精确相等**，
公开是**固定值 + 仓库内**。

## 为什么私有必须是精确相等而不是 containment

`manifests/` 也在仓库内。任何「只要在 repo 里就行」的宽判据都会放行它，而那正是把
正文写进受跟踪目录的那条路径。另外公开 manifest 已冻结
`"private_payload_location": "data/characterbench/calibration/"`，写进
`…/calibration/run-123/` 会让这句声明不再准确（§9.2 补正）。fresh staging 的做法是换
一个 staging root（§1.6.2），在那个 root 内仍使用同一条规范相对路径。

## 仓库根是一个函数，不是模块级常量

测试要能把它指向一棵合成的仓库形状，从而在**不碰真实工作树**的前提下验证策略。
常量会在 import 时求值，那时再想替换就只能去改真实目录。

## CLI 只暴露私有输出目录

公开位置是仓库 schema 的一部分，不是运行时选择。`--public-output-dir` 一旦存在，
「正式公开 artifact 在哪里」就重新变成一次命令行决定（§9.2 补正）。

## production CLI（Issue #24 Phase A）

``python -m evaluation.characterbench.calibration.io.release`` 从显式指定的 A1 processed
records 与具名冻结 release manifest 构造 ``CalibrationCoreBuild``，然后只调用上面的既有
release API。三个没有代码 authority 的版本值只从该 manifest 读取；CLI 不接受 override，
也不带默认值。真实 CharacterBench release、私有批次交付与公开 artifact 提交不属于本入口
接线变更本身。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TYPE_CHECKING

from evaluation.characterbench.mapping.eligibility_gate import (
    MAPPING_ELIGIBILITY_GATE_VERSION,
)
from evaluation.characterbench.preprocessing.characterbench_pipeline import (
    sha256_file,
)
from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
)

from ..build_calibration_set import CalibrationCoreBuild, build_calibration_core
from .annotation_state import (
    annotation_state_logical_name_v1,
    assert_annotation_state_schema_v1,
    build_annotation_state_v1,
)
from .bind_output import bind_to_output_roots
from .prepare_release import (
    PUBLIC_VISIBILITY,
    PreparedArtifact,
    PreparedArtifactSet,
    prepare_release_artifacts,
)
from .privacy_gate import assert_no_privacy_sentinels_v1, assert_no_structural_leak_v1
from .serialize_batches import calibration_artifact_json_bytes_v1
from .writer import write_resolved_plan_v1

if TYPE_CHECKING:                       # 仅类型标注，沿用 annotation_state 的做法
    from .decision_snapshot import IngestedDecisionSnapshot

#: 相对仓库根的冻结位置（`#37` §9.2 补正、设计 §5.1 / §5.2）。
#:
#: **刻意不复用 `privacy_gate.PRIVATE_PAYLOAD_LOCATION_V1`。** 那个常量是公开 manifest
#: **正文里的一句声明**，这里是**强制边界**。共用一份会让「改一句声明文本」静默改掉
#: 隐私边界。两者当前取值相同，由测试各持字面量交叉核对。
PRIVATE_ROOT_RELATIVE = ("data", "characterbench", "calibration")
PUBLIC_ROOT_RELATIVE = ("evaluation", "characterbench", "calibration", "manifests")

#: A1/A3 release manifest 的冻结命名空间。manifest 路径必须由 CLI 显式给出；本模块
#: **不发现 latest**，也不判断 freshness——后者仍属于 #66。本轮只保证：操作者指定的
#: 必须确实是一份具名、身份自洽、与输入字节绑定的正式 release manifest。
A1_AUDITS_ROOT_RELATIVE = ("evaluation", "characterbench", "audits")
_A1_RELEASE_DIRECTORY_RE = re.compile(r"^layer1_v4_(\d+)$")
_A1_RELEASE_ARTIFACT_TYPE = "mapping_pipeline_release_manifest"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

#: 三个字段在代码里没有 authority，必须逐项从 manifest 读取。不给默认值，也不从
#: ``artifact_version`` 推导；推导会把三个独立版本轴错误揉成一个。
_MANIFEST_ONLY_PIPELINE_FIELDS = (
    "layer1_rule_version",
    "mapping_pipeline_version",
    "mapping_risk_schema_version",
)

_A1_MANIFEST_REQUIRED_FIELDS = (
    "artifact_version",
    "artifact_type",
    "input_file",
    "input_sha256",
    *_MANIFEST_ONLY_PIPELINE_FIELDS,
    "mapping_eligibility_version",
    "mapping_eligibility_record_schema_version",
)


class SafeReleaseError(Exception):
    """生产入口对外唯一的失败类型（`#37` §10.5）。

    它的消息由**白名单事实重建**，不含任何原始异常文本。
    """


class A1AuditManifestError(ValueError):
    """具名 A1/A3 release manifest 缺失、不可读或身份不自洽。"""


@contextmanager
def diagnostic_boundary(stage: str):
    """production 诊断边界：内部的任何 `Exception` 都不得原样透传出去。

    `#37` §10.5 点名了两个真实泄漏源——`build_calibration_set.py` 的组重叠异常回显
    `sorted(overlap)` 全部候选 ID，`sampling.py` 的重复异常回显该 candidate ID。
    它们的详细诊断在 core 里**有价值且保留**；不该出去的是「生产入口把它原样打给
    用户」这件事。

    **安全消息是重建的，不是清洗出来的。** 这里刻意不出现 `str(error)`、
    `repr(error)`、`re.sub(..., str(error))`：那类方案永远依赖黑名单的完整性，而
    `#37` §10.4 已经写过为什么那种完整性无法证明。可用的只有白名单事实——阶段名与
    错误类别，两者都不是从异常文本里解析出来的。

    §10.5 把 `selection_group` / 期望计数 / 实际计数列为**允许**输出，不是必须。
    当前两个泄漏源都是普通 `AssertionError` / `ValueError`，调用点没有独立的结构化
    安全信息；从异常字符串里解析组名与计数等于重新依赖敏感字符串的格式，所以不做。

    `from None` 不是装饰：没有它，原始异常会作为 `__context__` 出现在正常 traceback
    展示链里（"During handling of the above exception…"），敏感文本照样到达 stderr。

    **本层不打印任何东西。** stdout / stderr 的安全性因此可以直接推理：真实 CLI 只需
    捕获 `SafeReleaseError`、打印这条已经安全的消息、非零退出，且不调用 traceback。

    只 catch `Exception`——`KeyboardInterrupt` / `SystemExit` 不是业务失败，与 2E-2 的
    writer 是同一条纪律。
    """
    try:
        yield
    except SafeReleaseError:
        # 已经净化过的异常原样抛出。再包一层会把内层写好的阶段信息换成外层那句泛化
        # 文本，诊断价值凭空消失。
        raise
    except Exception as error:
        raise SafeReleaseError(
            f"校准发布失败：{stage}（错误类别 {type(error).__name__}）。"
            "详细诊断只在直接调用 core 时可见——生产入口不透传可能含候选 ID 集合的"
            "原始消息"
        ) from None


def _repo_root() -> Path:
    """仓库根的唯一 authority。

    本文件位于 `<repo>/evaluation/characterbench/calibration/io/release.py`，
    因此上溯四层。**不按当前工作目录猜**——那会让「正式产物写在哪里」取决于谁在哪
    敲的命令。
    """
    return Path(__file__).resolve().parents[4]


def canonical_private_root() -> Path:
    return _repo_root().joinpath(*PRIVATE_ROOT_RELATIVE)


def canonical_public_root() -> Path:
    return _repo_root().joinpath(*PUBLIC_ROOT_RELATIVE)


def _load_a1_release_pipeline_metadata(
    input_path: Path, manifest_path: Path,
) -> dict[str, str]:
    """显式具名 release manifest + A1 输入字节 → 六字段 pipeline metadata。

    这里只做 authority 选择与投影，不实现任何新摘要算法：输入字节身份复用 A1 已有的
    ``sha256_file()``。两个已有代码 authority 同时与 manifest 做相等校验，但最终传给
    calibration manifest 的值仍来自代码常量；另三个没有代码 authority 的值则只能逐项
    从本次显式指定的 release manifest 读取。

    路径必须是 ``<repo>/evaluation/characterbench/audits/layer1_v4_N/manifest.json``。
    接受任意外部 JSON 会把“冻结 manifest authority”降级成“操作者临时写的版本参数文件”。
    """
    audits_root = _repo_root().joinpath(*A1_AUDITS_ROOT_RELATIVE).resolve()
    _assert_inside_repository(audits_root, "A1 release manifest 命名空间")

    resolved_manifest = Path(manifest_path).resolve()
    directory_match = _A1_RELEASE_DIRECTORY_RE.fullmatch(
        resolved_manifest.parent.name
    )
    if (
        resolved_manifest.name != "manifest.json"
        or resolved_manifest.parent.parent != audits_root
        or directory_match is None
    ):
        raise A1AuditManifestError(
            "A1 release manifest 必须显式指向仓库冻结命名空间中的 "
            "evaluation/characterbench/audits/layer1_v4_N/manifest.json"
        )
    if not resolved_manifest.is_file():
        raise A1AuditManifestError("具名 A1 release manifest 不存在")

    try:
        raw = json.loads(resolved_manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        # 不转述 parser / filesystem 的原始消息；这里只报告白名单事实，避免未来某个
        # manifest 文本片段进入生产 stderr。
        raise A1AuditManifestError("具名 A1 release manifest 不可读或不是合法 JSON") from None
    if type(raw) is not dict:
        raise A1AuditManifestError("具名 A1 release manifest 顶层必须是对象")

    missing = [name for name in _A1_MANIFEST_REQUIRED_FIELDS if name not in raw]
    if missing:
        raise A1AuditManifestError(
            f"具名 A1 release manifest 缺少必需 schema 字段：{missing}"
        )

    version = int(directory_match.group(1))
    expected_artifact_version = f"layer1_v4.{version}"
    if raw["artifact_version"] != expected_artifact_version:
        raise A1AuditManifestError(
            "具名 A1 release manifest 的目录版本与 artifact_version 身份不符"
        )
    if raw["artifact_type"] != _A1_RELEASE_ARTIFACT_TYPE:
        raise A1AuditManifestError(
            "具名 A1 release manifest 的 artifact_type 身份不符"
        )
    if not isinstance(raw["input_file"], str) or not raw["input_file"]:
        raise A1AuditManifestError(
            "具名 A1 release manifest 的 input_file 必须是非空字符串"
        )
    if not _SHA256_RE.fullmatch(str(raw["input_sha256"])):
        raise A1AuditManifestError(
            "具名 A1 release manifest 的 input_sha256 不是 64 位小写十六进制"
        )

    for field in _MANIFEST_ONLY_PIPELINE_FIELDS:
        if not isinstance(raw[field], str) or not raw[field]:
            raise A1AuditManifestError(
                f"具名 A1 release manifest 的 {field} 必须是非空字符串"
            )

    code_authorities = {
        "mapping_eligibility_version": MAPPING_ELIGIBILITY_GATE_VERSION,
        "mapping_eligibility_record_schema_version": (
            MAPPING_ELIGIBILITY_SCHEMA_VERSION
        ),
    }
    mismatched = [
        field
        for field, expected in code_authorities.items()
        if raw[field] != expected
    ]
    if mismatched:
        raise A1AuditManifestError(
            f"具名 A1 release manifest 与现有代码 authority 不一致：{mismatched}"
        )

    # 复用 A1 已有字节摘要 helper；不在 entrypoint 里新建 hashlib/canonical JSON
    # authority。比较在 build 与 release 之前完成，失配时两个正式输出目录都不存在。
    measured_input_sha256 = sha256_file(Path(input_path))
    if measured_input_sha256 != raw["input_sha256"]:
        raise A1AuditManifestError(
            "A1 processed records 的实际字节身份与具名 release manifest 不符"
        )

    return {
        "input_sha256": measured_input_sha256,
        "layer1_rule_version": raw["layer1_rule_version"],
        "mapping_pipeline_version": raw["mapping_pipeline_version"],
        "mapping_eligibility_version": MAPPING_ELIGIBILITY_GATE_VERSION,
        "mapping_eligibility_record_schema_version": (
            MAPPING_ELIGIBILITY_SCHEMA_VERSION
        ),
        "mapping_risk_schema_version": raw["mapping_risk_schema_version"],
    }


def _assert_inside_repository(resolved: Path, label: str) -> None:
    """冻结位置本身不得被符号链接劫持到仓库之外。

    这条是**独立事实**，不能由「用户参数解析后 == canonical 解析后」推出：canonical
    自己被劫持时，两边会一起解析到同一个仓库外位置，相等照样成立。
    """
    repo = _repo_root().resolve()
    if not resolved.is_relative_to(repo):
        raise ValueError(
            f"{label}解析后落在仓库之外（疑似符号链接劫持）——冻结位置必须留在仓库内"
        )


def _validate_private_output_dir(requested: Path) -> Path:
    """隐私边界：必须**精确等于** `<repo>/data/characterbench/calibration`。

    不是 containment。`manifests/` 也在仓库内，宽判据会把它一起放行。
    """
    canonical = canonical_private_root()
    resolved_canonical = canonical.resolve()
    _assert_inside_repository(resolved_canonical, "私有输出目录（冻结位置）")

    resolved = Path(requested).resolve()
    if resolved != resolved_canonical:
        raise ValueError(
            "私有输出目录必须精确等于 data/characterbench/calibration 本身"
            "（不接受子目录、`..` 与符号链接逃逸）；公开 manifest 冻结的 "
            "private_payload_location 声明的就是这个位置。"
            "fresh staging 请换一个 staging root，而不是在正式目录下加 run-id"
        )
    return resolved


def _validate_public_destination() -> Path:
    """位置固定：公开产物只写冻结目录，不接受任何重定向。

    **与私有那条是两份实现。** 它不做「等于用户参数」的比较——公开位置根本没有用户
    参数；它做的是「这个冻结位置仍在仓库内」。
    """
    resolved = canonical_public_root().resolve()
    _assert_inside_repository(resolved, "公开产物目录（冻结位置）")
    return resolved


def release_calibration_artifacts_v1(
    build: CalibrationCoreBuild,
    pipeline_metadata: dict[str, Any],
    private_output_dir: Path,
) -> tuple[Path, ...]:
    """一次完整发布，返回**实际生成**的四条路径（`#37` §11.2）。

    返回值原样来自 writer。`tuple(w.target for w in plan.writes)` 在 writer 只写了三份
    时仍会报告四条——那份清单是后续发布门禁唯一的核验起点，不能由计划冒充。
    """
    # 路径策略**不进诊断边界**。它的消息由我们按路径事实构造，不含任何候选内容，
    # 而调用方必须看得出是哪条路径规则被违反——把一个纯粹的参数错误一起泛化成
    # 「发布失败」会让它无法自助修复。
    #
    # 放在最前面还有一层好处：一个非法路径立刻报错，不必等整套装配与门禁跑完。
    private_root = _validate_private_output_dir(private_output_dir)
    public_root = _validate_public_destination()

    with diagnostic_boundary("产物准备与写出"):
        prepared = prepare_release_artifacts(build, pipeline_metadata)

        # mkdir 只在全部策略通过之后。反过来写会出现「业务校验失败，但正式目录已经
        # 被创建」——文件系统被改了，而这次运行什么都没产出。
        #
        # 只建两个 root 本身。逻辑文件名无目录成分（2E-1 已钉、binder 再钉一次），
        # 所以这里不需要、也不应该从产物路径推导任何嵌套目录。
        private_root.mkdir(parents=True, exist_ok=True)
        public_root.mkdir(parents=True, exist_ok=True)

        plan = bind_to_output_roots(prepared, private_root, public_root)
        return write_resolved_plan_v1(plan)


def release_annotation_state_v1(
    snapshot: "IngestedDecisionSnapshot", *, sequence: int,
) -> tuple[Path, ...]:
    """一次 annotation state 发布：已验证的摄入结果 → `preview.N` / `final` 落盘。

    返回值原样来自 writer，与 `release_calibration_artifacts_v1()` 同一条纪律——
    计划不得冒充实际写出的清单。

    ## 为什么是独立入口，而不是给上面那条加第五份产物

    两条链的 **source authority 不同**：

    ```text
    release_calibration_artifacts_v1   CalibrationCoreBuild
                                       → t=0 的 preview.0（source_decision_artifact 为 null）

    release_annotation_state_v1        IngestedDecisionSnapshot（经字节级摄入验证）
                                       → preview.N / final（必须带 decision 文件的 sha256）
    ```

    揉成一个入口，等于让「还没有任何人工决定」与「决定已按字节身份摄入」两个生命周期
    共用一个签名，调用方从此要靠传不传某个可选参数来表达自己处在哪个阶段——而
    `build_annotation_state_v1()` 对无字节身份的 snapshot 是 fail closed 的，那条边界
    不该退化成一个可选参数。

    ## 共享的是 seam，不是入口

    ```text
    _validate_public_destination()      diagnostic_boundary()
    PreparedArtifact / PreparedArtifactSet
    bind_to_output_roots()              write_resolved_plan_v1()
    calibration_artifact_json_bytes_v1()
    ```

    本函数**不新建 writer、不新建 publication pipeline、不新建 open/write_text/json.dump
    写盘路径、不新建摘要实现，也不在 writer 侧重新序列化**。冻结字节在下面那一次
    `calibration_artifact_json_bytes_v1()` 定稿，之后只被搬运：`PreparedArtifact` 只装
    `bytes`，writer 只认 `Path + bytes`。

    ## 没有 `private_output_dir` 参数

    annotation state 是纯公开产物，本入口因此不接收、也不校验任何私有输出目录。传给
    `bind_to_output_roots()` 的私有 root 取 canonical 值：即便将来有人往产物集合里加了
    私有产物，它也只会落到 §9.2 冻结的那个位置，而不是某个由本函数临时编出来的目录。
    """
    # 路径策略在诊断边界之外，与 release_calibration_artifacts_v1 同理：
    # 纯粹的位置错误必须让调用方看得出是哪条规则被违反。
    public_root = _validate_public_destination()

    with diagnostic_boundary("annotation state 准备与写出"):
        state = build_annotation_state_v1(
            snapshot, sequence=sequence, where="release_annotation_state_v1",
        )
        # 与 PR3 的 assert_annotation_preview0_schema_v1 **并列**，不替换它：
        # 那一条断言 preview.0 且 source_decision_artifact 为 null，正是本条相反的两点。
        assert_annotation_state_schema_v1(state, where="release_annotation_state_v1")
        assert_no_structural_leak_v1(state)

        final_bytes = calibration_artifact_json_bytes_v1(state)
        assert_no_privacy_sentinels_v1(final_bytes)

        prepared = PreparedArtifactSet(
            artifacts=(
                PreparedArtifact(
                    PUBLIC_VISIBILITY,
                    annotation_state_logical_name_v1(
                        state["annotation_state_version"]
                    ),
                    final_bytes,
                ),
            )
        )

        # mkdir 只在全部门禁通过之后。反过来写会出现「业务校验失败，但正式目录已经
        # 被创建」——文件系统被改了，而这次运行什么都没产出。
        public_root.mkdir(parents=True, exist_ok=True)

        plan = bind_to_output_roots(prepared, canonical_private_root(), public_root)
        return write_resolved_plan_v1(plan)


def build_arg_parser() -> argparse.ArgumentParser:
    """校准 build 的生产命令行。**只暴露私有输出目录。**

    没有 `--public-output-dir`：公开位置是仓库 schema 的一部分，允许命令行指定会让
    「正式公开 artifact 在哪里」重新变成一次运行时选择（`#37` §9.2 补正）。

    三个无代码 authority 的版本字段同样不在 parser 中。调用方只能显式指定一份具名
    冻结 A1 release manifest，入口从那里读取；不接受逐字段 override，也不设默认值。
    argparse 默认对未知选项报错退出，这条因此是行为约束而不只是文档约定。
    """
    parser = argparse.ArgumentParser(
        prog="generate-calibration-batches",
        description=(
            "生成 A3-MC 校准批次：私有批次写入显式指定的私有输出目录，"
            "公开 manifest 与 annotation preview.0 写入仓库内的冻结位置。"
        ),
    )
    parser.add_argument(
        "--input",
        required=True,
        help="A1 预处理产出的 all_processed_records.json 路径",
    )
    parser.add_argument(
        "--a1-audit-manifest",
        required=True,
        help=(
            "显式具名的冻结 A1/A3 release manifest；必须位于 "
            "evaluation/characterbench/audits/layer1_v4_N/manifest.json"
        ),
    )
    parser.add_argument(
        "--private-output-dir",
        required=True,
        help="私有批次的输出目录，必须精确等于 data/characterbench/calibration",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """A1 records + 具名 release manifest → 既有 calibration release API。"""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    input_path = Path(args.input)

    try:
        # input loader、manifest authority 与 core builder 都先于 release API，因此它们
        # 任一失败都不可能创建正式输出目录。core 原始诊断可能携带 candidate IDs，必须
        # 与 release preparation 使用同一种白名单 diagnostic boundary。
        with diagnostic_boundary("A1 输入、release manifest 与校准构建"):
            pipeline_metadata = _load_a1_release_pipeline_metadata(
                input_path, Path(args.a1_audit_manifest)
            )
            records = json.loads(input_path.read_text(encoding="utf-8"))
            if type(records) is not list:
                raise ValueError("A1 processed records 顶层必须是数组")
            build = build_calibration_core(records)

        release_calibration_artifacts_v1(
            build,
            pipeline_metadata,
            Path(args.private_output_dir),
        )
    except (SafeReleaseError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
