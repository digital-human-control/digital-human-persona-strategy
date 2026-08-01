"""`run_output_projection_v1`：外发投影的单元测试（#42 评审后补）。

## 为什么投影是承重的，而不是「validator 挡住就够了」

评审指出：现有隐私测试只是拿一份**本来就干净**的合成 manifest，断言输出里
没有敏感内容——它证明的是 fixture 干净，不是工具安全。

更要紧的是，把防线全压在 validator 上会在**白名单键仍可承载任意值**时失效：
`contracts.some_version` 是登记过的键，但它的值是字符串；将来 `payload` 一旦
按计划支持「登记过的安全枚举」，同样如此。validator 收紧的是**结构**，而
渲染器必须对**值**独立 fail-closed。

所以本模块的规则是白名单式的：**只有明确判定安全的才原样打印，其余一律降级**。
新增字段的默认行为是被脱敏，而不是被打印。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.observability.redaction import (
    MISSING,
    PROJECTION_VERSION,
    normalise_path,
    project_path,
    project_value,
)

SENTINEL = "SENTINEL_CHARACTER_NAME_DO_NOT_LEAK"


# ------------------------------------------------------------------ 标量放行


@pytest.mark.parametrize("value", [0, 1899, -3, 3.5, True, False, None])
def test_aggregates_are_printed_verbatim(value):
    """数字 / 布尔 / null 原样打印——它们正是本工具存在的理由。

    `1899 → 1882` 这种聚合计数必须可读，否则比较器退化成「有差异」三个字。
    """
    assert project_value("$.stage_summary.payload.candidates", value) == value


def test_sha256_is_printed_from_any_path():
    """SHA-256 在任何路径下都放行：它是内容地址，不是内容。"""
    digest = "a" * 64
    assert project_value("$.stage_summary.payload.whatever", digest) == digest


# -------------------------------------------------------------- 字符串 fail-closed


def test_free_text_on_unlisted_path_is_redacted():
    """未登记路径上的字符串一律脱敏，且不得回显原文的任何片段。"""
    out = project_value("$.stage_summary.payload.character_name", SENTINEL)
    assert SENTINEL not in str(out)
    assert "SENTINEL" not in str(out)


def test_redacted_form_keeps_length_only():
    """脱敏结果保留长度，便于判断「两边确实不同」，但不泄露内容。"""
    out = project_value("$.stage_summary.payload.query", "abcdefg")
    assert out == "<redacted str len=7>"


@pytest.mark.parametrize("path", [
    "$.run_manifest_version",
    "$.stage",
    "$.status",
    "$.code.git_commit",
    "$.inputs[0].artifact_type",
    "$.outputs[3].artifact_type",
    "$.stage_summary.schema_id",
    "$.stage_summary.schema_version",
    "$.contracts.mapping_pipeline_version",
    "$.warnings[0].code",
    "$.errors[1].path",
])
def test_listed_paths_print_safe_tokens_verbatim(path):
    """登记路径上的**短安全 token** 原样打印。

    这些字段是排障时真正要读的：阶段名、commit、合同版本。它们的取值形状
    受 validator 约束，不承载自由文本。
    """
    assert project_value(path, "a3_layer1") == "a3_layer1"


@pytest.mark.parametrize("path", [
    "$.stage",
    "$.contracts.mapping_pipeline_version",
    "$.inputs[0].artifact_type",
])
def test_listed_paths_still_redact_non_token_values(path):
    """**登记路径不是无条件放行**。

    这是投影承重的核心：白名单登记的是「这个位置的值可以打印」，前提是它
    仍然长得像一个 token。validator 将来一旦放松（或有人手工构造文件绕过
    它），这里必须仍然挡住。
    """
    out = project_value(path, SENTINEL + " 一段自由正文")
    assert SENTINEL not in str(out)
    assert str(out).startswith("<redacted str len=")


def test_listed_path_redacts_overlong_token():
    """即使字符集合规，超长也脱敏——合同版本不会有 200 个字符。"""
    out = project_value("$.contracts.x", "a" * 200)
    assert str(out).startswith("<redacted str len=")


# ---------------------------------------------------------------- 非标量


@pytest.mark.parametrize("value", [{"k": "v"}, ["a"], ("a",), {1, 2}, object()])
def test_non_scalars_are_reduced_to_type_only(value):
    """dict / list / 任意对象只报类型，绝不 repr。

    原实现用 `repr(v)`——那会把整个嵌套结构连同其中的字符串一起打印出来。
    """
    out = project_value("$.anything", value)
    assert str(out).startswith("<redacted ")
    assert "k" not in str(out) and "v" not in str(out)


def test_missing_marker_renders_as_absent():
    """字段一边有一边没有，是必须能读出来的差异。"""
    assert project_value("$.inputs[0].byte_count", MISSING) == "<absent>"


# ---------------------------------------------------------------- 路径本身


def test_path_segments_are_also_projected():
    """**路径本身也会被打印**，所以它同样要过滤。

    `$.stage_summary.payload.<key>` 里的 key 由产出方决定。validator 限制了
    键的字符集，但渲染器不能依赖这一点——绕过 validator 的手工文件照样会被
    渲染。
    """
    out = project_path("$.stage_summary.payload.真实角色名")
    assert "真实角色名" not in out
    assert "<redacted-key>" in out


def test_normal_paths_pass_through_unchanged():
    """正常路径不得被改写，否则报告失去可读性。"""
    p = "$.stage_summary.payload.eligible_records"
    assert project_path(p) == p


def test_list_indices_survive_path_projection():
    assert project_path("$.inputs[0].sha256") == "$.inputs[0].sha256"


# ---------------------------------------------------------------- 归一化


@pytest.mark.parametrize("raw,expected", [
    ("$.inputs[0].sha256", "$.inputs[].sha256"),
    ("$.outputs[12].artifact_type", "$.outputs[].artifact_type"),
    ("$.stage", "$.stage"),
])
def test_normalise_path_drops_indices(raw, expected):
    """白名单按位置登记，不按下标——否则 `inputs[0]` 安全而 `inputs[1]` 不安全。"""
    assert normalise_path(raw) == expected


def test_projection_version_is_declared():
    """投影规则参与「输出可否外发」的判断，必须可版本化引用。"""
    assert PROJECTION_VERSION == "run_output_projection_v1"
