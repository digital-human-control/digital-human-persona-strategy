"""官方 CLI 入口的 smoke test（`#40` 评审补充）。

## 背景：本 PR 引入了一处行为变化，必须钉住剩下的那条路

`#35` 给三个模块加了 `artifact_io` 导入。实测后果：

    dev-persona:  python evaluation/.../legacy_rules.py --help  →  正常打印 usage
    本分支:        同一命令                                       →  ModuleNotFoundError
                  characterbench_pipeline.py                     →  attempted relative import

**直接文件路径执行确实被改坏了。** 但它从来不是官方入口——仓库自己的
`evaluation/characterbench/preprocessing/README.md:18,38` 与 `run_layer1.py`
的模块 docstring 记录的都是 `python -m ...` 形式，`.github/workflows/` 也不
调用这两个脚本。

因此**不加 `sys.path` 注入或双重 import fallback**——那会把 `#35` 从一次字节
修复扩成 CLI 架构改造。改为：官方入口 `-m` 由本文件钉住，直接路径执行不作承诺。

这条测试的价值在于：`artifact_io` 的导入方式将来若再变（比如有人把绝对导入
改回相对导入），`-m` 这条唯一被承诺的入口会立刻红，而不是等到有人真去跑
预处理时才发现。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

#: 仓库文档记录过的模块入口。新增可执行模块时一并登记。
OFFICIAL_MODULE_ENTRYPOINTS = (
    "evaluation.characterbench.preprocessing.characterbench_pipeline",
    "evaluation.characterbench.preprocessing.legacy_rules",
    "evaluation.characterbench.mapping.run_layer1",
)


#: 各入口的预期退出码。argparse 的 `--help` 退出 0；`run_layer1` 没有 argparse，
#: 参数不足时打印 docstring 并 `SystemExit(2)`。
EXPECTED_EXIT = {
    "evaluation.characterbench.preprocessing.characterbench_pipeline": 0,
    "evaluation.characterbench.preprocessing.legacy_rules": 0,
    "evaluation.characterbench.mapping.run_layer1": 2,
}


@pytest.mark.parametrize("module", OFFICIAL_MODULE_ENTRYPOINTS)
def test_official_module_entrypoint_exits_as_expected(module):
    """`python -m <module>` 必须以**预期退出码**结束。

    **原来只 grep 三个字符串（`ModuleNotFoundError` / `ImportError` /
    `attempted relative import`），不看 returncode。** 那样 `NameError`、
    `RuntimeError`、`FileNotFoundError` 等任何未列举的导入期异常都会让测试
    通过——正是本轮要消灭的「干净 fixture 证明工具安全」式假绿。

    改为断言精确退出码，并单独拒绝 Traceback。
    """
    proc = subprocess.run(
        [sys.executable, "-m", module, "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == EXPECTED_EXIT[module], (
        f"{module} 退出码 {proc.returncode}，期望 {EXPECTED_EXIT[module]}：\n{combined[:600]}"
    )


@pytest.mark.parametrize("module", OFFICIAL_MODULE_ENTRYPOINTS)
def test_official_module_entrypoint_prints_no_traceback(module):
    """任何入口都不得打印 Traceback。

    与退出码分开断言：退出码对但仍打印 Traceback（比如被捕获后继续），
    以及 Traceback 导致的非零退出，是两种不同故障，失败信息应当能区分。
    """
    proc = subprocess.run(
        [sys.executable, "-m", module, "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
    )
    combined = proc.stdout + proc.stderr
    assert "Traceback (most recent call last)" not in combined, (
        f"{module} 打印了 Traceback：\n{combined[:600]}"
    )


def test_run_layer1_without_args_prints_usage():
    """`run_layer1` 退出码 2 必须伴随 usage/docstring，而不是静默失败。"""
    proc = subprocess.run(
        [sys.executable, "-m", "evaluation.characterbench.mapping.run_layer1"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 2, f"期望退出码 2，实得 {proc.returncode}"
    assert "python -m evaluation.characterbench.mapping.run_layer1" in combined, (
        f"退出码 2 但没打印用法说明：\n{combined[:400]}"
    )


def test_shared_writer_is_importable_from_repo_root():
    """共享 writer 必须能从仓库根以绝对路径导入。

    `legacy_rules.py` 用的是绝对导入。这最初是被迫的——它曾被 `spec_from_file_location`
    按文件路径加载，没有包上下文，相对导入会直接 ImportError。`#6B-1` 消除了那条加载
    路径之后，绝对导入成了保留的选择；这条仍然钉住那个绝对导入路径本身有效。
    """
    proc = subprocess.run(
        [sys.executable, "-c",
         "from evaluation.characterbench.artifact_io import "
         "write_characterbench_pipeline_json_v1 as w; print(w.__name__)"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr[:600]
    assert "write_characterbench_pipeline_json_v1" in proc.stdout
