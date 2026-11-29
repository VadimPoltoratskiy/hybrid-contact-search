# ARCH-REVIEW P02b (code-review)

**Scope:** files changed since `BASE_SHA=10ddf2225df67a4e20ccf3ab3716ba25c82e9534` that fall inside the P02b owned paths in `plans/PLAN-SPEC-02.md`. `git diff --name-only` returned nothing (no tracked file changed), so every change is untracked. Two of the untracked files are in P02b's paths:
- `src/contact_search/bootstrap/ingest.py` (new)
- `tests/integration/test_ingestion_idempotency.py` (new)

The other untracked files are out of scope for this phase:
- P04b: `adapters/mongo/{pipelines,search_store,search_log}.py`, `bootstrap/api.py`, `tests/unit/adapters/**`, `tests/integration/test_search_*.py`, `tests/integration/test_access_control.py`.
- P06: `api/static/**`, `tests/unit/api/test_static.py`.
- `verifications/*` (verification reports).

## Step 1: contracts

`uv run lint-imports --no-cache` analysed 115 files and 492 dependencies. Result: `Contracts: 10 kept, 0 broken.`
- ARCH-01 through ARCH-08 are all KEPT.
- ARCH-03a keeps its 2 approved ignored imports.
- `bootstrap/ingest.py` imports `contact_search.config`, `contact_search.adapters.mongo.{client,contact_directory,ingest_store}` and `pymongo.errors`. All of these are allowed in `bootstrap`, the composition root.

## Step 2: checks

**ARCH-06 and the composition root (P02b-T1)**
- Nothing is built at import time. `Settings`, the models and the client are created inside `main` or `_run`.
- `create_client` runs inside the coroutine that `asyncio.run` drives. It is closed in the same loop by `await client.close()` in a `finally` block (`ingest.py:59-82`).
- The order matches the plan:
  1. `pipeline.parse_args` runs first. A `UsageError` exits 2 before any setting is loaded (`ingest.py:86-91`).
  2. A `ConfigError` from `load_settings` or `build_models` exits 2 before a client exists (`ingest.py:93-98`). `build_models` includes the gazetteer.
  3. A `StoreError` outside the run exits 1 with a code-only line. For `StoreUnavailable` the line is followed by `STORE_HINT` (`ingest.py:105-110`).
- The clock is fixed at `HCS_TODAY` 00:00Z when that is set, and is UTC now otherwise.
- `read_source` is `functools.partial(extract.read_window, settings.data_dir)`.
- Only the P00 `ConfigError` and `StoreError` classes and pymongo's `ConfigurationError`/`ValueError` (around URI parsing) are caught. There is no bare `except Exception`.

**SEC-LEAK and SEC-SECRET**
- `ingest.py` contains no `str(exc)` of a store error, no `repr`, no `traceback`, no `format_exc` and no `print`. The only grep hit is the module docstring (line 16).
- A malformed URI is re-raised as `ConfigError("invalid setting(s): HCS_MONGODB_URI") from None`. The output names the setting only and drops the cause chain.
- The secret-pattern grep finds nothing in `ingest.py`.
- The test file contains credential-shaped URIs (`hcsuser:hcssecret@badhost.invalid`, lines 726-728). They are deliberate fake inputs that let `test_s02_ac5_malformed_uri_exit_2_without_uri` assert that no fragment leaks, so they are not a secret.

**TEST-01 and the integration discipline**
- Neither file imports `openai` or `langchain_openai`.
- The test file sets `pytestmark = pytest.mark.integration`.
- The module fixtures use `pytest.MonkeyPatch.context()`. `_set_env` clears every `HCS_*` variable, removes `OPENAI_API_KEY` and forces the fake provider.
- The tests use throwaway databases (`atlas_module_db_name`, `atlas_db_name`), which `tests/conftest.py` drops at teardown. They never touch `hcs_fake` or `hcs_openai`.
- There is no `sleep`. The tests run no `$search` or `$vectorSearch`, so they need no `wait_until_searchable`.

**AC coverage**
`uv run pytest --collect-only -q -p no:cacheprovider -m integration tests/integration/test_ingestion_idempotency.py` collects 22 tests:
- AC-10, AC-11 and AC-12, for batch 1 and batch 2;
- S02-AC-6, -10, -18, -25, -29 (dimension mismatch and missing vector index), -30, -33 (unknown retry window, usage before settings, missing gazetteer), -34 and -36 (foreign and missing `embedding_model`);
- S02-AC-5 (store unreachable gives exit 1; a malformed URI gives exit 2 with no leak).

Every AC that P02b-T2 and P02b-T3 assign has a test whose name follows the `test_acNN_*` / `test_s0N_acK_*` convention.

**SEC-P2, SEC-P3, SEC-UI, P1-LEX, SEC-INJ**
Neither in-scope file defines a store method, an LLM-output path, a pipeline builder, UI code or a request route, so these rules have nothing to apply to in this phase. The new tests add checks of scope on ingested chunks: exactly one agent, the row's tenant, and links only to contacts in that tenant (`test_s02_ac25_*`, `test_s02_ac18_*`).

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| none | | | | | | |

## Verdict
PASS: no violations. Checked:
- **Mode:** code-review.
- **Files:** `src/contact_search/bootstrap/ingest.py` and `tests/integration/test_ingestion_idempotency.py`.
- **Rule IDs:** ARCH-01..08 (lint-imports, 10 of 10 kept), TEST-01, SEC-P2, SEC-P3, SEC-UI, P1-LEX, SEC-INJ, SEC-SECRET and SEC-LEAK.
- **P02b checks:** the P02b-T1 ordering, the narrow exception handling, client lifecycle in a single loop, and AC test coverage (22 integration tests collected).
