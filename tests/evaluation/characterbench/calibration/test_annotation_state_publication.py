"""annotation state 的**发布接线**（`#24` A3-MC-IO）。

## 这张票要证的不是「能算出 annotation state」

`build_annotation_state_v1()` 自身的性质已由 `test_annotation_state_artifact.py` 承担
（键序、投影忠实、无时间戳、无字节身份即 fail closed、schema 门禁……共 20 余条）。
**那些全绿，并不说明它产出的东西真的能落盘。**

实测缺口：全仓 grep，`build_annotation_state_v1` 在模块自身之外只被
`privacy_gate.py` 的 schema 键与 `generate_manifest.py` 的版本常量提及，
**没有任何 production caller 把它的返回值送进唯一的发布边界**。

因此本文件钉的命题是接线：

```text
已验证的 IngestedDecisionSnapshot
        ↓  production publication entry
        ↓  既有冻结 serializer 的字节
        ↓  既有 writer（独占创建）
实际 publication result 里包含它
```

## 结构约束（违反其一即方案错误，不是风格问题）

```text
✗ 第二个 writer / 第二条 publication pipeline
✗ 新的 open / write_text / json.dump 写盘路径
✗ 新的摘要（sha256）实现
✗ writer 侧重新序列化或重算摘要
```

理由是 `writer.py` 自己的 docstring：writer 一旦能接到业务对象，就有机会在写盘阶段
重新序列化或重算摘要，而「所有内容在首字节写出前已冻结」**必须由结构保证**。
`#47` / `#52` 的写盘门禁正是这条的执行者；新造一条路径等于给它开静默旁路。

## 验收承重点是反证

删掉 production caller 里那条「annotation state → 既有发布 seam」的接线之后，本文件
必须转红，而 `test_annotation_state_artifact.py` 的 builder 单测应当继续全绿。
反证跑批带 `PYTHONDONTWRITEBYTECODE=1`。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.io import release
from evaluation.characterbench.calibration.io.annotation_state import (
    annotation_state_logical_name_v1,
    build_annotation_state_v1,
)
from evaluation.characterbench.calibration.io.release import release_annotation_state_v1
from evaluation.characterbench.calibration.io.serialize_batches import (
    calibration_artifact_json_bytes_v1,
)
from tests.evaluation.characterbench.calibration.test_annotation_state_artifact import (  # noqa: F401
    partial,
)
from tests.evaluation.characterbench.calibration.test_artifact_ingestion import (  # noqa: F401
    batch_bytes,
    first_record,
    total,
)


def test_a_verified_snapshot_reaches_disk_as_the_frozen_annotation_state_bytes(
    tmp_path, monkeypatch, partial,
):
    """端到端：摄入结果 → 生产发布入口 → 磁盘上的字节 == 冻结 serializer 的产物。

    断言比对的是 **writer 写出去的字节**与**冻结 serializer 对同一 state 的输出**，
    而不是「文件存在」或「路径被返回」。只断言存在的话，writer 侧任何重新序列化都
    照样通过——而那正是本票要结构性排除的东西。

    公开 root 由 `_repo_root` 注入到 tmp_path，与既有 release 测试同一手法，
    不往仓库真实公开目录写。
    """
    snapshot, _ = partial
    monkeypatch.setattr(release, "_repo_root", lambda: tmp_path)

    written = release_annotation_state_v1(snapshot, sequence=1)

    state = build_annotation_state_v1(snapshot, sequence=1, where="expected")
    name = annotation_state_logical_name_v1(state["annotation_state_version"])
    targets = [p for p in written if p.name == name]
    assert len(targets) == 1, f"发布结果里没有恰好一份 {name}：{[p.name for p in written]}"
    assert targets[0].read_bytes() == calibration_artifact_json_bytes_v1(state)


def test_the_bytes_are_frozen_before_the_writer_and_never_recomputed(
    tmp_path, monkeypatch, partial,
):
    """三个 identity 在同一个用例里闭合：

    ```text
    writer 实际收到的 final_bytes
      == 测试对同一 state 调**冻结 serializer** 得到的 bytes
      == 磁盘上的实际字节
    ```

    分成三个用例写就挡不住「中间那一环被换掉、两头仍然自洽」的情形。这条性质的对手
    不是今天的实现，而是将来某次「为了方便」把序列化挪进 writer 的重构——那时
    `writer.py` docstring 里那句「所有内容在首字节写出前已冻结」将不再由结构保证。

    spy 只记录并转交给真实 writer，不替换写盘行为：断言的仍是真实落盘结果。
    """
    snapshot, _ = partial
    monkeypatch.setattr(release, "_repo_root", lambda: tmp_path)

    seen: list[bytes] = []
    real_writer = release.write_resolved_plan_v1

    def spy(plan):
        seen.extend(planned.final_bytes for planned in plan.writes)
        return real_writer(plan)

    monkeypatch.setattr(release, "write_resolved_plan_v1", spy)

    written = release_annotation_state_v1(snapshot, sequence=1)

    state = build_annotation_state_v1(snapshot, sequence=1, where="expected")
    expected = calibration_artifact_json_bytes_v1(state)
    name = annotation_state_logical_name_v1(state["annotation_state_version"])
    targets = [p for p in written if p.name == name]

    assert seen == [expected], "writer 收到的字节不是冻结 serializer 的产物"
    assert len(targets) == 1
    assert targets[0].read_bytes() == expected, "磁盘字节与冻结 serializer 的产物不一致"
