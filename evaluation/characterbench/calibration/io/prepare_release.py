"""纯内存 preparation：`CalibrationCoreBuild` → 四份已校验的最终字节（`#37` §8）。

## 唯一的 prepare 入口

    CalibrationCoreBuild
      ↓  prepare_release_artifacts()          本模块，全程纯内存
    PreparedArtifactSet                        逻辑文件名 + 最终字节
      ↓  bind_to_output_root()   （2E-3）      才第一次出现真实目录
    ResolvedWritePlan
      ↓  独占写出               （2E-2）
    tuple[Path, ...]

`#37` §9.1 第 1 条要求「所有 payload、bytes、摘要与交叉校验先在内存完成」。把它做成
一个**返回值**而不是一段注释，是这个模块存在的全部理由：写盘那一层拿到的东西已经
没有任何未定稿的成分，它也就没有机会重新序列化、重新计算摘要或重新校验。

## 为什么不叫 `ValidatedArtifactSet`

dataclass 随时可以被直接构造，名义类型不是 capability——`PreparedArtifactSet(...)`
凭空拼一个出来完全合法。真正的保证来自两件事：生产调用链只通过本工厂拿到它，
以及 writer 不作为对外公共入口暴露。名字不承担它兑现不了的承诺。

同理，条目上的字段叫 `visibility` 而不是 `destination`：后者读起来像一个落盘位置，
而这个类型恰恰必须**没有**落盘位置知识。private / public 是**隐私归属**，2E-3 才把
它映射成目录。

## 本模块自己没有写盘能力

`io/` 是允许写盘的子包，但那是包级许可。`tests/.../test_prepare_release_boundary.py`
对本文件单独施加窄 AST 门禁：禁 `pathlib` / `os` / `tempfile` 等导入，禁 `open` /
`Path` / `write*` / `mkdir` 等调用，并禁止依赖 `writer` / `release`。缺了它，
「首字节写出前一切已冻结」就没有任何行为能证伪。

## 校验的编排

有合同意义、被测试钉住的偏序是：

    core 不变量先于 payload；
    逐记录完整业务校验先于 payload（`#68` B2-D）；
    bundle 后于两份私有字节；
    manifest / preview 后于 bundle；
    哨兵门禁后于公开序列化；
    全部校验先于 return。

这里刻意不再写「只有 N 条」：数量是最容易在增删时静默过期的写法，而它本身没有被任何
测试钉住——写成枚举，加一条就加一行。

**`core → business` 这个先后本身不是合同**，只登记为当前实现次序。被钉住的是「两者
都先于 payload」；把它们之间的顺序也读成冻结合同，会让一条没有测试支撑的次序获得合同
地位。（实现上确实先跑 core：对象图先自洽，逐记录业务诊断才指得准，这是诊断质量考虑，
不是正确性要求。）

其余次序——两个 object 校验谁先谁后、两份公开 payload 谁先序列化——**没有合同意义**，
不要在测试里锁死，也不要在这里写成注释暗示它们是合同。

有一条次序看起来像实现细节、其实是合同：**preview 必须先于 manifest 构造完成**。
`BundleIdentity` 的五个字段在公开 manifest 里全有镜像，2D-4 又强制两边取值相等，
所以「preview 从 bundle 投影」与「preview 从 manifest 重建」在任何合法输入上取值恒等,
比较值分不开它们。先建 preview 让「从 manifest 重建」在时序上不可能发生，
这是 `#37` §8「两个消费者都不读对方产物」唯一可证伪的形式。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..build_calibration_set import (
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
)
from ..validation import require_valid_calibration_record
from .generate_manifest import (
    build_annotation_preview0_v1,
    build_public_manifest_v1,
)
from .privacy_gate import (
    assert_annotation_preview0_schema_v1,
    assert_manifest_equals_allowed_projection_v1,
    assert_no_privacy_sentinels_v1,
    assert_no_structural_leak_v1,
    assert_public_manifest_schema_v1,
)
from .serialize_batches import (
    build_bundle_identity_v1,
    build_private_batch_payloads_v1,
    calibration_artifact_json_bytes_v1,
)

#: 私有批次的两个逻辑名，与 `#37` §1.4 的 bundle 条目路径逐字相同——bundle 摘要绑定
#: 的就是这两个名字，两处不一致会让摘要与实际写出的文件对不上。
BATCH1_LOGICAL_NAME = "batch1.json"
BATCH2_LOGICAL_NAME = "batch2.json"

#: 公开产物的两个逻辑名（`#37` §3:358 与 §5:536）。
#: **文件名跟随批次版本，不跟随 schema 版本**——`#37` §3 明写这条。
PUBLIC_MANIFEST_LOGICAL_NAME = "calibration_batch_v0.1.json"
ANNOTATION_PREVIEW0_LOGICAL_NAME = "calibration_annotation_v0.1-preview.0.json"

#: 隐私归属，不是落盘位置。2E-3 负责把它映射到真实 root。
PRIVATE_VISIBILITY = "private"
PUBLIC_VISIBILITY = "public"


@dataclass(frozen=True)
class PreparedArtifact:
    """一份定稿产物：它是什么、叫什么、最终字节是什么。

    没有 `Path`、没有 root、没有目录成分。`logical_name` 是文件名本身，
    `str(Path("a") / "b")` 在本机会产出 `'a\\b'`（`#37` §1.4:160 实测过），
    所以逻辑名从头到尾不经过任何路径拼接。
    """

    visibility: str
    logical_name: str
    final_bytes: bytes


@dataclass(frozen=True)
class PreparedArtifactSet:
    """四份定稿产物。深不可变：本类与条目都 frozen，容器是 `tuple`，`bytes` 天然不可变。"""

    artifacts: tuple[PreparedArtifact, ...]


def prepare_release_artifacts(
    build: CalibrationCoreBuild, pipeline_metadata: dict[str, Any]
) -> PreparedArtifactSet:
    """完整 build → 四份已通过全部门禁的最终字节。全程不碰文件系统。"""
    # core 不变量先跑。手工拼出来的 build 是 PR3 的真实入口，它没有任何不变量跑过；
    # 先装配再校验等于已经在一个可能自相矛盾的分组上产出了值。
    assert_calibration_core_invariants(build)

    # 逐记录完整业务校验（`#68` B2-D）。core 不变量回答的是「对象图 / 顺序 / identity
    # 是否自洽」，它按设计**不看** annotation 业务矩阵——实测一条 `decision=pending`
    # 但 `note` 非 null 的记录能被 dataclasses.replace() 正常构造、并完整通过
    # assert_calibration_core_invariants()。这类记录结构合法、业务非法，不能依赖构造或
    # core 不变量拒绝；在 release preparation 路径上必须由独立 business-state gate 在
    # payload 装配前 fail closed。（摄入路径另有自己的业务 validator；本行界定的范围仅限
    # release path 必须自带这道门，对其他路径的校验不作任何声称。）
    #
    # 用 require_valid_calibration_record() 而不是 validate_calibration_record()：
    # 后者返回 problems 列表不抛异常，在这里调用它而不检查返回值，是一种「看起来接了、
    # 实际全放行」的接线，比不接更危险。业务判断的唯一 authority 仍在 validation.py，
    # 本层不复制任何规则。
    #
    # 位置在 payload 装配之前而不是 serializer 内部：冻结的缺陷是「release 路径没有
    # 逐条执行完整 validator」，authority 应挂在唯一的 release preparation 入口上。
    for record in build.all_records:
        require_valid_calibration_record(record)

    payloads = build_private_batch_payloads_v1(build)
    batch1_bytes = calibration_artifact_json_bytes_v1(payloads.batch1)
    batch2_bytes = calibration_artifact_json_bytes_v1(payloads.batch2)

    # 恰好一次。SHA 直接算最终 bytes——decode → reserialize → hash 会让摘要绑定到
    # 一份「重新序列化出来的」字节，而写出去的是另一份。
    bundle = build_bundle_identity_v1(batch1_bytes, batch2_bytes)

    # preview 先于 manifest：见模块 docstring，这条次序是合同不是风格。
    preview = build_annotation_preview0_v1(bundle)
    manifest = build_public_manifest_v1(build, payloads, bundle, pipeline_metadata)

    assert_public_manifest_schema_v1(manifest)
    assert_annotation_preview0_schema_v1(preview)
    assert_no_structural_leak_v1(manifest)
    assert_no_structural_leak_v1(preview)
    assert_manifest_equals_allowed_projection_v1(
        manifest, build, bundle, pipeline_metadata
    )

    manifest_bytes = calibration_artifact_json_bytes_v1(manifest)
    preview_bytes = calibration_artifact_json_bytes_v1(preview)

    # **只对公开字节跑。** 私有批次按设计就含真实 candidate ID、角色名与原文；
    # 对四份一起跑会在真实数据上直接拒掉合法产物，那不是更安全，是坏掉。
    assert_no_privacy_sentinels_v1(manifest_bytes)
    assert_no_privacy_sentinels_v1(preview_bytes)

    return PreparedArtifactSet(
        artifacts=(
            PreparedArtifact(PRIVATE_VISIBILITY, BATCH1_LOGICAL_NAME, batch1_bytes),
            PreparedArtifact(PRIVATE_VISIBILITY, BATCH2_LOGICAL_NAME, batch2_bytes),
            PreparedArtifact(
                PUBLIC_VISIBILITY, PUBLIC_MANIFEST_LOGICAL_NAME, manifest_bytes
            ),
            PreparedArtifact(
                PUBLIC_VISIBILITY, ANNOTATION_PREVIEW0_LOGICAL_NAME, preview_bytes
            ),
        )
    )
