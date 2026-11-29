# Verification: PLAN-SPEC-06 Search UI (single static page) (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-06.md   **Phase(s):** P06   **BASE_SHA:** 10ddf2225df67a4e20ccf3ab3716ba25c82e9534

## Summary

| Status | Count |
|---|---|
| Implemented | 6 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 (walk-through W-1..W-15 and live `curl -sI` are post-wave manual steps per OQ-8, not implementer tasks) |
| Orphaned changes | 0 |

Phase-wide: ruff check pass (`All checks passed!`), ruff format --check pass (`1 file already formatted`),
mypy pass (`Success: no issues found in 73 source files`), lint-imports pass (`Contracts: 10 kept, 0 broken.`).
Hermetic suite `uv run pytest -q -m "not integration and not eval"`: `748 passed, 162 deselected, 1 warning`
(the warning is the expected `SocketBlockedError` from `test_s00_ac9_tcp_blocked_for_unmarked_tests`).

SEC-UI greps (python-architecture 6.3) on `src/contact_search/api/static`: both print nothing.

Per-AC collection (`pytest --collect-only -q tests/unit/api/test_static.py -k s06_acK_`), K=1..28:
ac1:3 ac2:1 ac3:1 ac4:3 ac5:1 ac6:2 ac7:2 ac8:2 ac9:2 ac10:1 ac11:2 ac12:1 ac13:2 ac14:1 ac15:1 ac16:1
ac17:1 ac18:1 ac19:2 ac20:1 ac21:1 ac22:1 ac23:2 ac24:2 ac25:1 ac26:2 ac27:1 ac28:1 (every K >= 1).
Full file: `42 passed in 0.09s`, no skips.

## Per-task status

### P06-T1: Page structure (`index.html`) and test scaffolding
- **Status:** Implemented
- **Files:** `src/contact_search/api/static/index.html`: exists (50 lines); `tests/unit/api/test_static.py`: exists (749 lines). No `__init__.py` under `api/static/` (only the 3 files).
- **Criteria:**
  - Element-ID contract: PASS. Evidence: ids in order `signin-form token-input signin-button signout-button signin-state token-msg search-form search-input search-button search-msg alert status summary degraded-notice relaxations results hint no-results result-list leads leads-heading lead-list`.
  - Head: PASS. `<html lang="en">`, `<meta charset="utf-8">`, `<title>Contact search</title>`, `<link rel="stylesheet" href="/static/styles.css">`, `<script src="/static/app.js" defer></script>`.
  - S06-AC-1 (structure), S06-AC-4 (page), S06-AC-6 (page), S06-AC-7/24 (structural), S06-AC-9 (page), S06-AC-19 (page), S06-AC-20, S06-AC-26 (page), S06-AC-27: PASS via the tests below.
- **Tests:** T1 command: `20 passed, 22 deselected`.

### P06-T2: Stylesheet (`styles.css`)
- **Status:** Implemented
- **Files:** `src/contact_search/api/static/styles.css`: exists (299 lines)
- **Criteria:**
  - `[hidden]` rule, `.visually-hidden`, `button:focus-visible, input:focus-visible`, `.untrusted { overflow-wrap: anywhere; unicode-bidi: isolate; white-space: pre-wrap }`: PASS. Evidence: grep lines 42, 46, 144-145, 295-298.
  - S06-AC-28, S06-AC-11 (stylesheet), S06-AC-4 (stylesheet): PASS via tests.
- **Tests:** T2 command: `6 passed, 36 deselected`.

### P06-T3: Script core (`app.js`)
- **Status:** Implemented
- **Files:** `src/contact_search/api/static/app.js`: exists (585 lines)
- **Criteria:**
  - Strict-mode IIFE, frozen `MESSAGES`, `let authToken = ""`, `let generation = 0`: PASS (lines 4, 6, 56, 57).
  - `resetView`, `signIn`, `signOut`, `handleUnauthorized`, `isUsableSearchId`, `explainUrl`, `apiPost` defined: PASS (lines 149-217); `apiPost` uses `credentials: "omit"`, `cache: "no-store"`, `redirect: "error"` (lines 227-229).
  - Search submit: generation captured, discard on `gen !== generation` before any 401/error handling; 400/422 vs generic failure mapping; `isUsableSearchId(data.search_id)` check: PASS (read of `onSearchSubmit`).
  - S06-AC-3, -4 (scripts), -5, -6, -7, -8, -9, -13 (guard), -22, -23 (search), -24, -26 (script): PASS via tests.
- **Tests:** T3 command: `22 passed, 20 deselected`.

### P06-T4: Script rendering (`app.js`)
- **Status:** Implemented
- **Files:** `src/contact_search/api/static/app.js`: exists
- **Criteria:**
  - `MAX_CHIPS = 3` and `.slice(0, MAX_CHIPS)` (lines 51, 384); label/relaxation lookups via `new Map` (lines 36, 42); `toFixed(4)` guarded by `Number.isFinite`, ranks by `Number.isInteger(n) && n > 0` (lines 356-366): PASS.
  - S06-AC-10, -11 (script), -12, -17, -18, -19 (script), -21, -25: PASS via tests.
- **Tests:** T4 command: `10 passed, 32 deselected`.

### P06-T5: On-demand explain (`app.js`)
- **Status:** Implemented
- **Files:** `src/contact_search/api/static/app.js`: exists
- **Criteria:**
  - `whyButton.addEventListener("click", ...)` (line 423); `onWhy` handles `done` toggle / `pending` no-op / request with `disabled` + `aria-busy`, `gen !== generation` discard, 401 -> `handleUnauthorized`, 404 vs generic failure, panel `setAttribute("role", "alert")` (lines 483-488, 522-566): PASS.
  - Explain body `JSON.stringify({ contact_id: entry.contactId, chunk_ids: entry.chunkIds })`: PASS.
  - S06-AC-8, -13, -14, -15, -16, -23 (explain): PASS via tests.
- **Tests:** T5 command: `9 passed, 33 deselected`.

### P06-T6: Served-page contract (HTTP) and phase gate
- **Status:** Implemented
- **Files:** `tests/unit/api/test_static.py`: exists; fixture `@pytest.fixture(name="client") def _client(api_client: TestClient)` wraps the P04a `api_client` (OQ-2); assets resolved with `urljoin("/", ref)`.
- **Criteria:**
  - S06-AC-1 (HTTP): PASS (`test_s06_ac1_served_page_and_assets`).
  - S06-AC-2: PASS (`test_s06_ac2_security_headers_on_page_and_assets`).
  - Every K in 1..28 collected: PASS (see Summary).
  - Phase gate (ruff, format, lint-imports, mypy, hermetic suite, SEC-UI greps): PASS.
- **Tests:** `-k "s06_ac1_ or s06_ac2_"`: `4 passed, 38 deselected`; full file: `42 passed`.

## Orphaned changes
- none. `git diff --name-only $BASE_SHA` is empty (no tracked file modified, so no `pyproject.toml`/`uv.lock`/`eval/` changes). Untracked files:
  - P06: `src/contact_search/api/static/{app.js,index.html,styles.css}`, `tests/unit/api/test_static.py`
  - P02b: `src/contact_search/bootstrap/ingest.py`, `tests/integration/test_ingestion_idempotency.py`
  - P04b: `src/contact_search/adapters/mongo/{pipelines,search_log,search_store}.py`, `src/contact_search/bootstrap/api.py`, `tests/unit/adapters/test_{pipelines,search_log,search_store}.py`

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Note (not a gap): the manual post-wave walk-through W-1..W-15 and the live `curl -sI` header check (Definition of done, OQ-8) remain for the user after wave 2.
