# ARCH-REVIEW: P03c (stale search-index entries in `hcs indexes apply`), code-review

**Base:** `633265a`. **In-scope files** (changed since base and owned by P03c in `plans/PLAN-maintenance-hooks-indexes.md`):
- `src/contact_search/adapters/mongo/indexes.py` (+84/-18)
- `tests/integration/test_store_offline.py` (+230)
- `tests/integration/test_store_indexes.py` (+52)

The other changed and untracked files (`.githooks/pre-commit`, `Makefile`, `.claude/**`, `CLAUDE.md`, `tests/unit/foundation/test_git_hook.py`, `specs/`, `plans/`, `verifications/`) belong to INF1 or to the main session, so this review does not cover them.

## Findings

No findings.

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| - | - | - | - | - | - | - |

## What was checked

**Step 1: import contracts (`uv run lint-imports --no-cache`)**
- `Contracts: 10 kept, 0 broken.` ARCH-01 to ARCH-08 are all KEPT, including "ARCH-04 adapters never import application code or api" and "ARCH-06 only bootstrap imports adapters and config".
- `indexes.py` still imports only the stdlib, pymongo and its `adapters.mongo` siblings.

**ARCH-04 / ARCH-06 (layer placement)**
- All new logic is in the adapter: `_STALE_STATUSES`, `_is_stale`, `_status`, `_create`, the stale branch in `_apply_one`, the guard in `read_vector_dims`, and the skipped D14 check in `apply_indexes`.
- Nothing in it imports `config` or bootstrap.
- The ingest guard picks up the change through the existing `read_vector_dims` call, so `ingest_store.py` did not need editing.

**Behaviour against S03-AC-28 / S03-Q12 (correctness)**
- **Which statuses count as stale:** only `DOES_NOT_EXIST` and `DELETING`. A missing status gives `""`, which is not stale. `PENDING`, `BUILDING`, `READY`, `STALE` and `FAILED` go through the existing path.
- **Order of the dimension check (S03-AC-6):** the D14 check still runs in `apply_indexes` before any write. It is skipped only when `vec is not None and not _is_stale(vec)` is false. The stale wait happens later, inside `_apply_one`.
- **Stale entry:** it is waited out with `_wait_gone`, which uses the injected `sleep` and `clock` and has its own 120 s limit for each index. It is then created. It is never reported `unchanged`, and it is never updated or dropped.
- **Timeout:** when the limit passes, `_wait_gone` raises `IndexNotReady(name, <last listed status>, "stale entry still listed")`. The existing mapping in `bootstrap/indexes.py` turns that into a non-zero exit.
- **Create race:** on code 68, apply re-reads the listing:
  - a live entry goes through the existing logic;
  - a stale entry is waited out and the create is retried once; a second 68 raises with the last status;
  - an empty listing keeps the `MISSING` error.
- **Existing messages:** the drop-recreate path still passes `"still listed after drop"`, so that message is unchanged.
- **Ingest guard:** `read_vector_dims` returns `None` for a stale vector-index entry, which sends ingest to the existing S02-AC-29 "missing index" path (exit 2). It still makes only one `$listSearchIndexes` call.

**TEST-01 / test layout**
- Both test files keep `pytestmark = pytest.mark.integration`.
- The offline tests use `ScriptedCollection` and `FakeClock`, open no client or socket, and import no OpenAI code.
- `grep -E 'asyncio\.sleep\([0-9]'` finds nothing. The integration test polls with a named constant (`_DROP_POLL_S`), and its loop is bounded by a deadline.
- `uv run pytest --collect-only -m integration -k s03_ac28` collects 17 tests. They cover every row in the plan's AC table (offline tests plus `test_s03_ac28_drop_database_then_immediate_apply_creates_both`), and two more were added (`..._second_68_raises_last_status`, `..._missing_status_is_not_stale`).
- The integration test runs only against the fixture's scratch `hcs_test_<hex>` database.

**SEC-SECRET / SEC-INJ / SEC-LEAK**
- No secrets in the files in scope.
- The index names and definitions come from the fixed `MANAGED_SEARCH_INDEXES` and the committed JSON files, not from user input.
- The new error messages are fixed strings plus the server's status value, with no exception text.

**Not applicable** (no in-scope file touches them): SEC-P2, SEC-P3, SEC-UI, P1-LEX.

## Notes (not findings)
- If two `hcs indexes apply` runs race, the loser re-reads a live vector index after a code 68 and goes straight to drop-and-recreate without a D14 dimension check. This gap was already there before this change (the `existing is None` path had it). The new stale path reaches the same code but does not make it worse.
- According to the comment in the integration test, atlas-local may list a dropped index as `READY` under its old id for about 0.2 s after `dropDatabase`. An apply inside that window would report `unchanged`. S03-Q12 says `READY` keeps its existing behaviour, so this matches the spec and P03c did not introduce it.

## Verdict
PASS: no violations. Checked: code-review of P03c files (`src/contact_search/adapters/mongo/indexes.py`, `tests/integration/test_store_offline.py`, `tests/integration/test_store_indexes.py`) against ARCH-01..08 (lint-imports: 10 kept, 0 broken), TEST-01, SEC-INJ, SEC-SECRET and SEC-LEAK, plus S03-AC-28 / S03-Q12 / S03-AC-6 correctness and test collection.

