"""A1 processed JSON 产物的落盘字节合同（#35）。

A1 的产物里有一个特别的：`all_processed_records.json` 是 A3-L1 的固定输入，
它的 `sha256 = e24c9256…` 被 `#9` / `#24` / `#35` / `#37` 共同引用为基线锚点。

实测过一次很不舒服的事实：**那个锚点用当时的 Windows 写入路径复现不出来。**

    payload 本身（json.dumps(...).encode()）  4,425,537 字节  CRLF=0  e24c9256…
    当时的 write_text（Windows）              4,529,832 字节  CRLF=104,295  aff7ffb3…
    仓库现存冻结输入                          4,425,537 字节  CRLF=0  e24c9256…

也就是说 payload 逻辑一直可复现，写盘路径不可复现；现存文件是 LF 纯属它当初
走了别的落盘路径，而 `data/` 被 gitignore，git 不会替它规范化。任何人在 Windows
上重跑一次 A1，那条锚点就失配，且不会有任何测试报警。

"不加结尾 LF" 这条合同就是为此而定：按 v1 序列化，Windows 重新落盘得到的正是
`e24c9256…`，锚点被修复而不是被打断。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from evaluation.characterbench.artifact_io import characterbench_pipeline_json_bytes_v1
from evaluation.characterbench.preprocessing import characterbench_pipeline, legacy_rules

PROJECT_ROOT = Path(__file__).resolve().parents[4]
FROZEN_INPUT = PROJECT_ROOT / "data" / "characterbench" / "processed" / "all_processed_records.json"

FROZEN_SHA256 = "e24c925692fea95e12e9c3efdd179c8c8d153131f0dde5fc2741213eec34899f"
FROZEN_BYTES = 4425537

BOM = b"\xef\xbb\xbf"
CRLF = b"\r\n"

# 两个模块各有一份 write_json。它们不完全相同——characterbench_pipeline 的那份
# 多一行 parent.mkdir()，legacy_rules 的没有——所以不合并成一个，只让两者共用
# 同一个字节 serializer。
_WRITE_JSON_HELPERS = (
    pytest.param(characterbench_pipeline.write_json, id="characterbench_pipeline"),
    pytest.param(legacy_rules.write_json, id="legacy_rules"),
)

_PAYLOAD = {"records": [{"角色": "测试人物甲", "facts": ["事实一", "事实二"]}], "count": 1}


@pytest.mark.parametrize("write_json", _WRITE_JSON_HELPERS)
def test_write_json_matches_frozen_serializer_byte_for_byte(write_json, tmp_path):
    """两份 write_json 落盘字节都必须等于冻结 serializer 的输出。

    这条比"不含 CRLF"强：它同时钉住 indent、separators、键顺序和结尾 LF，
    并且保证两个模块走的是同一条写盘路径，不会各自漂移。
    """
    path = tmp_path / "out.json"
    write_json(path, _PAYLOAD)
    assert path.read_bytes() == characterbench_pipeline_json_bytes_v1(_PAYLOAD)


@pytest.mark.parametrize("write_json", _WRITE_JSON_HELPERS)
def test_write_json_contains_no_crlf(write_json, tmp_path):
    path = tmp_path / "out.json"
    write_json(path, _PAYLOAD)
    raw = path.read_bytes()
    assert raw.count(b"\n") > 0, "输出没有换行，断言会空转"
    assert CRLF not in raw
    assert b"\r" not in raw


@pytest.mark.parametrize("write_json", _WRITE_JSON_HELPERS)
def test_write_json_has_no_trailing_lf(write_json, tmp_path):
    path = tmp_path / "out.json"
    write_json(path, _PAYLOAD)
    assert not path.read_bytes().endswith(b"\n")


@pytest.mark.parametrize("write_json", _WRITE_JSON_HELPERS)
def test_write_json_has_no_bom(write_json, tmp_path):
    path = tmp_path / "out.json"
    write_json(path, _PAYLOAD)
    raw = path.read_bytes()
    assert not raw.startswith(BOM)
    assert raw.startswith(b"{")


def test_characterbench_pipeline_write_json_still_creates_parent_dir(tmp_path):
    """characterbench_pipeline 那份 write_json 会建父目录，legacy_rules 那份不会。

    这个差异是既有行为，#35 只改落盘编码，不改建目录语义。钉住它，
    免得"统一两份实现"时顺手把调用方依赖的 mkdir 删掉。
    """
    path = tmp_path / "nested" / "deeper" / "out.json"
    characterbench_pipeline.write_json(path, {"a": 1})
    assert path.exists()


# --------------------------------------------------------------------------
# 真实数据 integration。CI 上必然跳过，只在持有本地 data/ 的环境里跑。
# --------------------------------------------------------------------------


@pytest.mark.skipif(
    not FROZEN_INPUT.exists(),
    reason=(
        "缺少本地 CharacterBench 冻结输入 data/characterbench/processed/"
        "all_processed_records.json。data/ 是本地目录且已 gitignore——CharacterBench "
        "没有明确的再分发许可，原始与派生数据都不进仓库，所以 CI 的全新 checkout "
        "上这个文件永远不存在，git worktree 里也不存在。这条 integration 只能在持有"
        "该文件的本地环境里跑。不用 --ignore 从 CI 命令里抹掉，是因为那样 CI 输出就"
        "看不出它没被验证过；跳过并带原因才是如实汇报，CI 的 -ra 会把这条打出来。"
    ),
)
def test_v1_contract_reproduces_frozen_input_sha256():
    """v1 合同必须逐字节复现冻结输入 e24c9256…。

    这条是"不加结尾 LF"那个决定的唯一硬证据。如果哪天有人给合同加上结尾 LF，
    这条会红，并且红得很具体：4,425,538 != 4,425,537。

    只读现存文件并重新序列化，不重跑 A1——重跑需要原始语料，且那属于 A1 自身的
    回归范围，不是 #35 要证的事。#35 要证的是"同一份 payload 按 v1 落盘 == 冻结
    字节"。
    """
    raw = FROZEN_INPUT.read_bytes()
    assert len(raw) == FROZEN_BYTES
    assert hashlib.sha256(raw).hexdigest() == FROZEN_SHA256

    reserialized = characterbench_pipeline_json_bytes_v1(json.loads(raw.decode("utf-8")))
    assert len(reserialized) == FROZEN_BYTES
    assert hashlib.sha256(reserialized).hexdigest() == FROZEN_SHA256
    assert reserialized == raw

    assert CRLF not in reserialized
    assert not reserialized.startswith(BOM)
    assert not reserialized.endswith(b"\n")
