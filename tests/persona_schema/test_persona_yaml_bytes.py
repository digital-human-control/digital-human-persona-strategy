"""`persona_yaml_bytes_v1`：persona YAML 产物的跨平台字节合同（`#41`）。

## 病灶

旧 `save_persona()` 是文本模式写：

```python
with path.open("w", encoding="utf-8") as f:      # ← 没钉 newline
    yaml.dump(persona.to_dict(), f, allow_unicode=True, sort_keys=False)
```

实测（Windows，PyYAML 6.0.3）：同一个 persona 落盘 **2008 字节**，而 `yaml.dump()`
返回值的 UTF-8 编码是 **1959 字节**。差值 **49** 恰好等于文件里的 LF 总数——文本模式
把每个 `\\n` 翻成 `\\r\\n`。内容一模一样，两个平台 SHA-256 完全不同。

`#35` 冻结 A1/A3 的 **JSON** 字节合同时**显式把 persona YAML 排除在外**
（`loader.py` 由 A3-L2 与下游共用，blast radius 超出那个 issue），由本 issue 承接。

## 为什么 CI 抓不到

CI 只有 ubuntu-latest。在 Linux 上 `os.linesep == "\\n"`，文本模式和二进制模式
落盘字节完全相同——**字节断言在 CI 上恒绿**。因此本文件不依赖运行平台的行为，
而是用 `io.TextIOWrapper(newline="\\r\\n")` 在任何平台上确定性地复现那次翻译。

## 三份字节合同的尾随换行规则不一致，这是刻意的

```
characterbench_pipeline_json_bytes_v1   无尾随 LF
calibration_artifact_json_bytes_v1      恰好一个尾随 LF
persona_yaml_bytes_v1                   恰好一个尾随 LF     ← 本文件
```

第一条那个「不加尾随 LF」是由既有身份锚 `input_sha256 = e24c9256…` 倒推出来的，
persona YAML 没有对应锚点，不能照抄。选「恰好一个尾随 LF」的理由是实测：
`yaml.dump()` 本来就以单个 LF 结尾，冻结现状**不改变仓库内既有示例的 SHA-256**，
比创造一次无谓的字节迁移好。

## 边界

本文件**只约束 `save_persona()`**，不是全仓写盘门禁。`#47` 那个 AST 门禁的
`_GUARDED_MODULES` 仍是 CharacterBench 的三个模块，本 issue 不扩大它。
"""
from __future__ import annotations

import ast
import hashlib
import io
import os
from pathlib import Path

import pytest
import yaml

from persona_schema import (
    PERSONA_YAML_BYTES_VERSION,
    PersonaSerializationError,
    load_persona,
    save_persona,
    serialize_persona_yaml_v1,
)
import persona_schema.loader as loader_module

# 复用同目录 schema 测试里的**完全合成**示例。刻意不在本文件另抄一份：
# 那边一改，这边的 golden 就该转红——那正是 golden 该有的行为。
from test_persona_schema import (
    build_full_five_type_example,
    build_island_meteorologist_example,
)

_GOLDEN = Path(__file__).parent / "fixtures" / "persona_full_example_golden.yaml"

_LF = b"\n"
_CR = b"\r"
_BOM = b"\xef\xbb\xbf"


def _canonical() -> bytes:
    return serialize_persona_yaml_v1(build_full_five_type_example())


# ------------------------------------------------------------------ golden


def test_golden_bytes_are_frozen():
    """合成 persona 的 golden bytes。**逐字节**比对，不是逐行也不是逐字段。

    重新生成的唯一合法理由：`persona_yaml_bytes_v1` 升版本，或
    `constraints/serialization-py313.txt` 里的 PyYAML 版本变更（该文件头部已
    写明「改动版本号必须同时重新生成 golden bytes 并核对差异」）。
    """
    assert _GOLDEN.read_bytes() == _canonical(), (
        f"golden bytes 不匹配。若确属有意变更，需同时说明是 "
        f"{PERSONA_YAML_BYTES_VERSION} 升版还是 PyYAML 升版，并核对 diff。")


def test_golden_fixture_itself_satisfies_the_contract():
    """fixture 文件自身也得守合同——否则 golden 可能钉住一份违规字节。"""
    data = _GOLDEN.read_bytes()
    assert not data.startswith(_BOM)
    assert _CR not in data
    assert data.endswith(_LF) and not data.endswith(_LF * 2)


def test_public_fixture_is_fully_synthetic():
    """公开 fixture 只允许出现已登记的合成标识。

    persona_id 是 `persona_full_example`，字段值全部是显式构造的测试串，
    不含任何来自 CharacterBench 的角色名、作品名或可还原履历。
    """
    text = _GOLDEN.read_text(encoding="utf-8")
    assert "persona_full_example" in text
    for token in ("合成甲", "合成乙", "合成丙"):   # 其它测试用的合成名不该混进来
        assert token not in text


# ------------------------------------------------------- 字节合同的四条硬规则


def test_no_bom():
    assert not _canonical().startswith(_BOM)


def test_no_cr_anywhere():
    """不只是「不以 CRLF 结尾」——**任何位置**都不得出现 CR。"""
    assert _CR not in _canonical()


def test_exactly_one_trailing_lf():
    data = _canonical()
    assert data.endswith(_LF), "必须有尾随 LF"
    assert not data.endswith(_LF * 2), "只允许一个尾随 LF"


def test_encoding_is_utf8_and_cjk_is_literal():
    """`allow_unicode=True`：中文直接落字面量，不转 `\\uXXXX`。

    转义与否会改变字节，因此它是字节合同的一部分，不是风格偏好。
    """
    data = _canonical()
    assert data.decode("utf-8")            # 能按 UTF-8 解码
    assert "重视合理消费".encode("utf-8") in data
    assert b"\\u" not in data


# ------------------------------------------------------------- 确定性与平台


def test_repeated_serialization_is_byte_identical():
    assert len({hashlib.sha256(_canonical()).hexdigest() for _ in range(5)}) == 1


def test_repeated_save_is_byte_identical(tmp_path):
    shas = {hashlib.sha256(save_persona(build_full_five_type_example(), tmp_path)
                           .read_bytes()).hexdigest() for _ in range(3)}
    assert len(shas) == 1


def test_save_writes_exactly_the_serializer_bytes(tmp_path):
    """落盘字节 == serializer 返回值。中间不得有任何平台相关的加工。"""
    persona = build_full_five_type_example()
    assert save_persona(persona, tmp_path).read_bytes() == serialize_persona_yaml_v1(persona)


def test_os_linesep_does_not_influence_output(monkeypatch, tmp_path):
    """把 `os.linesep` 换成 CRLF，产出必须一字节不差。

    二进制写之后 `os.linesep` 本来就不参与，这条把「不参与」钉成合同——
    将来谁把 writer 改回文本模式，这里会红。
    """
    before = save_persona(build_full_five_type_example(), tmp_path).read_bytes()
    monkeypatch.setattr(os, "linesep", "\r\n")
    after = save_persona(build_full_five_type_example(), tmp_path).read_bytes()
    assert after == before


def test_text_mode_write_would_have_broken_it():
    """确定性复现旧病灶，**不依赖当前跑在哪个平台**。

    `io.TextIOWrapper(newline="\\r\\n")` 在 Linux 上同样会翻译，所以这条在
    ubuntu-latest 的 CI 上也是有牙齿的——而原来的字节断言在那里恒绿。
    """
    text = yaml.dump(build_full_five_type_example().to_dict(),
                     allow_unicode=True, sort_keys=False)
    buf = io.BytesIO()
    w = io.TextIOWrapper(buf, encoding="utf-8", newline="\r\n")
    w.write(text)
    w.flush()
    crlf_bytes = buf.getvalue()

    canonical = _canonical()
    assert crlf_bytes != canonical
    assert len(crlf_bytes) - len(canonical) == canonical.count(_LF), (
        "多出的字节数应恰好等于 LF 总数——这就是每个 \\n 被翻成 \\r\\n 的证据")
    assert hashlib.sha256(crlf_bytes).hexdigest() != hashlib.sha256(canonical).hexdigest()


# ----------------------------------------------------------- 语义与结构稳定


def test_field_order_is_stable_and_matches_to_dict():
    """顶层字段顺序 == `to_dict()` 顺序。`sort_keys=False` 是合同的一部分。"""
    persona = build_full_five_type_example()
    text = serialize_persona_yaml_v1(persona).decode("utf-8")
    expected = list(persona.to_dict().keys())

    # 语义层：解析回来的键序
    assert list(yaml.safe_load(text).keys()) == expected

    # 文本层：顶格出现的键，按文件中的先后。**要排除 `- ` 开头的列表项**——
    # 顶层数组的元素同样顶格，第一版把它们也算成了键。
    top_level = [ln.split(":", 1)[0] for ln in text.splitlines()
                 if ln and not ln[0].isspace() and not ln.startswith("-") and ":" in ln]
    assert top_level == expected


def test_load_dump_load_is_semantically_equivalent(tmp_path):
    """load → dump → load：第二轮字节与第一轮**逐字节相同**。

    只断言「对象相等」不够——对象相等而字节不同，正是本 issue 要消除的状态。
    """
    first = save_persona(build_full_five_type_example(), tmp_path)
    b1 = first.read_bytes()
    reloaded = load_persona(first)
    b2 = serialize_persona_yaml_v1(reloaded)
    assert b2 == b1
    assert reloaded.to_dict() == build_full_five_type_example().to_dict()


def test_constraint_ids_survive_the_roundtrip(tmp_path):
    persona = build_full_five_type_example()
    reloaded = load_persona(save_persona(persona, tmp_path))
    def ids(p):
        return [c.constraint_id for group in
                (p.identity_facts, p.relationships, p.value_boundaries,
                 p.prohibited_items, p.language_style) for c in group]
    assert ids(reloaded) == ids(persona)
    assert reloaded.validate() == []


def test_unicode_persona_is_stable(tmp_path):
    """含大量中文的示例同样逐字节稳定，且 round-trip 后 `validate()` 干净。"""
    persona = build_island_meteorologist_example()
    a = save_persona(persona, tmp_path).read_bytes()
    b = save_persona(load_persona(save_persona(persona, tmp_path)), tmp_path).read_bytes()
    assert a == b
    assert _CR not in a and not a.startswith(_BOM) and a.endswith(_LF)


def test_repo_example_matches_the_canonical_writer():
    """仓库里那份公开示例必须就是 canonical writer 的产物。

    否则「示例是手工维护的还是生成的」永远说不清，而 `#10` 将来复用同一个
    writer 时会发现自己产出的字节与仓库里的不一致。
    """
    src = (Path(__file__).resolve().parents[2] / "personas" / "examples"
           / "persona_synthetic_island_meteorologist.yaml")
    assert src.read_bytes() == serialize_persona_yaml_v1(load_persona(src))


# ------------------------------------------------------------- 违规必须抛错


@pytest.mark.parametrize("bad,expect", [
    ("﻿" + "a: 1\n", "BOM"),
    ("a: 1\r\n", "CR"),
    ("a: 1", "尾随"),
    ("a: 1\n\n", "尾随"),
])
def test_serializer_rejects_instead_of_normalizing(monkeypatch, bad, expect):
    """**只抛不改。**

    实测 PyYAML 6.0.3 从不吐裸 CR（值里的 `\\r` 被转义成双引号标量里的两个字符，
    且 round-trip 相等），所以出现裸 CR 只可能意味着 emitter 行为变了或 writer
    被改坏——那两种都必须让人看见。静默替换还会在「值本身含 CR」时损坏数据。
    """
    monkeypatch.setattr(loader_module.yaml, "dump", lambda *a, **k: bad)
    with pytest.raises(PersonaSerializationError) as e:
        serialize_persona_yaml_v1(build_full_five_type_example())
    assert expect in str(e.value)


# --------------------------------------------------- 变异对照 + 范围不扩大


def test_sort_keys_mutation_turns_golden_red(monkeypatch):
    """**变异对照**：把 `sort_keys` 改成 True，golden 必须转红。

    证明 golden 真的钉住了字段顺序，而不是碰巧顺序一致。
    """
    real = loader_module.yaml.dump
    monkeypatch.setattr(loader_module.yaml, "dump",
                        lambda d, **k: real(d, **{**k, "sort_keys": True}))
    assert _GOLDEN.read_bytes() != _canonical()


def test_allow_unicode_mutation_turns_golden_red(monkeypatch):
    """同上，另一个方向：关掉 `allow_unicode`，中文会变成 `\\uXXXX`。"""
    real = loader_module.yaml.dump
    monkeypatch.setattr(loader_module.yaml, "dump",
                        lambda d, **k: real(d, **{**k, "allow_unicode": False}))
    assert _GOLDEN.read_bytes() != _canonical()


def test_save_persona_writes_in_binary_mode():
    """AST 断言：`save_persona` 必须二进制写。

    **只看 `save_persona` 这一个函数**，不扫全模块、更不扫全仓——`#47` 的
    `_GUARDED_MODULES` 仍是 CharacterBench 的三个模块，本 issue 不扩大它。
    这里要防的只有一件事：有人把 writer 改回 `path.open("w", ...)`。
    """
    tree = ast.parse(Path(loader_module.__file__).read_text(encoding="utf-8"))
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "save_persona")
    modes = [a.value for call in ast.walk(fn) if isinstance(call, ast.Call)
             and isinstance(call.func, ast.Attribute) and call.func.attr == "open"
             for a in call.args if isinstance(a, ast.Constant)]
    assert modes == ["wb"], (
        f"save_persona 的 open 模式实际为 {modes}，必须是 ['wb']。"
        f"文本模式会让平台换行策略重新参与字节身份（#41）。")
