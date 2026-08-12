"""独占写出：已解析路径 + 已定稿字节 → 实际生成的路径清单（`#37` §9）。

## 它只认识 Path 与 bytes

不认识 `CalibrationCoreBuild`、manifest、`BundleIdentity`；不 `json.loads`、不算 SHA、
不跑隐私或 schema 校验、不判断目标是否属于生产 `/data/`、**不建目录**。

这不是洁癖。writer 一旦能接到业务对象，就有机会在写盘阶段重新序列化或重算摘要，而
「所有内容在首字节写出前已冻结」正是 2E-1 花整档建立起来的性质——它必须由结构保证，
不能靠「我们不会那么写」。`tests/.../test_writer_boundary.py` 把这条做成门禁。

目录创建留给 2E-3：一旦 writer 开始 `mkdir`，「本次创建的文件」之外又多出一套
「本次创建的目录」的清理合同，而 `#37` §9.1 只冻结了文件那一套。

## 生命周期（`#37` §9.1）

    1 内存先行                       2E-1 的职责
    2 写前**一次性**检查全部目标不存在
    3 任一已存在 → 写第一个字节前失败
    4 实际写入仍用 "xb"，防预检查之后的竞态覆盖
    5 任一步失败 → 尽力删除**本次调用创建**的文件
    6 绝不删除本次调用之前就已存在的任何文件
    7 清理异常与原始异常分开报告，不吞原始异常

第 2 条与第 4 条不是重复。预检查给出的是清晰的早失败诊断（哪个目标已经存在），
`xb` 给出的是竞态下的正确性。少了预检查，第一个目标合法而第四个已存在时会先写出三
个文件；少了 `xb`，预检查与打开之间出现的文件会被静默覆盖。

**合同明确不声称整组原子提交。** 进程被强杀仍可能留下半套产物，`#37` §9 已写明。

## 登记时机是硬要求

`created` 必须在 `_open_exclusive()` 成功返回的**那一刻**记下，不能等 `write` 或
`close` 成功。`open("xb")` 成功时文件已经由本次调用创建，此后的短写、flush 异常与
close 异常都会留下一个不在清理清单里的文件。

## 为什么 `_open_exclusive` 是一个私有 module-level 函数

短写与 close 失败在真实文件系统上无法自然构造，测试必须能替换打开这一步。做成私有
模块级接缝而不是给公共签名加 `_stream_factory=`：后者把测试需求暴露到 API 上，而
「调用方可以传一个 sink 进来」正是 core 边界门禁一直在禁的形状。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PlannedWrite:
    """一次写出：目标是**已解析**的具体路径，内容是**已定稿**的最终字节。

    路径是否位于生产 `/data/characterbench/calibration/` 之内由 2E-3 判断，不在这里
    ——writer 的单元测试因此可以直接对 `tmp_path` 下的计划运行（`#37` §9.2 原话就是
    「测试可以对临时目录调用底层 serializer」）。
    """

    target: Path
    final_bytes: bytes


@dataclass(frozen=True)
class ResolvedWritePlan:
    """一组写出。深不可变：本类与条目都 frozen，容器是 `tuple`，`bytes` 天然不可变。"""

    writes: tuple[PlannedWrite, ...]


def _open_exclusive(path: Path):
    """`#37` §9 的字面要求：`open("xb")`。

    **不用 `Path.write_bytes()`**——它内部以 `wb` 打开，会截断既有文件，与「冻结产物
    不得原地覆盖」直接冲突。二者不可兼得。
    """
    return path.open("xb")


def write_resolved_plan_v1(plan: ResolvedWritePlan) -> tuple[Path, ...]:
    """按计划独占写出，返回实际生成的路径清单（保持计划顺序）。

    返回路径清单不是方便，是必需：`/data/` 整体被 gitignore，`git status` 看不见私有
    产物，枚举与核验只能以这份清单为起点（`#37` §11.2）。
    """
    targets = [planned.target for planned in plan.writes]
    if len(set(targets)) != len(targets):
        raise ValueError(
            "写出计划里的目标路径必须唯一：重复路径的第二次写入必然撞上自己刚创建的"
            "文件，那是计划缺陷，不该以 FileExistsError 的形态在写到一半时才暴露"
        )

    # 第 2 / 3 条：**一次性**检查全部目标。边遍历边检查会在最后一个目标已存在时，
    # 先把前面几个写出去。
    existing = [target for target in targets if target.exists()]
    if existing:
        raise FileExistsError(
            "写出前发现目标已存在，拒绝继续（不覆盖、不跳过；清理属于操作者的显式"
            f"动作）：{', '.join(target.name for target in existing)}"
        )

    created: list[Path] = []
    try:
        for planned in plan.writes:
            with _open_exclusive(planned.target) as stream:
                # 登记必须就在这里。见模块 docstring。
                created.append(planned.target)
                written = stream.write(planned.final_bytes)
            if written != len(planned.final_bytes):
                raise OSError(
                    f"short write：{planned.target.name} 期望 "
                    f"{len(planned.final_bytes)} 字节，实际 {written} 字节"
                )
    except Exception as original:
        # 只 catch Exception。把 KeyboardInterrupt / SystemExit 一并卷进
        # BaseExceptionGroup 会让 Ctrl-C 变成需要 except* 才能处理的东西；代价是那时
        # 不做清理，而 `#37` §9 已声明「进程被强杀仍可能留下半套产物」。
        cleanup_errors: list[Exception] = []
        for path in created:
            try:
                path.unlink()
            except Exception as error:  # noqa: BLE001 —— 尽力清理，逐个记录
                cleanup_errors.append(error)
        if cleanup_errors:
            # 第 7 条：两类失败分开报告。原始异常仍在 group 里，没有被吞掉，也没有
            # 被重包装成另一个类型。
            raise ExceptionGroup(
                "写出失败，且清理本次创建的文件时又发生错误",
                [original, *cleanup_errors],
            ) from None
        # 清理全部成功：原异常**原样**重新抛出，保留类型、实例与 traceback。
        raise

    return tuple(targets)
