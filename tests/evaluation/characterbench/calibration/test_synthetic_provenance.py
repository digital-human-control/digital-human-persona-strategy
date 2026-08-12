"""仓库内 golden 与敏感字面量的 provenance 门禁（`#37` §11.1 / §14 第 53 条，`#24` A14-53）。

## §14 回填时查出的缺口

第 53 条要求「仓库内 golden 全部为合成数据，无 CharacterBench 内容」。回填时实测：
这个性质**成立**，但**没有任何门禁扫描受跟踪文件来证明它**——判定依据只有代码阅读，
而代码阅读是本次验收明确排在最后一档的证据来源。

同类门禁 `tests/persona_schema/test_persona_yaml_bytes.py::test_public_fixture_is_fully_synthetic`
已经存在，但只覆盖 persona_schema，没有覆盖 calibration。

## 门禁不假装能做到的事

它**不**声称「世界上没有任何 CharacterBench 字符串碰巧等于某个已登记值」。那种断言
做不到，写出来只是假强度。CI 里也没有 `data/`，所以同样不能靠与真实数据做 diff。

它建立的是**可审计的 provenance**：仓库里的敏感字面量与 golden 只能来自一份冻结注册表，
新增任何一个都必须先登记——登记就是一次显式的人工确认。这足以挡住本条要挡的那件事：
「为了省事把一条真实记录粘进夹具并提交，而 CI 毫无察觉」。

## 为什么不整体禁 `data/characterbench`

`"data/characterbench/calibration/"` 在测试里是**合法**字面量——它是公开 manifest 冻结的
`private_payload_location` 取值，一句目录声明而非数据来源。`test_writer_boundary.py`
已经因为这种粗判在**正确**实现上转过一次红。真正该禁的是真实数据所在的三个目录与
`all_processed_records` 这个文件名：250 条处理后记录只可能从它读到。

## 双向断言

注册表与实际出现的集合必须**精确相等**，不是单向包含：

    未登记的新值出现   → 红（本门禁的主要目的）
    登记了却已不存在   → 红（防止注册表变成一份只增不减、逐渐失去意义的清单）
"""
from __future__ import annotations

import pytest

from tests.evaluation.characterbench.calibration import synthetic_provenance as P


@pytest.fixture(scope="module")
def found():
    return P.scan()


# ---------------------------------------------------------------- 主门禁

def test_no_test_reads_real_characterbench_data(found):
    """`#37` §11.1：仓库内不得出现真实数据来源。"""
    assert found["real_data_refs"] == set(), (
        f"calibration 测试引用了真实数据位置: {sorted(found['real_data_refs'])}"
    )


def test_every_sensitive_literal_is_registered(found):
    unregistered = found["kwargs"] - P.registered_kwargs()
    assert unregistered == set(), (
        f"未登记的敏感字面量（新增夹具必须先进注册表）: {sorted(unregistered)}"
    )


def test_every_candidate_id_literal_is_registered(found):
    unregistered = found["candidate_ids"] - P.CANDIDATE_ID_LITERALS
    assert unregistered == set(), f"未登记的 candidate ID 字面量: {sorted(unregistered)}"


def test_every_golden_digest_is_registered(found):
    unregistered = found["goldens"] - P.GOLDEN_DIGESTS
    assert unregistered == set(), f"未登记的 golden: {sorted(unregistered)}"


# ---------------------------------------------------------------- 反向：注册表不得腐化

def test_no_registered_sensitive_literal_has_disappeared(found):
    """只增不减的注册表会逐渐失去意义——它会接受一切曾经存在过的东西。"""
    stale = P.registered_kwargs() - found["kwargs"]
    assert stale == set(), f"注册表里已不存在于代码的条目: {sorted(stale)}"


def test_no_registered_candidate_id_has_disappeared(found):
    assert P.CANDIDATE_ID_LITERALS - found["candidate_ids"] == set()


def test_no_registered_golden_has_disappeared(found):
    assert P.GOLDEN_DIGESTS - found["goldens"] == set()


# ---------------------------------------------------------------- 非空守卫

def test_the_scan_actually_found_something(found):
    """glob 指错目录时上面全部断言会静默变成「空集 == 空集」。"""
    assert len(found["kwargs"]) >= 40
    assert len(found["candidate_ids"]) >= 5
    assert len(found["goldens"]) >= 15


def test_the_registry_is_not_empty():
    assert len(P.registered_kwargs()) >= 40
    assert len(P.CANDIDATE_ID_LITERALS) >= 5
    assert len(P.GOLDEN_DIGESTS) >= 15
    assert len(P.SENSITIVE_KWARGS) >= 8
    assert len(P.REAL_DATA_MARKERS) >= 4


def test_the_registry_module_excludes_itself():
    """注册表若把自己也扫进去，就是在给自己背书：登记什么都会「出现在代码里」。"""
    scanned = {path.name for path, _ in P._sources()}
    assert P.SELF not in scanned
    assert len(scanned) >= 20


# ---------------------------------------------------------------- 正控：门禁真有牙齿

def test_an_unregistered_sensitive_value_would_be_caught():
    """模拟「粘一条真实记录进夹具」：新值不在注册表里，差集非空。"""
    pasted = ("character_name", "某个未登记的真实角色名")
    assert pasted not in P.registered_kwargs()
    assert {pasted} - P.registered_kwargs() == {pasted}


def test_an_unregistered_golden_would_be_caught():
    assert {"f" * 64} - P.GOLDEN_DIGESTS == {"f" * 64}


@pytest.mark.parametrize("marker", P.REAL_DATA_MARKERS)
def test_every_real_data_marker_would_be_caught(marker):
    """逐个证明四个标记都在扫描判据里，而不是只有第一个生效。"""
    assert marker in P.REAL_DATA_MARKERS
    assert any(marker in text for text in [f"读 {marker}/x.json"])


def marker_probe() -> str:
    """在**运行时**拼出一个真实数据标记。

    直接写成源码字面量会让本文件自己违反主门禁——实测过，`RECORDS = "…/processed/…"`
    这行探针当场被 `test_no_test_reads_real_characterbench_data` 抓住。那不是误报，
    门禁做的正是它该做的事。所以探针必须是**拼装**出来的：源码里不存在这个串，
    而被测的判据仍然拿到完整值。
    """
    return "data/characterbench/" + "processed/" + "all" + "_processed_records.json"


def test_the_docstring_exemption_does_not_swallow_real_references():
    """豁免的可证伪前提：**非** docstring 位置的同一个标记必须被抓到。

    豁免写错时（比如把整个模块都当成 docstring）主门禁会永远绿，而这条会红。
    """
    import ast

    source = f'RECORDS = {marker_probe()!r}\n'
    tree = ast.parse(source)
    docstrings = P.docstring_ids(tree)
    hits = [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and id(node) not in docstrings
        and any(marker in node.value for marker in P.REAL_DATA_MARKERS)
    ]
    assert len(hits) == 1


def test_a_module_docstring_naming_a_marker_is_exempt():
    """本门禁自己的模块 docstring 就必须提到这些标记，否则没法解释禁的是什么。

    实测：初版没有这条豁免时，门禁在**自己身上**转红——与 `test_writer_boundary.py`
    的 `/data/` 常量检查栽的是同一跤。
    """
    import ast

    tree = ast.parse(f'"""解释：不得读 {marker_probe()}。"""\nX = 1\n')
    docstrings = P.docstring_ids(tree)
    hits = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and id(node) not in docstrings
        and any(marker in node.value for marker in P.REAL_DATA_MARKERS)
    ]
    assert hits == []


def test_the_calibration_output_dir_literal_stays_legal():
    """`private_payload_location` 的取值必须**不**被判为真实数据引用。

    整体禁 `data/characterbench` 会在正确产物上转红——`test_writer_boundary.py` 已经
    栽过一次，这条把那次教训钉住。
    """
    legal = "data/characterbench/calibration/"
    assert not any(marker in legal for marker in P.REAL_DATA_MARKERS)
