"""A1 artifact identity 的**唯一权威来源**（`#6B-2`）。

## 这个模块存在的理由

`#39` 改变了 A1 输入身份（`e24c9256…` → `08044c9c…`）。`layer1_v4_17/manifest.json`
正确记下了新身份与被替代身份，但测试层还在断言**已退役**的那个，而断言对象是
**当前** canonical 文件——因为那个身份被**手工镜像**成了测试里的两个常量。

把常量从旧值改成新值就结束，等于把测试**再次**变成第二权威，下一次输入升级会
原样重演本次故障。所以这里做的是：**身份只有一个来源，任何人要用就来读。**

## Authority namespace 契约

```
evaluation/characterbench/audits/layer1_v4_<N>/     正式发布命名空间
    ├── 进入该命名空间、被 Git 跟踪、带合法 manifest.json 的目录
    │       = 正式 authority candidate
    └── 版本号最大的 candidate
            = 当前权威
```

`#6B-4` 提交正式的 `layer1_v4_18/` 时，它**自动**接管权威，本模块一行都不用改。
这正是"不会随新版本安静过期"的实现方式。

**实验性产物不得使用该命名空间。** 这半条是**治理规则，不是机器规则**，原因是实测的：

- 「被 Git 跟踪」在本仓库的执行环境里无法机器校验。Windows git 读不了 worktree 的
  `.git` 文件（`fatal: not a git repository: (NULL)`），而项目规则要求 Python 只用
  `.venv/Scripts/python.exe`。**一条会因环境常红的门禁，下场必然是被人加 skip 条件
  绕开**——那正是 `#55` / `#56` 暴露出来的病，不能在修它的 PR 里重新引入。
- 能机器校验的是**目录名与 `artifact_version` 必须一致**（见 `_load_candidate`）。
  于是实验目录要劫持权威，必须**同时伪造官方 `artifact_version`**——从"疏忽"变成
  "伪造"。剩余风险由治理兜底，本模块不假装拦得住蓄意伪造。

## fail-closed：绝不回退到次高版本

最高版本的 candidate 不合法时**直接抛错**。悄悄回退会让"`v4_18` 坏了"表现成
"测试继续绿"——那是同一类安静失效换了个位置。

## 为什么必需字段分两层

实测：`layer1_v4_14` 根本没有 `artifact_type`，`previous_input_sha256` **只有
`layer1_v4_17` 有**。若把这些写成所有候选的必需字段，今天就会全红。所以：

| 层 | 字段 | 适用范围 |
| --- | --- | --- |
| 候选资格 | `artifact_version` `input_file` `input_sha256` | 四份历史 manifest 都满足 |
| 权威附加 | `artifact_type` `previous_input_sha256` | 只对最高版本要求 |

权威附加那层给 `#6B-4` 立了一条前向约束：**新的 `v4_18` 必须带
`previous_input_sha256`**，否则本模块直接红。这是有意为之。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[2]
AUDITS_DIR = PROJECT_ROOT / "evaluation" / "characterbench" / "audits"

#: 正式发布命名空间的目录名形状。**按数字解析，不做字符串排序**——
#: `sorted()` 会把 `layer1_v4_9` 排在 `layer1_v4_10` 后面。
RELEASE_DIR_RE = re.compile(r"^layer1_v4_(\d+)$")

#: 候选资格：四份历史 manifest 都满足的最小集合。
CANDIDATE_REQUIRED_FIELDS = ("artifact_version", "input_file", "input_sha256")

#: 权威附加：只对最高版本要求。
AUTHORITY_REQUIRED_FIELDS = ("artifact_type", "previous_input_sha256")
AUTHORITY_ARTIFACT_TYPE = "mapping_pipeline_release_manifest"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class AuthorityContractError(Exception):
    """authority 契约被破坏。**永远抛出，永不静默降级。**"""


@dataclass(frozen=True)
class ReleaseManifest:
    """一份正式发布 manifest。"""

    version: int
    directory: Path
    path: Path
    data: Mapping[str, Any]

    @property
    def artifact_version(self) -> str:
        return self.data["artifact_version"]

    @property
    def input_sha256(self) -> str:
        return self.data["input_sha256"]

    @property
    def input_file(self) -> str:
        """canonical 产物的**仓库相对路径**，同样来自权威而不是硬编码。

        路径也是身份的一部分：把它写死在测试里，就又多了一个会过期的镜像。
        """
        return self.data["input_file"]

    def resolved_input_path(self, project_root: Path = PROJECT_ROOT) -> Path:
        return project_root / self.input_file


def _load_candidate(directory: Path, version: int) -> ReleaseManifest:
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise AuthorityContractError(
            f"{directory.name} 位于正式发布命名空间但没有 manifest.json；"
            "实验性产物不得使用该命名空间")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AuthorityContractError(f"{directory.name}/manifest.json 无法解析：{exc}") from exc
    if not isinstance(raw, dict):
        raise AuthorityContractError(f"{directory.name}/manifest.json 顶层必须是对象")

    missing = [f for f in CANDIDATE_REQUIRED_FIELDS if f not in raw]
    if missing:
        raise AuthorityContractError(
            f"{directory.name}/manifest.json 缺少候选资格必需字段：{missing}")

    expected_artifact_version = f"layer1_v4.{version}"
    if raw["artifact_version"] != expected_artifact_version:
        raise AuthorityContractError(
            f"{directory.name} 的 artifact_version 是 {raw['artifact_version']!r}，"
            f"按目录名应为 {expected_artifact_version!r}；"
            "目录名与 artifact_version 必须一致——这是能机器校验的那半条命名空间契约")

    if not _SHA256_RE.match(str(raw["input_sha256"])):
        raise AuthorityContractError(
            f"{directory.name} 的 input_sha256 不是 64 位小写十六进制")

    return ReleaseManifest(version=version, directory=directory,
                           path=manifest_path, data=raw)


def discover_release_candidates(audits_dir: Path = AUDITS_DIR) -> list[ReleaseManifest]:
    """发现全部正式候选，**按版本号升序**。任何异常一律抛错，不跳过、不回退。

    非 `layer1_v4_<N>` 形状的目录**不是**候选，直接忽略——`audits/experimental_*/`
    这类名字按契约允许存在，只是不参与 authority selection。
    """
    if not audits_dir.is_dir():
        raise AuthorityContractError(f"发布命名空间目录不存在：{audits_dir}")

    by_version: dict[int, list[Path]] = {}
    for entry in sorted(audits_dir.iterdir()):
        if not entry.is_dir():
            continue
        m = RELEASE_DIR_RE.match(entry.name)
        if m is None:
            continue
        by_version.setdefault(int(m.group(1)), []).append(entry)

    if not by_version:
        raise AuthorityContractError(
            f"{audits_dir} 下没有任何 layer1_v4_<N> 候选；A1 身份将无权威来源")

    # 先查重复，再查规范名：两条都要能被触发。`layer1_v4_17` 与 `layer1_v4_017`
    # 会解析成同一个版本号，这时"重复"比"名字不规范"更能说明问题。
    duplicates = {v: [d.name for d in ds] for v, ds in by_version.items() if len(ds) > 1}
    if duplicates:
        raise AuthorityContractError(f"同一版本号出现多个候选目录：{duplicates}")

    candidates = []
    for version in sorted(by_version):
        directory = by_version[version][0]
        if directory.name != f"layer1_v4_{version}":
            raise AuthorityContractError(
                f"{directory.name} 不是规范目录名（应为 layer1_v4_{version}）；"
                "前导零之类的变体会让版本号解析与目录名脱钩")
        candidates.append(_load_candidate(directory, version))
    return candidates


def authority(audits_dir: Path = AUDITS_DIR) -> ReleaseManifest:
    """当前权威 = 版本号最大的候选。**不合法就抛错，绝不回退到次高版本。**"""
    latest = discover_release_candidates(audits_dir)[-1]

    missing = [f for f in AUTHORITY_REQUIRED_FIELDS if f not in latest.data]
    if missing:
        raise AuthorityContractError(
            f"最高版本 {latest.directory.name} 缺少权威必需字段：{missing}；"
            "**不回退到次高版本**——回退会让新版本的缺陷表现成测试继续绿")
    if latest.data["artifact_type"] != AUTHORITY_ARTIFACT_TYPE:
        raise AuthorityContractError(
            f"最高版本 {latest.directory.name} 的 artifact_type 是 "
            f"{latest.data['artifact_type']!r}，应为 {AUTHORITY_ARTIFACT_TYPE!r}")
    if not _SHA256_RE.match(str(latest.data["previous_input_sha256"])):
        raise AuthorityContractError(
            f"最高版本 {latest.directory.name} 的 previous_input_sha256 "
            "不是 64 位小写十六进制")
    return latest


def predecessor(audits_dir: Path = AUDITS_DIR) -> ReleaseManifest:
    """当前权威的**直接前驱**。

    只取直接前驱、不校验整条历史链：`previous_input_sha256` 实测只有
    `layer1_v4_17` 有，早期 manifest 的 schema 与语义都不同，把整条链拉进来
    等于把 `#6B-2` 的范围扩到历史 schema 迁移。
    """
    candidates = discover_release_candidates(audits_dir)
    if len(candidates) < 2:
        raise AuthorityContractError(
            f"只有 {len(candidates)} 个候选，没有前驱可供链式校验")
    return candidates[-2]


def retired_input_sha256(audits_dir: Path = AUDITS_DIR) -> str:
    """已退役的 A1 输入身份——**同样来自权威，不写字面量**。

    门禁自己要知道"什么算退役"，如果这个值是门禁里的一个常量，门禁本身就成了
    第二权威，而它正是为了消灭第二权威而存在的。
    """
    return authority(audits_dir).data["previous_input_sha256"]
