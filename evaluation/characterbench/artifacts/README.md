# CharacterBench 发布快照

本目录仅用于确需代码评审或发布留档的版本化快照。普通运行生成的
`layer1_candidates.json`、`layer1_candidates.csv` 和 `personas_preview/`
不提交到 Git，应由 CI 生成并上传为 workflow artifact，或附加到 GitHub
Release/Issue。

正式快照必须包含 manifest，并绑定输入 SHA-256、映射版本和
`persona_schema` 版本。
