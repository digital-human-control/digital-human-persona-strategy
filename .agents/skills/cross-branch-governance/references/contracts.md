# Cross-branch contracts

Read only the section selected by the parent `SKILL.md`.

## Runtime promotion

Use this contract only when a small allowlist of already integrated runtime files is promoted byte-for-byte to a destination branch that intentionally does not carry the source branch's full business/test tree.

### Pre-merge eligibility

All of the following must hold before the PR is considered ready for human merge:

1. The PR body declared the promotion allowlist when the PR was opened. Do not infer an allowlist after seeing the final diff.
2. The destination head's changed paths relative to its base are a subset of that allowlist and contain no unrelated governance, documentation, dependency, or cleanup changes.
3. Every promoted path is byte-identical to the same path at one named, immutable source integrated commit. Record blob SHA or equivalent byte-identity evidence.
4. The named source integrated commit has a valid full-suite result under the repository's required Python environment. That result belongs to the source commit only.
5. If source implementation-head evidence and source merge-candidate evidence are both relevant, record them separately. A PR synthetic merge checkout is not exact-head evidence.
6. Run every static, syntax, parse, structure, or deployment check that can actually run on the destination head. Source byte identity does not replace destination-side checks.
7. If the destination branch is claimed to have no complete suite, establish that by measurement: inspect its test entry points/tree and invoke the available pytest entry point. `no tests ran` means no suite; it is not a passing full suite.
8. If the destination branch actually has the complete suite, this special no-suite path does not apply; use the root `AGENTS.md` testing policy and run the required suite there.

### Post-merge completion

Before human merge, declare the live canary's object, expected result, and pass/fail condition. After merge, execute that canary against the merged destination state.

- canary GREEN → production promotion is complete;
- canary FAIL / not run → production promotion is incomplete.

Do not claim deployment completion merely because the PR merged.

### Evidence attribution

```text
source integrated commit
  -> source full-suite property

destination promotion head
  -> blob identity + destination-side checks

post-merge live canary
  -> production activation property
```

Never report the source suite count as if it had run on the destination head.

---

## Governance synchronization

Use this contract only to synchronize governance authority byte-for-byte across long-lived branches. Governance authority currently includes `AGENTS.md` and `.github/CODEOWNERS`; another file belongs here only when the synchronization round explicitly declares it as authority.

### Convergence round

A synchronization round has one immutable source anchor `S`. Every destination PR in the round uses that same commit SHA. Governance assets at the source are frozen for the round; if authority changes before the round finishes, start a new round with a new anchor rather than mixing anchors.

Each PR targets exactly one destination branch.

### Pre-merge eligibility

1. The PR body declares the governance allowlist, one destination branch, and source anchor `S` when the PR is opened.
2. The destination head changes only allowlisted governance paths.
3. Every allowlisted governance asset on the destination head is byte-identical to the same asset at `S`; record blob identity.
4. Validation attached to `S` remains evidence for `S`, not the destination. Do not inherit source test results across branches.
5. If the destination branch is claimed to lack a complete suite, measure that condition rather than assuming it. `no tests ran` is recorded as no suite, never as full-suite PASS. If the destination does contain the complete suite and the root testing policy requires it for the change, run it normally.
6. Run the governance checks that are meaningful on the destination head and record actual command/output evidence. Do not mix unrelated paths into the synchronization PR.

This contract cannot be used to bootstrap a change to its own definition. A PR that changes this contract or changes the repository's governance model is an ordinary governance change under the root `AGENTS.md`.

### Post-merge convergence

For each destination branch, establish all four properties on the merged state:

```text
A  every allowlisted governance blob == source anchor S
B  CODEOWNERS is consumable by GitHub and the production ownership resolver exits 0
   with unowned_paths = []
C  AGENTS.md exists, is non-empty, and its blob == S
D  the merged destination change contains no path outside the declared allowlist
```

All A-D GREEN means that destination has converged for the round. Evidence from one destination does not satisfy another destination.

The round is complete only when the allowlisted governance assets are measured byte-identical across every declared long-lived destination branch.

### Evidence attribution

```text
source anchor S
  -> source governance/test evidence

destination synchronization head
  -> blob identity + destination governance checks

post-merge A-D
  -> destination authority convergence

whole round
  -> cross-branch governance convergence
```
