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

import inspect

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
    completed,
    partial,
)
from tests.evaluation.characterbench.calibration.test_artifact_ingestion import (  # noqa: F401
    batch_bytes,
    first_record,
    total,
)


def _record_writer_bytes(monkeypatch) -> list[bytes]:
    """spy：记录 writer 实际收到的 `final_bytes`，然后**转交真实 writer**。

    不替换写盘行为——断言的仍是真实落盘结果。返回的列表在调用发生后才被填充。
    """
    seen: list[bytes] = []
    real_writer = release.write_resolved_plan_v1

    def spy(plan):
        seen.extend(planned.final_bytes for planned in plan.writes)
        return real_writer(plan)

    monkeypatch.setattr(release, "write_resolved_plan_v1", spy)
    return seen


class _PrivacyGateRefusal(Exception):
    """测试专用拒绝信号：证明每一条 privacy gate 都能截断 publication。"""


@pytest.mark.parametrize(
    ("refusing_gate", "expected_trace"),
    [
        (
            "assert_no_structural_leak_v1",
            ["assert_no_structural_leak_v1"],
        ),
        (
            "assert_no_privacy_sentinels_v1",
            [
                "assert_no_structural_leak_v1",
                "assert_no_privacy_sentinels_v1",
            ],
        ),
    ],
)
def test_each_annotation_state_privacy_gate_blocks_publication_until_it_passes(
    tmp_path, monkeypatch, partial, refusing_gate, expected_trace,
):
    """两条 guard 逐条承重，且 structural → sentinel → publication 顺序不可退化。"""
    snapshot, _ = partial
    monkeypatch.setattr(release, "_repo_root", lambda: tmp_path)
    trace: list[str] = []

    for gate_name in (
        "assert_no_structural_leak_v1",
        "assert_no_privacy_sentinels_v1",
    ):
        real_gate = getattr(release, gate_name)

        def spy(*args, _name=gate_name, _real=real_gate, **kwargs):
            trace.append(_name)
            if _name == refusing_gate:
                raise _PrivacyGateRefusal(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(release, gate_name, spy)

    def publication_spy(plan):
        trace.append("write_resolved_plan_v1")
        return ()

    monkeypatch.setattr(release, "write_resolved_plan_v1", publication_spy)

    with pytest.raises(release.SafeReleaseError, match="错误类别 _PrivacyGateRefusal"):
        release_annotation_state_v1(snapshot, sequence=1)

    assert trace == expected_trace
    assert not release.canonical_public_root().exists()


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

    seen = _record_writer_bytes(monkeypatch)

    written = release_annotation_state_v1(snapshot, sequence=1)

    state = build_annotation_state_v1(snapshot, sequence=1, where="expected")
    expected = calibration_artifact_json_bytes_v1(state)
    name = annotation_state_logical_name_v1(state["annotation_state_version"])
    targets = [p for p in written if p.name == name]

    assert seen == [expected], "writer 收到的字节不是冻结 serializer 的产物"
    assert len(targets) == 1
    assert targets[0].read_bytes() == expected, "磁盘字节与冻结 serializer 的产物不一致"


# ---------------------------------------------------------------------------
# lifecycle：生产入口不得在路上把 final 语义弄丢
# ---------------------------------------------------------------------------

#: `#37` §7.2 冻结的 final 文件名，**逐字**写在这里。
#:
#: 刻意不写成 `annotation_state_logical_name_v1("final")`：那样的话 helper 自己把模板
#: 改错时，期望值会跟着一起错，断言恒真。本文件要钉的是「生产入口写出的名字符合冻结
#: 合同」，因此期望值必须来自合同文本，不能来自被测链路上的任何一环。
FINAL_LOGICAL_NAME = "calibration_annotation_v0.1-final.json"


def test_a_completed_snapshot_publishes_final_even_though_a_sequence_was_supplied(
    tmp_path, monkeypatch, completed,
):
    """`pending == 0` 的摄入结果经生产入口发布，落盘的必须是 `-final`，不是 `preview.7`。

    ## 这一条测的不是 builder

    「`build_annotation_state_v1()` 会不会返回 final」已由
    `test_annotation_state_artifact.py` 的 `annotation_state_label_v1` 单测承担。
    这里测的是**生产入口没有把这个语义弄丢**：

    ```text
    builder 知道 final                       ✓ 已有单测
    production publication 真的保留 final 语义  ← 本条
    ```

    判别输入是「完成状态 + 一个合法序号」。序号取 `7` 而不是 `1`：如果入口私自按
    `sequence` 拼文件名（而不是取 `state["annotation_state_version"]`），产物就会是
    `preview.7`，与本条期望逐字不同。`sequence=1` 反而更弱——它和 preview 的常见取值
    重合，读起来像巧合。

    与上面那条 `partial` 用例（`pending > 0` → `preview.N`）正好成一对，覆盖 label 的
    两个分支各一次；不把 `preview.1 / preview.2 / preview.3` 参数化，那只是同一条
    分支的重复。

    三向 identity 在本条里同样闭合：冻结 serializer 的字节 == writer 收到的字节
    == 磁盘字节。
    """
    snapshot, _ = completed
    monkeypatch.setattr(release, "_repo_root", lambda: tmp_path)
    seen = _record_writer_bytes(monkeypatch)

    written = release_annotation_state_v1(snapshot, sequence=7)

    names = [p.name for p in written]
    assert FINAL_LOGICAL_NAME in names, f"完成状态没有发布 final：{names}"
    assert not [n for n in names if "preview" in n], (
        f"完成状态仍然按 sequence 发布了 preview 产物：{names}"
    )

    state = build_annotation_state_v1(snapshot, sequence=7, where="expected")
    expected = calibration_artifact_json_bytes_v1(state)
    targets = [p for p in written if p.name == FINAL_LOGICAL_NAME]
    assert len(targets) == 1
    assert seen == [expected], "writer 收到的字节不是冻结 serializer 的产物"
    assert targets[0].read_bytes() == expected, "磁盘字节与冻结 serializer 的产物不一致"


# ---------------------------------------------------------------------------
# location：新入口确实接了既有的公开位置 authority
# ---------------------------------------------------------------------------

class _PublicLocationSentinel(Exception):
    """测试专用哨兵。

    只用来回答一个问题：`_validate_public_destination()` 到底有没有在通往 writer 的
    路上被调用。它**不是**一种真实的失败模式，因此不复用生产异常类型——用
    `ValueError` 之类的话，链路上任何一处别的 `ValueError` 都能把本条染绿。
    """


def test_the_entry_cannot_reach_the_writer_without_the_public_location_authority(
    tmp_path, monkeypatch, completed,
):
    """新入口必须先过 `_validate_public_destination()`，才允许 bind / write。

    ## 这一条测的不是 `_validate_public_destination()` 自己

    「冻结公开位置能不能挡住符号链接劫持」是那个 helper 自己的 property，已由既有
    release 路径的测试承担（本机还另有 symlink 权限限制，再造一棵 symlink 目录树
    只会把环境依赖引进来）。本条要补的是**接线**：

    ```text
    release_annotation_state_v1()
            ↓  必须经过 _validate_public_destination()
            ↓  才允许 bind / writer
    ```

    做法是把那个 authority 换成抛哨兵，同时给 writer 装 spy。期望两件事同时成立：
    哨兵**原样**传出来，且 `writer_call_count == 0`。

    「原样」这个词是有承重的：路径策略刻意留在 `diagnostic_boundary()` **之外**
    （与 `release_calibration_artifacts_v1()` 同一条纪律——纯粹的位置错误必须让调用方
    看得出是哪条规则被违反，而不是被泛化成一句「发布失败」）。哪天有人把它挪进边界
    里，哨兵就会变成 `SafeReleaseError`，本条随即转红。

    writer spy 在这里只记录、不转交：本用例的期望就是它根本不该被调用。
    """
    snapshot, _ = completed
    monkeypatch.setattr(release, "_repo_root", lambda: tmp_path)

    def refuse() -> None:
        raise _PublicLocationSentinel("公开位置 authority 拒绝本次发布")

    monkeypatch.setattr(release, "_validate_public_destination", refuse)

    writer_calls: list[object] = []

    def spy(plan):
        writer_calls.append(plan)
        return ()

    monkeypatch.setattr(release, "write_resolved_plan_v1", spy)

    with pytest.raises(_PublicLocationSentinel):
        release_annotation_state_v1(snapshot, sequence=7)

    assert writer_calls == [], (
        "公开位置 authority 已经拒绝，writer 仍被调用——新入口绕开了冻结位置校验"
    )


def test_the_entry_takes_no_public_output_dir_parameter():
    """公开位置是仓库 schema，不是调用方的选择。

    与 `build_arg_parser()` 里「没有 `--public-output-dir`」是同一条规则的两个面：
    CLI 那一侧已被既有测试钉住，library seam 这一侧此前没有。一旦入口接受了这种参数，
    上面那条接线用例也会失效——authority 可以被参数整条替换掉，而不必绕开它。

    直接比对参数名清单，不做子串排除：`==` 连「顺手加个 `output_root`」也一并挡住。
    """
    params = inspect.signature(release_annotation_state_v1).parameters
    assert list(params) == ["snapshot", "sequence"], (
        f"入口签名多出了参数：{list(params)}"
    )
    assert params["sequence"].kind is inspect.Parameter.KEYWORD_ONLY
