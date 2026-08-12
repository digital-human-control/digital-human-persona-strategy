"""`calibration_artifact_json_bytes_v1` 的合同（`#37` §1.5，`#24` PR3 RED-A）。

## 这是三类产物的唯一写出入口

私有批次、公开 manifest、annotation preview.0 都经这一个函数产出最终字节（`#37` §14
门禁清单）。它的六个 `json.dumps` 参数**每一个都在 v1 合同里**，改任意一个都会让全部
已发布文件的 SHA 失配。

## golden 写成可见的行字面量，不是 bytes blob

期望值是把真实输出**逐行抄写**成字面量的，这样 `indent=2`、逗号后无空格、非 ASCII 未
转义这些性质，读者直接就能看见。抄写本身可能出错，所以另有一条元测试用独立算出的
长度与 SHA-256 反过来校验这份抄写——**先证明 golden 自己是对的，再拿它去证明生产代码**。

## 结构性质与 golden 分开断言

只有 golden 时，任何一个参数写错都只表现为"golden 不一样"，而 golden 是我生成的——
参数写错时生成的 golden 也一起错，测试照样全绿。所以下面每条性质（无 BOM、无裸 CR、
恰好一个尾随 LF、缩进 2、逗号后无空格）都从字符串本身独立验算，不经过 `json`。

## 与 `#35` 的关系

`characterbench_pipeline_json_bytes_v1` 是**另一份**合同，两者**结尾 LF 规则相反**
（`#37` §13）：那边无尾随 LF，这边恰好一个。不要为了"统一"把两者合并。
"""
from __future__ import annotations

import json

import pytest

from evaluation.characterbench.calibration.io.serialize_batches import (
    calibration_artifact_json_bytes_v1,
)

# ---------------------------------------------------------------- 手工冻结的 golden

#: 插入序**刻意不是字母序**——否则 `sort_keys=False` 与 `sort_keys=True` 输出相同，
#: 这份 golden 就证明不了合同里的那个参数。
GOLDEN_PAYLOAD = {
    "schema_version": "a3_mc_batch_v0.1",
    "记录数": 2,
    "records": [
        {
            "candidate_id": "cand:persona_alpha_0f1e2d:0000000000000001",
            "risk_tier": "MR3",
            "pending": True,
        },
        {
            "candidate_id": "cand:persona_beta_9a8b7c:00000000000000a0",
            "risk_tier": "MR0",
            "pending": False,
        },
    ],
    "annotation": {"decision": None, "notes": "含换行\n与引号\"的正文"},
    "empty_list": [],
    "empty_dict": {},
}

#: 逐行抄写的期望输出。`"\\n".join(...) + "\\n"` 让"每行之间一个 LF、末尾恰好一个 LF"
#: 在源码里是显式的，而不是藏在一个三引号串的最后一个字符里。
GOLDEN_TEXT = "\n".join([
    '{',
    '  "schema_version": "a3_mc_batch_v0.1",',
    '  "记录数": 2,',
    '  "records": [',
    '    {',
    '      "candidate_id": "cand:persona_alpha_0f1e2d:0000000000000001",',
    '      "risk_tier": "MR3",',
    '      "pending": true',
    '    },',
    '    {',
    '      "candidate_id": "cand:persona_beta_9a8b7c:00000000000000a0",',
    '      "risk_tier": "MR0",',
    '      "pending": false',
    '    }',
    '  ],',
    '  "annotation": {',
    '    "decision": null,',
    '    "notes": "含换行\\n与引号\\"的正文"',
    '  },',
    '  "empty_list": [],',
    '  "empty_dict": {}',
    '}',
]) + "\n"

GOLDEN_BYTES = GOLDEN_TEXT.encode("utf-8")

#: 独立算出的两个交叉校验值（生成时一次算出后粘贴），用来验 golden 抄写本身。
GOLDEN_LENGTH = 470
GOLDEN_SHA256 = "35b2804ace9921ec1ee18195523238c42858eb0e219b2a1eb8ab2be1774a8ae9"

#: 输出的物理行数 22，故 LF 恰好 22 个。载荷里那个**嵌入的**换行必须被转义成两字符的
#: `\\n`，若它变成真换行，这个数会是 23。
GOLDEN_LINE_COUNT = 22


# ---------------------------------------------------------------- 元测试：golden 自身

def test_golden_transcription_matches_independently_computed_values():
    """先证明抄写是对的，再拿它去证明生产代码。

    没有这一条时，抄漏一个空格会让 golden 与生产实现**一起**错——生产代码是照着同一份
    参数写的，两边同源，测试仍然全绿。这里的长度与 SHA 是生成 golden 时独立算出来的。
    """
    import hashlib

    assert len(GOLDEN_BYTES) == GOLDEN_LENGTH
    assert hashlib.sha256(GOLDEN_BYTES).hexdigest() == GOLDEN_SHA256


def test_golden_payload_insertion_order_is_not_alphabetical():
    """`sort_keys=False` 的可证伪前提。"""
    assert list(GOLDEN_PAYLOAD) != sorted(GOLDEN_PAYLOAD)


# ---------------------------------------------------------------- golden vector

def test_serialized_bytes_match_the_golden():
    assert calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD) == GOLDEN_BYTES


def test_returns_bytes_not_str():
    assert type(calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)) is bytes


def test_repeated_calls_are_byte_identical():
    first = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    second = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    assert first == second


# ---------------------------------------------------------------- 编码与行尾

def test_has_no_bom():
    result = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    assert not result.startswith(b"\xef\xbb\xbf")
    assert result.startswith(b"{")


def test_has_no_carriage_return():
    """仅 LF。CRLF 会让同一份产物在两个平台上 SHA 不同。"""
    assert b"\r" not in calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)


def test_ends_with_exactly_one_lf():
    result = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    assert result.endswith(b"\n")
    assert not result.endswith(b"\n\n")
    assert result.rstrip(b"\n") + b"\n" == result


def test_embedded_newline_is_escaped_not_emitted():
    """载荷里的换行必须变成两字符 `\\n`，不能变成真换行。

    真换行会多出一个物理行，改变文件字节，也会让按行读取的下游看到半条记录。
    """
    result = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    assert result.count(b"\n") == GOLDEN_LINE_COUNT
    assert b"\\n" in result


def test_decodes_as_utf8():
    result = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    assert result.decode("utf-8") == GOLDEN_TEXT


def test_non_ascii_is_written_raw_not_escaped():
    """`ensure_ascii=False`：中文按 UTF-8 原样落字节，不写成 `\\uXXXX`。"""
    result = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    assert "记录数".encode("utf-8") in result
    assert b"\\u" not in result


def test_ensure_ascii_true_would_change_the_bytes():
    """证明上一条有鉴别力：合同选的那个值确实改变输出。"""
    escaped = json.dumps(
        GOLDEN_PAYLOAD, ensure_ascii=True, sort_keys=False, indent=2,
        separators=(",", ": "), allow_nan=False,
    )
    assert (escaped + "\n").encode("utf-8") != GOLDEN_BYTES


# ---------------------------------------------------------------- 键序 = schema

def test_output_order_equals_insertion_order():
    """`sort_keys=False`：顶层键按插入序出现，不按字母序。"""
    text = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD).decode("utf-8")
    positions = [text.index(f'"{key}"') for key in GOLDEN_PAYLOAD]
    assert positions == sorted(positions)


def test_reordered_keys_change_the_bytes():
    """键序改变必须改变字节——这是 `sort_keys=False` 真正在起作用的证明。

    同时钉住：`dict` 相等比较**挡不住**这件事。

    **比较对象必须是两次调用的结果，不能是 golden 字面量。** 初版写成
    `f(reordered) != GOLDEN_BYTES`，实测在 `sort_keys=True` 注入下**仍然全绿**——那时
    `f(reordered)` 是字母序输出，本来就不等于插入序的 golden，断言照样成立，可它想证明
    的「键序会改变输出」恰恰已经不成立了。这里要的是单射性质，不是与某个固定值不等。
    """
    reordered = {key: GOLDEN_PAYLOAD[key] for key in reversed(list(GOLDEN_PAYLOAD))}
    assert reordered == GOLDEN_PAYLOAD, "键序不同但内容相同时 dict 仍然相等"
    assert calibration_artifact_json_bytes_v1(reordered) != calibration_artifact_json_bytes_v1(
        GOLDEN_PAYLOAD
    )


def test_sort_keys_true_would_change_the_bytes():
    sorted_text = json.dumps(
        GOLDEN_PAYLOAD, ensure_ascii=False, sort_keys=True, indent=2,
        separators=(",", ": "), allow_nan=False,
    )
    assert (sorted_text + "\n").encode("utf-8") != GOLDEN_BYTES


# ---------------------------------------------------------------- 缩进与分隔符

def test_indent_is_two_spaces_per_level():
    """从文本本身验算缩进，不经过 `json`。"""
    lines = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD).decode("utf-8").splitlines()
    indents = {len(line) - len(line.lstrip(" ")) for line in lines if line.strip()}
    assert indents == {0, 2, 4, 6}, indents


def test_indent_four_would_change_the_bytes():
    wider = json.dumps(
        GOLDEN_PAYLOAD, ensure_ascii=False, sort_keys=False, indent=4,
        separators=(",", ": "), allow_nan=False,
    )
    assert (wider + "\n").encode("utf-8") != GOLDEN_BYTES


def test_no_line_ends_with_whitespace():
    """`separators=(",", ": ")` 的可观察后果：逗号后直接换行，不留尾随空格。"""
    lines = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD).decode("utf-8").splitlines()
    offenders = [line for line in lines if line != line.rstrip()]
    assert offenders == []


def test_default_item_separator_would_leave_trailing_spaces():
    """`#37` §1.5 点名的那个错法，实测复现。

    误写成不带 `indent` 时的默认 `(", ", ": ")`，会在逗号与换行之间留下尾随空格，字节改变。
    没有这一条，"显式写出 separators 不是冗余"就只是一句断言。
    """
    loose = json.dumps(
        GOLDEN_PAYLOAD, ensure_ascii=False, sort_keys=False, indent=2,
        separators=(", ", ": "), allow_nan=False,
    )
    assert any(line != line.rstrip() for line in loose.splitlines())
    assert (loose + "\n").encode("utf-8") != GOLDEN_BYTES


def test_empty_containers_stay_inline():
    """`indent` 非 None 时空容器仍写成 `[]` / `{}`，不展开成两行。"""
    result = calibration_artifact_json_bytes_v1(GOLDEN_PAYLOAD)
    assert b'"empty_list": []' in result
    assert b'"empty_dict": {}' in result


# ---------------------------------------------------------------- allow_nan=False

@pytest.mark.parametrize(
    "value",
    [
        pytest.param(float("nan"), id="nan"),
        pytest.param(float("inf"), id="inf"),
        pytest.param(float("-inf"), id="negative_inf"),
    ],
)
def test_non_finite_float_is_rejected(value):
    """`allow_nan=False`：`NaN` / `Infinity` 不是合法 JSON，写出去会让外部解析器报错。"""
    with pytest.raises(ValueError):
        calibration_artifact_json_bytes_v1({"score": value})


def test_non_finite_float_nested_is_also_rejected():
    """嵌套位置同样拒绝——只测顶层会漏掉真实产物里的位置。"""
    with pytest.raises(ValueError):
        calibration_artifact_json_bytes_v1({"records": [{"score": float("nan")}]})


# ---------------------------------------------------------------- 类型边界

def test_non_serializable_value_raises_type_error():
    """`set` 之类必须炸，不能被静默转换。

    调用方的责任是先把领域对象转成普通 dict/list；这里放行等于让"转换漏了"变成一个
    看起来正常的产物。
    """
    with pytest.raises(TypeError):
        calibration_artifact_json_bytes_v1({"groups": {"a", "b"}})


def test_bool_and_int_are_not_conflated():
    """`bool` 是 `int` 子类，但 JSON 里必须分别是 `true` 与 `1`。"""
    result = calibration_artifact_json_bytes_v1({"flag": True, "count": 1})
    assert b'"flag": true' in result
    assert b'"count": 1' in result


def test_top_level_non_dict_is_supported():
    """签名是 `value: object`：三类产物都是 dict，但合同没有把入口限死在 dict 上。"""
    assert calibration_artifact_json_bytes_v1([1, 2]) == b"[\n  1,\n  2\n]\n"
