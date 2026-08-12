"""visibility → root 的映射（`#37` §9.2 补正后的双 root 模型）。

    PreparedArtifactSet + private_root + public_root  →  ResolvedWritePlan

    PRIVATE → private_root / logical_name
    PUBLIC  → public_root  / logical_name

## 这一层只做映射

不解析路径、不做 containment 判断、不认识仓库、不 `mkdir`、不碰 writer。生产位置策略
（私有必须精确等于 `data/characterbench/calibration/`、公开固定在
`evaluation/characterbench/calibration/manifests/`）全部属于 `release.py`。

分层的理由与 2E-2 把 §9.2 留在 writer 之外完全相同：一个能在临时目录上独立运行的
seam，才能在不碰真实仓库的前提下被测试。`tests/.../test_bind_output.py` 用一条窄 AST
门禁把这条做成结构约束。

**`private_root == public_root` 在这一层合法。** 只要四个逻辑名仍然唯一，映射本身没有
矛盾；「正式生产中私有与公开绝不能同目录」是 release policy，不是映射的判断。

## visibility 是唯一的路由 authority

`logical_name` 只是 basename，不参与路由。写成
`private if name.startswith("batch") else public` 在真实四个文件名上碰巧完全正确，
而这类「当前取值恰好同解」的实现正是这条链上反复出现的那种缺陷。
"""
from __future__ import annotations

from pathlib import Path

from .prepare_release import (
    PRIVATE_VISIBILITY,
    PUBLIC_VISIBILITY,
    PreparedArtifactSet,
)
from .writer import PlannedWrite, ResolvedWritePlan


def bind_to_output_roots(
    prepared: PreparedArtifactSet, private_root: Path, public_root: Path
) -> ResolvedWritePlan:
    """把每份产物按 visibility 绑到对应 root，保持 prepared 的顺序。"""
    roots = {PRIVATE_VISIBILITY: private_root, PUBLIC_VISIBILITY: public_root}

    writes: list[PlannedWrite] = []
    for artifact in prepared.artifacts:
        root = roots.get(artifact.visibility)
        if root is None:
            raise ValueError(
                f"未知的 visibility {artifact.visibility!r}：只有 "
                f"{sorted(roots)} 两种归属，静默落到某个默认 root 会让一份公开产物"
                "写进私有目录（或相反）而没有任何痕迹"
            )
        name = artifact.logical_name
        if "/" in name or "\\" in name or name in ("", ".", ".."):
            # `root / "sub/x.json"` 会静默产生一层子目录，而 §9.2 补正明确拒绝
            # 私有目录下的任何子目录。2E-1 已保证真实四个名字无目录成分，但本函数
            # 收的是任意集合。
            raise ValueError(f"逻辑文件名不得含目录成分：{name!r}")
        writes.append(
            PlannedWrite(target=root / name, final_bytes=artifact.final_bytes)
        )

    targets = [planned.target for planned in writes]
    if len(set(targets)) != len(targets):
        raise ValueError(
            "绑定后的具体路径必须唯一：重复路径要么覆盖前一份，要么在写到一半时才以"
            "FileExistsError 的形态暴露"
        )

    return ResolvedWritePlan(writes=tuple(writes))
