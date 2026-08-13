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

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # 只为类型标注，运行时不导入，避免与layer1_mapper循环
    from .layer1_mapper import MappingCandidate


# occurrence_id 的身份载荷：只含"这是哪一条来源文本"，不含任何映射判断。
# mapping_method / mapping_confidence / mapping_status / context_dependent /
# annotation_score / semantic_support_review_pending 一律排除——evidence 回指的是
# 来源事实本身，规则版本变化不该让已经完成的人工标注失效。
_SOURCE_IDENTITY_FIELDS = (
    "record_uid", "source_domain", "source_fact_text", "segment_index", "raw_fact_text",
)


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

    @classmethod
    def from_canonical_payload(
        cls, payload: object, *, where: str = "source_occurrence",
    ) -> "SourceOccurrence":
        """11 个 canonical 字段 → `SourceOccurrence`（`#24` PR4 合同 §4.4）。

        **不接受 `occurrence_id`。** 它是派生值而不是构造输入；放行它等于给
        `occurrence_id` 造出第二个 authority——从此磁盘上写什么就是什么。

        带 `occurrence_id` 的 12 键 wire 归 **calibration** 侧的
        `schema.source_occurrence_from_dict()`，与其正向函数 `source_occurrence_to_dict()`
        同处一处：12 键 wire 是 A3-MC 校准构建阶段的内部数据合同，不是 A3-L1 的文件
        合同（design §4.2）。放到本类型上会把校准的序列化关切泄漏进 mapping core。

        字段名与类型都由解码器从本类的 dataclass 定义取得，这里不复述任何一份。
        """
        from ..wire_decode import decode_dataclass_strict

        return decode_dataclass_strict(cls, payload, where=where)

    def canonical_payload(self) -> dict[str, object]:
        """全部11个字段的规范化载荷。

        字段增删时这里必须同步——漏一个字段，两条实际不同的occurrence就会
        拿到相同的排序键，全序保证悄悄退化。测试
        test_canonical_payload_covers_all_eleven_fields 钉住这件事。
        """
        return {
            "record_uid": self.record_uid,
            "source_domain": self.source_domain,
            "annotation_score": self.annotation_score,
            "semantic_support_review_pending": self.semantic_support_review_pending,
            "source_fact_text": self.source_fact_text,
            "segment_index": self.segment_index,
            "raw_fact_text": self.raw_fact_text,
            "mapping_method": self.mapping_method,
            "mapping_confidence": self.mapping_confidence,
            "mapping_status": self.mapping_status,
            "context_dependent": self.context_dependent,
        }

    def canonical_json(self) -> str:
        return json.dumps(self.canonical_payload(), ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))

    def sort_key(self) -> tuple[str, int, str, str]:
        """确定性全序键。

        前三项保持人类可读的自然顺序：同一record内按片段位置读下来，标注人
        打开校准批次文件时看到的就是原文顺序。末项是全部11个字段的canonical
        JSON，只作决胜位——任一字段不同，排序键就不同。

        刻意不直接拿canonical JSON单独当键：JSON里segment_index是数字字面量，
        整串做字符串比较时 "10" < "9"，而真实数据segment_index最大到21，
        顺序会被打乱。
        """
        return (self.record_uid, self.segment_index, self.raw_fact_text,
                self.canonical_json())

    def occurrence_id(self) -> str:
        """派生的来源身份ID，PR2的evidence用它唯一回指某一条occurrence。

        不是第12个来源字段，而是从来源事实派生的属性，所以不进
        canonical_payload()，也不参与dedup_key、mapping_candidate_id或风险定级。
        用完整sha256不截短——这个ID会被写进人工标注结果长期保存，截短带来的
        碰撞风险没有任何收益可以抵消。
        """
        payload = {name: getattr(self, name) for name in _SOURCE_IDENTITY_FIELDS}
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":"))
        return "occ:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
