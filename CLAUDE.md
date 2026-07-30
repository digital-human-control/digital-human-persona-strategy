# CLAUDE.md

**执行约定全部写在 [`AGENTS.md`](AGENTS.md)，请先读那份。** 本文件只是让 Claude Code 能自动加载到同一套约定，不单独维护第二份规则——两份规则各自漂移时，漏掉的那条正好会是出事的那条。

最容易出错的两条，重复在这里以免被忽略：

1. **Python 只用 `.venv/Scripts/python.exe`**，不新建环境、不装包。沙箱拦住 WSL/Windows interop 时不要改用别的解释器，如实报告未取得动态验证。
2. **pytest 每次都带** `--basetemp=.pytest_tmp -p no:cacheprovider`，跑完 `rm -rf .pytest_tmp`。

其余（数据边界、报告纪律、提交与 PR 规则）见 `AGENTS.md`。
