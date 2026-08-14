"""selection group → batch 归属的生产 authority（`#24` PR4 RED-4D1-P0）。

## 为什么需要这一档

4D-1 要做 group/file consistency（design §6.5:789-800 的 `BATCH1_GROUPS` /
`BATCH2_GROUPS`）。但生产侧**没有**这两个集合——batch 归属是在七个组的构造点上各写
一次位置参数字面量（`build_calibration_set.py:198-228`），只有 design 的伪码里有划分。

摄入层若把七组划分写成字面量，就是又一个第二 authority：builder 一份、ingestion 一份，
中间没有东西把两者绑住。按 4B3-P0 已裁定的同一模式处理——

    常量提升为生产 authority；构造点字面量不动；builder 加生产自检；消费方只 import。

## 不能按组名前缀推导

`auto_control` 属于 batch2，但名字里**没有** `batch2_` 前缀。
`test_auto_control_belongs_to_batch2_despite_lacking_the_prefix` 是这条的可证伪形式：
任何"按前缀切"的实现都会在它上面红。这也是为什么必须有显式映射而不是一条规则。
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from evaluation.characterbench.calibration import build_calibration_set as build_module
from evaluation.characterbench.calibration.build_calibration_set import (
    SELECTION_GROUP_BATCH,
    SELECTION_GROUP_ORDER,
    assert_calibration_core_invariants,
    build_calibration_core,
)

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)


@pytest.fixture
def build(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


def test_the_mapping_covers_every_group_in_frozen_order():
    """键集合**与顺序**都等于 `SELECTION_GROUP_ORDER`。

    顺序一并冻结，是为了让"新增一组却忘了声明它属于哪个 batch"无处藏身。
    """
    assert tuple(SELECTION_GROUP_BATCH) == SELECTION_GROUP_ORDER
    assert len(SELECTION_GROUP_BATCH) == 7


def test_the_split_matches_the_frozen_design():
    """与 design §6.5:789-800 的 `BATCH1_GROUPS` / `BATCH2_GROUPS` 逐字一致。"""
    batch1 = {n for n, b in SELECTION_GROUP_BATCH.items() if b == "batch1"}
    batch2 = {n for n, b in SELECTION_GROUP_BATCH.items() if b == "batch2"}
    assert batch1 == {"batch1_context_dependent"}
    assert batch2 == {
        "batch2_persona_resolution_pending", "batch2_mr1", "batch2_mr2",
        "batch2_mr3", "batch2_mr4", "auto_control",
    }
    assert set(SELECTION_GROUP_BATCH.values()) == {"batch1", "batch2"}


def test_auto_control_belongs_to_batch2_despite_lacking_the_prefix():
    """**不能按组名前缀推导。**

    `auto_control` 属于 batch2，名字里却没有 `batch2_`。任何"按前缀切"的实现都会在这条
    上红——这正是必须有显式映射而不是一条规则的理由。
    """
    assert not "auto_control".startswith("batch2")
    assert SELECTION_GROUP_BATCH["auto_control"] == "batch2"


def test_the_constant_is_read_only():
    """authority 是事实，不是可改的全局。

    这条是注入 E4D1P0-5 逼出来的：把 `MappingProxyType` 换成裸 dict 后全部用例照样绿。
    模块级可变映射意味着任何 import 方都能在运行时改写 batch 归属，而下游的
    group/file consistency 会照着被改写的版本判定。
    """
    with pytest.raises(TypeError):
        SELECTION_GROUP_BATCH["auto_control"] = "batch1"


def test_the_mismatch_diagnostic_names_groups_not_candidates(build):
    """诊断只报组名——组名是 schema；候选内容是数据。

    这条是注入 E4D1P0-6 逼出来的：把诊断改成回显 `group.candidate_ids` 后全部用例
    照样绿，因为原有断言只匹配 "batch 归属" 这个词，被改写的消息里恰好也有它。
    """
    import dataclasses

    broken = tuple(
        dataclasses.replace(group, batch="batch2")
        if group.name == "batch1_context_dependent" else group
        for group in build.selection_groups
    )
    with pytest.raises(AssertionError) as excinfo:
        build_module._assert_group_batch_attribution(broken)
    message = str(excinfo.value)
    assert "batch1_context_dependent" in message          # 组名：允许且必需
    for group in build.selection_groups:                   # 候选 ID：一个都不许出现
        for candidate_id in group.candidate_ids:
            assert candidate_id not in message


def test_the_real_builder_output_agrees_with_the_constant(build):
    """三环绑定的第一环：真实 builder 产出的每个组的 `batch` 字段 == 生产常量。"""
    actual = {group.name: group.batch for group in build.selection_groups}
    assert actual == dict(SELECTION_GROUP_BATCH)


def test_the_self_check_runs_on_the_production_path(build, monkeypatch):
    """自检必须真的接在 `assert_calibration_core_invariants` 上。

    spy 包裹真实函数：摘掉生产调用后调用数归零，这条红——而不是靠"builder 恰好没写错"。
    """
    calls = []
    real = build_module._assert_group_batch_attribution

    def spy(groups):
        calls.append(len(groups))
        return real(groups)

    monkeypatch.setattr(build_module, "_assert_group_batch_attribution", spy)
    assert_calibration_core_invariants(build)
    assert calls == [7]


def test_the_self_check_rejects_a_mismatched_attribution(build):
    """把一个组的 batch 改错，自检必须转红。"""
    import dataclasses

    broken = tuple(
        dataclasses.replace(group, batch="batch2")
        if group.name == "batch1_context_dependent" else group
        for group in build.selection_groups
    )
    with pytest.raises(AssertionError, match="batch 归属"):
        build_module._assert_group_batch_attribution(broken)


def test_the_self_check_rejects_a_missing_or_extra_group(build):
    with pytest.raises(AssertionError):
        build_module._assert_group_batch_attribution(build.selection_groups[1:])


def _string_literal_collections(tree: ast.AST):
    """产出源码里每个「全字符串常量」的集合/元组/列表字面量与 dict 的键集合。

    dict 是 4D-1 加进来的：抄这份映射最自然的写法是 dict 字面量，而它是 `ast.Dict`，
    初版门禁只看 `ast.Set/Tuple/List`，**完全看不见**。门禁看不见的复述方式，等于没禁。
    """
    for node in ast.walk(tree):
        if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
            elements = node.elts
        elif isinstance(node, ast.Dict):
            elements = [k for k in node.keys if k is not None]
        else:
            continue
        if not elements or not all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) for e in elements
        ):
            continue
        yield frozenset(e.value for e in elements)


def test_only_one_production_module_declares_the_split():
    """七组划分只允许在 authority 模块 `build_calibration_set.py` 里声明。

    该模块自己被排除，因为 `SELECTION_GROUP_ORDER`、`SELECTION_GROUP_BATCH` 与
    `_SAMPLING_REASONS` 本来就都是全七组的字面量——门禁禁的是**别处再抄一份**。

    钉 AST 字面量，不是源码子串——诊断文本与注释里出现组名是正常的。
    未来摄入层若不 import 而自行列一份 batch1/batch2 集合（或整份 dict 映射），这条转红。

    三种复述形态都要盖住，缺一种就等于给出一条合法的绕行路径：

        {"batch2_mr1", ...}                         batch2 集合
        {"batch1_context_dependent"}                batch1 集合
        {"batch1_context_dependent": "batch1", ...} 整份映射（dict 键集合）
    """
    root = pathlib.Path(build_module.__file__).parent
    batch1_names = frozenset(n for n, b in SELECTION_GROUP_BATCH.items() if b == "batch1")
    batch2_names = frozenset(n for n, b in SELECTION_GROUP_BATCH.items() if b == "batch2")
    all_names = frozenset(SELECTION_GROUP_BATCH)
    banned = (batch1_names, batch2_names, all_names)

    offenders = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for names in _string_literal_collections(tree):
            if names in banned and path.name != pathlib.Path(build_module.__file__).name:
                offenders.append(path.name)
    assert offenders == [], f"batch 归属被复述于 {offenders}"
