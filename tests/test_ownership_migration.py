"""迁移合同 `A_assets ⊆ C_shared_paths(base)`（`#100` Round 2 第 2 项）。

## 本档钉的命题

    marker 允许存在  <=>  A_assets ⊆ C_shared_paths(base)

`#101` 冻结了两套算法：历史账本用算法 A（`changed_paths ∩ {AGENTS.md, .github/**}`，
不读 CODEOWNERS），前向分类用算法 C（per-path：`explicit` ∧ `owners > 1` 才算共同域）。
切换只有一个硬条件——**A 认定的治理资产，C 一条都不能降级**。marker
`# ownership-semantics: explicit-v1` 是那个开关，本档是它的验收判据。

## 四条实现约束，逐条对应一组用例

    (a) 必须在**解析后的路径**上判，不能只查规则是否存在
        → `test_a_later_single_owner_rule_silently_breaks_inclusion`
    (b) 只看 `len(owners)` 的 validator 会给出**错误答案**
        → `test_a_fallback_only_asset_is_a_violation_even_with_two_owners`
    (c) marker 必须从**原始文本**读，不能过规则解析器
        → `test_the_marker_is_invisible_to_the_rule_parser`
    (d) 必须是**常驻**测试，不是一次性迁移检查
        → 「真实仓库」一节整节

## (d) 的形状：迁移前惰性，迁移后承重

合同写成 `if marker present: assert A ⊆ C`。当前仓库没有 marker，因此
`marker_contract_ok` 恒为真——**这是空洞成立**。空洞成立的判据必须另有非空洞的证明，
否则它绿着也说明不了任何事，所以本档同时给出合成用例
`test_after_the_marker_a_violation_breaks_the_contract`：marker 在场且存在违规时，
判据必须为假。机制在合成侧被证明非空洞，真实侧才有资格惰性等待。

## 为什么单独一档而不并进 `test_reviewer_routing.py`

那一档钉的是**路由**（responsibility / actionable / provenance），本档钉的是**迁移合同**。
两者共用同一个生产模块，但一个错了另一个仍应绿——合成 fixture 也不同：路由档的
fixture 是 `/src/persona/` 那套业务路径，本档必须用 `.github/` 与 `AGENTS.md`，
否则 `A_assets` 一条都展不开，全档退化成空集合上的自证。
"""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
OWNERSHIP_PY = REPO_ROOT / ".github" / "scripts" / "ownership.py"
CODEOWNERS = REPO_ROOT / ".github" / "CODEOWNERS"


def _load():
    """按路径加载生产模块：`.github` 以点开头，不是合法包名，不能 `import`。"""
    spec = importlib.util.spec_from_file_location("ownership", OWNERSHIP_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ownership = _load()


def tracked_universe() -> tuple[str, ...]:
    """真实 tracked universe。**失败就报错，不 skip。**

    skip 会让「A_assets 展开为空」这种环境故障看起来像通过。仓库里既有的
    `tracked_content_gate` 采用同一约定（`git ls-files` 拿不到就抛异常），
    这里不另立第二种处理方式。
    """
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"git ls-files 返回 {proc.returncode}；无法取得 tracked universe，"
        f"本档的真实仓库断言全部失去依据：{proc.stderr.decode('utf-8', 'replace')[:200]}"
    )
    out = proc.stdout.decode("utf-8", "surrogateescape")
    return tuple(part for part in out.split("\0") if part)


def codeowners_text(rules: tuple[tuple[str, str], ...], *, marker: bool = False) -> str:
    """渲染合成 CODEOWNERS。`marker` 控制是否追加 marker **整行**。

    掺入注释行与空行：它们必须被规则解析器忽略，而 marker 恰恰只能从这一层读到，
    没有真实样本就测不出 (c) 那条。
    """
    lines = ["# 合成 fixture", ""]
    lines += [f"{pattern}  {owners}" for pattern, owners in rules]
    if marker:
        lines += ["", ownership.OWNERSHIP_SEMANTICS_MARKER]
    return "\n".join(lines) + "\n"


#: 一份**已完成迁移**的合成 CODEOWNERS：两条 A_asset 都由显式多 owner 规则命中。
MIGRATED = (
    ("*", "@alice @bob"),
    ("/src/persona/", "@alice"),
    ("/.github/", "@alice @bob"),
    ("/AGENTS.md", "@alice @bob"),
)

#: 与真实仓库当前形态同构：`.github/` 显式共同域，`AGENTS.md` 只落默认行。
NOT_MIGRATED = (
    ("*", "@alice @bob"),
    ("/src/persona/", "@alice"),
    ("/.github/", "@alice @bob"),
)

#: 展得开 `A_assets` 的合成 tracked universe。
SYNTHETIC_TRACKED = (
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    ".github/CODEOWNERS",
    ".github/scripts/ownership.py",
    ".github/workflows/python-ci.yml",
    "src/persona/model.py",
)


# ---------------------------------------------------------------------------
# A_assets 是冻结集合
# ---------------------------------------------------------------------------

def test_a_assets_are_exactly_the_two_frozen_forms():
    """`{AGENTS.md, .github/**}`，一条不多一条不少。

    `A_assets` 是历史账本的**分母**。扩大它会追溯改变已登记条目的分类基础，
    `#101` 对此的裁决是「已登记条目不因后续治理规则变化而重分类」。
    `CLAUDE.md` 是被明确裁定**不加入**的那一条，所以它在这里必须为假。
    """
    assert ownership.is_a_asset("AGENTS.md")
    assert ownership.is_a_asset(".github/CODEOWNERS")
    assert ownership.is_a_asset(".github/workflows/deeply/nested.yml")

    assert not ownership.is_a_asset("CLAUDE.md")
    assert not ownership.is_a_asset("README.md")
    assert not ownership.is_a_asset("persona_snapshot/writer.py")


def test_a_nested_file_named_agents_md_is_not_the_governance_contract():
    """`A_assets` 指的是仓库根那一份 `AGENTS.md`，不是任何同名文件。

    写成后缀匹配的话，日后某个子目录里出现一份说明文档就会被当成治理资产，
    静默把一张普通 PR 记进 `#101` 的账本。
    """
    assert not ownership.is_a_asset("docs/AGENTS.md")
    assert not ownership.is_a_asset("evaluation/characterbench/AGENTS.md")


def test_a_prefix_lookalike_directory_is_not_dot_github():
    """`.githubbed/` 不是 `.github/`。前缀判定必须带分隔符。"""
    assert not ownership.is_a_asset(".githubbed/config.yml")
    assert not ownership.is_a_asset("vendor/.github/CODEOWNERS")


def test_a_asset_paths_filters_and_sorts_the_tracked_universe():
    assert ownership.a_asset_paths(SYNTHETIC_TRACKED) == (
        ".github/CODEOWNERS",
        ".github/scripts/ownership.py",
        ".github/workflows/python-ci.yml",
        "AGENTS.md",
    )


# ---------------------------------------------------------------------------
# (c) marker 必须从原始文本读
# ---------------------------------------------------------------------------

def test_the_marker_is_invisible_to_the_rule_parser():
    """**本档最容易写错的一条。**

    `parse_codeowners()` 第一步是 `raw.split("#", 1)[0]`——注释在成为规则之前就被剥掉。
    因此「追加 marker 行」在规则层是一次**零变化**：规则数、规则内容全部相同。
    任何试图从 `parse_codeowners()` 的输出里找 marker 的实现，都会永远判它不存在，
    于是合同永远惰性、永远不承重，而且绿得毫无异样。
    """
    without = codeowners_text(MIGRATED)
    with_marker = codeowners_text(MIGRATED, marker=True)

    assert ownership.parse_codeowners(with_marker) == ownership.parse_codeowners(without)
    assert not ownership.has_semantics_marker(without)
    assert ownership.has_semantics_marker(with_marker)


def test_a_marker_appended_to_a_rule_line_is_not_a_marker():
    """行尾附注不是开关。

    `* @a @b  # ownership-semantics: explicit-v1` 在规则层被剥成一条普通规则，
    在评审 diff 时也最容易被看成对齐调整。开关必须独占一行才能被看见。
    """
    text = "* @alice @bob  " + ownership.OWNERSHIP_SEMANTICS_MARKER + "\n"

    assert ownership.parse_codeowners(text)  # 规则本身仍然有效
    assert not ownership.has_semantics_marker(text)


@pytest.mark.parametrize(
    "line",
    [
        "# ownership-semantics: explicit-v2",
        "#ownership-semantics: explicit-v1",
        "# ownership-semantics:explicit-v1",
        "# ownership-semantics: explicit-v1 ",  # 尾随空白由 strip() 吃掉，这条应为**真**
    ],
)
def test_near_miss_markers_fail_closed(line):
    """近似写法一律不识别，唯一例外是首尾空白。

    识别失败 → 不启用 C → 退回 A/legacy，是安全方向。
    识别过宽 → C 在未经验收的 CODEOWNERS 上生效，是不安全方向。
    """
    text = codeowners_text(MIGRATED) + line + "\n"
    expected = line.strip() == ownership.OWNERSHIP_SEMANTICS_MARKER
    assert ownership.has_semantics_marker(text) is expected


# ---------------------------------------------------------------------------
# (b) 判据是 match_kind，不是 owners 数量
# ---------------------------------------------------------------------------

def test_a_fallback_only_asset_is_a_violation_even_with_two_owners():
    """**这条是整份迁移合同的承重点。**

    `AGENTS.md` 只被默认行 `*` 命中，而默认行恰好写了两个人。于是：

        len(owners) > 1      → True   ← 错误判据会放行
        match_kind == explicit → False  ← 正确判据拦下

    两个判据在这条路径上给出相反答案，而在 `.github/**` 上给出相同答案。
    因此这是唯一能判别「validator 用的是哪个判据」的形态；没有它，一个只数 owners
    的实现能通过本档其余全部用例。
    """
    report = ownership.check_migration(
        codeowners_text(NOT_MIGRATED), SYNTHETIC_TRACKED
    )

    (violation,) = report.violations
    assert violation.path == "AGENTS.md"
    assert violation.match_kind == ownership.MATCH_FALLBACK
    assert violation.matched_pattern == "*"

    # 错误判据在同一条路径上会放行——把它写进断言，免得日后有人「简化」成数 owners。
    assert len(violation.owners) > 1
    assert ownership.c_classification(violation) == ownership.C_UNCLASSIFIED
    assert report.migration_complete is False


def test_an_explicit_single_owner_asset_is_also_a_violation():
    """显式但单人 ≠ 共同域。C 的三分类里它自成一类，不能并进「已迁移」。"""
    rules = NOT_MIGRATED + (("/AGENTS.md", "@alice"),)
    report = ownership.check_migration(codeowners_text(rules), SYNTHETIC_TRACKED)

    (violation,) = report.violations
    assert violation.path == "AGENTS.md"
    assert violation.match_kind == ownership.MATCH_EXPLICIT
    assert ownership.c_classification(violation) == ownership.C_SINGLE_OWNER
    assert report.migration_complete is False


def test_an_asset_no_rule_matches_at_all_is_a_violation():
    """没有默认行时 `AGENTS.md` 谁都不归。这与「只落 fallback」是两回事，都不算已迁移。"""
    rules = (("/.github/", "@alice @bob"),)
    report = ownership.check_migration(codeowners_text(rules), SYNTHETIC_TRACKED)

    (violation,) = report.violations
    assert violation.path == "AGENTS.md"
    assert violation.match_kind == ownership.MATCH_UNMATCHED
    assert violation.matched_pattern is None
    assert violation.owners == ()
    assert report.migration_complete is False


# ---------------------------------------------------------------------------
# (a) 必须在解析后的路径上判
# ---------------------------------------------------------------------------

def test_a_later_single_owner_rule_silently_breaks_inclusion():
    """**这条是「常驻」二字的理由。**

    `/.github/ @alice @bob` **一个字都没改**，但后面追加一条更窄的单 owner 规则之后，
    `last-match wins` 让 `.github/scripts/**` 归属整体变了。只检查「`/.github/` 这条
    规则是否存在且有两个 owner」的 validator 在这里仍然通过——它检查的是规则文本，
    不是解析结果。

    这也是一次性迁移检查不够用的原因：破坏发生在迁移**之后**的某一次提交里。
    """
    rules = MIGRATED + (("/.github/scripts/", "@alice"),)
    text = codeowners_text(rules, marker=True)

    # 前置：那条宽规则确实原样还在，破坏不是因为它被删了。
    assert ("/.github/", "@alice @bob") in rules

    report = ownership.check_migration(text, SYNTHETIC_TRACKED)

    (violation,) = report.violations
    assert violation.path == ".github/scripts/ownership.py"
    assert violation.matched_pattern == "/.github/scripts/"
    assert ownership.c_classification(violation) == ownership.C_SINGLE_OWNER
    assert report.migration_complete is False
    assert report.marker_contract_ok is False, "marker 还在，包含关系已破——必须转红"


# ---------------------------------------------------------------------------
# (d) marker 合同：迁移前惰性，迁移后承重
# ---------------------------------------------------------------------------

def test_without_a_marker_the_contract_is_inert():
    """没有 marker 时，存在违规也**不**判失败。

    合同管的是「marker 不得先于规则存在」，不是「必须立刻迁移」。把它写成后者会让
    Round 2 第 3 项之前的每一次提交都红着，判据随即被关掉——那才是真正失去保护。
    """
    report = ownership.check_migration(
        codeowners_text(NOT_MIGRATED), SYNTHETIC_TRACKED
    )

    assert report.marker_present is False
    assert report.migration_complete is False
    assert report.marker_contract_ok is True


def test_after_the_marker_a_violation_breaks_the_contract():
    """**惰性判据的非空洞证明。**

    真实仓库当前没有 marker，因此 `marker_contract_ok` 在那一侧恒为真。若机制本身
    从未在「marker 在场 + 有违规」的形态上被证明会转红，那条恒真断言就什么都没保证。
    这条用例就是那个证明，它必须留在合成侧——真实侧不允许为了测试而伪造 marker。
    """
    report = ownership.check_migration(
        codeowners_text(NOT_MIGRATED, marker=True), SYNTHETIC_TRACKED
    )

    assert report.marker_present is True
    assert report.migration_complete is False
    assert report.marker_contract_ok is False
    assert [e.path for e in report.violations] == ["AGENTS.md"]


def test_a_marker_on_a_fully_migrated_codeowners_is_allowed():
    """包含关系成立时 marker 合法，且 `A_assets` 全部落进 `shared`。"""
    report = ownership.check_migration(
        codeowners_text(MIGRATED, marker=True), SYNTHETIC_TRACKED
    )

    assert report.marker_present is True
    assert report.violations == ()
    assert report.migration_complete is True
    assert report.marker_contract_ok is True
    assert set(report.shared) == set(ownership.a_asset_paths(SYNTHETIC_TRACKED))


def test_inclusion_is_containment_not_equality():
    """C 可以把 A 描述不了的路径也判成共同域，这**不**影响包含关系成立。

    合同原文：「是包含，不是相等。下界保证旧 authority 不被 C 降级，上方留白允许 C
    表达 A 没有能力描述的共同 ownership。」写成相等的话，给 `/README.md` 补一条显式
    双 owner 规则就会让迁移判据莫名转红。
    """
    rules = MIGRATED + (("/README.md", "@alice @bob"),)
    report = ownership.check_migration(codeowners_text(rules), SYNTHETIC_TRACKED)

    assert report.migration_complete is True
    assert "README.md" not in report.shared, "README.md 不是 A_asset，不该出现在检查面里"


# ---------------------------------------------------------------------------
# 空集合不是通过
# ---------------------------------------------------------------------------

def test_an_empty_tracked_universe_is_not_a_completed_migration():
    """展不开任何 `A_asset` 时，「没有违规」为真，「已迁移」为假。

    朴素实现（`migration_complete = not violations`）会把两者返回同一个 `True`，
    于是一次在错误工作目录下的枚举就足以让 marker 凭空获准落地。
    """
    report = ownership.check_migration(codeowners_text(MIGRATED), [])

    assert report.checked == ()
    assert report.violations == ()
    assert report.migration_complete is False


def test_an_empty_universe_with_a_marker_breaks_the_contract():
    """承接上一条：空集合下 marker 必须被判为不合法，而不是「无事发生」。"""
    report = ownership.check_migration(codeowners_text(MIGRATED, marker=True), [])

    assert report.marker_present is True
    assert report.marker_contract_ok is False


# ---------------------------------------------------------------------------
# 合同层不得重跑一遍匹配逻辑
# ---------------------------------------------------------------------------

def test_the_report_never_disagrees_with_the_per_path_provenance():
    """分类必须从**同一份** per-path resolution 派生。

    `#101` 第四节：`fallback_only_paths` / `explicit_single_owner_paths` /
    `explicit_shared_paths` 若要提供，必须从统一的 per-path resolution 派生，
    不得各自重跑一遍 CODEOWNERS 逻辑。两份实现漂移时，「报告说共同域、resolver 说
    fallback」这种自相矛盾在任何单量断言下都看不出来。
    """
    text = codeowners_text(NOT_MIGRATED)
    rules = ownership.parse_codeowners(text)
    report = ownership.check_migration(text, SYNTHETIC_TRACKED)

    for entry in report.checked:
        assert entry == ownership.path_provenance(entry.path, rules)

    checked_paths = [e.path for e in report.checked]
    assert checked_paths == list(ownership.a_asset_paths(SYNTHETIC_TRACKED))
    assert set(report.shared).isdisjoint({e.path for e in report.violations})
    assert set(report.shared) | {e.path for e in report.violations} == set(checked_paths)


def test_classification_is_driven_by_the_authority_not_by_hardcoded_paths():
    """只改合成 CODEOWNERS 的 owner，不改任何代码，分类必须跟着变。

    一份碰巧写对当前仓库的硬编码（`if path.startswith(".github/"): shared`）能通过
    本档其余大部分用例，过不了这一条。
    """
    narrowed = tuple(
        (pattern, "@alice" if pattern == "/.github/" else owners)
        for pattern, owners in MIGRATED
    )
    report = ownership.check_migration(codeowners_text(narrowed), SYNTHETIC_TRACKED)

    assert {e.path for e in report.violations} == {
        ".github/CODEOWNERS",
        ".github/scripts/ownership.py",
        ".github/workflows/python-ci.yml",
    }
    assert report.shared == ("AGENTS.md",)


# ---------------------------------------------------------------------------
# 真实仓库：常驻断言（(d)）
# ---------------------------------------------------------------------------

def real_report():
    return ownership.check_migration(
        CODEOWNERS.read_text(encoding="utf-8"), tracked_universe()
    )


def test_the_marker_contract_holds_on_the_real_codeowners():
    """**常驻判据本体。** marker 在场 ⟹ 包含关系成立。

    当前无 marker，因此这条**空洞成立**；Round 2 第 3 项把 marker 与 `/AGENTS.md`
    显式规则放进同一次提交之后，它开始承重：任何日后收窄 `.github/**` 的规则都会
    在这里转红。它的非空洞性由合成侧的
    `test_after_the_marker_a_violation_breaks_the_contract` 保证。
    """
    assert real_report().marker_contract_ok is True


def test_the_real_repository_still_has_exactly_one_migration_violation():
    """**Round 2 第 3 项的绊线，故意留下的。**

    当前实测：`A_assets` 展开 6 条，违规 1 条 —— `AGENTS.md`，`match_kind = fallback`。
    第 3 项给 `/AGENTS.md` 补显式多 owner 规则时，这条会转红，必须在**同一次提交**里
    更新为「零违规 + marker 在场」。不这样绑，第 3 项就可能只改 CODEOWNERS 而不动
    marker，或只加 marker 而不动规则，两种都违反合同的三条 marker 规则。
    """
    report = real_report()

    assert report.marker_present is False
    assert [e.path for e in report.violations] == ["AGENTS.md"]
    assert report.violations[0].match_kind == ownership.MATCH_FALLBACK
    assert report.violations[0].matched_pattern == "*"
    assert report.migration_complete is False


def test_every_tracked_dot_github_path_is_already_explicitly_shared():
    """`.github/**` 一侧的迁移**已经**完成，且必须保持完成。

    不钉数量：新增一个 `.github/` 文件是良性的，不该把这条弄红。钉的是性质——
    每一条 tracked 的 `.github/` 路径都必须由显式多 owner 规则命中。(a) 描述的
    那种「更靠后的单 owner 规则」会在这里被抓住。
    """
    report = real_report()
    github_paths = [e for e in report.checked if e.path.startswith(".github/")]

    assert github_paths, "tracked universe 里一条 .github/ 路径都没有，枚举必然出错了"
    for entry in github_paths:
        assert entry.match_kind == ownership.MATCH_EXPLICIT, entry
        assert len(entry.owners) > 1, entry
        assert ownership.c_classification(entry) == ownership.C_SHARED, entry


def test_the_real_a_asset_universe_expands_to_both_forms():
    """两种 `A_asset` 形态都必须在检查面里出现。

    只展开出 `.github/**` 而漏掉 `AGENTS.md`（或反过来）时，上面几条真实断言会各自
    以「没有违规」或「.github 全绿」的形式静默通过。
    """
    checked = {e.path for e in real_report().checked}

    assert "AGENTS.md" in checked
    assert ".github/CODEOWNERS" in checked
    assert any(p.startswith(".github/workflows/") for p in checked)
