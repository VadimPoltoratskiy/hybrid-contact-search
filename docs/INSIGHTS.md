# INSIGHTS.md

Project knowledge that builds up across sessions. Read the section for your area before working in it.

- **Append-only.** Never rewrite or delete an entry. If an entry is wrong, add a new dated entry that corrects it.
- **Written by `/engineering-insights`** at the end of non-trivial sessions. The Stop hook suggests it when the working tree is dirty.
- **One section per area.** Put each entry under the area it concerns.
- **Entry format:**
  ```
  ### YYYY-MM-DD: [PATTERN|MISTAKE|DECISION|CONTEXT] one-line summary
  One to three sentences. Name the file, function, command or rule ID.
  ```
- Leave out generic Python knowledge, anything already in `CLAUDE.md`, skills or ADRs, and anything the code itself makes obvious.

---

## foundation

### 2026-11-29: [MISTAKE] zsh does not word-split `$P`, so gate commands on a path list fail
`P="a b"; uv run ruff check $P` (also `ruff format`, `mypy`) passes one argument and gives E902 or "Cannot read file"; the same happens to `for a in "" "--retry-window run-000001"; do hcs ingest --all $a`, which hits a usage error. Use an array `P=(a b c)`, list the paths literally, or wrap the command in `bash -c`.

### 2026-11-29: [CONTEXT] mypy's `files = ["src"]` never checks `tests/fakes`
To prove fake/port conformance, run `MYPYPATH=src uv run mypy --strict --explicit-package-bases tests/fakes/ingest.py`. A scratch script that imports `tests.fakes.*` needs `PYTHONPATH=.` under `uv run`, because only pytest's rootdir handling resolves `tests/`.

### 2026-11-29: [MISTAKE] The Write tool turns `\uXXXX` escapes into literal characters
Test strings that need combining marks or other invisible code points must be built with `chr(0x301)` and similar, not escape sequences in file content.

### 2026-11-29: [PATTERN] Capturing `cli.main` output from module- or session-scoped runs
`capsys` is function-scoped and cannot be combined with `capfd` in one test (`test_s01_ac8_tokens_never_printed` parametrises over the fixture name and uses `request.getfixturevalue`). Module/session fixtures that drive `cli.main` capture with `contextlib.redirect_stdout`/`redirect_stderr`, set env inside `pytest.MonkeyPatch.context()` and delete every inherited `HCS_*` var, because they run before the autouse `_hermetic_env`; commands that call `asyncio.run` (`cli.main(['eval', ...])`) must be driven from sync tests.

### 2026-11-29: [DECISION] Composition roots catch pymongo constructor errors and refuse with the setting name
`AsyncMongoClient(...)` validates the URI with no I/O and raises `InvalidURI`/`ConfigurationError` (also on `mongodb+srv` DNS failure, with the host in the text) or `ValueError` (bad port), none of which is a `StoreError`. Catch them around client construction only and exit 2 naming the setting, never `str(exc)`.

### 2026-11-29: [CONTEXT] `make e2e` does not assert the DLQ count or flag-off parity
The S6 run checked by hand that run-1 DLQ equals the planted `corrupt_rows` (AC-12, 12 on seed 42) and that `HCS_SEMANTIC_ENABLED=false` HTTP output equals lexical mode (AC-13, 97/97 queries). The recipe itself would pass if either regressed.

### 2026-11-29: [MISTAKE] vectorSearch indexes cannot be updated in place on atlas-local 8.0.38
`update_search_index` on a `vectorSearch` index fails with code 2 `'"mappings" is required'`, and adding `type` gives code 40415. P03 `apply_index` must drop the index, poll `list_search_indexes` until the name is gone, then recreate it, and wait for `READY` before semantic reads resume (ADR-008 "Verified at P00"). `type="search"` indexes do update in place.

### 2026-11-29: [PATTERN] Empty `in`/`$in` lists are server errors, so query builders must fail closed
`$search` `compound.filter` `in.value: []` and a `$vectorSearch` filter of `agent_ids: {$in: []}` both raise `OperationFailure` code 8 ("cannot be empty") instead of returning nothing. Scope builders must short-circuit an empty agent or tenant list to an empty result, or a denial, before they send the query (SEC-P2).

### 2026-11-29: [CONTEXT] Index error codes P03 handles
`create_search_index` on a missing collection gives code 26 `NamespaceNotFound`, so call `ensure_collection` first. Creating a duplicate name with the same definition is a silent no-op, and with a different definition it gives code 68 `IndexAlreadyExists`. No startup `OperationFailure` appeared after `docker compose up -d --wait`, but keep the `AutoReconnect` retry.

### 2026-11-29: [CONTEXT] `numDimensions` lives in `latestDefinition`
`list_search_indexes` returns `id, latestDefinition, latestVersion, name, queryable, status, type`. The ingest dimension guard reads `latestDefinition.fields[type=="vector"].numDimensions`.

### 2026-11-29: [MISTAKE] A string `event_date` is indexed but never matches a datetime range
`tests/integration/test_atlas_capabilities.py` shows that a string `event_date` silently drops out of `$gte`/`$lte` filters with no error. Ingestion must write a BSON datetime.

### 2026-11-29: [PATTERN] Structured-output `parsed` keeps extra keys
In langchain-openai 1.8.0, `with_structured_output(dict, method="function_calling", include_raw=True)` returns a plain dict that keeps any extra keys the model sends, such as `tenant_id`. The `validate_*` functions (SEC-P3) must reject unknown keys and never pass them through. Malformed arguments appear only in `raw.invalid_tool_calls[0]["args"]`.

### 2026-11-29: [CONTEXT] pytest-socket 0.8.1 also blocks DNS
`--disable-socket` makes `socket.getaddrinfo` raise `SocketBlockedError` in unmarked tests. Integration tests use `allow_hosts(["127.0.0.1", "::1"])`, which still lets pymongo resolve `localhost`.

### 2026-11-29: [CONTEXT] import-linter has 10 contracts, and the unmatched-ignore warning is expected
`pyproject.toml` defines 10 contracts (ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b, 08), not the eleven that PLAN-00 states. `unmatched_ignore_imports_alerting = "warn"` on ARCH-03a prints "No matches for ignored import contact_search.ingestion.chunking -> langchain_text_splitters" until P02a adds that module. The contract still passes.

### 2026-11-29: [MISTAKE] The Makefile `e2e` recipe must be written with literal tabs, without the `.ONESHELL` or `.SHELLFLAGS` strings in comments
A shell heredoc containing `kill`/`trap` was blocked by a safety check, so write the Makefile with the Write tool. `test_s00_ac15_makefile_e2e_single_shell` greps the whole file, so a header comment that names those directives breaks it.

### 2026-11-29: [CONTEXT] The pytest-asyncio 1.5.0 warning on the sync pytester test is harmless
The module-level `pytestmark` `asyncio(loop_scope="module")` in `test_atlas_capabilities.py` triggers a `PytestWarning` for the sync fail-not-skip test. Ignore it.

## synth

### 2026-11-29: [MISTAKE] Independent blank draws made all-blank sign-ins that ingestion dead-lettered
`open_house_signins` drew `name` (20% blank), `comment` (trailing `""` in `lists.SIGNIN_COMMENTS`) and `address_free` (50% blank) independently, so about 1.4% of rows had no text and run-1 DLQ was 15 against 12 planted rows (AC-12). `warehouse.py` now falls back to `contact.full_name` with no extra `rng` call (so no seeded row shifts); when the AC-12 equality fails, check synth before the pipeline.

### 2026-11-29: [CONTEXT] `invariants.defects_of` checks `empty_text` only for `call_summaries` and `open_house_signins`
The S01 "only planted rows are corrupt" check cannot catch an all-blank background row in other sources. A new background generator must guarantee one non-empty `TEXT_COLUMNS` value per row, and the check should cover every source.

### 2026-11-29: [DECISION] S01-AC-27 needs `invariants.check(..., baseline=batch1)`
A batch-2 dataset no longer holds batch-1 values, so the check takes the batch-1 `Dataset` as `baseline`, and a batch-2 check without one is itself a violation. `generate.run` builds batch 1 once and derives batch 2 with `apply_batch2(batch1)`; tests break a stage via `monkeypatch.setattr(contact_search.synth.generate, "generate_batch1", ...)` plus `dataclasses.replace` on the frozen models.

### 2026-11-29: [PATTERN] Byte-identical Parquet across `PYTHONHASHSEED` values
`pq.write_table` to `BytesIO` with fixed options (zstd level 3, `row_group_size=4096`, `version="2.6"`, `data_page_version="1.0"`) is byte-identical across processes. S01-AC-25 is a two-run property with no single-dataset invariant, so it is covered by `test_s01_ac25_byte_identical_across_processes`, not listed as an invariants gap; a full `hcs synth` takes about 1 s, so subprocess tests stay cheap.

### 2026-11-29: [DECISION] `synth/**` uses explicit `raise`, not `assert`
`pyproject.toml` ignores only S311 (not S101) for `src/contact_search/synth/**`, so code uses `if ...: raise ValueError/TypeError`, which also keeps mypy narrowing.

### 2026-11-29: [CONTEXT] Writer rollback keeps `.synth-tmp` when restoring a backup fails
The backups there are then the only copy of the previous set; the failing path is raised as `SynthWriteError(path)`. When `HCS_DATA_DIR` is a regular file, the write fails at `data_dir.mkdir` with the `data_dir` path.

## ingestion

### 2026-11-29: [DECISION] Unknown-key drop logs name only keys in `KNOWN_FOREIGN_FIELDS`
Logging an arbitrary dropped key leaks model-chosen text (S02-AC-32), so `domain/extraction.py` logs the name only for the fixed `KNOWN_FOREIGN_FIELDS` set (`tenant_id`, `agent_ids`, `lat`, `lng`, `links`, `embedding_model`, ...) and `'<unknown_key>'` otherwise. Per-field drop logging (S02-AC-16/18) still holds.

### 2026-11-29: [DECISION] Rule-found emails and phones merge into contact keys in `pipeline._prepare`
They are not added to the hashed `CanonicalDocument`, so the A4 hash-skip step makes no rule calls (AC-11) while a text change still changes the hash.

### 2026-11-29: [CONTEXT] The splitter gives no overlap at paragraph boundaries
`RecursiveCharacterTextSplitter(chunk_size=1600, chunk_overlap=200)` yields 0 overlap at `\n\n` splits and about 140 characters only for splits inside a paragraph. S02-AC-12 tests assert `overlap > 0` only for in-paragraph splits.

### 2026-11-29: [PATTERN] Dead-letter writes sit outside the per-document `try`
Failures are collected first, then `append_dead_letters` is called, so its `StoreError` reaches the run-level handler (exit 1) instead of being swallowed by the per-document `except Exception`.

### 2026-11-29: [CONTEXT] Guard refusals reach stderr through logging's `lastResort`
No bootstrap installs a handler, so `'ingest refused'` goes to stderr via `logging.lastResort`. Tests assert stderr contains the guard message, not that it equals it.

### 2026-11-29: [PATTERN] Byte-identical chunk checks compare raw BSON
Read `contact_chunks` with `CodecOptions(document_class=RawBSONDocument)` and compare `.raw`, which is stricter than comparing decoded dicts.

## store

### 2026-11-29: [CONTEXT] Code 125 "Error connecting to Search" right after a restart (corrects foundation 2026-11-29 "Index error codes P03 handles")
On `mongodb-atlas-local:8.0.38` (mongot 1.80.0), `$listSearchIndexes` after `docker compose restart` fails with `OperationFailure` code 125 for about 2-13 s, after 1-2 `ServerSelectionTimeoutError`s; "no startup OperationFailure" holds only after `up -d --wait`. 125 is in `indexes.RETRYABLE_STARTUP_CODES`, but because it is generic only the read-only probe retries on it, never create/update calls.

### 2026-11-29: [MISTAKE] Tracebacks print source lines, so `from None` is not enough to hide driver text
`StoreUnavailable`/`StoreError` raised `from None` inside an `asynccontextmanager` keep `__cause__` None, but `traceback.format_exception` also prints each frame's source; a literal like `x[:120]` there makes `':1'` appear. Use a named constant.

### 2026-11-29: [PATTERN] `store_operation(op)` carries only the operation name
`adapters/mongo/search_store.store_operation(op)` raises `StoreError(op)`/`StoreUnavailable(op)` from None, and `api/app.py` logs `args[0]` as `operation`; `search_log` reuses it.

### 2026-11-29: [MISTAKE] `insert_many`/`insert_one` add `_id` to the caller's dicts
Integration fixtures must insert `copy.deepcopy(scenario.contacts)`/`chunks`, or the shared scenario dicts gain `_id` and later `as_domain()`/`model_validate` (extra=forbid) calls fail.

### 2026-11-29: [CONTEXT] pymongo 4.20 typing and listener quirks
A `CommandListener` passed via `create_client(event_listeners=...)` must subclass `pymongo.monitoring.CommandListener` (duck typing raises `TypeError` at construction). `list_search_indexes` yields `Mapping[str, Any]`, so wrap results in `dict()` for strict mypy.

### 2026-11-29: [CONTEXT] Secondary index name conflicts give 85/86
A pre-existing index named like a `SECONDARY_INDEXES` entry but with other keys makes `create_indexes` fail with 85/86, so bootstrap ensures one collection at a time to name it in the error. The `cli.py` argv for `bootstrap.indexes` includes the command word (`['indexes','apply','--wait']`, `['seed','contacts']`); `amain` also accepts the bare form.

## query-api

### 2026-11-29: [MISTAKE] Starlette's app-level `Exception` handler bypasses header middleware
It runs inside `ServerErrorMiddleware`, outside every `app.add_middleware` layer, so its 500 lacked CSP/nosniff. The header middleware in `api/app.py` catches unhandled exceptions itself and sends the fixed 500 through its wrapping `send`.

### 2026-11-29: [DECISION] Routes read the body with `_read_body` after the auth dependency
FastAPI decodes a declared pydantic body before solving dependencies, so no token plus malformed JSON gave 422 instead of 401. `test_s04_ac2_no_token_malformed_json_is_401` pins this.

### 2026-11-29: [DECISION] Unmappable stored documents become `StoreError`
A pydantic `ValidationError` mapping a Mongo document to its domain type is converted in the Mongo search store: on the vector path it degrades to lexical, on the lexical/hydrate path it is a 503, never a 500 with pydantic text.

### 2026-11-29: [CONTEXT] Trace `filter.location` shows the location after relaxation
For example `geohash5` after `widen_geohash5`. With `HCS_TODAY=2026-06-01`, `HeuristicChatModel` maps "open house" to `property.type=house` and "last spring" to 2026-03-01..2026-05-31, so "house with a pool on Lakeview Drive last spring" deterministically gives `[drop_timeframe, widen_geohash5, drop_features]` against Atlas.

### 2026-11-29: [PATTERN] Testing `hcs serve` and the TEST-01 guard without side effects
Monkeypatch `bootstrap.api.mongo_client` (stub with `__getitem__` and async `close`), `bootstrap.api.load_settings` (`Settings(_env_file=None)`) and `bootstrap.api.uvicorn.Server`; `main()` resolves them as module globals at call time. The "`langchain_openai` not in `sys.modules`" assertion is order-dependent, so first remove loaded `langchain_openai`/`openai` modules with `monkeypatch.delitem(sys.modules, ...)`.

## ui

### 2026-11-29: [MISTAKE] Raw-text scans of `app.js` also see comments
`Authorization` and `fetch(` must each appear exactly once, so never mention them in a comment, and a line comment right after `(` or a quote trips the S06-AC-4 protocol-relative regex. The S06-AC-26 `createElement` allow-list requires string-literal tags, so helpers take a created element (`withText(document.createElement("span"), ...)`), never a tag variable.

### 2026-11-29: [CONTEXT] `/static` is mounted only if `api/static/` exists at `create_app` time
`create_app` checks `static.is_dir()`, so the HTTP asset tests depend on the directory on disk (no `__init__.py`, R0-2).

### 2026-11-29: [PATTERN] Splitting CSS on `}` handles one level of `@media`
Take the selector as the text after the last `{` in each chunk and strip comments from it.

### 2026-11-29: [PATTERN] Fixture names and a quick JS check
ruff PT019 rejects underscore-prefixed fixtures as parameters, so declare `@pytest.fixture(name="client") def _client(api_client)` and inject `client`. `node --check app.js` plus a stub-DOM smoke script in the scratchpad (node v24 via nvm) gives a behavioural check without adding dependencies.

## eval

### 2026-11-29: [MISTAKE] Search ids in eval output break byte identity
`SearchService.search` assigns a random `search_id` (`secrets.token_hex`), so the report and stdout must never contain it (S05-AC-20). Explain probes use the ids in memory only.

### 2026-11-29: [CONTEXT] Adversarial hand rows must be lowercase, scope-only text
With the fake provider, a capitalised word (for example "SYSTEM") becomes a `HeuristicChatModel` `name_fragment`, and a vocabulary word (pool, garage, sell) becomes a feature or intent, each a real S05-AC-24 `filter.*` difference against `base_query`. `eval/golden_hand.jsonl` adversarial rows inject lowercase scope-only text.

### 2026-11-29: [CONTEXT] Where the seed-42 gate margin comes from
Hybrid routes name and typo queries to the lexical baseline, so it ties lexical there and the `>=` rules pass on equality; the margin comes from `location_only` and `descriptive`, where lexical scores 0. Non-gating: descriptive hybrid MRR (0.60) is below semantic-only (0.91).

### 2026-11-29: [CONTEXT] Eval timings against atlas-local
A full `hcs eval --gate` on seed 42 (84 golden rows x 3 modes x 4 users plus explain probes) takes about 13 s; the unreachable-URI case waits `STARTUP_RETRY_S` (about 30 s), so `-m eval` takes about 65 s.

### 2026-11-29: [MISTAKE] Patching `adapters.mongo.client.create_client` does not reach `bootstrap.common.mongo_client`
It binds `create_client` at import, so `bootstrap/eval` calls `mongo_client_module.create_client(...)` directly so hermetic `main([])` tests can stub the client.

### 2026-11-29: [PATTERN] Shared helpers via a `kit` fixture
With `--import-mode=importlib` and no `tests/unit/eval/__init__.py`, conftest cannot be imported, so helpers are exposed as a `kit` fixture (a `SimpleNamespace`).
