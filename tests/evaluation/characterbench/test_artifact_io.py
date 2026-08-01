"""`characterbench_pipeline_json_bytes_v1` 字节合同（#35）。

这份合同冻结的是**落盘字节**，不是"能解析回同一个对象"。两者不等价：
`indent`、`separators`、键顺序、结尾 LF 任意一项变化，payload 语义不变，
但 SHA-256 全变——而 `#9` / `#24` / `#37` 的固定基线绑的正是 SHA。

因此下面的断言几乎全部针对字节，不针对 `json.loads()` 往返结果。

写这组测试时踩到过一次：最初 no-BOM / no-CRLF / 幂等 三条只断言"不包含"，
在返回 `b""` 的空桩上全部通过——最关键的 no-CRLF 恰好是假通过的那条。
所以下面每条"不包含 X"的断言都配一条"确实包含预期内容"的正向断言。
"""
from __future__ import annotations

import json
import math

import pytest

from evaluation.characterbench.artifact_io import (
    characterbench_pipeline_json_bytes_v1,
    write_characterbench_pipeline_json_v1,
)

BOM = b"\xef\xbb\xbf"
CRLF = b"\r\n"

# 会产出多行输出的值：no-CRLF 这类断言必须在真的有换行时才有意义
MULTILINE = {"a": [1, 2], "b": {"c": 3}}


def test_returns_bytes_not_str():
    """合同的对象是字节。返回 str 会把编码决定权留给调用方，
    正是这次要消灭的那类不确定性。"""
    result = characterbench_pipeline_json_bytes_v1({"a": 1})
    assert isinstance(result, bytes)
    assert result  # 空字节也是 bytes，不能让空实现蒙混过关


def test_no_bom():
    payload = characterbench_pipeline_json_bytes_v1({"a": 1})
    assert not payload.startswith(BOM)
    assert payload.startswith(b"{")  # 确认开头真的是内容，不是空字节


def test_lf_only_never_crlf():
    """本 issue 的核心断言。必须先确认输出里确实有换行，
    否则空输出也能"不含 CRLF"。"""
    payload = characterbench_pipeline_json_bytes_v1(MULTILINE)
    assert payload.count(b"\n") > 0
    assert CRLF not in payload
    assert b"\r" not in payload


def test_no_trailing_lf():
    """这一条不是格式偏好，是身份合同：现有冻结输入
    all_processed_records.json 的 sha256=e24c9256… 对应的正是无结尾 LF 的
    字节。加一个 LF 会让那份基线永久失配。"""
    payload = characterbench_pipeline_json_bytes_v1({"a": 1})
    assert not payload.endswith(b"\n")
    assert payload.endswith(b"}")


def test_no_trailing_lf_for_top_level_list():
    """三个目标产物里 layer1_candidates.json 与 promotion_failures.json
    顶层都是数组，不能只测 dict。"""
    payload = characterbench_pipeline_json_bytes_v1([1, 2])
    assert not payload.endswith(b"\n")
    assert payload.endswith(b"]")


def test_chinese_not_escaped():
    """`ensure_ascii=False`。转义成 \\uXXXX 不改变语义，但字节数翻几倍，
    而且现有基线是未转义的。"""
    payload = characterbench_pipeline_json_bytes_v1({"角色": "测试人物甲"})
    assert "测试人物甲".encode("utf-8") in payload
    assert b"\\u" not in payload


def test_indent_is_two_spaces():
    payload = characterbench_pipeline_json_bytes_v1({"a": {"b": 1}})
    assert payload == '{\n  "a": {\n    "b": 1\n  }\n}'.encode("utf-8")


def test_item_separator_has_no_trailing_space():
    """`separators=(",", ": ")`。与 indent 同用时确实等于默认值，
    显式冻结是为了挡住后来有人改成 (", ", ": ")——实测那会让 A1 输入
    多出 64,683 字节，SHA 全变。"""
    payload = characterbench_pipeline_json_bytes_v1({"a": 1, "b": 2})
    assert b",\n" in payload
    assert b", \n" not in payload


def test_preserves_insertion_order():
    """`sort_keys=False`。这个参数长得像默认值，其实是承重的：现有
    e24c9256… 依赖插入顺序，一旦排序，字节和 SHA 全部改变。"""
    payload = characterbench_pipeline_json_bytes_v1({"z": 1, "a": 2, "m": 3})
    assert payload.index(b'"z"') < payload.index(b'"a"') < payload.index(b'"m"')


def test_preserves_order_in_nested_structures():
    value = {"outer_z": {"inner_z": 1, "inner_a": 2}, "outer_a": [{"k2": 1, "k1": 2}]}
    payload = characterbench_pipeline_json_bytes_v1(value)
    assert payload.index(b'"inner_z"') < payload.index(b'"inner_a"')
    assert payload.index(b'"k2"') < payload.index(b'"k1"')


def test_repeated_calls_are_byte_identical():
    value = {"b": [1, {"d": 2, "c": 3}], "a": "中文"}
    results = {characterbench_pipeline_json_bytes_v1(value) for _ in range(5)}
    assert len(results) == 1
    assert results.pop()  # 恒定返回空字节同样"一致"，必须排除


def test_output_parses_back_to_original():
    """字节合同不能以牺牲正确性为代价——仍然必须是合法 JSON。"""
    value = {"a": [1, 2, {"b": "中文"}], "c": None, "d": True}
    assert json.loads(characterbench_pipeline_json_bytes_v1(value).decode("utf-8")) == value


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_rejects_non_finite_floats(bad):
    """`allow_nan=False`。默认的 True 会写出字面量 NaN / Infinity，
    那不是合法 JSON，下游解析器行为不一致。这里选择直接失败而不是
    静默产出坏文件。"""
    with pytest.raises(ValueError):
        characterbench_pipeline_json_bytes_v1({"mapping_confidence": bad})


def test_rejects_non_finite_float_nested_in_list():
    """把 NaN 埋进数组里仍然要拦住——静默兜底最容易从这种路径漏出去。"""
    with pytest.raises(ValueError):
        characterbench_pipeline_json_bytes_v1({"scores": [1.0, float("nan")]})


def test_finite_floats_unaffected_by_allow_nan():
    payload = characterbench_pipeline_json_bytes_v1({"mapping_confidence": 0.85})
    assert b"0.85" in payload
    assert not math.isnan(json.loads(payload)["mapping_confidence"])


# --------------------------------------------------------------------------
# 落盘入口。序列化正确但写盘走文本模式，等于什么都没修——这几条测的是
# "字节真的原样到了磁盘上"，不是"序列化函数返回了什么"。
# --------------------------------------------------------------------------


def test_writer_puts_exact_serializer_bytes_on_disk(tmp_path):
    """磁盘字节必须与 serializer 返回值逐字节相同。

    这是全组最重要的一条：#35 的 bug 不在序列化，而在写盘环节被平台
    改写。只测 serializer 不测落盘，改完照样是坏的。
    """
    path = tmp_path / "out.json"
    write_characterbench_pipeline_json_v1(path, MULTILINE)
    assert path.read_bytes() == characterbench_pipeline_json_bytes_v1(MULTILINE)


def test_writer_produces_no_crlf_on_any_platform(tmp_path):
    """在 Windows 上这条会捕捉到文本模式回归；在 Ubuntu CI 上它恒为真，
    但与上面那条"逐字节相同"合起来仍然有约束力。"""
    path = tmp_path / "out.json"
    write_characterbench_pipeline_json_v1(path, MULTILINE)
    raw = path.read_bytes()
    assert raw.count(b"\n") > 0
    assert CRLF not in raw
    assert b"\r" not in raw


def test_writer_leaves_no_trailing_lf(tmp_path):
    path = tmp_path / "out.json"
    write_characterbench_pipeline_json_v1(path, {"a": 1})
    assert not path.read_bytes().endswith(b"\n")


def test_writer_writes_no_bom(tmp_path):
    path = tmp_path / "out.json"
    write_characterbench_pipeline_json_v1(path, {"a": 1})
    raw = path.read_bytes()
    assert not raw.startswith(BOM)
    assert raw.startswith(b"{")


def test_writer_is_byte_stable_across_runs(tmp_path):
    """重复写同一份 payload，字节必须完全一致。"""
    path = tmp_path / "out.json"
    seen = set()
    for _ in range(3):
        write_characterbench_pipeline_json_v1(path, MULTILINE)
        seen.add(path.read_bytes())
    assert len(seen) == 1
    assert seen.pop()


def test_writer_overwrites_rather_than_appends(tmp_path):
    """写第二次必须覆盖。追加模式会让重复运行产出越来越大的文件，
    而"字节稳定"的测试如果只跑一次是看不出来的。"""
    path = tmp_path / "out.json"
    write_characterbench_pipeline_json_v1(path, {"first": 1})
    write_characterbench_pipeline_json_v1(path, {"second": 2})
    assert path.read_bytes() == characterbench_pipeline_json_bytes_v1({"second": 2})


def test_writer_accepts_str_path(tmp_path):
    """调用点传的是 `output_dir / "name.json"`（Path），但接口不应对 str 崩。"""
    path = tmp_path / "out.json"
    write_characterbench_pipeline_json_v1(str(path), {"a": 1})
    assert path.read_bytes() == characterbench_pipeline_json_bytes_v1({"a": 1})


def test_writer_rejects_non_finite_before_touching_disk(tmp_path):
    """NaN 必须在写盘前就抛。若先创建文件再序列化失败，会留下一个
    0 字节的残留产物，下游按"文件存在即有效"处理就会读到空内容。"""
    path = tmp_path / "out.json"
    with pytest.raises(ValueError):
        write_characterbench_pipeline_json_v1(path, {"x": float("nan")})
    assert not path.exists()
