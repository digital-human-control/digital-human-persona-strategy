"""六个注入点的隐私哨兵（#42 评审阻断 1）。

## 原来的隐私测试证明的是 fixture 干净，不是工具安全

评审原话：现有测试「只是用一份本来就不含敏感内容的合成 manifest，然后断言
输出里没有敏感内容」。那种测试在工具彻底失效时也会通过——把 renderer 换成
`print(json.dumps(manifest))` 它照样绿。

本文件反过来做：**主动把哨兵字符串塞进六个位置**，然后要求

    validator 直接拒绝（结构层）  或  renderer 稳定脱敏（值层）

两层都要单独验证，因为它们防的不是同一件事——validator 挡结构，renderer 挡
值。白名单键仍然可以承载任意值，所以 renderer 那层是承重的。

## 哨兵不是真实数据

全部是显式合成的占位符。本仓库禁止把真实角色信息写进测试，哨兵本身也必须
是一眼可辨的假值。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.observability.compare_runs import (
    ComparisonResult,
    Difference,
    render_json,
    render_text,
)
from evaluation.characterbench.observability.run_manifest import (
    RUN_MANIFEST_VERSION,
    RunManifestError,
    validate_run_manifest,
)

#: 一眼可辨的假值。真实角色信息不得进入测试（`AGENTS.md` 数据边界）。
#:
#: 刻意做成「含空格 + CJK」的形状：这正是本项目真实泄露风险的形状（角色名是
#: 中文、来源正文是长句），也刚好落在投影的拒绝侧。**token 形状的英文短串在
#: 已登记路径上是会被打印的**——那是有意的（合同版本必须可读），代价与残留
#: 风险写在 `redaction.py` 的模块 docstring 里。
SENTINEL = "SENTINEL 真实角色名 DO_NOT_LEAK"


def _valid() -> dict:
    return {
        "run_manifest_version": RUN_MANIFEST_VERSION,
        "run_id": "synthetic-run-a",
        "stage": "a3_layer1",
        "status": "success",
        "code": {"git_commit": "0123456789abcdef", "dirty": False},
        "contracts": {"mapping_pipeline_version": "4.17"},
        "inputs": [
            {"artifact_type": "synthetic_input", "sha256": "a" * 64, "record_count": 250}
        ],
        "outputs": [
            {"artifact_type": "synthetic_output", "sha256": "b" * 64, "record_count": 1882}
        ],
        "stage_summary": {
            "schema_id": "a3_layer1_run_summary",
            "schema_version": "v1",
            "payload": {"eligible": 241, "ineligible": 9},
        },
        "parent_run_ids": [],
        "warnings": [],
        "errors": [],
    }


# ============================================================ 第一层：validator


@pytest.mark.parametrize("key", ["character_name", "query", "mapping_candidate_id"])
def test_validator_rejects_free_text_in_stage_summary_payload(key):
    """payload 只承载聚合量。

    评审给的三个具体注入点：角色名、来源正文、candidate ID。它们的共同点是
    **字符串**——payload 里出现字符串就说明有人在往聚合摘要里塞标识符或正文。
    v1 一律拒绝；将来要放行阶段枚举，必须显式登记（见 `run_manifest.py`）。
    """
    m = _valid()
    m["stage_summary"]["payload"][key] = SENTINEL
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "payload_value_not_aggregate"
    assert e.value.path == f"$.stage_summary.payload.{key}"
    assert SENTINEL not in str(e.value), "报错信息本身也不得回显哨兵"


def test_validator_rejects_absolute_path_in_inputs():
    """`inputs[*].absolute_path` —— 本机绝对路径同样是不该外发的信息。

    改成键白名单而不是「禁止 absolute_path 这个名字」：换个键名叫 `src` 一样
    能泄露，逐个禁名字是追不完的。
    """
    m = _valid()
    m["inputs"][0]["absolute_path"] = "/home/someone/data/characterbench/x.json"
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "unknown_artifact_field"
    assert e.value.path == "$.inputs[0].absolute_path"


@pytest.mark.parametrize("group", ["warnings", "errors"])
def test_validator_rejects_free_text_in_warnings_and_errors(group):
    """`warnings` / `errors` 只收结构化条目。

    自由文本是最容易夹带来源正文的地方——异常消息里带着原始记录内容是常态。
    """
    m = _valid()
    m[group] = [f"处理失败：{SENTINEL}"]
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "diagnostic_entry_not_object"
    assert e.value.path == f"$.{group}[0]"
    assert SENTINEL not in str(e.value)


@pytest.mark.parametrize("group", ["warnings", "errors"])
def test_validator_rejects_unknown_keys_in_diagnostic_entries(group):
    m = _valid()
    m[group] = [{"code": "some_code", "path": "$.x", "detail": SENTINEL}]
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "unknown_diagnostic_field"
    assert SENTINEL not in str(e.value)


def test_validator_rejects_free_text_in_contracts():
    """合同值是版本 token，不是描述。

    `contracts` 的键由各阶段自定义，渲染层对它用的是前缀白名单（值可打印）。
    所以这一层必须由 validator 把值钉成 token——两层在这里是接力，不是冗余。
    """
    m = _valid()
    m["contracts"]["note"] = SENTINEL
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "contract_value_not_token"


def test_validator_rejects_unsafe_payload_key():
    """键本身也会被打印，所以键的字符集同样要约束。"""
    m = _valid()
    m["stage_summary"]["payload"]["真实角色名"] = 3
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "unsafe_payload_key"


def test_validator_rejects_per_record_payload_explosion():
    """逐记录摘要写进 payload —— 键数爆炸是它最可靠的特征。

    单条键名可能长得像合法字段（`persona_042` 就能过字符集检查），但没有哪个
    阶段摘要需要几百个键。上限把「逐记录明细」整体挡在门外。
    """
    m = _valid()
    m["stage_summary"]["payload"] = {f"persona_{i:04d}": i for i in range(300)}
    with pytest.raises(RunManifestError) as e:
        validate_run_manifest(m)
    assert e.value.error_code == "payload_too_many_keys"


# ============================================================ 第二层：renderer


def _sentinel_result() -> ComparisonResult:
    """一份**已经带毒**的比较结果。

    刻意不经过 `compare()`：那条路上 validator 会先拒绝，于是 renderer 永远
    走不到，这一层就等于没被测过。手工构造才能证明「即使 validator 将来放松
    或被绕过，renderer 仍然不泄露」。
    """
    return ComparisonResult(
        exit_code=1,
        differences=[
            Difference("STAGE SUMMARY", "$.stage_summary.payload.character_name",
                       SENTINEL, SENTINEL + "2"),
            Difference("OTHER", f"$.stage_summary.payload.{SENTINEL}", 1, 2),
            Difference("INPUTS", "$.inputs[0].absolute_path",
                       f"/home/x/{SENTINEL}.json", f"/home/y/{SENTINEL}.json"),
            Difference("CONTRACTS", "$.contracts.note", SENTINEL, "other"),
            Difference("OTHER", "$.errors[0].detail",
                       {"nested": SENTINEL}, [SENTINEL]),
        ],
        warnings=[],
        flags=[],
        unchanged={"leaked": SENTINEL},
    )


@pytest.mark.parametrize("render", [render_text, render_json], ids=["text", "json"])
def test_renderer_never_emits_the_sentinel(render):
    """两种输出格式都不得出现哨兵——值、键、嵌套结构里的都不行。

    `--format json` 原来走的是 `repr(v)`，会把整个嵌套 dict 连同其中的字符串
    一起打印。
    """
    out = render(_sentinel_result())
    assert SENTINEL not in out


@pytest.mark.parametrize("render", [render_text, render_json], ids=["text", "json"])
def test_renderer_still_reports_that_something_differed(render):
    """脱敏不等于把差异吃掉。

    如果 renderer 为了安全干脆不打印差异，工具就没用了——而这种退化正好也能
    让上面那条测试通过。所以必须同时钉住：路径还在、条数还在。
    """
    out = render(_sentinel_result())
    assert "$.inputs[0].absolute_path" in out
    assert "redacted" in out
    assert out.count("redacted") >= 5


def test_renderer_output_is_stable_across_calls():
    """脱敏必须是稳定的：同一输入两次渲染字节一致。

    用随机 token 替代会让两次比较结果不可对照，也就无法贴进 issue 供他人复核。
    """
    r = _sentinel_result()
    assert render_text(r) == render_text(r)
    assert render_json(r) == render_json(r)
