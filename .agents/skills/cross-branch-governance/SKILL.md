---
name: cross-branch-governance
description: Use only for byte-preserving cross-branch runtime promotion or governance-authority synchronization in this repository; do not use for ordinary code, docs, CI fixes, or normal PRs.
---

# Cross-branch governance

This skill is a narrow router for the repository's two evidence-heavy cross-branch workflows.

1. Decide which workflow the task actually uses:
   - runtime artifacts promoted byte-for-byte to a destination branch → read only **Runtime promotion** in `references/contracts.md`;
   - governance authority (`AGENTS.md`, `CODEOWNERS`, or an explicitly declared successor) synchronized across long-lived branches → read only **Governance synchronization** in `references/contracts.md`.
2. Do not read both sections unless the user's task explicitly spans both workflows.
3. Keep the source authority immutable: name a commit SHA, not a moving branch. Keep the allowlist explicit and prove changed paths and blob identity from repository evidence.
4. Evidence belongs to the commit or checkout where it was actually produced. Never transfer a source test result to a destination head or treat a synthetic merge checkout as exact-head evidence.
5. Complete reversible preparation, checks, branch work, and PR preparation without step-by-step approval. The final merge remains a human action under the root `AGENTS.md`.
6. Use the root `AGENTS.md` for Python, data-boundary, ordinary testing, reporting, and ownership rules. The reference below adds only the special cross-branch contract.

A readiness report should contain only what is needed to decide the operation: source anchor, destination, allowlist, identity evidence, destination checks, any required post-merge check, and the remaining human action.
