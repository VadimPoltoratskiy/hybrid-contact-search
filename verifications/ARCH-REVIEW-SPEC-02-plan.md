# ARCH-REVIEW SPEC-02 (plan-review)

Plan: `plans/PLAN-SPEC-02.md` (P02a wave 1, P02b wave 2). Spec: `specs/SPEC-02-ingestion.md` (approved).

## Checks performed

1. **Layer placement.** All P02a files sit in the right layers. `domain/{hashing,rules,extraction,entity_resolution}` use only stdlib, pydantic and rapidfuzz (ARCH-01). In `ingestion/*`, pyarrow appears only in `extract.py` and `langchain_text_splitters` only in `chunking.py`, which are the two allowed ARCH-03a exceptions. `ingestion/*` reaches the store and the models only through PLAN-00 ports, and `read_source` is passed as a plain callable rather than a new port (python-architecture §3.6). `bootstrap/ingest.py` is the only module that imports `config` or `adapters` (ARCH-06). Nothing in the plan needs `query`, `api` or `adapters` from `ingestion`.
2. **Owned paths.** They match the BLUEPRINT DAG:
   - P02a owns `domain/{hashing,rules,extraction,entity_resolution}`, `ingestion/**`, `tests/fakes/ingest`, read as the module `tests/fakes/ingest.py` (OQ-3), and `tests/unit/ingestion/**`.
   - P02b owns `bootstrap/ingest.py` and `tests/integration/test_ingestion_idempotency.py`.
   - Wave 1: these paths are disjoint from P01 (`synth/**`, `bootstrap/synth.py`, `tests/unit/synth/**`), P03 (`mongo/{ingest_store,contact_directory,indexes,seed}`, `indexes/*.json`, `bootstrap/indexes.py`, `tests/integration/test_store_*.py`, `tests/unit/store`) and P04a (`domain/{filters,router,security,fusion,relaxation}`, `query/**`, `api/{app,auth,schemas,routes}`, `tests/fakes/search/**`, `tests/unit/{query,api}`).
   - Wave 2: disjoint from P04b and P06.
   - No P00-only file is edited, and no dependency is added. R7 confirms that pyarrow, rapidfuzz and langchain-text-splitters are already in A.8 and pinned in PLAN-00.
3. **AC coverage.** `grep` over the spec gives AC-10, AC-11, AC-12 and S02-AC-1..36. Every one maps to at least one task with a named `test_acNN_*` or `test_s02_acK_*` test (AC coverage table, lines 842-883). The integration counterparts named in the spec's Traceability (AC-10/11/12, S02-AC-6/10/25/29/30/33/34/36) are present in P02b-T2 and T3.
4. **Test commands.**
   - Hermetic commands use `uv run pytest` on owned paths without an integration marker.
   - Integration commands use `-m integration` after `docker compose up -d --wait`.
   - `-k` patterns end in an underscore (`s02_ac2_`, `test_ac10_`), so they do not over-select `s02_ac20_` or `test_s02_ac10_`.
   - Fixture scoping against the P00 autouse `_hermetic_env` is handled explicitly: a module-level `MonkeyPatch.context`, and fail-not-skip.
5. **Constitution.**
   - **P1:** S02-AC-34 (read-only directory, `contacts` unchanged).
   - **P3/SEC-P3:** raw `extract_signals` output goes straight into `validate_signals` with per-field drops. Scope, link and coordinate keys are dropped, and geo comes only from the gazetteer.
   - **P4:** hash skip, write before commit, crash replay, monotonic watermark.
   - **P5:** rules first, at most one model call per document, leftovers only.
   - **P6:** stored text has no header and keeps `source` and `event_date`.
   - **P7:** no synonym map, and the manifest is read only by tests.
   - **SEC-INJ:** the run id is regex-checked before any lookup.
   - **SEC-P2/SEC-UI/P1-LEX:** not applicable to ingestion.
6. **Wave ordering.** P02a depends only on P00. P02b depends on P02a, P03 and P01 (all wave 1, see OQ-2). No task depends on output from the same or a later wave.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| 1 | WARNING | SEC-LEAK / P4 | `plans/PLAN-SPEC-02.md:516`, `:567`, `:716` | T10 step 6 handles only "`StoreUnavailable` from any store call exits 1". P02b-T1 says to "Catch `ConfigError` by its P00 class only". PLAN-00 and P03 also raise `StoreError` (the base class of `StoreUnavailable`) for every other PyMongoError, so a `StoreError` from `record_run`, `get_watermarks`, `set_watermark`, `iter_chunks`, `get_run` or `latest_run_id` escapes with a traceback. That breaks Contracts 10, which the plan restates at lines 575-576 and 717-718: exit codes 0/1/2 only, no stack trace. T9 (line 516) says the per-document `except Exception` "always dead-letters", which contradicts T10 for `StoreUnavailable`. No stage or reason from the closed enums is given for `GeocoderError` (A7) or a per-document `StoreError` from `get_doc_states`. | Re-raise `StoreUnavailable` from the per-document boundary. Catch `StoreError` at run level and exit 1 with a code-only stderr line and watermarks unchanged. Map `GeocoderError` to no match (S02-AC-21) and a `get_doc_states` `StoreError` to a named stage and reason. Add a hermetic test, for example `test_s02_ac5_store_error_exit_1_no_traceback` with `raise_on={"record_run": StoreError(...)}`. | MEDIUM |
| 2 | SUGGESTION | P4 | `plans/PLAN-SPEC-02.md:690-697` | The steps build the client (step 5) before `asyncio.run` (step 9) and close it "in `finally`". The gotcha at 711-713 says to create it inside the coroutine and `await client.close()`. | Use PLAN-00 `bootstrap.common.mongo_database(settings)` inside a single `async def` driven by `asyncio.run`. | MEDIUM |
| 3 | SUGGESTION | P1..P7 (consistency) | `plans/PLAN-SPEC-02.md:242` | T5 defines its own `normalise_name(s)` (NFKD, strip marks, casefold, collapse whitespace). PLAN-00 already provides `domain.normalize.normalize_name` as "the normalised full name of SPEC-01, SPEC-02 and SPEC-03". | Import the P00 function so the JW 0.9 boundary (S02-AC-23) cannot drift from the seed and synth normalisation. | MEDIUM |

## Verdict
ISSUES FOUND: 3 (0 CRITICAL, 1 WARNING, 2 SUGGESTION).

Checked: plan-review of `plans/PLAN-SPEC-02.md` (P02a, P02b) against ARCH-01..08, TEST-01, SEC-P3, SEC-INJ, SEC-LEAK, SEC-SECRET and P1-P7; owned-path disjointness against PLAN-SPEC-01/03/04 (wave 1) and PLAN-SPEC-04 P04b and PLAN-SPEC-06 (wave 2); AC coverage for AC-10/11/12 and S02-AC-1..36; `-k`/marker plausibility; PLAN-00 port, type and fixture signatures (`IngestStore`, `ContactDirectory`, `GeoMatch.precision`, `HeuristicChatModel`, `HashingEmbedder.model_id`, `ConfigError`, `atlas_module_db_name`).
