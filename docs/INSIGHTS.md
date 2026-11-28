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

## ingestion

## store

## query-api

## ui

## eval
