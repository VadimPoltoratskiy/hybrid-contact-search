# Verification: PLAN-SPEC-02 Ingestion pipeline, phase P02a (iteration 2)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-02.md   **Phase(s):** P02a (T1-T11)   **BASE_SHA:** 1ca2c78e4c6cd0587a0be317351404ba254ddab4

Wave owned-path union used for scope creep: P01 (PLAN-SPEC-01), P02a (PLAN-SPEC-02), P04a (PLAN-SPEC-04), P03 (PLAN-SPEC-03).

Change since iteration 1: the only gap (phase-wide `uv run mypy src` failing in P01's `src/contact_search/synth/gazetteer.py`) is closed. `uv run mypy src` now reports "Success: no issues found in 68 source files". The P02a files are unchanged since iteration 1. Every check below was re-run in this iteration.

## Summary

| Status | Count |
|---|---|
| Implemented | 11 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (T1 mypy port-drift proof: `tests/` is outside `mypy src`; informational) |
| Orphaned changes | 0 |

Phase-wide:
- `uv run ruff check <P02a owned paths>`: **pass** ("All checks passed!")
- `uv run ruff format --check <P02a owned paths>`: **pass** ("22 files already formatted")
- `uv run lint-imports`: **pass** ("Contracts: 10 kept, 0 broken.")
- `uv run mypy src`: **pass** ("Success: no issues found in 68 source files"). The first run in this iteration still showed 13 errors, all in P01's `synth/` and `bootstrap/synth.py`. That was the concurrent P01 fix landing. The next two runs were clean.
- `uv run pytest -q -m "not integration and not eval"`: **pass**. Two consecutive runs gave "650 passed, 143 deselected, 1 warning". An earlier run, taken while concurrent phases were still editing, gave "648 passed, 1 error" (`SocketBlockedError ... socket.getaddrinfo`). That error did not reproduce and is not in `tests/unit/ingestion`, which passed 177/177 on every run.
- DoD coverage: `uv run pytest --collect-only -q tests/unit/ingestion` collected 177 tests. Every id has at least one collected test (table below).
- DoD greps, all with no output (rc=1):
  - `(^|[^_.a-zA-Z])hash\(` over `src/contact_search/domain`, `src/contact_search/ingestion` and `tests/fakes/ingest.py`. The P04a `fusion.py` docstring hit from iteration 1 is gone, so the plan's full command now prints nothing.
  - `date\.today\(|datetime\.(now|utcnow)\(` over `domain` and `ingestion`.
  - `manifest` in `src/contact_search/ingestion`.
  - TEST-01 `^\s*(import|from)\s+(openai|langchain_openai)\b` in `tests/fakes/ingest.py`.

### AC coverage (collected via `-k <id>_` in tests/unit/ingestion)

| Id | Collected |
|---|---|
| AC-10 / AC-11 / AC-12 | 3 / 2 / 2 |
| S02-AC-1..9 | 9, 4, 1, 2, 6, 1, 3, 10, 24 |
| S02-AC-10..18 | 3, 2, 4, 8, 2, 2, 23, 9, 2 |
| S02-AC-19..27 | 1, 2, 2, 4, 9, 1, 3, 1, 2 |
| S02-AC-28..36 | 2, 2, 1, 2, 1, 12, 1, 1, 2 |

## Per-task status

### P02a-T1: In-memory fakes, spies and Parquet row builders
- **Status:** Implemented
- **Files:** `tests/fakes/ingest.py`: exists; `tests/unit/ingestion/conftest.py`: exists
- **Criteria:**
  - Collects without import errors: PASS. "177 tests collected in 0.03s"
  - TEST-01 grep: PASS (no output)
  - `SimulatedCrash(BaseException)` at l.67. The port-drift assertions `_store: IngestStore = InMemoryIngestStore()` (l.762) and `_directory: ContactDirectory = InMemoryContactDirectory()` (l.763) are present: PASS
  - mypy proof of no drift: NOT CHECKABLE (`mypy src` does not cover `tests/`). Informational.
- **Tests:** `uv run pytest -q tests/unit/ingestion --collect-only`: pass

### P02a-T2: Content hash and chunk-set digest
- **Status:** Implemented
- **Files:** `src/contact_search/domain/hashing.py`, `tests/unit/ingestion/test_hashing.py`: exist
- **Criteria:** S02-AC-11, S02-AC-7 (unit): PASS
- **Tests:** plan command: "4 passed, 1 deselected"

### P02a-T3: Deterministic rules
- **Status:** Implemented
- **Files:** `src/contact_search/domain/rules.py`, `tests/unit/ingestion/test_rules.py`: exist
- **Criteria:** S02-AC-13 (unit): PASS
- **Tests:** plan command: "7 passed"

### P02a-T4: Extraction validation, leftover rule and merge
- **Status:** Implemented
- **Files:** `src/contact_search/domain/extraction.py`, `tests/unit/ingestion/test_extraction.py`: exist
- **Criteria:** S02-AC-14, 15, 16, 18 (unit): PASS
- **Tests:** plan command: "26 passed, 5 deselected"

### P02a-T5: Entity resolution
- **Status:** Implemented
- **Files:** `src/contact_search/domain/entity_resolution.py`, `tests/unit/ingestion/test_entity_resolution.py`: exist
- **Criteria:** S02-AC-22, 23, 25: PASS
- **Tests:** plan command: "10 passed, 1 deselected"

### P02a-T6: Source contracts and windowed extract
- **Status:** Implemented
- **Files:** `src/contact_search/ingestion/extract.py`, `tests/unit/ingestion/test_extract.py`: exist
- **Criteria:** S02-AC-1, 2, 5 (extract parts): PASS
- **Tests:** plan command: "10 passed, 1 deselected"

### P02a-T7: Per-format normalisation
- **Status:** Implemented
- **Files:** `src/contact_search/ingestion/normalise.py`, `tests/unit/ingestion/test_normalise.py`: exist
- **Criteria:** S02-AC-1 (payload), 8, 9, 10: PASS
- **Tests:** plan command: "39 passed, 1 deselected"

### P02a-T8: Chunking and the embed header
- **Status:** Implemented
- **Files:** `src/contact_search/ingestion/chunking.py`, `tests/unit/ingestion/test_chunking.py`: exist
- **Criteria:** S02-AC-12, S02-AC-27 (header): PASS
- **Tests:** plan command: "5 passed"

### P02a-T9: Per-document pipeline A4-A10
- **Status:** Implemented
- **Files:** `src/contact_search/ingestion/pipeline.py`, `tests/unit/ingestion/test_pipeline_documents.py`: exist
- **Criteria:** AC-10, AC-11, AC-12 and S02-AC-13..15, 17..28, 30, 31, 34, 35: PASS (all collected, see coverage table)
- **Tests:** plan command: "36 passed"

### P02a-T10: Run lifecycle, guards, arguments, report
- **Status:** Implemented
- **Files:** `src/contact_search/ingestion/pipeline.py`, `tests/unit/ingestion/test_pipeline_run.py`: exist
- **Criteria:** S02-AC-2..6, 29, 33, 36, the store-unreachable case and the store-error case: PASS
- **Tests:** plan command: "26 passed, 2 deselected"

### P02a-T11: Cross-process determinism and leak checks
- **Status:** Implemented
- **Files:** `tests/unit/ingestion/_determinism_run.py`, `tests/unit/ingestion/test_determinism_and_leaks.py`: exist
- **Criteria:** S02-AC-1 (end to end), S02-AC-7, S02-AC-32: PASS
- **Tests:** plan command: "3 passed"

## Orphaned changes

None. `git diff --name-only 1ca2c78` is empty (0 tracked files changed, so `pyproject.toml` and `uv.lock` are untouched). Every untracked file from `git ls-files --others --exclude-standard` matches the wave union: P01, P02a, P03 and P04a paths, plus `verifications/`. A filter that removes the wave globs leaves nothing (grep rc=1). No frozen eval data was changed.

## Verdict

**PASS**

All 11 P02a tasks are Implemented. Every claimed criterion has collected, passing tests. ruff, ruff format, lint-imports, mypy, the hermetic suite and the DoD greps pass, and there are no orphaned changes. One item is not checkable, the T1 mypy drift proof over `tests/`. It is informational and does not block.

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |
