"""严格整数的**当前状态**不变量：`bool` 不得冒充 `int`（`#68` B2-2）。

与 [`wire_decode`](wire_decode.py) 的关系是**两个信任边界共用同一份事实源**，不是
互相调用：

```
dataclass 类型注解        ← 唯一的字段 / 类型 authority
      │
      ├── wire_decode          ingestion boundary：JSON 值必须 exact int
      │
      └── 本模块               release boundary：内存对象图当前值必须 exact int
```

本模块**不 import `wire_decode`**，`wire_decode` 也不 import 本模块。让构造不变量反向
依赖 wire 解码器，会变成「core invariant → wire decoder → 构造 core → core invariant」
的概念倒置，还会给 mapping core 平白加一条 wire 依赖。同一条类型事实在两个边界各执行
一次是**必要的重复 enforcement，不是重复 authority**——与 `#24` PR4 在 4A / 4F 对
batch version 比较两次同理：事实相同，信任边界不同，两次都有职责。

## 为什么校验当前状态而不是构造瞬间

`MappingCandidate` 是 mutable，且 `layer1_mapper._dedup()` 在对象构造**之后**执行
`representative.occurrence_count = len(group)`；`MappingRunContext` 的注释也明说 context
里存的是同一批会被继续原地修改的对象。因此挂在 `__post_init__` 上的门只能证明「构造那
一刻不是 bool」，证明不了「产物装配时看到的当前值仍然合法」——而 `#68` 要修的恰恰是
产物确定性。把门放在封不住后续 mutation 的位置，会让证据看起来比实现更强。

## 本模块**不做**的事

`> 0` / `>= 0`、字段业务范围、wire key 检查、JSON 容器转换、enum 校验、业务 validator、
以及「哪些类型属于某个 scope」的判定——全都不属于这里。scope 由调用方给的 root 决定，
本模块只回答：**从这个 root 出发、沿当前对象图机械可达的严格整数位置，实际值是不是
真正的 `int`。**

## 异常类型

抛 `ValueError`。`wire_decode.decode_dataclass_strict()` 在 `cls(**decoded)` 处刻意只
捕获 `ValueError`，把 `TypeError` / `AttributeError` 当实现 bug 放行——本模块沿用同一
约定，不抛 `TypeError`。

## 诊断路径里没有值

诊断只报**字段路径 + 期望类型 + 实得类型名**。路径本身也必须无值：容器一律用序数下标，
dict 用 `.keys()[i]` / `.values()[i]` 而**不是** `[key!r]`。`MappingRunContext.grouped_candidates`
的 key 是 persona_id，把它拼进路径就是把真实值写进异常消息、日志和 CI 输出。也不要为了
"方便定位"塞 key 的哈希或截断值——`StrictIntPosition` 已经带 `owner` + `name` 句柄，
程序定位不靠字符串，路径只给人看结构。

## 已知的 fail-closed 实现边界

`typing.get_type_hints()` 遇到无法解析的运行期注解（未解析的 forward ref）会抛实现层
异常。当前可达闭包里不存在这种类型。这**不**转成输入校验错误：注解解析不了是 schema 实现
缺陷，不是校准数据非法，包装成 `ValueError` 只会把实现 bug 伪装成数据问题。其效果是
fail-closed——拿不到类型事实就不放行，不会静默产出非法产物。
"""

from __future__ import annotations

import dataclasses
import functools
import typing
from typing import Any, Iterator, NamedTuple, Optional

#: `int` 与 `Optional[int]` 之外的整数形态（`list[int]`、`tuple[int, ...]` 等）**不在**
#: 本模块识别范围内。这是刻意收窄：`#68` 冻结的命题只覆盖标量严格整数位，扩到容器元素
#: 会把范围悄悄放大，而放大后的命题没有对应证据。新增形态必须改这里并同步 inventory。
_INT_KIND_SCALAR = "int"
_INT_KIND_OPTIONAL = "Optional[int]"


def _is_struct(tp: Any) -> bool:
    """dataclass 或 `NamedTuple`——两者都能用字段名 + 注解机械枚举。"""
    if dataclasses.is_dataclass(tp):
        return True
    return isinstance(tp, type) and issubclass(tp, tuple) and hasattr(tp, "_fields")


def _field_names(tp: Any) -> list[str]:
    if dataclasses.is_dataclass(tp):
        return [f.name for f in dataclasses.fields(tp)]
    return list(getattr(tp, "_fields", ()))


def int_kind(annotation: Any) -> Optional[str]:
    """注解是 `int` / `Optional[int]` 时返回其种类，否则 `None`。

    `Optional[int]` 与 `int | None` 在 `typing.get_args()` 下同解，因此两种写法都命中，
    不需要按源码文本分支。
    """
    if annotation is int:
        return _INT_KIND_SCALAR
    args = typing.get_args(annotation)
    if not args:
        return None
    non_none = [a for a in args if a is not type(None)]
    if len(non_none) == 1 and non_none[0] is int and type(None) in args:
        return _INT_KIND_OPTIONAL
    return None


@functools.lru_cache(maxsize=None)
def _walk_plan(tp: type) -> tuple[tuple[str, Optional[str]], ...]:
    """类型 → `((字段名, 严格整数种类 or None), …)`，**按类型缓存一次**。

    缓存是必需的而不是优化癖：`typing.get_type_hints()` 每次都重新求值注解，而本模块
    要在一个含数百个候选的对象图上、且在三个生产入口各走一遍。第一版按**实例**调用它，
    实测把 calibration 测试包从 3.69s 拖到 17.57s（CI 全量 13.66s → 47.03s）。类型的
    注解在运行期不变，按类型缓存与按实例重算同解。

    类型取自 `get_type_hints` 而不是 `f.type`：`from __future__ import annotations` 下
    后者是字符串，`is int` 永远为假，门会静默失效。
    """
    hints = typing.get_type_hints(tp)
    return tuple((name, int_kind(hints.get(name))) for name in _field_names(tp))


class StrictIntPosition(NamedTuple):
    """对象图里的一个严格整数位。

    带 `owner` + `name` 而不是只带路径字符串：路径是给人看的诊断，宿主对象是给程序用
    的句柄。只给路径会逼调用方去反向解析 `a.b['k'][0].c` 这种字符串，那是个纯粹自造的
    易错环节——`#68` 的污染用例第一版正是栽在这个解析器上，而不是栽在被测代码上。
    """

    path: str
    kind: str
    owner: Any
    name: str

    @property
    def value(self) -> Any:
        return getattr(self.owner, self.name)


def iter_strict_int_positions(
    root: Any, *, where: str = "root",
) -> Iterator[StrictIntPosition]:
    """沿**当前对象图**产出全部严格整数位置。

    走的是运行时值而不是只走注解——`dict[str, list[MappingCandidate]]` 这类容器必须按
    实际内容展开，否则同一个 `MappingCandidate` 在 grouped / all 两个视图里是同一个对象
    这件事就体现不出来。同一对象只访问一次（按 `id()` 去重），既防环也防同一对象被
    重复报错。
    """
    seen: set[int] = set()

    def walk(value: Any, path: str) -> Iterator[StrictIntPosition]:
        if value is None:
            return
        if id(value) in seen:
            return

        tp = type(value)
        if _is_struct(tp):
            seen.add(id(value))
            for name, kind in _walk_plan(tp):
                if kind is not None:
                    yield StrictIntPosition(f"{path}.{name}", kind, value, name)
                    continue
                yield from walk(getattr(value, name), f"{path}.{name}")
            return

        # 容器：按实际内容展开。str / bytes 不当序列处理。
        if isinstance(value, (list, tuple, set, frozenset)):
            seen.add(id(value))
            for index, item in enumerate(value):
                yield from walk(item, f"{path}[{index}]")
            return
        if isinstance(value, dict):
            seen.add(id(value))
            # 路径用序数而不是真实 key。`grouped_candidates` 的 key 是 persona_id，
            # 把它拼进 path 就等于把真实值写进异常消息、日志与 CI 输出——本模块声明
            # 的是「只报字段路径 + 类型名，不回显值」，key 本身就是值。定位不受影响：
            # 调用方拿的是 `owner` + `name` 句柄，路径只给人看。
            #
            # key 与 value 都走：只走 value 会让「对象图」的定义在 key 处静默截断，
            # 将来出现 dataclass / NamedTuple 做 key 时会漏掉整棵子树。当前闭包里
            # 全部 key 都是 str，因此这一支眼下不新增任何严格整数位。
            for index, (key, item) in enumerate(value.items()):
                yield from walk(key, f"{path}.keys()[{index}]")
                yield from walk(item, f"{path}.values()[{index}]")
            return

    yield from walk(root, where)


def assert_exact_int_object_graph(root: Any, *, where: str = "root") -> None:
    """从 `root` 出发，机械可达的严格整数位当前值必须是真正的 `int`。

    `bool` 是唯一现实的污染源（`isinstance(True, int)` 为真、`True == 1`、
    `hash(True) == hash(1)`），但这里用 `type(v) is int` 恒等判定，因此任何非 `int`
    类型都会被同样挡住，不需要为 bool 单开分支。
    """
    for position in iter_strict_int_positions(root, where=where):
        value = position.value
        if position.kind == _INT_KIND_OPTIONAL and value is None:
            continue
        if type(value) is not int:
            raise ValueError(
                f"{position.path} 必须是 {position.kind}（bool 明确排除），"
                f"实得 {type(value).__name__}"
            )
