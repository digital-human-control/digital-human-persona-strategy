"""生产边界：仓库根、私有路径策略、公开固定位置、CLI（`#24` PR3 RED-2E-3）。

## §9.2 补正后的两条边界，目的不同因而实现分开

    private   CLI 显式接收，解析后必须**等于** <repo>/data/characterbench/calibration
              拒 `..` / symlink / 子目录            目的：隐私
    public    固定 <repo>/evaluation/characterbench/calibration/manifests
              CLI 不可重定向；仍查 symlink 不得出仓库   目的：位置固定

**两套判据共用一个函数只有两种结局**：要么把公开产物一起拖进 `/data/`（回到补正前的
矛盾），要么把 containment 判据放松到能容纳 `manifests/`（隐私边界当场失效）。所以
本文件既钉「公开 manifests 目录作为私有 root 必须被拒」，也钉 happy path 必须成功——
后者会在有人把公开 root 也送进私有校验时立刻转红。

## 仓库根只有一个 authority，而测试用另一种方法推导它

生产按 `__file__` 的固定层数上溯。测试**不得**用同样方式算期望值——那时层数写错，
两边会一起错。测试改为从自己出发向上找**结构完整**的目录。

判据是三项真实产品结构**按预期类型**同时在场——`requirements.txt` 是文件，
`persona_schema/` 与 `evaluation/` 是目录——而不是某一个标记文件。初版找的是
`AGENTS.md`，那让测试的根 authority 依赖一份 Agent 指令文档；换成 `README.md` /
`LICENSE` 只是把依赖挪个名字，而且这两个名字在任意上级目录里出现的概率不可忽略。
结构判据用的是仓库**本来就有**的组成部分，没有为了「能被认出来」而制造任何新东西。

类型必须一起钉：只用 `exists()` 的话，三个**同名普通文件**就能让判据全为真，实际
命题会从「三项产品结构同时在场」悄悄弱化成「这三个名字出现过」。

## symlink：本机拿不到权限，如实登记并换一条等强度的证明

实测本机 `Path.symlink_to` 抛 `OSError [WinError 1314] 客户端没有所需的特权`。真实
symlink 用例因此带条件跳过（**这是环境限制，不是合同豁免**）。同一条逻辑另用
`Path.resolve` 层的劫持模拟覆盖：让 canonical 目录解析到仓库之外，containment 检查
必须拦下。它证明的正是「路径名字在仓库内、解析后不在」这一类攻击。
"""
from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

import pytest

from evaluation.characterbench.calibration.build_calibration_set import (
    build_calibration_core,
)
from evaluation.characterbench.calibration.io import release
from evaluation.characterbench.calibration.io.release import (
    build_arg_parser,
    canonical_private_root,
    canonical_public_root,
    release_calibration_artifacts_v1,
)

from tests.evaluation.characterbench.calibration.test_build_calibration_set import (
    patch_context,
    synthetic_context,
)
from tests.evaluation.characterbench.calibration.test_public_manifest import (
    PIPELINE_METADATA,
)

#: 测试侧自己的字面量。import 生产常量时两边会一起漂。
PRIVATE_RELATIVE = ("data", "characterbench", "calibration")
PUBLIC_RELATIVE = ("evaluation", "characterbench", "calibration", "manifests")

PRIVATE_NAMES = ["batch1.json", "batch2.json"]
PUBLIC_NAMES = [
    "calibration_annotation_v0.1-preview.0.json",
    "calibration_batch_v0.1.json",
]


def symlinks_available() -> bool:
    """本机能不能建 symlink。

    在系统临时目录里探，**不在测试目录里探**——`skipif` 的条件在**模块导入时**求值，
    初版写成在 `Path(__file__).parent` 下建探针，于是每次收集测试都会在工作树里留下
    一个目录。导入期对工作树的写操作没有任何理由存在。
    """
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        target = root / "target"
        target.mkdir()
        try:
            (root / "link").symlink_to(target, target_is_directory=True)
        except OSError:
            return False
        return True


#: 仓库根的**结构判据**，按**类型**分开声明。
#:
#: 这几项是仓库自身的组成部分，不是为了被认出来而存在的标记——所以它们不会因为
#: 交付边界变化（例如 Agent 指令文档退出版本库）而消失。
#:
#: 分成两个元组而不是一个名字表，是因为 `exists()` 不区分类型：三个**同名普通文件**
#: 也能让 `exists()` 全为真，判据于是退化成「这三个名字出现过」。那比「三项真实产品
#: 结构同时在场」弱，而后者才是本判据作为独立 authority 的全部理由。
REPO_ROOT_FILES = ("requirements.txt",)
REPO_ROOT_DIRS = ("persona_schema", "evaluation")


def _is_repo_root(candidate: Path) -> bool:
    """判据**只**看类型化的结构组合，不看任何标记文件。"""
    return all(
        (candidate / name).is_file() for name in REPO_ROOT_FILES
    ) and all((candidate / name).is_dir() for name in REPO_ROOT_DIRS)


def repo_root_by_structure(start: Path | None = None) -> Path:
    """与生产**不同**的推导方式：向上找结构完整的目录，而不是数目录层数。

    搜索的是 `start` 的**祖先**，不含 `start` 自己——`start` 按生产的调用形态取一个
    **文件**路径（默认 `__file__`），它所在的目录因此是第一个候选。

    找不到就 **fail closed**。绝不退回某个 ancestor：本函数存在的唯一理由是给
    `release._repo_root()` 的层数提供一个独立期望值，退回一个「看起来合理」的上级目录
    会让层数写错这条缺陷带着一个自洽的路径通过检查。
    """
    origin = Path(__file__ if start is None else start).resolve()
    for candidate in origin.parents:
        if _is_repo_root(candidate):
            return candidate
    raise AssertionError(
        f"从 {origin} 向上找不到结构完整的仓库根，"
        f"判据为 文件 {REPO_ROOT_FILES} + 目录 {REPO_ROOT_DIRS}"
    )


@pytest.fixture
def build(make_candidate, monkeypatch):
    patch_context(monkeypatch, synthetic_context(make_candidate))
    return build_calibration_core([])


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    """在 tmp 里造一个仓库形状，并把生产的仓库根 authority 指过来。

    不在真实仓库里建目录、造 symlink——那会把测试变成一次对工作树的写操作。
    """
    root = tmp_path / "repo"
    private = root.joinpath(*PRIVATE_RELATIVE)
    public = root.joinpath(*PUBLIC_RELATIVE)
    root.mkdir()
    monkeypatch.setattr(release, "_repo_root", lambda: root)
    return root, private, public


def hijack_resolve(monkeypatch, victim: Path, destination: Path) -> None:
    """让某个具体路径的 `resolve()` 指到别处——模拟 symlink 劫持。"""
    real = Path.resolve
    victim_key = real(victim)

    def fake(self, *args, **kwargs):
        resolved = real(self, *args, **kwargs)
        return destination if resolved == victim_key else resolved

    monkeypatch.setattr(Path, "resolve", fake)


def names_in(directory: Path) -> list[str]:
    return sorted(entry.name for entry in directory.iterdir())


# ---------------------------------------------------------------- 仓库根与冻结位置

def test_repo_root_points_at_the_repository():
    """层数写错时这条转红。期望值由**另一种**推导方式给出。"""
    assert release._repo_root().resolve() == repo_root_by_structure()


# ------------------------------------------------ 根定位本身：不得依赖任何 Agent 指令文档
#
# 下面这组用**合成目录树**钉 `repo_root_by_structure()` 自己的性质。合成树建在系统临时
# 目录（`tempfile`）而不是 `tmp_path`：`--basetemp=.pytest_tmp` 会把 `tmp_path` 放在**仓库
# 内部**，那样向上搜索迟早会撞到真实仓库根，反例就只能弱化成「≠ 合成根」。落在仓库外时，
# 反例可以直接断言 **抛异常**——它的祖先里没有任何结构完整的目录（实测成立）。


def make_structure_tree(root: Path, files=(), dirs=()) -> Path:
    """按给定的**文件**与**目录**造一棵树，返回树内一个**嵌套文件**作为搜索起点。

    两个参数分开而不是靠后缀猜类型：靠后缀猜的话，这个夹具自己就带着一条未声明的
    类型假设，于是它没法用来构造「名字对但类型错」的反例——而那正是要钉的东西。

    起点取文件而不是目录，与生产调用形态（`__file__`）一致。
    """
    for name in files:
        (root / name).write_text("x", encoding="utf-8")
    for name in dirs:
        (root / name).mkdir()
    nested = root / "pkg" / "sub"
    nested.mkdir(parents=True)
    start = nested / "probe.py"
    start.write_text("", encoding="utf-8")
    return start


def test_the_repo_root_is_found_without_any_agent_instruction_file():
    """**这条是本次改动的承重点。**

    合成树里结构齐全、且**故意没有** `AGENTS.md`。根定位必须照样成功——否则
    Agent 指令文档退出版本库后，CI 的 fresh checkout 会红而本地（文件仍在磁盘）不会。
    """
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        start = make_structure_tree(root, REPO_ROOT_FILES, REPO_ROOT_DIRS)

        assert not (root / "AGENTS.md").exists()
        assert repo_root_by_structure(start) == root


@pytest.mark.parametrize("missing", (*REPO_ROOT_FILES, *REPO_ROOT_DIRS))
def test_any_missing_structural_entry_means_not_a_repo_root(missing):
    """所有项**同时**在场才算根。少任何一项都不认，并且 fail closed。

    参数化直接绑两个判据元组：判据加项时这组用例自动跟着长，不会漏掉新项。
    """
    files = tuple(name for name in REPO_ROOT_FILES if name != missing)
    dirs = tuple(name for name in REPO_ROOT_DIRS if name != missing)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        start = make_structure_tree(root, files, dirs)

        with pytest.raises(AssertionError, match="结构完整"):
            repo_root_by_structure(start)


@pytest.mark.parametrize("name", REPO_ROOT_DIRS)
def test_a_structural_directory_present_as_a_plain_file_is_not_a_repo_root(name):
    """名字对、类型错，也不算根。

    `exists()` 不区分类型，于是三个**同名普通文件**就能让判据全为真——判据会悄悄退化成
    「这三个名字出现过」。那比「三项真实产品结构同时在场」弱，而后者才是本判据作为
    独立 authority 的全部理由。
    """
    files = (*REPO_ROOT_FILES, name)
    dirs = tuple(other for other in REPO_ROOT_DIRS if other != name)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        start = make_structure_tree(root, files, dirs)

        assert (root / name).is_file()
        assert (root / name).exists()          # 旧判据会认这棵树
        with pytest.raises(AssertionError, match="结构完整"):
            repo_root_by_structure(start)


@pytest.mark.parametrize("name", REPO_ROOT_FILES)
def test_a_structural_file_present_as_a_directory_is_not_a_repo_root(name):
    """反方向同理：`requirements.txt` 是个**目录**时也不算根。"""
    files = tuple(other for other in REPO_ROOT_FILES if other != name)
    dirs = (*REPO_ROOT_DIRS, name)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        start = make_structure_tree(root, files, dirs)

        assert (root / name).is_dir()
        assert (root / name).exists()          # 旧判据会认这棵树
        with pytest.raises(AssertionError, match="结构完整"):
            repo_root_by_structure(start)


def test_an_agent_instruction_file_alone_is_not_a_repo_root():
    """只有 `AGENTS.md` 不算根。

    钉的是反向：旧判据认这棵树，新判据必须不认。否则「去 marker 化」可能只是加了几项
    结构、却把旧的标记判断留在 `or` 的另一侧。
    """
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        start = make_structure_tree(root, ("AGENTS.md",))

        assert (root / "AGENTS.md").is_file()
        with pytest.raises(AssertionError, match="结构完整"):
            repo_root_by_structure(start)


def test_finding_nothing_raises_instead_of_returning_an_ancestor():
    """搜不到时必须抛，不得退回任何祖先。

    退回祖先是最危险的失败形态：`test_repo_root_points_at_the_repository` 会拿到一个
    **看起来是路径**的期望值，于是「层数写错」这条缺陷带着自洽的比较结果通过。
    """
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        start = make_structure_tree(root, ())

        with pytest.raises(AssertionError, match="结构完整"):
            repo_root_by_structure(start)


def test_the_structural_criterion_names_no_agent_instruction_artifact():
    """判据本身不得点名任何 Agent 指令文档——包括将来有人「顺手」加回来。"""
    declared = (*REPO_ROOT_FILES, *REPO_ROOT_DIRS)
    assert "AGENTS.md" not in declared
    assert "CLAUDE.md" not in declared
    assert REPO_ROOT_FILES == ("requirements.txt",)
    assert REPO_ROOT_DIRS == ("persona_schema", "evaluation")


def test_every_declared_entry_has_exactly_one_expected_type():
    """同一个名字不得同时落进两个元组。

    落进两个时判据自相矛盾（既要求是文件又要求是目录），恒为假——根定位会在真实仓库上
    永久 fail closed。那种失败很响，但读起来像「结构判据坏了」而不是「声明写重了」。
    """
    assert not set(REPO_ROOT_FILES) & set(REPO_ROOT_DIRS)


def test_canonical_roots_are_the_frozen_relative_paths(fake_repo):
    root, private, public = fake_repo
    assert canonical_private_root() == private
    assert canonical_public_root() == public


def test_the_two_canonical_roots_are_not_the_same_directory(fake_repo):
    assert canonical_private_root() != canonical_public_root()


# ---------------------------------------------------------------- 私有边界

def test_the_exact_private_root_is_accepted(fake_repo, build):
    root, private, public = fake_repo
    assert release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)


def test_a_subdirectory_of_the_private_root_is_rejected(fake_repo, build):
    """§9.2 补正：必须是该目录**本身**。

    写进 `…/calibration/run-123/` 会让公开 manifest 冻结的
    `"private_payload_location": "data/characterbench/calibration/"` 不再准确描述位置。
    """
    root, private, public = fake_repo
    with pytest.raises(ValueError, match="私有输出目录"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private / "run-123")


def test_a_dot_dot_escape_is_rejected(fake_repo, build):
    root, private, public = fake_repo
    escaped = private / ".." / ".." / ".." / "elsewhere"
    with pytest.raises(ValueError, match="私有输出目录"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, escaped)


def test_a_path_outside_the_repository_is_rejected(fake_repo, build, tmp_path):
    with pytest.raises(ValueError, match="私有输出目录"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, tmp_path / "anywhere")


def test_the_public_manifests_dir_is_rejected_as_a_private_root(fake_repo, build):
    """**最能分层的一条。**

    `manifests/` 在仓库内，所以任何「只要在 repo 里就行」的宽判据都会放行它——而那正是
    把 CharacterBench 正文写进受跟踪目录的路径。私有判据必须是**精确等于**，
    不是 containment。
    """
    root, private, public = fake_repo
    with pytest.raises(ValueError, match="私有输出目录"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, public)


# ---------------------------------------------------------------- symlink 劫持

def test_a_hijacked_public_root_is_rejected(fake_repo, build, tmp_path, monkeypatch):
    root, private, public = fake_repo
    outside = tmp_path / "outside_public"
    outside.mkdir()
    hijack_resolve(monkeypatch, victim=public, destination=outside)
    with pytest.raises(ValueError, match="公开"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)


def test_a_hijacked_private_canonical_root_is_rejected(fake_repo, build, tmp_path, monkeypatch):
    """名字在仓库内、解析后在仓库外。

    **只比对「用户参数 resolve 后 == canonical resolve 后」抓不到它**：canonical 自己
    被劫持时，两边一起解析到同一个仓库外位置，相等成立。所以必须另有一条独立事实——
    解析后的 canonical 仍须落在解析后的仓库根之内。
    """
    root, private, public = fake_repo
    outside = tmp_path / "outside_private"
    outside.mkdir()
    hijack_resolve(monkeypatch, victim=private, destination=outside)
    with pytest.raises(ValueError, match="私有"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)


@pytest.mark.skipif(
    not symlinks_available(),
    reason="本机无 symlink 创建权限（实测 OSError [WinError 1314]）；"
           "同一条逻辑由 resolve 层劫持模拟覆盖",
)
def test_a_real_symlinked_private_root_is_rejected(fake_repo, build, tmp_path):
    root, private, public = fake_repo
    outside = tmp_path / "real_outside"
    outside.mkdir()
    private.parent.mkdir(parents=True, exist_ok=True)
    private.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="私有"):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)


# ---------------------------------------------------------------- 策略先于任何文件系统改动

def test_an_invalid_private_root_creates_no_directory(fake_repo, build, monkeypatch):
    root, private, public = fake_repo
    calls = []
    monkeypatch.setattr(
        release, "write_resolved_plan_v1",
        lambda plan: calls.append(plan) or (),
    )
    with pytest.raises(ValueError):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private / "run-1")
    assert not private.exists() and not public.exists()
    assert calls == [], "writer 一次都不该被调用"


def test_an_invalid_public_root_creates_no_directory_either(
    fake_repo, build, tmp_path, monkeypatch
):
    """私有合法、公开被劫持。

    「先 mkdir 私有再校验公开」的实现在这里转红：业务校验尚未通过就已经改了文件系统。
    """
    root, private, public = fake_repo
    outside = tmp_path / "outside_public"
    outside.mkdir()
    hijack_resolve(monkeypatch, victim=public, destination=outside)
    with pytest.raises(ValueError):
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)
    assert not private.exists(), "公开校验失败时私有目录也不该被创建"


# ---------------------------------------------------------------- happy path 与返回值

def test_four_files_land_in_two_directories(fake_repo, build):
    root, private, public = fake_repo
    release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)
    assert names_in(private) == PRIVATE_NAMES
    assert names_in(public) == PUBLIC_NAMES


def test_written_bytes_equal_the_prepared_bytes(fake_repo, build):
    from evaluation.characterbench.calibration.io.prepare_release import (
        prepare_release_artifacts,
    )

    root, private, public = fake_repo
    returned = release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)
    expected = {
        artifact.logical_name: artifact.final_bytes
        for artifact in prepare_release_artifacts(build, PIPELINE_METADATA).artifacts
    }
    for path in returned:
        assert path.read_bytes() == expected[path.name]


def test_the_returned_list_is_the_writer_result_not_the_plan(fake_repo, build, monkeypatch):
    """§11.2 要的是**实际生成**的路径清单。

    `return tuple(w.target for w in plan.writes)` 在 writer 只写了三份时仍会报告四条。
    所以返回值必须原样来自 writer。
    """
    root, private, public = fake_repo
    sentinel = (Path("sentinel-from-writer"),)
    monkeypatch.setattr(release, "write_resolved_plan_v1", lambda plan: sentinel)
    assert release_calibration_artifacts_v1(build, PIPELINE_METADATA, private) is sentinel


def test_the_returned_paths_are_exactly_the_files_that_exist(fake_repo, build):
    root, private, public = fake_repo
    returned = release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)
    assert len(returned) == 4
    assert all(path.is_file() for path in returned)
    assert sorted(path.name for path in returned) == sorted(PRIVATE_NAMES + PUBLIC_NAMES)


def test_no_extra_file_appears_in_either_directory(fake_repo, build):
    root, private, public = fake_repo
    release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)
    assert len(names_in(private)) == 2 and len(names_in(public)) == 2


def test_rerunning_into_a_populated_directory_fails(fake_repo, build):
    """§9.1：再次运行遇残留必须失败，不跳过、不覆盖。

    writer 在诊断边界**之内**（§10.5 的裁定），所以生产入口这一层看到的是
    `SafeReleaseError` 而不是底层的 `FileExistsError`。可操作信号没有丢——它由白名单
    里的「错误类别」字段带出来，操作者据此知道是「已经存在」而不是别的失败。

    底层 `FileExistsError` 本身没有变，由 `test_writer_lifecycle.py` 直接对 writer
    钉住；这里钉的是它穿过生产边界之后的形态。
    """
    root, private, public = fake_repo
    release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)
    before = {path.name: path.read_bytes() for path in private.iterdir()}

    with pytest.raises(release.SafeReleaseError) as excinfo:
        release_calibration_artifacts_v1(build, PIPELINE_METADATA, private)

    assert "FileExistsError" in str(excinfo.value), "可操作信号必须保留"
    assert {path.name: path.read_bytes() for path in private.iterdir()} == before


# ---------------------------------------------------------------- CLI 只暴露私有目录

REQUIRED_RELEASE_INPUT_ARGS = [
    "--input", "synthetic/records_fixture.json",
    "--a1-audit-manifest", "synthetic/layer1_v4_99/manifest.json",
]


def test_cli_requires_the_private_output_dir():
    with pytest.raises(SystemExit):
        build_arg_parser().parse_args(REQUIRED_RELEASE_INPUT_ARGS)


def test_cli_accepts_the_private_output_dir():
    parsed = build_arg_parser().parse_args([
        *REQUIRED_RELEASE_INPUT_ARGS,
        "--private-output-dir", "somewhere",
    ])
    assert parsed.private_output_dir == "somewhere"
    assert parsed.input == "synthetic/records_fixture.json"
    assert parsed.a1_audit_manifest == "synthetic/layer1_v4_99/manifest.json"


def test_cli_rejects_a_public_output_dir():
    """**行为测试，不是查 help 文本。**

    公开位置是仓库 schema 的一部分，不是运行时选择。有人偷偷加一个 override 时这条
    转红——只断言 `"--public-output-dir" not in parser.format_help()` 抓不到一个用
    `dest=` 改了名的选项。
    """
    with pytest.raises(SystemExit):
        build_arg_parser().parse_args([
            *REQUIRED_RELEASE_INPUT_ARGS,
            "--private-output-dir", "a", "--public-output-dir", "b",
        ])


def test_cli_exposes_no_option_naming_a_public_location():
    parser = build_arg_parser()
    options = [
        option
        for action in parser._actions
        for option in action.option_strings
    ]
    assert not [option for option in options if "public" in option]
    assert isinstance(parser, argparse.ArgumentParser)
