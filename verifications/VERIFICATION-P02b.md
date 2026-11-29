# Verification: PLAN-SPEC-02 Ingestion pipeline, phase P02b (iteration 3)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-02.md   **Phase(s):** P02b   **BASE_SHA:** 10ddf2225df67a4e20ccf3ab3716ba25c82e9534

Docker: `vector_rag_llm_search-atlas-1` is up and healthy (`docker compose up -d --wait` -> `Healthy`), so every integration item was run.

Since iteration 2: no P02b file changed. `src/contact_search/bootstrap/ingest.py` (114 lines, mtime 13:42:32) and `tests/integration/test_ingestion_idempotency.py` (751 lines, mtime 13:42:51) both predate the iteration-2 report (13:48:04). The root-cause sources are also unchanged: `git diff --stat 10ddf22 -- src/contact_search/synth src/contact_search/ingestion src/contact_search/domain` is empty. The results match iteration 2 exactly, so this iteration made **no progress**: the same two AC-12 integration failures remain.

## Summary

| Status | Count |
|---|---|
| Implemented | 1 (P02b-T1) |
| Partial (tests fail or criterion incomplete) | 2 (P02b-T2, P02b-T3) |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes | 0 |

Phase-wide checks:
- `ruff check` (owned paths): pass. `All checks passed!`
- `ruff format --check` (owned paths): pass. `2 files already formatted`
- `mypy src`: pass. `Success: no issues found in 73 source files`
- `lint-imports`: pass. `Contracts: 10 kept, 0 broken.`
- Hermetic suite `uv run pytest -q -m "not integration and not eval"`: `748 passed, 209 deselected`.

## Per-task status

### P02b-T1: Composition root `bootstrap/ingest.py`
- **Status:** Implemented
- **Files:** `src/contact_search/bootstrap/ingest.py`: exists
- **Criteria:**
  - `parse_args` runs first, and a UsageError exits 2 before settings load: PASS. Evidence: `ingest.py:88` (`pipeline.parse_args(args)`) comes before `ingest.py:94` (`settings = load_settings()`). `test_s02_ac33_usage_error_before_settings` passes.
  - A `ConfigError` exits 2 with `error: <message>`: PASS. Evidence: `ingest.py:96`, `ingest.py:102`. `test_s02_ac33_missing_gazetteer_refuses` passes.
  - The client is built inside the `asyncio.run` coroutine and closed in `finally`: PASS. Evidence: `ingest.py:101` (`asyncio.run(_run(...))`), `ingest.py:82` (`await client.close()`).
  - The adapters, the read source and the clock are wired as the plan states: PASS. Evidence:
    - `MongoIngestStore(db, embed_dims=settings.embed_dims)` (`:69`);
    - `MongoContactDirectory(db)` (`:70`);
    - `functools.partial(extract.read_window, settings.data_dir)` (`:74`);
    - `datetime.combine(settings.today, time(0, 0), UTC)` (`:50`).
  - A `StoreError` exits 1 with a code-only line: PASS. Evidence: `ingest.py:105`. `test_s02_ac5_store_unreachable_exit_1_without_uri` passes.
  - A malformed URI gives a config refusal (exit 2, setting name only): PASS. Evidence: `ingest.py:37, 65`. `test_s02_ac5_malformed_uri_exit_2_without_uri` passes for `invalid_scheme`, `no_host` and `bad_port`.
- **Tests:** the test command `uv run lint-imports && uv run mypy src && uv run python -c "import contact_search.bootstrap.ingest, sys; assert 'langchain_openai' not in sys.modules"` passes. Output: `10 kept, 0 broken` / `no issues found in 73 source files` / `exit=0`.

### P02b-T2: Integration, run lifecycle on atlas-local (batch 1)
- **Status:** Partial
- **Files:** `tests/integration/test_ingestion_idempotency.py`: exists
- **Criteria:**
  - AC-12: the run-1 DLQ equals the planted batch-1 `corrupt_rows`. **FAIL**. Evidence: `{'unexpected': [('open_house_signins:OH-00044', 'normalise', 'empty_text'), ('open_house_signins:OH-00088', 'normalise', 'empty_text'), ('open_house_signins:OH-00182', 'normalise', 'empty_text')], 'missing': set()}`
  - AC-11: run 2 prints `upserted=0` and its digest equals D1. PASS.
  - AC-10: the retry prints `retry_of=run-000001` with the same digest, and no `chunk_id` is duplicated. PASS.
  - S02-AC-6: output format and reconciliation. PASS.
  - S02-AC-10: no chunk without an agent. PASS.
  - S02-AC-25: links are consistent, each chunk has a single agent, and the adversarial rows behave as planted. PASS.
  - S02-AC-34: `contacts` and `contacts_search` are untouched. PASS.
  - S02-AC-18: injection rows keep their scope. PASS.
- **Tests:** all 8 named tests are collected. The test command (`-k "test_ac10_ or test_ac11_ or test_ac12_ or s02_ac6_ or s02_ac10_ or s02_ac18_ or s02_ac25_ or s02_ac34_"`) gives `2 failed, 8 passed, 12 deselected`. The failures are `test_ac12_run1_dlq_equals_planted_corrupt_rows` and `test_ac12_batch2_corrupt_row_dead_lettered`; the second is selected by `test_ac12_`.
- **Root cause (unchanged since iteration 1, outside every owned path in this wave):**
  - P01 synth emits `open_house_signins` rows whose `name`, `comment` and `address_free` are all blank, and does not list them in the manifest's `corrupt_rows`.
  - P02a correctly dead-letters those rows as `normalise`/`empty_text` (SPEC-02 Contracts 1, S02-AC-9).
  - The P02b test asserts the plan criterion as written. Closing the gap needs either a P01 change to synth or the manifest, or a spec decision.

### P02b-T3: Integration, batch-2 changes, shrink-delete and guards
- **Status:** Partial
- **Files:** `tests/integration/test_ingestion_idempotency.py`: exists
- **Criteria:**
  - S02-AC-30: shrink-delete, `chunks_deleted >= 1` and `last_run_id` equal to run 3. PASS.
  - AC-11 (batch 2): `resaved` and `noncontracted_only` rows are skipped and their chunks are byte-identical. PASS.
  - AC-12 (batch 2): the run-3 DLQ equals the batch-2 corrupt `crm_activity` rows. **FAIL**. Evidence: `{'unexpected': [('open_house_signins:OH-00242', 'normalise', 'empty_text')], 'missing': set()}`. Same root cause as T2.
  - S02-AC-29: the dimension guard. PASS (`test_s02_ac29_dimension_guard_refuses` and `test_s02_ac29_missing_vector_index_refuses`).
  - S02-AC-36: the embedding-model guard, for a foreign and a missing model. PASS.
  - S02-AC-33: an unknown retry window exits 2 and creates no run. PASS.
  - Missing-gazetteer config refusal. PASS.
- **Tests:** all named tests are collected. The test command (`-k "s02_ac29_ or s02_ac30_ or s02_ac33_ or s02_ac36_ or batch2"`) gives `1 failed, 9 passed, 12 deselected`. The failure is `test_ac12_batch2_corrupt_row_dead_lettered`.

### Definition-of-done extras (P02b)
- The full file, `uv run pytest -q -m integration tests/integration/test_ingestion_idempotency.py`, gives `2 failed, 20 passed in 26.17s`. Both failures are the AC-12 tests.
- `uv run pytest --collect-only -q -m integration -k "test_ac10_ or test_ac11_ or test_ac12_ or s02_ac29_ or s02_ac36_"` gives `9/957 tests collected (948 deselected)`.
- The BLUEPRINT e2e excerpt was not re-run, because no P02b code changed. The full integration file drives the same synth, indexes, seed and three-run sequence through `cli.main`, and AC-10 and AC-11 pass there.

## Orphaned changes
- None.
  - `git diff --name-only 10ddf2225df67a4e20ccf3ab3716ba25c82e9534` is empty.
  - Every untracked file falls inside the wave's owned-path union:
    - P02b: `bootstrap/ingest.py`, `tests/integration/test_ingestion_idempotency.py`;
    - P04b: `adapters/mongo/{pipelines,search_store,search_log}.py`, `bootstrap/api.py`, `tests/unit/adapters/*`, `tests/integration/test_search_*.py`, `tests/integration/test_access_control.py`;
    - P06: `api/static/*`, `tests/unit/api/test_static.py`;
    - plus the workflow reports under `verifications/`.
  - `pyproject.toml`, `uv.lock` and the frozen eval data are unchanged.

## Verdict

**GAPS FOUND** (no progress since iteration 2)

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| P02b-T2 | The AC-12 batch-1 test still fails. The run-1 DLQ has 3 `open_house_signins` `normalise`/`empty_text` records that are not in the manifest's batch-1 `corrupt_rows`. The root cause is P01 synth (blank sign-in rows that are not planted), outside this wave's owned paths. It needs a P01 fix or a spec decision. Iteration 3 made no progress (no file changed) | `test_ac12_run1_dlq_equals_planted_corrupt_rows`: `unexpected: OH-00044, OH-00088, OH-00182 (normalise, empty_text)` |
| P02b-T3 | The AC-12 batch-2 test still fails. The run-3 DLQ has an extra `open_house_signins:OH-00242` `normalise`/`empty_text` record. Same root cause | `test_ac12_batch2_corrupt_row_dead_lettered`: `unexpected: [('open_house_signins:OH-00242', 'normalise', 'empty_text')]` |
