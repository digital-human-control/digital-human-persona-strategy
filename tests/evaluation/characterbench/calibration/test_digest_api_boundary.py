"""`candidate_id_digest_v1` 的接口能力边界（`#37` §14 第 32 条，`#24` A14-32）。

## §14 回填时查出的缺口

原话是「`candidate_id_digest_v1()` 只调用 `parse_mapping_candidate_id()`，**不接收也
不需要** `record_persona_id`」。

前半有 spy 证明（`test_candidate_id_digest.py::test_shape_parser_is_the_production_one`）。
后半**当时没有任何断言**。spy 只能证明「当前实现运行时没用第二个参数」，下面这个错误
API 仍会让全部现有测试保持绿：

    def candidate_id_digest_v1(candidate_ids, record_persona_id=None):
        ...                       # 内部不用它

而合同冻结的恰恰是**能力边界**：这个函数不该有接收 persona 身份的能力。多一个可选参数
就意味着调用方可以传，而「传了会怎样」将来只能靠实现者记得。

## 为什么这条值得单独存在

`candidate_id_digest_v1` 是集合身份原语——它只该知道「一组 candidate ID」。绑定校验
（ID 是否属于某个 persona）是**另一层**的职责，`validate_mapping_candidate_binding()`
负责，而 `test_candidate_id_contract.py::test_layers_are_not_the_same_function` 已经把
两层的分离钉住。让摘要原语也能收 persona，等于给分层留一个随时可以退化的入口。

## 冻结能力，不冻结命名

下面不断言参数**叫什么**——那是实现细节，改名不违反任何合同。断言的是：

    只有一个必需输入
    没有第二个位置参数
    没有任何关键字入口（含 `record_persona_id`）
    没有 *args / **kwargs
"""
from __future__ import annotations

import inspect

import pytest

from evaluation.characterbench.calibration.candidate_identity import (
    candidate_id_digest_v1,
)

SIGNATURE = inspect.signature(candidate_id_digest_v1)
PARAMETERS = list(SIGNATURE.parameters.values())

#: `#37` §14 点名的那个参数。测试侧字面量。
FORBIDDEN_KEYWORD = "record_persona_id"


def test_the_function_takes_exactly_one_input():
    assert len(PARAMETERS) == 1, f"实际签名 {SIGNATURE}"


def test_there_is_no_second_positional_slot():
    """`f(ids, persona)` 必须直接 TypeError。

    行为断言而不是只看签名：签名可能被 `functools.wraps` 之类的包装掩盖。
    """
    with pytest.raises(TypeError):
        candidate_id_digest_v1([], "persona_test_000001")


def test_the_forbidden_keyword_is_not_accepted():
    """`#37` §14 逐字点名的那一个。"""
    assert FORBIDDEN_KEYWORD not in SIGNATURE.parameters
    with pytest.raises(TypeError):
        candidate_id_digest_v1([], **{FORBIDDEN_KEYWORD: "persona_test_000001"})


def test_no_var_positional_or_var_keyword():
    """`*args` / `**kwargs` 会让上面两条行为断言全部失效——那时任何参数都收得下。"""
    kinds = {parameter.kind for parameter in PARAMETERS}
    assert inspect.Parameter.VAR_POSITIONAL not in kinds
    assert inspect.Parameter.VAR_KEYWORD not in kinds


def test_the_single_input_is_required():
    """无默认值：没有「不传就退化成空集」这条静默路径。"""
    assert PARAMETERS[0].default is inspect.Parameter.empty


def test_any_unexpected_keyword_is_rejected():
    """不只挡 `record_persona_id` 一个名字。

    只钉那一个名字时，改叫 `persona_id` / `owner_persona` 就能绕开；而合同要的是
    「这个原语不接收 persona 身份」，不是「不接收这五个字」。
    """
    for name in ("persona_id", "owner_persona", "record_persona", "anything"):
        with pytest.raises(TypeError):
            candidate_id_digest_v1([], **{name: "x"})


def test_the_normal_call_still_works():
    """上面全是拒绝断言；没有这条，把函数整个删掉也能让它们全绿。"""
    assert len(candidate_id_digest_v1([])) == 64
