"""摄入层的三方 batch 一致性（`#24` PR4 RED-4D-1）。

## 三份信息，三种错误来源

    F  文件/解析结果的 batch_id            —— 组被放进了哪个文件
    A  SELECTION_GROUP_BATCH[group]       —— 组**应当**属于哪个文件（冻结 authority）
    R  calibration_record.batch           —— 记录自报属于哪个批次

4B-3 的正向控制证明 reader 不判这件事，4C 的正向控制证明 authority index 也不判。
摄入层是第一个同时握有这三份信息、**因而第一个有资格判**的位置。

## 为什么 `R == A` 单独写、却不可能单独变红

`A == F` ∧ `R == F` 在数学上蕴含 `R == A`——**不存在任何输入能让第三条单独触发**。
它照样写进生产，理由与 `batch_reader` 保留 `record_count` 重复校验相同：三条构成一个
三角，任意删掉一条，剩下两条仍能兜住。但必须说清楚——

    test_record_batch_and_group_authority_are_also_compared_directly
        是**接线证据**（删掉另两条之一时它兜住），不是性质证据。

把它当成"又一条独立性质"记进验收，就是 `#37` §14 第 30/31 项那种过度概括。

## design §6.5:806-818 的伪码不照抄

    allowed = BATCH1_GROUPS if batch_payload["batch_id"] == "batch1" else BATCH2_GROUPS

`batch_id` 是 `batch3` 时走 else 分支，被**静默当成 batch2**。直接查
`SELECTION_GROUP_BATCH[group]` 再比等号没有这个隐式默认，也不需要第二层集合 authority。
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from evaluation.characterbench.calibration import build_calibration_set as build_module
from evaluation.characterbench.calibration.build_calibration_set import (
    SELECTION_GROUP_BATCH,
)
from evaluation.characterbench.calibration.io import ingestion
from evaluation.characterbench.calibration.io.candidate_authority import (
    build_candidate_authority_index,
)
from evaluation.characterbench.calibration.io.ingestion import (
    IngestionConsistencyError,
    assert_group_batch_consistency,
)
from evaluation.characterbench.calibration.schema import (
    AnnotationDecision,
    HumanAnnotation,
)
from evaluation.characterbench.calibration.validation import validate_calibration_record
from evaluation.characterbench.wire_decode import WireDecodeError

from tests.evaluation.characterbench.calibration.test_candidate_authority_index import (
    CID_A,
    CID_B,
    batch,
    mismatched_binding_record,
    record,
)

EMPTY1 = ("batch1", [])
EMPTY2 = ("batch2", [])


def index_of(*specs):
    """`(batch_id, [(group, record), ...])` → 真实 4C authority index。

    刻意走真实的 `build_candidate_authority_index`，不手搓一个 dict：4D-1 的输入合同
    就是 4C 的产出，手搓会让"4C 产出能被 4D-1 消费"这件事失去证明。
    """
    return build_candidate_authority_index(*(batch(bid, pairs) for bid, pairs in specs))


def entry_in(batch_id: str, group: str, record_batch: str, candidate_id: str = CID_A):
    """一条 envelope 的三方取值可以逐个独立设定——这正是本档要拆开钉的三个来源。"""
    return index_of(
        (batch_id, [(group, record(candidate_id, batch=record_batch))]),
    )


# ---------------------------------------------------------------------------
# 正向：三方一致
# ---------------------------------------------------------------------------

def test_batch1_group_record_and_file_all_agree():
    """R4D1-1。"""
    assert_group_batch_consistency(
        entry_in("batch1", "batch1_context_dependent", "batch1"), where="probe",
    )


def test_batch2_group_record_and_file_all_agree():
    """R4D1-2。"""
    assert_group_batch_consistency(
        entry_in("batch2", "batch2_mr1", "batch2"), where="probe",
    )


def test_auto_control_passes_in_batch2_despite_lacking_the_prefix():
    """R4D1-3。**不能按前缀推导**的现实反例。

    `auto_control` 属于 batch2，名字里却没有 `batch2_` 前缀。任何"按前缀切"的实现都会
    在这条上把一份完全合法的批次判成非法——过严同样是错。
    """
    assert not "auto_control".startswith("batch2")
    assert_group_batch_consistency(
        entry_in("batch2", "auto_control", "batch2"), where="probe",
    )


@pytest.mark.parametrize("group,expected_batch", sorted(SELECTION_GROUP_BATCH.items()))
def test_every_frozen_group_passes_in_its_own_file(group, expected_batch):
    """七个组逐个在自己的文件里通过——正向面必须是全覆盖，不是抽两个代表。"""
    assert_group_batch_consistency(
        entry_in(expected_batch, group, expected_batch), where="probe",
    )


def test_both_files_are_checked_not_just_the_first():
    """batch1 全对、batch2 有错——只检查第一个文件的实现会绿。"""
    bad = index_of(
        ("batch1", [("batch1_context_dependent", record(CID_A))]),
        ("batch2", [("batch1_context_dependent", record(CID_B, batch="batch2"))]),
    )
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(bad, where="probe")


# ---------------------------------------------------------------------------
# 反向：三种错误来源各自钉一条
# ---------------------------------------------------------------------------

def test_a_batch1_group_placed_in_the_batch2_file_is_red():
    """R4D1-4：组放错文件（A ≠ F）。record 自报与文件一致，只有组归属不对。"""
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch2", "batch1_context_dependent", "batch2"), where="probe",
        )


def test_a_batch2_group_placed_in_the_batch1_file_is_red():
    """R4D1-5：反方向的同一种错误。"""
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch1", "batch2_mr3", "batch1"), where="probe",
        )


def test_a_wrong_record_batch_is_red_even_when_group_and_file_agree():
    """R4D1-6：group/file 正确，record 自报错（R ≠ F）。

    只比较 `authority[group] == file` 的实现会绿——那正是 design 伪码第一条断言的范围。
    """
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch2", "auto_control", "batch1"), where="probe",
        )


def test_a_wrong_file_is_red_even_when_record_batch_matches_the_group():
    """R4D1-7：R 与 A 一致，但整份文件放错了。

    `auto_control` + `record.batch=batch2` 自洽，却出现在 batch1 文件里。只比较
    `record.batch == authority[group]` 的实现会绿。
    """
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch1", "auto_control", "batch2"), where="probe",
        )


def test_a_disagreeing_authority_is_red_even_when_file_and_record_agree(monkeypatch):
    """R4D1-8：F == R，但 authority 不同意。

    真实 authority 是冻结常量，这种输入**在生产常量下构造不出来**——只能改 authority。
    因此这条同时是本档最强的接线证据：实现若抄了一份本地映射，patch 不到它，这条转绿。
    """
    monkeypatch.setattr(
        ingestion, "SELECTION_GROUP_BATCH",
        {**SELECTION_GROUP_BATCH, "batch1_context_dependent": "batch2"},
    )
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch1", "batch1_context_dependent", "batch1"), where="probe",
        )


def test_record_batch_and_group_authority_are_also_compared_directly():
    """`R == A` 这一条**在生产里存在**，但它不可能单独变红。

    `A == F` ∧ `R == F` 蕴含 `R == A`。本条只能证明源码里那条比较确实在（AST 结构门禁），
    证明不了它有独立的判别力——见模块 docstring。**这是接线证据，不是性质证据。**
    """
    source = pathlib.Path(ingestion.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    compares = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.NotEq)
    ]
    assert len(compares) >= 3, "三方比较缺项——三角少一条边就不再能兜住另一条被删的检查"


# ---------------------------------------------------------------------------
# unknown selection_group：本档才第一次有资格判
# ---------------------------------------------------------------------------

def test_an_unknown_selection_group_is_red():
    """4B-3 只要求它是 str，4C 只保存它。本档是第一个有资格判它的位置。"""
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch1", "batch1_context_dependent_v2", "batch1"), where="probe",
        )


def test_an_unknown_group_is_not_defaulted_to_any_batch():
    """未知组不得按"文件说了算"或"记录说了算"放行。

    这条输入的 F 与 R 完全一致，只有组名不在冻结名单里——任何"查不到就跳过"或
    "查不到就用文件的 batch"的实现都会绿。
    """
    for batch_id in ("batch1", "batch2"):
        with pytest.raises(IngestionConsistencyError):
            assert_group_batch_consistency(
                entry_in(batch_id, "auto_control_v2", batch_id), where="probe",
            )


def test_an_empty_selection_group_is_red():
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch1", "", "batch1"), where="probe",
        )


# ---------------------------------------------------------------------------
# authority 接线：不得抄一份
# ---------------------------------------------------------------------------

def test_the_module_uses_the_production_authority_object_itself():
    """同一个对象，不是内容相等的副本。"""
    assert ingestion.SELECTION_GROUP_BATCH is build_module.SELECTION_GROUP_BATCH


def test_patching_the_authority_changes_the_verdict_in_both_directions(monkeypatch):
    """把 authority 改掉，原本红的转绿——证明判断真的走那份映射。

    只证明"改了会红"不够：一个恰好也会红的硬编码实现同样能满足它。必须同时证明
    **改了会绿**，才排除掉本地副本。
    """
    with pytest.raises(IngestionConsistencyError):
        assert_group_batch_consistency(
            entry_in("batch2", "batch1_context_dependent", "batch2"), where="probe",
        )
    monkeypatch.setattr(
        ingestion, "SELECTION_GROUP_BATCH",
        {**SELECTION_GROUP_BATCH, "batch1_context_dependent": "batch2"},
    )
    assert_group_batch_consistency(
        entry_in("batch2", "batch1_context_dependent", "batch2"), where="probe",
    )


# ---------------------------------------------------------------------------
# 职责边界的过严正向控制
# ---------------------------------------------------------------------------

def test_a_pending_annotation_passes():
    """本档不碰 annotation。`pending` 在私有批次里是常态。"""
    assert_group_batch_consistency(
        entry_in("batch1", "batch1_context_dependent", "batch1"), where="probe",
    )


def test_a_business_invalid_record_passes():
    """`human_confirmed` 且人工字段全为 null——业务非法，但三方 batch 一致。

    4D-1 顺手跑 validator，4D-2 就无法各自证明自己；而且业务校验必须在 graft **之后**
    才有意义，此刻 annotation 还是批次里那份 `pending`。
    """
    invalid = record(CID_A, annotation=HumanAnnotation(
        AnnotationDecision.HUMAN_CONFIRMED, None, None, None, None, None, None, None,
    ))
    assert validate_calibration_record(invalid) != []        # 第三层确实会拒它
    assert_group_batch_consistency(
        index_of(("batch1", [("batch1_context_dependent", invalid)]), EMPTY2),
        where="probe",
    )


def test_candidate_binding_validation_is_not_wired_here():
    """**`#68` 的边界**：candidate ID 内嵌 persona 与顶层 `persona_id` 不一致仍应通过。

    `#68` B2-C 后命题不变，只是被测形态改由 `mismatched_binding_record()` 篡改产生——
    绑定校验已统一接在 `CalibrationRecord.__post_init__`，不一致的记录不再构造得出来。
    本层依然只判 group/batch 归属，不判绑定。
    """
    mismatched = mismatched_binding_record(CID_A, persona_id="persona_auth_00aa02")
    assert mismatched.mapping_candidate_id.split(":")[1] != mismatched.persona_id
    assert_group_batch_consistency(
        index_of(("batch1", [("batch1_context_dependent", mismatched)]), EMPTY2),
        where="probe",
    )


def test_counts_and_coverage_are_not_judged_here():
    """空批次通过——`record_count` / `covers_full_batch` / pending 归零都不属本档。"""
    assert_group_batch_consistency(index_of(EMPTY1, EMPTY2), where="probe")


def test_the_function_returns_nothing():
    """断言型函数不返回"清洗过的"索引——下游继续用同一个 4C 索引。

    返回一份新对象会制造第二个 authority：调用方随后要回答"该信哪一个"。
    """
    assert assert_group_batch_consistency(
        entry_in("batch1", "batch1_context_dependent", "batch1"), where="probe",
    ) is None


# ---------------------------------------------------------------------------
# 输入面与诊断
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [b"{}", "batch1.json", None, [], {"cid": object()}])
def test_only_a_4c_authority_index_is_accepted(bad):
    with pytest.raises((IngestionConsistencyError, WireDecodeError, TypeError)):
        assert_group_batch_consistency(bad, where="probe")


def test_the_mismatch_diagnostic_names_the_group_and_the_file():
    """已知组名是 schema，可以报——而且必须报，否则诊断没有定位能力。

    正面断言组名出现，而不是只 `match=` 一个泛词：E4D1P0-6 的教训是泛词会被改写后的
    消息碰巧满足。
    """
    with pytest.raises(IngestionConsistencyError) as excinfo:
        assert_group_batch_consistency(
            entry_in("batch2", "batch1_context_dependent", "batch2"), where="probe",
        )
    message = str(excinfo.value)
    assert "batch1_context_dependent" in message
    assert "batch2" in message
    assert "probe" in message


def test_diagnostics_never_echo_candidate_content():
    """候选 ID、persona、角色名一个都不许出现。"""
    for args in (
        ("batch2", "batch1_context_dependent", "batch2"),
        ("batch2", "auto_control", "batch1"),
        ("batch1", "unknown_group_probe", "batch1"),
    ):
        with pytest.raises(IngestionConsistencyError) as excinfo:
            assert_group_batch_consistency(entry_in(*args), where="probe")
        message = str(excinfo.value)
        assert CID_A not in message
        assert "persona_auth_00aa01" not in message
        assert "合成角色" not in message


def test_the_unknown_group_diagnostic_does_not_echo_the_unknown_value():
    """**未知组名不是 schema，是文件里的任意数据。**

    已知组名可以报，因为它已被证明属于冻结的七个之一；未知的那个字符串没有这层保证，
    一份被污染的批次可以把角色名写进 `selection_group`，回显就是泄漏面。
    """
    leaky = "LEAK_CANARY_9f2c_不该出现在诊断里"
    with pytest.raises(IngestionConsistencyError) as excinfo:
        assert_group_batch_consistency(
            entry_in("batch1", leaky, "batch1"), where="probe",
        )
    message = str(excinfo.value)
    assert leaky not in message
    assert "LEAK_CANARY" not in message
    assert "selection_group" in message          # 键名可以报，值不行


def test_the_error_category_is_distinct_from_wire_decoding():
    """摄入语义失败与 wire 解码失败必须分得开——否则分层红绿无从判定归属。"""
    assert issubclass(IngestionConsistencyError, ValueError)
    assert not issubclass(IngestionConsistencyError, WireDecodeError)
    assert not issubclass(WireDecodeError, IngestionConsistencyError)
