"""`decisions[]` 元素的 exact wire（PR4 合同 §3.1，`#24` PR4 RED-2）。

## 本层只证 wire schema

恰好两个键：`mapping_candidate_id` + `annotation`。多一个键红，少一个键红，
元素不是 object 红。

**本层不做的事**，每一条都有正向控制钉住，防止判据往这里漂：

    annotation 内部 8 键          属后续嫁接档；在这里复制一遍就是第二份 PR2 schema
    annotation.decision 的取值    属 RED-3 terminal-state gate
    mapping_candidate_id 的格式   属 binding 档（`parse_mapping_candidate_id`）
    duplicate candidate ID        属集合/覆盖档，不是单 entry 的性质

## 格式良好的 pending 在本层必须**通过**

这是域分层最强的证明形式：同一个 `HumanAnnotation.pending().to_dict()`，

    RED-2 entry wire 层    PASS   （它的 wire 形状完全合法）
    RED-3 terminal 层      FAIL   （completed decision 域只收三种终态）

两档证据因此真正独立。若本层顺手把 pending 也拒了，RED-3 就再也无法证明自己
——它会靠上一层"顺便失败"，而那正是拆层红绿要防的。

## 机器字段：拒绝，不是忽略

`persona_id` / `batch` / `rule_output` / `source_occurrences` / `mapping_risk_tier` /
`character_name` 在 schema 上并不特殊——它们由同一条 exact-key 判据拒掉，**没有**
单独分支。显式列出它们是为了钉住实现没有偷偷写成：

    allowed = {"mapping_candidate_id", "annotation"}
    filtered = {k: v for k, v in entry.items() if k in allowed}

这种"未知字段过滤掉"的兼容式 parser——它会让 exact-key 检查永远通过。
`rule_output` / `source_occurrences` 一旦被忽略，「decision artifact 不得复制机器
authority」这条核心边界就在实现里消失了，而文件看起来还是被接受的。

不为它们造一个专属诊断分支：那个分支不改变接受/拒绝的行为，只改变措辞，
钉住它抓的是散文不是行为。

## 诊断钉结构化缺失/额外键，不钉裸 substring

RED-1 的 E1-17 已经吃过一次：通用诊断串里含文件名 `completed_decisions.json`，
裸 `match="decisions"` 被文件名满足，两条断言在被破坏的实现上照样绿。这里同样
断言渲染后的 `['annotation']` / `['rule_output']`，不断言裸键名。

条目下标必须进诊断（`decisions[2]`），否则一份几十条的文件报错后无从定位。
"""
from __future__ import annotations

import pytest

from evaluation.characterbench.calibration.schema import HumanAnnotation
from evaluation.characterbench.calibration.io.decision_artifact import (
    DECISION_ENTRY_KEYS_V1,
    assert_decision_entries_wire_v1,
    assert_decision_entry_wire_v1,
)

LEAK_CANARY = "LEAK_CANARY_9f2c"

#: 合成 candidate id。不使用真实 CharacterBench 角色名或候选 ID。
SYNTHETIC_ID = "synthetic-candidate-0001"


def valid_annotation():
    """格式良好的 pending —— PR2 域的合法初始态。

    刻意用 `pending()` 而不是一个终态：本层若把它拒了，RED-3 就失去独立性。
    """
    return HumanAnnotation.pending().to_dict()


def entry(**overrides):
    payload = {"mapping_candidate_id": SYNTHETIC_ID, "annotation": valid_annotation()}
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# 正向
# ---------------------------------------------------------------------------

def test_valid_entry_passes():
    assert assert_decision_entry_wire_v1(entry(), "decisions[0]") is None


def test_wellformed_pending_annotation_passes_the_wire_layer():
    """域分层的上半段：pending 的 **wire 形状**完全合法。

    下半段在 RED-3——同一个 entry 会被 terminal-state gate 拒绝。两条并置才证明
    这是 artifact domain 分层，而不是"pending 到处非法"。
    """
    payload = entry(annotation=HumanAnnotation.pending().to_dict())
    assert payload["annotation"]["decision"] == "pending"
    assert assert_decision_entry_wire_v1(payload, "decisions[0]") is None


def test_empty_decisions_list_passes():
    assert assert_decision_entries_wire_v1([]) is None


def test_multiple_entries_pass():
    assert assert_decision_entries_wire_v1([entry(), entry()]) is None


def test_annotation_internals_are_not_validated_at_this_layer():
    """正向控制：本层只看 `annotation` 是不是 object。

    谁在这里复制 PR2 的 8 键 schema，这条就红。annotation 的 parse / 嫁接 /
    `validate_calibration_record` 属后续专门一档——复制一遍等于第二份 schema，
    两份会各自漂移。
    """
    assert assert_decision_entry_wire_v1(entry(annotation={}), "decisions[0]") is None
    assert assert_decision_entry_wire_v1(
        entry(annotation={"not_a_real_annotation_key": 1}), "decisions[0]"
    ) is None


def test_candidate_id_format_is_not_validated_at_this_layer():
    """正向控制：本层只要求非空 str，不解析 candidate id 结构。

    格式校验属 binding 档（`parse_mapping_candidate_id`）。在这里提前拦，会让
    真正该报错的地方（与批次候选集合不匹配）永远走不到。
    """
    assert assert_decision_entry_wire_v1(
        entry(mapping_candidate_id="not-a-real-candidate-shape"), "decisions[0]"
    ) is None


def test_duplicate_ids_are_not_this_layers_business():
    """正向控制：同一 ID 出现两次在**本层**合法。

    重复是集合语义，属覆盖/摄入档（design §6.5:775）。exact-wire parser 一旦开始
    承担集合职责，两档就无法各自证明自己。
    """
    assert assert_decision_entries_wire_v1([entry(), entry()]) is None


# ---------------------------------------------------------------------------
# 元素形状
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value", [[], "x", 1, 1.5, None, True, ()],
    ids=["list", "str", "int", "float", "none", "bool", "tuple"],
)
def test_entry_must_be_an_object(value):
    with pytest.raises(ValueError, match="必须是 JSON object"):
        assert_decision_entry_wire_v1(value, "decisions[0]")


def test_entry_key_table_matches_the_frozen_schema():
    assert DECISION_ENTRY_KEYS_V1 == frozenset({"mapping_candidate_id", "annotation"})
    assert len(DECISION_ENTRY_KEYS_V1) == 2


@pytest.mark.parametrize("missing", sorted(("mapping_candidate_id", "annotation")))
def test_missing_entry_key_is_red(missing):
    payload = entry()
    del payload[missing]
    with pytest.raises(ValueError) as excinfo:
        assert_decision_entry_wire_v1(payload, "decisions[0]")
    # 结构化缺失清单，不是裸键名（RED-1 E1-17 的教训）。
    assert f"['{missing}']" in str(excinfo.value)


def test_unknown_entry_key_is_red():
    with pytest.raises(ValueError) as excinfo:
        assert_decision_entry_wire_v1(entry(some_unknown_field=1), "decisions[0]")
    assert "['some_unknown_field']" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 机器字段：拒绝而非忽略
# ---------------------------------------------------------------------------

#: 高风险代表。它们在 schema 上不特殊，列出来是为了钉住实现没有写成
#: `{k: v for k, v in entry.items() if k in allowed}`——那种过滤式 parser 会让
#: exact-key 检查永远通过，而机器 authority 的边界在实现里悄悄消失。
MACHINE_FIELDS = (
    "persona_id",
    "batch",
    "rule_output",
    "source_occurrences",
    "mapping_risk_tier",
    "character_name",
)


@pytest.mark.parametrize("field", MACHINE_FIELDS)
def test_machine_field_in_entry_is_rejected_not_ignored(field):
    """decision 文件不得携带第二份机器事实（合同 §1.1 / §3.1）。

    尤其 `rule_output` / `source_occurrences`：被忽略之后，一份携带被篡改机器事实
    的文件会"看起来被接受了"，而 `evidence_span` 对着被篡改的副本做子串校验必然
    通过——副本可以自己证明自己合法。
    """
    with pytest.raises(ValueError) as excinfo:
        assert_decision_entry_wire_v1(entry(**{field: "whatever"}), "decisions[0]")
    assert f"['{field}']" in str(excinfo.value)


def test_machine_field_table_covers_the_high_risk_representatives():
    """表与 docstring 里点名的两个最危险字段必须同步。"""
    assert {"rule_output", "source_occurrences"} <= set(MACHINE_FIELDS)
    assert len(MACHINE_FIELDS) == 6


# ---------------------------------------------------------------------------
# 字段类型
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value", [None, 1, [], {}, "", True],
    ids=["none", "int", "list", "dict", "empty", "bool"],
)
def test_mapping_candidate_id_must_be_a_nonempty_string(value):
    with pytest.raises(ValueError, match="mapping_candidate_id"):
        assert_decision_entry_wire_v1(entry(mapping_candidate_id=value), "decisions[0]")


@pytest.mark.parametrize(
    "value", [None, 1, [], "", "x", True],
    ids=["none", "int", "list", "empty-str", "str", "bool"],
)
def test_annotation_must_be_an_object(value):
    with pytest.raises(ValueError, match="annotation"):
        assert_decision_entry_wire_v1(entry(annotation=value), "decisions[0]")


# ---------------------------------------------------------------------------
# 列表遍历与定位
# ---------------------------------------------------------------------------

def test_entry_index_appears_in_the_diagnostic():
    """一份几十条的文件报错后必须能定位到条目。"""
    decisions = [entry(), entry(), entry(annotation=None)]
    with pytest.raises(ValueError) as excinfo:
        assert_decision_entries_wire_v1(decisions)
    assert "decisions[2]" in str(excinfo.value)
    assert "decisions[0]" not in str(excinfo.value)


def test_entries_helper_rejects_a_non_list():
    with pytest.raises(ValueError):
        assert_decision_entries_wire_v1({"mapping_candidate_id": SYNTHETIC_ID})


# ---------------------------------------------------------------------------
# 数据边界
# ---------------------------------------------------------------------------

LEAKY_ENTRIES = {
    "entry-not-object": LEAK_CANARY,
    "bad-candidate-id": entry(mapping_candidate_id=[LEAK_CANARY]),
    "bad-annotation": entry(annotation=LEAK_CANARY),
    "unknown-key-value": entry(some_unknown_field=LEAK_CANARY),
    "machine-field-value": entry(rule_output=LEAK_CANARY),
}


@pytest.mark.parametrize("name", sorted(LEAKY_ENTRIES))
def test_entry_diagnostics_never_echo_values(name):
    """decision 文件带 `evidence.evidence_span`——真实原文精确子串，回显值即泄漏。"""
    with pytest.raises(ValueError) as excinfo:
        assert_decision_entry_wire_v1(LEAKY_ENTRIES[name], "decisions[0]")
    assert LEAK_CANARY not in str(excinfo.value)
    assert LEAK_CANARY not in repr(excinfo.value)
