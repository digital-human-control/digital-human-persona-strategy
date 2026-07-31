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


@pytest.mark.parametrize("module", OFFICIAL_MODULE_ENTRYPOINTS)
def test_official_module_entrypoint_imports_cleanly(module):
    """`python -m <module>` 必须能完成导入。

    只验证导入期不炸，不验证业务行为——后者各自有专门的测试，且需要真实数据。
    用 `--help` 让 argparse 立刻退出；`run_layer1` 没有 argparse，参数不足时会
    打印 docstring 并 `SystemExit(2)`，同样说明导入已经成功。
    """
    proc = subprocess.run(
        [sys.executable, "-m", module, "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
    )
    combined = proc.stdout + proc.stderr
    for bad in ("ModuleNotFoundError", "ImportError", "attempted relative import"):
        assert bad not in combined, f"{module} 的 -m 入口导入失败：\n{combined[:600]}"


def test_shared_writer_is_importable_from_repo_root():
    """共享 writer 必须能从仓库根以绝对路径导入。

    `legacy_rules.py` 用的是绝对导入（它被 `characterbench_pipeline.py:35` 通过
    `spec_from_file_location` 按文件路径加载，没有包上下文，相对导入会直接
    ImportError）。这条钉住那个绝对导入路径本身有效。
    """
    proc = subprocess.run(
        [sys.executable, "-c",
         "from evaluation.characterbench.artifact_io import "
         "write_characterbench_pipeline_json_v1 as w; print(w.__name__)"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr[:600]
    assert "write_characterbench_pipeline_json_v1" in proc.stdout
