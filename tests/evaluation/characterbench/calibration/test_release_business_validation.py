"""`#68` B2-D：release 路径逐条执行完整业务 validator 的**接线**。

本文件钉的命题是接线，不是 validator 自身的正确性——后者由 `test_validation.py` 等档
用生产 validator 单独承担，且那些性质证据**在 B2-D 之前就已经存在**。`#67` 抓到的第
33 项教训正是：callee 单测证明不了 production wiring，两者缺一不可。

    普遍命题 = property evidence（已有） + wiring evidence（本档新增）

## 三层各自回答什么

    构造 / identity      validate_mapping_candidate_binding()
                         这条记录自己的 candidate / persona 身份是否自洽
    core current-state   assert_calibration_core_invariants()
                         当前整份 build 的结构、顺序、identity 不变量是否成立
    release business     require_valid_calibration_record()      ← 本档
                         当前每条记录的 annotation / evidence / decision 矩阵是否业务合法

判据是**非法状态能不能被正常构造出来**：B2-C 的非法状态原则上不该存在一个正常构造出的
record（身份不自洽的记录根本不该被造出来）；B2-D 的非法状态**可以**是结构完全合法的
`CalibrationRecord`，只是业务上不合法。这类记录不能依赖构造或 core 不变量拒绝；在
release preparation 路径上必须由独立 business-state gate 在 payload 装配前 fail closed。

所以本档的反例不需要 `object.__setattr__`：`dataclasses.replace()` 就能造出
`decision=pending` 且 `note` 非 null 的记录，它通过构造门禁、通过 core 不变量，
只被完整业务 validator 拒绝。

「失败是 B2-D 自己承重、不是被上游顺手拒掉」由两件事合起来证明，而不是每条用例各自
重复一遍 core assertion：`test_the_business_invalid_record_is_structurally_legal`
独立证明该合成形态通过构造与 core gate；release 负向用例进一步要求
`CalibrationValidationError`（`ValueError` 子类），而 core gate 一律以 `AssertionError`
拒绝，因此上游 core 的拒绝**不能**冒充 B2-D 的拒绝证据。
"""

from __future__ import annotations

import copy
import dataclasses

import pytest

from evaluation.characterbench.calibration import validation as validation_module
from evaluation.characterbench.calibration.build_calibration_set import (
    CalibrationCoreBuild,
    assert_calibration_core_invariants,
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import prepare_release
from evaluation.characterbench.calibration.validation import CalibrationValidationError
from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)


@pytest.fixture
def make_build(make_candidate, monkeypatch):
    """每次全新对象图，且 deepcopy —— 与 B2-A / B2-C 同形。

    `synthetic_context()` 的候选里 `source_occurrences` 取自模块级共享夹具，不 deepcopy
    时本档的污染会毒化其他文件的用例。
    """
    def factory() -> CalibrationCoreBuild:
        patch_context(monkeypatch, copy.deepcopy(synthetic_context(make_candidate)))
        return build_calibration_core([])

    return factory


def business_invalid(build: CalibrationCoreBuild) -> CalibrationCoreBuild:
    """把 `all_records` 的**最后一条**换成结构合法、业务非法的记录。

    刻意污染最后一条而不是第一条：只测第一条时，
    `require_valid_calibration_record(build.all_records[0])` 这种只验一条的错误实现
    照样全绿，用例就证明不了「逐条执行全部当前记录」。

    非法性来自 `pending` 矩阵——`validate_calibration_record()` 要求 `decision=pending`
    时七个人工字段全为 null。`HumanAnnotation` 没有 `__post_init__`，
    `CalibrationRecord.__post_init__` 也不看 annotation 业务矩阵，所以这条记录能被
    `dataclasses.replace()` 正常构造出来，不需要任何低层篡改。
    """
    records = list(build.batch2_records)
    original = records[-1]
    records[-1] = dataclasses.replace(
        original, annotation=dataclasses.replace(original.annotation, note="synthetic-note"),
    )
    return dataclasses.replace(build, batch2_records=tuple(records))


# ---------------------------------------------------------------------------
# D1 前提：非法状态结构合法，且 core gate 放行
# ---------------------------------------------------------------------------

def test_the_business_invalid_record_is_structurally_legal(make_build):
    """反例的**可证伪前提**：它必须能被正常构造，且通过 core 不变量。

    这条不成立时，后面所有负向用例都可能是被 C1 / C2 顺手拒掉的，证明不了 B2-D 承重。
    """
    build = business_invalid(make_build())
    tampered = build.all_records[-1]

    assert tampered.annotation.note == "synthetic-note"
    assert assert_calibration_core_invariants(build) is None
    assert validation_module.validate_calibration_record(tampered), "反例并非业务非法"


# ---------------------------------------------------------------------------
# D2 主命题：release 对业务非法的**非首条**记录 fail closed
# ---------------------------------------------------------------------------

def test_release_rejects_a_business_invalid_record(make_build):
    """用生产入口而不是直接调 validator —— 本档要证的就是 production wiring。"""
    build = business_invalid(make_build())
    with pytest.raises(CalibrationValidationError):
        prepare_release.prepare_release_artifacts(build, PIPELINE_METADATA)


def test_the_rejected_record_is_not_the_first_one(make_build):
    """把「非首条」这件事本身钉成断言，而不是只写在夹具注释里。

    夹具将来若被改成污染第一条，本条立刻转红——否则 `all_records[0]` 那种只验一条的
    错误实现会重新变得无法证伪。
    """
    build = business_invalid(make_build())
    assert len(build.all_records) > 1
    assert not validation_module.validate_calibration_record(build.all_records[0])
    assert validation_module.validate_calibration_record(build.all_records[-1])


# ---------------------------------------------------------------------------
# D3 单一权威 + 逐条枚举
# ---------------------------------------------------------------------------

def test_release_uses_the_same_validation_authority():
    """release 侧用的是**同一个函数对象**，不是另写一份业务判断。

    身份相等证明 release 当前使用的 `require_valid_calibration_record` 就是 validation
    模块中的同一函数对象；结合逐记录 spy，证明所有成功经过 release gate 的当前记录都进入
    该 authority。

    本测试**不**声称机械禁止将来额外增加其他业务判断：有人先写一个本地
    `_extra_business_check()`、再照常调用原 `require_valid_calibration_record()`，
    身份断言与 spy 都可能继续绿，但业务规则已经多了一份。当前 production diff 中
    未复制任何业务规则——这是本轮的实测事实，不是本测试提供的机械保证。
    """
    assert (
        prepare_release.require_valid_calibration_record
        is validation_module.require_valid_calibration_record
    )


def test_every_current_record_is_handed_to_the_authority(make_build, monkeypatch):
    """顺序、数量、**对象身份**逐一相同。

    按身份 `is` 断言而不是 `==`：dataclass 的 `==` 是逐字段比较，构造出几个等值副本
    同样能通过，那证明不了「当前这些记录本身」都过了门禁。
    """
    build = make_build()
    seen: list[object] = []
    real = validation_module.require_valid_calibration_record

    def spy(record):
        seen.append(record)
        return real(record)

    monkeypatch.setattr(prepare_release, "require_valid_calibration_record", spy)
    prepare_release.prepare_release_artifacts(build, PIPELINE_METADATA)

    assert len(seen) == len(build.all_records)
    assert all(actual is expected for actual, expected in zip(seen, build.all_records))


# ---------------------------------------------------------------------------
# D4 fail-stop：业务校验失败时不得已经装配 payload
# ---------------------------------------------------------------------------

def test_no_payload_is_assembled_before_the_business_gate(make_build, monkeypatch):
    """与 B2-A M4 / B2-C 同形：不是「最终某处会发现」，而是产出任何 payload 之前截断。"""
    calls: list[str] = []
    real = prepare_release.build_private_batch_payloads_v1

    def spy(*args, **kwargs):
        calls.append("build_private_batch_payloads_v1")
        return real(*args, **kwargs)

    monkeypatch.setattr(prepare_release, "build_private_batch_payloads_v1", spy)

    build = business_invalid(make_build())
    with pytest.raises(CalibrationValidationError):
        prepare_release.prepare_release_artifacts(build, PIPELINE_METADATA)
    assert calls == [], "业务非法的 build 在门禁之前就进入了 payload 装配"


# ---------------------------------------------------------------------------
# D5 正向控制
# ---------------------------------------------------------------------------

def test_a_legal_pending_build_still_prepares(make_build):
    """新增门禁没有把合法的 pending build 一并拒掉。

    PR3 的正常产物全是 `decision=pending`，这条不成立就等于门禁挡住了唯一的真实用法。
    """
    artifacts = prepare_release.prepare_release_artifacts(make_build(), PIPELINE_METADATA)
    assert len(artifacts.artifacts) == 4
