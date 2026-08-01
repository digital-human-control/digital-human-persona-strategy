"""`run_output_projection_v1`：外发投影（#42 评审阻断 1）。

`compare-runs` 的输出会被贴进 issue、PR 与聊天记录。所以「哪些内容可以离开
本机」这件事必须由代码执行，而不是靠调用者自觉。

## 为什么渲染层要独立 fail-closed，而不是「validator 挡住就够了」

validator 收紧的是**结构**：哪些键允许出现、值是什么类型。但白名单键仍然
可以承载任意值——`contracts.<key>` 是登记过的键，值却是字符串；`payload`
按计划将来要支持「登记过的安全枚举」，同样如此。

而且 validator 只作用于**走 `compare()` 这条路**的输入。手工构造的
`ComparisonResult`、将来放松的校验规则、二阶段新增的调用方，都绕不过渲染器
却绕得过 validator。**所以渲染层是承重的那一层。**

## 白名单，不是黑名单

只有明确判定安全的才原样打印，其余一律降级为类型 + 长度。新增字段的默认
行为因此是「被脱敏」而不是「被打印」——黑名单的默认行为反过来，而排障工具
的字段只会越加越多。

## 脱敏必须稳定

同一输入两次渲染字节一致，不用随机 token。否则两次比较结果无法对照，也就
不能贴进 issue 供他人复核。

## 两条如实记录的残留风险

**一、已登记路径上的 token 形状字符串会被打印。** 那是有意的——阶段名、
commit、合同版本必须可读，否则报告退化成「有差异」三个字。代价是：一个恰好
形如 `[A-Za-z0-9_.:+$-]{1,64}` 的英文短串放在 `$.contracts.<key>` 上会原样
出现。本项目的真实泄露风险形状是中文角色名与长句正文，都过不了 token 检查；
但英文假名会。这条由 validator 那侧的 token 约束接力兜住，两层是接力不是冗余。

**二、payload 里标识符形状的键会被打印。** `persona_0042` 与
`eligible_records` 在字符集上无法区分，纯语法规则分不开。挡这一类的是
`run_manifest.MAX_PAYLOAD_KEYS`：逐记录明细的可靠特征是键数爆炸，不是键名。
单个手写的标识符键仍会打印，属已知残留。
"""
from __future__ import annotations

import re
from typing import Any

PROJECTION_VERSION = "run_output_projection_v1"

#: 值可以原样打印的完整点路径（下标已归一化为 `[]`）。
#: **登记在这里不等于无条件放行**——值仍必须是一个短安全 token，见 `project_value`。
SAFE_VALUE_PATHS = frozenset({
    "$.run_manifest_version",
    "$.stage",
    "$.status",
    "$.code.git_commit",
    "$.code.dirty",
    "$.inputs[].artifact_type",
    "$.inputs[].sha256",
    "$.outputs[].artifact_type",
    "$.outputs[].sha256",
    "$.stage_summary.schema_id",
    "$.stage_summary.schema_version",
    "$.environment.python_version",
    "$.environment.platform",
    "$.warnings[].code",
    "$.warnings[].path",
    "$.errors[].code",
    "$.errors[].path",
})

#: 前缀式白名单。`contracts` 的键由各阶段自己定义，逐个登记追不上；
#: 但它的**值**受 validator 的 token 约束，且这里还会再查一次形状。
SAFE_VALUE_PATH_PREFIXES = ("$.contracts.",)

#: 短安全 token：版本号、阶段名、error_code、JSON 路径。刻意不含空格与
#: 任何 CJK 字符——自由文本与角色名过不了这一关。
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:+$\[\]-]{1,64}$")

#: 内容地址。任何路径下都放行：它是内容的哈希，不是内容。
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

#: 路径段。键名由产出方决定，渲染器不能假设 validator 一定跑过。
_SAFE_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[\d+\])?$")

_INDEX_RE = re.compile(r"\[\d+\]")

REDACTED_KEY = "<redacted-key>"


class _Missing:
    """字段在一边存在、另一边缺席。

    与 `None` 区分：`None` 是一个被显式写下的值，缺席不是。两者混同会让
    「b 少了一个字段」和「b 把它设成了 null」显示成同一件事。
    """

    def __repr__(self) -> str:
        return "<absent>"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Missing)

    def __hash__(self) -> int:
        return hash("<absent>")


MISSING = _Missing()


def normalise_path(path: str) -> str:
    """把列表下标归一化掉：`$.inputs[0].sha256` → `$.inputs[].sha256`。

    白名单按位置登记而不是按下标，否则 `inputs[0]` 安全而 `inputs[1]` 不安全。
    """
    return _INDEX_RE.sub("[]", path)


def _path_is_listed(path: str) -> bool:
    norm = normalise_path(path)
    return norm in SAFE_VALUE_PATHS or norm.startswith(SAFE_VALUE_PATH_PREFIXES)


def project_value(path: str, value: Any) -> Any:
    """把一个待打印的值投影成可安全外发的形式。

    规则（按顺序）：

        缺席标记          → "<absent>"
        bool/int/float/None → 原样。聚合量正是本工具存在的理由
        str + 命中 SHA-256 → 原样（内容地址）
        str + 登记路径 + 短 token → 原样
        其余 str          → "<redacted str len=N>"
        其余任何东西      → "<redacted {类型}>"，**绝不 repr**

    最后一条是原实现的漏洞：`repr(v)` 会把整个嵌套结构连同其中的字符串一起
    打印出来。
    """
    if isinstance(value, _Missing):
        return "<absent>"
    if value is None or isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        if _SHA256_RE.fullmatch(value):
            return value
        if _path_is_listed(path) and _SAFE_TOKEN_RE.fullmatch(value):
            return value
        return f"<redacted str len={len(value)}>"
    return f"<redacted {type(value).__name__}>"


def project_path(path: str) -> str:
    """投影路径本身。

    路径会被打印，而 `$.stage_summary.payload.<key>` 里的 key 由产出方决定。
    validator 限制了键的字符集，但渲染器不能依赖它跑过——手工构造的文件、
    直接调用渲染函数的新调用方都绕得过 validator。
    """
    if not path.startswith("$."):
        return REDACTED_KEY
    out = ["$"]
    for seg in path[2:].split("."):
        out.append(seg if _SAFE_PATH_SEGMENT_RE.fullmatch(seg) else REDACTED_KEY)
    return ".".join(out)
