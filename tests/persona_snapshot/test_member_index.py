"""`canonical_member_index_v1`：把 snapshot 目录压成一段**确定的字节**（`#10`）。

## 为什么需要它

`#10` 已裁定 `persona_snapshot_preview` 的形状是「一组 persona YAML 的目录」，复用
已进基线的 `persona_yaml_bytes_v1`（`#41` / `#53`）。但 `persona_snapshot_artifact_sha256`
是**单数**——目录本身没有字节，必须先冻结一个「成员清单 → 字节」的算法。

## 这组测试钉的不是「重复计算相等」

只断言 `f(x) == f(x)` 的测试对键序、集合序、分隔符的任何改动都恒绿。因此这里
**硬编码期望字节与期望摘要**：合同是那两个字面量，不是实现的输出。

## fail closed 的理由

成员清单是产物身份的唯一来源。放行一个形状可疑的成员，得到的仍然是一个
看起来合法的 64 位摘要——错误不会在这里暴露，会在「两份不同的 snapshot 撞出
同一个 artifact_sha256」时才暴露，那时已经无法区分是内容变化还是算法变化。
"""

from __future__ import annotations

import hashlib

import pytest

from persona_snapshot.member_index import (
    CANONICAL_MEMBER_INDEX_VERSION,
    PERSONA_SNAPSHOT_MANIFEST_FILENAME,
    PersonaSnapshotContractError,
    canonical_member_index_v1,
    persona_snapshot_artifact_sha256,
)

# 冻结夹具：两条合成 persona，成员摘要用可辨认的常量而不是真实文件摘要——
# 这组测试要钉的是**索引算法**，不是 YAML 序列化。
FIXTURE_MEMBERS = (
    {
        "path": "persona_synthetic_island_meteorologist.yaml",
        "sha256": "b" * 64,
    },
    {
        "path": "persona_synthetic_harbor_radio_operator.yaml",
        "sha256": "a" * 64,
    },
)

# 合同本体：手写的字节，不是从实现取回来的。
FROZEN_INDEX_BYTES = (
    b'[{"path":"persona_synthetic_harbor_radio_operator.yaml","sha256":"'
    + b"a" * 64
    + b'"},{"path":"persona_synthetic_island_meteorologist.yaml","sha256":"'
    + b"b" * 64
    + b'"}]'
)

# 上面那段字面量的摘要，同样硬编码。
FROZEN_ARTIFACT_SHA256 = (
    "6efb595d68c7e5ee9d1f18a5890e37d9ff6260ed45a92667a18dadcacec47442"
)


def test_冻结字节与硬编码期望逐字节一致():
    assert canonical_member_index_v1(FIXTURE_MEMBERS) == FROZEN_INDEX_BYTES


def test_硬编码期望字节自身的摘要与冻结值一致():
    """夹具自洽性：若这条红了，说明 FROZEN_ARTIFACT_SHA256 抄错了，与实现无关。"""
    assert hashlib.sha256(FROZEN_INDEX_BYTES).hexdigest() == FROZEN_ARTIFACT_SHA256


def test_产物摘要与硬编码期望一致():
    assert persona_snapshot_artifact_sha256(FIXTURE_MEMBERS) == FROZEN_ARTIFACT_SHA256


def test_成员输入顺序不影响结果():
    assert canonical_member_index_v1(tuple(reversed(FIXTURE_MEMBERS))) == FROZEN_INDEX_BYTES


def test_按码位升序而不是本地化排序():
    """`Z` 的码位小于 `a`。本地化排序会把它们排成 a、Z。"""
    members = (
        {"path": "a.yaml", "sha256": "1" * 64},
        {"path": "Z.yaml", "sha256": "2" * 64},
    )
    assert canonical_member_index_v1(members).index(b'"Z.yaml"') < canonical_member_index_v1(
        members
    ).index(b'"a.yaml"')


def test_非ASCII路径不转义():
    """`ensure_ascii=False`：转义与否会给出两段不同的字节，因而两个不同的 SHA。"""
    members = ({"path": "合成.yaml", "sha256": "c" * 64},)
    assert "合成.yaml".encode("utf-8") in canonical_member_index_v1(members)
    assert b"\\u" not in canonical_member_index_v1(members)


def test_无BOM且无尾随换行():
    out = canonical_member_index_v1(FIXTURE_MEMBERS)
    assert not out.startswith(b"\xef\xbb\xbf")
    assert not out.endswith(b"\n")


def test_空成员清单fail_closed():
    """空目录也能算出一个合法外观的 64 位摘要，那是最危险的一种「成功」。"""
    with pytest.raises(PersonaSnapshotContractError):
        canonical_member_index_v1(())


def test_重复路径fail_closed():
    members = (
        {"path": "x.yaml", "sha256": "1" * 64},
        {"path": "x.yaml", "sha256": "2" * 64},
    )
    with pytest.raises(PersonaSnapshotContractError):
        canonical_member_index_v1(members)


def test_未登记的键fail_closed():
    """新字段必须先在 #10 合同里决定它是否进入产物身份，再决定索引行为。"""
    members = ({"path": "x.yaml", "sha256": "1" * 64, "persona_id": "persona_x"},)
    with pytest.raises(PersonaSnapshotContractError):
        canonical_member_index_v1(members)


def test_缺少键fail_closed():
    with pytest.raises(PersonaSnapshotContractError):
        canonical_member_index_v1(({"path": "x.yaml"},))


@pytest.mark.parametrize(
    "bad",
    ["A" * 64, "1" * 63, "1" * 65, "", "g" * 64],
)
def test_摘要不是64位小写hex时fail_closed(bad):
    with pytest.raises(PersonaSnapshotContractError):
        canonical_member_index_v1(({"path": "x.yaml", "sha256": bad},))


@pytest.mark.parametrize(
    "bad",
    ["", "/abs.yaml", "../escape.yaml", "sub/../x.yaml", "x\\y.yaml"],
)
def test_路径形状非法时fail_closed(bad):
    with pytest.raises(PersonaSnapshotContractError):
        canonical_member_index_v1(({"path": bad, "sha256": "1" * 64},))


def test_manifest自身不得进入成员清单():
    """自指：manifest 里记着产物摘要，产物摘要又包含 manifest 的摘要。"""
    members = (
        {"path": PERSONA_SNAPSHOT_MANIFEST_FILENAME, "sha256": "1" * 64},
        {"path": "x.yaml", "sha256": "2" * 64},
    )
    with pytest.raises(PersonaSnapshotContractError):
        canonical_member_index_v1(members)


def test_算法版本是冻结常量():
    """算法任何变化必须同时提升它；测试钉住取值，改算法不改版本会红。"""
    assert CANONICAL_MEMBER_INDEX_VERSION == "canonical_member_index_v1"
