"""
evaluation.characterbench.mapping.source_occurrence

去重前每一个来源的快照。

_dedup()把同一逻辑候选的多个来源聚合成代表候选时，五个扁平列表
（source_record_uids / source_domains / source_fact_texts / segment_indices /
source_annotation_scores）各自去重排序，来源之间的对应关系就丢了——看得出
"有哪些值"，看不出哪个record_uid配哪段原文、哪个片段位置、哪个
context_dependent状态。人工判断owner时这个对应关系是必需的。

这个模块只放数据结构，不依赖calibration。依赖方向单向：
    calibration.schema -> mapping.source_occurrence      允许
    mapping.*          -> calibration.*                   禁止

见 docs/characterbench/a3_mc_calibration_design.md 第4节。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # 只为类型标注，运行时不导入，避免与layer1_mapper循环
    from .layer1_mapper import MappingCandidate


@dataclass(frozen=True)
class SourceOccurrence:
    """一条候选的单个来源在聚合之前的样子。

    frozen是有意的：这是历史事实的快照，不该被下游改写。
    """

    record_uid: str
    source_domain: str
    annotation_score: Optional[int]
    semantic_support_review_pending: bool
    source_fact_text: str
    segment_index: int
    raw_fact_text: str
    mapping_method: str
    mapping_confidence: float
    mapping_status: str
    context_dependent: bool

    @classmethod
    def from_candidate(cls, c: "MappingCandidate") -> "SourceOccurrence":
        """必须在_dedup()做保守聚合之前调用。

        聚合会把代表候选的mapping_confidence/mapping_status/context_dependent
        改成整组最差的值；聚合之后再快照，就会把合并结论错误地写回单来源记录，
        这个字段最主要的用途（定位是哪个来源导致了降级）也就没了。
        """
        return cls(
            record_uid=c.source_record_uid,
            source_domain=c.source_domain,
            annotation_score=c.source_annotation_score,
            semantic_support_review_pending=c.source_semantic_support_review_pending,
            source_fact_text=c.source_fact_text,
            segment_index=c.segment_index,
            raw_fact_text=c.raw_fact_text,
            mapping_method=c.mapping_method,
            mapping_confidence=c.mapping_confidence,
            mapping_status=c.mapping_status,
            context_dependent=c.context_dependent,
        )

    def sort_key(self) -> tuple[str, int, str]:
        """确定性排序键。同一批来源无论以什么顺序进来，排完必须一样，
        否则校准批次文件会随输入顺序变化。"""
        return (self.record_uid, self.segment_index, self.raw_fact_text)
