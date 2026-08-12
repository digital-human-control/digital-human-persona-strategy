"""candidate ID 集合的聚合身份原语（`#37` §1.3 / 设计文档 §7.0）。

## 为什么在 core，而不是和批次序列化放在一起

摘要的唯一消费方是 manifest 生成（在 `io/` 侧），但它本身**是集合身份原语，不是 I/O
原语**：输入只有一组 candidate ID，输出只有一个 SHA-256，全程不碰路径、不碰文件。
`#37` §1.7 反过来还禁止 artifact serializer 参与 candidate identity 的任何一步——把
摘要塞进 `io/serialize_batches.py`，会让"身份规则"看起来从属于批次文件序列化，而实际
关系是 manifest 只是它的一个消费者。

落在 core 还有一条可执行的收益：`test_calibration_boundary.py` 的三层门禁用**非递归**
glob 扫 `calibration/*.py`，所以本模块自动进入扫描；将来有人往这里塞 `open()`、
`json.dump()` 或者一个 `output_path` 参数，PR2 的门禁会直接抓住。`io/` 恰恰是被那条
非递归 glob 刻意豁免的区域——纯身份算法没有理由主动搬进权限更宽的地方。

## 为什么不把两层校验也搬进来

`parse_mapping_candidate_id` / `validate_mapping_candidate_binding` 概念上同属 candidate
identity 域，但它们已经在 `schema.py` 里取得了完整的 RED→GREEN 与逐条注入证据。为了
目录整齐去搬动它们，只会给这一轮增加纯重构噪声，换不到任何行为保证。

## 不 re-export 到 `calibration.__init__`

目前需要它的只有 PR3 内部的 manifest 生成路径，没有外部消费方要求公开这个 core API。
`__all__` 是这个包声明的公开边界（见边界门禁 `test_public_api_is_exactly_all`），
往里加名字是单向的——真出现第二个正式消费方时再提升 API 面。
"""
from __future__ import annotations

import hashlib
from collections.abc import Collection

from .schema import parse_mapping_candidate_id


def candidate_id_digest_v1(candidate_ids: Collection[str]) -> str:
    """一组 candidate ID → 聚合摘要。

    公开 manifest 只发布这个值，不发布 ID 列表本身——ID 内嵌角色名 slug，公开整份列表
    等于公开 CharacterBench 的角色名单（设计文档 §7.0）。持有私有批次的人可以直接重算
    比对，完整性验证能力不受影响。

    合同（`#37` §1.3）的四步顺序**本身就是合同**：

        唯一性 → 逐个形状校验 → 码位升序 → "\\n".join → UTF-8 → SHA-256

    - **拒绝重复，不静默去重。** 签名刻意不是 `AbstractSet[str]`：调用方先 `set()` 会把
      上游 selection group 的构建错误吞掉，而那正是最该炸出来的缺陷。注意本函数**挡不住**
      运行期真的传进来一个 `set`——那条防线在调用方，不在这里。
    - **形状校验是摘要正确性的前提，不是额外检查。** 不校验时存在已实测碰撞：
      `["a", "b"]` 与 `["a\\nb"]` 的 payload 都是 `b"a\\nb"`，摘要完全相同。三段
      `fullmatch` 拒绝换行，因此该防护由形状层单独提供。
    - 这里**只调**形状层：输入是一组 ID 而不是记录，没有 `record_persona_id` 可传。跨字段
      绑定由 `validate_mapping_candidate_binding()` 在记录校验路径承担。
    - 不做 NFC/NFKC 或大小写归一化，按现有 code point 原样排序、UTF-8 原样编码。

    异常消息只报数量与类别，**不复述 candidate ID 正文**：它内嵌角色 slug，而异常会进
    日志与 CI 输出。
    """
    ids = tuple(candidate_ids)

    unique_count = len(set(ids))
    if unique_count != len(ids):
        raise ValueError(
            f"candidate ID 必须唯一：收到 {len(ids)} 个，其中不同值 {unique_count} 个"
            "（不静默去重——去重会让上游构建错误产出一个看起来正常的摘要）"
        )

    for candidate_id in ids:
        parse_mapping_candidate_id(candidate_id)

    payload = "\n".join(sorted(ids))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
