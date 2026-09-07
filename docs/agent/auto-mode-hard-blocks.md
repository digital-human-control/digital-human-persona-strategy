# Auto-mode hard blocks

This file is **contextual configuration material**, not default agent context. Read or copy it only when configuring `/auto-mode-setup` or another automatic approval/execution tool for this repository.

The root `AGENTS.md` is the authority. If it changes any boundary below, update this file in the same governance change so the derived block does not drift.

## Trusted repository

This repository and its configured GitHub origin are trusted source-control targets for repository-appropriate project content. Private visibility does not override the repository data boundary.

## Hard blocks

### 1. Repository data boundary

Never commit, push, paste, upload, or otherwise transmit CharacterBench raw/per-record sensitive content: character names, `persona_id`, `mapping_candidate_id`, `source_fact_text`, `raw_fact_text`, `record_uid`, or per-record ID/hash lists. Repository-safe evidence is limited to versions, counts, boolean states, and aggregate summaries.

Do not use `--ignore` or equivalent deselection to hide data-dependent tests from CI. On a clean checkout they should skip with an explicit reason so the absence of validation remains visible.

### 2. Python execution boundary

Use only `.venv/Scripts/python.exe` for repository Python execution. Do not substitute `python`, `python3`, `py`, `uv run`, another environment, or a newly installed interpreter. If sandbox or WSL interoperability blocks the required interpreter, report dynamic validation as unavailable instead of substituting another runtime.

Do not install or change dependencies as an incidental fix.

### 3. Final merge boundary

Automation, CI, and agents may inspect, edit, test, create branches/commits/PRs, repair failures, and report readiness. They must not perform the final PR merge; a team member performs that action manually.

## Ownership model

Automation uses the work-line ownership model from `.github/CODEOWNERS`. PR authorship and the identity of the person who eventually clicks Merge are not ownership or acceptance criteria.

## What is intentionally not a hard block

Do not invent additional approval gates from hypothetical risk. Routine repository reads, searches, reversible edits, targeted tests, and preparation of reviewable branches/PRs are authorized when they are necessary to fulfill the user's task. Ask only at the boundaries defined by the root `AGENTS.md`.
