# ARCH-REVIEW: PLAN-maintenance-hooks-indexes, phase INF1 (code-review)

BASE_SHA: `633265a`

## Scope

Files changed since `633265a` (tracked diff plus untracked files) that fall inside the paths INF1 owns:

- `.githooks/pre-commit` (new, mode `-rwxr-xr-x`)
- `Makefile`
- `.claude/settings.json`
- `.claude/hooks/pretooluse-commit-gate.mjs` (deleted)
- `CLAUDE.md`
- `.claude/agents/README.md`
- `tests/unit/foundation/test_git_hook.py` (new)

These changed files belong to phase P03c and were not reviewed here: `src/contact_search/adapters/mongo/indexes.py`, `tests/integration/test_store_offline.py`, `tests/integration/test_store_indexes.py`. `specs/SPEC-03-store-and-indexes.md` and `plans/PLAN-maintenance-hooks-indexes.md` were also out of scope.

## Step 1: import contracts

`uv run lint-imports --no-cache` reported "Contracts: 10 kept, 0 broken" (ARCH-01 through ARCH-08 all KEPT). INF1 adds no Python code under `src/`.

## Step 2: checks

**`.githooks/pre-commit` (INF1-AC-1..3)**
- The first line is `#!/bin/sh`. The script uses no `[[`, `local`, `pipefail`, `function` or `$'...'`.
- The gate pattern `^(src/|tests/|pyproject\.toml$|uv\.lock$)` is applied with `grep -Eq` to `git diff --cached --name-only`. These are the same four patterns as in the deleted `.mjs` gate.
- If `uv` is not on `PATH`, the hook prints a message and exits 1, so it never passes silently.
- It exports `HCS_MODEL_PROVIDER=fake`.
- It runs five `run_step` calls with the same commands, in the same order, as the old gate. It stops at the first failure and prints the step name and `tail -n 60` of that step's output.
- The temporary log comes from `mktemp` and is removed by `trap ... EXIT`.
- `run_step` passes only literal single-quoted strings to `sh -c`, so the hook takes no outside input there.

**`Makefile` (INF1-AC-4)**
- The new `hooks` target is tab-indented and its two commands (`chmod +x`, `git config core.hooksPath .githooks`) are safe to run more than once.
- `sync: hooks` was added, and `hooks` is in `.PHONY`.
- The `e2e` recipe is unchanged, and no `.ONESHELL` / `.SHELLFLAGS` was added.
- No CI workflow or Dockerfile runs `make sync`, so the new dependency on a git checkout breaks nothing.

**`.claude/settings.json` (INF1-AC-5)**
- The file is valid JSON (`python3 -m json.tool` passes).
- Only the `hooks.PreToolUse` block was removed. `env`, `permissions` and `hooks.Stop` are unchanged.
- The `.mjs` gate is gone, and `stop-engineering-insights.mjs` is still there.

**Docs (INF1-AC-6)**
- `CLAUDE.md` and `.claude/agents/README.md` mention `make hooks` and the `--no-verify` ban.
- `grep -i pretooluse` finds nothing in `CLAUDE.md` or `.claude/`.
- `README.md:16` and `docs/design/BLUEPRINT.md:110` still say "commit gate". Both statements are still accurate, and both files are outside INF1's owned paths (plan Open question 4), so they are not findings.

**TEST-01 / INF1-AC-7 (`tests/unit/foundation/test_git_hook.py`)**
- The test imports only stdlib and pytest, with no `openai` or `langchain_openai` and no sockets.
- Every `git`, `sh <HOOK>` and `make -n` subprocess gets its env from `_clean_env()`. That function removes every `GIT_*` key, sets `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`, and drops the inherited `HCS_MODEL_PROVIDER`. So when the suite runs from inside the real hook, with `GIT_INDEX_FILE` exported, it cannot write to the real repo's index.
- A stub `uv` placed first on `PATH` stops the hook from calling itself recursively.
- No other hermetic test runs `git` (checked with grep across `tests/unit`), so running the suite under git's hook environment affects no other test.
- `pytest --collect-only` finds 15 `test_inf1_ac*` tests. They cover INF1-AC-1 through AC-5, with behavioural checks for the gated paths, the step order and the stop at the first failure.

**SEC-SECRET / SEC-INJ / SEC-LEAK:** none of these apply. The hook passes no user input to a shell, and no secrets or API surface changed.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| - | - | - | - | No violations introduced by INF1. | - | - |

Note (not a finding): `git config --get core.hooksPath` is not set in this clone yet. So no commit gate is active here until someone runs `make hooks`. The plan expects this: Open question 5 and the Definition of done leave that step to the main session after review.

## Verdict
PASS: no violations. Checked: code-review mode, INF1 owned files (`.githooks/pre-commit`, `Makefile`, `.claude/settings.json`, the deleted `.claude/hooks/pretooluse-commit-gate.mjs`, `CLAUDE.md`, `.claude/agents/README.md`, `tests/unit/foundation/test_git_hook.py`). Rule IDs covered: ARCH-01..08 (lint-imports), TEST-01, SEC-SECRET, SEC-INJ, SEC-LEAK, and INF1-AC-1..7 consistency.
