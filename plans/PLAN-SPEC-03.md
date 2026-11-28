# PLAN-SPEC-03: Store and indexes
Spec: specs/SPEC-03-store-and-indexes.md
Phases: P03
Execution mode: multi
Depends-on phases: P00, including a green `tests/integration/test_atlas_capabilities.py` (BLUEPRINT DAG "P00 + capability test")

## Goal
Commit the `contacts_search` and `contact_chunks_vec` definitions and apply them idempotently with
`hcs indexes apply [--wait]`. Make writes visible to search with `hcs indexes wait`, and seed
`contacts` from the synthetic CRM with `hcs seed contacts`. Give ingestion the Mongo side of the
D14 dimension guard and the embedding-model guard. Implement the store guarantees of the ingest
store and the contact directory. Prove with smoke queries on the real definitions that both search
types return hits, and that the expand step leaves lexical results unchanged (SPEC-03 G1-G7).

## Phase P03: Store and indexes (wave 1)

Owned paths (from the BLUEPRINT DAG row "P03 store + indexes", expanded):
- `src/contact_search/adapters/mongo/ingest_store.py`
- `src/contact_search/adapters/mongo/contact_directory.py`
- `src/contact_search/adapters/mongo/indexes.py`
- `src/contact_search/adapters/mongo/seed.py`
- `indexes/contacts_search.json`
- `indexes/contact_chunks_vec.json`
- `src/contact_search/bootstrap/indexes.py`
- **Offline (pure-logic) tests: default location `tests/integration/test_store_offline.py`**,
  marked `pytestmark = pytest.mark.integration`, inside the BLUEPRINT P03 ownership ("related
  integration tests"). It uses no Atlas fixture and opens no socket (fake clock, fake sleep,
  scripted probes and listers, a stub collection), so it runs without Docker:
  - definition diff, desired definition, the startup-probe retry state machine and the
    `wait_ready` state machine (T1, T2);
  - the pymongo error-mapping table of the store adapters (T3, T4);
  - the `parse_contacts` table test (T5).

  **Optional location, only if approved (Open question 2):** if the user approves the BLUEPRINT
  amendment adding `tests/unit/store/**` to the P03 row **before P03 starts**, the same tests,
  with the same names, go unmarked into `tests/unit/store/test_indexes.py`,
  `tests/unit/store/test_store_errors.py` and `tests/unit/store/test_seed.py` instead. No other
  plan claims `tests/unit/store/`, so ownership stays disjoint either way. The implementer checks
  the BLUEPRINT P03 row at phase start; without the amendment it never creates
  `tests/unit/store/`. Each "offline" test command below gives both forms, default first.
- `tests/integration/test_store_*.py`. This is an assumption: BLUEPRINT says "related integration
  tests". Every file here is marked `integration` (`pytestmark`). The concrete files are:
  - `tests/integration/test_store_offline.py` (default location of the offline tests, above)
  - `tests/integration/test_store_indexes.py`
  - `tests/integration/test_store_wait.py`
  - `tests/integration/test_store_ingest_store.py`
  - `tests/integration/test_store_contact_directory.py`
  - `tests/integration/test_store_seed.py`
  - `tests/integration/test_store_cli.py`
  - `tests/integration/test_store_smoke.py`

Not owned. Each of these is read or imported only, never edited:
- `pyproject.toml`, `uv.lock`
- `src/contact_search/cli.py`, `config.py`, `ports.py`
- every `__init__.py` (in particular `src/contact_search/adapters/mongo/__init__.py`)
- `src/contact_search/adapters/mongo/client.py` (P00: client factory and `wait_until_searchable`)
- `src/contact_search/domain/{models,contracts,normalize,geohash}.py`
- `src/contact_search/adapters/fake_models.py` (`HashingEmbedder`, used by the test fixtures)
- `tests/conftest.py`, `tests/fakes/**`, `docker-compose.yml`, `Makefile`

Concurrent phases in this wave share one working tree. Do not touch their paths:
- **P01 synth**: `src/contact_search/synth/**`, `src/contact_search/bootstrap/synth.py`,
  `tests/unit/synth/**`.
- **P02a ingestion (hermetic)**:
  - `src/contact_search/domain/{hashing,rules,extraction,entity_resolution}.py`
  - `src/contact_search/ingestion/**`
  - `tests/fakes/ingest/**`
  - `tests/unit/ingestion/**`
- **P04a query + API (hermetic)**:
  - `src/contact_search/domain/{filters,router,security,fusion,relaxation}.py`
  - `src/contact_search/query/**`
  - `src/contact_search/api/{app,auth,schemas,routes}.py`
  - `tests/fakes/search/**`
  - `tests/unit/query/**`
  - `tests/unit/api/**` (except `test_static.py`)

Layering for every P03 file:
- **`adapters/mongo/*`** imports only stdlib, `pymongo`/`bson`,
  `contact_search.domain.*`, `contact_search.ports`, `contact_search.adapters.mongo.client` and
  its P03 siblings (`indexes`, `ingest_store`).
  It never imports `config`, `bootstrap`, `ingestion`, `query` or `api` (ARCH-04, ARCH-06).
  Settings arrive as plain values (`dims`, `db_name`, paths).
- **Error contract (PLAN-00 "Shared contracts": "store adapters raise `StoreError` or
  `StoreUnavailable`").** The two port adapters, `MongoIngestStore` and `MongoContactDirectory`,
  never let a pymongo exception escape, because `ingestion` cannot import pymongo (ARCH-03) and
  so cannot catch one. P02b's `bootstrap/ingest` relies on this to exit 1 with the docker hint
  (PLAN-SPEC-02 P02a-T10 step 6, P02b-T1 step 10, Open question 11). The mapping lives in one
  async context manager, `store_errors()`, in `ingest_store.py`, which `contact_directory.py`
  imports:
  - `ConnectionFailure`, `ServerSelectionTimeoutError`, `AutoReconnect` (and their subclasses,
    `NetworkTimeout` included) become `StoreUnavailable("mongo store unavailable")`;
  - every other `PyMongoError` becomes `StoreError("mongo store error: <ExceptionTypeName>")`;
  - both are raised `from None`, so the pymongo message (which names `host:port`, the cloud host
    under the ADR-008 fallback) is neither in the message nor in the printed exception chain.
    Only the exception type name is logged.

  `BulkWriteError` inside `write_document_chunks` is handled per document **before** this
  mapping (S03-AC-19). The `indexes.py` / `seed.py` functions used only by `bootstrap/indexes.py`
  keep their own exceptions (`SearchServiceUnavailable` and so on, T1-T6).
- **`bootstrap/indexes.py`** is the only P03 module that imports `config` and wires adapters
  (ARCH-06). It builds `Settings` inside a function and never at module import.
- **`indexes/*.json`** is data. It holds only the definition body (`mappings` / `fields`). The
  index name is the file stem. The type and target collection are fixed in `indexes.py`.

Fixed values. These are module constants in `adapters/mongo/indexes.py`, not settings, and no flag
overrides them (S03-Q8):
- `APPLY_WAIT_S = 120`
- `SEARCHABLE_WAIT_S = 30` (per index and tenant)
- `STARTUP_RETRY_S = 30`
- `VECTOR_CANDIDATE_CEILING = 10000`

Internal functions take these as keyword parameters with these defaults, so tests can shorten them.
`bootstrap` always passes the constants.

### P03-T1: Index definitions, managed collections, idempotent apply, dimension refusal, startup retry
- Action:
  - **Index files.** Write `indexes/contacts_search.json` and `indexes/contact_chunks_vec.json`
    exactly as in SPEC-03 Contracts:
    - `contacts_search`: 9 mappings and `dynamic: false`. `email` is the only field with
      `"normalizer": "lowercase"`; `city` has no normaliser.
    - `contact_chunks_vec`: 1 vector field with a placeholder `numDimensions`, plus 11 filter
      paths.
  - **`adapters/mongo/indexes.py`** (adapter layer, ARCH-04) provides:
    - `MANAGED_SEARCH_INDEXES`: an ordered tuple of `(collection, index_name, kind)`, with
      `("contacts", "contacts_search", "search")` first and then
      `("contact_chunks", "contact_chunks_vec", "vectorSearch")`.
    - `MANAGED_COLLECTIONS = ("contacts", "contact_chunks", "ingest_state", "dead_letter", "search_log")`
      and `SECONDARY_INDEXES`: explicitly named `IndexModel`s per collection, exactly the SPEC-03
      "Secondary indexes" table:
      - `contacts`:
        - `contact_id` unique;
        - (`tenant_id`, `email`);
        - (`tenant_id`, `phone`);
        - (`tenant_id`, `geohash6`).
      - `contact_chunks`:
        - `chunk_id` unique;
        - (`doc_id`, `ordinal`).
      - `dead_letter`:
        - (`run_id`, `stage`, `doc_id`), unique, with
          `partialFilterExpression={"doc_id": {"$type": "string"}}`;
        - `run_id`.
      - `search_log`: `search_id` unique.
      - `ingest_state`: relies on its default `_id`.
    - `load_definitions(directory: Path) -> dict[str, dict[str, Any]]`: reads the two JSON files.
    - `desired_definition(name, base, *, dims) -> dict`: a deep copy with the vector
      `numDimensions` set to `dims` (S03-AC-2).
    - `definitions_match(desired, latest) -> bool`. For `search`, `dynamic` is equal, the set of
      top-level field names is equal, and each desired field (recursively for `document`) is a
      key-subset of the server's field. For `vectorSearch`, fields are compared as lists sorted by
      `path`: the set of paths is equal and each desired field is a key-subset of the server's
      field. Defaults the server adds are therefore ignored (S03-AC-4), and an extra or missing
      field counts as a difference (S03-AC-1, S03-AC-5).
    - `vector_dims(latest) -> int | None`: reads `numDimensions` from the server's
      `latestDefinition`. A missing field counts as a mismatch.
    - `async ensure_collections(db)`: creates each missing collection, tolerating
      `CollectionInvalid`, then runs `create_indexes(SECONDARY_INDEXES[coll])` for each collection.
      Unmanaged collections and indexes are never touched. It is called once, with **no retry**,
      only by the `apply` flow (T6) and by `seed_contacts` (T5), never by the probe or by `wait`.
      An `OperationFailure` from it, `IndexOptionsConflict` (85) and `IndexKeySpecsConflict` (86)
      included, propagates unchanged.
    - `async probe_search_service(db) -> None`: **read-only**. It runs `list_collection_names()`
      for the managed collections, then `list_search_indexes()` on each managed search-index
      collection that exists (`contacts`, `contact_chunks`), draining the cursor. A missing
      collection is skipped, never created; `NamespaceNotFound` (26) from a race counts as
      missing. It issues no `create`, `createIndexes`, `createSearchIndexes`, `updateSearchIndex`
      or write command.
    - `RETRYABLE_STARTUP_CODES`: a module constant `frozenset` of the `OperationFailure` codes that
      mean "mongot or the server is not ready yet": 6 `HostUnreachable`, 7 `HostNotFound`,
      89 `NetworkTimeout`, 91 `ShutdownInProgress`, 189 `PrimarySteppedDown`, 10107
      `NotWritablePrimary`, 11600 `InterruptedAtShutdown`, 11602
      `InterruptedDueToReplStateChange`, 13436 `NotPrimaryOrSecondary`, plus the mongot-not-ready
      code(s) found by the capture step below. It never contains 85 or 86, and a test asserts
      that.
    - **Mongot-not-ready capture step (deterministic, done once by the T1 implementer).** PLAN-00
      schedules no capability test for this code (R12 asks for one). If the INSIGHTS `foundation`
      section or ADR-008 already records it (R12 delivered), use that value. Otherwise:
      1. `docker compose restart` the atlas-local service, and immediately run a throwaway
         `uv run python -c` loop (no file written) that sends `$listSearchIndexes` on an
         existing collection every 100 ms for up to 60 s, printing `code`, `codeName` and the
         first 80 characters of `errmsg` for each distinct `OperationFailure`, until the command
         succeeds.
      2. Add every distinct observed code to `RETRYABLE_STARTUP_CODES`, with a comment giving the
         image digest and the date. Never add 85 or 86, and never add a code that also means a
         malformed request (2 `BadValue`, 9 `FailedToParse`, 40324 unknown stage). If such a code
         is observed, record it in the handback as a risk and do not add it.
      3. If only network errors were observed, or the command blocked until ready, record "no
         OperationFailure observed" and leave the set as listed.
      4. Put the observations (code, codeName, message prefix, image digest) in the P03 handback
         so the main session can copy them into INSIGHTS `foundation`. Then run
         `hcs indexes wait` once, since mongot rebuilds after a restart (PLAN-00 Open question 5).

      `test_s03_ac9_index_conflict_not_retried` keeps guarding 85/86 whatever is added.
    - `async wait_for_search_service(db, *, retry_s=STARTUP_RETRY_S, sleep=asyncio.sleep, clock=time.monotonic, probe=probe_search_service)`:
      calls `probe(db)` and retries with exponential backoff (0.5 s, capped at 5 s) only on
      `ConnectionFailure`, `ServerSelectionTimeoutError`, `AutoReconnect` (pymongo's network
      errors) and `OperationFailure` whose `code` is in `RETRYABLE_STARTUP_CODES`. Any other
      exception, a non-retryable `OperationFailure` included, propagates at once, unwrapped and
      never mapped to `SearchServiceUnavailable`. When `retry_s` runs out it raises
      `SearchServiceUnavailable` (S03-AC-9).
    - `async apply_indexes(db, definitions, *, dims, db_name) -> list[tuple[str, str, Literal["created","updated","unchanged"]]]`:
      1. Lists both managed indexes.
      2. If an existing `contact_chunks_vec` has `vector_dims != dims`, raises
         `DimensionMismatch(index_dims, configured_dims, db_name)` **before any search-index
         create or update** (S03-AC-6).
      3. Otherwise, per index in order:
         - missing: `create_search_index(SearchIndexModel(definition=..., name=..., type=kind))`,
           giving `created`;
         - `definitions_match`: `unchanged`, with no update call;
         - otherwise, for `contacts_search` (type `search`): `update_search_index(name, definition)`
           in place, giving `updated` (S03-AC-3, S03-AC-4, S03-AC-5);
         - otherwise, for `contact_chunks_vec` (type `vectorSearch`): drop and recreate under
           the same name, giving `updated`. atlas-local 8.0.38 rejects `update_search_index`
           on a `vectorSearch` index (ADR-008 "Decision update (2026-11-29)"). The steps are:
           1. `drop_search_index(name)`;
           2. poll `list_search_indexes(name)` until the name is gone (at most `APPLY_WAIT_S`;
              on timeout, raise `IndexNotReady` naming the index and its last status);
           3. `create_search_index(SearchIndexModel(definition=..., name=..., type="vectorSearch"))`.

           Waiting until the recreated index is queryable is `wait_ready(desired=...)` (T2),
           which `apply --wait` always runs. This path is reached only after the step 2
           dimension check has passed, so a `numDimensions` change is never recreated (D14).
      4. Create race: if create raises `OperationFailure` because the index already exists, it
         re-lists and reports `unchanged` or `updated`, never an error.
      5. It calls `drop_search_index` only in the `contact_chunks_vec` definition-change branch
         above: never for `contacts_search`, never on a dimension mismatch, and never for an
         unchanged index. It never touches documents or unmanaged indexes.
    - `async read_vector_dims(db) -> int | None`: returns `None` when the collection or the index is
      missing. `ingest_store` reuses it (T3).
    - Exceptions: `DimensionMismatch`, `SearchServiceUnavailable` and `IndexNotReady` (used in T2).
      Each carries named fields and a `message()` that never contains the URI.
- Owned paths:
  - `indexes/contacts_search.json`
  - `indexes/contact_chunks_vec.json`
  - `src/contact_search/adapters/mongo/indexes.py`
  - `tests/integration/test_store_offline.py` (the definition and retry parts; or
    `tests/unit/store/test_indexes.py` only if Open question 2 is approved, see "Owned paths")
  - `tests/integration/test_store_indexes.py`
- Depends-on: none (phase start; requires P00 merged and the capability test green).
- Skills: mongodb-atlas-search, python-architecture, security.
- Acceptance:
  - **S03-AC-1**: after `apply_indexes` on a fresh test DB, the listed `contacts_search`
    `latestDefinition.mappings` has `dynamic: false` and exactly the 9 field names, with these
    types:
    - `first_name`, `last_name`: `string`;
    - `email`: `token` with `lowercase`;
    - `phone`, `tenant_id`, `agent_ids`, `zip`, `city`: `token`;
    - `address.location`: `geo`.

    Test: `test_s03_ac1_contacts_search_mappings_exact`.
  - **S03-AC-2**: in two fresh DBs, applying with `dims=512` and with `dims=256` gives a vector
    field on `embedding` with `cosine` and that `numDimensions`, plus exactly the 11 filter paths.
    Tests:
    - `test_s03_ac2_vector_dims_from_setting[512|256]`;
    - offline `test_s03_ac2_desired_definition_sets_dims`.
  - **S03-AC-3**: on a dropped DB, the 5 collections exist afterwards and every `SECONDARY_INDEXES`
    name is present (the `dead_letter` partial unique index included). The result is
    `[("contacts","contacts_search","created"), ("contact_chunks","contact_chunks_vec","created")]`
    in that order. Test: `test_s03_ac3_fresh_db_creates_collections_and_indexes`.
  - **S03-AC-4**: a second apply returns `unchanged` twice. A pymongo `CommandListener` records no
    `updateSearchIndex` or `createSearchIndexes` command. Tests:
    - `test_s03_ac4_second_apply_unchanged_no_update`;
    - offline `test_s03_ac4_definitions_match_ignores_server_defaults`, with a `latestDefinition`
      that carries extra analyzer keys.
  - **S03-AC-5**: the test does the following.
    1. Seeds 3 contacts and 2 chunks.
    2. Creates an unmanaged search index `unmanaged_probe` on `contacts`.
    3. Applies with a desired vec definition that has an extra filter path (`beds`).

    Expected (definition change applied idempotently; vector: drop and recreate, ADR-008
    "Decision update (2026-11-29)"):
    - the vec index reports `updated`, and after `wait_ready(desired=...)` it is `READY` and
      `queryable` with `beds` in `latestDefinition` and `numDimensions` unchanged;
    - a `$vectorSearch` with a `beds` filter returns the matching seeded chunk after
      `wait_until_searchable`;
    - a `CommandListener` records `dropSearchIndex` then `createSearchIndexes` for
      `contact_chunks_vec` and no `updateSearchIndex` for it. It records no
      `updateSearchIndex`, `dropSearchIndex` or `createSearchIndexes` on `contacts`, so
      `contacts_search` and `unmanaged_probe` are untouched;
    - document counts, secondary index names and `unmanaged_probe` are unchanged;
    - a second apply with the same desired definitions reports `unchanged` twice and issues
      no drop, create or update.

    A second case changes the `contacts_search` desired definition (an extra token field).
    That index reports `updated` through one `updateSearchIndex` command, no
    `dropSearchIndex` is recorded, and it reaches `READY` with the new field.

    Tests:
    - `test_s03_ac5_vector_definition_change_drop_recreated`;
    - `test_s03_ac5_search_definition_change_updated_in_place`;
    - offline `test_s03_ac5_definitions_match_detects_extra_and_missing_field`;
    - offline `test_s03_ac5_vector_change_drops_then_creates_after_gone`: a scripted collection
      lists the old index twice after the drop and then nothing. The test asserts the call
      order drop, list until gone, then create, and that `update_search_index` is never called.
  - **S03-AC-6**: with an existing 512 index, `apply_indexes(dims=256)` raises `DimensionMismatch`.
    Its message names `512`, `256`, the test `HCS_DB` name, and "separate database" or
    "DESIGN 7.5". The listed index still reports 512, and `contacts_search` gets no update
    command. Test: `test_s03_ac6_dimension_change_refused_index_untouched`.
  - **S03-AC-9** (adapter part): `wait_for_search_service` against
    `mongodb://127.0.0.1:1/?directConnection=true` raises `SearchServiceUnavailable` after
    ≥ 29 s and < 45 s. The client is built with `serverSelectionTimeoutMS=2000` per attempt.
    Tests:
    - `test_s03_ac9_unreachable_retries_then_fails`;
    - offline `test_s03_ac9_retry_backoff_on_operation_failure`, parametrised over every code in
      `RETRYABLE_STARTUP_CODES` (so a captured mongot-not-ready code is covered), which uses a
      scripted probe that raises that `OperationFailure` 3 times and then succeeds, with an
      injected fake clock and sleep;
    - offline `test_s03_ac9_index_conflict_not_retried`: a scripted probe raising
      `OperationFailure(code=85)` (and, parametrised, `86`) makes `wait_for_search_service` raise
      that `OperationFailure` on the first call. The probe is called once, `sleep` is never
      called, and the error is not a `SearchServiceUnavailable`. It also asserts
      `{85, 86}.isdisjoint(RETRYABLE_STARTUP_CODES)`;
    - `test_s03_ac9_probe_is_read_only`: on a fresh, empty test DB, with a `CommandListener`,
      `wait_for_search_service` returns, `list_collection_names()` is still empty afterwards,
      and the listener records no `create`, `createIndexes`, `createSearchIndexes`,
      `updateSearchIndex`, `insert`, `update` or `delete` command.
- Test command:
  - Offline, default: `uv run pytest -q -m integration tests/integration/test_store_offline.py -k "s03_ac2 or s03_ac4 or s03_ac5 or s03_ac9"`
    (no Docker needed). Only if Open question 2 is approved: `uv run pytest -q tests/unit/store -k "s03_ac2 or s03_ac4 or s03_ac5 or s03_ac9"`.
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py -k "s03_ac1 or s03_ac2 or s03_ac3 or s03_ac4 or s03_ac5 or s03_ac6 or s03_ac9"`
- Known gotchas:
  - Connect with `?directConnection=true`. `list_search_indexes` and `aggregate` are coroutines
    that return cursors: `await (await coll.list_search_indexes(name)).to_list()`.
  - The server adds defaults to `latestDefinition`. An equality compare would update on every run
    (P5). An "is a subset" compare would miss an extra server field, so compare field-name sets
    too.
  - Creating a search index on a missing collection may fail, so `ensure_collections` runs first.
  - mongot can come up after mongod passes its healthcheck, hence the 30 s retry.
  - The AC-9 integration tests use a closed port, so they only exercise network errors. Nothing
    but the capture step (or R12) proves the mongot-not-ready `OperationFailure` code is in
    `RETRYABLE_STARTUP_CODES`; if it is missing, `apply` / `wait` on a cold container fail at
    once instead of retrying for 30 s. Do not skip the capture step.
  - Retry only the read-only startup probe, and only on network errors and
    `RETRYABLE_STARTUP_CODES`. A blanket `except OperationFailure` would retry an index conflict
    for 30 s and then blame Docker (P4). A rejected definition at create or update time and a
    secondary-index conflict from `ensure_collections` are real errors and are never retried.
  - On a fresh DB the first probe finds no collection, so it only proves mongod is reachable. The
    `apply` flow therefore probes again after `ensure_collections`, against the now-existing
    collections, within the same 30 s budget (T6).
  - `partialFilterExpression` does not support `$ne: null`. Use `{"$type": "string"}`.
  - Give every secondary index an explicit `name`. Re-creating with the same keys and other options
    raises `IndexOptionsConflict` (85) or `IndexKeySpecsConflict` (86). Surface that as an error
    and never drop the index.
  - Do not copy the skill's `city` lowercase normaliser. SPEC-03 deliberately leaves `city`
    without one.
  - Never silently re-create on a dimension change (D14). The vec dims pre-check runs before
    either search index is created or updated.
  - Test databases are named `hcs_test_<uuid8>` and dropped at teardown, never `hcs_fake` or
    `hcs_openai` (SPEC-03 Actors table). Never put `sleep` in tests.

### P03-T2: Wait until queryable and READY, and the per-tenant search-visibility wait
- Action: in `adapters/mongo/indexes.py` (adapter), add:
  - `async wait_ready(coll, name, *, desired=None, timeout_s=APPLY_WAIT_S, poll_s=1.0, sleep=asyncio.sleep, clock=time.monotonic) -> float`.
    - It polls `list_search_indexes(name)` and returns the elapsed seconds once
      `queryable is True` and `status == "READY"`. When `desired` is given, it also requires
      `definitions_match(desired, latestDefinition)`, so a just-updated index that still shows
      the old READY definition is not accepted (S03-AC-7).
    - On `status == "FAILED"` it raises `IndexNotReady(name, "FAILED", message)` at once.
    - On timeout it raises `IndexNotReady(name, last_status, last_message)`. A missing index, or
      a missing collection (`NamespaceNotFound`, 26), reports status `MISSING` (S03-AC-8). It
      never creates the collection.
  - `async wait_searchable(db, *, dims, timeout_s=SEARCHABLE_WAIT_S, candidate_ceiling=VECTOR_CANDIDATE_CEILING) -> list[SearchableLine]`.
    1. Collects the tenants as the sorted union of `distinct("tenant_id")` over `contacts` and
       `contact_chunks`.
    2. For each managed index and each tenant, sets `expected = count_documents({"tenant_id": t})`.
    3. If `expected <= candidate_ceiling`, it delegates to the P00 helper
       `adapters.mongo.client.wait_until_searchable(coll, kind=..., index=..., tenant_id=t, expected=expected, dims=dims, timeout_s=timeout_s)`.
       Otherwise it runs the content probe: take the embeddings of the 5 most recently inserted
       chunks of that tenant (`sort _id desc`) and require each `chunk_id` in the top results of
       a tenant-filtered `$vectorSearch`.
    4. It returns `(collection, index, tenant, observed, expected)` rows, `0/0` included.
    5. On timeout it raises `NotSearchable(index, tenant, expected, observed)` (S03-AC-10).
  - Probe dims come from `read_vector_dims(db)`, the server value, and not from config. A
    mismatched config therefore cannot produce a malformed probe.
- Owned paths:
  - `src/contact_search/adapters/mongo/indexes.py`
  - `tests/integration/test_store_wait.py`
  - `tests/integration/test_store_offline.py` (the wait state-machine part; or
    `tests/unit/store/test_indexes.py` only if Open question 2 is approved)
- Depends-on: P03-T1.
- Skills: mongodb-atlas-search, python-architecture.
- Acceptance:
  - **S03-AC-7**: after `apply_indexes` on a fresh DB, `wait_ready` returns a non-negative elapsed
    value for both indexes, and the listing then shows `queryable: true`, `status: "READY"`.
    After an `updated` apply, `wait_ready(desired=...)` returns only once `latestDefinition`
    contains the new field. Tests:
    - `test_s03_ac7_wait_ready_after_create`;
    - `test_s03_ac7_wait_ready_after_update_waits_for_new_definition`.
  - **S03-AC-8**:
    - `wait_ready` on a never-created index name with `timeout_s=1` raises `IndexNotReady` naming
      the index and status `MISSING`;
    - offline, a scripted lister returns `BUILDING` then `FAILED` with message `"bad mapping"`,
      and `IndexNotReady` is raised immediately, carrying `FAILED` and `"bad mapping"`;
    - a scripted lister stuck at `PENDING` with a fake clock times out at exactly `timeout_s`
      with last status `PENDING`.

    Tests:
    - `test_s03_ac8_missing_index_times_out_with_status`;
    - offline `test_s03_ac8_failed_raises_immediately_with_server_message`;
    - offline `test_s03_ac8_stuck_pending_times_out_at_120s`.
  - **S03-AC-10**: in a fresh DB with indexes applied, the test inserts contacts and chunks for 2
    tenants (HashingEmbedder vectors), replaces one chunk and deletes one contact. Expected:
    - `wait_searchable` converges and returns rows whose observed count equals the
      `count_documents` value per tenant and index;
    - a tenant that has contacts and no chunks yields a `0/0` vec row;
    - with `timeout_s=1` and a doctored `expected` (the helper called with expected + 1), it
      raises `NotSearchable` naming index, tenant, expected and observed;
    - the content-probe branch is exercised with `candidate_ceiling=3` and 6 chunks.

    Tests:
    - `test_s03_ac10_visibility_converges_after_insert_replace_delete`;
    - `test_s03_ac10_empty_tenant_prints_zero_of_zero`;
    - `test_s03_ac10_timeout_names_index_tenant_counts`;
    - `test_s03_ac10_probe_branch_above_candidate_ceiling`.
- Test command:
  - Offline, default: `uv run pytest -q -m integration tests/integration/test_store_offline.py -k "s03_ac7 or s03_ac8"`
    (no Docker needed). Only if Open question 2 is approved: `uv run pytest -q tests/unit/store -k "s03_ac7 or s03_ac8"`.
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_wait.py -k "s03_ac7 or s03_ac8 or s03_ac10"`
- Known gotchas:
  - After `update_search_index` on `contacts_search`, the old definition stays queryable while
    the new one builds. Wait for `READY` and the new `latestDefinition`, not only `queryable`.
    `contact_chunks_vec` is dropped and recreated on a definition change (ADR-008 "Decision
    update (2026-11-29)"), so it cannot be queried until `READY` again. `wait_ready` keeps
    polling while the index is briefly `PENDING`, and reports `MISSING` only on timeout.
  - mongot lag is the main source of flaky tests. Always use the helper and never a fixed sleep.
  - Cosine similarity cannot index zero-magnitude vectors, and such chunks never become
    searchable. Fixtures must use HashingEmbedder vectors on non-empty text, never `[0.0]*dims`.
  - `numCandidates` must satisfy `limit <= numCandidates <= 10000`. Clamp it.
  - `count.total` exactness on atlas-local is a [verify P00] item. Read the `foundation` section
    of `docs/INSIGHTS.md` and ADR-008 for the recorded outcome before relying on it.
  - The client belongs to its event loop. Module-scoped async fixtures need
    `@pytest_asyncio.fixture(scope="module", loop_scope="module")`, with tests marked
    `@pytest.mark.asyncio(loop_scope="module")`.

### P03-T3: Mongo ingest store (`IngestStore` port) including the guard reads
- Action: write `adapters/mongo/ingest_store.py`, class `MongoIngestStore(db, *, embed_dims: int)`.
  It implements the P00 `ports.IngestStore` Protocol exactly as PLAN-00 "Shared contracts" fixes
  it (PLAN-00 `ports.py` is binding; R1/R3 below are superseded). `mypy src` must accept
  `MongoIngestStore` wherever an `IngestStore` is expected. It speaks only domain types (ARCH-02
  and ARCH-04). P00 collections are tuples (`DocumentChunks.chunks`, `ChunkDocument.agent_ids`,
  `links`, `contact_ids`, `features`, `embedding`); lists are accepted on input. Every method runs
  inside `store_errors()` (see "Error contract" above). It provides this behaviour:
  - **Chunk writes** (S03-AC-17, S03-AC-18, S03-AC-19):
    `write_document_chunks(docs: Sequence[DocumentChunks]) -> list[DocWriteResult]`, one result
    per input document, in input order, `DocWriteResult(doc_id, ok, chunks_written,
    chunks_deleted, reason)`. It never raises for one document; only `StoreUnavailable` /
    `StoreError` for the whole call.
    1. It re-validates each document's chunks defensively, because a caller can bypass pydantic
       with `model_construct`:
       - `chunk.doc_id == doc.doc_id` and `chunk_id == f"{doc_id}:{ordinal}"`;
       - `event_date` is a tz-aware `datetime`;
       - `agent_ids` is a non-empty `tuple` or `list` of `str`;
       - `len(embedding) == embed_dims`;
       - every chunk's `tenant_id` equals `doc.tenant_id`.

       A document that fails gives `DocWriteResult(ok=False, reason="invalid_chunk",
       chunks_written=0, chunks_deleted=0)` and gets no write.
    2. Serialisation: `chunk.model_dump(by_alias=True)` with every tuple converted to a `list`,
       and no `_id` key.
    3. Replacements: one `ReplaceOne({"chunk_id": id}, doc, upsert=True)` per chunk of every valid
       document, in a single `bulk_write(ops, ordered=False)`. It maps each
       `BulkWriteError.details["writeErrors"][i]["index"]` back to its op and then to its
       `doc_id`. A failed op with code 11000 (a concurrent upsert on the unique key) is retried
       once on its own; any other code, or a second failure, marks that document
       `ok=False, reason="write_error"`. `chunks_written` per document is the number of its
       replace ops not in `writeErrors` (upserted, modified or matched-unchanged).
    4. Shrink-delete, only for documents whose replacements all succeeded: one
       `delete_many({"doc_id": doc_id, "ordinal": {"$gte": n}})` per document, run after the
       bulk, whose `deleted_count` is that document's `chunks_deleted`. A non-connection
       `PyMongoError` here marks that document `write_error`; a connection error raises
       `StoreUnavailable` for the call. Running the deletes after the replacements gives a
       per-document count (the bulk only reports an aggregate `deleted_count`) and never deletes
       the tail of a document whose new chunks were not written.
  - **Document state** (S03-AC-20). `get_doc_states(doc_ids) -> dict[str, DocState]` reads
    `_id: "doc:<doc_id>"`, `kind: "doc"`; an unknown `doc_id` is an absent key.
    `commit_doc_states(states)` is an upsert per state, by `_id`, with `$set` of `doc_id`,
    `tenant_id`, `content_hash` and `last_run_id` (the run id comes from `DocState`).
  - **Watermarks** (S03-AC-20). `get_watermarks() -> dict[str, datetime]` returns one entry per
    stored `kind: "watermark"` document, keyed by `source`; a source without a watermark is an
    absent key (never a `None` value). `set_watermark(source, value, run_id)` writes
    `{_id: "watermark:<source>", kind, source, watermark, last_run_id}` with a `$set` upsert.
    Monotonicity stays the pipeline's rule (S02-AC-3).
  - **Runs** (S03-AC-20):
    - recording inserts `{_id: "run:<run_id>", kind: "run", run_id, retry_of, run_upper_bound, windows: {source: {from, to}}}`,
      where `from` may be `null`;
    - reading by `run_id` returns `RunRecord | None`;
    - `latest_run_id()` finds `kind: "run"` sorted by `run_id` descending, limit 1, which works
      because the `run-` + 6-digit format is zero-padded.
  - **Dead letters**:
    - appending a record with a non-null `doc_id` is a `ReplaceOne` upsert on
      (`run_id`, `stage`, `doc_id`);
    - a record with a null `doc_id` is `insert_one`, never collapsed;
    - the stored fields are exactly `run_id`, `stage`, `doc_id`, `reason`, `at`;
    - `count_dead_letters(run_id)`.
  - **Guard reads** (S03-AC-11, S03-AC-12, S03-AC-25):
    - `vector_index_dimensions() -> int | None` delegates to `indexes.read_vector_dims`, and is
      `None` when the index or collection is missing (S02-AC-29 "missing" case).
    - `find_foreign_embedding_model(expected: str) -> str | None` runs `find_one`:

      ```python
      find_one({"embedding_model": {"$ne": expected}}, projection={"_id": 0, "embedding_model": 1})
      ```

      `$ne` also matches a missing field. It returns the stored string, sanitised: control
      characters are stripped and the value is truncated to 120 characters. It returns
      `"<missing>"` when the field is absent or not a `str`, and `None` when every stored chunk
      matches or the collection is empty.
    - Both reads issue only read commands, touch only `contact_chunks`, and never write.
  - **Digest read** for SPEC-02 Contracts 10: `iter_chunks() -> AsyncIterator[ChunkDocument]`
    (a plain `def` returning an async generator, as the P00 Protocol declares) yields every
    `contact_chunks` document sorted by `chunk_id`, without `_id`, as
    `ChunkDocument.model_validate(doc)`. The cursor loop also runs inside `store_errors()`.
  - The store never interpolates a value into a key, path or operator. Every filter is an equality
    filter, or `$in` of validated `str` values on a fixed field (security skill A05).
- Owned paths:
  - `src/contact_search/adapters/mongo/ingest_store.py`
  - `tests/integration/test_store_ingest_store.py`
  - `tests/integration/test_store_offline.py` (the error-mapping table; or
    `tests/unit/store/test_store_errors.py` only if Open question 2 is approved)
- Depends-on: P03-T1 (secondary indexes, `read_vector_dims`).
- Skills: mongodb-atlas-search, python-architecture, security.
- Acceptance:
  - **S03-AC-11**: with a `CommandListener` attached to a fresh client, calling
    `vector_index_dimensions()` and then `find_foreign_embedding_model(...)` issues as its first
    command an `aggregate` whose first stage is `$listSearchIndexes` on `contact_chunks`. No
    command touches any other collection, and none is `insert`, `update`, `delete`,
    `findAndModify` or `createIndexes`. The returned dims equal the server value (512). On a DB
    without the vec index or without `contact_chunks`, it returns `None`. With the client built
    by `create_client("mongodb://127.0.0.1:1/?directConnection=true", server_selection_timeout_ms=200)`,
    `vector_index_dimensions()`, `find_foreign_embedding_model(...)`, `get_watermarks()` and
    `write_document_chunks([<one valid DocumentChunks>])` each raise `StoreUnavailable` (not a pymongo exception) within
    5 s. `str(exc)` and `"".join(traceback.format_exception(exc))` contain neither `127.0.0.1`
    nor `:1`, and `exc.__cause__ is None`. Offline, a table test drives `store_errors()` with
    `ServerSelectionTimeoutError`, `AutoReconnect`, `NetworkTimeout` and `ConnectionFailure`
    (each to `StoreUnavailable`) and `OperationFailure(code=2)`, `WriteError` and
    `DuplicateKeyError` (each to `StoreError` but not `StoreUnavailable`), with messages that
    carry no part of the pymongo message. Tests:
    - `test_s03_ac11_dims_read_first_and_read_only`;
    - `test_s03_ac11_missing_index_returns_none`;
    - `test_s03_ac11_unreachable_raises_store_unavailable`;
    - offline `test_s03_ac11_pymongo_errors_map_to_store_errors`.
  - **S03-AC-12** (store side): against a 512 index with `embed_dims=256` configured,
    `vector_index_dimensions()` returns `512`. This is the value the ingest guard compares and
    names. Collection counts and the full `ingest_state` contents are byte-equal before and after
    the guard reads, and the listener records zero write commands. Status at the P03 gate:
    **store side complete at P03; end to end (exit 2, nothing written) verified at the P02b gate**
    (Open question 1). Test: `test_s03_ac12_mismatch_visible_and_nothing_written`.
  - **S03-AC-17**:
    - upserting the same chunk twice leaves exactly 1 document with that `chunk_id`;
    - `_id` is unchanged after the second upsert;
    - a direct `insert_one` of a second document with the same `chunk_id` raises
      `DuplicateKeyError`.

    Test: `test_s03_ac17_one_document_per_chunk_id`.
  - **S03-AC-18**: the test writes 3 chunks for `doc A` and 2 for `doc B`, then 1 chunk for
    `doc A`. Only `A:0` remains for A, and B's 2 chunks are byte-equal to before. The second
    call returns `[DocWriteResult(doc_id="A", ok=True, chunks_written=1, chunks_deleted=2, reason=None)]`.
    Test: `test_s03_ac18_shrink_deletes_high_ordinals_only`.
  - **S03-AC-19**: a batch of 4 documents is sent:
    - one has a string `event_date`;
    - one has a non-list `agent_ids` (a bare `str`);
    - one has a wrong-length embedding (a typed `ChunkDocument` with 256 floats against
      `embed_dims=512`);
    - one is valid.

    The first two are built with `ChunkDocument.model_construct(...)` (and the `DocumentChunks`
    holding them with `DocumentChunks.model_construct(...)`), because typed `ChunkDocument`
    input otherwise rejects or coerces those values. The result is 4 `DocWriteResult`s in input
    order: the first three `ok=False, reason="invalid_chunk", chunks_written=0`, the valid one
    `ok=True`, and only the valid document's chunks are stored.

    A separate case forces a real per-op server error, test-only, without touching the managed
    indexes: the test runs `db.command("collMod", "contact_chunks", validator={"$jsonSchema": {"properties": {"doc_id": {"not": {"enum": ["doc_bad"]}}}}}, validationLevel="strict", validationAction="error")`
    on its isolated test DB, then sends a batch of `doc_bad` and `doc_good`. Expected: `doc_bad`
    gives `ok=False, reason="write_error"` (server code 121 `DocumentValidationFailure`, not
    retried), `count_documents({"doc_id": "doc_bad"}) == 0`; `doc_good` gives `ok=True` and all
    its chunks are stored. Tests:
    - `test_s03_ac19_invalid_chunk_reported_others_written`;
    - `test_s03_ac19_bulk_write_error_maps_to_doc_id`.
  - **S03-AC-20**: each value written is read back equal by key:
    - doc states for 2 `doc_id`s, including `tenant_id` and `last_run_id`;
    - watermarks for 2 sources: `get_watermarks()` equals the 2-entry dict;
    - a run with `retry_of`, `run_upper_bound` and a `windows` entry with `from: None`.

    On an empty DB `get_watermarks() == {}`, and a source never set is absent from the returned
    keys. `get_doc_states` omits an unknown `doc_id`. An unknown run returns `None`. `latest_run_id()`
    returns `run-000002` after `run-000001` and `run-000002` are recorded. Dead letters: the same
    (`run_id`, `stage`, `doc_id`) twice gives 1 record, and 2 null-`doc_id` records stay 2.
    Test: `test_s03_ac20_state_round_trip_by_key`, which also covers the DLQ uniqueness.
  - **S03-AC-25** (store side):
    - with chunks stored as `text-embedding-3-small@512`, `find_foreign_embedding_model("hashing-v1@512")`
      returns `"text-embedding-3-small@512"`;
    - with only `hashing-v1@512` chunks, or an empty collection, it returns `None`;
    - a chunk without `embedding_model` returns `"<missing>"`;
    - counts and `ingest_state` are unchanged and there are no write commands.

    Status at the P03 gate: **store side complete at P03; end to end (exit 2, nothing written)
    verified at the P02b gate** (Open question 1). Tests:
    - `test_s03_ac25_foreign_model_found_nothing_written`;
    - `test_s03_ac25_empty_or_matching_passes`.
- Test command:
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_ingest_store.py -k "s03_ac11 or s03_ac12 or s03_ac17 or s03_ac18 or s03_ac19 or s03_ac20 or s03_ac25"`
    (this selection includes `test_s03_ac11_unreachable_raises_store_unavailable`)
  - Offline, default: `uv run pytest -q -m integration tests/integration/test_store_offline.py -k "s03_ac11"`.
    Only if Open question 2 is approved: `uv run pytest -q tests/unit/store -k "s03_ac11"`.
- Known gotchas:
  - Store `event_date` as a BSON datetime and never a string. Create the client with
    `tz_aware=True`, which the P00 factory does, so read-back datetimes compare equal.
  - The replacement document must not contain `_id`, so the existing `_id` is kept.
  - In an unordered bulk, op order is not guaranteed, so the shrink-deletes run as separate
    per-document `delete_many` calls after the bulk (they also give the per-document
    `chunks_deleted` that `DocWriteResult` needs).
  - Concurrent upserts on a unique key can raise E11000. Retry that op once before reporting
    `write_error`. A pre-inserted document with the same `chunk_id` does **not** raise E11000:
    `ReplaceOne({"chunk_id": id}, upsert=True)` matches and replaces it. That is why S03-AC-19
    forces its server error with a test-only `collMod` validator.
  - `BulkWriteError` is an `OperationFailure`. Handle it per document before `store_errors()`
    sees it, or a single bad document would turn into a whole-batch `StoreError`.
  - Raise the mapped errors `from None` and never interpolate `str(exc)` of a pymongo exception:
    it names `host:port` (SEC-LEAK; the ADR-008 cloud fallback host).
  - `mypy` checks the Protocol structurally: return `list[DocWriteResult]` and
    `dict[str, datetime]` exactly, and declare `iter_chunks` as a plain `def` that returns an
    async generator, not `async def ... -> AsyncIterator`.
  - `list_search_indexes` is sent as an `aggregate` with `$listSearchIndexes`. Assert on that
    command shape in the listener test.
  - Hashes are committed by the pipeline only after a successful write (S02-AC-30). The store
    never commits a hash on its own.
  - Reason codes and stored text never include warehouse text (S02-AC-32).
  - A printed stored `embedding_model` value is untrusted. Sanitise it before it can reach a
    refusal message.

### P03-T4: Mongo contact directory (`ContactDirectory` port)
- Action: write `adapters/mongo/contact_directory.py`, class `MongoContactDirectory(db)`. It
  implements the P00 `ports.ContactDirectory` Protocol (R2).
  - Every method takes `tenant_id: str` and one list of keys: `contact_id`s, normalised emails,
    E.164 phones, or one `geohash6`. It returns a `list[ContactRef]` sorted by `contact_id`.
  - Each query is `find({"tenant_id": tenant_id, <field>: {"$in": keys}}, projection={"_id": 0, "contact_id": 1, "first_name": 1, "last_name": 1})`.
  - A non-`str` `tenant_id` raises `TypeError` and never runs a query. Non-`str` keys are dropped
    before the query. An empty key list returns `[]` without a query.
  - The class is read-only: it has no write method (supports S02-AC-34).
  - Every query runs inside `store_errors()` imported from `ingest_store.py` (see "Error
    contract"): network errors become `StoreUnavailable`, other `PyMongoError`s become
    `StoreError`, with fixed messages, no URI, raised `from None`.
- Owned paths:
  - `src/contact_search/adapters/mongo/contact_directory.py`
  - `tests/integration/test_store_contact_directory.py`
- Depends-on: P03-T1 (secondary indexes on `contacts`), P03-T3 (`store_errors()`).
- Skills: mongodb-atlas-search, security, python-architecture.
- Acceptance:
  - **S03-AC-21**. The fixture has 2 tenants:
    - an email `shared@example.test` and a phone `+15125550100` exist in both tenants;
    - a `geohash6` cell holds contacts in both tenants.

    Expected:
    - each lookup by `contact_id`, email, phone and geohash6 returns only the lookup tenant's
      contacts, each with exactly the keys `contact_id`, `first_name`, `last_name`;
    - looking up tenant A's `contact_id` with tenant B returns `[]`;
    - the key `{"$ne": None}` is dropped and returns `[]`;
    - `tenant_id={"$ne": None}` raises `TypeError`;
    - with a client from `create_client("mongodb://127.0.0.1:1/?directConnection=true", server_selection_timeout_ms=200)`,
      each of the 4 lookups raises `StoreUnavailable` (not a pymongo exception) within 5 s, and
      neither `str(exc)` nor the formatted traceback contains `127.0.0.1` or `:1`.

    Tests:
    - `test_s03_ac21_lookups_restricted_to_tenant`;
    - `test_s03_ac21_operator_shaped_input_rejected`;
    - `test_s03_ac21_unreachable_raises_store_unavailable`.
- Test command:
  `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_contact_directory.py -k "s03_ac21"`
  (this selection includes `test_s03_ac21_unreachable_raises_store_unavailable`)
- Known gotchas:
  - The tenant is never omitted or widened (P2).
  - Lookups by email and phone use the normalised value stored by the seed. Callers normalise with
    the same P00 `domain/normalize` functions.
  - A contact without coordinates has no `geohash6` and is never a geohash candidate.

### P03-T5: Contact seeding from the synthetic CRM
- Action: write `adapters/mongo/seed.py`. It is an adapter: it reads a file and writes Mongo, and
  imports only `domain.normalize` and `domain.geohash` from P00.
  - `parse_contacts(lines: Iterable[str]) -> SeedParse` is pure. It walks the rows in source
    order:
    - It parses the JSON. A failure gives reason `malformed json`.
    - It checks the required fields:
      - `contact_id`, `tenant_id`, `first_name` and `last_name` must each be a non-empty `str`.
        Otherwise the reason is `missing contact_id`, `missing tenant_id` or `missing name`;
        present but of another type gives `wrong type`.
      - `agent_ids` must be a non-empty list of non-empty `str`. Missing or empty gives
        `missing agent_id`, otherwise `wrong type`.
    - Optional `email`, `phone`, `zip`, `city`, `address.street` and `address.neighbourhood` must
      be `str` when present. An empty string is treated as absent. Another type gives
      `wrong type`.
    - `email` and `phone` go through the P00 normalisers. An unnormalisable value gives
      `invalid email` or `invalid phone` (Open question 4).
    - `address.location` must be `{"type": "Point", "coordinates": [lng, lat]}` with real numbers.
      `bool`, NaN and inf are rejected, and so is a value outside lat -90..90 or lng -180..180,
      with reason `bad coordinates`.
    - `geohash6 = geohash.encode(lat, lng, 6)`.
    - A repeated `contact_id` gives `duplicate contact_id`, and the first row wins.
    - Output documents are built from a fixed key order containing only the Contracts fields.
      Unknown keys are dropped, so no source key is ever stored as a field name. Absent values are
      omitted. No timestamps are added.
    - The function returns the valid documents, the rejected counts by reason, and the
      read/rejected counts per tenant, where a row without a string `tenant_id` counts only in the
      totals. It also returns `seen_ids_by_tenant`, the ids of all parseable rows including
      rejected ones.
  - `async seed_contacts(db, path: Path) -> SeedReport`:
    1. A missing file raises `SeedSourceMissing`. Zero valid rows raise `SeedNoValidRows`. In
       both cases nothing is written.
    2. Otherwise it calls `ensure_collections` (T1) for `contacts`.
    3. It runs one `bulk_write([ReplaceOne({"contact_id": id}, doc, upsert=True) ...], ordered=False)`.
    4. For each tenant that has at least one valid row, it runs
       `delete_many({"tenant_id": t, "contact_id": {"$nin": seen_ids_by_tenant[t]}})`.
    5. It returns read, upserted (the number of valid rows written), rejected and deleted, in
       total and per tenant, with rejection reasons in a fixed order.
  - No contact field value appears in any message or exception.
- Owned paths:
  - `src/contact_search/adapters/mongo/seed.py`
  - `tests/integration/test_store_seed.py`
  - `tests/integration/test_store_offline.py` (the row-validation part; or
    `tests/unit/store/test_seed.py` only if Open question 2 is approved)
- Depends-on: P03-T1.
- Skills: mongodb-atlas-search, security, python-architecture.
- Acceptance:
  - **S03-AC-13**: a fixture `contacts.jsonl` in `tmp_path` holds 2 tenants, a mixed-case email,
    the phone `(512) 555-0142` and a row without an address.
    - Stored documents are keyed by `contact_id`, with a lowercase normalised email, `+15125550142`,
      `coordinates == [lng, lat]` and `geohash6 == geohash.encode(lat, lng, 6)`.
    - The contact without an address has neither `address.location` nor `geohash6`.
    - The report totals and per-tenant counts match.
    - Re-seeding a source with one tenant-A contact removed gives `deleted=1`, and a tenant-C
      contact inserted beforehand (a tenant absent from the source) is still present.
    - A missing file and an all-invalid file each raise, and the `contacts` count is unchanged.

    Tests:
    - `test_s03_ac13_seed_normalises_and_reports`;
    - `test_s03_ac13_reseed_deletes_stale_of_present_tenants_only`;
    - `test_s03_ac13_missing_or_all_invalid_source_changes_nothing`.
  - **S03-AC-14**: the test seeds twice. Then the export sorted by `contact_id` (without `_id`) is
    equal, the count is equal, and the second report has `deleted=0` and the same `upserted`.
    Test: `test_s03_ac14_reseed_identical`.
  - **S03-AC-15**: the fixture holds 2 `duplicate_contact`-shaped pairs (same normalised full
    name, same phone or email, distinct `contact_id`) and 1 cross-tenant twin. All 5 or more ids
    are stored as separate documents. Test: `test_s03_ac15_planted_duplicates_kept_separate`.
  - **S03-AC-16**: the fixture holds rows with:
    - empty `agent_ids`;
    - `email: {"$ne": null}`;
    - latitude 91;
    - a missing `last_name`;
    - `first_name: 5`;
    - a duplicate `contact_id`.

    Each is rejected with its reason, the valid rows are seeded, and `dead_letter` has 0
    documents. No stored document has a key starting with `$`. Tests:
    - `test_s03_ac16_invalid_rows_rejected_with_reasons`;
    - offline `test_s03_ac16_parse_contacts_reasons`, a pure table test.
- Test command:
  - Offline, default: `uv run pytest -q -m integration tests/integration/test_store_offline.py -k "s03_ac16"`
    (no Docker needed). Only if Open question 2 is approved: `uv run pytest -q tests/unit/store -k "s03_ac16"`.
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_seed.py -k "s03_ac13 or s03_ac14 or s03_ac15 or s03_ac16"`
- Known gotchas:
  - GeoJSON is `[lng, lat]`, longitude first. The geohash encode takes `(lat, lng)`.
  - `isinstance(True, int)` is true, so reject `bool` explicitly for coordinates.
  - Never write invalid contact rows to `dead_letter` (S03-Q6).
  - Stale deletion is per tenant that has a valid row, so a bad file never empties a tenant
    (S03-Q5).
  - Build stored documents in a fixed key order, so S03-AC-14 holds byte for byte.
  - Use the P00 normalisers. Never re-implement normalisation here, or lexical `equals` drifts
    from the baseline (A.7).
  - Planted duplicates are never merged (DESIGN 2.2).

### P03-T6: `bootstrap/indexes.py` CLI entry point (`hcs indexes apply [--wait]`, `hcs indexes wait`, `hcs seed contacts`)
- Action: write `bootstrap/indexes.py`, the composition root (ARCH-06). It exposes:
  - `main(argv: list[str]) -> int`, which is `asyncio.run(amain(argv))`;
  - `async amain(argv, *, settings=None) -> int`.

  Argument handling:
  - It accepts either argv form P00 may pass. A leading `"indexes"` or `"seed"` is stripped, then
    it dispatches on the first token: `apply` or `wait` for indexes, `contacts` for seed (R9).
  - `argparse` handles the arguments. Usage errors exit 2.

  Wiring:
  - It builds `Settings` inside the function and reads `mongodb_uri`, `db`, `embed_dims` and
    `data_dir`.
  - It creates the client through the P00 factory with `serverSelectionTimeoutMS=2000` and closes
    it in `finally`.
  - It locates `indexes/` as `Path(__file__).resolve().parents[3] / "indexes"`.

  Commands:
  - **`apply`**. One deadline, `clock() + indexes.STARTUP_RETRY_S`, covers both probes:
    1. `wait_for_search_service` (read-only probe).
    2. `ensure_collections`, once, with no retry.
    3. `wait_for_search_service` again with `retry_s` set to the time left before the deadline,
       so mongot is probed through `$listSearchIndexes` on the now-existing collections.
    4. `apply_indexes`, printing `"<coll>.<index>: <status>"` per index, `contacts_search` first.
    5. With `--wait`, `wait_ready(desired=...)` per index, printing
       `"<coll>.<index>: queryable (READY) after <s>s"`.
  - **`wait`** is read-only. It never calls `ensure_collections` and never creates anything:
    1. `wait_for_search_service` (read-only probe).
    2. `wait_ready` on both indexes, with the same lines as `apply --wait`. A missing index or
       collection ends as `IndexNotReady(..., "MISSING", ...)`.
    3. `wait_searchable`, printing `"<coll>.<index>: tenant=<t> searchable <observed>/<expected>"`.
  - Bootstrap reads the wait constants at call time as `indexes.APPLY_WAIT_S` and so on (a module
    import, not `from ... import`), so a test can shorten them with `monkeypatch.setattr`.
  - **`seed contacts`**: `seed_contacts(db, settings.data_dir / "contacts.jsonl")`, then prints
    the SPEC-03 lines:
    - the total line;
    - one line per tenant, sorted;
    - a `rejected:` line listing the reasons with counts.

  Errors and exit codes:
  - Each error goes to stderr as `error: ...` with exit 1. The exceptions handled are
    `DimensionMismatch`, `SearchServiceUnavailable`, `IndexNotReady`, `NotSearchable`,
    `SeedSourceMissing` and `SeedNoValidRows`.
  - Required values in the messages:
    - `DimensionMismatch`: both dimension values, `HCS_DB=<db>`, and the remedy ("Use a database
      per provider or migrate per DESIGN 7.5").
    - `SearchServiceUnavailable`: "search service not reachable after 30s; run
      `docker compose up -d --wait`".
    - `IndexNotReady`: index, last status and server message.
    - `NotSearchable`: index, tenant, expected and observed.
    - `OperationFailure` with code 85 or 86 from `ensure_collections`: "secondary index conflict
      on `<collection>`: an index with the same name or keys exists with other options; it was
      not dropped". It never carries the docker hint.
  - Messages never contain the URI, a token, an API key or any contact field value.
  - Any other exception is logged (type name only) and exits 1 with a generic message.
- Owned paths:
  - `src/contact_search/bootstrap/indexes.py`
  - `tests/integration/test_store_cli.py`
- Depends-on: P03-T1, P03-T2, P03-T5.
- Skills: python-architecture, mongodb-atlas-search, security.
- Acceptance. The tests are async and `await amain(argv, settings=Settings(_env_file=None, db=<test db>, ...))`.
  They capture stdout and stderr with `capsys`. One sync smoke test calls `main([...])` to cover
  the `asyncio.run` wrapper.
  - **S03-AC-3**: on a dropped test DB, stdout lines 1 and 2 are exactly
    `contacts.contacts_search: created` and `contact_chunks.contact_chunks_vec: created`, and the
    exit code is 0. Test: `test_s03_ac3_cli_apply_prints_created_in_order`.
  - **S03-AC-4**: a second `apply` prints `unchanged` twice. Test:
    `test_s03_ac4_cli_second_apply_unchanged`.
  - **S03-AC-6**: `amain(["indexes", "apply"])` with `embed_dims=256` against a 512 DB is
    non-zero. Stderr contains `512`, `256` and `HCS_DB=<db>`. Neither output stream contains
    `mongodb://`. Test: `test_s03_ac6_cli_dimension_mismatch_exit_nonzero`.
  - **S03-AC-7**: `apply --wait` exits 0 and prints two lines matching
    `^(contacts\.contacts_search|contact_chunks\.contact_chunks_vec): queryable \(READY\) after \d+(\.\d+)?s$`.
    Test: `test_s03_ac7_cli_apply_wait_prints_ready_elapsed`.
  - **S03-AC-8**: with `wait_ready` monkeypatched to raise `IndexNotReady("contacts_search", "BUILDING", "msg")`,
    the exit is non-zero and stderr names `contacts_search`, `BUILDING` and `msg`. Test:
    `test_s03_ac8_cli_not_ready_message`.
  - **S03-AC-9**: with `mongodb_uri="mongodb://127.0.0.1:1/?directConnection=true"`, the exit is
    non-zero within 45 s. Stderr contains `docker compose up -d --wait` and does not contain
    `127.0.0.1:1`. Test: `test_s03_ac9_cli_unreachable_hint_without_uri`.
  - **S03-AC-9** (negative cases, failure reported correctly):
    - On a test DB where `contacts` already has an index named like a `SECONDARY_INDEXES` entry
      but with other keys, `apply` exits 1 in under 10 s. Stderr names the conflict and
      `contacts`, and does not contain `docker compose up -d --wait`. The pre-existing index is
      still present. Test: `test_s03_ac9_cli_index_conflict_not_reported_as_unavailable`.
    - On a fresh, empty test DB, with `indexes.APPLY_WAIT_S` monkeypatched to 1, `wait` exits 1
      naming `MISSING`, and afterwards `list_collection_names()` is empty. Test:
      `test_s03_ac9_cli_wait_creates_nothing`.
  - **S03-AC-10**: after seeding 2 tenants and inserting chunks, `indexes wait` exits 0. It prints
    one `searchable n/n` line per index and tenant, and a tenant without chunks shows `0/0`. Test:
    `test_s03_ac10_cli_wait_prints_per_tenant_lines`.
  - **S03-AC-13**: `seed contacts` with a fixture `data_dir` prints a total line matching
    `^seed contacts: read=\d+ upserted=\d+ rejected=\d+ deleted=\d+$`, sorted per-tenant lines and a
    `rejected:` line. A missing file is non-zero. Test:
    `test_s03_ac13_cli_seed_output_and_missing_source`.
  - **S03-AC-16**: a fixture with 1 invalid row exits 0. Test:
    `test_s03_ac16_cli_seed_exit_zero_with_rejects`.
- Test command:
  `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_cli.py -k "s03_ac3 or s03_ac4 or s03_ac6 or s03_ac7 or s03_ac8 or s03_ac9 or s03_ac10 or s03_ac13 or s03_ac16"`
- Known gotchas:
  - `asyncio.run` inside a running loop raises `RuntimeError`. Async tests call `amain` and never
    `main`.
  - Never print `settings.mongodb_uri` or a pymongo connection-error string, which may carry the
    host or credentials under the ADR-008 cloud fallback. Map exceptions to fixed messages.
  - Instantiate `Settings` inside `amain` and never at import.
  - Tests construct `Settings(_env_file=None, ...)` so a developer's `.env` never leaks.
  - Only `bootstrap` imports `config` (ARCH-06). `adapters/mongo/*` receives plain values.
  - Do not edit `cli.py`. If its argv form differs from both forms handled here, report a blocker
    to PLAN-00.

### P03-T7: Smoke queries for both search types, scope inside the index, and expand leaves lexical unchanged
- Action: write tests only, in `tests/integration/test_store_smoke.py`.
  - **Fixtures.** A module-scoped fixture creates one isolated test DB and runs the full chain:
    `apply_indexes` + `wait_ready`, then `seed_contacts` from a fixture `contacts.jsonl`, then
    `wait_searchable`. The fixture contacts cover:
    - 2 tenants and 3 agents;
    - a contact at a known point and a contact about 5 km away;
    - a contact with mixed-case email and a local phone format;
    - a cross-tenant twin.
  - **Chunk fixture.** About 16 fixture chunks across the 2 tenants and several agents, with
    varied `geohash6`, `features` and `event_date` values, embedded with P00 `HashingEmbedder`
    (dims 512). They are written through `MongoIngestStore` and followed by `wait_searchable`.
  - **Smoke pipelines.** The smoke pipelines are local, explicit dicts in the test. P04b owns
    `pipelines.py`, so the test never imports it. Each pipeline:
    - starts with `$search` or `$vectorSearch`;
    - applies scope inside `compound.filter` (`equals` on `tenant_id`, `in` on `agent_ids`) or
      inside the `$vectorSearch.filter` `$and`;
    - is followed by `$project` and a deterministic Python sort by `(-score, contact_id)`.
- Owned paths: `tests/integration/test_store_smoke.py`
- Depends-on: P03-T1, P03-T2, P03-T3, P03-T5.
- Skills: mongodb-atlas-search, security, langchain-openai-adapters (HashingEmbedder fake
  contract only).
- Acceptance:
  - **S03-AC-22**: each of these 6 queries returns the expected `contact_id`:
    - fuzzy `text` on `["first_name", "last_name"]` with `maxEdits: 2`, using a two-substitution
      misspelling of the last name;
    - `equals` email, with the normalised value;
    - `equals` phone `+15125550142`;
    - `equals` zip;
    - `equals` city, in canonical form;
    - `geoWithin` circle of 2000 m.

    The `geoWithin` result excludes the contact about 5 km away. Test:
    `test_s03_ac22_six_smoke_queries_hit` (parametrised over the 6).
  - **S03-AC-23**:
    - A `$vectorSearch` with this filter returns exactly the precomputed fixture `chunk_id` set
      (compared as sets):

      ```python
      {"$and": [
          {"tenant_id": {"$eq": "brk_001"}},
          {"agent_ids": {"$in": ["agt_101"]}},
          {"geohash6": {"$in": cells9}},
          {"features": {"$in": ["pool"]}},
          {"event_date": {"$gte": d1, "$lte": d2}},
      ]}
      ```

      The query uses `exact: true` if ADR-008 or INSIGHTS records it as supported, otherwise
      `numCandidates=200, limit=50`.
    - Every S03-AC-22 query, run with tenant `equals` and agent `in` inside `compound.filter`,
      excludes all other-tenant contacts (including the twin) and other-agent contacts.

    Tests:
    - `test_s03_ac23_vector_combined_filter_exact_ids`;
    - `test_s03_ac23_lexical_scope_inside_compound_filter`.
  - **S03-AC-24**. This test uses its own isolated DB, so the module fixture stays read-only.
    1. It records the `contacts_search` `latestDefinition` and the ordered `contact_id` list of
       all 6 S03-AC-22 queries.
    2. It creates `contact_chunks_vec`, then updates it with an extra filter field and waits for
       READY.
    3. It writes chunks, `ingest_state` doc, watermark and run records, and `dead_letter` records
       through `MongoIngestStore`.
    4. It runs `wait_searchable` and repeats the measurements.

    The definition and all 6 ordered lists are identical before and after. Test:
    `test_s03_ac24_expand_leaves_lexical_unchanged`.
- Test command:
  `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_smoke.py -k "s03_ac22 or s03_ac23 or s03_ac24"`
- Known gotchas:
  - `$search` with a wrong index name or an unmapped field returns `[]` with no error. Assert on
    hits, never only on "no error".
  - Fuzzy `maxEdits` applies per term, and Lucene counts a transposition as 1 edit. Use two
    substitutions in one term (for example `Pedersen` → `Pederzan`).
  - Never use an MQL `$match` after `$search` for scope (A.6.4).
  - Never send an empty `in` list. Fixtures always pass at least one agent.
  - Build `cells9` as `[g6, *geohash.neighbours(g6)]` with the P00 `domain/geohash`. Compute the
    expected chunk set from fixture data in the test, not from search output.
  - `exact: true` takes no `numCandidates`.
  - Equal `searchScore` ties come back in arbitrary order. Sort by `(-score, contact_id)` before
    comparing for S03-AC-24.
  - Store fixture `event_date`s as tz-aware datetimes.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S03-AC-1 | T1 | `test_s03_ac1_*` | integration |
| S03-AC-2 | T1 | `test_s03_ac2_*` | integration + offline (unmarked) |
| S03-AC-3 | T1, T6 | `test_s03_ac3_*` | integration |
| S03-AC-4 | T1, T6 | `test_s03_ac4_*` | integration + offline |
| S03-AC-5 | T1 (vector: drop and recreate, ADR-008 decision update) | `test_s03_ac5_*` | integration + offline |
| S03-AC-6 | T1, T6 | `test_s03_ac6_*` | integration |
| S03-AC-7 | T2, T6 | `test_s03_ac7_*` | integration |
| S03-AC-8 | T2, T6 | `test_s03_ac8_*` | integration + offline |
| S03-AC-9 | T1, T6 | `test_s03_ac9_*` | integration + offline |
| S03-AC-10 | T2, T6 | `test_s03_ac10_*` | integration |
| S03-AC-11 | T3 | `test_s03_ac11_*` | integration + offline |
| S03-AC-12 | T3. Store side complete at P03; end to end verified at the P02b gate (Open question 1) | `test_s03_ac12_*` | integration |
| S03-AC-13 | T5, T6 | `test_s03_ac13_*` | integration |
| S03-AC-14 | T5 | `test_s03_ac14_*` | integration |
| S03-AC-15 | T5 | `test_s03_ac15_*` | integration |
| S03-AC-16 | T5, T6 | `test_s03_ac16_*` | integration + offline |
| S03-AC-17 | T3 | `test_s03_ac17_*` | integration |
| S03-AC-18 | T3 | `test_s03_ac18_*` | integration |
| S03-AC-19 | T3 | `test_s03_ac19_*` | integration |
| S03-AC-20 | T3 | `test_s03_ac20_*` | integration |
| S03-AC-21 | T4 | `test_s03_ac21_*` | integration |
| S03-AC-22 | T7 | `test_s03_ac22_*` | integration |
| S03-AC-23 | T7 | `test_s03_ac23_*` | integration |
| S03-AC-24 | T7 | `test_s03_ac24_*` | integration |
| S03-AC-25 | T3. Store side complete at P03; end to end verified at the P02b gate (Open question 1) | `test_s03_ac25_*` | integration |

"Offline" means the pure-logic tests in `tests/integration/test_store_offline.py` (marked
`integration`, no Docker needed), or unmarked in `tests/unit/store/` only if Open question 2 is
approved. They are additional evidence. Every AC also has integration evidence, per S03-Q7.

**P03 gate pass state for S03-AC-12 and S03-AC-25.** The plan-verifier reports both as
**Complete (store side)** at the wave-1 gate when `test_s03_ac12_*` and `test_s03_ac25_*` pass.
The "exit with status 2 ... write nothing" clause belongs to `hcs ingest` (P02b, wave 2) and is
verified at the P02b gate (R13). It is not a P03 fix-loop item.

## Requests to PLAN-00
P03 needs these from P00-only files. The names are proposals aligned with SPEC-02 and SPEC-03. If
PLAN-00 fixes different names or shapes, P03 implements PLAN-00's names with the behaviour above,
and this table becomes the checklist the plan reviewer uses to confirm that nothing is missing.

| # | File | Exact need |
|---|---|---|
| R1 | `ports.py` `IngestStore` (async) | **Superseded by PLAN-00** (`ports.py` is binding). The PLAN-00 method list is copied under this table. |
| R2 | `ports.py` `ContactDirectory` (async, read-only) | `find_by_contact_ids(tenant_id: str, contact_ids: Sequence[str]) -> list[ContactRef]`; `find_by_emails(tenant_id: str, emails: Sequence[str]) -> list[ContactRef]`; `find_by_phones(tenant_id: str, phones: Sequence[str]) -> list[ContactRef]`; `find_by_geohash6(tenant_id: str, geohash6: str) -> list[ContactRef]`. No write methods (S02-AC-34). |
| R3 | `domain/models.py` (or `contracts.py`) | **Superseded by PLAN-00** (`domain/models.py`). The PLAN-00 types are copied under this table. |
| R4 | `adapters/mongo/client.py` | `create_client(uri: str, *, server_selection_timeout_ms: int \| None = None, event_listeners: Sequence[CommandListener] = ()) -> AsyncMongoClient[dict[str, Any]]`, with `tz_aware=True`. `wait_until_searchable(coll, *, kind, index, tenant_id, expected, dims=None, timeout_s=30, poll_s=0.25)` as in the `mongodb-atlas-search` skill section 8. On timeout it raises `SearchNotVisible(index, tenant_id, expected, observed)` (a `TimeoutError` subclass), so `hcs indexes wait` can name the observed count (S03-AC-10). P03 owns `apply_indexes`, `wait_ready` and the vec dims read in `indexes.py`. P00 must not define competing ones in `client.py`. The capability test inlines its own definitions and apply/wait code. |
| R5 | `domain/normalize.py` | `normalize_email(raw: str) -> str \| None` (strip, lower-case, display-name removal) and `normalize_phone(raw: str) -> str \| None` (E.164, default `+1`). These are the same functions the lexical baseline (A.7) and entity resolution use. |
| R6 | `domain/geohash.py` | `encode(lat: float, lng: float, precision: int) -> str` and `neighbours(cell: str) -> list[str]` (8 cells). |
| R7 | `config.py` `Settings` | The fields `mongodb_uri: str`, `db: str`, `embed_dims: int = 512`, `embed_model: str`, `model_provider`, `data_dir: Path`, constructible with `_env_file=None` and keyword overrides. No new settings: the wait limits are constants in P03. |
| R8 | `bootstrap/common.py` | A `load_settings() -> Settings` helper, if PLAN-00 provides one. Otherwise P03 calls `Settings()` inside `amain`. |
| R9 | `cli.py` | `hcs indexes apply [--wait]`, `hcs indexes wait` and `hcs seed contacts` dispatch lazily to `contact_search.bootstrap.indexes:main(argv) -> int`. Please fix the argv form: proposed default is the args **after** the top-level command (`["apply", "--wait"]`, `["wait"]`, `["contacts"]`). P03 also accepts a leading `"indexes"` or `"seed"`. |
| R10 | `tests/conftest.py` | (a) An `integration` fixture `atlas_uri` (the `HCS_MONGODB_URI` default) that **fails** with "run `docker compose up -d --wait`" when Atlas is unreachable and never skips. (b) A factory fixture `atlas_db_name()` returning unique `hcs_test_<uuid8>` names, each dropped at teardown. (c) The autouse hermetic env also sets `HCS_DB=hcs_test_default`, so no test can write `hcs_fake` or `hcs_openai`. (d) pytest-asyncio ≥ 0.24, so `loop_scope=` works on module fixtures. |
| R11 | `docs/INSIGHTS.md` `foundation` / ADR-008 (P00 capability-test outcomes) | Record these: the `latestDefinition` shape for both index types; the status values seen after create and after update; whether `$vectorSearch` `exact: true` is supported; `$searchMeta` `count.total` exactness; behaviour of `in: []`; the error code when a search index already exists; the `OperationFailure` code (and message) a search-index command or `$listSearchIndexes` returns while mongot is still starting after mongod is healthy, which P03 adds to `RETRYABLE_STARTUP_CODES`. P03-T1, T2 and T7 read these. PLAN-00 answers this in its handback only (PLAN-00 Open question 6); the mongot-not-ready item is split out as R12. |
| R12 | `tests/integration/test_atlas_capabilities.py` (P00 [verify] item) | Add a [verify] capability test, for example `test_s00_ac5_search_index_command_before_mongot_ready`, that records (`record_property`) the `OperationFailure` code, `codeName` and message prefix that `$listSearchIndexes` returns after a container restart and before mongot is ready, or "no OperationFailure observed". If PLAN-00 does not add it, P03-T1's capture step produces the same record (deterministic fallback). |

R1, the `IngestStore` methods. **Superseded by PLAN-00** ("Shared contracts" `ports.py` and the
change-request responses for SPEC-03 R1/R3). PLAN-00 is binding; copied here for the implementer:
- `vector_index_dimensions() -> int | None`
- `find_foreign_embedding_model(expected: str) -> str | None`
- `latest_run_id() -> str | None`
- `record_run(run: RunRecord) -> None`
- `get_run(run_id: str) -> RunRecord | None`
- `get_watermarks() -> dict[str, datetime]` (an absent source is an absent key; there is no
  per-source `get_watermark`)
- `set_watermark(source: str, value: datetime, run_id: str) -> None`
- `get_doc_states(doc_ids: Sequence[str]) -> dict[str, DocState]`
- `commit_doc_states(states: Sequence[DocState]) -> None`
- `write_document_chunks(docs: Sequence[DocumentChunks]) -> list[DocWriteResult]` (per document,
  never raises for one document)
- `append_dead_letters(records: Sequence[DeadLetterRecord]) -> None`
- `count_dead_letters(run_id: str) -> int`
- `iter_chunks() -> AsyncIterator[ChunkDocument]` (plain `def`; sorted by `chunk_id`, for the
  SPEC-02 digest)

R3, the domain types. **Superseded by PLAN-00** (`domain/models.py`). Collections are tuples, and
lists are accepted on input:
- `ChunkDocument` (all SPEC-02 Contracts 7 fields; `agent_ids: tuple[str, ...]` with
  `min_length=1`; `links: tuple[ContactLink, ...]`; `contact_ids`, `features` and `embedding` as
  tuples; `event_date: datetime` at UTC midnight)
- `ContactLink(contact_id, confidence, method)`
- `ContactRef(contact_id, first_name, last_name)`
- `DocState(doc_id, tenant_id, content_hash, last_run_id)`
- `SourceWindow(from_: datetime | None, to: datetime)`, alias `from`
- `RunRecord(run_id, retry_of: str | None, run_upper_bound: datetime, windows: dict[str, SourceWindow])`
- `DeadLetterRecord(run_id, stage, doc_id: str | None, reason, at: datetime)`
- `DocumentChunks(doc_id, tenant_id, chunks: tuple[ChunkDocument, ...])`
- `DocWriteResult(doc_id, ok: bool, chunks_written: int, chunks_deleted: int, reason: str | None)`.
  There is no aggregate `ChunkWriteResult`.
- `StoreError(Exception)`, `StoreUnavailable(StoreError)` (raised by both P03 port adapters)

No new dependencies are requested. Command monitoring uses `pymongo.monitoring`, which is already
in A.8.

## Requests to PLAN-SPEC-02 (cross-plan, wave 2)
| # | Plan / phase | Exact need |
|---|---|---|
| R13 | PLAN-SPEC-02, P02b DoD and P02b-T3 | (a) Add to the P02b Definition of done, with an explicit cross-reference to S03-AC-12 and S03-AC-25: `HCS_EMBED_DIMS=256 uv run hcs ingest --all` against a 512 `contact_chunks_vec` exits 2 and writes nothing, and the same for a foreign `embedding_model`. (b) Name the end-to-end tests in `tests/integration/test_ingestion_idempotency.py` so they also select on the SPEC-03 IDs, for example `test_s03_ac12_ingest_dims_mismatch_exits_2_writes_nothing` and `test_s03_ac25_ingest_foreign_model_exits_2_writes_nothing` (alongside or as aliases of `test_s02_ac29_*` / `test_s02_ac36_*`). (c) A `StoreUnavailable` case: with `HCS_MONGODB_URI=mongodb://127.0.0.1:1/?directConnection=true`, `hcs ingest` exits 1 with the docker hint and no `127.0.0.1:1` in either stream (relies on the P03 error contract). P03 does not edit PLAN-SPEC-02 or its files; the main session forwards this request. |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | Where the ingest guards decide. S03-AC-11, S03-AC-12 and S03-AC-25 describe `hcs ingest` behaviour (refuse, exit 2, nothing written). That is SPEC-02's runner (S02-AC-29, S02-AC-36): P02a's pipeline through the port, and P02b's `bootstrap/ingest`. P03 runs in wave 1 without either. | The comparison, message and exit code 2 live in P02a/P02b and call the R1 guard reads. P03 proves the store side: server dims read first, read-only, nothing written, foreign model detected, missing counted as differs. The end-to-end exit-2 check moves to the **P02b gate** (R13): P02b's DoD and its `test_s03_ac12_*` / `test_s03_ac25_*`-named end-to-end tests in `tests/integration/test_ingestion_idempotency.py`. P03's DoD holds no wave-2 item. No duplicate guard logic in adapters. | Defined wave-1 pass state: S03-AC-12 and S03-AC-25 are "store side complete at P03; end to end verified at the P02b gate", so the P03 verifier reports them Complete (store side) and they never enter the P03 fix loop. If PLAN-SPEC-02 does not adopt R13, the end-to-end clause has no gate; the main session must then add it to the P02b gate itself. |
| 2 | **Optional change request to BLUEPRINT (user approval needed, not a blocker):** add `tests/unit/store/**` to the P03 row of the owned-path table. P03 owns no hermetic test directory today (BLUEPRINT: "related integration tests" only; `tests/unit/store` is not in the python-architecture directory map; `tests/unit/adapters` belongs to P04b). Unmarked tests under `tests/integration/` would break the layout rule (python-architecture section 7) and the TEST-01 marker grep. | **Default, in force unless the amendment is approved before P03 starts:** the pure-logic tests (definition diff, desired definition, startup-probe retry, `wait_ready` FAILED/PENDING, error mapping, `parse_contacts` table) go in `tests/integration/test_store_offline.py` with `pytestmark = pytest.mark.integration`, inside BLUEPRINT ownership. They use no Atlas fixture, so they run without Docker. If the amendment is approved first, the same tests, same names and same `-k` selections go unmarked into `tests/unit/store/`. No other plan claims `tests/unit/store/`. The implementer checks the BLUEPRINT P03 row at phase start. | Default: the offline tests are outside the hermetic `-m "not integration"` suite, so S03-AC-2/4/5/8/9/11/16 have no hermetic evidence; integration evidence is unchanged. With the amendment they also run in the hermetic suite. Every test command and the DoD give both forms. |
| 3 | Stale-contact deletion (S03-AC-13). It is not specified whether a contact whose row is present but rejected counts as "absent from the source", or which tenants count as "present". | Present tenants are those with ≥ 1 valid row. The ids not deleted are those of every parseable row, valid or rejected. A rejected row therefore never deletes its stored contact. | Prevents a single bad row from deleting a good stored contact. Slightly weaker cleanup. |
| 4 | An email or phone that is a string but cannot be normalised. SPEC-03 lists no reason for it. | Reject the row with reason `invalid email` or `invalid phone`, counted, exit 0 (consistent with S03-AC-16). | Keeps lexical `equals` exact. Alternative: store the contact without that key. |
| 5 | Locating `indexes/*.json` without a new setting. | `Path(__file__).resolve().parents[3] / "indexes"` in `bootstrap/indexes.py`, valid for the in-repo `uv run`. | A wheel install would not find the files. Out of scope for the pet project. |
| 6 | S03-AC-15 says "every planted duplicate listed in the SPEC-01 manifest". P01 is built in the same wave, so the synth output is not available to P03's tests. | Fixture pairs with the SPEC-01 `duplicate_contact` / `cross_tenant_twin` shape. After wave 1, `make e2e` (`hcs synth`, then `hcs seed contacts`) covers the real manifest. Optional: a P05 or e2e check that every `duplicate_contact` id is in `contacts`. | Real-manifest evidence arrives only in e2e. |
| 7 | Apply order when the vec dims mismatch. | Check the `contact_chunks_vec` dims before **any** search-index create or update. Collections and secondary indexes may already have been ensured. | Stricter than per-index processing. `contacts_search` is never updated in a run that will fail. |
| 8 | S03-AC-8 needs a FAILED build. atlas-local has no reliable way to force FAILED. | Integration evidence: a timeout on a missing index (status `MISSING`) with a short internal timeout. FAILED and 120 s PENDING paths use a scripted lister with a fake clock (offline). | If the P00 capability test finds a definition that reliably ends in FAILED, add an integration case. |
| 9 | `hcs indexes wait` tenant set: "each tenant present in `contacts` and in `contact_chunks`". | The union of both collections' tenants. Each index is reported for every tenant, including `0/0`, per the edge case. | Matches the `0/0` edge case. |
| 10 | Exit codes for `hcs indexes` and `hcs seed`. The spec only says non-zero. | 1 for runtime failures, 2 for argparse usage errors. | None for consumers. `make e2e` checks for non-zero. |
| 11 | Run record `windows[].from`. SPEC-02 shows `null`, SPEC-03 shows a date. | Store and return `None` or a datetime as given. | None. |
| 12 | Spec `Phases:` header vs BLUEPRINT. | They agree (P03). No deviation. | None. |

## Definition of done
- [ ] `uv run ruff check src/contact_search/adapters/mongo/ingest_store.py src/contact_search/adapters/mongo/contact_directory.py src/contact_search/adapters/mongo/indexes.py src/contact_search/adapters/mongo/seed.py src/contact_search/bootstrap/indexes.py tests/integration/test_store_*.py` (append `tests/unit/store` only if Open question 2 is approved)
- [ ] `uv run ruff format --check` on the same paths
- [ ] `python -m json.tool indexes/contacts_search.json && python -m json.tool indexes/contact_chunks_vec.json`
- [ ] `uv run lint-imports` (ARCH-04 and ARCH-06 in particular: no `config` import under `adapters/`)
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval"` (includes `tests/unit/store/` only if Open question 2 is approved; with the default location P03 adds no hermetic tests)
- [ ] Offline tests, default location: `uv run pytest -q -m integration tests/integration/test_store_offline.py` (no Docker needed). Only if Open question 2 is approved: `uv run pytest -q tests/unit/store`
- [ ] `grep -rLE "pytest.mark.integration|pytestmark" tests/integration/test_store_*.py` prints nothing (TEST-01: every P03 file under `tests/integration/` is marked)
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_offline.py tests/integration/test_store_indexes.py tests/integration/test_store_wait.py tests/integration/test_store_ingest_store.py tests/integration/test_store_contact_directory.py tests/integration/test_store_seed.py tests/integration/test_store_cli.py tests/integration/test_store_smoke.py`
- [ ] Manual check: `HCS_DB=hcs_fake uv run hcs indexes apply --wait` twice. The second run prints `unchanged` twice and `queryable (READY)` twice.
- [ ] Manual check: `HCS_EMBED_DIMS=256 uv run hcs indexes apply` against the 512 DB exits non-zero naming 512, 256 and `HCS_DB`.
- [ ] Every S03-AC-1..25 has a collected test: `for k in $(seq 1 25); do uv run pytest --collect-only -q -k "s03_ac${k}_" | grep -q "test_s03_ac${k}_" || echo "missing $k"; done` prints nothing.
- [ ] Grep checks that print nothing:
  - `grep -rnE 'os\.(environ|getenv)|BaseSettings' src/contact_search/adapters/mongo`
  - `grep -rnE '\$where|\$function|\$accumulator' src/contact_search/adapters/mongo`
  - `grep -rn 'mongodb_uri' src/contact_search/bootstrap/indexes.py | grep -E 'print|log'`
  - `grep -rnE 'asyncio\.sleep\([0-9]' tests/integration/test_store_*.py` (plus `tests/unit/store` only if Open question 2 is approved)
  - `grep -rnE 'str\(e(xc)?\)|\{e(xc)?\}|from e(xc)?\b' src/contact_search/adapters/mongo/ingest_store.py src/contact_search/adapters/mongo/contact_directory.py` (no pymongo message or chain in a mapped error)
- [ ] S03-AC-12 and S03-AC-25: the store-side tests above pass. The end-to-end "exit 2, nothing written" clause is not a P03 item; it is verified at the P02b gate (R13, Open question 1).
- [ ] No file changed outside the P03 owned paths: `git diff --name-only "$BASE_SHA"; git ls-files --others --exclude-standard` lists only the 7 source and data files above, `tests/integration/test_store_*.py` (including `test_store_offline.py`), and `tests/unit/store/**` only if Open question 2 is approved.
