"""tracked universe 的逐条标识门禁（`#69` A1）。

## 判据是 structure ∧ shape，两张网都不能单用

先做的是测量，不是设计。对当时的 tracked universe（214 个文件）分别跑三种判据：

```text
shape                标识形状（persona_id / candidate_id 正则）    命中 26
structure            对象携带受保护的逐条标识键                     命中  3
structure ∧ shape    两者同时成立                                  命中  1
```

**任一张网单用都要配一张豁免清单**，而豁免清单一长，门禁就退化成「谁记得去更新它」：

```text
shape 单用的 26 处      其中 25 处是合法的合成夹具与设计文档，
                        早已由 calibration/synthetic_provenance.py 的
                        provenance 注册表管辖

structure 单用的 3 处   其中 2 处是合成 persona 定义**自己的** persona_id
                        （persona_full_example 一类，不匹配冻结的生成器形状）
```

合取之后剩下的那 1 处，正是 `#69` 登记的事故本体。

**命中条件是布尔合取，不是打分——本门禁没有阈值参数，判定处就是 `if count:`：**

```text
prohibited = 出现在结构化文档的某个对象里（structure）
             ∧ 取值符合冻结的数据集标识形状（shape）

HEAD 清理后            命中 0
事故资产恢复后          命中 1
```

**上面出现的所有数字都是观测值，不是 threshold。** 两者不可互换：命中数随仓库内容变，
清理后是 0、把事故资产放回去是 1、将来同时出现两份违规资产时是 2，而**命中条件自始至终
没有变**。写成「阈值取 1」会让后来的人以为规则里有一个可以调的数字，也会在真出现第二份
违规资产时被误读成「还没到线」。

也正因为它是合取而不是打分，本门禁**不需要任何豁免清单**。

两道门的分工是明确的、互不覆盖的：

```text
synthetic_provenance   测试树里的字面量     provenance 注册表
本门禁                 tracked 数据资产     逐条记录结构
```

## 为什么不能只扫某个目录

`#69` 要证明的命题是「禁止的真实逐条标识不能作为普通版本库资产重新进入 Git」。
只扫 `evaluation/characterbench/audits/` 的话，同一份文件换个目录就绕过去了。
因此扫描对象是 `git ls-files` 给出的 **tracked universe**，由
`test_tracked_universe_equals_git_ls_files` 钉住这个等价关系。

同理，判据**不看后缀**：按后缀白名单扫描时，把 `.json` 改名成 `.dat` 就能绕过。
本门禁对每个 tracked 文件都尝试按结构化文档解析，解析得动就查。

## 反证是验收主体

`#69` 明写：「只证明扫描函数自己能检测」不构成验收——那正是 `#67` 第 33 条的误判形态，
用 callee 单测冒充 production wiring。所以本文件把 caller 与 callee 分开：

```text
callee   scan_entries()                        纯检测，吃 (path, bytes)
caller   assert_no_prohibited_tracked_content() 枚举 tracked universe → 调 callee → 抛
```

端到端组（`test_synthetic_repository_*`）**只碰 caller**，在真实的临时 Git 仓库上跑。
把 caller 里那次 `scan_entries()` 调用删掉，注入组立刻转红——这是接线证明，不是
检测器自证。

## 报告纪律

`Finding` 只带 `path` / `keys` / `object_count`。**任何真实取值都不得进入断言消息、
日志或 Issue 正文**，这条由 `test_findings_never_carry_values` 钉住。
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.schema import parse_mapping_candidate_id
from tracked_content_gate import (
    PROTECTED_RECORD_KEYS,
    SHAPED_KEYS,
    Finding,
    ProhibitedTrackedContent,
    TrackedUniverseUnavailable,
    assert_no_prohibited_tracked_content,
    is_dataset_identifier,
    scan_entries,
    tracked_entries,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

#: 合成标识。形状与生产一致，取值全部虚构——本文件不出现任何真实标识。
SYNTHETIC_PERSONA = "persona_synthetic_a1b2c3"
SYNTHETIC_CANDIDATE = f"cand:{SYNTHETIC_PERSONA}:0123456789abcdef"


def entry(rel: str, text: str) -> tuple[str, bytes]:
    return (rel, text.encode("utf-8"))


# --------------------------------------------------------------- callee：检测器


def test_aggregate_only_document_is_clean():
    """版本号、计数、布尔、聚合摘要是 `AGENTS.md` §3 明确允许公开的四类。"""
    doc = {"schema_version": "v0.1", "record_count": 34, "complete": True,
           "artifact_sha256": "0" * 64}
    assert scan_entries([entry("audits/manifest.json", json.dumps(doc))]) == []


def test_per_record_objects_carrying_protected_key_are_flagged():
    doc = [{"mapping_candidate_id": SYNTHETIC_CANDIDATE, "audit_decision": "approved"}
           for _ in range(3)]
    found = scan_entries([entry("audits/audit.json", json.dumps(doc))])
    assert [(f.path, f.keys, f.object_count) for f in found] == [
        ("audits/audit.json", ("mapping_candidate_id",), 3)]


def test_protected_key_nested_below_top_level_is_flagged():
    """只查顶层数组等于给「包一层就过」留门。"""
    doc = {"release": {"entries": [{"persona_id": SYNTHETIC_PERSONA}]}}
    found = scan_entries([entry("a/b/deep.json", json.dumps(doc))])
    assert [(f.path, f.object_count) for f in found] == [("a/b/deep.json", 1)]


def test_detection_does_not_depend_on_file_suffix():
    """按后缀白名单扫描时，把 `.json` 改名成 `.dat` 就能绕过。"""
    payload = json.dumps([{"record_uid": "synthetic-uid-0001"}])
    assert scan_entries([entry("assets/audit.dat", payload)])


def test_relocating_the_same_payload_does_not_evade():
    """同一份内容换目录必须同样命中——这是「不能只扫某个目录」的可执行形式。"""
    payload = json.dumps([{"mapping_candidate_id": SYNTHETIC_CANDIDATE}])
    for rel in ("evaluation/characterbench/audits/x.json", "docs/notes/x.json",
                "x.json"):
        assert scan_entries([entry(rel, payload)]), rel


def test_csv_with_protected_column_is_flagged():
    text = "mapping_candidate_id,audit_decision\n" + \
        "".join(f"{SYNTHETIC_CANDIDATE},approved\n" for _ in range(4))
    found = scan_entries([entry("audits/audit.csv", text)])
    assert [(f.keys, f.object_count) for f in found] == \
        [(("mapping_candidate_id",), 4)]


def test_yaml_with_protected_key_is_flagged():
    text = f"entries:\n  - persona_id: {SYNTHETIC_PERSONA}\n    note: synthetic\n"
    assert scan_entries([entry("personas/leak.yaml", text)])


def test_python_source_mentioning_a_protected_key_is_not_flagged():
    """生产代码里到处是这些键名。误报会让门禁被关掉，比没有门禁更糟。"""
    src = 'PROTECTED = ("mapping_candidate_id", "persona_id")\n' \
          'def f(record):\n    return record["persona_id"]\n'
    assert scan_entries([entry("evaluation/x.py", src)]) == []


def test_markdown_prose_mentioning_a_protected_key_is_not_flagged():
    md = "| 字段 | 说明 |\n| --- | --- |\n| `persona_id` | 由角色名派生 |\n"
    assert scan_entries([entry("docs/design.md", md)]) == []


def test_non_utf8_bytes_do_not_crash_the_scanner():
    assert scan_entries([("assets/blob.bin", b"\xff\xfe\x00\x01")]) == []


def test_findings_never_carry_values():
    """报告纪律：Finding 的字段集合是封闭的，真实取值没有任何出口。"""
    doc = [{"persona_id": SYNTHETIC_PERSONA, "note": "synthetic"}]
    (found,) = scan_entries([entry("a.json", json.dumps(doc))])
    assert set(vars(found)) == {"path", "keys", "object_count"}
    rendered = f"{found}{found.path}{found.keys}{found.object_count}"
    assert SYNTHETIC_PERSONA not in rendered


def _conforming_value(key: str) -> str:
    if key == "persona_id":
        return SYNTHETIC_PERSONA
    if key in SHAPED_KEYS:
        return SYNTHETIC_CANDIDATE
    return "synthetic-value"


def test_every_protected_key_is_detected():
    """逐个键都实际测一遍，避免某个键只在常量表里存在而检测路径够不着。"""
    undetected = [
        k for k in sorted(PROTECTED_RECORD_KEYS)
        if not scan_entries([entry("a.json",
                                   json.dumps([{k: _conforming_value(k)}]))])]
    assert undetected == []


# ------------------------------------------------------------------- 第二张网


def test_synthetic_persona_definition_is_not_flagged():
    """合成 persona 定义里的 `persona_id` 是**它自己的身份声明**，不是数据集逐条标识。

    仓库里实测有两份这样的资产（一份 `personas/examples/` 示例、一份 persona_schema
    golden）。只用结构判据会把它们判红——门禁一旦误报，就会被关掉。
    """
    doc = {"persona_id": "persona_full_example", "display_name": "synthetic"}
    assert scan_entries([entry("personas/examples/x.yaml", json.dumps(doc))]) == []


def test_dataset_shaped_persona_id_in_a_structured_asset_is_flagged():
    """反过来，符合冻结生成器形状的取值必须命中——两张网合取，不是任一张单用。"""
    doc = {"persona_id": SYNTHETIC_PERSONA, "display_name": "synthetic"}
    assert scan_entries([entry("personas/examples/x.yaml", json.dumps(doc))])


def test_non_dataset_shaped_candidate_id_is_not_flagged():
    doc = [{"mapping_candidate_id": "demo-candidate-1"}]
    assert scan_entries([entry("a.json", json.dumps(doc))]) == []


@pytest.mark.parametrize("key", sorted(PROTECTED_RECORD_KEYS - SHAPED_KEYS))
def test_unshaped_protected_keys_are_flagged_on_presence(key):
    """没有冻结形状的键（`record_uid` / `source_fact_text` …）按**出现即命中**判。

    它们在 tracked 结构化资产里没有合法出现的理由，也没有可用的形状判据。
    """
    assert scan_entries([entry("a.json", json.dumps([{key: "anything"}]))])


@pytest.mark.parametrize("value", [
    "cand:persona_synthetic_a1b2c3:0123456789abcdef",   # 合法三段
    "cand:persona_synthetic_a1b2c3:0123456789ABCDEF",   # digest 大写
    "cand:persona_synthetic_a1b2c3:0123456789abcde",    # digest 15 位
    "cand:persona_nohex_zzzzzz:0123456789abcdef",       # persona 段非十六进制尾
    "cand:persona_synthetic_a1b2c3",                    # 缺一段
    "demo-candidate-1",
    "",
])
def test_candidate_id_shape_authority_is_the_production_parser(value):
    """形状权威来自生产解析器，门禁不得自带一份会漂移的副本。

    等价关系逐例对齐：门禁判定 == `parse_mapping_candidate_id()` 是否接受。
    """
    try:
        parse_mapping_candidate_id(value)
        production_accepts = True
    except (TypeError, ValueError):
        production_accepts = False
    assert is_dataset_identifier("mapping_candidate_id", value) is production_accepts


# ------------------------------------------------------- tracked universe 的来源


def _git_index(root: Path) -> set[str]:
    return {p.decode() for p in subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True,
        check=True).stdout.split(b"\0") if p}


def test_tracked_universe_is_the_git_index_minus_paths_absent_on_disk():
    """扫描对象必须是 Git **索引**，不是目录遍历。

    两边不能写成朴素相等：索引里可能存在**尚未暂存删除**的条目，磁盘上已经没有。
    那种条目没有内容可泄漏，`tracked_entries()` 跳过它。写成朴素相等的话，任何人
    工作区里有一处未暂存删除，这条断言就会无故转红——本轮实测撞到过一次。

    因此断言写成「子集 + 差集恰好等于磁盘上不存在的那些」：既排除了目录遍历，
    也把跳过的理由钉死，不给「跳过任意条目」留口子。
    """
    indexed = _git_index(REPO_ROOT)
    scanned = {rel for rel, _ in tracked_entries(REPO_ROOT)}
    assert scanned <= indexed
    assert indexed - scanned == {p for p in indexed if not (REPO_ROOT / p).is_file()}


def test_index_entry_missing_from_disk_is_skipped_not_fatal(tmp_path):
    """索引里有、磁盘上没有的条目跳过而不是抛——不存在的内容不可能泄漏。"""
    root = _synthetic_repo(tmp_path / "vanished")
    (root / "docs" / "manifest.json").unlink()
    assert "docs/manifest.json" in _git_index(root)
    assert "docs/manifest.json" not in {rel for rel, _ in tracked_entries(root)}


def test_tracked_universe_fails_closed_outside_a_git_repository(tmp_path):
    """取不到 tracked universe 时必须抛，**不得**退化成「扫了 0 个文件，通过」。"""
    with pytest.raises(TrackedUniverseUnavailable):
        tracked_entries(tmp_path / "not-a-repo")


# --------------------------------------------------- caller：真实仓库上的生产接线


def test_repository_has_no_prohibited_tracked_content():
    assert_no_prohibited_tracked_content(REPO_ROOT)


# ------------------------------------------------------------------- 端到端反证


def _synthetic_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "docs").mkdir()
    (root / "docs" / "manifest.json").write_text(
        json.dumps({"schema_version": "v0.1", "record_count": 34}), encoding="utf-8")
    (root / "README.md").write_text("# synthetic\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


def _inject(root: Path, rel: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(
        [{"mapping_candidate_id": SYNTHETIC_CANDIDATE, "audit_decision": "approved"}
         for _ in range(34)]), encoding="utf-8")
    return p


def test_synthetic_repository_without_prohibited_content_passes(tmp_path):
    """正控。没有它，注入组转红也可能只是「这条路径永远抛」。"""
    assert_no_prohibited_tracked_content(_synthetic_repo(tmp_path / "clean"))


def test_synthetic_repository_with_injected_prohibited_asset_is_rejected(tmp_path):
    """反证主体。删掉 caller 里那次 scan_entries() 调用，本用例立刻转红。"""
    root = _synthetic_repo(tmp_path / "dirty")
    _inject(root, "evaluation/audits/auto_mapped_audit.json")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    with pytest.raises(ProhibitedTrackedContent) as exc:
        assert_no_prohibited_tracked_content(root)
    assert "auto_mapped_audit.json" in str(exc.value)
    assert SYNTHETIC_CANDIDATE not in str(exc.value)


def test_injected_asset_that_is_not_tracked_is_ignored(tmp_path):
    """门禁管的是「进入 Git」，不是「出现在工作区」。

    没有这一条，上面的注入组无法区分「命中 tracked universe」与「命中目录遍历」。
    """
    root = _synthetic_repo(tmp_path / "untracked")
    _inject(root, "evaluation/audits/auto_mapped_audit.json")   # 故意不 git add
    assert_no_prohibited_tracked_content(root)
