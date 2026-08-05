"""A3 输入门禁：按 A1 落盘的 mapping_eligibility 决定哪些记录可以进入映射。

为什么单独一个模块（#39）：A1 会对每条记录算出 quality_status，并把全部 250 条
（含 exclude）写进 all_processed_records.json，而 A3 的 map_dataset() 从不读它。
这不是某个数据文件的特例，是 A1→A3 之间的接口断口——A1 的质量判断对 A3 不产生
任何约束力。把 attribute_consistency_human_test.json 喂进当年的流程，A1 判定
250/250 为 exclude，A3 依然产出 1393 个候选和完整 MR 分布：一份看起来正常、实则
来自被判定不可用输入的产物。

门禁读的是 mapping_eligibility，**不读 quality_status**。两者刻意分开：
quality_status 混合了"能不能作为评测样本"和"profile 能不能抽取人设事实"两件事，
一条 missing_reference_answer 的记录 profile 可能完好无损、完全可映射。拿
quality_status 当门禁会在 attribute-human adapter 落地后误伤一批可用记录。

reason 枚举从 A1 侧导入而不是在这里重列一遍：两处各写一份，改一处漏一处就是
静默分叉——A1 新增一个 blocker，A3 会把它判成"未知 reason"直接炸掉，或者更糟，
两边对同一个词的含义慢慢漂开。单一定义处让这件事不可能发生。
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_REASONS,
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
)

# A3 侧门禁的消费与校验行为版本，与记录内的 a1_mapping_eligibility_v0.1（字段
# schema）职责不同：字段结构没变但校验口径变了，该升的是这个，不是那个。
MAPPING_ELIGIBILITY_GATE_VERSION = "a3_in_v1"

_VALID_STATUSES = frozenset({"eligible", "ineligible"})
_VALID_REASONS = frozenset(MAPPING_ELIGIBILITY_REASONS)


class MappingEligibilityContractError(ValueError):
    """A1→A3 的 mapping_eligibility 合同被违反。

    一律 fail-fast，不做任何"缺失即放行"的兜底：#39 修的就是"上游判断没有被
    可靠消费"，如果字段缺失时默认 eligible，等于把同一个缺陷换个位置重建。
    """


def _fail(position: int, detail: str) -> None:
    """position 是记录在输入数组里的下标，不是 record_uid。

    它定位的是"第几个数组元素"，不携带角色名、正文或任何稳定记录身份，因此
    可以进异常消息——没有它，250 条记录里出一条违约就只能靠二分查找。
    """
    raise MappingEligibilityContractError(
        f"输入记录 #{position} 的 mapping_eligibility 不符合合同：{detail}"
    )


def validate_mapping_eligibility(record: dict[str, Any], position: int) -> dict[str, Any]:
    """校验单条记录的 mapping_eligibility，返回该块本身。违约即抛。"""
    metadata = record.get("processing_metadata")
    if not isinstance(metadata, dict):
        _fail(position, "缺少 processing_metadata")

    block = metadata.get("mapping_eligibility")
    if block is None:
        _fail(position, "缺少 mapping_eligibility 字段")
    if not isinstance(block, dict):
        _fail(position, f"mapping_eligibility 必须是对象，实际是 {type(block).__name__}")

    schema_version = block.get("schema_version")
    if schema_version != MAPPING_ELIGIBILITY_SCHEMA_VERSION:
        _fail(position, f"未知 schema_version={schema_version!r}")

    status = block.get("status")
    if status not in _VALID_STATUSES:
        _fail(position, f"未知 status={status!r}")

    reasons = block.get("reasons")
    if not isinstance(reasons, list) or any(not isinstance(r, str) for r in reasons):
        _fail(position, "reasons 必须是字符串数组")

    unknown = [r for r in reasons if r not in _VALID_REASONS]
    if unknown:
        _fail(position, f"未知 reason：{sorted(set(unknown))}")

    if len(set(reasons)) != len(reasons):
        duplicated = sorted({r for r in reasons if reasons.count(r) > 1})
        _fail(position, f"reasons 存在重复项：{duplicated}")

    # 顺序也是合同的一部分。生产侧按冻结顺序输出，消费侧必须同样校验：只查
    # 集合的话，一份手写或被"整理"过的乱序 reasons 能一路通过，而它序列化出来
    # 的字节与生产侧不同——同一条记录因此有了两种合法字节表示。
    canonical = [r for r in MAPPING_ELIGIBILITY_REASONS if r in reasons]
    if reasons != canonical:
        _fail(position, f"reasons 未按冻结顺序排列：期望 {canonical}，实际 {reasons}")

    if status == "eligible" and reasons:
        _fail(position, f"status=eligible 但 reasons 非空：{sorted(reasons)}")
    if status == "ineligible" and not reasons:
        _fail(position, "status=ineligible 但 reasons 为空")

    return block


def gate_records(records: list[dict[str, Any]]) -> tuple[tuple[dict[str, Any], ...], dict[str, Any]]:
    """返回 (可进入映射的记录, 纯聚合统计)。

    **本子报告**里只有计数，没有 UID、candidate ID、角色名或正文。

    只声明到子报告为止，不声明整个 layer1_summary.json：后者已经含有
    persona_resolution（collision report 的 character_name 与 record_uids）
    与 records_without_any_candidate（一串 record_uid）。把整份 summary 说成
    可公开是错的，真要公开需要先给 collision report 做脱敏，那不属于本次范围。
    """
    eligible: list[dict[str, Any]] = []
    quality_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()

    for position, record in enumerate(records):
        block = validate_mapping_eligibility(record, position)

        # 只为统计而读 quality_status，不参与任何准入判断。
        quality = record["processing_metadata"].get("quality_assessment", {})
        quality_counts[quality.get("quality_status", "unknown")] += 1

        status_counts[block["status"]] += 1
        for reason in block["reasons"]:
            reason_counts[reason] += 1

        if block["status"] == "eligible":
            eligible.append(record)

    report = {
        "mapping_eligibility_gate_version": MAPPING_ELIGIBILITY_GATE_VERSION,
        "input_records": len(records),
        "quality_pass": quality_counts.get("pass", 0),
        "quality_review": quality_counts.get("review", 0),
        "quality_exclude": quality_counts.get("exclude", 0),
        "mapping_eligible_records": status_counts.get("eligible", 0),
        "mapping_ineligible_records": status_counts.get("ineligible", 0),
        "mapping_ineligible_reasons": dict(sorted(reason_counts.items())),
    }
    return tuple(eligible), report
