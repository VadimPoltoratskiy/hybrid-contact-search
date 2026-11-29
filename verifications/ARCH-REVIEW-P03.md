# ARCH-REVIEW-SPEC-03 (code-review, phase P03)

**Mode:** code-review. **BASE_SHA:** `1ca2c78e4c6cd0587a0be317351404ba254ddab4`.

## Scope

These are the files changed or untracked since BASE_SHA that fall inside the P03 owned paths in `plans/PLAN-SPEC-03.md`. All of them are new and untracked:

- `indexes/contacts_search.json`, `indexes/contact_chunks_vec.json`
- `src/contact_search/adapters/mongo/{ingest_store,contact_directory,indexes,seed}.py`
- `src/contact_search/bootstrap/indexes.py`
- `tests/integration/test_store_{offline,indexes,wait,ingest_store,contact_directory,seed,cli,smoke}.py`

P03 did not create `tests/unit/store/**`, which matches the plan default because Open question 2 was not approved. No P03 file was found outside its owned paths. Files that belong to the other wave-1 phases (P01, P02a, P04a) are out of scope.

## Step 1: contracts

Command: `uv run lint-imports --no-cache`

Result: `Contracts: 10 kept, 0 broken.` ARCH-01 to ARCH-08 (with 03a/b and 07a/b) are all KEPT.

## Step 2: checks run

- **ARCH-04 / ARCH-06**
  - `adapters/mongo/*` imports only stdlib, `pymongo`, `contact_search.domain.*` and its sibling `adapters.mongo.{client,indexes,ingest_store}` modules.
  - Only `bootstrap/indexes.py` imports `config`. It builds `Settings` inside `amain` through `load_settings()`, never at import time.
  - `uv run mypy` on the 7 P03 source files: no issues.
- **Ports conformance**
  - `MongoIngestStore` matches the method set of `ports.IngestStore`, including `vector_index_dimensions`, `find_foreign_embedding_model` and the sync `iter_chunks` that returns an `AsyncIterator`.
  - `MongoContactDirectory` matches `ports.ContactDirectory` and has no write method.
- **SEC-INJ**
  - Every Mongo filter in `ingest_store.py`, `contact_directory.py` and `seed.py` uses fixed field names.
  - Values are checked to be `str` before they are used (`_require_str`, `_tenant`, `_keys` drops values that are not `str`, and `_keys` / `find_by_geohash6` reject a bare `str` where a sequence is expected).
  - No value becomes a key, path or operator.
  - `seed._build` writes documents in a fixed key order, so no source key becomes a stored field name.
  - There is no `$where`, `$function`, `$accumulator` or `$expr`.
- **SEC-LEAK**
  - `store_errors()` maps `ConnectionFailure`, `ServerSelectionTimeoutError` and `AutoReconnect` to `StoreUnavailable("mongo store unavailable")`, and every other `PyMongoError` to `StoreError("mongo store error: <Type>")`. Both are raised `from None` and log the type name only.
  - The `_retry_one` and `_shrink_delete` handlers re-raise network errors into that mapping.
  - `bootstrap/indexes.py._run` returns fixed messages or type names only. `ConfigError` names settings and never their values.
  - `DimensionMismatch` names `HCS_DB` and both dimension values, as the spec requires. It does not name the URI.
- **SEC-SECRET**
  - The secrets grep over the P03 source and test files found nothing.
  - The URI is read through `get_secret_value()` only at `create_client`.
- **SEC-P2**
  - P03 adds no `SearchStore` and constructs no `SecurityScope`. That is P04a/P04b work.
  - The smoke tests put the tenant and agent scope inside `$search` `compound.filter` and inside `$vectorSearch.filter`. Neither test uses a `$match` after the search stage.
- **TEST-01**
  - Every `tests/integration/test_store_*.py` file carries the integration marker: `grep -L` printed nothing.
  - No test imports `openai` or `langchain_openai`.
  - No test uses a fixed `asyncio.sleep` or `time.sleep`.
- **Index definitions**
  - `contacts_search` has `dynamic: false`, token fields for every `equals`/`in` path, and `address.location` as `geo`.
  - `city` has no lowercase normaliser. SPEC-03 S03-AC-1 and PLAN-SPEC-03 line 343 make that choice on purpose, so it is not a finding.
  - `contact_chunks_vec` declares every filter path. `numDimensions` is overridden from `embed_dims` in `desired_definition`.
- **D14 guard**
  - `apply_indexes` reads both indexes and raises `DimensionMismatch` before any search-index write.
  - `read_vector_dims` is read-only and issues a single `$listSearchIndexes`.
- **P1-LEX, SEC-P3, SEC-UI:** not applicable. P03 has no query routing, no LLM output path and no UI.

## Findings

No violations found.

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|

## Verdict
PASS: no violations. Checked: code-review of the P03 owned paths: 2 index JSON files, 4 `adapters/mongo` modules, `bootstrap/indexes.py` and 8 `tests/integration/test_store_*.py` files. Rules covered: ARCH-01..08 (lint-imports, 10/10 kept), TEST-01, SEC-P2, SEC-INJ, SEC-SECRET, SEC-LEAK, D14 guard and owned-path discipline.

