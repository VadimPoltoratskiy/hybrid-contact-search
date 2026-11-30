# Verification: PLAN-maintenance-hooks-indexes, phase P03c (iteration 1)

**Date:** 2026-11-30   **Plan:** plans/PLAN-maintenance-hooks-indexes.md   **Phase(s):** P03c   **BASE_SHA:** 633265a

## Summary

| Status | Count |
|---|---|
| Implemented | 3 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (DoD manual `hcs indexes apply` drop/re-apply run; main-session step) |
| Orphaned changes | 0 |

Phase-wide: ruff check pass, ruff format --check pass (3 files already formatted), mypy pass
(85 source files, no issues), lint-imports pass (10 kept, 0 broken). Hermetic suite
`uv run pytest -q -m "not integration and not eval"`: 1250 passed. Docker atlas-local was up
(healthy), so integration commands were run.

## Per-task status

### P03c-T1: Treat `DOES_NOT_EXIST` / `DELETING` listings as absent in apply and in the dims reads
- **Status:** Implemented
- **Files:** `src/contact_search/adapters/mongo/indexes.py`: exists (modified vs BASE)
- **Criteria:**
  - `_STALE_STATUSES` / `_is_stale`: PASS. `142:_STALE_STATUSES: Final = frozenset({"DOES_NOT_EXIST", "DELETING"})`, `336:def _is_stale(doc: Mapping[str, Any]) -> bool:` returning `str(doc.get("status") or "") in _STALE_STATUSES`
  - `_wait_gone` keyword `reason`: PASS. `491: reason: str,`, `500: raise IndexNotReady(name, _status(doc), reason)`; drop path passes `_GONE_AFTER_DROP = "still listed after drop"` (143), stale path `_GONE_STALE = "stale entry still listed"` (144)
  - `read_vector_dims` returns `None` when missing or stale: PASS. `367: if doc is None or _is_stale(doc):`
  - `apply_indexes` D14 check only for live vec, before writes: PASS. `587: if vec is not None and not _is_stale(vec):` precedes the `_apply_one` loop
  - `_apply_one` stale -> wait gone -> create; create-race re-read handling: PASS. `532: if existing is not None and _is_stale(existing):` -> `wait_gone(_GONE_STALE)`; `existing = None`; on 68 re-read: `None` -> `IndexNotReady(name, "MISSING", _CREATE_RACE)`, stale -> wait gone + one retry, second 68 -> `IndexNotReady(name, last_status, _CREATE_RACE)`; live -> existing match/update/drop-recreate path
  - `wait_ready` unchanged: PASS (no `_is_stale` reference in `wait_ready`; still maps vanished to `MISSING`)
  - Docstrings updated citing S03-AC-28: PASS. lines 14, 362-364, 577
  - No regression S03-AC-1..9, 11/12, 26/27: PASS (offline file 77 passed; store integration files 55 passed; full integration suite 241 passed)
- **Tests:** `uv run pytest -q -m integration tests/integration/test_store_offline.py`: pass (77 passed in 0.11s)

### P03c-T2: Offline tests with a scripted listing
- **Status:** Implemented
- **Files:** `tests/integration/test_store_offline.py`: exists (modified vs BASE)
- **Criteria (all planned test names present, plus extras):**
  - `test_s03_ac28_does_not_exist_then_gone_creates_both` (line 720): PASS
  - `test_s03_ac28_deleting_then_gone_creates` (724): PASS
  - `test_s03_ac28_stale_vec_other_dims_no_refusal` (729, parametrized DOES_NOT_EXIST/DELETING): PASS
  - `test_s03_ac28_ingest_guard_reads_stale_as_missing` (749, provides contact_chunks/ingest_state/dead_letter): PASS
  - `test_s03_ac28_still_listed_after_limit_raises` (767; asserts `.index == "contacts_search"`, `.status == "DOES_NOT_EXIST"`, `clock.now >= 120`, no writes): PASS
  - `test_s03_ac28_create_race_after_stale_rereads` (796; both variants: `unchanged` and `created`): PASS
  - `test_s03_ac28_other_statuses_unchanged` (851, parametrized PENDING/BUILDING/READY/STALE/FAILED; unchanged + DimensionMismatch before writes): PASS
  - `test_s03_ac28_wait_ready_semantics_kept` (880; status `MISSING`): PASS
  - Extra: `test_s03_ac28_create_race_second_68_raises_last_status` (832), `test_s03_ac28_missing_status_is_not_stale` (870)
  - DoD grep `grep -rnE 'asyncio\.sleep\([0-9]' tests/integration/test_store_offline.py tests/integration/test_store_indexes.py`: no output (rc=1): PASS
- **Tests:** `-k s03_ac28` collected 16 offline + 1 Docker (17 total under `-m integration`); `uv run pytest -q -m integration tests/integration/test_store_offline.py -k s03_ac28`: pass (16 passed, 61 deselected)

### P03c-T3: Integration reproduction on a scratch database
- **Status:** Implemented
- **Files:** `tests/integration/test_store_indexes.py`: exists (modified vs BASE)
- **Criteria:**
  - `test_s03_ac28_drop_database_then_immediate_apply_creates_both` (line 406): PASS. Uses `env` fixture, `_apply`, `_wait_both`, `_listed`; `env.db.client.drop_database(env.name)`; `ensure_collections`; asserts both `created`, `createSearchIndexes` on `contacts` and `contact_chunks`, no update/drop, `_wait_both` READY, new ids differ from old ids
  - Observation (not counted as a gap): step 3 says "without any wait"; the test adds a bounded poll (`_DROP_WINDOW_S`, `asyncio.sleep(_DROP_POLL_S)`) that only steps past a window where atlas-local 8.0.38 still lists the dropped index as READY under its old id (comment lines 418-420). DOES_NOT_EXIST / DELETING / gone are left to `apply_indexes`. The DoD numeric-sleep grep stays clean. Flagged for the reviewer to judge.
- **Tests:** `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py -k s03_ac28`: pass (1 passed, 13 deselected)

### Definition-of-done commands (P03c)
| Check | Result |
|---|---|
| ruff check (3 owned files) | All checks passed |
| ruff format --check (3 owned files) | 3 files already formatted |
| lint-imports | 10 kept, 0 broken |
| mypy src | no issues in 85 source files |
| hermetic suite | 1250 passed, 249 deselected |
| offline integration file | 77 passed |
| store integration files (indexes, ingest_store, cli, wait, smoke) | 55 passed |
| full integration suite | 241 passed |
| `--collect-only -m integration -k s03_ac28` | 17 collected, incl. offline tests and the Docker drop test |
| numeric `asyncio.sleep` grep | no output |
| Manual `hcs indexes apply --wait` / drop / re-apply on scratch `HCS_DB` | NOT CHECKABLE (main-session manual step) |

## Orphaned changes

`git diff --name-only 633265a` + untracked files, compared with the wave union (P03c + INF1):
- P03c: `src/contact_search/adapters/mongo/indexes.py`, `tests/integration/test_store_offline.py`, `tests/integration/test_store_indexes.py`
- INF1 (concurrent, not scope creep): `.claude/agents/README.md`, `.claude/hooks/pretooluse-commit-gate.mjs` (deleted), `.claude/settings.json`, `CLAUDE.md`, `Makefile`, `.githooks/pre-commit`, `tests/unit/foundation/test_git_hook.py`
- Workflow artifacts / pre-existing inputs (not implementer changes): `specs/SPEC-03-store-and-indexes.md` (the SPEC-03 amendment the plan states was already in the working tree before implementation), `plans/PLAN-maintenance-hooks-indexes.md` (the plan), `verifications/ARCH-REVIEW-INF1.md`, `verifications/VERIFICATION-INF1.md` (verifier/reviewer outputs)

No `pyproject.toml`, `uv.lock` or frozen eval data changes. Orphaned changes: none.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Not checkable (does not block): DoD manual `uv run hcs indexes apply --wait` / drop / re-apply on a scratch `HCS_DB` (main-session step); the automated equivalent `test_s03_ac28_drop_database_then_immediate_apply_creates_both` passes against atlas-local.
