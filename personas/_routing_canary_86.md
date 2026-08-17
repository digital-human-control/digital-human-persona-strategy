# `#86` post-merge live canary —— 临时探针，**不要合并**

本文件只为触发一次真实的 `pull_request_target` 路由,验证 `#94`
（merge commit `341832b53794229dc25c41575131bec0f06459b2`）把新控制面部署到
默认分支之后,生产环境的实际行为是否与设计一致。

选 `personas/` 是因为它在 `dev-persona` 的 CODEOWNERS 里由 `@hn666` 单独拥有
（`/personas/` 覆盖默认行 `*`），因此本 PR 的 responsibility 应当只有作者自己,
actionable 应当为空——这正是 `#86` 要修的误路由的反面。

证据收齐后本 PR 直接关闭,本文件不进入任何分支。
