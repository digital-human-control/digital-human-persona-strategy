"""`run_non_identity_v1`：不参与运行身份的字段（#42 一阶段）。

「时间戳可以记录，但不参与 artifact identity」这条必须**可执行**，不能只是
文档约定——否则 `compare-runs` 第一次比对就会被时间戳刷屏，工具当场失去价值。

## 为什么用路径而不是字段名

按字段名排除会误伤其他层级的同名字段：`$.run_id` 该排除，但
`$.stage_summary.payload.run_id` 是阶段自己的业务数据，吃掉它就是静默丢失
真实差异。所以下面登记的是**完整点路径**。

## 为什么不支持通配符或 JSONPath

首版只支持明确的点路径。引入通配符会让比较器本身变成一个需要被测试的
查询引擎，而它的职责只是"排掉这七个已知字段"。
"""
from __future__ import annotations

from typing import Any

NON_IDENTITY_FIELDS_VERSION = "run_non_identity_v1"

#: 完整点路径。新增条目必须同时更新版本号——比较器会拒绝未知版本，
#: 否则两台机器用不同排除表比对，"相同"这个结论就不可复现。
NON_IDENTITY_PATHS = (
    "$.run_id",
    "$.parent_run_ids",
    "$.started_at",
    "$.finished_at",
    "$.duration_ms",
    "$.environment.hostname",
    "$.environment.working_directory",
    "$.environment.process_id",
)

# `$.parent_run_ids` 是评审后补的，理由见下：
#
# `run_id` 已经是 non-identity，而父 ID 本质上就是别人的 `run_id`——同样是
# **运行定位符**，不是业务产物身份。两者不一致会直接自相矛盾：两次业务完全
# 相同的运行，只因各自父运行 ID 不同就被判定不同，于是「相同」这个结论在
# 实际链路上几乎不可能出现，工具的退出码 0 变成死代码。
#
# 二阶段沿 `parent_run_ids` 遍历 lineage；真正比较父阶段时，比较的是父
# manifest 的输入 / 输出 SHA 与合同，而不是随机 run ID。排除出身份比较不等于
# 不再校验形状——`validate_run_manifest` 仍然要求它是字符串列表。
#
# 版本号仍为 `run_non_identity_v1`：本模块尚未合并，v1 从未发布过，此刻改的
# 是它的首个定义而不是升级一个已在用的合同。


def _split(path: str) -> list[str]:
    assert path.startswith("$."), f"路径必须以 $. 开头：{path}"
    return path[2:].split(".")


def strip_non_identity(manifest: dict[str, Any]) -> dict[str, Any]:
    """返回剔除非身份字段后的**深拷贝**。

    不原地修改：调用方还要用原始 manifest 做报告与告警，就地删会让
    "比较" 这个只读操作产生副作用。
    """
    import copy

    result = copy.deepcopy(manifest)
    for path in NON_IDENTITY_PATHS:
        parts = _split(path)
        node = result
        for key in parts[:-1]:
            if not isinstance(node, dict) or key not in node:
                node = None
                break
            node = node[key]
        if isinstance(node, dict):
            node.pop(parts[-1], None)
    return result
