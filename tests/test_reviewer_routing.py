"""reviewer 路由以 CODEOWNERS 为唯一 authority（`#86`）。

## 本档钉的命题

    responsibility set = changed files → CODEOWNERS last-match → owners 并集
                         **与 PR author 无关**
    actionable set     = responsibility set 去掉作者（GitHub 不接受作者当 reviewer）

`#86` 的缺陷是这两个量被合成了一个：原 workflow 在求责任集的过程中就过滤作者，于是
「唯一负责人恰好是作者」被兜底逻辑变成「另一位工作线负责人负责」。实测 `#82` / `#83`
两个 persona-only 的 PR 都把 review 请求发给了对话策略线负责人。

## 给设计约束上牙齿的是哪一条

`test_routing_follows_the_authority_not_the_code`：**只改 synthetic CODEOWNERS 里某条
规则的 owner，不改任何路由代码，结果必须跟着变。** 一个碰巧写对当前 CODEOWNERS 的硬编码
（`if path.startswith("evaluation/characterbench")`）过不了这条——这正是原 workflow
第二张路径表的形态。

其余用例大多能被「另写一份正确的硬编码」骗过，只有这一条不能。

## 为什么用 importlib 加载生产模块

被测模块在 `.github/scripts/` 下。`.github` 以点开头，不是合法 Python 包名，pytest 也
默认不收集点目录，所以不能 `import`。用 `spec_from_file_location` 按路径加载——脚本留在
workflow 期望的位置，不为了可测试性在仓库根目录新增一个包。
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
OWNERSHIP_PY = REPO_ROOT / ".github" / "scripts" / "ownership.py"
CODEOWNERS = REPO_ROOT / ".github" / "CODEOWNERS"
AUTO_REVIEWER = REPO_ROOT / ".github" / "workflows" / "auto-reviewer.yml"


def _load():
    spec = importlib.util.spec_from_file_location("ownership", OWNERSHIP_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ownership = _load()


#: 合成 CODEOWNERS，**按顺序**的 (pattern, owners) 序列。
#:
#: 写成结构而不是一整段文本：`test_routing_follows_the_authority_not_the_code` 需要替换
#: 某条规则的 owner，用字符串 replace 就得依赖 fixture 里的精确空格数——那种测试会在
#: 有人重排对齐时莫名转红，而它本来要钉的是路由行为，不是排版。
#:
#: **不复制真实文件**：真实文件由 `test_the_real_codeowners_parses` 单独守住，行为断言
#: 建立在可随意改动的 fixture 上，否则改真实归属会连带改红一堆与归属无关的用例。
SYNTHETIC_RULES = (
    ("*", "@alice @bob"),
    ("/src/persona/", "@alice"),
    ("/src/dialogue/", "@bob"),
    ("/tests/persona/", "@alice"),
    ("/README.md", "@alice @bob"),
)


def synthetic_text(overrides: dict[str, str] | None = None) -> str:
    """渲染成 CODEOWNERS 文本；`overrides` 按 pattern 替换 owner。

    顺带把注释行与空行掺进去——它们必须被忽略，而这一点如果没有真实样本就测不到。
    """
    overrides = overrides or {}
    lines = ["# 合成 fixture，注释与空行都应被忽略", ""]
    for pattern, owners in SYNTHETIC_RULES:
        lines.append(f"{pattern}  {overrides.get(pattern, owners)}")
    return "\n".join(lines) + "\n"


@pytest.fixture
def rules():
    return ownership.parse_codeowners(synthetic_text())


# ---------------------------------------------------------------------------
# 前提：真实 CODEOWNERS 在支持的形态之内
# ---------------------------------------------------------------------------

def test_the_real_codeowners_parses():
    """解析器必须覆盖仓库现有文件的全部形态。

    这条不成立时，下面所有合成用例都还绿着，而生产路由会在第一次运行时直接失败。
    """
    rules = ownership.parse_codeowners(CODEOWNERS.read_text(encoding="utf-8"))
    assert rules, "真实 CODEOWNERS 解析不出任何规则"
    assert rules[0].pattern == "*", "默认行必须排在最前，否则 last-match 语义下它会覆盖一切"


# ---------------------------------------------------------------------------
# last-match + 并集
# ---------------------------------------------------------------------------

def test_the_last_matching_rule_wins(rules):
    """`/src/persona/` 排在默认行之后，因此覆盖它。

    读到第一条匹配就停会得到 `{alice, bob}`——那正是 `#85` 正文里我犯过的错。
    """
    assert ownership.owners_for_path("src/persona/x.py", rules) == ("@alice",)


def test_an_unmatched_path_falls_to_the_default_line(rules):
    assert ownership.owners_for_path("pipeline.py", rules) == ("@alice", "@bob")


def test_the_responsibility_set_is_the_union_over_all_changed_files(rules):
    """**并集**，不是「多数文件属谁」。

    只要有一个文件落在共同域，整个 PR 就是共同域——这正是 `#85` 判错的那一步。
    """
    single = ownership.responsibility_set(["src/persona/a.py"], rules)
    mixed = ownership.responsibility_set(
        ["src/persona/a.py", "src/persona/b.py", "README.md"], rules
    )
    assert single == {"@alice"}
    assert mixed == {"@alice", "@bob"}, "三份里两份属 persona 线，但 README 让它成为共同域"


# ---------------------------------------------------------------------------
# 作者无关性 —— `#86` 的核心
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("author", ["@alice", "@bob", "@carol", "", "ALICE"])
def test_the_responsibility_set_does_not_depend_on_the_author(rules, author):
    """同一组 changed files，任何作者下责任集必须完全相同。

    参数里放了 `""` 与大小写变体：责任集函数签名里根本没有 author，所以这条在当前实现下
    是**结构性**成立的；保留它是为了让「有人把 author 收回责任计算」立刻转红。
    """
    paths = ["src/persona/a.py", "README.md"]
    assert ownership.responsibility_set(paths, rules) == {"@alice", "@bob"}


def test_a_sole_owner_who_is_the_author_yields_an_empty_request_not_a_transfer():
    """**`#86` 观测到的缺陷本身。**

    persona-only 的 PR、唯一负责人恰好是作者时：
        responsibility  = {alice}      不变
        actionable      = ()           GitHub 不能请求作者
        绝不能变成 {bob}
    """
    responsibility = {"@alice"}
    assert ownership.actionable_reviewers(responsibility, "@alice") == ()
    assert ownership.actionable_reviewers(responsibility, "@bob") == ("@alice",)


def test_a_co_domain_pr_still_requests_the_other_owner():
    """对照组：共同域里请求另一位是**正确**的。

    他本来就在责任集里，不是作者过滤后「被转移过来」的。缺这条对照，上一条会被
    「一律不请求任何人」这种坏实现满足。
    """
    responsibility = {"@alice", "@bob"}
    assert ownership.actionable_reviewers(responsibility, "@alice") == ("@bob",)


@pytest.mark.parametrize("author", ["@alice", "alice", "@Alice", "ALICE"])
def test_the_author_filter_normalises_both_sides(author):
    """**两侧形态本来就不同**：CODEOWNERS 记 `@alice`，GitHub 给的是裸 `alice`。

    这条是写测试时抓出来的真实缺陷：初版直接 `r.lower() != author.lower()`，于是
    `@alice` 永远不等于 `alice`，作者过滤**从不命中**。症状很隐蔽——责任集算对了，
    API 请求里带上作者本人被静默拒绝，看起来像"配置没生效"而不是逻辑错误。

    登录名大小写不敏感，所以大小写变体也一并参数化。
    """
    assert ownership.actionable_reviewers({"@Alice"}, author) == ()
    assert ownership.actionable_reviewers({"@Alice", "@bob"}, author) == ("@bob",)


# ---------------------------------------------------------------------------
# 给设计约束上牙齿：authority 变，结果必须跟着变
# ---------------------------------------------------------------------------

def test_routing_follows_the_authority_not_the_code():
    """**本档最重要的一条。**

    只改 fixture 里 `/src/persona/` 的 owner，不改任何路由代码，结果必须跟着变。
    硬编码 `if path.startswith("src/persona")` 即使当前答案正确也过不了这条。
    """
    before = ownership.parse_codeowners(synthetic_text())
    after = ownership.parse_codeowners(synthetic_text({"/src/persona/": "@carol"}))

    paths = ["src/persona/a.py"]
    assert ownership.responsibility_set(paths, before) == {"@alice"}
    assert ownership.responsibility_set(paths, after) == {"@carol"}


def test_adding_a_later_rule_changes_the_winner():
    """新增一条更靠后的规则必须覆盖既有的——顺序语义本身也要可证伪。"""
    extended = ownership.parse_codeowners(synthetic_text() + "/src/persona/secret/  @dave\n")
    assert ownership.owners_for_path("src/persona/secret/x.py", extended) == ("@dave",)
    assert ownership.owners_for_path("src/persona/x.py", extended) == ("@alice",)


# ---------------------------------------------------------------------------
# per-path provenance（`#100` Round 2 第 1 项）
# ---------------------------------------------------------------------------
#
# 这一节钉的是「凭哪条规则」，不是「谁负责」。两者在当前仓库里恰好无法互推：
#
#     AGENTS.md                     ('@hn666', '@Jy1-Xu')   落 `*`          fallback
#     .github/scripts/ownership.py  ('@hn666', '@Jy1-Xu')   落 `/.github/`  explicit
#
# owners 逐字相同。迁移 validator 要判的是「是否被**明确指定**为共同域」，只看 owners
# 会把这两条判成同一类，于是 `AGENTS.md` 在 A 侧被认定为共同域资产、在 C 侧被判成
# unclassified —— 正是迁移合同要挡的 authority 冲突。唯一能分辨的是 `match_kind`。

def test_provenance_reports_the_exact_explicit_rule(rules):
    """精确规则：四个字段都要对，不能只对 owners。"""
    entry = ownership.path_provenance("README.md", rules)
    assert entry.path == "README.md"
    assert entry.matched_pattern == "/README.md"
    assert entry.match_kind == ownership.MATCH_EXPLICIT
    assert entry.owners == ("@alice", "@bob")


def test_provenance_reports_the_directory_rule_that_actually_won(rules):
    """目录形态：获胜的是 `/src/persona/`，不是同样匹配的默认行。"""
    entry = ownership.path_provenance("src/persona/deep/nested/x.py", rules)
    assert entry.matched_pattern == "/src/persona/"
    assert entry.match_kind == ownership.MATCH_EXPLICIT
    assert entry.owners == ("@alice",)


def test_the_default_line_is_reported_as_fallback_not_as_an_explicit_owner(rules):
    """落默认行必须**显式标成 fallback**。

    把它标成 explicit 是本节要防的主缺陷形态：默认行的 owners 恰好等于共同域负责人
    集合，标错之后每一个下游判据都会得到「这条资产被明确指定为共同域」这个假命题，
    而它在 owners 层面看起来完全正确。
    """
    entry = ownership.path_provenance("pipeline.py", rules)
    assert entry.matched_pattern == "*"
    assert entry.match_kind == ownership.MATCH_FALLBACK
    assert entry.owners == ("@alice", "@bob")


def test_provenance_shows_the_winning_pattern_when_several_rules_match():
    """多条规则同时匹配时，provenance 必须指向**真正获胜**的那条。

    三层同时命中：`*` → `/src/persona/` → `/src/persona/secret/`。
    读到第一条匹配就停会报 `*`（且 `match_kind` 变成 fallback），
    这两处错误都能被本条抓到。
    """
    extended = ownership.parse_codeowners(
        synthetic_text() + "/src/persona/secret/  @dave\n"
    )
    deep = ownership.path_provenance("src/persona/secret/x.py", extended)
    assert deep.matched_pattern == "/src/persona/secret/"
    assert deep.match_kind == ownership.MATCH_EXPLICIT
    assert deep.owners == ("@dave",)

    # 同一次里钉住"没被最后一条误伤"的那一半，否则一个"永远返回最后一条规则"的实现
    # 也能通过上面三行。
    shallow = ownership.path_provenance("src/persona/x.py", extended)
    assert shallow.matched_pattern == "/src/persona/"
    assert shallow.owners == ("@alice",)


def test_an_unmatched_path_is_reported_as_unmatched_and_never_guesses_an_owner():
    """没有默认行时：`unmatched` + `matched_pattern=None` + 空 owners。

    这个状态在真实 CODEOWNERS 上**不可达**（它有默认行）。钉它是为了守住「删掉默认行」
    这条改动：没有本条时，那种改动会让下游拿到一个 owners 为空却标着 fallback 的条目。
    """
    rules = ownership.parse_codeowners("/src/persona/  @alice\n")
    entry = ownership.path_provenance("elsewhere.py", rules)
    assert entry.matched_pattern is None
    assert entry.match_kind == ownership.MATCH_UNMATCHED
    assert entry.owners == ()


def test_owners_for_path_and_provenance_cannot_disagree(rules):
    """两个出口必须出自同一次匹配。

    `owners_for_path()` 派生自 `path_provenance()`；本条是那个结构约束的可证伪形态——
    有人把它改回自带匹配循环时，只要两份实现在任一路径上分叉就会转红。
    """
    paths = [
        "src/persona/x.py", "src/dialogue/y.py", "tests/persona/z.py",
        "README.md", "pipeline.py", "src/persona/secret/deep.py",
    ]
    for path in paths:
        assert ownership.owners_for_path(path, rules) == ownership.path_provenance(path, rules).owners


def test_resolve_emits_provenance_consistent_with_the_responsibility_set():
    """`resolve()` 的三个量派生自同一份 provenance，不得互相矛盾。"""
    text = synthetic_text()
    paths = ["src/persona/a.py", "src/dialogue/b.py", "pipeline.py"]
    result = ownership.resolve(text, paths, "@carol")

    assert [entry["path"] for entry in result["provenance"]] == paths, "顺序即输入顺序"
    union = {owner for entry in result["provenance"] for owner in entry["owners"]}
    assert sorted(union) == result["responsibility"]
    assert [entry["match_kind"] for entry in result["provenance"]] == [
        ownership.MATCH_EXPLICIT, ownership.MATCH_EXPLICIT, ownership.MATCH_FALLBACK,
    ]


def test_identical_owners_are_still_distinguishable_by_match_kind():
    """**本节最重要的一条。**

    两条路径 owners 逐字相同、`match_kind` 必须不同。任何「由 owners 反推 provenance」
    的实现都过不了这条，而那正是 Round 2 迁移 validator 会踩的坑。
    """
    rules = ownership.parse_codeowners(synthetic_text())
    fallback = ownership.path_provenance("pipeline.py", rules)
    explicit = ownership.path_provenance("README.md", rules)

    assert fallback.owners == explicit.owners == ("@alice", "@bob")
    assert fallback.match_kind == ownership.MATCH_FALLBACK
    assert explicit.match_kind == ownership.MATCH_EXPLICIT


def test_real_default_line_provenance_remains_distinct_from_explicit_shared():
    """同一命题在**真实** CODEOWNERS 上的形态。上一条用的是合成 fixture。

    算法 C 的分类跑在真实文件上：`fallback-only → unclassified`、
    `explicit + >1 owner → 共同域`。真实文件里默认行的 owners 恰好等于共同域显式规则的
    owners，所以这两类在 owners 层面**完全不可分辨**；合成 fixture 绿着、真实文件上两者
    塌成同一形态时，分类会静默给出错误答案而没有任何用例说话。

    探针用一条**不被任何显式规则覆盖**的路径，不绑具体资产。此前这条绑 `AGENTS.md`
    并把它记述成「Round 2 迁移起点，第 3 步补显式多 owner 规则时本条必须转红」——那条
    路径已被方案 B 永久取代：现在走的是 retirement，不会再给 `AGENTS.md` 补显式归属，
    该资产本身也已按交付边界退出版本库（`#130` / Round 2 3R-b）。

    机械绊线保留，触发条件比原来更宽：默认行被删、默认行 owners 被改、`/.github/` 的
    显式 owners 被改、或有人新增规则把这条探针路径纳入显式归属——任一都转红。
    """
    real = ownership.parse_codeowners(CODEOWNERS.read_text(encoding="utf-8"))
    fallback = ownership.path_provenance("a/path/nobody/declared.py", real)
    shared_explicit = ownership.path_provenance(".github/scripts/ownership.py", real)

    assert fallback.matched_pattern == "*"
    assert fallback.match_kind == ownership.MATCH_FALLBACK
    assert shared_explicit.matched_pattern == "/.github/"
    assert shared_explicit.match_kind == ownership.MATCH_EXPLICIT
    assert fallback.owners == shared_explicit.owners, (
        "两者 owners 相同正是问题所在：只看 owners 的判据分辨不出它们"
    )


# ---------------------------------------------------------------------------
# fail closed：不认识的形态必须炸，不得静默兜底
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("pattern", [
    "docs/",            # 无前导 /（gitignore 风格任意深度匹配）
    "/src/**/x.py",     # ** 递归
    "/src/*.py",        # 中缀 glob
    "/src/[ab]/",       # 字符类
    "!/src/persona/",   # 否定
])
def test_unsupported_patterns_fail_closed(pattern):
    """实现一半的 glob 比不实现更危险：它会在某些 pattern 上静默给出错误答案。"""
    with pytest.raises(ownership.UnsupportedCodeownersPattern):
        ownership.parse_codeowners(f"{pattern}  @alice\n")


def test_a_pattern_without_owners_is_rejected():
    with pytest.raises(ownership.UnsupportedCodeownersPattern):
        ownership.parse_codeowners("/src/persona/\n")


def test_there_is_no_default_fallback_when_nothing_matches():
    """没有默认行时，无人负责必须是**显式空集**，不是悄悄塞进两位负责人。

    原 workflow 的 `reviewers.size === 0 → 加两个人` 正是缺陷的藏身处：它把
    「没匹配上」静默变成了「两人共同域」。
    """
    rules = ownership.parse_codeowners("/src/persona/  @alice\n")
    assert ownership.owners_for_path("elsewhere.py", rules) == ()
    assert ownership.responsibility_set(["elsewhere.py"], rules) == frozenset()


def test_resolve_reports_unowned_paths_instead_of_hiding_them():
    """`resolve()` 要把「没人负责」原样报出来，让调用方能 fail closed。"""
    result = ownership.resolve("/src/persona/  @alice\n", ["elsewhere.py"], "@bob")
    assert result["unowned_paths"] == ["elsewhere.py"]


# ---------------------------------------------------------------------------
# 真实 CODEOWNERS 上复现 `#86` 观测到的两个 PR
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("paths,expected", [
    # `#83` 的实际 changed files —— 当时被路由给了 Jy1-Xu
    ([
        "evaluation/characterbench/calibration/validation.py",
        "tests/evaluation/characterbench/calibration/test_validation.py",
    ], {"@hn666"}),
    # `#82` 同形
    ([
        "evaluation/characterbench/calibration/io/prepare_release.py",
        "tests/evaluation/characterbench/calibration/test_release_business_validation.py",
    ], {"@hn666"}),
    # `#85`：两份 docs 属人设线，但 README.md 让它成为共同域
    ([
        "README.md",
        "docs/characterbench/a3_mc_pr3_section14_evidence.md",
    ], {"@hn666", "@Jy1-Xu"}),
    # 对话策略线
    (["dialogue_strategy/x.py"], {"@Jy1-Xu"}),
    # AGENTS.md 只命中默认行
    (["AGENTS.md"], {"@hn666", "@Jy1-Xu"}),
])
def test_the_observed_regressions_route_correctly_now(paths, expected):
    """用真实 CODEOWNERS 复现 `#86` 的观测样本。

    这几组**依赖当前真实归属**，改 CODEOWNERS 会让它们转红——那是预期的：改归属本来就
    该让「这些 PR 归谁」的登记一起被复核。行为性质由上面的合成用例承担，这里只钉观测样本。
    """
    rules = ownership.parse_codeowners(CODEOWNERS.read_text(encoding="utf-8"))
    assert ownership.responsibility_set(paths, rules) == expected


def test_the_83_case_no_longer_transfers_to_the_other_work_line():
    """把 `#86` 的观测结论钉成一条断言：作者是 hn666 时不得请求 Jy1-Xu。"""
    rules = ownership.parse_codeowners(CODEOWNERS.read_text(encoding="utf-8"))
    responsibility = ownership.responsibility_set(
        ["evaluation/characterbench/calibration/validation.py"], rules
    )
    assert responsibility == {"@hn666"}
    assert ownership.actionable_reviewers(responsibility, "hn666") == ()


# ---------------------------------------------------------------------------
# workflow 侧：不得存在第二份路径 authority
# ---------------------------------------------------------------------------

def _workflow() -> dict:
    return yaml.safe_load(AUTO_REVIEWER.read_text(encoding="utf-8"))


def _scripts() -> list[str]:
    out: list[str] = []
    for job in _workflow().get("jobs", {}).values():
        for step in job.get("steps", []) or []:
            body = (step.get("with") or {}).get("script")
            if isinstance(body, str):
                out.append(body)
            if isinstance(step.get("run"), str):
                out.append(step["run"])
    return out


def test_the_workflow_no_longer_hardcodes_any_path_table():
    """`startsWith(` 是原实现那张路径表的形态。彻底禁掉它，而不是订正它。"""
    for body in _scripts():
        assert "startsWith(" not in body, (
            "auto-reviewer 里又出现了按路径前缀判断的第二份 authority；"
            "归属只能来自 .github/CODEOWNERS"
        )


def test_the_workflow_delegates_to_the_resolver():
    assert any("ownership.py" in b for b in _scripts()), "workflow 没有调用 CODEOWNERS 解析器"


# ---------------------------------------------------------------------------
# Topology gates（`#86` 第二阶段）：控制面代码与 ownership 数据是**两个** authority
# ---------------------------------------------------------------------------
#
# `#90` 修好了实现却没有改变生产行为：`pull_request_target` 从**默认分支**加载 workflow
# 定义，而修复只进了 `dev-persona`。`#92` 作为合并后第一个 PR 仍被旧逻辑路由
# （run 31963794023：step 名 `Select and request reviewers`、`touchesPersona` 命中 2 次、
# `ownership.py` 命中 0 次）。
#
# 因此这一版把两个 authority 分开：
#
#     控制面可执行代码   checkout ${{ github.sha }}      —— 默认分支那一份
#     ownership 数据     API 取 CODEOWNERS，ref = pull_request.base.sha
#     changed files      API listFiles
#
# 早先那条 `test_the_workflow_checks_out_the_base_side_explicitly` 断言 checkout 必须是
# `base.sha`——**那个设计是错的**，不是措辞问题：`dev-dialogue` / `dev-llm` 上根本没有
# `.github/scripts/ownership.py`（实测），从 base 侧 checkout 取 resolver 在那两条线上必然
# 找不到脚本。它被下面的 T1 取代。

def _checkout_refs() -> list:
    return [
        (step.get("with") or {}).get("ref")
        for job in _workflow().get("jobs", {}).values()
        for step in job.get("steps", []) or []
        if str(step.get("uses", "")).startswith("actions/checkout")
    ]


def test_t1_the_control_plane_code_comes_from_the_default_branch():
    """**T1 control-plane executable authority。**

    `checkout` 必须取 `${{ github.sha }}`——`pull_request_target` 下它指向默认分支，也就是
    真正被加载的那份控制面。改成 `base.sha` 会重新引入 `#86` 第二阶段要消掉的那个缺陷
    （另外两条集成分支没有 resolver）；改成 `head.sha` 更糟：被执行的脚本会变成 PR 可控
    代码，而本 workflow 带 `pull-requests: write`。
    """
    refs = _checkout_refs()
    assert refs, "workflow 没有显式的 checkout step"
    assert all(r and "github.sha" in r for r in refs), (
        f"控制面 checkout 的 ref 不是 github.sha：{refs}"
    )
    for bad in ("base.sha", "head.sha", "head.ref"):
        assert not any(r and bad in r for r in refs), (
            f"控制面 checkout 用了 {bad}——可执行代码必须来自默认分支控制面"
        )


def test_t2_the_ownership_data_comes_from_the_pr_base_sha():
    """**T2 ownership-data authority。**

    `CODEOWNERS` 必须经 API 按 `pull_request.base.sha` 取得：归属数据要跟着 PR 的 base 走
    （`dev-dialogue` / `dev-llm` 的 CODEOWNERS 与 `dev-persona` 已经分叉），但**不执行**
    base 分支的任何代码。

    取成默认分支那一份是错的：那会让所有 PR 都按 `main` 的历史归属路由。
    """
    bodies = "\n".join(_scripts())
    assert "CODEOWNERS" in bodies, "workflow 没有取 CODEOWNERS"
    assert "getContent" in bodies or "repos/contents" in bodies, (
        "CODEOWNERS 应经 GitHub API 取得，而不是从 checkout 出来的工作区读"
    )

    # **断言 `ref:` 这个实参本身，而不是「字符串出现过」。**
    #
    # 初版写成 `"pull_request.base.sha" in bodies`，被单点反证证伪：把
    # `ref: context.payload.pull_request.base.sha` 改成 `ref: context.sha` 之后，
    # 本条**仍然通过**——因为同一段脚本里那行 core.info 日志也含这个字符串。
    # 在脚本文本里做子串匹配分不清「真的在用」和「只是提到」，与
    # `test_ci_workflow_steps.py` 当初靠变异补出 `_strip_shell_comments()` 是同一类错误。
    assert re.search(r"\bref:\s*context\.payload\.pull_request\.base\.sha\b", bodies), (
        "getContent 的 ref 实参不是 pull_request.base.sha——归属数据必须跟着 PR 的 base 走"
    )
    for bad in (r"\bref:\s*context\.sha\b", r"\bref:\s*['\"]main['\"]"):
        assert not re.search(bad, bodies), (
            "CODEOWNERS 取成了默认分支那一份；那会让所有 PR 都按 main 的历史归属路由"
        )


def test_the_workflow_still_uses_pull_request_target():
    """不要改成 `pull_request`：脚本从不 checkout PR 代码，当前形态是安全的，
    而 `pull_request` 在 fork 场景下拿不到向 PR 写 reviewer 所需的权限。

    键取 `True` 是 YAML 1.1 的坑：裸 `on:` 会被解析成布尔真，不是字符串 `"on"`。
    两个键都试，免得将来换 YAML 版本时这条以「找不到触发器」的形式假红。
    """
    doc = _workflow()
    triggers = doc.get(True, doc.get("on"))
    assert triggers is not None, "解析不出 on: 段"
    assert "pull_request_target" in triggers, "触发器不再是 pull_request_target"


#: 四条必须覆盖的目标分支。`main` 不能漏：旧 workflow 的触发列表里有它，新版若丢掉，
#: 指向 main 的 PR 会**完全没有** reviewer 路由——而这种缺失不会报错，只是静默不发请求。
EXPECTED_TRIGGER_BRANCHES = frozenset({"main", "dev-persona", "dev-dialogue", "dev-llm"})


def test_t3_the_trigger_covers_exactly_the_four_target_branches():
    """**T3 trigger coverage。**

    断言的是**解析后的分支集合**，不是「四个字符串出现过」。后者挡不住三种情形：
    分支名写重复、拼错一个字母（原名仍在别处出现）、或把值放进注释里。
    """
    doc = _workflow()
    triggers = doc.get(True, doc.get("on"))
    branches = (triggers or {}).get("pull_request_target", {}).get("branches")
    assert branches is not None, "pull_request_target 没有 branches 过滤"

    parsed = list(branches)
    assert len(parsed) == len(set(parsed)), f"branches 有重复项：{parsed}"
    assert set(parsed) == EXPECTED_TRIGGER_BRANCHES, (
        f"触发分支集合不符：实得 {sorted(set(parsed))}，"
        f"期望 {sorted(EXPECTED_TRIGGER_BRANCHES)}"
    )


# ---------------------------------------------------------------------------
# CLI 契约：workflow 实际调用的是 main()
# ---------------------------------------------------------------------------

def test_the_cli_emits_the_two_sets_separately(tmp_path, capsys):
    """workflow 消费的是 `main()` 的 stdout JSON，所以这个契约必须有用例。

    上面全部断言都直接调库函数——库对了而 CLI 参数顺序写错，workflow 照样是坏的。
    """

    codeowners = tmp_path / "CODEOWNERS"
    codeowners.write_text(synthetic_text(), encoding="utf-8")
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(["src/persona/a.py"]), encoding="utf-8")

    code = ownership.main(["ownership.py", str(codeowners), str(changed), "alice"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["responsibility"] == ["@alice"]
    assert payload["actionable"] == [], "唯一负责人是作者时必须是空集，不是换一个人"


def test_the_cli_fails_closed_on_unowned_paths(tmp_path, capsys):
    """没有默认行、又有文件无人负责时必须非零退出，让整个 run 失败。"""

    codeowners = tmp_path / "CODEOWNERS"
    codeowners.write_text("/src/persona/  @alice\n", encoding="utf-8")
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(["elsewhere.py"]), encoding="utf-8")

    assert ownership.main(["ownership.py", str(codeowners), str(changed), "bob"]) == 2
    assert "没有任何 CODEOWNERS 规则匹配" in capsys.readouterr().err


@pytest.mark.parametrize("owner", ["@org/team", "someone@example.com", "hn666", "@"])
def test_non_personal_owner_forms_fail_closed(owner):
    """`@org/team` 与邮箱在 `requestReviewers` 里走**不同参数**。

    当成个人账号提交会被 API 静默忽略——责任集看起来算对了，实际没人收到请求。
    这种"看起来成功"的失败模式必须在解析期就挡住。
    """
    with pytest.raises(ownership.UnsupportedCodeownersPattern):
        ownership.parse_codeowners(f"/src/persona/  {owner}\n")
