# Verification: PLAN-SPEC-04 Query path, API and Mongo search store, phase P04b (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-04.md   **Phase(s):** P04b (T1-T5)   **BASE_SHA:** 10ddf2225df67a4e20ccf3ab3716ba25c82e9534

## Summary

| Status | Count |
|---|---|
| Implemented | 5 (T1, T2, T3, T4; T5 written and collected, S5-gated) |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (T5 run, S5-gated by OQ-2; not counted toward P04b) |
| Orphaned changes | 0 |

Phase-wide: ruff check pass (`All checks passed!`), ruff format --check pass (`12 files already
formatted`), mypy pass (`Success: no issues found in 73 source files`), lint-imports pass
(`Contracts: 10 kept, 0 broken.`), hermetic suite pass (`748 passed, 206 deselected`).
Docker Atlas was up (`vector_rag_llm_search-atlas-1 Up 12 hours (healthy)`), so the T4
integration gate was run.

## Per-task status

### P04b-T1: Pipeline builders (pure)
- **Status:** Implemented
- **Files:** `src/contact_search/adapters/mongo/pipelines.py`: exists; `tests/unit/adapters/test_pipelines.py`: exists
- **Criteria:**
  - `security_compound_filter`, `lexical_pipeline`, `vector_pipeline`, `hydrate_filter`, `chunk_fetch_filter`: PASS. Evidence: `68:def security_compound_filter`, `83:def lexical_pipeline`, `173:def vector_pipeline`, `204:def hydrate_filter`, `213:def chunk_fetch_filter`
  - `maxEdits`, `geoWithin`, `minimumShouldMatch: 1`, `searchScore`: PASS. Evidence: lines 92, 103, 121, 131
  - Vector index `contact_chunks_vec`, `numCandidates`, `vectorSearchScore`: PASS. Evidence: lines 29, 183, 191
  - No `$match` stage: PASS. Evidence: the only `$match` hit is in the module docstring (line 8)
  - S04-AC-5, S04-AC-9, S04-AC-10, AC-5 (nine cells, zip, no-location), S04-AC-19, S04-AC-20, S04-AC-22, S04-AC-28, S04-AC-29, S04-AC-16: PASS, each by its named test
- **Tests:** all named tests collected (`test_s04_ac5_scope_inside_compound_filter_and_vector_and`, `test_s04_ac9_baseline_should_clauses`, `test_s04_ac10_empty_should_returns_none`, `test_ac05_vector_filter_holds_nine_cells`, `test_ac05_vector_filter_zip_case`, `test_ac05_vector_filter_no_location_case`, `test_s04_ac19_geowithin_lng_lat_radius_2000`, `test_s04_ac20_zip_equals_on_both`, `test_s04_ac22_widened_uses_geohash5_path`, `test_s04_ac28_num_candidates_200_limit_50`, `test_s04_ac29_projections_exclude_forbidden_fields`, `test_s04_ac16_inclusive_date_range_as_utc_datetimes`, plus 3 extras). Plan test command: `15 passed in 0.04s`

### P04b-T2: Mongo search store and search log
- **Status:** Implemented
- **Files:** `src/contact_search/adapters/mongo/search_store.py`: exists; `src/contact_search/adapters/mongo/search_log.py`: exists; `tests/unit/adapters/test_search_store.py`: exists; `tests/unit/adapters/test_search_log.py`: exists
- **Criteria:**
  - `MongoSearchStore` with the four scoped methods: PASS. Evidence: `133:class MongoSearchStore`, `140:async def lexical_search(self, scope: SecurityScope, query: LexicalQuery)`, `150:vector_search`, `158:hydrate_contacts`, `170:fetch_chunks(self, scope: SecurityScope, ...)`
  - `PyMongoError` to `StoreError(operation)` with no driver text: PASS. Evidence: `68: except PyMongoError as exc:` / `70: raise StoreError(operation) from None`
  - `event_date` to UTC date: PASS. Evidence: `91: return aware.astimezone(UTC).date()`
  - `MongoSearchLog` `write_search`/`get_search`/`append_event` with `insert_one`, `find_one({"search_id": {"$eq": ...}})`, `update_one(... {"$push": {"events": ...}})`: PASS. Evidence: search_log.py lines 92-106
  - No index creation in store or log: PASS. Evidence: grep `create_index|create_search_index`: no match
  - S04-AC-1, S04-AC-4, S04-AC-36, S04-AC-37, S04-AC-27, S04-AC-38, S04-AC-39: PASS, each by its named test
- **Tests:** collected per pattern: `test_s04_ac1_` 1, `test_s04_ac4_` 2, `test_s04_ac27_` 2, `test_s04_ac36_` 2, `test_s04_ac37_` 12, `test_s04_ac38_` 3, `test_s04_ac39_` 1. Plan test command: `23 passed, 1 deselected in 0.05s`

### P04b-T3: Composition root and `hcs serve`
- **Status:** Implemented
- **Files:** `src/contact_search/bootstrap/api.py`: exists; `tests/unit/adapters/test_serve_entry.py`: exists
- **Criteria:**
  - `load_registry` wraps `load_token_registry`, `RegistryLoadError(TokenRegistryError)`: PASS. Evidence: `55:class RegistryLoadError(TokenRegistryError)`, `78:def load_registry`, `81: return load_token_registry(path)`
  - `build_query_services`, `PlaceNameGeocoder` Protocol, `build_exclusion_terms(effective_geocoder.place_names())`: PASS. Evidence: lines 63, 107, 146
  - `resolve_now`: PASS. Evidence: `99:def resolve_now`
  - `main`, error text `token registry <path> missing or malformed`, client created inside `_serve`, `SERVE_HOST="127.0.0.1"`, `SERVE_PORT=8000`, `uvicorn.Server(uvicorn.Config(...))`: PASS. Evidence: lines 50, 51, 166-178, 185, 197
  - `cli.py` dispatches `serve` to `contact_search.bootstrap.api`: PASS. Evidence: `cli.py:18`
  - S04-AC-43 (missing, malformed, loopback 8000, settings/provider/db, fake provider never imports `langchain_openai`), S04-AC-42 (healthz and root, passed models read no gazetteer), AC-13: PASS, each by its named test
- **Tests:** collected: `test_ac13_` 1, `test_s04_ac42_` 3, `test_s04_ac43_` 8. Plan test command: `12 passed in 0.22s`

### P04b-T4: Integration tests on an isolated, seeded scenario database
- **Status:** Implemented
- **Files:** `tests/integration/test_search_pipelines.py`, `tests/integration/test_access_control.py`, `tests/integration/test_search_end_to_end.py`: all exist
- **Criteria:** every named test in the Acceptance list is collected: AC-3 (both tests x `[lead_a, restricted_a, lead_b]`), AC-5 (3), AC-6, AC-7, AC-8, S04-AC-5 (lexical and vector, each `[lead_b, restricted_a]`), S04-AC-6, S04-AC-7 (query x 3 callers, note), S04-AC-9 (email, phone), S04-AC-19, S04-AC-20 (zip, city), S04-AC-22, S04-AC-25, S04-AC-26, S04-AC-29 (x 3 callers), S04-AC-30, S04-AC-31, S04-AC-38, S04-AC-39, S04-AC-45: PASS
- **Tests:** `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_search_pipelines.py tests/integration/test_access_control.py tests/integration/test_search_end_to_end.py`: `39 passed in 5.04s`

### P04b-T5: Planted-case integration tests on the e2e database
- **Status:** Implemented (written and collected). Run is S5-gated (OQ-2, accepted at plan approval) and not counted toward P04b verification.
- **Files:** `tests/integration/test_search_planted.py`: exists
- **Criteria:** the five named tests are collected: `test_ac03_planted_restricted_and_cross_tenant`, `test_ac07_planted_descriptive_evidence`, `test_s04_ac7_planted_injection_notes_and_queries`, `test_s04_ac19_planted_location_only_found`, `test_s04_ac26_planted_possible_new_lead`: PASS
- **Tests:** P04b gate command `uv run pytest --collect-only -q -m integration tests/integration/test_search_planted.py`: 5 collected. The run command is NOT CHECKABLE until S5 (after P02b merge and `make e2e`).

## Grep checks (python-architecture 6.3)
- TEST-01, SEC-P2 (`SecurityScope(` outside `domain/security.py`, optional scope), P1-LEX router, clock grep, `hash(` grep: all printed nothing.
- SEC-P3 call-site grep (review only): hits are `ingestion/pipeline.py:418`, `query/semantic.py:138`, `query/explain.py:94`, all owned by P02a/P04a, none in P04b paths. Not interpreted here.

## Orphaned changes
- None. `git diff --name-only 10ddf22` is empty (no tracked file changed; `pyproject.toml`,
  `uv.lock`, `eval/golden_hand.jsonl` untouched). Every untracked source/test file lies in the
  wave union: P04b (`adapters/mongo/{pipelines,search_store,search_log}.py`,
  `bootstrap/api.py`, `tests/unit/adapters/*`, `tests/integration/test_search_*.py`,
  `tests/integration/test_access_control.py`), P02b (`bootstrap/ingest.py`,
  `tests/integration/test_ingestion_idempotency.py`), P06 (`api/static/{index.html,styles.css,app.js}`,
  `tests/unit/api/test_static.py`).
- Note: untracked `verifications/ARCH-REVIEW-P06.md`, `verifications/VERIFICATION-P02b.md`,
  `verifications/VERIFICATION-P06.md` are verify-step reports of this wave (workflow outputs),
  not implementer changes; not counted as orphaned.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Pending, non-blocking: P04b-T5 run (`uv run pytest -q -m integration tests/integration/test_search_planted.py`) at the S5 integration gate.
