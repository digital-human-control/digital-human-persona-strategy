"""A1 processed JSON 产物的落盘字节合同（`#35`）。

A1 的产物里有一个特别的：`all_processed_records.json` 是 A3-L1 的固定输入，
它的身份被 `#9` / `#24` / `#35` / `#37` 共同引用为基线锚点。

**该身份的唯一权威是 `audits/layer1_v4_<N>/manifest.json` 里版本号最大的那份。**
本文件从那里读取 SHA 与路径，不再自带常量副本（`#6B-2`）。

> `#6B-2` 之前这里冻结的是 `#39` **之前**的身份，而断言对象是**当前** canonical
> 文件——测试自 `#39` 起就是坏的，被"缺 `data/` 即 skip"掩盖了整整两个 PR 才被
> 挖出来。防复发门禁在
> `tests/evaluation/characterbench/test_a1_identity_authority.py`，那些门禁**不需要
> 真实数据、在 CI 上必须全绿**；只有本文件末尾那条真实产物回归才允许 skip。

## `#35` 当时的实测（历史记录，数值属于 `#39` 之前的那份输入）

实测过一次很不舒服的事实：**那个锚点用当时的 Windows 写入路径复现不出来。**

    payload 本身（json.dumps(...).encode()）  4,425,537 字节  CRLF=0  e24c9256…
    当时的 write_text（Windows）              4,529,832 字节  CRLF=104,295  aff7ffb3…
    当时仓库现存的冻结输入                     4,425,537 字节  CRLF=0  e24c9256…

也就是说 payload 逻辑一直可复现，写盘路径不可复现；那份文件是 LF 纯属它当初
走了别的落盘路径，而 `data/` 被 gitignore，git 不会替它规范化。任何人在 Windows
上重跑一次 A1，那条锚点就失配，且不会有任何测试报警。

"不加结尾 LF" 这条合同就是为此而定：按 v1 序列化，Windows 重新落盘得到的正是
当时那份输入的 SHA，锚点被修复而不是被打断。**上表数值是 `#39` 之前的历史值，
不是当前身份**——当前身份见权威 manifest，本文件不再复述它。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import BOT_SOURCE_ID

import hashlib
import json
from pathlib import Path

import pytest

from evaluation.characterbench.artifact_io import characterbench_pipeline_json_bytes_v1
from evaluation.characterbench.preprocessing import characterbench_pipeline, legacy_rules
from evaluation.characterbench.preprocessing.private_assets import load_classification_lexicon
from tests.evaluation.characterbench.release_manifest_authority import authority

PROJECT_ROOT = Path(__file__).resolve().parents[4]

# 路径与 SHA 都取自权威，**一个字面量都不留**。
#
# 在模块层解析是有意的：权威坏掉时本文件直接 collection error，而不是回落成一个
# 不存在的路径然后安静 skip。静默降级正是 `#6B-2` 在修的那类缺陷，不能在修它的
# 文件里重新引入。具体坏在哪由 `test_a1_identity_authority.py` 逐条报出。
_AUTHORITY = authority()
CANONICAL_INPUT = _AUTHORITY.resolved_input_path(PROJECT_ROOT)
CANONICAL_INPUT_SHA256 = _AUTHORITY.input_sha256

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
    not CANONICAL_INPUT.exists(),
    reason=(
        "缺少本地 CharacterBench canonical 输入（路径由权威 manifest 的 input_file "
        "给出）。data/ 是本地目录且已 gitignore——CharacterBench 没有明确的再分发"
        "许可，原始与派生数据都不进仓库，所以 CI 的全新 checkout 上这个文件永远不"
        "存在。这条 integration 只能在持有该文件的本地环境里跑。不用 --ignore 从 CI "
        "命令里抹掉，是因为那样 CI 输出就看不出它没被验证过；跳过并带原因才是如实"
        "汇报，CI 的 -ra 会把这条打出来。**身份契约本身不靠这条守**——不需要数据的"
        "那几组在 test_a1_identity_authority.py 里，CI 上必须全绿。"
    ),
)
def test_v1_contract_reproduces_the_authoritative_input_identity():
    """v1 合同必须逐字节复现**权威登记的**那份输入。

    这条是"不加结尾 LF"那个决定的唯一硬证据。如果哪天有人给合同加上结尾 LF，
    这条会红，并且红得很具体：长度先差 1。

    只读现存文件并重新序列化，不重跑 A1——重跑需要原始语料，且那属于 A1 自身的
    回归范围，不是 `#35` 要证的事。`#35` 要证的是"同一份 payload 按 v1 落盘 ==
    权威身份"。

    **不再冻结字节数。** SHA 已经完全钉住字节，独立的 `FROZEN_BYTES` 不提供任何
    新信息，只提供一个会过期的镜像。长度断言保留是为了诊断——先比长度再比整块
    bytes，日志清楚得多——但期望值取自 `raw` 自身，不是字面量。
    """
    raw = CANONICAL_INPUT.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == CANONICAL_INPUT_SHA256, (
        "现存 canonical 产物与权威 manifest 登记的 input_sha256 不符；"
        "要么产物被重新生成而 manifest 未更新，要么反之")

    reserialized = characterbench_pipeline_json_bytes_v1(json.loads(raw.decode("utf-8")))
    assert len(reserialized) == len(raw)
    assert reserialized == raw

    assert CRLF not in reserialized
    assert not reserialized.startswith(BOM)
    assert not reserialized.endswith(b"\n")


_RAW_SOURCE = PROJECT_ROOT / "data" / "characterbench" / "raw" / "attribute_consistency_bot_test.json"
_LEXICON_PATH = (PROJECT_ROOT / "data" / "characterbench" / "private"
                 / "classification_lexicon.json")
_REGEN_MISSING = [p.name for p in (CANONICAL_INPUT, _RAW_SOURCE, _LEXICON_PATH)
                  if not p.exists()]


@pytest.mark.skipif(
    bool(_REGEN_MISSING),
    reason=(
        f"缺少本地资产 {_REGEN_MISSING}。data/ 已 gitignore——CharacterBench 没有明确的"
        "再分发许可，原始数据与私有词表都不进仓库，CI 的全新 checkout 上永远不存在。"
        "跳过并带原因，不用 --ignore 从命令里抹掉。"
    ),
)
def test_regenerating_the_baseline_reproduces_the_canonical_artifact_byte_for_byte(tmp_path):
    """**从原始输入重新生成 v0.3，必须与 canonical 产物逐字节相同。**

    这条比"重新序列化现存文件"强一个量级：后者只证明 serializer 自洽，前者证明
    **整条 baseline 链**——清洗、分类、eligibility、键序、版本标注——都没有漂移。

    比较对象是 canonical 文件本身，**不是另存一份 SHA 常量**。`#6B-2` 刚把 A1 身份
    收敛成 manifest-derived authority，这里再冻一个 `EXPECTED_SHA` 就等于当场把它
    重新拆掉；canonical 升级时也不必维护第二套值。

    对 `#6B-3` 而言这是"v0.3 一个字节都不动"的机器证据：baseline 链若被 provenance
    污染，或 `processing_version` 被顺手抬升，这条立刻红。
    """
    lexicon = load_classification_lexicon(_LEXICON_PATH)
    raw = json.loads(_RAW_SOURCE.read_text(encoding="utf-8"))
    result = characterbench_pipeline.build_v02(
        raw, lexicon=lexicon,
        source_scope=characterbench_pipeline.source_file_scope(_RAW_SOURCE),
        source_id=BOT_SOURCE_ID)

    out = tmp_path / characterbench_pipeline.A1_RULE_BASELINE_DIRNAME
    characterbench_pipeline.export_v02(result, out, _RAW_SOURCE)
    regenerated = (out / CANONICAL_INPUT.name).read_bytes()
    canonical = CANONICAL_INPUT.read_bytes()

    assert len(regenerated) == len(canonical), (
        f"重新生成的 baseline 产物长度 {len(regenerated)} != canonical {len(canonical)}")
    assert regenerated == canonical, (
        "重新生成的 baseline 产物与 canonical 文件字节不同；"
        "**不要接受新基线**——先查是什么改变了 v0.3 链")
