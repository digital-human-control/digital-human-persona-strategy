"""`completed_decisions.json` 顶层 exact schema（PR4 合同 §2，`#24` PR4 RED-1）。

## 八个顶层键，不是七个

七个 metadata / binding / version 字段**加上** `decisions` 本身。`decisions` 的缺失
必须是**独立一条红**，否则 `payload.get("decisions", [])` 这种实现能活下来——那会把
「文件根本没有 decisions 键」解释成「合法的 0 条累计快照」。

## 键序**不**是 schema，这与 PR3 相反

PR3 的 `_require_exact_keys` 连键序一起管，因为公开产物用 `sort_keys=False`，重排会
改变最终字节。`completed_decisions.json` 是**输入**，由本仓库之外的人工标注流程产生，
对它强制键序既无法执行也无意义（合同 §2.1）。

身份仍是字节身份：`source_decision_artifact.sha256` 取原始 `read_bytes()`，因此重排
键序确实会改变 SHA——那是正确行为，与「解析时不校验键序」不冲突。

`test_top_level_key_order_is_not_a_constraint` 是这条的可证伪形式：谁把 PR3 的
order-enforcing helper 复用过来，它就会红。

## 两个版本常量必须 import，不得复述字面量

`CALIBRATION_BATCH_VERSION_V1` / `BATCH_BUNDLE_DIGEST_VERSION_V1` 在
`serialize_batches.py` 已有权威。本层重新写一遍字面量就是第二事实源，两处会各自漂移。
`test_module_does_not_restate_frozen_version_literals` 用 AST 钉死。

## 本层的边界

只管顶层**形状**。跨字段一致性（`covered_candidate_count` 是否等于实际唯一 ID 数、
`covers_full_batch` 是否等于集合相等）需要私有批次在手，属摄入层（合同 §5），
不在这里。`calibration_batch_version` 在这里只校验形状——它要与**批次**比对
（design §6.5:760），不是与模块常量比对，否则未来新批次版本会被这层错误地拒掉。

对比 `batch_bundle_digest_version`：design §6.5:761 明确要求与常量比对，因为那是
「PR4 支持哪个摘要算法」的 parser capability，与 `decision_schema_version` 同类。
两者判据不同不是疏漏，是不同的 authority。

## 诊断不得回显值

decision 文件携带 `evidence.evidence_span` —— 真实 CharacterBench 原文的精确子串。
任何解析错误消息回显值都是泄漏。**键名可以回显**（键名是 schema，不是内容）。
"""
from __future__ import annotations

import ast
import inspect

import pytest

from evaluation.characterbench.calibration.io.serialize_batches import (
    BATCH_BUNDLE_DIGEST_VERSION_V1,
    CALIBRATION_BATCH_VERSION_V1,
)
from evaluation.characterbench.calibration.io import decision_artifact
from evaluation.characterbench.calibration.io.decision_artifact import (
    DECISION_ARTIFACT_TOP_LEVEL_KEYS_V1,
    DECISION_SCHEMA_VERSION_V1,
    assert_decision_artifact_top_level_schema_v1,
)

#: 合成规模刻意避开 149（真实批次）**与 13**（PR3 合成规模）。
#: 149 挡的是「实现里偷偷硬编码真实批次大小」；13 挡的是跨文件复制粘贴 PR3 的 fixture
#: 后两边一起错还一起绿。合同 §8.2。
SYNTHETIC_TOTAL = 7
SYNTHETIC_COVERED = 3

#: 只作为**值**注入。键名回显是允许的，值回显不是。
LEAK_CANARY = "LEAK_CANARY_9f2c"


def canonical_payload(**overrides):
    payload = {
        "decision_schema_version": DECISION_SCHEMA_VERSION_V1,
        "calibration_batch_version": CALIBRATION_BATCH_VERSION_V1,
        "private_batch_bundle_sha256": "a" * 64,
        "batch_bundle_digest_version": BATCH_BUNDLE_DIGEST_VERSION_V1,
        "covers_full_batch": False,
        "covered_candidate_count": SYNTHETIC_COVERED,
        "batch_total_candidate_count": SYNTHETIC_TOTAL,
        "decisions": [],
    }
    payload.update(overrides)
    return payload


def test_canonical_payload_passes():
    assert assert_decision_artifact_top_level_schema_v1(canonical_payload()) is None


# ---------------------------------------------------------------------------
# 八个必填键
# ---------------------------------------------------------------------------

REQUIRED_KEYS = (
    "decision_schema_version",
    "calibration_batch_version",
    "private_batch_bundle_sha256",
    "batch_bundle_digest_version",
    "covers_full_batch",
    "covered_candidate_count",
    "batch_total_candidate_count",
    "decisions",
)


def test_required_key_table_matches_the_frozen_schema():
    """本文件的用例表与生产 schema 必须同源。

    表是手写的，schema 是冻结的；漏掉一个键时，缺失用例会静默少跑一条——而少跑的
    那条正好可能是唯一没被覆盖的。这条测试让两者脱节直接红。
    """
    assert set(REQUIRED_KEYS) == set(DECISION_ARTIFACT_TOP_LEVEL_KEYS_V1)
    assert len(REQUIRED_KEYS) == 8


@pytest.mark.parametrize("missing", REQUIRED_KEYS)
def test_every_required_key_deletion_is_red(missing):
    payload = canonical_payload()
    del payload[missing]
    with pytest.raises(ValueError) as excinfo:
        assert_decision_artifact_top_level_schema_v1(payload)
    # 诊断必须唯一指向缺的那个键，否则八条用例共用一句「schema 不符」时，
    # 一个只会数键个数的实现也能全绿。
    #
    # 断言渲染后的**缺失清单**而不是裸键名：诊断里含有文件名
    # `completed_decisions.json`，裸 `"decisions" in msg` 会被文件名满足——注入
    # E1-17（把诊断换成不点名任何键的通用串）时这条曾经照样绿，正是"两个不同
    # 实现在当前 fixture 上同解"那一族。
    assert f"['{missing}']" in str(excinfo.value)


def test_decisions_absence_is_not_an_empty_snapshot():
    """`decisions` 缺失 ≠ 合法的 0 条累计快照。

    与上面的参数化用例重复覆盖是有意的：这一条钉的是**语义**，防止有人在实现里写
    `payload.get("decisions", [])` 之后，回来把参数化表里的 `decisions` 删掉"修好"测试。
    """
    payload = canonical_payload()
    del payload["decisions"]
    with pytest.raises(ValueError) as excinfo:
        assert_decision_artifact_top_level_schema_v1(payload)
    # 同上：不能用裸 `match="decisions"`，文件名就能满足它。
    assert "['decisions']" in str(excinfo.value)


def test_unknown_top_level_key_is_red():
    with pytest.raises(ValueError, match="unexpected_field"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(unexpected_field=1)
        )


@pytest.mark.parametrize(
    "payload", [[], "x", 1, 1.5, None, True, ()],
    ids=["list", "str", "int", "float", "none", "bool", "tuple"],
)
def test_non_object_top_level_is_red(payload):
    with pytest.raises(ValueError):
        assert_decision_artifact_top_level_schema_v1(payload)


@pytest.mark.parametrize(
    "value", [{}, "", None, 0, ("a",)],
    ids=["dict", "str", "none", "int", "tuple"],
)
def test_decisions_must_be_a_list(value):
    # 同样避开裸 `match="decisions"`：钉住这道门禁自己的诊断，不是文件名。
    with pytest.raises(ValueError, match="decisions 必须是 list"):
        assert_decision_artifact_top_level_schema_v1(canonical_payload(decisions=value))


def test_empty_decisions_list_is_structurally_legal_at_this_layer():
    """0 条快照在**形状**上合法。

    它是否与 `covered_candidate_count` 自洽属摄入层（合同 §5），不在本层。写成显式
    用例，免得日后有人以为本层漏掉了这个检查而"补"上去——那会把跨字段判据提前到
    一个拿不到批次的层里。
    """
    assert assert_decision_artifact_top_level_schema_v1(
        canonical_payload(decisions=[], covered_candidate_count=0)
    ) is None


def test_top_level_key_order_is_not_a_constraint():
    """输入域不校验键序。谁复用 PR3 的 order-enforcing helper，这条就红。"""
    reordered = dict(reversed(list(canonical_payload().items())))
    assert tuple(reordered) != tuple(canonical_payload())
    assert assert_decision_artifact_top_level_schema_v1(reordered) is None


# ---------------------------------------------------------------------------
# 逐字段判据
# ---------------------------------------------------------------------------

def test_decision_schema_version_must_be_exactly_the_supported_version():
    """parser capability gate：未知版本 fail closed，不得按 v0.1 尝试解析。

    用 sentinel 而不是"改成别的合法值"——当前**只有一个**合法版本，任何"相等性
    证明"在这个 fixture 上与硬编码同解。合同 §1。
    """
    with pytest.raises(ValueError, match="decision_schema_version"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(decision_schema_version="a3_mc_completed_decisions_v9.9")
        )


@pytest.mark.parametrize("value", [None, 1, ["a3_mc_completed_decisions_v0.1"], ""])
def test_decision_schema_version_must_be_a_string(value):
    with pytest.raises(ValueError, match="decision_schema_version"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(decision_schema_version=value)
        )


def test_batch_bundle_digest_version_must_equal_the_frozen_constant():
    with pytest.raises(ValueError, match="batch_bundle_digest_version"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(batch_bundle_digest_version="batch_bundle_digest_v2")
        )


def test_calibration_batch_version_is_only_shape_checked_here():
    """与**批次**比对是摄入层的事（design §6.5:760），不是与模块常量比对。

    一个不同的批次版本串在本层必须通过——否则未来新批次版本会被这层错误拒掉，
    而真正该报错的地方（与批次不匹配）反而永远走不到。
    """
    assert assert_decision_artifact_top_level_schema_v1(
        canonical_payload(calibration_batch_version="a3_mc_batch_v0.2")
    ) is None


@pytest.mark.parametrize("value", [None, 1, "", []])
def test_calibration_batch_version_must_be_a_nonempty_string(value):
    with pytest.raises(ValueError, match="calibration_batch_version"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(calibration_batch_version=value)
        )


@pytest.mark.parametrize(
    "value",
    ["A" * 64, "a" * 63, "a" * 65, "g" * 64, "", None, 1, ["a" * 64]],
    ids=["uppercase", "short", "long", "non-hex", "empty", "none", "int", "list"],
)
def test_private_batch_bundle_sha256_must_be_64_lowercase_hex(value):
    with pytest.raises(ValueError, match="private_batch_bundle_sha256"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(private_batch_bundle_sha256=value)
        )


@pytest.mark.parametrize(
    "value", [0, 1, "true", "false", None, [], "True"],
    ids=["zero", "one", "str-true", "str-false", "none", "list", "cap-True"],
)
def test_covers_full_batch_must_be_a_real_bool(value):
    with pytest.raises(ValueError, match="covers_full_batch"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(covers_full_batch=value)
        )


COUNT_FIELDS = ("covered_candidate_count", "batch_total_candidate_count")


@pytest.mark.parametrize("field", COUNT_FIELDS)
@pytest.mark.parametrize(
    "value", [True, False, 1.0, "3", None, []],
    ids=["bool-true", "bool-false", "float", "str", "none", "list"],
)
def test_counts_must_be_int_with_bool_excluded(field, value):
    """`isinstance(True, int)` 是 True——用 `isinstance` 写的实现会放行 `True`。

    两个 bool 都要测：`False` 在数值上等于 0，一个只检查 `> 0` 的实现会拿 `False`
    当合法计数，而 `True` 会被当成 1。
    """
    with pytest.raises(ValueError, match=field):
        assert_decision_artifact_top_level_schema_v1(canonical_payload(**{field: value}))


def test_covered_candidate_count_must_not_be_negative():
    with pytest.raises(ValueError, match="covered_candidate_count"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(covered_candidate_count=-1)
        )


@pytest.mark.parametrize("value", [0, -1])
def test_batch_total_candidate_count_must_be_positive(value):
    """总数是 0 的批次不存在。`covered` 可以是 0（还没人审），`total` 不行。"""
    with pytest.raises(ValueError, match="batch_total_candidate_count"):
        assert_decision_artifact_top_level_schema_v1(
            canonical_payload(batch_total_candidate_count=value)
        )


# ---------------------------------------------------------------------------
# 数据边界与第二事实源
# ---------------------------------------------------------------------------

LEAKY_PAYLOADS = {
    "bad-schema-version": canonical_payload(decision_schema_version=LEAK_CANARY),
    # 这一项必须用 **list 包着** canary：裸 canary 是合法的非空字符串，本层不与
    # 模块常量比对（见 test_calibration_batch_version_is_only_shape_checked_here），
    # 根本不会抛错，用例会变成 DID NOT RAISE 而不是在测泄漏。
    "bad-batch-version": canonical_payload(calibration_batch_version=[LEAK_CANARY]),
    "bad-sha": canonical_payload(private_batch_bundle_sha256=LEAK_CANARY),
    "bad-digest-version": canonical_payload(batch_bundle_digest_version=LEAK_CANARY),
    "bad-bool": canonical_payload(covers_full_batch=LEAK_CANARY),
    "bad-count": canonical_payload(covered_candidate_count=LEAK_CANARY),
    "bad-total": canonical_payload(batch_total_candidate_count=LEAK_CANARY),
    "bad-decisions": canonical_payload(decisions=LEAK_CANARY),
    "non-object": LEAK_CANARY,
}


@pytest.mark.parametrize("name", sorted(LEAKY_PAYLOADS))
def test_error_messages_never_echo_values(name):
    """decision 文件带真实原文子串；回显值即泄漏。键名可以回显，值不行。"""
    with pytest.raises(ValueError) as excinfo:
        assert_decision_artifact_top_level_schema_v1(LEAKY_PAYLOADS[name])
    assert LEAK_CANARY not in str(excinfo.value)
    assert LEAK_CANARY not in repr(excinfo.value)


def test_module_does_not_restate_frozen_version_literals():
    """两个版本常量只能 import，不能在本模块重写字面量。

    复述一遍就是第二事实源：`serialize_batches` 改了、这里没改，两处各自漂移，
    而漂移出的失配会被解释成「输入文件版本不对」。
    """
    tree = ast.parse(inspect.getsource(decision_artifact))
    literals = {
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert CALIBRATION_BATCH_VERSION_V1 not in literals
    assert BATCH_BUNDLE_DIGEST_VERSION_V1 not in literals


def test_decision_schema_version_constant_is_defined_here():
    """反过来：`decision_schema_version` 的权威**就在**本模块，不是别处 import 来的。

    与上一条并置，证明「哪些常量该复用、哪些该由本层定义」是想清楚的分工，
    不是碰巧一个 import 了一个没 import。
    """
    tree = ast.parse(inspect.getsource(decision_artifact))
    literals = {
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert DECISION_SCHEMA_VERSION_V1 in literals
