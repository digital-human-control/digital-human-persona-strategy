"""冻结 dataclass 的严格 wire 解码（`#24` PR4 合同 §4.5）。

## 它解决的问题

正向 `to_dict()` / `canonical_payload()` 的字段名与类型 authority 就是 dataclass 自身。
逆向若手写，就要再抄一遍 43 个字段名与 43 个类型判断——那是同一规则的第二个实现，
两者会各自漂移，而漂移出的那条正好会是出事的那条（design §5.3）。

本模块因此**只从 `dataclasses.fields()` 与 `get_type_hints()` 取事实**，一个字段名、
一个类型都不复述。`to_dict()` 增删字段时逆变换自动跟随，drift 在结构上不可能发生。

## 它刻意**不是**万能反序列化器

只支持当前合同冻结的类型形状，遇到别的一律 fail closed：

    str / int / bool / float
    Optional[上述四种]
    tuple[str, ...]
    enum.Enum 子类
    嵌套冻结 dataclass（必须自带 from_dict）
    tuple[嵌套 dataclass, ...]

将来有人给 schema 加 `dict[str, Any]` / `list[Any]` / `Union[A, B, C]`，本模块**不会**
"大概能解"然后静默接受——它会拒绝，逼出一次显式决定。

## 六条禁令（每条都有对应注入证据）

    不做 coercion            `1` 不是 `1.0`，`"1"` 不是 `1`，`0/1` 不是 bool
    不忽略 unknown 键        多一个键就是 schema 不符
    不自动补 missing         `Optional[T]` 说的是"值可以是 null"，不是"键可以不存在"；
                             `{"note": null}` 与 `{}` 在 exact wire 下是两件事
    不跑业务 validator       结构可恢复 ≠ 业务合法
    不承担类型特有 wire 语义  例如 `occurrence_id` 重算比对属 `SourceOccurrence` 自己
    不 fallback              未知类型形状直接拒

## 嵌套 dataclass 一律走该类型自己的 `from_dict`

本模块不"通用地"递归进嵌套 dataclass。理由：`SourceOccurrence` 的 wire 是 **12 键**
（`occurrence_id` + 11 canonical），通用递归会按 11 个字段去要求它，正好错。

因此规则是：嵌套 dataclass 字段**必须**自带 `from_dict` classmethod，由它决定自己的
wire 长什么样；没有就 fail closed，而不是猜一个。这样类型特有的 wire 语义永远留在
类型上，通用解码器不需要知道 `occurrence_id` 是什么。

## 内部 helper，不是新的公共 serde 框架

本 PR 冻结的是**这些领域类型如何从各自的 wire 恢复**，不是给全项目建一套通用序列化
框架。因此本模块不从任何 `__init__` 重导出，调用方只有领域类型自己的 classmethod。
`test_wire_decode_stays_internal` 钉住这条。
"""
from __future__ import annotations

import dataclasses
import enum
import types
import typing
from typing import Any, Mapping, TypeVar

T = TypeVar("T")

_EXACT_PRIMITIVES = (str, int, bool, float)


class WireDecodeError(ValueError):
    """wire 结构无法被解释成目标类型。

    继承 `ValueError` 是为了与 PR3/PR4 既有的 schema 门禁保持同一错误类别——调用方
    已经在按 `ValueError` 归类处理，另起一支会让 `diagnostic_boundary` 的分类漏掉它。
    """


def _describe(value: Any) -> str:
    """诊断只报**类型名**，不报值。

    批次正文含角色名、候选 ID 与来源原文；decision 文件含 `evidence_span`。回显值即
    泄漏。类型名不是值。
    """
    return type(value).__name__


def _optional_arg(annotation: Any) -> Any | None:
    """`Optional[T]` → `T`；不是 Optional 则返回 `None`。

    同时接受 `typing.Optional[T]` 与 PEP 604 的 `T | None`——两者 `get_origin` 不同，
    只认一种会在 schema 改写法时静默失效。
    """
    origin = typing.get_origin(annotation)
    if origin is not typing.Union and origin is not types.UnionType:
        return None
    args = [arg for arg in typing.get_args(annotation) if arg is not type(None)]
    if len(args) != 1:
        # Union[A, B] 不在冻结形状里：fail closed，不挑一个试。
        return None
    return args[0]


def _decode_value(
    annotation: Any, value: Any, *, where: str, decoders: Mapping[type, Any],
) -> Any:
    if annotation in _EXACT_PRIMITIVES:
        # `type(...) is` 而不是 isinstance：isinstance(True, int) 为真，bool 会混进
        # 整数域；float 同理不接受 int（PR3 canonical writer 写 1.0，读回必是 float，
        # 接受 1 等于把非 canonical wire 放了进来）。
        if type(value) is not annotation:
            raise WireDecodeError(
                f"{where} 必须是 {annotation.__name__}，实得 {_describe(value)}"
            )
        return value

    inner = _optional_arg(annotation)
    if inner is not None:
        # Optional 说的是"值可以是 null"，键仍然必须存在——键的存在性在
        # decode_dataclass_strict 的 exact-keys 判据里，不在这里。
        if value is None:
            return None
        return _decode_value(inner, value, where=where, decoders=decoders)

    origin = typing.get_origin(annotation)
    if origin is tuple:
        args = typing.get_args(annotation)
        if len(args) != 2 or args[1] is not Ellipsis:
            raise WireDecodeError(f"{where} 的类型形状不在冻结集合内（只支持 tuple[X, ...]）")
        if type(value) is not list:
            # wire 上只可能是 JSON list；收到 tuple 说明输入没经过 JSON，
            # 那是调用方绕过了 wire，不该在这里被"体谅"。
            raise WireDecodeError(f"{where} 必须是 JSON list，实得 {_describe(value)}")
        return tuple(
            _decode_value(args[0], item, where=f"{where}[{index}]", decoders=decoders)
            for index, item in enumerate(value)
        )

    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        try:
            return annotation(value)
        except ValueError:
            raise WireDecodeError(
                f"{where} 不是 {annotation.__name__} 的已知取值"
            ) from None

    if dataclasses.is_dataclass(annotation):
        # 通用递归会按 dataclass 字段数去要求嵌套类型，而 SourceOccurrence 的
        # calibration wire 是 12 键、字段是 11 个——正好错，且会整个跳过
        # occurrence_id verifier。所以类型特有的 wire 由专用逆函数回答。
        #
        # 查找顺序：显式注册的专用 decoder > 类型自带的 from_dict > fail closed。
        # 注册表这一档是给「逆函数不在类型上」的情形准备的——`source_occurrence_from_dict`
        # 是 calibration 的模块函数，不是 mapping 类型上的方法（design §4.2）。
        decoder = decoders.get(annotation) or getattr(annotation, "from_dict", None)
        if decoder is None:
            raise WireDecodeError(
                f"{where} 的类型 {annotation.__name__} 没有 wire 逆变换；"
                "嵌套冻结 dataclass 必须自带 from_dict 或注册专用 decoder，"
                "不得由通用解码器猜测其 wire 形状"
            )
        return decoder(value, where=where)

    raise WireDecodeError(f"{where} 的类型形状不在本解码器冻结支持的集合内")


def decode_dataclass_strict(
    cls: type[T], payload: Any, *, where: str,
    decoders: Mapping[type, Any] | None = None,
) -> T:
    """按 `cls` 的 dataclass 字段与类型注解严格恢复实例。

    字段名取自 `dataclasses.fields(cls)`，类型取自 `get_type_hints(cls)`——两者都是
    正向 `to_dict()` 已有的 authority，本函数不复述任何一份。

    `decoders` 登记「逆函数不在类型上」的领域类型。

    ## 构造不变量失败的包装

    `cls(**fields)` 会触发 `__post_init__`。那是**第二层**——对象构造不变量，不满足时
    对象根本不能存在，既不是本层的键/类型判据，也不是 `validate_calibration_record`
    的业务状态矩阵。

    包装成 `WireDecodeError` 是为了保住 `where` 面包屑；**用 `from None` 彻底切断
    原始异常链**，且不转述 core 的原文：今天 `RuleOutput.__post_init__` 只回显一个
    受限枚举值，但 wire decoder 已经是诊断边界，一旦未来某个 `__post_init__` 的消息
    带上 candidate id 或文本片段，`from exc` 仍会经 traceback / 日志把原文带出去。

    **只捕获 `ValueError`**，不写 `except Exception`：`AttributeError` / `TypeError`
    这类实现 bug 必须原样冒出来，否则真正的代码缺陷会被伪装成"输入不合法"而被长期忽略。
    将来 core 若引入专用 invariant 异常，再显式加进允许捕获的类型。

    诊断只到「构造不变量校验失败」为止，**不把 core 的具体措辞冻结成公共合同**——
    底层日后把某条 invariant 从 `ValueError` 改成自定义异常，不该迫使 wire 诊断合同跟着变。
    """
    if not dataclasses.is_dataclass(cls):
        raise WireDecodeError(f"{where} 的目标类型不是 dataclass")
    if type(payload) is not dict:
        raise WireDecodeError(f"{where} 必须是 JSON object，实得 {_describe(payload)}")

    fields = dataclasses.fields(cls)
    expected = {field.name for field in fields}
    actual = set(payload)
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing or extra:
        # 键名进诊断（键名是 schema，不是内容），值永远不进。
        raise WireDecodeError(f"{where} 的键不符合 {cls.__name__} 的冻结字段：缺={missing} 多={extra}")

    hints = typing.get_type_hints(cls)
    decoded = {
        field.name: _decode_value(
            hints[field.name], payload[field.name], where=f"{where}.{field.name}",
            decoders=decoders or {},
        )
        for field in fields
    }

    try:
        return cls(**decoded)
    except WireDecodeError:
        raise                                    # 已经带面包屑，不再包一层
    except ValueError:
        raise WireDecodeError(
            f"{where} 无法构造 {cls.__name__}：构造不变量校验失败"
        ) from None
