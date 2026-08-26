"""changed files → PR responsibility set（`#86`）。

## 为什么这个文件存在

`auto-reviewer.yml` 此前自带**第二份路径 authority**（`touchesPersona` / `touchesDialogue`
/ `touchesShared` 三张表），与 `.github/CODEOWNERS` 已经不是同一个模型，实测把
persona-only 的 PR（`#82`、`#83`）路由给了对话策略线负责人。

修复方向不是把第二张表补完整，而是**取消它**：ownership authority 只有 `CODEOWNERS`，
本模块从它派生，不复述任何路径。`CLAUDE.md` 早写过「不单独维护第二份规则——两份规则
各自漂移时，漏掉的那条正好会是出事的那条」，这里是它的自动化版本。

## 三个必须分开的量

    responsibility set          = changed files → CODEOWNERS last-match → owners 并集
                                  **与 PR author 无关**
    actionable review-request   = responsibility set 中 GitHub 实际允许 request 的人
                                  （GitHub 不接受把作者请求成 reviewer）
    per-path provenance         = 每个路径**凭哪条规则**拿到这些 owner
                                  （`matched_pattern` + `match_kind`）

前两个合成一个量正是原实现出错的根源：它在求责任集的过程里就把作者过滤掉了，于是
「唯一负责人恰好是作者」被兜底逻辑变成了「另一位工作线负责人负责」。责任不会因为
谁提交而转移，只有**能不能发出请求**会变。

## 为什么 provenance 不能由 owners 反推（`#100` Round 2 第 1 项）

`owners` 丢掉了「凭什么」。实测当前仓库里四条路径的 owners **完全相同**：

    AGENTS.md                     ('@hn666', '@Jy1-Xu')   ← 落 `*`，fallback
    CLAUDE.md                     ('@hn666', '@Jy1-Xu')   ← 落 `*`，fallback
    persona_snapshot/x.py         ('@hn666', '@Jy1-Xu')   ← 落 `*`，fallback
    .github/scripts/ownership.py  ('@hn666', '@Jy1-Xu')   ← 落 `/.github/`，explicit

只看 `len(owners) > 1` 的判据把这四条判成同一类。Round 2 的迁移 validator 要判的却是
「这条资产是否**被明确指定**为共同域」——`AGENTS.md` 与本文件在那个判据下必须分属两类，
而唯一能分辨它们的就是 `match_kind`。**默认行的 owners 恰好等于共同域负责人集合是一个
巧合，不是一条可依赖的性质**：改一次 CODEOWNERS 默认行就会让基于 owners 的判据静默失真。

## 支持的 pattern 形态与 fail closed

只支持 `CODEOWNERS` 里实际出现的三种形态：

    *              默认行，匹配一切
    /path/to/dir/  目录前缀
    /path/to/file  精确路径（同时匹配其下内容，与 CODEOWNERS 语义一致）

遇到任何其它形态（不带前导 `/`、含 `*` `?` `[` `]` 或反斜杠等 glob 元字符、否定 `!`）
一律抛 `UnsupportedCodeownersPattern`，让整个 run 失败并报出该行。

（这里写「反斜杠」而不是把它放进反引号：模块 docstring 不是 raw 字符串，裸反斜杠会触发
`SyntaxWarning: invalid escape sequence`——本轮 CI 实测到过一次，是本文件引入的。）

**刻意不提供任何默认兜底。** 原实现 `reviewers.size === 0` 就塞两个人，把「没匹配上」
静默变成「两人共同域」——那正是缺陷的藏身处。没有默认行时无人负责应当是**显式错误**，
不是悄悄扩大责任面。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Iterable, NamedTuple


class UnsupportedCodeownersPattern(ValueError):
    """CODEOWNERS 里出现了本模块未实现的 pattern 形态。

    单独一个异常类而不是复用 `ValueError`：调用方（workflow）需要把它与「文件读不到」
    之类的错误区分开——前者要求人去扩展解析器，后者是环境问题。
    """


class Rule(NamedTuple):
    """一条 CODEOWNERS 规则。`pattern` 保留原文，用于错误消息与调试。"""

    pattern: str
    owners: tuple[str, ...]


#: `match_kind` 的三个取值。写成常量而不是裸字符串：下游 validator 要按它分类，
#: 拼错一个字母的后果是「那一类恰好没有成员」——一个静默通过的空集合判据。
MATCH_EXPLICIT = "explicit"
MATCH_FALLBACK = "fallback"
MATCH_UNMATCHED = "unmatched"


class PathOwnership(NamedTuple):
    """单个路径的归属**及其来源**。

    `matched_pattern` 是**获胜**规则的 pattern 原文，不是第一条匹配的，也不是全部匹配
    规则的列表——CODEOWNERS 以最后匹配者为准，只有获胜者决定 owners，记录别的会让下游
    以为自己在看一个多选项集合。无任何规则匹配时为 `None`。
    """

    path: str
    matched_pattern: str | None
    match_kind: str
    owners: tuple[str, ...]


#: glob 元字符。裸 `*` 默认行单独放行，其余一律拒绝——本模块不实现 gitignore 风格匹配，
#: 实现一半会比不实现更危险：它会在某些 pattern 上静默给出错误答案。
_GLOB_CHARS = frozenset("*?[]\\")

#: 只接受个人账号形态的 owner。CODEOWNERS 还允许邮箱与 `@org/team`，但那两种在
#: `pulls.requestReviewers` 里走的是**不同参数**（`team_reviewers`），当成个人账号提交
#: 会被静默忽略——责任集看起来算对了，实际没人收到请求。当前文件里没有这两种形态，
#: 出现即 fail closed。
_OWNER_RE = re.compile(r"\A@[A-Za-z0-9][A-Za-z0-9-]*\Z")


def _parse_pattern(pattern: str) -> str:
    """校验 pattern 形态，返回用于匹配的规范化 body。

    返回值约定：`"*"` 表示默认行；其余返回去掉前导 `/` 后的路径（目录形态保留尾随 `/`）。
    """
    if pattern == "*":
        return "*"
    if pattern.startswith("!"):
        raise UnsupportedCodeownersPattern(f"不支持否定 pattern：{pattern!r}")
    if not pattern.startswith("/"):
        raise UnsupportedCodeownersPattern(
            f"不支持无前导 `/` 的 pattern（gitignore 风格的任意深度匹配）：{pattern!r}"
        )
    if _GLOB_CHARS & set(pattern):
        raise UnsupportedCodeownersPattern(f"不支持含 glob 元字符的 pattern：{pattern!r}")
    return pattern[1:]


def parse_codeowners(text: str) -> tuple[Rule, ...]:
    """CODEOWNERS 文本 → 规则序列，**保持文件内顺序**。

    顺序即语义：CODEOWNERS 以**最后**匹配的规则为准，所以这里绝不能排序或去重。
    """
    rules: list[Rule] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        pattern, *owners = line.split()
        if not owners:
            raise UnsupportedCodeownersPattern(f"pattern 没有 owner：{raw.strip()!r}")
        _parse_pattern(pattern)
        for owner in owners:
            if not _OWNER_RE.fullmatch(owner):
                raise UnsupportedCodeownersPattern(
                    f"不支持的 owner 形态 {owner!r}：只接受 @个人账号；邮箱与 @org/team "
                    "在 requestReviewers 里走不同参数，当成个人账号提交会被静默忽略"
                )
        rules.append(Rule(pattern, tuple(owners)))
    return tuple(rules)


def _matches(pattern: str, path: str) -> bool:
    body = _parse_pattern(pattern)
    if body == "*":
        return True
    if body.endswith("/"):
        return path.startswith(body)
    # 无尾随 `/`：既匹配这个路径本身，也匹配它作为目录时的内容——与 CODEOWNERS 语义
    # 一致，且不需要猜 `/docs` 指的是文件还是目录。
    return path == body or path.startswith(body + "/")


def path_provenance(path: str, rules: Iterable[Rule]) -> PathOwnership:
    """单个文件的归属及其来源。**最后匹配的规则获胜。**

    `match_kind` 由 `_parse_pattern()` 判定而不是直接比对 `"*"` 字面量：pattern 语法的
    authority 只有那一个函数，在这里重写一遍「什么算默认行」就又是一份会漂移的副本，
    而漂移的那一版一定是把某些 fallback 误报成 explicit——那正是本函数要防的方向。
    """
    winner: Rule | None = None
    for rule in rules:
        if _matches(rule.pattern, path):
            winner = rule
    if winner is None:
        return PathOwnership(path, None, MATCH_UNMATCHED, ())
    kind = MATCH_FALLBACK if _parse_pattern(winner.pattern) == "*" else MATCH_EXPLICIT
    return PathOwnership(path, winner.pattern, kind, winner.owners)


def owners_for_path(path: str, rules: Iterable[Rule]) -> tuple[str, ...]:
    """单个文件的 owners。**最后匹配的规则获胜**，没有任何匹配时返回空元组。

    直接派生自 `path_provenance()`，不自带第二个匹配循环：两份实现漂移时，
    「owners 与 provenance 说的不是同一条规则」这种缺陷在任何单量断言下都看不出来。

    不在这里兜底：是否允许「无人负责」是调用方的策略，不是匹配算法的一部分。
    """
    return path_provenance(path, rules).owners


def responsibility_set(paths: Iterable[str], rules: Iterable[Rule]) -> frozenset[str]:
    """全部改动文件的 owners 并集。

    **签名里没有 author。** 这不是疏忽——责任集与谁提交 PR 无关是本模块要保证的性质，
    把 author 收进来就等于给「作者维度重新参与路由」留了入口。
    """
    rules = tuple(rules)
    return frozenset(owner for path in paths for owner in owners_for_path(path, rules))


def _login(name: str) -> str:
    """统一成可比较的 login：去掉前导 `@`，转小写。

    **两侧形态本来就不同**：CODEOWNERS 记的是 `@hn666`，而
    `pull_request.user.login` 是裸 `hn666`。直接比较会让作者过滤**永远不命中**——
    责任集里只有作者时反而会把作者本人提交给 API，请求被静默拒绝，看起来像"没配置好"。
    GitHub 登录名大小写不敏感，所以一并 casefold。
    """
    return name.lstrip("@").lower()


def actionable_reviewers(responsibility: Iterable[str], author: str) -> tuple[str, ...]:
    """责任集 → GitHub 实际能 request 的人。

    只做一件事：去掉作者，因为 GitHub 不接受把 PR 作者请求成 reviewer。
    **不因此把责任转移给别人**——责任集里只有作者时，正确结果是空集合，不是「换一个人」。
    """
    target = _login(author)
    return tuple(sorted(r for r in responsibility if _login(r) != target))


def resolve(codeowners_text: str, paths: Iterable[str], author: str) -> dict:
    """一次算出三个量，供 workflow 与迁移 validator 消费。全部输出，便于看出差别。

    三者都从**同一份** provenance 派生，不各走一遍匹配：分别计算时，
    「responsibility 说共同域、provenance 说 explicit 单人」这种自相矛盾会一直绿着。
    """
    rules = parse_codeowners(codeowners_text)
    provenance = [path_provenance(path, rules) for path in paths]
    responsibility = frozenset(
        owner for entry in provenance for owner in entry.owners
    )
    unowned = [entry.path for entry in provenance if not entry.owners]
    return {
        "responsibility": sorted(responsibility),
        "actionable": list(actionable_reviewers(responsibility, author)),
        "unowned_paths": unowned,
        "provenance": [entry._asdict() for entry in provenance],
    }


# ---------------------------------------------------------------------------
# 迁移合同层（`#101` issuecomment-5380503889 / `#100` Round 2 第 2 项）
#
# 上面是**事实层**：CODEOWNERS 文本 → per-path resolution，不含任何政策判断。
# 下面是**合同层**：在同一份 per-path resolution 上判「历史算法 A → 前向算法 C 的迁移
# 是否已完成」。两层之间只有 `path_provenance()` 一条通道——合同层**不得**自己解析
# CODEOWNERS，否则两份匹配实现会各自漂移，而漂移的那一次正好就是判错的那一次。
# ---------------------------------------------------------------------------

#: 历史算法 A 的治理资产，`#101` 已冻结为 `{AGENTS.md, .github/**}`。
#:
#: **不得扩大。** A 是历史账本的分母，加进一条就追溯改变了已登记条目的分类基础
#: （`#101`：「已登记条目不因后续治理规则变化而重分类」）。`CLAUDE.md` 曾被提出加入，
#: `#101` issuecomment-5380936372 明确裁定「补显式规则但不进 `A_assets`」。
#:
#: `AGENTS.md` 写成**精确文件名**而不是后缀匹配：`A_assets` 指的是仓库根那一份治理
#: 合同，不是任何目录下碰巧同名的文件。
A_ASSET_FILES = ("AGENTS.md",)
A_ASSET_PREFIXES = (".github/",)

#: **已显式退役**的历史 exact-file 资产（`#101` issuecomment-5394974153）。
#:
#: 为什么需要这个集合：`A_assets` 是历史账本的分母，永久冻结、不重算。但资产本身
#: 可以有生命周期——委托交付边界收紧后，agent 指令文档要退出版本库。若不登记退役，
#: 「资产被删掉」与「资产完成迁移」在包含式判据下**不可分辨**：两者都表现为
#: 「没找到违规」。实测过这个洞：把 `AGENTS.md` 从工作树与 index 同时移除后，
#: `violations` 为空、`migration_complete` 变 True——迁移因为被守护的对象消失而
#: 宣告成功。
#:
#: **退役只对 exact file 成立。** 前缀型资产（`.github/**`）不参与：前缀展开出零条
#: 路径不是「缺席」，而是 tracked universe 出了问题。把前缀写进这里一律判失败。
#:
#: **只放 `AGENTS.md` 一项。** `CLAUDE.md` 同时退出版本库，但它**从来不是** A_asset
#: （`#101` issuecomment-5380936372 已裁定它不进 `A_assets`），因此不走退役生命周期：
#:
#:     AGENTS.md    historical A_asset  →  retirement lifecycle（本集合）
#:     CLAUDE.md    never an A_asset    →  delivery-boundary deletion only
#:
#: 把 `CLAUDE.md` 一并写进来会让 `invalid_retirements` 永远非空，`migration_complete`
#: 因此**永远无法为真**——「两份一起删所以两份一起登记」这个直觉造出的是一个不可完成
#: 的迁移，不是一次更彻底的登记。
RETIRED_A_EXACT_FILES: frozenset[str] = frozenset({"AGENTS.md"})

#: CODEOWNERS 里声明「本文件的 ownership 已用显式规则表达、算法 C 可以启用」的开关。
#:
#: 匹配规则是**整行逐字相等**（仅去首尾空白），不是子串搜索：
#:
#:   - 子串搜索会让 `* @a @b  # ownership-semantics: explicit-v1` 这种行尾附注变成开关，
#:     而那是评审时最容易漏看的位置；
#:   - 近似写法（`explicit-v2`、少一个空格）一律**不识别**。识别失败的后果是不启用 C、
#:     退回 A/legacy，是安全方向；识别过宽的后果是 C 在未验收的 CODEOWNERS 上生效。
OWNERSHIP_SEMANTICS_MARKER = "# ownership-semantics: explicit-v1"

#: 算法 C 的三种前向分类（`#101` 裁决第二节）。
C_UNCLASSIFIED = "unclassified"
C_SINGLE_OWNER = "explicit_single_owner"
C_SHARED = "explicit_shared"


class MigrationReport(NamedTuple):
    """一次迁移实算的结果。

    **本报告回答的问题不是「有没有找到违规」，而是「每个历史成员最终是怎么被解释的」。**
    前者在成员消失时静默为真，后者不会——这正是 `#101` issuecomment-5394974153
    要求把结果模型扩开的理由。

    每个历史 exact-file 资产必然落进下面**恰好一个**桶：

        在场 ∧ 未退役 ∧ explicit+多 owner   ->  shared
        在场 ∧ 未退役 ∧ 其余                ->  violations
        在场 ∧ 已退役                       ->  retired_but_tracked   （永远失败）
        缺席 ∧ 已退役                       ->  retired
        缺席 ∧ 未退役                       ->  unexplained           （就是那个洞）

    `violations` 装 `PathOwnership` 而不是路径字符串：一条资产落选的**原因**
    （`fallback` / `explicit` 单人 / 根本没规则匹配）三种都不同，只报路径的话，
    读报告的人必须回头再解析一次 CODEOWNERS 才知道该改哪里。其余几个桶只有路径，
    因为它们的原因由桶名本身给全了。
    """

    marker_present: bool
    checked: tuple[PathOwnership, ...]
    shared: tuple[str, ...]
    violations: tuple[PathOwnership, ...]
    retired: tuple[str, ...]
    unexplained: tuple[str, ...]
    retired_but_tracked: tuple[str, ...]
    invalid_retirements: tuple[str, ...]
    migration_complete: bool
    marker_contract_ok: bool


def has_semantics_marker(codeowners_text: str) -> bool:
    """marker 是否存在。**从原始文本读，不过规则解析器。**

    `parse_codeowners()` 第一步就是 `raw.split("#", 1)[0]`，注释在进入规则之前已经
    被剥掉。实测在 CODEOWNERS 末尾追加 marker 行后，解析出的规则数不变、marker
    在规则层完全不可见——所以这个判定只能在文本层做。
    """
    return any(
        line.strip() == OWNERSHIP_SEMANTICS_MARKER
        for line in codeowners_text.splitlines()
    )


def is_a_asset(path: str) -> bool:
    """该路径是否属于冻结的 `A_assets`。输入是仓库相对的 POSIX 路径。"""
    return path in A_ASSET_FILES or path.startswith(A_ASSET_PREFIXES)


def a_asset_paths(tracked: Iterable[str]) -> tuple[str, ...]:
    """从 tracked universe 里筛出 `A_assets`，排序后返回。

    **必须传真实的 tracked universe，不能传手挑的代表路径。** `#101` 的实现约束 (a)：
    归属以「最后匹配的规则获胜」，因此日后任何一条更靠后的单 owner 规则
    （例如 `/.github/scripts/ @hn666`）都能在**不动** `/.github/` 那一行的前提下
    静默打破包含关系。只探几个代表路径的 validator 看不见这种破坏。
    """
    return tuple(sorted(path for path in tracked if is_a_asset(path)))


def c_classification(entry: PathOwnership) -> str:
    """单条 per-path resolution → 算法 C 的前向分类。

    **判据是 `match_kind`，不是 `len(owners)`。** 实测当前 CODEOWNERS 里 `AGENTS.md`
    的 owners 恰好也是两个人（因为默认行 `*` 就写了两个），只看 owners 数量的判据会
    判它已迁移、放行 marker，而 C 随后把这条 A 明确认定的共同域资产判成未分类——
    迁移合同要挡的正是这种 authority 冲突。

    `unmatched`（没有任何规则匹配）与 `fallback`（只被 catch-all 命中）在 C 下同为
    未分类。两者的区别不丢：调用方拿到的是 `PathOwnership`，`match_kind` 还在里面。
    """
    if entry.match_kind != MATCH_EXPLICIT:
        return C_UNCLASSIFIED
    return C_SHARED if len(entry.owners) > 1 else C_SINGLE_OWNER


def check_migration(
    codeowners_text: str,
    tracked: Iterable[str],
    retired: Iterable[str] | None = None,
) -> MigrationReport:
    """判迁移是否完成，并给出 marker 是否被允许存在。

    合同（`#101`）：`marker 允许存在  <=>  A_assets ⊆ C_shared_paths(base)`。
    **是包含，不是相等**——下界保证旧 authority 不被 C 降级，上方留白允许 C 表达 A
    没有能力描述的共同 ownership，因此只检查 `A_assets` 一侧，不要求两集合相等。

    `retired` 走参数而不是直接读模块常量，是为了让合成用例能喂进任意退役集合。
    默认值写 `None` 而不是 `RETIRED_A_EXACT_FILES`：Python 的默认参数在 **def 时**求值
    一次，直接写常量会把当时那个 frozenset 对象钉死，模块常量之后再变也不会被读到。
    反证跑批实测过这一条——把默认值换成 `()` 时全套仍然全绿，因为常量当前恰好也是空的，
    两种写法今天不可判别，而 3R-b 填充常量之后它就是一个静默失效。晚绑定让这个接线
    今天就可判别。

    显式传 `retired=()` 与不传是**两件事**：前者是「明确没有退役」，后者是「用仓库当前
    的退役登记」。

    **完成条件是正面谓词，不是「没找到违规」**：每个历史 exact-file 资产都必须被
    解释（在场→合规 / 缺席→已登记退役），前缀侧展开出的路径全部合规，且展开结果
    非空。任何一条不满足都不算完成：

        violations             在场但不合规
        unexplained            缺席且无退役登记        <- 「删掉就算迁完」的洞
        retired_but_tracked    已登记退役却仍在版本库  <- 退役声明不是永久豁免票
        invalid_retirements    退役登记指向非 exact-file 历史资产
        checked 为空           tracked universe 传错了（例如在错误工作目录下枚举）
    """
    rules = parse_codeowners(codeowners_text)
    tracked = frozenset(tracked)
    retired = frozenset(RETIRED_A_EXACT_FILES if retired is None else retired)

    # 退役只对 exact file 成立。前缀写进来一律失败：`.github/**` 展开出零条路径不是
    # 「资产缺席」，而是 tracked universe 出了问题，用退役去解释它会掩盖真实故障。
    invalid_retirements = tuple(sorted(retired - frozenset(A_ASSET_FILES)))

    present = a_asset_paths(tracked)
    checked = tuple(path_provenance(path, rules) for path in present)

    retired_but_tracked = tuple(sorted(path for path in present if path in retired))
    live = tuple(entry for entry in checked if entry.path not in retired)
    shared = tuple(e.path for e in live if c_classification(e) == C_SHARED)
    violations = tuple(e for e in live if c_classification(e) != C_SHARED)

    absent = tuple(sorted(path for path in A_ASSET_FILES if path not in tracked))
    retired_paths = tuple(path for path in absent if path in retired)
    unexplained = tuple(path for path in absent if path not in retired)

    migration_complete = (
        bool(checked)
        and not violations
        and not unexplained
        and not retired_but_tracked
        and not invalid_retirements
    )
    marker_present = has_semantics_marker(codeowners_text)
    return MigrationReport(
        marker_present=marker_present,
        checked=checked,
        shared=shared,
        violations=violations,
        retired=retired_paths,
        unexplained=unexplained,
        retired_but_tracked=retired_but_tracked,
        invalid_retirements=invalid_retirements,
        migration_complete=migration_complete,
        # marker 存在 ⟹ 迁移已完成。marker 不存在时**恒为真**——这是 `#101` 实现约束
        # (d) 指定的形状（「迁移前惰性，迁移后承重」），不是判据被绕过。因此它**不能**
        # 单独用来回答「迁移完成了吗」：那个问题只有 `migration_complete` 能回答。
        marker_contract_ok=migration_complete or not marker_present,
    )


def main(argv: list[str]) -> int:
    """`ownership.py <codeowners> <changed-files-json> <author>` → stdout JSON。

    改动文件列表从**文件**读入而不是命令行：路径里可能有空格，也可能有几百条。
    """
    codeowners_path, changed_path, author = argv[1], argv[2], argv[3]
    paths = json.loads(Path(changed_path).read_text(encoding="utf-8"))
    result = resolve(Path(codeowners_path).read_text(encoding="utf-8"), paths, author)
    if result["unowned_paths"]:
        # 没有默认行时才可能发生。显式失败，不静默扩大责任面。
        print(f"以下路径没有任何 CODEOWNERS 规则匹配：{result['unowned_paths']}", file=sys.stderr)
        return 2
    json.dump(result, sys.stdout)
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main(sys.argv))
