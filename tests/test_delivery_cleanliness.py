"""交付洁净度：agent 指令资产不得出现在版本库里（`#130` Round 2 3R-b）。

## 判据读的是 tracked tree，不是磁盘

这是本文件唯一重要的设计决定。委托边界收紧后，`AGENTS.md` / `CLAUDE.md` 仍然**留在
开发者的工作树上**（由 `.git/info/exclude` 排除、由本地 canonical overlay 投影），只是
不再进入版本库。因此：

    磁盘判据    文件在场 → 永远红      ← 错的，它会禁止开发者本地持有 overlay
    tracked 判据 文件不在 index → 绿    ← 对的，它禁止的是「进入交付物」

用 `Path.exists()` 写这条门禁，等于把「不得交付」误读成「不得存在」。

## 三层判据，能力逐层放宽

    精确路径   AGENTS.md / CLAUDE.md                             换个目录就逃走
    basename   docs/AGENTS.md / a/b/CLAUDE.md                    换个名字就逃走
    blob 身份  docs/development_notes.md（与旧文档逐字节相同）   内容真改了才逃走

第三层不是锦上添花：`git mv AGENTS.md docs/development_notes.md` 让前两层同时变绿，而
那份文档一个字节没变、仍然在交付物里。`pr-path-check` 那一侧靠 `previous_filename` 挡
改名，但它只在 PR 事件上跑、只覆盖三条 dev 分支（`main` 不在内），且手工新建一个同内容
异名文件未必带 `previous_filename`；本门禁是**结果侧**的检查——不管路径怎么变过、变过
几次，最终 tracked tree 里不许有这类内容。两侧判据不同、失效模式也不同，因此不合并。

边界写死在这里，本门禁**不做语义猜测**：

    已知 agent 文件名              禁止
    已知退役字节原样改名/复制      禁止
    内容真正重构后 blob 已不同     不由本门禁判定

最后一行是有意留的空当。判「这份文档算不算 agent 指令」需要语义判断，那不是一条门禁能
承担的命题；写成模糊匹配只会得到一个既漏又误伤、且没人说得清边界在哪的判据。

## 完成判据写成正面谓词

不写「没找到违规」——声明表若被清空，那种写法会**空洞成立**。这里先断言声明本身非空，
再逐条要求它不在 tracked tree 中（见 `#128` 的 `unexplained` 洞：被守护对象消失时，
包含式判据会把「资产被删掉」和「迁移完成」判成同一件事）。
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pr-path-check.yml"
GITIGNORE = REPO_ROOT / ".gitignore"
OWNERSHIP_PY = REPO_ROOT / ".github" / "scripts" / "ownership.py"


def _load_ownership():
    """按路径加载生产模块：`.github` 以点开头，不是合法包名，不能 `import`。

    与 `tests/test_ownership_migration.py` 用同一种加载方式。不用
    `sys.path.insert`——那会把 `.github/scripts/` 永久留在搜索路径上，之后任何
    同名模块都可能被它遮蔽。
    """
    spec = importlib.util.spec_from_file_location("ownership", OWNERSHIP_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ownership = _load_ownership()

#: 禁止进入版本库的 agent 指令资产，**精确路径**。
#:
#: 与 `ownership.py` 的 `RETIRED_A_EXACT_FILES` 是**两个独立集合**：
#:
#:     RETIRED_A_EXACT_FILES     {AGENTS.md}            历史 A_asset 的生命周期
#:     AGENT_INSTRUCTION_PATHS   {AGENTS.md, CLAUDE.md} 最终交付禁止项
#:
#: `CLAUDE.md` 从来不是 A_asset（`#101` issuecomment-5380936372），所以它只出现在
#: 后者。合成一个集合的话，两条判据里必然有一条要迁就另一条。
AGENT_INSTRUCTION_PATHS = ("AGENTS.md", "CLAUDE.md")

#: 文件名判据，用来堵「换个路径继续交付」。取上面那些路径的 basename。
AGENT_INSTRUCTION_NAMES = frozenset(Path(p).name for p in AGENT_INSTRUCTION_PATHS)


def tracked_paths() -> frozenset[str]:
    """index 里的全部路径。

    取不到时**失败**，不跳过：跳过会让交付边界在「git 不可用」这个借口下静默失效，
    而那正是这条门禁最需要说话的场合。
    """
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"无法读取 tracked tree（git ls-files 退出码 {result.returncode}）："
            f"{result.stderr.strip()}"
        )
    return frozenset(line.strip() for line in result.stdout.splitlines() if line.strip())


# ----------------------------------------------------------------- 声明本身先要成立

def test_the_declaration_is_not_empty():
    """空声明会让下面每一条断言**空洞成立**。先钉住声明本身。"""
    assert AGENT_INSTRUCTION_PATHS
    assert AGENT_INSTRUCTION_NAMES


def test_the_declaration_covers_both_agent_instruction_files():
    """两份文档都必须在声明里——少一份就等于给它开了交付通道。"""
    assert set(AGENT_INSTRUCTION_PATHS) == {"AGENTS.md", "CLAUDE.md"}


# ----------------------------------------------------------------- 结果侧：tracked tree

@pytest.mark.parametrize("path", AGENT_INSTRUCTION_PATHS)
def test_no_declared_agent_instruction_path_is_tracked(path):
    """逐条正面谓词：每个声明项都必须**不在** index 里。"""
    tracked = tracked_paths()
    assert path not in tracked, (
        f"{path} 仍在版本库中。交付边界要求它只存在于开发者工作树，"
        f"由 .git/info/exclude 排除、由本地 canonical overlay 投影。"
    )


def agent_instruction_offenders(paths) -> list[str]:
    """按 **basename** 找出违规路径。

    抽成纯函数是为了**可反证**。写成内联的话，「basename 判据」和「精确路径判据」在
    当前仓库上给出完全相同的结果（两者都是空），于是把它退化成精确匹配的变异会
    **存活**——判据没有任何用例真正行使过。而正确的补法不是往仓库里加一个
    `docs/AGENTS.md` 来制造被守护对象，是拿合成输入去考这个函数。
    """
    return sorted(path for path in paths if Path(path).name in AGENT_INSTRUCTION_NAMES)


def test_the_basename_scan_catches_agent_files_at_any_depth():
    """**反证承重点。** 合成输入，不碰真实仓库。

    精确路径判据在这组输入上会返回空——它只认仓库根那两条。改名到子目录、或者把
    别的文件改名成 `AGENTS.md`，都能从精确判据下逃走。
    """
    synthetic = {
        "README.md",
        "docs/architecture/system_map.md",
        "docs/AGENTS.md",
        "a/b/c/CLAUDE.md",
    }

    assert agent_instruction_offenders(synthetic) == ["a/b/c/CLAUDE.md", "docs/AGENTS.md"]


def test_the_basename_scan_does_not_fire_on_similar_names():
    """不得过宽：`AGENTS.md.bak` / `MY_AGENTS.md` 不是同一个文件。

    过宽的判据会让正常文件只能以删除方式退出（denylist 那一侧的语义），
    而那条路径上没有任何人预期会撞到 agent 指令边界。
    """
    assert agent_instruction_offenders({"AGENTS.md.bak", "MY_AGENTS.md", "agents.md"}) == []


def test_no_tracked_path_anywhere_carries_an_agent_instruction_filename():
    """改名/挪目录也不行。

    精确路径判据挡不住 `git mv AGENTS.md docs/development_notes.md` 之外的另一半——
    `git mv docs/x.md AGENTS.md` 会造出一个新的同名文件。这条按 **basename** 扫描整棵
    tracked tree，不管它落在哪一层。函数本身的语义由上面两条合成用例承重。
    """
    offenders = agent_instruction_offenders(tracked_paths())

    assert offenders == [], f"tracked tree 里出现 agent 指令资产：{offenders}"


# ----------------------------------------------------------------- 结果侧：退役字节身份

#: 两份文档退役前在版本库里的 Git blob 身份。**冻结的历史证据。**
#:
#: 本轮在 `1d634c12`（3R-b 的 base）上实测取得：
#:
#:     git rev-parse 1d634c12:AGENTS.md   →  22fef2b3...
#:     git rev-parse 1d634c12:CLAUDE.md   →  036925b9...
#:
#: **CI 无法自行复算这两个值**：`actions/checkout` 默认 `fetch-depth: 1`，浅克隆里没有
#: 退役前的历史；两份文档本身也已按交付边界不在工作树里。所以这里是字面量，不是派生值。
#: 后果要写清楚：一个格式正确但写错的 SHA 会让本层**静默失效**（永远匹配不到任何东西），
#: 而下面的 well-formed 断言只管形状，挡不住「40 位十六进制但不是那份文档」；本层的合成
#: 用例又全部引用本表自己当 oracle，会跟着错值一起移动。所以另有一条把整张表**钉成字面量**
#: 的用例接住取值。本表不要求 CI 每次从历史重新考古（那需要 `fetch-depth: 0`），只要求它
#: 此后不得静默漂移。
#:
#: 上界一并写明：同一个人可以在一次改动里同时改常量和那条字面量 oracle，仓库内门禁挡不住
#: 这一步。这是 repository-local enforcement 的已知边界，不由本文件解决。
RETIRED_AGENT_BLOBS = {
    "AGENTS.md": "22fef2b3ce024e40121b6df80ad0a78b1441ad1c",
    "CLAUDE.md": "036925b9424cbdde139bcec62d7b361b671e6a47",
}

RETIRED_BLOB_SHAS = frozenset(RETIRED_AGENT_BLOBS.values())


def tracked_blobs() -> dict[str, str]:
    """path → index 里的 blob SHA。

    `git ls-files -s` 每行是 `<mode> <object> <stage>\t<path>`。按 tab 切分而不是按空格：
    路径里可以有空格，mode / object / stage 里不能。

    与 `tracked_paths()` 一样，取不到时**失败**而不是跳过。
    """
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "-s"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"无法读取 index 的 blob 身份（git ls-files -s 退出码 {result.returncode}）："
            f"{result.stderr.strip()}"
        )
    blobs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        meta, _, path = line.partition("\t")
        blobs[path] = meta.split()[1]
    return blobs


def retired_blob_offenders(blobs) -> list[str]:
    """按 **blob 身份**找出违规路径：内容与某份退役文档逐字节相同。

    和 `agent_instruction_offenders()` 一样抽成纯函数，理由也一样：真实仓库上这两层判据
    都返回空，只有合成输入能把它们区分开。拿真实仓库当夹具的话，把本层退化成任何别的
    实现都不会被发现——那正是 N5 那次 survivor 的形状。
    """
    return sorted(path for path, sha in blobs.items() if sha in RETIRED_BLOB_SHAS)


def test_the_retired_blob_table_is_not_empty_and_well_formed():
    """空表或畸形值会让整层**静默失效**——匹配不到东西和没有违规长得一模一样。"""
    assert RETIRED_AGENT_BLOBS
    assert set(RETIRED_AGENT_BLOBS) == {"AGENTS.md", "CLAUDE.md"}
    assert len(RETIRED_BLOB_SHAS) == len(RETIRED_AGENT_BLOBS), "两份文档不应共用一个 blob"
    for name, sha in RETIRED_AGENT_BLOBS.items():
        assert re.fullmatch(r"[0-9a-f]{40}", sha), (
            f"{name} 的 blob 身份不是 40 位小写十六进制：{sha}"
        )


def test_the_retired_blob_table_is_exactly_the_frozen_history():
    """把整张表钉成字面量。**上一条挡形状，这条挡取值。**

    上一条只问「非空 / 恰好两个键 / 互不相同 / 40 位小写 hex」，而本层所有合成用例都引用
    `RETIRED_AGENT_BLOBS[...]` 自己当 oracle。于是把某个 SHA 改掉一位十六进制：

        22fef2b3ce024e40121b6df80ad0a78b1441ad1c
        22fef2b3ce024e40121b6df80ad0a78b1441ad1d   ← 只差最后一位

    形状仍然合法、合成用例跟着错值一起移动、真实 tracked tree 里也不存在这个对象所以扫不到
    ——**整层静默关闭，而且全绿**。这条用例就是拿来杀这个变异的（反证 N10）。

    取值是一次性取得的历史事实（`1d634c12` 上 `git rev-parse`，见上面常量注释），本条**不**
    要求 CI 每次从历史重新派生：那需要 `fetch-depth: 0`，而这里缺的不是「重新发现历史」，
    是「未来不得静默漂移」。它是**测试 oracle，不是第二个业务 authority**——判据只有
    `retired_blob_offenders()` 一处，本条不参与任何路径的合规判定。
    """
    assert RETIRED_AGENT_BLOBS == {
        "AGENTS.md": "22fef2b3ce024e40121b6df80ad0a78b1441ad1c",
        "CLAUDE.md": "036925b9424cbdde139bcec62d7b361b671e6a47",
    }


def test_the_retired_blob_scan_catches_a_content_preserving_rename():
    """**本层的反证承重点。** 前两层在这组输入上全绿。

    `docs/development_notes.md` 的 basename 不在 `AGENT_INSTRUCTION_NAMES` 里，精确路径
    判据更够不着它——但它与退役前的 `AGENTS.md` 逐字节相同，仍然是那份文档在交付物里。
    合成输入，不往仓库里放真实的违规 blob。
    """
    synthetic = {
        "README.md": "1111111111111111111111111111111111111111",
        "docs/development_notes.md": RETIRED_AGENT_BLOBS["AGENTS.md"],
        "tools/notes/house_rules.md": RETIRED_AGENT_BLOBS["CLAUDE.md"],
    }

    assert agent_instruction_offenders(synthetic) == [], "前两层在这组输入上确实抓不到"
    assert retired_blob_offenders(synthetic) == [
        "docs/development_notes.md",
        "tools/notes/house_rules.md",
    ]


def test_the_retired_blob_scan_does_not_fire_on_unrelated_blobs():
    """不得过宽：只认**完整** 40 位 SHA 相等，不认前缀、不认子串。

    短前缀匹配在 Git 的世界里看起来很自然（`git show 22fef2b`），但用在这里会随着仓库
    长大而误伤——两个无关 blob 撞上同一个短前缀是常事。
    """
    agents_sha = RETIRED_AGENT_BLOBS["AGENTS.md"]
    unrelated = {
        "a.md": "2222222222222222222222222222222222222222",
        # 与退役 blob 共享前缀，但不是同一个对象
        "b.md": agents_sha[:7] + "0" * 33,
        # 把退役 SHA 当子串包进去：截断 / 拼接类实现会在这里中招
        "c.md": agents_sha[1:] + "f",
    }

    assert retired_blob_offenders(unrelated) == []


def test_the_two_result_side_layers_are_independent():
    """两层各自漏掉对方能抓的那一半——所以两层都得在。

    删掉任一层都不会让另一层转红，本条是那件事的可证伪形态。
    """
    renamed = {"docs/development_notes.md": RETIRED_AGENT_BLOBS["AGENTS.md"]}
    rewritten = {"docs/AGENTS.md": "3333333333333333333333333333333333333333"}

    assert agent_instruction_offenders(renamed) == []
    assert retired_blob_offenders(renamed) == ["docs/development_notes.md"]

    assert agent_instruction_offenders(rewritten) == ["docs/AGENTS.md"]
    assert retired_blob_offenders(rewritten) == []


def test_no_tracked_blob_carries_retired_agent_document_bytes():
    """真实 tracked tree：不许有任何路径的内容等于退役文档。

    语义由上面三条合成用例承重，这一条是它在真实仓库上的行使。
    """
    offenders = retired_blob_offenders(tracked_blobs())

    assert offenders == [], f"tracked tree 里出现退役 agent 文档的原样副本：{offenders}"


def test_the_blob_scan_reads_the_same_index_as_the_path_scan():
    """两层必须读同一份 index，否则「两层都绿」可能是各看各的。

    `git ls-files` 与 `git ls-files -s` 是两次独立调用；路径集合不相等说明有人换了其中
    一侧的取数方式（比如改成读磁盘），那时两层的结论不再可比。
    """
    assert set(tracked_blobs()) == set(tracked_paths())


# ----------------------------------------------------------------- 排除方式必须是 info/exclude

def test_the_exclusion_is_not_expressed_in_gitignore():
    """`.gitignore` 自身是 tracked 文件。

    把这两个名字写进去，等于让「已从交付物移除的资产」以另一种形式**留在交付物里**——
    任何拿到仓库的人都能从 `.gitignore` 读出这个项目使用哪些 agent 指令文档。正确载体是
    `.git/info/exclude`：per-clone、不被跟踪、不参与交付。
    """
    text = GITIGNORE.read_text(encoding="utf-8")
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    hits = [line for line in lines if Path(line.lstrip("/")).name in AGENT_INSTRUCTION_NAMES]
    assert hits == [], f".gitignore 里不应出现 agent 指令资产：{hits}"


# ----------------------------------------------------------------- 与 pr-path-check 保持同步

def workflow_denylist() -> frozenset[str]:
    """从 workflow 里取出 denylist 的字面量内容。

    读源文本而不是执行 JS：本仓库没有 node 运行时，这一侧只能做结构断言（与
    `#131` 登记的口径一致）。
    """
    text = WORKFLOW.read_text(encoding="utf-8")
    match = re.search(
        r"const agentInstructionDenylist = new Set\(\[(.*?)\]\);", text, re.S
    )
    assert match, "workflow 里找不到 agentInstructionDenylist 声明"
    return frozenset(re.findall(r"'([^']+)'", match.group(1)))


def test_the_workflow_denylist_matches_this_declaration():
    """两侧判据必须钉同一组路径。

    漂开的后果不对称：workflow 少一条 → PR 侧放行；本文件少一条 → 结果侧放行。
    任何一侧单独收紧都会造出「一边红一边绿」的争议，所以直接钉相等。
    """
    assert workflow_denylist() == set(AGENT_INSTRUCTION_PATHS)


def test_the_two_agent_files_are_no_longer_public_root_files():
    """`publicRootFiles` 与 denylist 不能同时包含同一条路径。

    同时在场时 workflow 的分类会先撞上 denylist 分支 `continue`，白名单那条永远走不到——
    读代码的人会以为它仍被当作合法根文件。这条钉的是**声明的一致性**，不是运行时行为。
    """
    text = WORKFLOW.read_text(encoding="utf-8")
    match = re.search(r"const publicRootFiles = new Set\(\[(.*?)\]\);", text, re.S)
    assert match, "workflow 里找不到 publicRootFiles 声明"
    public_root_files = set(re.findall(r"'([^']+)'", match.group(1)))
    assert not public_root_files & set(AGENT_INSTRUCTION_PATHS)


def test_the_delivery_denylist_is_a_separate_set_from_retirement():
    """交付禁止项与历史退役是**两个集合**，不得合并。

    合并的后果不对称，两个方向都坏：

        把 CLAUDE.md 并进 RETIRED_A_EXACT_FILES
            → invalid_retirements 永远非空 → migration 永远无法 complete

        把交付禁止项收窄成退役集合
            → CLAUDE.md 失去交付边界保护，可以被重新提交

    所以这里钉的是**真包含**：退役集合严格小于交付禁止项。
    """
    retired = set(ownership.RETIRED_A_EXACT_FILES)
    delivery = set(AGENT_INSTRUCTION_PATHS)

    assert retired == {"AGENTS.md"}
    assert delivery == {"AGENTS.md", "CLAUDE.md"}
    assert retired < delivery, "退役集合必须是交付禁止项的真子集"
    assert "CLAUDE.md" not in retired, (
        "CLAUDE.md 从来不是 A_asset，写进退役集合会让 migration 永远无法完成"
    )
