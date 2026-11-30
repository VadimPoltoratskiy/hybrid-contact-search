# Verification: PLAN-maintenance-hooks-indexes, phase INF1 (git pre-commit gate replaces the Claude PreToolUse hook) (iteration 1)

**Date:** 2026-11-30   **Plan:** plans/PLAN-maintenance-hooks-indexes.md   **Phase(s):** INF1   **BASE_SHA:** 633265a

## Summary

| Status | Count |
|---|---|
| Implemented | 5 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes | 0 |

Phase-wide: ruff check pass (`src tests`: "All checks passed!"; format --check: "208 files already formatted"), mypy pass ("no issues found in 85 source files"), lint-imports pass ("Contracts: 10 kept, 0 broken"). Hermetic suite `uv run pytest -q -m "not integration and not eval"`: 1250 passed, 249 deselected (the single warning is the intentional `test_s00_ac9_tcp_blocked_for_unmarked_tests` socket-block warning).

## Per-task status

### INF1-T1: `.githooks/pre-commit` (POSIX sh)
- **Status:** Implemented
- **Files:** `.githooks/pre-commit`: exists, `-rwxr-xr-x`, 1307 bytes
- **Criteria:**
  - INF1-AC-1 exists, executable, `#!/bin/sh`, `sh -n` / `bash -n` clean: PASS. Evidence: `sh -n … && bash -n … && test -x … && head -1 … | grep -qx '#!/bin/sh'` -> `T1_OK`; grep for `[[`, `local `, `pipefail`, `function `, `$'` -> no match (exit 1). Header names `make hooks` and `--no-verify`.
  - INF1-AC-2 gates on exactly four patterns: PASS. Evidence: `git diff --cached --name-only | grep -Eq '^(src/|tests/|pyproject\.toml$|uv\.lock$)'`, `exit 0` otherwise; `command -v uv` failure prints `[pre-commit] uv not found on PATH` and exits 1.
  - INF1-AC-3 five commands in order, `HCS_MODEL_PROVIDER=fake`, stop at first failure with step + tail: PASS. Evidence: five `run_step '...'` lines in the planned order; `HCS_MODEL_PROVIDER=fake` + `export`; `run_step` prints `[pre-commit] $1 FAILED - commit blocked`, `tail -n 60 "$LOG"`, `exit 1`; `mktemp` log with `trap 'rm -f "$LOG"' EXIT`; trailing `exit 0`.
- **Tests:** `-k inf1_ac1` collected 1, `-k inf1_ac2` collected 9, `-k inf1_ac3` collected 3; task test command `sh -n .githooks/pre-commit && bash -n .githooks/pre-commit && test -x .githooks/pre-commit`: pass.

### INF1-T2: `make hooks` target
- **Status:** Implemented
- **Files:** `Makefile`: exists, modified (`hooks` added to `.PHONY`; `hooks:` target with `chmod +x .githooks/pre-commit` and `git config core.hooksPath .githooks`; `sync: hooks`). `e2e` recipe untouched (diff hunk covers only lines 2-13).
- **Criteria:**
  - INF1-AC-4: PASS. Evidence: `make -n hooks` -> `chmod +x .githooks/pre-commit` / `git config core.hooksPath .githooks`; `make -n sync` -> the same two lines, then `uv sync --locked`.
- **Tests:** `-k inf1_ac4` collected 1; `make -n hooks && make -n sync && uv run pytest -q tests/unit/foundation/test_project.py -k "s00_ac15"`: pass (5 passed, 4 deselected). Full `test_project.py`: 9 passed.

### INF1-T3: Remove the Claude PreToolUse gate
- **Status:** Implemented
- **Files:** `.claude/settings.json`: exists, modified (only the `hooks.PreToolUse` block removed); `.claude/hooks/pretooluse-commit-gate.mjs`: NOT FOUND (deleted, as required); `.claude/hooks/stop-engineering-insights.mjs`: exists.
- **Criteria:**
  - INF1-AC-5: PASS. Evidence: `python3 -m json.tool` ok; `hooks` keys = `dict_keys(['Stop'])`; `git diff --name-status` shows `D .claude/hooks/pretooluse-commit-gate.mjs`.
- **Tests:** `-k inf1_ac5` collected 1; task test command `python3 -m json.tool .claude/settings.json > /dev/null && test ! -e .claude/hooks/pretooluse-commit-gate.mjs && test -e .claude/hooks/stop-engineering-insights.mjs`: pass (`T3_OK`).

### INF1-T4: Documentation and agent text
- **Status:** Implemented
- **Files:** `CLAUDE.md`: modified; `.claude/agents/README.md`: modified. No other agent/command/skill file changed (grep for `commit.gate|commit gate|no-verify` under `.claude/agents .claude/commands .claude/skills` hits only `.claude/agents/README.md:75`).
- **Criteria:**
  - INF1-AC-6: PASS. Evidence: `grep -rnI -iE "pretooluse" CLAUDE.md .claude` -> nothing; `make hooks` found at `CLAUDE.md:37` (commands block), `CLAUDE.md:54` (gate paragraph), `CLAUDE.md:106` (git policy), `.claude/agents/README.md:75`; `no-verify` found at `CLAUDE.md:106` ("Never bypass it: no `--no-verify` / `-n`, no `-c core.hooksPath=...` override."). Hermetic pytest comment now reads "(the git pre-commit hook runs this)".
- **Tests:** grep-only criterion (plan: "grep checks (DoD)"); task test command `! grep -rnI -iE "pretooluse" CLAUDE.md .claude && grep -q "make hooks" CLAUDE.md && grep -q "make hooks" .claude/agents/README.md`: pass (`T4_OK`).

### INF1-T5: Hermetic test `tests/unit/foundation/test_git_hook.py`
- **Status:** Implemented
- **Files:** `tests/unit/foundation/test_git_hook.py`: exists (untracked, new)
- **Criteria:**
  - INF1-AC-1..5 covered: PASS. Tests: `test_inf1_ac1_hook_exists_executable_posix_sh`; `test_inf1_ac2_gate_ere_appears_once`, `test_inf1_ac2_ungated_paths_skip_checks[4]`, `test_inf1_ac2_gated_paths_run_checks[4]` (plan's single `test_inf1_ac2_gates_on_exact_paths` split into static + parametrized behavioural tests; same coverage, matches `test_inf1_ac2_*`); `test_inf1_ac3_steps_are_exactly_the_five_in_order`, `test_inf1_ac3_runs_five_steps_in_order`, `test_inf1_ac3_stops_at_first_failure`; `test_inf1_ac4_make_hooks_target`; `test_inf1_ac5_claude_gate_removed`.
  - INF1-AC-7 safe inside the real hook run: PASS. Evidence: `_clean_env` drops every `GIT_*` key, sets `GIT_CONFIG_GLOBAL=os.devnull`, `GIT_CONFIG_NOSYSTEM=1`, prepends stub `bin` to `PATH`; stub `uv` logs `\037`-joined argv. Simulated hook context (`GIT_DIR`, `GIT_INDEX_FILE`, `GIT_WORK_TREE` exported to the real repo): 15 passed, `.git/index` md5 `7ce59231…` identical before and after, staged list unchanged.
  - Tests are unmarked (hermetic) and pass inside `-m "not integration and not eval"` (1250 passed).
- **Tests:** collected 15 for `-k inf1`; `uv run pytest -q tests/unit/foundation/test_git_hook.py -k inf1`: pass (15 passed in 2.38s). `ruff check` + `ruff format --check` on the file: pass.

## Definition of done (INF1)
- [x] `sh -n` / `bash -n` / `test -x` / shebang: pass
- [x] `uv run pytest -q tests/unit/foundation/test_git_hook.py -k inf1`: 15 passed
- [x] `uv run pytest -q tests/unit/foundation/test_project.py`: 9 passed
- [x] ruff check + format --check on the test file: pass
- [x] hermetic suite: 1250 passed
- [x] `make -n hooks` prints `git config core.hooksPath .githooks`
- [x] settings.json parses; `.mjs` gone
- [x] `grep -rnI -i "pretooluse" CLAUDE.md .claude`: nothing
- [ ] After review (main session, Open question 5): `make hooks`. Currently `git config --get core.hooksPath` is unset (exit 1); this is a post-review main-session step, not an implementer task, so it does not count as a gap. Until it runs, no commit gate is active in this clone.
- [x] No file changed outside the INF1 owned paths

## Orphaned changes

`git diff --name-only 633265a` + untracked files:
- INF1 owned: `.githooks/pre-commit`, `Makefile`, `.claude/settings.json`, `.claude/hooks/pretooluse-commit-gate.mjs` (deleted), `CLAUDE.md`, `.claude/agents/README.md`, `tests/unit/foundation/test_git_hook.py`.
- P03c owned (concurrent phase, not scope creep): `src/contact_search/adapters/mongo/indexes.py`, `tests/integration/test_store_offline.py`, `tests/integration/test_store_indexes.py`.
- Plan file (in the wave union): `plans/PLAN-maintenance-hooks-indexes.md`.
- `specs/SPEC-03-store-and-indexes.md` (18+/3-): outside the union, but it is the spec amendment that predates implementation. The plan header records it as already in the working tree ("ground truth for P03c"); its mtime 21:03:08 precedes the plan (21:08:01) and every implementer file (21:08:38 onward). Not an implementer change; not counted as orphaned.
- No change to `pyproject.toml`, `uv.lock` or frozen eval data.

Orphaned changes: none.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Notes (non-blocking): the main session still has to run `make hooks` once (Open question 5) and restart the Claude session so the removed PreToolUse hook is no longer loaded (INF1-T3 gotcha).
