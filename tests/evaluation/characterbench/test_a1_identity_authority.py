"""A1 artifact identity 只允许一个权威来源（`#6B-2`）。

## 要修的不是"两个陈旧常量"

`#39` 改变 A1 输入身份后，`test_a1_artifact_bytes.py` 仍断言**已退役**的
`e24c9256…` / `4425537`，而断言对象是**当前** canonical 文件。它自 `#39` 起就坏了，
被"缺 `data/` 即 skip"掩盖至今——`#55` / `#56` 两轮才把它挖出来。

**把常量改成新值就结束，等于把测试再次变成第二权威**，下一次输入升级原样重演。
所以本文件做的是把身份收敛成 manifest-derived authority（见
`release_manifest_authority`），并建立**CI 可执行**的防复发门禁。

## 为什么门禁必须在 CI 上跑得到

上一次这个缺陷藏了这么久，唯一原因就是它整条藏在"真实 `data/` 缺失即 skip"后面。
所以本文件四组里只有需要真实产物的那组允许 skip，而那一组不在这里——它在
`test_a1_artifact_bytes.py`。**本文件全部不需要 `data/`，CI 上必须全绿。**

| 组 | 内容 | 需要 `data/` |
| --- | --- | --- |
| A | authority discovery | 否 |
| B | authority chain | 否 |
| C | 陈旧可执行身份门禁（`.py`） | 否 |
| C' | 陈旧身份散文门禁（`.md`） | 否 |
| D | 真实产物回归（在 `test_a1_artifact_bytes.py`） | **是**，允许 skip |

## 门禁的边界：散文合法，活身份非法

`.py` 侧只扫**非 docstring** 的 AST `Constant`。注释根本不进 AST，docstring 显式剥离，
于是边界恰好落在正确的位置：

```
# 注释里写 e24c9256…               → 不进 AST      → 合法
\"\"\"历史叙述里写 e24c9256…\"\"\"       → 显式剥离      → 合法
FROZEN_SHA256 = "e24c9256…"       → 活 Constant   → RED
assert len(raw) == 4425537        → 活 Constant   → RED
```

**当前身份同样被禁**，不只是退役的那个。否则把 `e24c9256` 换成 `08044c9c` 就绕过了
门禁——用新值原样复刻同一个缺陷。当前身份要用就去读权威。
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from tests.evaluation.characterbench.release_manifest_authority import (
    AUDITS_DIR,
    AUTHORITY_ARTIFACT_TYPE,
    PROJECT_ROOT,
    AuthorityContractError,
    authority,
    discover_release_candidates,
    predecessor,
    retired_input_sha256,
)

# --------------------------------------------------------------------------
# 字节数没有权威来源，只能由本模块登记——manifest 里没有任何字节数字段（实测）。
#
# 因此本模块是全仓**唯一**允许持有 A1 身份字面量的地方，扫描时必须豁免自己。
# 豁免名单长度参与断言（见 `test_gate_self_exemption_is_exactly_one_file`），
# 它不能悄悄变长。
#
# SHA 两个值**不在这里登记**——它们从权威读（`authority()` / `retired_input_sha256()`），
# 门禁对"什么算退役"的认知也来自同一个权威。一个为了消灭第二权威而存在的门禁，
# 自己不能持有第二份 SHA。
#
# `#6B-4` 改变身份时，这里要加一个值；那一步本来就要重定四个字节锚，不是额外负担。
# --------------------------------------------------------------------------
RETIRED_INPUT_BYTES = 4425537
CURRENT_INPUT_BYTES = 4463156

_THIS_FILE = Path(__file__).resolve()
SELF_EXEMPT_FILES = (_THIS_FILE,)

#: 扫描时跳过的目录名。`.worktrees` 尤其重要：从主工作树跑时，它下面是本仓库的
#: **另外几份完整副本**，扫进去会得到重复且互相矛盾的命中。
_SCAN_DENYLIST = frozenset({
    ".git", ".venv", ".worktrees", "__pycache__", ".pytest_cache", ".pytest_tmp",
    "node_modules", "data", "layer1_output", ".claude", ".codex", ".agents",
})

#: 扫到的 `.py` 数量下限。**防的是门禁空转**：denylist 写错、目录结构变动导致
#: 一个文件都没扫到时，下面的断言会"通过"，而那是最坏的一种绿。
#:
#: 这是**下限不是冻结值**（当前实测 89）。写成精确值的话，每加一个源文件都要来
#: 改一次，噪声会盖过信号；留出余量后，它仍能抓住"整个 `tests/` 被排除掉"
#: （89 → 约 30）或"少扫一个子目录"（−10 上下）这类真实劣化。
MIN_SCANNED_PY_FILES = 80

#: 冻结的日期化计划文档是历史记录，按定义不描述当前状态，不参与散文门禁。
#: 这是唯一的散文豁免，按目录前缀而不是行号——行号会随文档编辑漂移。
_MARKDOWN_HISTORICAL_PREFIXES = (PROJECT_ROOT / "docs" / "superpowers" / "plans",)

_FULL_SHA256_RE = re.compile(r"\b[0-9a-f]{64}\b")


def _iter_source_files(suffix: str) -> list[Path]:
    found: list[Path] = []
    stack = [PROJECT_ROOT]
    while stack:
        current = stack.pop()
        for entry in current.iterdir():
            if entry.is_dir():
                if entry.name not in _SCAN_DENYLIST:
                    stack.append(entry)
            elif entry.suffix == suffix:
                found.append(entry)
    return sorted(found)


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    """module / class / function / async function 的 docstring 节点 id。

    docstring **也是** `Expr(Constant(str))`，会被 `ast.walk` 扫到。不显式剥离的话，
    "历史叙述可以保留"这条边界就会失效，散文会被当成活常量报红。

    只认**首语句**位置的字符串。不在首语句位置的裸字符串在 Python 里是无效果的
    表达式，不是 docstring；把它一并豁免会给"藏一个身份值"留个后门。
    """
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef,
                                 ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            ids.add(id(body[0].value))
    return ids


def _live_constants(path: Path) -> list[tuple[int, object]]:
    """`(行号, 值)` 列表，已剔除 docstring。注释根本不进 AST，无需处理。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstring_constant_ids(tree)
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and id(n) not in skip]


# ---------------------------------------------------------------- A · 权威发现


def _write_manifest(directory: Path, version: int, *, authority_grade: bool = False,
                    **overrides) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "artifact_version": f"layer1_v4.{version}",
        "input_file": "data/characterbench/processed/all_processed_records.json",
        "input_sha256": f"{version:064d}",
    }
    if authority_grade:
        data["artifact_type"] = AUTHORITY_ARTIFACT_TYPE
        data["previous_input_sha256"] = f"{version - 1:064d}"
    data.update(overrides)
    (directory / "manifest.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_repository_candidates_are_discovered_in_numeric_order():
    """仓库现状：四份候选，按版本号升序，权威是最高的那个。"""
    versions = [c.version for c in discover_release_candidates()]
    assert versions == sorted(versions), f"候选未按版本号升序：{versions}"
    assert versions == [14, 15, 16, 17], f"候选集合变了：{versions}"
    assert authority().directory.name == "layer1_v4_17"


def test_version_ordering_is_numeric_not_lexicographic(tmp_path):
    """`layer1_v4_9` 与 `layer1_v4_10`：字符串排序会把 9 排在 10 后面。

    这不是假想缺陷——`sorted(paths)[-1]` 是最自然的写法，而它在跨越十位时就错。
    """
    _write_manifest(tmp_path / "layer1_v4_9", 9, authority_grade=True)
    _write_manifest(tmp_path / "layer1_v4_10", 10, authority_grade=True)
    assert [c.version for c in discover_release_candidates(tmp_path)] == [9, 10]
    assert authority(tmp_path).version == 10


def test_broken_authority_never_falls_back_to_the_predecessor(tmp_path):
    """**本组最重要的一条。**

    最高版本缺权威必需字段时必须抛错，**不得**退回次高版本。悄悄回退会让
    "`v4_18` 坏了"表现成"测试继续绿"——把一次显性故障变成一次安静失效，
    而安静失效正是 `#6B-2` 在修的东西。
    """
    _write_manifest(tmp_path / "layer1_v4_9", 9, authority_grade=True)
    _write_manifest(tmp_path / "layer1_v4_10", 10)  # 候选合法，但没有权威必需字段
    with pytest.raises(AuthorityContractError, match="layer1_v4_10"):
        authority(tmp_path)


def test_directory_name_must_match_artifact_version(tmp_path):
    """目录名与 `artifact_version` 必须一致——这是能机器校验的那半条命名空间契约。

    实验目录要劫持权威，就必须同时伪造官方 `artifact_version`：从疏忽变成伪造。
    """
    _write_manifest(tmp_path / "layer1_v4_9", 9, authority_grade=True,
                    artifact_version="layer1_v4.99")
    with pytest.raises(AuthorityContractError, match="artifact_version"):
        discover_release_candidates(tmp_path)


def test_candidate_directory_without_manifest_is_fail_closed(tmp_path):
    (tmp_path / "layer1_v4_9").mkdir()
    with pytest.raises(AuthorityContractError, match="没有 manifest.json"):
        discover_release_candidates(tmp_path)


def test_unparseable_manifest_is_fail_closed(tmp_path):
    (tmp_path / "layer1_v4_9").mkdir()
    (tmp_path / "layer1_v4_9" / "manifest.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(AuthorityContractError, match="无法解析"):
        discover_release_candidates(tmp_path)


def test_missing_candidate_required_field_is_fail_closed(tmp_path):
    _write_manifest(tmp_path / "layer1_v4_9", 9, authority_grade=True)
    path = tmp_path / "layer1_v4_9" / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["input_sha256"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(AuthorityContractError, match="input_sha256"):
        discover_release_candidates(tmp_path)


def test_duplicate_parsed_version_is_fail_closed(tmp_path):
    """`layer1_v4_9` 与 `layer1_v4_09` 解析成同一个版本号。

    这时"重复"比"名字不规范"更能说明问题，所以重复检查排在规范名检查之前。
    """
    _write_manifest(tmp_path / "layer1_v4_9", 9, authority_grade=True)
    _write_manifest(tmp_path / "layer1_v4_09", 9, authority_grade=True)
    with pytest.raises(AuthorityContractError, match="同一版本号"):
        discover_release_candidates(tmp_path)


def test_non_canonical_directory_name_is_fail_closed(tmp_path):
    """单独出现的 `layer1_v4_09` 也要红——被忽略等于安静漏掉一个候选。"""
    _write_manifest(tmp_path / "layer1_v4_09", 9, authority_grade=True)
    with pytest.raises(AuthorityContractError, match="规范目录名"):
        discover_release_candidates(tmp_path)


def test_empty_namespace_is_fail_closed(tmp_path):
    with pytest.raises(AuthorityContractError, match="没有任何 layer1_v4"):
        discover_release_candidates(tmp_path)


def test_foreign_directory_names_are_not_candidates(tmp_path):
    """`audits/experimental_*/` 按契约允许存在，只是不参与 authority selection。"""
    _write_manifest(tmp_path / "layer1_v4_9", 9, authority_grade=True)
    (tmp_path / "experimental_scratch").mkdir()
    (tmp_path / "experimental_scratch" / "manifest.json").write_text("{}", encoding="utf-8")
    assert [c.version for c in discover_release_candidates(tmp_path)] == [9]


# ---------------------------------------------------------------- B · 权威链


def test_authority_chain_links_to_its_immediate_predecessor():
    """`authority.previous_input_sha256 == predecessor.input_sha256`。

    **动态取两端**，不写死 17/16。写死的话 `#6B-4` 造出 `v4_18` 后，这条会继续
    校验 17→16 而对新链一无所知——正是"随新版本安静过期"的形态。
    """
    latest, prior = authority(), predecessor()
    assert latest.data["previous_input_sha256"] == prior.input_sha256, (
        f"{latest.directory.name} 的 previous_input_sha256 与 {prior.directory.name} 的 "
        "input_sha256 不符——身份链断了")


def test_authority_and_predecessor_describe_the_same_input_file():
    """链要成立，两端说的必须是同一个产物。"""
    latest, prior = authority(), predecessor()
    assert latest.input_file == prior.input_file, (
        f"{latest.directory.name} 与 {prior.directory.name} 的 input_file 不同"
        f"（{latest.input_file!r} / {prior.input_file!r}）；两端说的不是同一个产物")


def test_authority_input_path_resolves_from_the_manifest():
    """产物路径同样来自权威，不硬编码——路径也是会过期的镜像。"""
    resolved = authority().resolved_input_path()
    assert resolved.is_absolute()
    assert resolved.name == "all_processed_records.json"
    assert PROJECT_ROOT in resolved.parents


# ------------------------------------------------ C · 陈旧可执行身份门禁（.py）


def test_source_scan_is_not_silently_empty():
    """**防门禁空转。** 一个文件都没扫到时下面那条会"通过"，那是最坏的一种绿。"""
    scanned = _iter_source_files(".py")
    assert len(scanned) >= MIN_SCANNED_PY_FILES, (
        f"只扫到 {len(scanned)} 个 .py（下限 {MIN_SCANNED_PY_FILES}）；"
        "denylist 或目录结构可能变了，门禁正在空转")


def test_gate_self_exemption_is_exactly_one_file():
    """豁免名单不能悄悄变长——它是门禁上唯一的洞。"""
    assert len(SELF_EXEMPT_FILES) == 1
    assert SELF_EXEMPT_FILES[0] == _THIS_FILE


def test_no_live_a1_identity_constant_in_tracked_python():
    """A1 输入身份不得以**活常量**形式出现在任何 `.py` 里。

    退役值与**当前值同样被禁**：只禁退役值的话，把 `e24c9256` 换成 `08044c9c`
    就绕过去了，用新值原样复刻同一个缺陷。要用当前身份就去读权威。

    散文不受影响——注释不进 AST，docstring 已显式剥离。
    """
    forbidden = {
        authority().input_sha256: "当前 A1 输入身份（应从权威读取，不得镜像成常量）",
        retired_input_sha256(): "已退役的 A1 输入身份",
        RETIRED_INPUT_BYTES: "已退役的 A1 输入字节数",
        CURRENT_INPUT_BYTES: "当前 A1 输入字节数（同样不得镜像成常量）",
        str(RETIRED_INPUT_BYTES): "已退役的 A1 输入字节数（字符串形式）",
        str(CURRENT_INPUT_BYTES): "当前 A1 输入字节数（字符串形式）",
    }
    hits = []
    for path in _iter_source_files(".py"):
        if path in SELF_EXEMPT_FILES:
            continue
        for lineno, value in _live_constants(path):
            # bool 是 int 的子类，True == 1 之类的比较不会误伤这里的取值，
            # 但显式排除掉更省心。
            if isinstance(value, bool):
                continue
            reason = forbidden.get(value) if isinstance(value, (str, int)) else None
            if reason is not None:
                hits.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}:{lineno} — {reason}")
    assert not hits, "存在陈旧或镜像的 A1 身份活常量：\n  " + "\n  ".join(hits)


# ------------------------------------------------ C' · 陈旧身份散文门禁（.md）


def test_retired_identity_does_not_appear_in_markdown():
    """已退役的 A1 输入身份不得以**完整 64-hex** 出现在任何 `.md` 里。

    只禁完整形式：截断写法（`e24c9256…`）是叙述，永远合法。完整 64-hex 出现在
    文档里，实际作用就是一份可被复制粘贴的**镜像**，而镜像会过期——`README.md`、
    `evaluation/characterbench/README.md`、`mapping/README.md` 三处都把退役身份
    写成"当前固定输入"，正是这种过期。

    这条**会自动防复发**：`#6B-4` 改变身份后，今天的当前值变成
    `previous_input_sha256`，本条立刻在所有还写着旧值的文档上转红。不需要谁记得
    去更新文档清单。
    """
    retired = retired_input_sha256()
    hits = []
    for path in _iter_source_files(".md"):
        if any(prefix in path.parents for prefix in _MARKDOWN_HISTORICAL_PREFIXES):
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if retired in line:
                hits.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}:{lineno}")
    assert not hits, (
        "这些文档仍写着完整的退役 A1 输入身份（截断叙述形式不受限）：\n  "
        + "\n  ".join(hits))


def test_markdown_historical_exemption_is_a_single_named_directory():
    """散文豁免只有一个，且是目录前缀而不是行号——行号会随文档编辑漂移。"""
    assert len(_MARKDOWN_HISTORICAL_PREFIXES) == 1
    assert _MARKDOWN_HISTORICAL_PREFIXES[0].is_dir()
