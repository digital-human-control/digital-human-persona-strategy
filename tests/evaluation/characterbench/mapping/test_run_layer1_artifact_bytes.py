"""A3-L1 三个 JSON 产物的落盘字节合同（#35）。

## 这组测试在两个平台上的强度不同，这是本 issue 的性质决定的，不是缺陷

`Path.write_text()` 的换行翻译**只在 Windows 上发生**。修复前后，Linux 落盘
字节完全相同。所以下面这些字节断言：

    Windows  修复前红、修复后绿   —— 真正抓住了缺陷
    Ubuntu   修复前后都绿         —— 只是回归护栏

CI 只有 ubuntu-latest（`.github/workflows/python-ci.yml:30`），因此**在 CI 里
这组测试证明不了修复有效**，它证明的是"以后没人把它改回去"。真正在 CI 里有
牙齿的是 `test_artifact_io_gate.py` 的静态门禁——它在两个平台上行为一致。

两者缺一不可：字节断言防运行时回归，静态门禁防写法回归。

## 为什么不比对"重排输入后字节一致"

`promotion_failures.json` 的元素顺序跟着 `grouped.items()` 的插入序走
（`run_layer1.py` 的 promote 循环），而那是记录输入顺序的函数。同一份输入
重复跑字节稳定，但换个输入顺序不保证——那属于 `test_run_layer1_determinism.py`
既有的覆盖范围，且与 #35 无关。这里只钉"同一输入重复跑字节稳定"。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from evaluation.characterbench.artifact_io import characterbench_pipeline_json_bytes_v1
from evaluation.characterbench.mapping.run_layer1 import run
from evaluation.characterbench.preprocessing.legacy_rules import (
    MAPPING_ELIGIBILITY_SCHEMA_VERSION,
)

BOM = b"\xef\xbb\xbf"
CRLF = b"\r\n"

# #35 只管这三个 JSON。CSV 与 personas_preview/*.yaml 明确不在范围内：
# CSV 的 \r\n 是 csv 模块按 RFC 4180 自己写的终止符，且 newline="" 已经钉住，
# 本来就是跨平台确定的；YAML 走 persona_schema/loader.py，属于独立后续项。
_JSON_ARTIFACTS = ("layer1_candidates.json", "layer1_summary.json")


def _fake_full_record(character_name: str, record_uid: str, facts: list[str],
                      raw_domain: str = "身份背景", annotation_score: int = 3,
                      profile_text: str = "") -> dict:
    return {
        "character_profile": profile_text or f"{character_name}的简介文本占位",
        "annotation_score": annotation_score,
        "processing_metadata": {
            "normalized_character_name": character_name,
            "record_uid": record_uid,
            "domain_metadata": {"raw_domain": raw_domain},
            "cleaned_profile_facts": facts,
            "quality_assessment": {"semantic_support_review_pending": False},
            "mapping_eligibility": {
                "schema_version": MAPPING_ELIGIBILITY_SCHEMA_VERSION,
                "status": "eligible",
                "reasons": [],
            },
        },
    }


def _build_dataset() -> list[dict]:
    return [
        _fake_full_record("张三", "uid_001", ["性格开朗热情", "妈妈是李红"], annotation_score=1),
        _fake_full_record("李四", "uid_002", ["朋友是王五", "喜欢弹吉他"]),
        _fake_full_record("赵六", "uid_005", ["妻子是钱七"]),
    ]


def _run_once(tmp_path: Path, name: str) -> Path:
    input_path = tmp_path / f"{name}_in.json"
    input_path.write_text(json.dumps(_build_dataset(), ensure_ascii=False), encoding="utf-8")
    output_dir = tmp_path / f"{name}_out"
    run(input_path, output_dir)
    return output_dir


def test_json_artifacts_contain_no_crlf(tmp_path):
    """本 issue 的核心断言。先确认输出里确实有换行，否则空文件也能"不含 CRLF"。"""
    output_dir = _run_once(tmp_path, "a")
    for name in _JSON_ARTIFACTS:
        raw = (output_dir / name).read_bytes()
        assert raw.count(b"\n") > 0, f"{name} 没有换行，断言会空转"
        assert CRLF not in raw, f"{name} 含 CRLF，落盘走了文本模式"
        assert b"\r" not in raw, f"{name} 含裸 CR"


def test_json_artifacts_have_no_trailing_lf(tmp_path):
    """无结尾 LF 是身份合同：A1 冻结输入 e24c9256… 对应的正是无结尾 LF 的字节。
    三个产物统一走同一个 serializer，所以这里的约定必须和 A1 一致。"""
    output_dir = _run_once(tmp_path, "a")
    for name in _JSON_ARTIFACTS:
        raw = (output_dir / name).read_bytes()
        assert not raw.endswith(b"\n"), f"{name} 追加了结尾 LF"


def test_json_artifacts_have_no_bom(tmp_path):
    output_dir = _run_once(tmp_path, "a")
    for name in _JSON_ARTIFACTS:
        raw = (output_dir / name).read_bytes()
        assert not raw.startswith(BOM), f"{name} 带 BOM"


def test_json_artifacts_match_the_frozen_serializer_byte_for_byte(tmp_path):
    """落盘字节必须与 `characterbench_pipeline_json_bytes_v1` 的输出完全相同。

    这条是全组最有力的一条：它不只说"没有 CRLF"，而是说"落盘走的就是那个
    冻结 serializer，没有第二条写盘路径"。indent、separators、键顺序、结尾 LF
    任何一项被改动都会让它红。
    """
    output_dir = _run_once(tmp_path, "a")
    for name in _JSON_ARTIFACTS:
        raw = (output_dir / name).read_bytes()
        parsed = json.loads(raw.decode("utf-8"))
        assert raw == characterbench_pipeline_json_bytes_v1(parsed), (
            f"{name} 的落盘字节与冻结 serializer 不符"
        )


def test_repeated_runs_produce_identical_bytes(tmp_path):
    """同一份输入跑两次，三个 JSON 产物字节必须逐一相同。"""
    first = _run_once(tmp_path, "first")
    second = _run_once(tmp_path, "second")
    for name in _JSON_ARTIFACTS:
        assert (first / name).read_bytes() == (second / name).read_bytes(), (
            f"{name} 两次运行字节不一致"
        )


# --------------------------------------------------------------------------
# promotion_failures.json：固定输入下根本不生成，必须单独构造
# --------------------------------------------------------------------------


def _force_promotion_failure(monkeypatch):
    """让 promote_auto_mapped 对每个 persona 都抛 PromotionError。

    这里用 monkeypatch 而不是构造真实数据，是因为 PromotionError 的两条触发路径
    （`constraint_type_candidate` 不被识别、schema 构造被拒）都是"不应该发生"的
    内部不一致状态——真实映射链产不出来，`promote.py:69,75` 的注释也是这么写的。

    被测对象是**产物落盘路径**，不是 promotion 逻辑本身：只要 promotion_failures
    非空，run() 就会写这个文件，这条测的是那个文件的字节合同。
    """
    from evaluation.characterbench.mapping import run_layer1 as sut

    def _always_fail(persona_id, candidates):
        raise sut.PromotionError(f"{persona_id}: 合成用例强制失败")

    monkeypatch.setattr(sut, "promote_auto_mapped", _always_fail)


def _run_expecting_failures(tmp_path, monkeypatch, name: str) -> Path:
    from evaluation.characterbench.mapping.run_layer1 import PromotionError

    _force_promotion_failure(monkeypatch)
    input_path = tmp_path / f"{name}_in.json"
    input_path.write_text(json.dumps(_build_dataset(), ensure_ascii=False), encoding="utf-8")
    output_dir = tmp_path / f"{name}_out"
    # run() 写完 promotion_failures.json 后会抛，这是既有行为
    with pytest.raises(PromotionError):
        run(input_path, output_dir)
    return output_dir


def test_promotion_failures_artifact_is_actually_produced(tmp_path, monkeypatch):
    """先证明合成用例真的产出了这个文件。

    固定输入 e24c9256… 下没有任何 promotion failure，该产物不生成——所以
    "三个产物 golden bytes 一致"这条验收在真实输入上只能覆盖两个。这条测试
    存在的意义就是补上第三个，否则那条勾是空勾。
    """
    output_dir = _run_expecting_failures(tmp_path, monkeypatch, "pf")
    path = output_dir / "promotion_failures.json"
    assert path.exists(), "合成用例没有触发 promotion failure，后面的字节断言会空转"
    assert json.loads(path.read_text(encoding="utf-8")), "文件为空数组，同样是空转"


def test_promotion_failures_artifact_has_frozen_byte_contract(tmp_path, monkeypatch):
    output_dir = _run_expecting_failures(tmp_path, monkeypatch, "pf")
    raw = (output_dir / "promotion_failures.json").read_bytes()
    assert raw.count(b"\n") > 0
    assert CRLF not in raw
    assert b"\r" not in raw
    assert not raw.startswith(BOM)
    assert not raw.endswith(b"\n")
    assert raw == characterbench_pipeline_json_bytes_v1(json.loads(raw.decode("utf-8")))


def test_promotion_failures_artifact_is_byte_stable_across_runs(tmp_path, monkeypatch):
    """同一份输入重复跑，字节必须一致。

    刻意不测"重排输入后一致"：这个文件的元素顺序跟着 grouped.items() 的插入序
    走，而那是记录输入顺序的函数。那属于 test_run_layer1_determinism.py 的范围，
    且与 #35 无关。
    """
    first = _run_expecting_failures(tmp_path, monkeypatch, "pf_first")
    second = _run_expecting_failures(tmp_path, monkeypatch, "pf_second")
    assert (first / "promotion_failures.json").read_bytes() == (
        second / "promotion_failures.json"
    ).read_bytes()


def test_promotion_failures_content_has_no_nondeterministic_fields(tmp_path, monkeypatch):
    """产物里不得含时间戳、绝对路径或内存地址——那会让字节稳定性变成假象。

    实测过来源：failure 字符串由 `str(PromotionError)` 与
    `f"{persona_id}: validate()未通过 {problems}"` 构成，`problems` 来自
    `PersonaConstraints.validate()`，是按 all_groups() 与列表顺序追加的有序 list
    （`persona_schema/models.py:373-392`，其中的 `seen` 只做成员判断、从不迭代）。
    这条把那个结论钉住。
    """
    output_dir = _run_expecting_failures(tmp_path, monkeypatch, "pf")
    text = (output_dir / "promotion_failures.json").read_text(encoding="utf-8")
    assert "0x" not in text, "疑似内存地址"
    assert "Traceback" not in text
    assert str(tmp_path) not in text, "泄漏了绝对路径，换台机器跑字节就会变"
    assert "T00:" not in text and "T12:" not in text, "疑似 ISO 时间戳"


# --------------------------------------------------------------------------
# 产物集合的行为断言。静态门禁只能证明"调用了共享 writer"，证明不了
# "每一个该有的产物都真的经它落盘"。这一层用 spy 补上。
# --------------------------------------------------------------------------


def _spy_writer(monkeypatch):
    """替换共享 writer，记录它收到的目标文件名，同时保持真实落盘行为。"""
    from evaluation.characterbench.mapping import run_layer1 as sut
    from evaluation.characterbench.artifact_io import write_characterbench_pipeline_json_v1 as real

    seen: list[str] = []

    def spy(path, value):
        seen.append(Path(path).name)
        real(path, value)

    monkeypatch.setattr(sut, "write_characterbench_pipeline_json_v1", spy)
    return seen


def test_every_json_artifact_goes_through_the_shared_writer(tmp_path, monkeypatch):
    """正常路径下，两个 JSON 产物必须**全部**经共享 writer 落盘。

    这条补的是静态门禁的盲区：AST 只能看到"有调用"，看不到"哪个产物走了它"。
    刻意不钉调用次数（把三处调用重构成循环是合法改动），而是钉**产物文件名
    集合**——少一个产物必红，重构不误报。
    """
    seen = _spy_writer(monkeypatch)
    _run_once(tmp_path, "spy")
    assert set(seen) == {"layer1_candidates.json", "layer1_summary.json"}, (
        f"经共享 writer 落盘的产物集合不符：{sorted(set(seen))}"
    )


def test_promotion_failures_artifact_also_goes_through_the_shared_writer(tmp_path, monkeypatch):
    """失败路径下第三个产物同样必须经共享 writer。

    固定输入下它根本不生成，所以只有合成失败用例能覆盖到这个出口。
    """
    seen = _spy_writer(monkeypatch)
    _run_expecting_failures(tmp_path, monkeypatch, "spy_pf")
    assert "promotion_failures.json" in seen, (
        f"promotion_failures.json 没有经共享 writer 落盘：{sorted(set(seen))}"
    )


def test_csv_is_not_routed_through_the_json_writer(tmp_path, monkeypatch):
    """CSV 不得混进 JSON 字节合同——它的 \\r\\n 由 csv 模块按 RFC 4180 产生，
    是正确行为。这条钉住"不做"的边界。"""
    seen = _spy_writer(monkeypatch)
    _run_once(tmp_path, "spy_csv")
    assert not any(n.endswith(".csv") for n in seen), f"CSV 被错误地送进 JSON writer：{seen}"


def test_csv_and_yaml_are_left_alone(tmp_path):
    """#35 明确不动 CSV 与 persona preview YAML。

    这条钉住"不做"的边界：CSV 的 \\r\\n 由 csv 模块按 RFC 4180 产生且已被
    newline="" 钉住，是正确行为，不该被本次改动顺手"修"掉。如果哪天有人把
    CSV 也塞进 JSON serializer，这条会红。
    """
    output_dir = _run_once(tmp_path, "a")
    csv_raw = (output_dir / "layer1_candidates.csv").read_bytes()
    assert CRLF in csv_raw, "CSV 的 RFC 4180 行终止符被改掉了，超出 #35 范围"
