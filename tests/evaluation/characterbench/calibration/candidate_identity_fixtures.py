"""测试专用的合法 candidate identity 构造器（`#24` PR3）。

文件名带 `_fixtures` 后缀，是为了不和生产模块
`evaluation/characterbench/calibration/candidate_identity.py` 同名。两者的 dotted path
本来就不同（一个在 `tests.` 下），不会真的撞导入；但摘要测试会同时 import 两边，只差一个
`tests.` 前缀的两行 import、以及 traceback 里两个同名文件，正是复核时最容易看串的形态。

## 为什么需要它

`#37` §7.3 冻结了 `mapping_candidate_id` 的形状：

    persona_id           = f"persona_{safe_name}_{short_hash}"   # short_hash 6 位小写十六进制
    mapping_candidate_id = f"cand:{persona_id}:{digest}"         # digest    16 位小写十六进制

实测全仓测试里有 **129 个 fixture ID 不满足这个形状**（`cand:mr0:context` 这类）。
需要迁移的那些如果各自手写 6/16 位 hex，会立刻出现两个问题：写错宽度、以及 `persona_id`
在两处（记录顶层与 ID 内嵌）被分别拼出来而互相不一致——**后者正是绑定层要抓的缺陷**，
用手写 fixture 去测它等于让测试自己制造被测缺陷。

## 两条硬要求

**1. 固定宽度。** `sampling.py` 按 `mapping_candidate_id` 排序，词法序直接决定选中结果。
变宽的 digest 会让迁移后的 fixture 顺序漂移，导致 sampling 测试因为**与 ID 合同无关**
的原因转红。`f"{ordinal:016x}"` 保证同 persona 内词法序 == 数值序。

**2. 同时返回 `persona_id`。** 绑定层校验的是「ID 内嵌 persona == 记录顶层 persona」；
调用方拿到的是同一个字符串，不可能拼出两份不一致的 authority。

## 不做的事

**不复制生产正则。** 本模块只构造，不校验。「构造出来的东西是否真的合法」由
`test_candidate_id_contract.py` 用**生产的** `parse_mapping_candidate_id()` 断言——
在这里再抄一份正则，就等于给同一条规则留了两个会各自漂移的实现。
"""
from __future__ import annotations

import hashlib

#: `short_hash` 的宽度。取自生产实现 `_slugify_persona_id()`：`sha1(去空白角色名)[:6]`。
PERSONA_SHORT_HASH_WIDTH = 6

#: `digest` 的宽度。取自生产实现 `_stable_candidate_id()`：`sha256(dedup_key)[:16]`。
CANDIDATE_DIGEST_WIDTH = 16


def make_candidate_identity(label: str, ordinal: int) -> tuple[str, str]:
    """返回 `(persona_id, mapping_candidate_id)`。

    `label` 进 `persona_id` 的 `safe_name` 段，因此**只能含 `[\\w一-鿿]`**——
    冒号、连字符、空格都会让产出的 ID 形状非法。这一点不在这里校验（见模块 docstring），
    但 `test_helper_produces_shape_legal_ids` 会用生产 parser 兜住。

    `ordinal` 决定 digest，**固定 16 位**。同一 `label` 下词法序等于 `ordinal` 的数值序：

        make_candidate_identity("mr1", 1) < make_candidate_identity("mr1", 2)

    这条性质是迁移旧 fixture 时的关键——旧 fixture 依赖的排序关系必须能被显式重建，
    而不是"看起来没变"。
    """
    if type(ordinal) is not int or isinstance(ordinal, bool):
        raise TypeError("ordinal 必须是 int（bool 是 int 子类，明确排除）")
    if ordinal < 0:
        raise ValueError("ordinal 不能为负")

    short_hash = hashlib.sha1(label.encode("utf-8")).hexdigest()[:PERSONA_SHORT_HASH_WIDTH]
    persona_id = f"persona_{label}_{short_hash}"
    digest = f"{ordinal:0{CANDIDATE_DIGEST_WIDTH}x}"
    return persona_id, f"cand:{persona_id}:{digest}"


def candidate_id(label: str, ordinal: int) -> str:
    """只要 ID 时的便捷形式。仍由 `make_candidate_identity()` 产出，不另起一套拼法。"""
    return make_candidate_identity(label, ordinal)[1]
