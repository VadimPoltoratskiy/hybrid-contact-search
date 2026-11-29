# Verification: PLAN-SPEC-03 Store and indexes (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-03.md   **Phase(s):** P03   **BASE_SHA:** 1ca2c78e4c6cd0587a0be317351404ba254ddab4

Docker: `mongodb/mongodb-atlas-local:8.0.38` container `vector_rag_llm_search-atlas-1` up and healthy, so every integration command was run.
Open question 2 (`tests/unit/store/**`) was not approved: the BLUEPRINT P03 row still says "related integration tests", and `ls tests/unit/store` gives "No such file or directory". The default offline location `tests/integration/test_store_offline.py` was used, as the plan says.

## Summary

| Status | Count |
|---|---|
| Implemented | 7 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes | 0 |

Phase-wide:
- ruff check on the P03 owned paths: pass ("All checks passed!").
- ruff format --check on the P03 owned paths: pass ("13 files already formatted").
- lint-imports: pass ("Contracts: 10 kept, 0 broken").
- mypy src: FAIL. There are 12 errors in 2 files, `src/contact_search/synth/gazetteer.py` (11) and `src/contact_search/synth/render.py` (1). Both are P01-owned and neither is a P03 file. `render.py` was modified at 11:58, during this verification, so P01 is still editing. `mypy` on the 5 P03 source files gives "Success: no issues found in 5 source files".
- Hermetic suite `uv run pytest -q -m "not integration and not eval"`: 637 passed, 143 deselected.

## Per-task status

### P03-T1: Index definitions, managed collections, idempotent apply, dimension refusal, startup retry
- **Status:** Implemented
- **Files:** `indexes/contacts_search.json`, `indexes/contact_chunks_vec.json`, `src/contact_search/adapters/mongo/indexes.py`, `tests/integration/test_store_offline.py` and `tests/integration/test_store_indexes.py` all exist. Both JSON files pass `python -m json.tool`.
- **Criteria:**
  - Index files: PASS. `contacts_search` has `dynamic: false` and 9 fields. `email` is the only field with `normalizer: lowercase`, and `city` is a plain token. `contact_chunks_vec` has 1 vector field (`embedding`, cosine) and 11 filter paths.
  - Constants and symbols: PASS. Evidence: `APPLY_WAIT_S: Final = 120`, `SEARCHABLE_WAIT_S = 30`, `STARTUP_RETRY_S = 30` and `VECTOR_CANDIDATE_CEILING = 10000`. `MANAGED_SEARCH_INDEXES` puts contacts first. `MANAGED_COLLECTIONS` holds 5 collections. `SECONDARY_INDEXES` uses explicit names, and the `dead_letter` partial unique index uses `{"$type": "string"}`. The defs `load_definitions`, `desired_definition`, `definitions_match`, `vector_dims`, `read_vector_dims`, `ensure_collections`, `probe_search_service`, `wait_for_search_service` and `apply_indexes` exist, as do the exceptions `DimensionMismatch`, `SearchServiceUnavailable` and `IndexNotReady`.
  - Capture step: PASS. `RETRYABLE_STARTUP_CODES` contains the 9 listed codes plus `125`, with the comment "Captured 2026-11-29 on mongodb/mongodb-atlas-local:8.0.38@sha256:7320595f400f ... 125 CommandFailed". It does not contain 85 or 86.
  - Vector change is a drop, a wait until gone, then a create, and never an update: PASS. `_apply_one` calls `drop_search_index`, then `_wait_gone`, then `create_search_index`.
  - Dims check runs before any search-index write: PASS. `apply_indexes` raises `DimensionMismatch` before the per-index loop.
  - S03-AC-1, AC-2, AC-3, AC-4, AC-5, AC-6 and AC-9: PASS. Every named test is collected and passes (see below).
- **Tests:**
  - Offline `uv run pytest -q -m integration tests/integration/test_store_offline.py -k "s03_ac2 or s03_ac4 or s03_ac5 or s03_ac9"`: 22 passed. The `ac9_retry_backoff` parametrisation covers all 10 codes, 125 included.
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py -k "s03_ac1 or ... or s03_ac9"`: 10 passed in 35.99s.

### P03-T2: Wait until queryable and READY, and the per-tenant search-visibility wait
- **Status:** Implemented
- **Files:** `adapters/mongo/indexes.py` exists, with `wait_ready`, `wait_searchable`, `_content_probe`, `NotSearchable` and `SearchableLine`. `tests/integration/test_store_wait.py` exists.
- **Criteria:**
  - S03-AC-7: PASS. `test_s03_ac7_wait_ready_after_create` and `test_s03_ac7_wait_ready_after_update_waits_for_new_definition` pass.
  - S03-AC-8: PASS. `test_s03_ac8_missing_index_times_out_with_status`, offline `test_s03_ac8_failed_raises_immediately_with_server_message` and offline `test_s03_ac8_stuck_pending_times_out_at_120s` pass.
  - S03-AC-10: PASS. All 4 named tests pass, the `probe_branch_above_candidate_ceiling` test included.
- **Tests:**
  - Offline `-k "s03_ac7 or s03_ac8"`: 4 passed.
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_wait.py -k "s03_ac7 or s03_ac8 or s03_ac10"`: 7 passed.

### P03-T3: Mongo ingest store (`IngestStore` port) including the guard reads
- **Status:** Implemented
- **Files:** `src/contact_search/adapters/mongo/ingest_store.py` exists, with `store_errors()` as an `@asynccontextmanager` and `MongoIngestStore`. Every PLAN-00 port method is present: `vector_index_dimensions`, `find_foreign_embedding_model`, `latest_run_id`, `record_run`, `get_run`, `get_watermarks`, `set_watermark`, `get_doc_states`, `commit_doc_states`, `write_document_chunks`, `iter_chunks` (a plain `def`), `append_dead_letters` and `count_dead_letters`. `tests/integration/test_store_ingest_store.py` exists.
- **Criteria:**
  - Error contract: PASS. Evidence: `raise StoreUnavailable("mongo store unavailable") from None` and `raise StoreError(f"mongo store error: {name}") from None`. The DoD grep for `str(exc)`, `{exc}` and `from exc` prints nothing.
  - Protocol conformance: PASS. `mypy` on the P03 files is clean.
  - S03-AC-11, AC-12 (store side), AC-17, AC-18, AC-19, AC-20 and AC-25 (store side): PASS. Every named test passes. S03-AC-12 and S03-AC-25 are reported **Complete (store side)**, as the plan's gate rule says. Their end-to-end "exit 2" clause belongs to the P02b gate.
- **Tests:**
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_ingest_store.py -k "s03_ac11 or s03_ac12 or s03_ac17 or s03_ac18 or s03_ac19 or s03_ac20 or s03_ac25"`: 12 passed.
  - Offline `-k "s03_ac11"`: 8 passed. This is the 7-row error-mapping table plus a pass-through case.

### P03-T4: Mongo contact directory (`ContactDirectory` port)
- **Status:** Implemented
- **Files:** `src/contact_search/adapters/mongo/contact_directory.py` exists, with `MongoContactDirectory` and the methods `find_by_contact_ids`, `find_by_emails`, `find_by_phones` and `find_by_geohash6`. It has no write method. `tests/integration/test_store_contact_directory.py` exists.
- **Criteria:**
  - S03-AC-21: PASS. All 3 named tests pass.
- **Tests:** `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_contact_directory.py -k "s03_ac21"`: 3 passed.

### P03-T5: Contact seeding from the synthetic CRM
- **Status:** Implemented
- **Files:** `src/contact_search/adapters/mongo/seed.py` exists, with `parse_contacts`, `seed_contacts`, `SeedSourceMissing`, `SeedNoValidRows`, `SeedParse` and `SeedReport`. `tests/integration/test_store_seed.py` exists.
- **Criteria:**
  - S03-AC-13, AC-14, AC-15 and AC-16: PASS. All named tests pass. The offline `test_s03_ac16_parse_contacts_reasons` is a 24-row table.
- **Tests:**
  - Offline `-k "s03_ac16"`: 25 passed.
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_seed.py -k "s03_ac13 or s03_ac14 or s03_ac15 or s03_ac16"`: 6 passed.

### P03-T6: `bootstrap/indexes.py` CLI entry point
- **Status:** Implemented
- **Files:** `src/contact_search/bootstrap/indexes.py` exists, with `amain(argv, *, settings=None)` and `main(argv)`. `tests/integration/test_store_cli.py` exists.
- **Criteria:**
  - Indexes path: PASS. `INDEX_DIR = Path(__file__).resolve().parents[3] / "indexes"`.
  - Single deadline for both probes: PASS. Evidence: `deadline = time.monotonic() + indexes.STARTUP_RETRY_S` and then `wait_for_search_service(db, retry_s=max(0.0, deadline - time.monotonic()))`.
  - Constants read through the module: PASS. The code uses `indexes.APPLY_WAIT_S`, `indexes.STARTUP_RETRY_S` and `indexes.SEARCHABLE_WAIT_S`.
  - Conflict message without the docker hint: PASS. The code prints "secondary index conflict on `<coll>`: ... it was not dropped".
  - S03-AC-3, AC-4, AC-6, AC-7, AC-8, AC-9, AC-10, AC-13 and AC-16 (CLI): PASS. All 11 named tests pass, plus the extra sync test `test_s03_ac3_cli_main_wrapper_usage_errors`.
  - DoD manual checks: PASS.
    - `HCS_DB=hcs_fake uv run hcs indexes apply --wait` was run twice. Both runs print `unchanged` twice and `queryable (READY) after 0.0s` twice, and exit 0.
    - `HCS_EMBED_DIMS=256 uv run hcs indexes apply` exits 1 with "error: contact_chunks_vec has numDimensions=512 but HCS_EMBED_DIMS=256 (HCS_DB=hcs_fake). Use a database per provider or migrate per DESIGN 7.5 (separate database)."
- **Tests:** `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_cli.py -k "s03_ac3 or ... or s03_ac16"`: 12 passed in 37.23s.

### P03-T7: Smoke queries for both search types, scope inside the index, and expand leaves lexical unchanged
- **Status:** Implemented
- **Files:** `tests/integration/test_store_smoke.py` exists.
- **Criteria:**
  - S03-AC-22: PASS. The test is parametrised over the 6 queries `fuzzy_name`, `email`, `phone`, `zip`, `city` and `geo_within`.
  - S03-AC-23: PASS. `test_s03_ac23_vector_combined_filter_exact_ids` and `test_s03_ac23_lexical_scope_inside_compound_filter` pass.
  - S03-AC-24: PASS. `test_s03_ac24_expand_leaves_lexical_unchanged` passes.
- **Tests:** `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_smoke.py -k "s03_ac22 or s03_ac23 or s03_ac24"`: 9 passed.

### Definition-of-done checks
- AC coverage loop (`for k in 1..25 ... || echo "missing $k"`): prints nothing, so every S03-AC-1..25 has a collected test. In total, 120 tests are collected across `tests/integration/test_store_*.py`.
- Offline suite `uv run pytest -q -m integration tests/integration/test_store_offline.py`: 61 passed in 0.07s.
- Marker grep `grep -rLE "pytest.mark.integration|pytestmark" tests/integration/test_store_*.py`: prints nothing.
- Grep checks: all 5 print nothing.
  - `os.environ`, `os.getenv` or `BaseSettings` in `adapters/mongo`;
  - `$where`, `$function` or `$accumulator`;
  - `mongodb_uri` printed or logged;
  - `asyncio.sleep(<n>)` in tests;
  - `str(exc)` or `from exc` in the store adapters.

## Orphaned changes
- None. `git diff --name-only $BASE_SHA` is empty, because no tracked file was modified. Every untracked file falls inside the wave union:
  - P03: `indexes/*.json`, `adapters/mongo/{ingest_store,contact_directory,indexes,seed}.py`, `bootstrap/indexes.py` and `tests/integration/test_store_*.py` (8 files).
  - P01: `synth/**` and `tests/unit/synth/**`.
  - P02a: `domain/{hashing,rules,extraction,entity_resolution}.py`, `ingestion/**`, `tests/fakes/ingest.py` (the single-module form that PLAN-SPEC-02 owns) and `tests/unit/ingestion/**`.
  - P04a: `domain/{filters,router,security,fusion,relaxation}.py`, `query/**`, `api/{app,auth,schemas,routes}.py`, `tests/fakes/search/**`, `tests/unit/query/**` and `tests/unit/api/**`.
- No change to `pyproject.toml`, `uv.lock`, `cli.py`, `tests/conftest.py`, any `__init__.py` or eval data.

## Verdict

**PASS**

Every P03 task is Implemented. Every claimed S03-AC-1..25 criterion has a collected, passing test, both offline and against Docker Atlas. ruff, ruff format and lint-imports pass, the hermetic suite passes, and there are no orphaned changes.

The one phase-wide failure, `uv run mypy src`, is confined to the P01-owned files `synth/gazetteer.py` and `synth/render.py`. `mypy` on the P03 files is clean. It is therefore not a P03 gap, but it blocks the wave gate until P01 fixes it.

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none for P03) | | |

### Wave-level note (not a P03 gap; owner P01)
| Owner | Issue | Evidence |
|---|---|---|
| P01 | `uv run mypy src` fails | "Found 12 errors in 2 files": `src/contact_search/synth/gazetteer.py:154: error: "int" has no attribute "zip"` and others, `src/contact_search/synth/render.py:69: Unused "type: ignore" comment` |
