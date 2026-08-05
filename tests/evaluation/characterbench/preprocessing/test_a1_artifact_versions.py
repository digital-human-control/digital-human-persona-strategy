"""#39：A1 正式产物的版本标注必须与它实际的结构一致。

processing_version 的含义是"当前这条完整记录符合哪个正式发布合同"，不是
"最早由哪段代码产生"。所以中间结构不带版本、两条发布链各自赋值、发布出口
再断言一次——三层加起来才能保证不会出现"字段集合是 A、版本号写着 B"的产物。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import pytest

from evaluation.characterbench.preprocessing.characterbench_pipeline import (
    A1_REVIEWED_DIRNAME,
    A1_REVIEWED_VERSION,
    A1_RULE_BASELINE_DIRNAME,
    A1_RULE_BASELINE_VERSION,
    _assert_processing_version,
    build_v02,
    build_v10,
    default_manual_review_decisions,
    export_v02,
    export_v10,
)
from evaluation.characterbench.preprocessing.legacy_rules import process_records

_RAW = [
    {
        "character_name": "张三",
        "character_profile": "张三是一名资深的机械工程师，出生于南方沿海城市，性格沉稳内敛，业余时间喜欢修复老式钟表。",
        "user_name": "用户",
        "messages": {"output": {"query": "你平时做什么？", "answer": "我修钟表。", "domain": "身份背景"}},
        "response_messages": {"response": "我平时在修老式钟表。"},
        "dialogue": [{"speaker": "user", "text": f"第{i}句"} for i in range(6)],
        "annotation_score": 4,
    },
    {
        "character_name": "李四",
        "character_profile": "李四是一名远洋船长，热爱航海与天文观测，脾气火爆但重情义，常年在海上生活。",
        "user_name": "用户",
        "messages": {"output": {"query": "你在哪工作？", "answer": "在海上。", "domain": "经历"}},
        "response_messages": {"response": "我常年在海上。"},
        "dialogue": [{"speaker": "user", "text": f"第{i}句"} for i in range(6)],
        "annotation_score": 1,
    },
]


def test_intermediate_structure_carries_no_release_version():
    """process_records() 的输出字段集合小于任何正式产物，不得冒充发布版本。"""
    records, _ = process_records([dict(r) for r in _RAW])
    assert records
    assert all(
        "processing_version" not in record["processing_metadata"]
        for record in records
    )


def test_v03_builder_assigns_baseline_version_everywhere():
    result = build_v02([dict(r) for r in _RAW])
    assert all(
        record["processing_metadata"]["processing_version"] == A1_RULE_BASELINE_VERSION
        for record in result["records"]
    )
    assert result["report"]["processing_version"] == A1_RULE_BASELINE_VERSION


def test_v11_builder_assigns_reviewed_version_everywhere():
    v02 = build_v02([dict(r) for r in _RAW])
    reviewed = build_v10(v02, default_manual_review_decisions(v02["review_queue"]))
    assert all(
        record["processing_metadata"]["processing_version"] == A1_REVIEWED_VERSION
        for record in reviewed["records"]
    )
    assert reviewed["report"]["processing_version"] == A1_REVIEWED_VERSION


@pytest.mark.parametrize(
    "dirname, version",
    [
        (A1_RULE_BASELINE_DIRNAME, A1_RULE_BASELINE_VERSION),
        (A1_REVIEWED_DIRNAME, A1_REVIEWED_VERSION),
    ],
)
def test_dirname_and_version_stay_in_step(dirname, version):
    """目录名与版本号成对抽出，防止 processing_version=0.3.0 却导出到 v0.2/。"""
    assert dirname == "v" + version.rsplit(".", 1)[0]


def test_exported_records_report_and_manifest_agree(tmp_path):
    """真正导出一次，断言记录、report、artifact_manifest 三处版本一致。"""
    import json

    source = tmp_path / "src.json"
    source.write_text(json.dumps(_RAW, ensure_ascii=False), encoding="utf-8")

    v02 = build_v02([dict(r) for r in _RAW])
    out02 = tmp_path / A1_RULE_BASELINE_DIRNAME
    export_v02(v02, out02, source)

    records = json.loads((out02 / "all_processed_records.json").read_text(encoding="utf-8"))
    report = json.loads((out02 / "processing_report.json").read_text(encoding="utf-8"))
    manifest = json.loads((out02 / "artifact_manifest.json").read_text(encoding="utf-8"))

    assert all(r["processing_metadata"]["processing_version"] == A1_RULE_BASELINE_VERSION for r in records)
    assert report["processing_version"] == A1_RULE_BASELINE_VERSION
    assert manifest["processing_version"] == A1_RULE_BASELINE_VERSION

    reviewed = build_v10(v02, default_manual_review_decisions(v02["review_queue"]))
    out10 = tmp_path / A1_REVIEWED_DIRNAME
    export_v10(reviewed, out10, source)

    r10 = json.loads((out10 / "all_reviewed_records.json").read_text(encoding="utf-8"))
    rep10 = json.loads((out10 / "processing_report.json").read_text(encoding="utf-8"))
    man10 = json.loads((out10 / "artifact_manifest.json").read_text(encoding="utf-8"))

    assert all(r["processing_metadata"]["processing_version"] == A1_REVIEWED_VERSION for r in r10)
    assert rep10["processing_version"] == A1_REVIEWED_VERSION
    assert man10["processing_version"] == A1_REVIEWED_VERSION


def test_export_fails_fast_when_version_missing(tmp_path):
    """未来第三个 builder 漏设版本时，必须在写任何文件之前就失败。"""
    v02 = build_v02([dict(r) for r in _RAW])
    del v02["records"][0]["processing_metadata"]["processing_version"]

    source = tmp_path / "src.json"
    source.write_text("[]", encoding="utf-8")

    out = tmp_path / "broken"
    with pytest.raises(ValueError, match="processing_version mismatch"):
        export_v02(v02, out, source)

    assert not (out / "all_processed_records.json").exists(), (
        "断言必须在写盘之前，否则产物已经落地才报错"
    )


def test_guard_reports_the_offending_index():
    records = [
        {"processing_metadata": {"processing_version": A1_RULE_BASELINE_VERSION}},
        {"processing_metadata": {"processing_version": "9.9.9"}},
    ]
    with pytest.raises(ValueError, match=r"record #1"):
        _assert_processing_version(records, A1_RULE_BASELINE_VERSION)


def test_processing_version_stays_the_first_metadata_key():
    """键序进字节，所以键位是产物身份的一部分。

    实测过一次：把 processing_version 从中间结构挪到 builder 里赋值后，它从
    processing_metadata 的第 0 位跑到了第 12 位（新增键会追加到赋值处），
    字节数一模一样但 SHA 全变。当时差点把一次纯键位移动混进"新增
    mapping_eligibility"的 SHA 变化里，两者再也分不开。

    v0.2 起它一直是首个键，保持首位才能让相邻两个产物版本逐键对比。
    """
    result = build_v02([dict(r) for r in _RAW])
    for record in result["records"]:
        keys = list(record["processing_metadata"])
        assert keys[0] == "processing_version", (
            f"processing_version 必须是 processing_metadata 的第一个键，实际在第 "
            f"{keys.index('processing_version')} 位"
        )


def test_mapping_eligibility_sits_next_to_quality_assessment():
    """两者是平级的独立判断，位置相邻是这层语义的可视表达（#39）。"""
    result = build_v02([dict(r) for r in _RAW])
    keys = list(result["records"][0]["processing_metadata"])
    assert keys.index("mapping_eligibility") == keys.index("quality_assessment") + 1
