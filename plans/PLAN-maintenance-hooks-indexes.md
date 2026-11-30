# PLAN-maintenance-hooks-indexes: Stale search-index entries in `hcs indexes apply` + git pre-commit gate
Spec: specs/SPEC-03-store-and-indexes.md (new S03-AC-28; decision S03-Q12; Contracts "Dimension
guard" paragraph on stale entries; edge cases "`hcs indexes apply` right after the database was
dropped and recreated ..." and "`hcs ingest` while `contact_chunks_vec` is listed only as
`DOES_NOT_EXIST` or `DELETING`"; Verification row S03-AC-28). The SPEC-03 amendment is in the
working tree (uncommitted, `git diff --stat specs/` shows it); it is ground truth for P03c.
INF1 has no spec: it is an infrastructure fix requested by the user ("lets fix the hook"), with
its acceptance items defined here as INF1-AC-1..INF1-AC-7.
Phases: P03c, INF1
Execution mode: multi
Depends-on phases: P03c on P03 and P04h (both landed; P04h last touched `indexes.py` in commit
633265a: place secondary indexes, S03-AC-26/27). INF1 on P00 (landed: `Makefile`, the gate
commands, `.claude/settings.json`). P03c and INF1 do not depend on each other.

## Goal
1. P03c: a managed search index that the listing still shows with status `DOES_NOT_EXIST` or
   `DELETING` (a stale entry, e.g. right after `dropDatabase`) is treated as absent: `apply`
   waits (bounded, 120 s) until it leaves the listing, then creates it and reports `created`;
   neither the apply dimension check (S03-AC-6) nor the ingest guard (S03-AC-11/12) ever
   compares a stale entry's `numDimensions`. Every other status keeps today's behaviour.
2. INF1: the commit gate moves from a Claude `PreToolUse` hook (which Workflow subagents bypass:
   commit a9a70c8 landed with a failing hermetic test) into a tracked git `pre-commit` hook,
   enabled per clone with `make hooks`, so it runs for every committer. One source of truth.

## Phase P03c: Stale search-index entries (maintenance wave, parallel with INF1)
Owned paths:
- `src/contact_search/adapters/mongo/indexes.py`
- `tests/integration/test_store_offline.py` (pure-logic tests with the existing
  `ScriptedCollection` / `FakeClock` stubs; marked `integration` by file convention, no Docker,
  no socket; see Open question 1)
- `tests/integration/test_store_indexes.py`

Concurrent phases in this wave: INF1 owns `.githooks/pre-commit`, `Makefile`,
`.claude/settings.json`, `.claude/hooks/pretooluse-commit-gate.mjs` (delete), `CLAUDE.md`,
`.claude/agents/*.md`, `.claude/commands/*.md`, `.claude/skills/**/SKILL.md`,
`tests/unit/foundation/test_git_hook.py`. No overlap.

Verified facts (read 2026-11-30):
- `_list_index(coll, name)` (indexes.py:326) returns the listed doc for any status;
  `read_vector_dims` (:340) returns its `numDimensions` regardless of status.
- `apply_indexes` (:513) lists both indexes first, then raises `DimensionMismatch` when the
  listed vec doc's dims differ (:536-540): a stale vec entry with old dims would refuse today.
- `_apply_one` (:476): `existing is None` -> create, on code 68 re-read; otherwise
  `definitions_match` -> `"unchanged"` (the bug: a stale entry with an equal definition is
  "unchanged" and nothing is created), else update (search) or drop + `_wait_gone` + create
  (vectorSearch).
- `_wait_gone` (:462) polls `_list_index` until `None`, raising
  `IndexNotReady(name, status, "still listed after drop")` at the deadline.
- `wait_ready` (:565) uses `_list_index` directly; a non-READY status keeps it polling and a
  vanished index reports `MISSING`. It needs no change.
- The ingest guard is `MongoIngestStore.vector_index_dimensions` (ingest_store.py:162-164) ->
  `read_vector_dims`. A `None` already yields exit 2 with the `hcs indexes apply --wait` hint
  (`tests/unit/ingestion/test_pipeline_run.py::test_s02_ac29_dimension_guard_refuses`, dims
  `None` case). `bootstrap/eval.py:74` and `wait_searchable` (:656) also read it; `None` is
  already handled there ("missing" / fall back to configured dims).
- `bootstrap/indexes.py:184` maps `IndexNotReady` raised by `apply_indexes` to a non-zero exit
  naming index and status, so the "still listed after 120 s" clause needs no bootstrap change.

### P03c-T1: Treat `DOES_NOT_EXIST` / `DELETING` listings as absent in apply and in the dims reads
- Action: in `src/contact_search/adapters/mongo/indexes.py` (adapter layer, ARCH-04; stdlib +
  pymongo + siblings only, no `config` import, ARCH-06):
  1. Add `_STALE_STATUSES: Final = frozenset({"DOES_NOT_EXIST", "DELETING"})` and
     `_is_stale(doc: Mapping[str, Any]) -> bool` (`str(doc.get("status") or "") in
     _STALE_STATUSES`). Only these two statuses; `PENDING`, `BUILDING`, `READY`, `STALE`,
     `FAILED` and a missing/unknown status are NOT stale (S03-Q12).
  2. Give `_wait_gone` a keyword `reason: str` used as the `IndexNotReady` server message. The
     existing drop-recreate call passes `"still listed after drop"` (message unchanged); the new
     stale path passes e.g. `"stale entry still listed"`. The raised status is the last listed
     status (`DOES_NOT_EXIST` or `DELETING`), so the CLI line names index and last status.
  3. `read_vector_dims`: return `None` when the listed doc is `None` **or stale** (S03-AC-28
     guard clause; the ingest guard then refuses with exit 2 + hint via the existing S02-AC-29
     path, never with a dimension mismatch). Still read-only: one `$listSearchIndexes`.
  4. `apply_indexes`: the D14 check runs only when `vec is not None and not _is_stale(vec)`.
     It still runs before any search-index write (S03-AC-6 order unchanged).
  5. `_apply_one`: when `existing` is stale, `await _wait_gone(coll, name, timeout_s=timeout_s,
     poll_s=poll_s, sleep=sleep, clock=clock, reason=...)` and set `existing = None`, then take
     the create path. Create-race path: on code 68 re-read; a live entry (non-stale) goes to the
     existing `definitions_match` / update / drop-recreate logic exactly as today; a stale
     re-read waits until gone and retries `create_search_index` once more (a second 68 or a
     still-stale entry raises `IndexNotReady(name, <last status>, "create reported an existing
     index")`); a `None` re-read keeps today's `IndexNotReady(name, "MISSING", ...)`. A stale
     entry is never reported `unchanged` and never `update`d or `drop`ped.
  6. `wait_ready`, `wait_searchable`, `probe_search_service`, `ensure_collections` and the
     drop-recreate path for a changed live vec: unchanged.
  7. Update the module docstring bullet on `apply_indexes` (one sentence on stale entries,
     cite S03-AC-28) and the `read_vector_dims` docstring.
- Owned paths: `src/contact_search/adapters/mongo/indexes.py`
- Depends-on: none
- Skills: mongodb-atlas-search, python-architecture, security
- Acceptance: S03-AC-28 (adapter behaviour; tests in T2 and T3). No regression in S03-AC-1..9,
  S03-AC-11/12, S03-AC-26/27: the existing offline and integration store tests stay green.
- Test command: `uv run pytest -q -m integration tests/integration/test_store_offline.py`
- Known gotchas:
  - Status strings come from the server; compare the exact upper-case values; a missing
    `status` is not stale (falls through to today's behaviour).
  - `_wait_gone` must use the injected `sleep` and `clock` (no wall-clock sleeps; the offline
    tests drive a `FakeClock` to 120 s).
  - `list_search_indexes` yields `Mapping[str, Any]`; keep wrapping in `dict()` for strict mypy
    (INSIGHTS store section).
  - Do not widen the change to `wait_ready`: S03-Q12 says its semantics stay; a stale entry is
    simply "not READY" there and a vanished one is `MISSING`.
  - The check-before-any-write order of S03-AC-6 must survive: the stale wait happens inside
    `_apply_one`, after the dims check.

### P03c-T2: Offline tests with a scripted listing (`DOES_NOT_EXIST` then nothing)
- Action: add `test_s03_ac28_*` tests to `tests/integration/test_store_offline.py`, reusing
  `ScriptedCollection`, `ScriptedDb`, `FakeClock`, `_listed`, `_server_*_definition`. Each
  passes `sleep=clock.sleep, clock=clock` to `apply_indexes`.
  - `test_s03_ac28_does_not_exist_then_gone_creates_both`: both collections list
    `[stale(DOES_NOT_EXIST, equal definition)]` for the initial read and one poll, then `[]`.
    Result is `[("contacts", "contacts_search", "created"), ("contact_chunks",
    "contact_chunks_vec", "created")]`; each collection's calls are list..., then exactly one
    `("create", name)` after the listing went empty; no `update`, no `drop`; `clock.sleeps`
    non-empty and total < 120.
  - `test_s03_ac28_deleting_then_gone_creates`: same with `DELETING`.
  - `test_s03_ac28_stale_vec_other_dims_no_refusal`: stale vec listed with `numDimensions`
    256, `dims=512`: no `DimensionMismatch`, vec `created`.
  - `test_s03_ac28_ingest_guard_reads_stale_as_missing`: `read_vector_dims(db)` is `None` for a
    stale vec with 256 dims; `MongoIngestStore(db, embed_dims=512).vector_index_dimensions()`
    is `None` (so `hcs ingest` takes the S02-AC-29 "missing index" exit-2 path; that mapping is
    already covered by `test_s02_ac29_dimension_guard_refuses`).
  - `test_s03_ac28_still_listed_after_limit_raises`: the listing stays stale; `apply_indexes`
    raises `IndexNotReady` with `.index == "contacts_search"` and `.status ==
    "DOES_NOT_EXIST"`; `clock.now >= 120`; no create call on either collection.
  - `test_s03_ac28_create_race_after_stale_rereads`: listings stale -> `[]` -> live READY
    matching entry; `create_search_index` raises `OperationFailure(code=68)`; result
    `unchanged`, no exception. A second variant where the re-read is stale then `[]` and the
    retry succeeds reports `created`.
  - `test_s03_ac28_other_statuses_unchanged` parametrized over `PENDING`, `BUILDING`, `READY`,
    `STALE`, `FAILED`: an equal definition reports `unchanged` with no create/update/drop, and a
    vec listed with 256 dims under `dims=512` still raises `DimensionMismatch` before any write.
  - `test_s03_ac28_wait_ready_semantics_kept`: `wait_ready` on a listing `[stale]` -> `[]`
    times out with status `MISSING` (and never treats the stale entry as ready).
- Owned paths: `tests/integration/test_store_offline.py`
- Depends-on: P03c-T1
- Skills: mongodb-atlas-search, python-architecture
- Acceptance: S03-AC-28 (listing-stub clauses of its Verification row: waits then creates;
  no dims refusal from apply or the ingest guard; still listed after the limit -> error naming
  index and last status; create race re-read; other statuses as before).
- Test command: `uv run pytest -q -m integration tests/integration/test_store_offline.py -k s03_ac28`
- Known gotchas:
  - `ScriptedDb` is a plain `dict`: `MongoIngestStore.__init__` indexes `contact_chunks`,
    `ingest_state` and `dead_letter`, so provide `ScriptedCollection` entries for all three or
    it raises `KeyError`.
  - `ScriptedCollection.listings` pops until the last one, which repeats: script the exact
    sequence (initial read, polls, empty) and assert the call list, as
    `test_s03_ac5_vector_change_drops_then_creates_after_gone` does.
  - The file is marked `integration` (TEST-01 layout) but opens no socket: no Atlas fixture.
  - No `asyncio.sleep(<number>)` in tests (DoD grep); use `FakeClock`.

### P03c-T3: Integration reproduction on a scratch database (drop, then immediate apply)
- Action: add `test_s03_ac28_drop_database_then_immediate_apply_creates_both` to
  `tests/integration/test_store_indexes.py`, using the existing `env` fixture (isolated
  `hcs_test_<hex>` DB from `atlas_db_name`, dropped at teardown) and helpers `_apply`,
  `_wait_both`, `_listed`:
  1. `await _apply(env)`; `await _wait_both(env, base)`; record both listed `id`s.
  2. `await env.db.client.drop_database(env.name)`; `await ensure_collections(env.db)`.
  3. Without any wait, `result = await apply_indexes(env.db, base, dims=512,
     db_name=env.name)`; assert both statuses are `"created"` (never `"unchanged"`), and the
     `Recorder` shows a `createSearchIndexes` on `contacts` and on `contact_chunks` after the
     drop.
  4. `await _wait_both(env, base)` reaches READY for both; the new listed ids differ from the
     old ones.
  Optionally record whether the listing right after step 2 showed a stale status (as a test
  log line, not an assertion: the stale window is timing-dependent; the 2026-11-30
  reproduction saw it immediately).
- Owned paths: `tests/integration/test_store_indexes.py`
- Depends-on: P03c-T1
- Skills: mongodb-atlas-search, python-architecture
- Acceptance: S03-AC-28 (integration clause: both lines `created`, wait reaches READY, ids
  differ).
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py -k s03_ac28`
- Known gotchas:
  - Use the fixture's scratch DB only, never `hcs_fake` / `hcs_openai`.
  - mongot lag: `_wait_both` already polls `wait_ready(..., desired=...)`; no fixed sleeps.
  - Before T1 lands this test fails exactly as reproduced (`unchanged`, then `MISSING`); that
    is the expected red state.
  - `AsyncDatabase.client` is the owning `AsyncMongoClient`; `drop_database` is awaited.

## Phase INF1: Git pre-commit gate replaces the Claude PreToolUse hook (maintenance wave, parallel with P03c)
Owned paths:
- `.githooks/pre-commit` (new, tracked, mode 0755)
- `Makefile`
- `.claude/settings.json`
- `.claude/hooks/pretooluse-commit-gate.mjs` (delete)
- `CLAUDE.md`
- `.claude/agents/*.md`, `.claude/commands/*.md`, `.claude/skills/**/SKILL.md` (text mentions
  only)
- `tests/unit/foundation/test_git_hook.py` (new)

Concurrent phases in this wave: P03c owns `src/contact_search/adapters/mongo/indexes.py`,
`tests/integration/test_store_offline.py`, `tests/integration/test_store_indexes.py`. No overlap.

Verified facts (read and grep 2026-11-30):
- `.claude/settings.json` has `hooks.PreToolUse` (matcher `Bash`, `node
  .../pretooluse-commit-gate.mjs`) and `hooks.Stop` (`stop-engineering-insights.mjs`, keep).
- The `.mjs` gate: gated paths `^src/`, `^tests/`, `^pyproject\.toml$`, `^uv\.lock$`; steps in
  order `uv run ruff check src tests`, `uv run ruff format --check src tests`,
  `uv run lint-imports`, `uv run mypy src`, `uv run pytest -q -m "not integration and not
  eval"` with `HCS_MODEL_PROVIDER=fake`; prints the failing step and the last 3000 chars.
- `git config --get core.hooksPath` is unset; `.git/hooks` holds only samples;
  `core.fileMode=true`; git 2.50.1.
- Makefile targets: `sync lint format typecheck test check atlas-up atlas-down atlas-reset
  test-integration e2e`; no `setup`/`install`/`init` target. `sync` (`uv sync --locked`) is the
  clone-setup target (Open question 3).
- Mentions of the gate (`grep -rnI -iE "commit.gate|pretooluse|commit gate|no-verify"`):
  `CLAUDE.md:38` (comment "the commit gate runs this"), `CLAUDE.md:53-54` (paragraph naming
  `.claude/hooks/pretooluse-commit-gate.mjs`), `CLAUDE.md:103` (git policy bullet),
  `.claude/settings.json:27-33`; outside the owned paths `README.md:16` and
  `docs/design/BLUEPRINT.md:110` (Open question 4). No agent, command or skill file mentions
  the PreToolUse gate; `.claude/agents/README.md:75` ("Only the main session commits") is the
  place to add the hook rule.
- `tests/unit/foundation/test_project.py` already runs `make -n e2e` via `subprocess` and
  asserts the e2e recipe shape; adding a `hooks` target must not touch the `e2e` recipe.

### INF1-T1: `.githooks/pre-commit` (POSIX sh)
- Action: create `.githooks/pre-commit`, `#!/bin/sh` first line, `chmod 0755`. Behaviour:
  1. `ROOT=$(git rev-parse --show-toplevel) || exit 1; cd "$ROOT" || exit 1`.
  2. `git diff --cached --name-only` (all staged changes, deletions included); if no line
     matches the ERE `^(src/|tests/|pyproject\.toml$|uv\.lock$)` (`grep -Eq`), `exit 0`
     without running anything.
  3. If `uv` is not on `PATH` (`command -v uv`), print `[pre-commit] uv not found on PATH`
     and exit 1 (never silently pass).
  4. `HCS_MODEL_PROVIDER=fake; export HCS_MODEL_PROVIDER`.
  5. A `run_step` function: runs its single argument with `sh -c "$1"`, output to a `mktemp`
     log (removed by `trap ... EXIT`); on non-zero exit prints `[pre-commit] <step> FAILED -
     commit blocked`, then `tail -n 60` of the log, then exits 1.
  6. Exactly five calls, one per line, in this order, each as `run_step '<cmd>'` with single
     quotes:
     `run_step 'uv run ruff check src tests'`
     `run_step 'uv run ruff format --check src tests'`
     `run_step 'uv run lint-imports'`
     `run_step 'uv run mypy src'`
     `run_step 'uv run pytest -q -m "not integration and not eval"'`
  7. `exit 0` at the end. POSIX only: no `[[`, arrays, `local`, `set -o pipefail`,
     `function` keyword or `$'...'`. A header comment says: enabled by `make hooks`; never
     bypass with `--no-verify`.
- Owned paths: `.githooks/pre-commit`
- Depends-on: none
- Skills: python-architecture (TEST-01: the gate is the hermetic suite)
- Acceptance: INF1-AC-1 (exists, executable, `#!/bin/sh`, `sh -n` and `bash -n` clean),
  INF1-AC-2 (gates on exactly the four path patterns), INF1-AC-3 (exactly the five commands in
  order, `HCS_MODEL_PROVIDER=fake`, stops at the first failure and prints the step and the
  output tail).
- Test command: `sh -n .githooks/pre-commit && bash -n .githooks/pre-commit && test -x .githooks/pre-commit`
- Known gotchas:
  - git runs hooks with `GIT_DIR`, `GIT_INDEX_FILE` and friends exported; the hook itself only
    calls `git rev-parse` / `git diff --cached`, which honour them correctly.
  - GUI git clients may run hooks with a short `PATH`; the explicit "uv not found" failure makes
    that visible instead of skipping the gate.
  - Do not run `git add`, `git update-index --chmod` or commit: the main session stages the file;
    with `core.fileMode=true` git records 100755 from the working-tree bit.

### INF1-T2: `make hooks` target
- Action: in `Makefile` add `hooks` to `.PHONY` and a target:
  ```
  hooks:
  	chmod +x .githooks/pre-commit
  	git config core.hooksPath .githooks
  ```
  Both commands are idempotent. Make `sync` depend on it (`sync: hooks`) so the clone-setup
  step enables the gate (Open question 3). Do not touch the `e2e` recipe or other targets.
- Owned paths: `Makefile`
- Depends-on: INF1-T1
- Skills: none of the four (plain Make; GNU Make 3.81 compatible, recipe lines tab-indented)
- Acceptance: INF1-AC-4: `make -n hooks` prints `git config core.hooksPath .githooks`;
  `make -n sync` runs the hooks recipe before `uv sync --locked`; S00-AC-15 Makefile tests stay
  green.
- Test command: `make -n hooks && make -n sync && uv run pytest -q tests/unit/foundation/test_project.py -k "s00_ac15"`
- Known gotchas:
  - The implementer does not run `make hooks` (it writes `.git/config`, outside the owned
    paths). The main session or the user runs it once after review; see Definition of done.
  - `test_s00_ac15_makefile_e2e_single_shell` forbids `.ONESHELL` / `.SHELLFLAGS`.

### INF1-T3: Remove the Claude PreToolUse gate (single source of truth)
- Action: in `.claude/settings.json` delete the whole `hooks.PreToolUse` array entry; keep
  `hooks.Stop`, `env`, `permissions` byte-for-byte otherwise; the file stays valid JSON with
  2-space indentation. Delete `.claude/hooks/pretooluse-commit-gate.mjs` (`rm`, not
  `git rm`). Keep `.claude/hooks/stop-engineering-insights.mjs`.
- Owned paths: `.claude/settings.json`, `.claude/hooks/pretooluse-commit-gate.mjs`
- Depends-on: INF1-T1
- Skills: none of the four
- Acceptance: INF1-AC-5: `settings.json` parses, has no `PreToolUse` key, still has
  `hooks.Stop`; the `.mjs` file does not exist.
- Test command: `python3 -m json.tool .claude/settings.json > /dev/null && test ! -e .claude/hooks/pretooluse-commit-gate.mjs && test -e .claude/hooks/stop-engineering-insights.mjs`
- Known gotchas:
  - `.claude/settings.local.json` is gitignored and holds no hook entry (grep verified); do not
    edit it.
  - Removing the hook takes effect for new Claude sessions; the running session may still load
    the old config until restart (harmless once the file is gone: the node command would fail;
    the main session should restart after landing INF1).

### INF1-T4: Documentation and agent text
- Action:
  - `CLAUDE.md`:
    - Commands block: change the comment on the hermetic pytest line to `# hermetic suite (the
      git pre-commit hook runs this)` and add `make hooks   # once per clone: enables the git
      pre-commit gate (core.hooksPath=.githooks)`.
    - Replace the paragraph at lines 53-54 with: the commit gate is the git pre-commit hook
      `.githooks/pre-commit`, enabled by `make hooks` (also run by `make sync`); when staged
      changes touch `src/`, `tests/`, `pyproject.toml` or `uv.lock` it runs ruff check, ruff
      format --check, lint-imports, mypy and the hermetic pytest suite with
      `HCS_MODEL_PROVIDER=fake`, for every committer including Workflow subagents.
    - Git policy: replace "Never bypass the commit gate (no `--no-verify`)" with "The commit
      gate is the git pre-commit hook; run `make hooks` once per clone. Never bypass it: no
      `--no-verify` / `-n`, no `-c core.hooksPath=...` override."
  - `.claude/agents/README.md` "Ground rules": extend the commit bullet: every commit passes the
    git pre-commit hook (`.githooks/pre-commit`, `make hooks` once per clone); never
    `--no-verify`.
  - `.claude/agents/*.md`, `.claude/commands/*.md`, `.claude/skills/**/SKILL.md`: grep showed
    no PreToolUse/commit-gate mention; re-run the grep after edits and change only real hits.
    `.claude/skills/README.md` and `engineering-insights/SKILL.md` mention only the Stop hook:
    leave them.
- Owned paths: `CLAUDE.md`, `.claude/agents/README.md` (and any other `.claude/agents/*.md`,
  `.claude/commands/*.md`, `.claude/skills/**/SKILL.md` only if the grep finds a mention)
- Depends-on: INF1-T2, INF1-T3
- Skills: none of the four
- Acceptance: INF1-AC-6: `grep -rnI -iE "pretooluse|pretooluse-commit-gate" CLAUDE.md .claude`
  prints nothing; `grep -n "make hooks" CLAUDE.md .claude/agents/README.md` finds the new text;
  `grep -n "no-verify" CLAUDE.md` still finds the git-policy rule.
- Test command: `! grep -rnI -iE "pretooluse" CLAUDE.md .claude && grep -q "make hooks" CLAUDE.md && grep -q "make hooks" .claude/agents/README.md`
- Known gotchas:
  - Do not edit `README.md` or `docs/` (not owned; Open question 4).
  - Keep CLAUDE.md's other sections untouched; text-only edits.

### INF1-T5: Hermetic test `tests/unit/foundation/test_git_hook.py`
- Action: unmarked (hermetic) tests; stdlib + pytest only; `REPO_ROOT =
  Path(__file__).resolve().parents[3]`; `HOOK = REPO_ROOT / ".githooks" / "pre-commit"`.
  `EXPECTED_STEPS` is the five commands above, `GATE_ERE` the ERE above.
  - `test_inf1_ac1_hook_exists_executable_posix_sh`: file exists, `os.access(HOOK, os.X_OK)`,
    first line `#!/bin/sh`; `subprocess.run(["sh", "-n", str(HOOK)])` returns 0; the text has no
    `[[`, `local `, `pipefail`, `function `.
  - `test_inf1_ac2_gates_on_exact_paths`: static: the ERE literal appears exactly once.
    Behavioural, in a throwaway repo under `tmp_path` (`git init -q`), running
    `sh <HOOK>` with `cwd=tmp_repo` and a stub `uv` first on `PATH` that appends its argv to a
    log: staging only `docs/a.md`, `srcx/a.py`, `sub/pyproject.toml` or `README.md` leaves the
    log absent and exits 0; staging `src/a.py`, `tests/b.py`, `pyproject.toml` or `uv.lock`
    (each alone, parametrized) runs the stub.
  - `test_inf1_ac3_runs_five_steps_in_order`: static: the `run_step '...'` lines extracted by
    regex equal `EXPECTED_STEPS` exactly (count and order). Behavioural: with `src/a.py`
    staged, the stub log holds exactly five invocations whose argv equal the expected
    commands (the pytest one as `run pytest -q -m "not integration and not eval"` split into
    argv, i.e. the marker expression is one argument), and the stub saw
    `HCS_MODEL_PROVIDER=fake`.
  - `test_inf1_ac3_stops_at_first_failure`: the stub exits 1 when its argv contains `mypy`
    and prints a marker line; the hook exits non-zero, its output names `uv run mypy src` and
    contains the marker (tail), and the log has four invocations (pytest never ran).
  - `test_inf1_ac4_make_hooks_target`: `make -n hooks` output contains `git config
    core.hooksPath .githooks`; `make -n sync` output contains it before `uv sync --locked`.
  - `test_inf1_ac5_claude_gate_removed`: `.claude/settings.json` has no `PreToolUse` under
    `hooks`, still has `Stop`; `.claude/hooks/pretooluse-commit-gate.mjs` does not exist.
- Owned paths: `tests/unit/foundation/test_git_hook.py`
- Depends-on: INF1-T1, INF1-T2, INF1-T3
- Skills: python-architecture (TEST-01: hermetic, no sockets, no OpenAI)
- Acceptance: INF1-AC-1..INF1-AC-5 as listed; INF1-AC-7: the test passes inside the hermetic
  suite, including when the suite itself runs from the real pre-commit hook.
- Test command: `uv run pytest -q tests/unit/foundation/test_git_hook.py -k inf1`
- Known gotchas:
  - **Recursion and env leakage:** this test runs inside the hermetic suite, which the real
    hook runs at commit time with `GIT_DIR`, `GIT_INDEX_FILE`, `GIT_WORK_TREE`, ... exported.
    Every `git` / `sh <HOOK>` subprocess must get an env built from `os.environ` with all
    `GIT_*` keys removed, plus `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, and
    `PATH=<stub dir>:<original PATH>`; otherwise `git add` in `tmp_path` would write to the
    real repo's index. The stub `uv` means the inner hook never runs the real suite (no
    recursion).
  - The tmp repo needs no commit or user identity: stage with `git add`, then run the hook
    script directly with `sh`.
  - The stub is a small `#!/bin/sh` script written to `tmp_path/bin/uv` with `chmod 0755`; it
    logs one line per call with a separator that cannot occur in args (e.g. `\x1f`-joined
    argv via `printf '%s\037' "$@"`), and `HCS_MODEL_PROVIDER` on its own line.
  - pytest-socket blocks Python sockets only; `git init/add` and `make -n` open none.
  - Name tests `test_inf1_acK_*` so `-k inf1` selects them (INF1 has no spec AC IDs).

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S03-AC-28 (apply treats stale as absent, waits, creates, `created`) | P03c-T1, P03c-T2, P03c-T3 | `test_s03_ac28_does_not_exist_then_gone_creates_both`, `test_s03_ac28_deleting_then_gone_creates`, `test_s03_ac28_drop_database_then_immediate_apply_creates_both` | integration (offline file needs no Docker) |
| S03-AC-28 (no dims refusal from apply or ingest guard) | P03c-T1, P03c-T2 | `test_s03_ac28_stale_vec_other_dims_no_refusal`, `test_s03_ac28_ingest_guard_reads_stale_as_missing` (+ existing `test_s02_ac29_dimension_guard_refuses` for the exit-2 mapping) | integration (offline) / unmarked |
| S03-AC-28 (still listed after 120 s -> non-zero naming index and status) | P03c-T1, P03c-T2 | `test_s03_ac28_still_listed_after_limit_raises` | integration (offline) |
| S03-AC-28 (create race re-read) | P03c-T1, P03c-T2 | `test_s03_ac28_create_race_after_stale_rereads` | integration (offline) |
| S03-AC-28 (other statuses unchanged; wait_ready semantics kept) | P03c-T1, P03c-T2 | `test_s03_ac28_other_statuses_unchanged`, `test_s03_ac28_wait_ready_semantics_kept` | integration (offline) |
| INF1-AC-1 hook exists, executable, POSIX sh | INF1-T1, INF1-T5 | `test_inf1_ac1_*` | unmarked |
| INF1-AC-2 exact gated paths | INF1-T1, INF1-T5 | `test_inf1_ac2_*` | unmarked |
| INF1-AC-3 five steps in order, fake provider, first failure stops | INF1-T1, INF1-T5 | `test_inf1_ac3_*` | unmarked |
| INF1-AC-4 `make hooks` (and `make sync`) | INF1-T2, INF1-T5 | `test_inf1_ac4_*` | unmarked |
| INF1-AC-5 Claude PreToolUse gate removed, Stop hook kept | INF1-T3, INF1-T5 | `test_inf1_ac5_*` | unmarked |
| INF1-AC-6 docs and agent text | INF1-T4 | grep checks (DoD) | n/a |
| INF1-AC-7 test safe inside the real hook run | INF1-T5 | `test_inf1_*` with scrubbed `GIT_*` env | unmarked |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | The caller suggested P03c unit tests under `tests/unit/adapters/`. That directory belongs to P04b (BLUEPRINT ownership) and holds no index tests; P03's pure-logic index tests live in `tests/integration/test_store_offline.py` (PLAN-SPEC-03 Open question 2 default, never amended). | Put the scripted-listing tests in `tests/integration/test_store_offline.py` next to the existing `ScriptedCollection` tests (P03-owned, no Docker, no socket). | They run under `-m integration`, not in the hermetic suite, exactly like the other S03 offline tests. If the user wants them hermetic, add `tests/unit/store/**` to P03 (the PLAN-SPEC-03 OQ2 amendment) and move the same tests unmarked. |
| 2 | INF1 is not a BLUEPRINT phase; its paths (`Makefile`, `CLAUDE.md`, `.claude/**`, `tests/unit/foundation/**`) are P00 / harness files. | Treat INF1 as a user-requested maintenance phase with the owned paths listed here; no other phase is active on them. | BLUEPRINT's phase table is not updated (docs/ not owned); `docs/design/BLUEPRINT.md:110` ("The commit gate runs ruff, lint-imports, mypy and the hermetic pytest") stays accurate. |
| 3 | No `setup` target exists; should an existing target run `make hooks`? | `sync: hooks` (the `sync` target is the clone-setup step; both recipes are idempotent). | `make sync` now also writes `core.hooksPath` to `.git/config`; it fails outside a git checkout (none expected). Alternative: keep `hooks` standalone and document it only. |
| 4 | `README.md:16` says "(the commit gate runs this)" and has no `make hooks` line; it is not in INF1's owned paths. | Leave README.md unchanged (still accurate); the main session may add a one-line `make hooks` note after review. | New clones that read only README.md may miss `make hooks` (mitigated by `make sync`). |
| 5 | Enabling the hook in this clone (`git config core.hooksPath .githooks`) writes `.git/config`, outside every owned path. | Implementers do not run it; after review the main session (or user) runs `make hooks` once, then a commit touching `src/` is blocked when a check fails. | Until `make hooks` runs, no gate is active in this clone (the Claude hook is already removed). |
| 6 | The hook runs the full hermetic suite on each gated commit; a Bash tool call that commits may need a longer timeout than 120 s. | Note it in CLAUDE.md is optional; default: no change, the committer passes a longer timeout if needed. | A timed-out commit attempt leaves nothing committed; retry with a longer timeout. |
| 7 | `docs/INSIGHTS.md` (store) should record the `DOES_NOT_EXIST` stale-listing behaviour after `dropDatabase`. | Main session runs `/engineering-insights` after P03c lands (docs/ not owned here). | Knowledge only. |

## Definition of done
P03c:
- [ ] `uv run ruff check src/contact_search/adapters/mongo/indexes.py tests/integration/test_store_offline.py tests/integration/test_store_indexes.py`
- [ ] `uv run ruff format --check src/contact_search/adapters/mongo/indexes.py tests/integration/test_store_offline.py tests/integration/test_store_indexes.py`
- [ ] `uv run lint-imports`
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval"` (hermetic suite, incl. `test_s02_ac29_dimension_guard_refuses`)
- [ ] `uv run pytest -q -m integration tests/integration/test_store_offline.py` (no Docker; all S03 offline tests incl. `-k s03_ac28`)
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py tests/integration/test_store_ingest_store.py tests/integration/test_store_cli.py tests/integration/test_store_wait.py tests/integration/test_store_smoke.py`
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration` (full integration suite)
- [ ] `uv run pytest --collect-only -q -m integration -k s03_ac28` lists the offline tests and `test_s03_ac28_drop_database_then_immediate_apply_creates_both`
- [ ] `grep -rnE 'asyncio\.sleep\([0-9]' tests/integration/test_store_offline.py tests/integration/test_store_indexes.py` prints nothing
- [ ] Manual (main session): `uv run hcs indexes apply --wait` on a scratch `HCS_DB`, drop that DB, run it again at once: exit 0 with `created` twice
- [ ] No file changed outside the P03c owned paths
INF1:
- [ ] `sh -n .githooks/pre-commit && bash -n .githooks/pre-commit && test -x .githooks/pre-commit && head -1 .githooks/pre-commit | grep -qx '#!/bin/sh'`
- [ ] `uv run pytest -q tests/unit/foundation/test_git_hook.py -k inf1`
- [ ] `uv run pytest -q tests/unit/foundation/test_project.py` (Makefile S00-AC-15 tests unaffected)
- [ ] `uv run ruff check tests/unit/foundation/test_git_hook.py && uv run ruff format --check tests/unit/foundation/test_git_hook.py`
- [ ] `uv run pytest -q -m "not integration and not eval"`
- [ ] `make -n hooks` prints `git config core.hooksPath .githooks`
- [ ] `python3 -m json.tool .claude/settings.json > /dev/null` and `test ! -e .claude/hooks/pretooluse-commit-gate.mjs`
- [ ] `grep -rnI -i "pretooluse" CLAUDE.md .claude` prints nothing
- [ ] After review (main session, Open question 5): `make hooks`, then `git config --get core.hooksPath` prints `.githooks`
- [ ] No file changed outside the INF1 owned paths
Both: no commit, no push (the main session commits after the gate is green; with INF1 in place that commit itself runs the new hook).
