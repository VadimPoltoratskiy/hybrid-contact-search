# ARCH-REVIEW P04b (code-review)

Mode: code-review, read-only. BASE_SHA `10ddf2225df67a4e20ccf3ab3716ba25c82e9534`.

## Scope

These changed or untracked files fall inside the P04b owned paths in `plans/PLAN-SPEC-04.md` (lines 803-815):

- `src/contact_search/adapters/mongo/pipelines.py`
- `src/contact_search/adapters/mongo/search_store.py`
- `src/contact_search/adapters/mongo/search_log.py`
- `src/contact_search/bootstrap/api.py`
- `tests/unit/adapters/test_pipelines.py`, `test_search_store.py`, `test_search_log.py`, `test_serve_entry.py`
- `tests/integration/test_search_pipelines.py`, `test_search_end_to_end.py`, `test_search_planted.py`, `test_access_control.py`

These files were left out because other phases in the same wave own them:

- P02b: `bootstrap/ingest.py`, `tests/integration/test_ingestion_idempotency.py`
- P06: `api/static/**`, `tests/unit/api/test_static.py`
- Neither phase: `verifications/*`

## Step 1: import-linter contracts

`uv run lint-imports --no-cache` returned "Contracts: 10 kept, 0 broken." ARCH-01 through ARCH-08 are all KEPT. That covers ARCH-04, which says adapters never import application code: `search_store`, `search_log` and `pipelines` import only `domain` and `pymongo`. It also covers ARCH-06, which says only bootstrap imports adapters and config: `bootstrap/api.py` is the composition root.

## Step 2: invariant checks

**SEC-P2 (scope)**
- `SecurityScope(` is not constructed anywhere outside `domain/security.py`.
- No `scope` parameter is optional or defaulted.
- Every `MongoSearchStore` method takes `scope: SecurityScope` with no default, matching `ports.SearchStore`.
- The scope sits inside the index for both search types:
  - `$search`: `security_compound_filter` puts `equals tenant_id` and `in agent_ids` into `compound.filter` (pipelines.py:68-73, 114-121).
  - `$vectorSearch`: `vector_filter` puts `tenant_id $eq` and `agent_ids $in` first in the `$and` list (pipelines.py:159-170).
- No `$match` stage appears in `adapters/mongo/`. The one grep hit is in a docstring.
- The `$project` stages after `$search` and `$vectorSearch` do not mention `tenant_id` or `agent_ids`.
- Hydration and chunk fetch use `hydrate_filter` and `chunk_fetch_filter`, both under the scope (D6).
- The store fails closed on an empty `visible_agent_ids` before building anything. The builders also raise `ValueError` rather than send an empty `in` list.

**`search_log` ownership:** the `search_id` lookups use `{"$eq": sid}`. The ownership check on `user_id` and `tenant_id` lives in `query/explain.py:53` and `query/feedback.py:26`, which are P04a files.

**SEC-P3 and SEC-INJ (operator injection)**
- All pipeline inputs are typed domain models (`LexicalQuery`, `VectorQuery`, `SecurityScope`).
- The only variable dict key is `location.field` (pipelines.py:143-146). It is typed `Literal["geohash6","geohash5","zip","city"]` in `domain/models.py:241`, so code picks it and it is safe.
- The only `**` spread is the constant `CHUNK_PROJECTION`.
- `src/contact_search` has no `$where`, `$function`, `$accumulator` or `$expr`. The one hit is planted synth injection text in `synth/lists.py`, which is outside this phase.
- `_ids()` keeps only `str` values before they go into `$in`.

**Vector filter paths:** every filtered path (`tenant_id`, `agent_ids`, `geohash5`, `geohash6`, `zip`, `city`, `features`, `event_date`) is declared as a filter field in `indexes/contact_chunks_vec.json`. `event_date` is filtered with tz-aware UTC datetimes, never strings.

**Projections (S04-AC-29):** `CONTACT_PROJECTION` and `CHUNK_PROJECTION` exclude `embedding`, `agent_ids`, `tenant_id`, `contact_ids`, `email` and `phone`. `CHUNK_PROJECTION` carries every `ChunkView` field.

**SEC-LEAK (error leakage)**
- `store_operation` turns every `PyMongoError` into `StoreError(operation)` or `StoreUnavailable(operation)` with `from None`. It does the same for `ValidationError` and `BadDocument`.
- Only the exception type name is logged, never the driver text.
- `bootstrap/api.py` prints only the registry path and `ConfigError` messages. By the P00 contract those name a setting or file, never a value.
- Nothing prints the URI, a token or the API key.

**SEC-SECRET:** no key patterns in `src` or `tests`.

**TEST-01 (hermetic unit tests)**
- `tests/unit` and `tests/fakes` have no `openai` or `langchain_openai` imports.
- The only `AsyncMongoClient` mention in `tests/unit/adapters/test_serve_entry.py` is a docstring. The client builder is monkeypatched in that file at lines 83 and 103.
- `test_s04_ac43_fake_provider_never_imports_langchain_openai` exists.
- All four integration modules set `pytestmark = [pytest.mark.integration, ...]`.
- They use `atlas_module_db_name`, or `e2e_db_name` for the planted module, plus `wait_until_searchable`. There is no sleep and no skip.

**Configuration (A02):** `SERVE_HOST="127.0.0.1"` and `SERVE_PORT=8000`. `Settings` is built inside `main`, and the Mongo client is created inside `_serve` (the running loop) and closed in `finally`.

**AC coverage:** collect-only found every test name the plan lists for P04b-T1 through T5, 95 tests in total. That includes `test_s04_ac1_`, `ac4_`, `ac5_`, `ac9_`, `ac10_`, `ac16_`, `ac19_`, `ac20_`, `ac22_`, `ac27_`, `ac28_`, `ac29_`, `ac36_` through `ac39_`, `ac42_`, `ac43_` and `ac45_`, plus `test_ac03_`, `ac05_`, `ac06_`, `ac07_`, `ac08_` and `ac13_`.

## Findings

None.

## Verdict
PASS: no violations. Checked: code-review of P04b owned files (pipelines.py, search_store.py, search_log.py, bootstrap/api.py, tests/unit/adapters/*, tests/integration/test_search_*.py, tests/integration/test_access_control.py); rule IDs ARCH-01..08 (lint-imports), SEC-P2, SEC-P3, SEC-INJ, SEC-SECRET, SEC-LEAK, TEST-01, P2/P6 projection and scope invariants.
