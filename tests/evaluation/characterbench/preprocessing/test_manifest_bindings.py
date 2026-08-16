"""manifest 具名绑定与 source scope 的真实派生（`#6B-3c`）。

## 具名绑定是**投影**，不是第二权威

`artifact_manifest.json` 已经在 `source_file.sha256` 与 `artifacts[*].sha256` 里保存了
真实值，但下游要绑定就得知道去哪个嵌套键里捞——那正是 `#6B-2` 消除的「权威在，但
没人知道在哪」。本步补的是**具名顶层绑定**：

```text
input_sha256              ← source_file.sha256
processed_records_sha256  ← artifacts["all_processed_records.json"].sha256   （v0.3）
review_task_queue_sha256  ← artifacts["characterbench_review_queue.json"].sha256（v0.3）
reviewed_records_sha256   ← artifacts["all_reviewed_records.json"].sha256     （v1.2）
```

**每一条都必须由同一次构建的统计投影得到**，不得重算、不得硬编码。本文件对两侧做
恒等交叉核对；真正被禁止的是将来有人写 `EXPECTED_INPUT_SHA = "0804…"` 那种独立镜像
——那由 `#6B-2` 的门禁挡住。

## `input_sha256` 是 **stage-relative** 的

    A1 manifest.input_sha256              = 原始 CharacterBench 文件
    A1 manifest.processed_records_sha256  = all_processed_records.json
    A3 layer1_v4_N.input_sha256           = all_processed_records.json

统一语义是「**本 manifest 所属 stage 的直接输入**」。于是得到一条干净的跨阶段合同：

    A1.processed_records_sha256 == A3.input_sha256

比给每个 stage 发明 `source_input_sha256` / `layer1_input_sha256` 更容易扩展。

## 只带能本地投影的绑定

v1.2 的 `artifacts` 里**没有** `all_processed_records.json`、也没有队列文件，因此它不带
`processed_records_sha256` / `review_task_queue_sha256`。把它们塞进去需要跨 stage 传参，
等于在一个**没有产出该文件**的 manifest 里放另一个 stage 值的去规范化副本——那是往
第二权威方向走了一步。A1→A3 桥只需要 v0.3 那一侧（A3 消费的就是 v0.3 产物）。

代价写清楚：只持有 `v1.2/` 的消费者无法回溯是哪份 v0.3；它能拿到的是同一个
`source_file` 与 `decision_source`。

## `preprocessing_pipeline_version` 是**本步新建的独立 authority**

`#6` 把它定义为「清洗与结构化规则版本」，而仓库现存的 `processing_version`
（`0.3.0` / `1.2.0`）描述的是**产物 / schema release**。拿后者去填前者，等于把 artifact
version 重新包装成 rule version——正是 `#6B-3` 删掉 `rule_version` 时拒绝过的事。

所以这里**正式建立一个新维度**，并且**不声称恢复一个历史上本来就不存在的版本号**。
何时 bump 是治理规则，机器无法校验，因此写进生产常量的注释里。

## `decision_source`：baseline 不伪造

没有发生裁决应用，就不存在这段 lineage。给 v0.3 的 manifest 塞一块字段全为 null 的
decision metadata，与给无裁决记录挂空 provenance 是同一类错误。
"""
from __future__ import annotations

from evaluation.characterbench.preprocessing.source_adapters import (
    BOT_ADAPTER,
    BOT_SOURCE_ID,
    materialize_source_views,
)

import json
from pathlib import Path

import pytest

from evaluation.characterbench.preprocessing import characterbench_pipeline as pipeline
from evaluation.characterbench.preprocessing.private_assets import (
    CLASSIFICATION_LEXICON_SCHEMA_VERSION,
    DECISION_TASK_TYPES,
    MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
    OVERRIDE_GROUPS,
    classification_lexicon_payload_sha256,
    load_classification_lexicon,
    load_manual_review_decision_asset,
    manual_review_decision_payload_sha256,
)
from tests.evaluation.characterbench.release_manifest_authority import authority

PROJECT_ROOT = Path(__file__).resolve().parents[4]

# 测试自带一份冻结，再与生产声明交叉核对（两边一起漂移就等于没有断言）。
EXPECTED_BASELINE_BINDINGS = ("input_sha256", "processed_records_sha256",
                              "review_task_queue_sha256", "preprocessing_pipeline_version")
EXPECTED_REVIEWED_BINDINGS = ("input_sha256", "reviewed_records_sha256",
                              "preprocessing_pipeline_version", "decision_source")
EXPECTED_DECISION_SOURCE_FIELDS = ("asset_type", "schema_version",
                                   "artifact_version", "artifact_sha256")
EXPECTED_PREPROCESSING_PIPELINE_VERSION = "characterbench_preprocessing_v1"

_FACTS = ("这是一段足够长的合成人物描述文本内容用于通过最短长度门槛检查。"
          "它有第二句同样足够长的合成描述文本内容。"
          "它还有第三句同样足够长的合成描述文本内容。")


def _dialogue(name: str) -> list[dict]:
    turns: list[dict] = []
    for i in range(5):
        turns.append({"speaker": "合成用户", "text": f"这是第{i}轮合成提问。"})
        if i < 4:
            turns.append({"speaker": name, "text": f"这是第{i}轮合成回答。"})
    return turns


def _raw_input(tmp_path: Path, filename: str = "raw_probe.json") -> Path:
    data = [{
        "character_name": name,
        "user_name": "合成用户",
        "character_profile": _FACTS if name != "SYN_B" else _FACTS + "（未闭合括号。",
        "messages": {"output": {"query": "请问你的合成设定是什么？",
                                "answer": "合成的参考答案内容。"}},
        "response_messages": {"response": "这是合成的角色回复内容。"},
        "dialogue": _dialogue(name),
        "annotation_score": 4,
    } for name in ("SYN_A", "SYN_B", "SYN_C")]
    p = tmp_path / filename
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def _lexicon(tmp_path: Path):
    payload = {
        "schema_version": CLASSIFICATION_LEXICON_SCHEMA_VERSION,
        "artifact_version": "bind-lex-0.1",
        "known_ip_names": [], "known_real_or_historical_names": [], "known_non_human_names": [],
        "non_human_subcategory_overrides": {g: [] for g in OVERRIDE_GROUPS},
    }
    payload["payload_sha256"] = classification_lexicon_payload_sha256(payload)
    p = tmp_path / "lex.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_classification_lexicon(p)


def _asset(tmp_path: Path, queue: list[dict]):
    entries = [{"record_uid": e["record_uid"], "task_type": t,
                "decision": "approved" if t == "quality" else "keep_existing",
                "note": "合成裁决说明。"}
               for e in queue for t in DECISION_TASK_TYPES]
    payload = {
        "schema_version": MANUAL_REVIEW_DECISION_SCHEMA_VERSION,
        "artifact_version": "bind-dec-0.1",
        "reviewer": "SYNTHETIC_REVIEWER",
        "review_basis": "合成测试用审核依据说明。",
        "entries": entries,
    }
    payload["payload_sha256"] = manual_review_decision_payload_sha256(payload)
    p = tmp_path / "dec.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_manual_review_decision_asset(p)


@pytest.fixture
def exported(tmp_path):
    """真跑一次两阶段导出，返回两份 manifest 与两份 report。"""
    source = _raw_input(tmp_path)
    raw = json.loads(source.read_text(encoding="utf-8"))
    v02 = pipeline.build_v02(raw, source_id=BOT_SOURCE_ID, lexicon=_lexicon(tmp_path),
                             source_scope=pipeline.source_file_scope(source))
    asset = _asset(tmp_path, v02["review_queue"])
    decisions = pipeline.materialize_manual_review_decisions(v02["review_queue"], asset)
    v10 = pipeline.build_v10(v02, decisions, asset=asset)

    out02 = tmp_path / pipeline.A1_RULE_BASELINE_DIRNAME
    out10 = tmp_path / pipeline.A1_REVIEWED_DIRNAME
    pipeline.export_v02(v02, out02, source)
    pipeline.export_v10(v10, out10, source, asset=asset)

    def load(p):
        return json.loads(p.read_text(encoding="utf-8"))

    return {
        "source": source,
        "asset": asset,
        "m02": load(out02 / "artifact_manifest.json"),
        "m10": load(out10 / "artifact_manifest.json"),
        "r02": load(out02 / "processing_report.json"),
        "r10": load(out10 / "processing_report.json"),
    }


# ------------------------------------------------- 1 · 具名绑定是纯本地投影


def test_baseline_manifest_carries_the_frozen_binding_set(exported):
    m = exported["m02"]
    missing = [k for k in EXPECTED_BASELINE_BINDINGS if k not in m]
    assert not missing, f"v0.3 manifest 缺少具名绑定：{missing}"
    assert pipeline.BASELINE_MANIFEST_BINDINGS == EXPECTED_BASELINE_BINDINGS


def test_reviewed_manifest_carries_the_frozen_binding_set(exported):
    m = exported["m10"]
    missing = [k for k in EXPECTED_REVIEWED_BINDINGS if k not in m]
    assert not missing, f"v1.2 manifest 缺少具名绑定：{missing}"
    assert pipeline.REVIEWED_MANIFEST_BINDINGS == EXPECTED_REVIEWED_BINDINGS


def test_named_shas_are_projections_of_the_same_build(exported):
    """**每一条具名 SHA 都必须与它投影自的那个嵌套值逐字相等。**

    这是「去规范化绑定接口」与「第二权威」的分界：投影允许，重算或硬编码不允许。
    """
    m02, m10 = exported["m02"], exported["m10"]
    assert m02["input_sha256"] == m02["source_file"]["sha256"]
    assert m02["processed_records_sha256"] == \
        m02["artifacts"]["all_processed_records.json"]["sha256"]
    assert m02["review_task_queue_sha256"] == \
        m02["artifacts"]["characterbench_review_queue.json"]["sha256"]
    assert m10["input_sha256"] == m10["source_file"]["sha256"]
    assert m10["reviewed_records_sha256"] == \
        m10["artifacts"]["all_reviewed_records.json"]["sha256"]


def test_reviewed_manifest_does_not_claim_baseline_only_bindings(exported):
    """v1.2 不带它无法本地投影的绑定。

    塞进去需要跨 stage 传参，等于在没有产出该文件的 manifest 里放另一个 stage 值的
    去规范化副本。A1→A3 桥只需要 v0.3 那一侧。
    """
    for key in ("processed_records_sha256", "review_task_queue_sha256"):
        assert key not in exported["m10"], (
            f"v1.2 manifest 出现了它无法本地投影的 {key}")


# --------------------------------------------------- 2 · decision lineage


def test_reviewed_manifest_records_the_decision_asset_identity(exported):
    src = exported["m10"]["decision_source"]
    assert tuple(src) == EXPECTED_DECISION_SOURCE_FIELDS
    asset = exported["asset"]
    assert src["asset_type"] == "manual_review_decisions"
    assert src["schema_version"] == asset.schema_version
    assert src["artifact_version"] == asset.artifact_version
    assert src["artifact_sha256"] == asset.payload_sha256


def test_baseline_manifest_never_fabricates_decision_lineage(exported):
    """没发生裁决应用，就不存在这段 lineage——**不塞一块全 null 的块**。"""
    assert "decision_source" not in exported["m02"], (
        "v0.3 manifest 出现了 decision_source；与给无裁决记录挂空 provenance 同类错误")


# ------------------------------- 3 · preprocessing_pipeline_version 是新维度


def test_preprocessing_pipeline_version_is_its_own_authority(exported):
    """**不得等于任何 `processing_version`。**

    拿 artifact/schema release 版本去填「清洗与结构化规则版本」，等于把两件不同的事
    合并成一个字段——`#6B-3` 删 `rule_version` 时拒绝的正是这个。
    """
    assert pipeline.PREPROCESSING_PIPELINE_VERSION == EXPECTED_PREPROCESSING_PIPELINE_VERSION
    for m in (exported["m02"], exported["m10"]):
        assert m["preprocessing_pipeline_version"] == EXPECTED_PREPROCESSING_PIPELINE_VERSION
        assert m["preprocessing_pipeline_version"] != m["processing_version"], (
            "preprocessing_pipeline_version 与 processing_version 取值相同；"
            "它是独立维度，不是 artifact 版本换个名字")
    assert EXPECTED_PREPROCESSING_PIPELINE_VERSION not in (
        pipeline.A1_RULE_BASELINE_VERSION, pipeline.A1_REVIEWED_VERSION)


# ----------------------------------------- 4 · source_file_scope 派生自实际输入


def test_source_file_scope_derives_from_the_actual_input(tmp_path):
    """换个输入文件名，两份 report 都必须跟着变。

    修的是一处与 `#59` reviewer 双权威同型的缺陷：manifest 从实际输入派生
    `source_file.name`，而 report 从源码字面量宣称 scope。它直接阻塞 `#6` 第 9 项
    「新文件接入无需修改源码」——现在换文件必须改那个字符串，报告才不说谎。
    """
    source = _raw_input(tmp_path, "renamed_probe.json")
    raw = json.loads(source.read_text(encoding="utf-8"))
    v02 = pipeline.build_v02(raw, source_id=BOT_SOURCE_ID, lexicon=_lexicon(tmp_path),
                             source_scope=pipeline.source_file_scope(source))
    asset = _asset(tmp_path, v02["review_queue"])
    decisions = pipeline.materialize_manual_review_decisions(v02["review_queue"], asset)
    v10 = pipeline.build_v10(v02, decisions, asset=asset)

    assert v02["report"]["source_file_scope"] == "renamed_probe only"
    assert v10["report"]["source_file_scope"] == "renamed_probe only", \
        "v1.2 没有继承 v0.3 已确定的 scope，说明存在第二个派生点"
    assert "attribute_consistency_bot_test" not in json.dumps(
        [v02["report"], v10["report"]], ensure_ascii=False), \
        "历史输入名仍以字面量形式出现在报告里"


def test_scope_has_a_single_derivation_point():
    """公式只有一个家。v0.3 与 v1.2 各写一遍 `f"{stem} only"` 就是两个实现点。"""
    assert pipeline.source_file_scope(Path("/x/y/attribute_consistency_bot_test.json")) == \
        "attribute_consistency_bot_test only"
    src = Path(pipeline.__file__).read_text(encoding="utf-8")
    assert src.count('" only"') + src.count("' only'") <= 1, \
        "`only` 后缀出现在多处，scope 公式有第二个实现点"


# ------------------------------------ 5 · 跨阶段桥（需要真实数据，允许 skip）


_RAW_SOURCE = PROJECT_ROOT / "data" / "characterbench" / "raw" / "attribute_consistency_bot_test.json"
_LEXICON_PATH = (PROJECT_ROOT / "data" / "characterbench" / "private"
                 / "classification_lexicon.json")
_MISSING = [p.name for p in (_RAW_SOURCE, _LEXICON_PATH) if not p.exists()]


@pytest.mark.skipif(
    bool(_MISSING),
    reason=(f"缺少本地资产 {_MISSING}。data/ 已 gitignore——CharacterBench 没有明确的"
            "再分发许可，原始数据与私有词表都不进仓库。跳过并带原因，未用 --ignore 抹掉。"),
)
def test_a1_processed_records_sha_bridges_to_the_a3_authority(tmp_path):
    """**`A1.processed_records_sha256 == A3.input_sha256`。**

    这条把两个 stage 的 manifest 真正接起来：A3 权威说它消费哪份 A1 产物，A1 manifest
    说它产出了哪份——两边必须是同一个字节身份。任一侧漂移，这条立刻红。

    比较对象两侧都是**现算的**，不含任何 SHA 字面量。
    """
    source = _RAW_SOURCE
    raw = json.loads(source.read_text(encoding="utf-8"))
    v02 = pipeline.build_v02(raw, source_id=BOT_SOURCE_ID, lexicon=load_classification_lexicon(_LEXICON_PATH),
                             source_scope=pipeline.source_file_scope(source))
    out = tmp_path / pipeline.A1_RULE_BASELINE_DIRNAME
    pipeline.export_v02(v02, out, source)
    manifest = json.loads((out / "artifact_manifest.json").read_text(encoding="utf-8"))

    assert manifest["processed_records_sha256"] == authority().input_sha256, (
        "A1 产出的 all_processed_records.json 与 A3 权威登记的 input_sha256 不符；"
        "两个 stage 的身份链断了")
