"""仓库内合成 golden 与敏感字面量的 provenance registry（`#37` §11.1 / §14 第 53 条）。

## 威胁与门禁的边界

要挡的是：有人为了省事，把一条**真实 CharacterBench 记录**粘进测试夹具并提交，而 CI
完全不知道。`#37` §11.1 明写「仓库内只提交完全合成的 miniature golden」。

这道门禁**不**声称能数学证明「世界上没有任何 CharacterBench 字符串碰巧等于某个已登记
值」——那种断言做不到，写出来只是假强度。它建立的是**可审计的 provenance**：

    仓库 golden 与敏感字面量只能来自这份冻结注册表；
    新增任何一个都必须先登记，登记就是一次显式的人工确认。

CI 里没有 `data/`，所以也不能靠与真实数据做 diff。注册表是唯一可在无私有数据环境下
执行的判据。

## 三类被登记的对象

    SENSITIVE_KWARG_VALUES   传给敏感关键字参数的字符串字面量
    CANDIDATE_ID_LITERALS    任何位置出现的 candidate ID 形状串
    GOLDEN_DIGESTS           任何位置出现的 64 位小写十六进制串

## 真实数据位置标记

`data/characterbench/calibration/` 这个字面量在测试里是**合法**的——它是公开 manifest
冻结的 `private_payload_location` 取值，是一句目录声明，不是数据来源。所以不能整体禁
`data/characterbench`（`test_writer_boundary.py` 已经因为这种粗判在正确实现上转过红）。

真正该禁的是**真实数据所在的三个目录**与那个文件名：处理后的 250 条记录只可能从
`all_processed_records.json` 读到。

本模块是测试支持代码，不是测试；扫描时排除它自己，否则注册表会给自己背书。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

CALIBRATION_TEST_DIR = Path(__file__).parent

#: 扫描时排除自身——注册表不能给自己背书。
SELF = Path(__file__).name

#: 敏感关键字参数名。传给它们的字符串字面量必须已登记。
SENSITIVE_KWARGS = (
    "candidate_id", "mapping_candidate_id", "persona_id", "character_name",
    "record_uid", "source_record_uid", "raw_fact_text", "source_fact_text",
)

#: 真实数据位置。`data/characterbench/calibration/` **不在**其中，理由见模块 docstring。
REAL_DATA_MARKERS = (
    "data/characterbench/processed",
    "data/characterbench/raw",
    "data/characterbench/private",
    "all_processed_records",
)

CANDIDATE_ID_SHAPE = re.compile(r"cand:persona_[\w\u4e00-\u9fff]*_[0-9a-f]{6}:[0-9a-f]{16}")
SHA256_HEX = re.compile(r"\A[0-9a-f]{64}\Z")


SENSITIVE_KWARG_VALUES = {
    "candidate_id": frozenset({
        "",
        "cand:01",
        "cand:02",
        "cand:03",
        "cand:a",
        "cand:a1",
        "cand:a2",
        "cand:a3",
        "cand:a:1",
        "cand:a:2",
        "cand:b",
        "cand:b1",
        "cand:b2",
        "cand:b:1",
        "cand:dup",
        "cand:p1",
        "cand:p2",
        "cand:s1",
        "cand:s2",
        "cand:x:1",
        "cand:x:2",
    }),
    # PR4 RED-2 起首次出现：`decisions[]` entry wire 的用例需要一个**刻意不像**
    # 真实 candidate id 的字符串，用来证明 wire 层不解析 id 结构（格式校验属
    # binding 档）。构造来源为手写常量，与任何 CharacterBench 产物无关。
    "mapping_candidate_id": frozenset({
        "not-a-real-candidate-shape",
    }),
    "persona_id": frozenset({
        # PR4 RED-4C：candidate binding 的负向用例需要一个**故意不匹配** candidate ID
        # 内嵌段的 persona。手写常量，与任何真实产物无关。`#68` B2-C 接线后它不再能
        # 直接构造，改由 mismatched_binding_record() 在合法记录上篡改产生——字面量本身
        # 仍在测试源码里，登记因此保留。
        "persona_auth_00aa02",
        "persona_1",
        "persona_2",
        "persona_3",
        # `persona_alpha` 已注销（`#68` B2-C）：它原先只出现在
        # test_record_persona_id_and_character_name_are_not_swapped 的 kwargs 里，
        # 而那条记录的 ID 内嵌 persona 与顶层 persona_id 从来就不一致——只是接线之前
        # 没有门禁看得见。该用例已改用 make_candidate_identity() 同源产出两个字段。
        # 注意 `cand:persona_alpha_0f1e2d:…` 是**另一个**合成身份，仍在用、仍登记在下方。
        "persona_shared",
        "persona_unique",
    }),
    "character_name": frozenset({
        # PR4 RED-4C：duplicate 解析用例需要两条 ID 相同、内容不同的记录，
        # 用最短的两个合成名区分。手写常量。
        "甲",
        "乙",
        "同名角色",
        "测试角色",
    }),
    "record_uid": frozenset({
        "uid_a",
        "uid_b",
        "uid_multi_a",
        "uid_multi_b",
        "uid_only",
        "uid_order_x",
        "uid_order_y",
    }),
    "source_record_uid": frozenset({
        "uid_a",
        "uid_b",
        "uid_foreign",
    }),
    "raw_fact_text": frozenset({
        "他的妈妈是李红",
        "外部原文",
        "妈妈是李红",
        "妈妈是李红（清洗前残留）",
        "爸爸是王强",
        "顺序探针乙",
        "顺序探针甲",
    }),
    "source_fact_text": frozenset({
        "他的妈妈是李红",
        "外部原文",
        "妈妈是李红",
        "爸爸是王强",
        "顺序探针乙",
        "顺序探针甲",
    }),
}

CANDIDATE_ID_LITERALS = frozenset({
    # PR4 RED-4C：candidate authority index 的合成候选。persona 段用 `auth` 与其他档
    # 区分；09 那条刻意不进任何批次，用于 unknown-candidate fail-closed 用例。
    "cand:persona_auth_00aa01:0000000000000001",
    "cand:persona_auth_00aa02:0000000000000002",
    "cand:persona_auth_00aa03:0000000000000003",
    "cand:persona_auth_00aa09:0000000000000009",
    # PR4 RED-4B-2：CalibrationRecord wire 逆变换的合成记录。手写常量，
    # 与任何 CharacterBench 产物无关；persona 段用 `wire` 以便与其他档区分。
    "cand:persona_wire_0000aa:0123456789abcdef",
    "cand:persona_LEAK_CHARACTER_deadbe:0123456789abcdef",
    "cand:persona__aabbcc:0123456789abcdef",
    "cand:persona_a_aabbcc:0123456789abcdef",
    "cand:persona_alpha_0f1e2d:0000000000000001",
    "cand:persona_beta_9a8b7c:00000000000000a0",
    "cand:persona_gamma_c1a2b3:00000000000000ff",
    "cand:persona_test_000001:0000000000000001",
    "cand:persona_测试角色_aabbcc:0123456789abcdef",
})

GOLDEN_DIGESTS = frozenset({
    "1111111111111111111111111111111111111111111111111111111111111111",
    "2018695e985b2fe01ef001a01908e6c0dda28d929e2d5a989be20603f9a267c9",
    "2466e6ab08ec473019875f70619bc6aeb74cfb2b9c71ef3804dbaf051928c235",
    "26afc66c2933907c8a67efa6f6aeb70d80ca9de421f7e2162cd539fcc3e1aadf",
    "2b1fc9b1d9329a1306e7034fd8ba3495e4790d16ff5d5c04a818de3e707b0ccc",
    "35b2804ace9921ec1ee18195523238c42858eb0e219b2a1eb8ab2be1774a8ae9",
    "3a3911f0da88bbc917dd4d047c55ab65e36fe00f31b87f6bff329b0a61486335",
    "5a24556c654e4743ae7b1de0effc692d78abf0cbb01795503350d69a951abbf7",
    "5ab39e6abff5b4c448d28561cb15e932664b53eb360f7bb1eec09d5056d6788d",
    "6c50a46b6f148a252ba6a3c9d46f4277f631f04536b7c2e7983d0ce1ed56e2e5",
    "6ce6978ff73d6cf0ca79ca65e15d796e6cce0a81de8f94c0b46fd1ec6c8a15ed",
    "72bd280539e6b38428fd325b6537e1e36e97b0fd3166443280a520a2591095eb",
    "74f1b3891efa4010cff55485acf589a75894f2c15cdff14439558e2068fe9b89",
    "7b01a64dc27adac9bc6fea74f2dd10faf8fc37ecbbd3b799ba68827a8051c115",
    "7d485dba9ab18b7cb44f491f0673ef350c5b5a03554a828cd7b561d20829548e",
    "8ec8a5ff41d2f0f4670406ec3b8b3c719c52b3402a9bdf50d7a79338b0d1eb76",
    "8f654412f685ae985f2d472e9cf611089590c7cd6ef82b74e16ccafb8da5d4f9",
    "b13f2821c8b0ae96976a0bb2e7a5ef01da1fdb79713a3777b910b65ca1647b3a",
    "b2435c44b0cbb783ba18ec6fb0113e50ccbbea20e2870fc3dbda8ad9aa334463",
    "b70a9ca3df0e0e007ecc869d640c8ff8cdbe293fef0387d1635c36a85b416c77",
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "e8160f0957a6626478042dd2f2ff906521aed8831858e781ee9f377e695f4221",
    "e97c534e006e0af5004253a11c52e21f9c186608531dc765c9f6e0d2b17f4437",
})

def _sources():
    for path in sorted(CALIBRATION_TEST_DIR.glob("*.py")):
        if path.name == SELF:
            continue
        yield path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def docstring_ids(tree: ast.AST) -> set[int]:
    """所有 docstring 常量节点的 `id()`。

    真实数据位置的判定必须跳过 docstring：解释「为什么禁 `all_processed_records`」
    的那句话本身会命中它自己。实测——本门禁初版就在自己的模块 docstring 上转红。
    这与 `test_writer_boundary.py` 里 `/data/` 常量检查栽的是同一跤：
    **在正确实现上转红的门禁，抓的是散文不是行为。**

    ID 形状与 golden 的扫描**不**享受这条豁免：那两类即使写在 docstring 里也是仓库里
    真实存在的字面量，理应登记。
    """
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                found.add(id(first.value))
    return found


def scan() -> dict[str, set]:
    """枚举仓库内 calibration 测试的三类受登记对象 + 真实数据位置引用。"""
    found = {
        "kwargs": set(),          # (arg, value)
        "candidate_ids": set(),
        "goldens": set(),
        "real_data_refs": set(),  # (module, lineno, marker)
    }
    for path, tree in _sources():
        docstrings = docstring_ids(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.keyword)
                and node.arg in SENSITIVE_KWARGS
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                found["kwargs"].add((node.arg, node.value.value))
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
                found["candidate_ids"].update(CANDIDATE_ID_SHAPE.findall(text))
                if SHA256_HEX.match(text):
                    found["goldens"].add(text)
                if id(node) in docstrings:
                    continue          # 解释禁令的散文不是数据引用，见 docstring_ids()
                for marker in REAL_DATA_MARKERS:
                    if marker in text:
                        found["real_data_refs"].add((path.name, node.lineno, marker))
    return found


def registered_kwargs() -> set:
    return {
        (arg, value)
        for arg, values in SENSITIVE_KWARG_VALUES.items()
        for value in values
    }
