# Verification: PLAN-SPEC-04-timeout, startup warm-up and location-aware degraded response (iteration 1)

**Date:** 2026-11-30   **Plan:** plans/PLAN-SPEC-04-timeout.md   **Phase(s):** P04g   **BASE_SHA:** ae9fbc9

## Summary

| Status | Count |
|---|---|
| Implemented | 7 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes (attributed to P04g) | 0 |

Phase-wide: ruff check pass (21 owned files, "All checks passed!"; also `ruff check src tests` pass),
ruff format --check pass ("21 files already formatted"), mypy pass ("Success: no issues found in 83
source files"), lint-imports pass ("Contracts: 10 kept, 0 broken").
Hermetic suite `uv run pytest -q -m "not integration and not eval"`: 1140 passed, 219 deselected
(1 warning: the expected `getaddrinfo` block in `test_s00_ac9_tcp_blocked_for_unmarked_tests`).
Docker atlas-local was up (healthy); integration and eval checks were run, not skipped.

## Per-task status

### P04g-T1: Degraded fusion in domain
- **Status:** Implemented
- **Files:** `src/contact_search/domain/fusion.py`: exists; `tests/unit/query/test_fusion.py`: exists
- **Criteria:**
  - S04-AC-64 domain half, `fuse_degraded_place`: PASS. Evidence: `fusion.py:237: def fuse_degraded_place(`; docstring cites S04-AC-64, S04-Q28, ADR-014 (lines 21, 24, 244).
  - `rrf` and existing functions unchanged: PASS. Evidence: `git diff ae9fbc9 -- domain/fusion.py` has no removed lines (additions only).
- **Tests:** `-k test_s04_ac64_` in test_fusion.py collected 4 (`worked_example`, `place_is_a_set`, `caps_at_twenty`, `empty_place_equals_positional_baseline`); test command: 34 passed, 18 deselected.

### P04g-T2: Coarse place query reaches Atlas and the fake store
- **Status:** Implemented
- **Files:** `adapters/mongo/pipelines.py`, `tests/unit/adapters/test_pipelines.py`, `tests/fakes/search/stores.py`, `tests/unit/query/test_fakes_search.py`: all exist
- **Criteria:**
  - S04-AC-63 pipeline (coarse-only becomes the only `should`, scope-only filter; `None` when no should and no coarse): PASS. Evidence: `pipelines.py:119-126` `coarse_only = not should` / `if spec.coarse is None: return None` / `should.append(_coarse_clause(spec.coarse))` / `if spec.coarse is not None and not coarse_only: filters.append(...)`; docstring updated (line 88). Diff touches only `lexical_pipeline`.
  - Fake coarse-only scoring 1.0: PASS. Evidence: `stores.py:143-150` `coarse_only = (...)` / `return 1.0`.
  - S04-AC-10 updated test: PASS. `test_s04_ac10_empty_should_returns_none` collected.
- **Tests:** `test_s04_ac63_coarse_only_place_pipeline[zip|city]`, `test_s04_ac63_near_only_place_pipeline`, `test_s04_ac63_fake_coarse_only_query_matches_place` collected; test command: 14 passed, 8 deselected.

### P04g-T3: Shared scan, place query builder and abandon-on-timeout calls
- **Status:** Implemented
- **Files:** `src/contact_search/query/semantic.py`, `tests/unit/query/test_degraded_place.py`: exist
- **Criteria:**
  - `call_until` with strong-ref set and done-callback: PASS. Evidence: `semantic.py:83 _ABANDONED: set[asyncio.Task[Any]] = set()`, `:95 task.add_done_callback(_forget)`, `:98 async def call_until[T](...)`.
  - parse and embed calls use `call_until`: PASS. Evidence: `semantic.py:200 raw = await call_until(`, `:306 raw_vector = await call_until(`.
  - `scan_location`, `place_lexical_query`: PASS. Evidence: `semantic.py:259 async def scan_location(...)`, `:381 def place_lexical_query(location: LocationPlan) -> LexicalQuery:`.
  - Module docstring cites S04-AC-63, S04-AC-66, ADR-014: PASS (`semantic.py:28`).
- **Tests:** `test_s04_ac66_parse_call_abandoned_at_bound`, `test_s04_ac66_embed_call_abandoned_at_bound`, `test_s04_ac63_place_lexical_query_shapes` collected; test command: 34 passed, 47 deselected (includes S04-AC-54..56 regressions).

### P04g-T4: Degraded branch in the query service
- **Status:** Implemented
- **Files:** `query/service.py`, `test_degraded_place.py`, `test_service_degraded.py`, `test_service_hybrid.py`, `test_location_fallback.py`: all exist
- **Criteria:**
  - Degraded branch scans, runs place query, fuses, trace `gazetteer_fallback`, logs `degraded_place_unavailable`: PASS. Evidence: `service.py:351 async def _degraded(...)`, `:362 scan_location`, `:388 fuse_degraded_place(`, `:401 location_source="gazetteer_fallback"`, `:412 place_lexical_query(location)`, `:432 "degraded_place_unavailable"`.
- **Tests (collected):** S04-AC-63 (olive_way, coarse x2, fine_first, every_ac9_cause x7, uses_scanned_place), S04-AC-64 (service_worked_example, caps_results_at_twenty), S04-AC-65 (3), S04-AC-66 (no_model_or_vector_call, stubborn_parse_does_not_delay), S04-AC-67 (2), S04-AC-68 (1), `test_ac09_place_query_returns_only_lexical_lists` x4, `test_s04_ac34_place_shape_and_log`, updated `test_s04_ac57_no_scan_on_baseline_paths`, `test_s04_ac49_baseline_and_flag_off_unchanged`. Test command: 131 passed, 469 deselected.

### P04g-T5: Warm-up in the query layer
- **Status:** Implemented
- **Files:** `src/contact_search/query/warmup.py` (new): exists; `query/service.py`; `tests/unit/query/test_warmup.py` (new): exists
- **Criteria:**
  - Constants, type alias, `warm_up_models` with `asyncio.gather`, `model_warmup_failed` log: PASS. Evidence: `warmup.py:19 WARMUP_TIMEOUT_S: Final = 10.0`, `:21 WARMUP_QUERY`, `:22 WARMUP_EMBED_TEXT`, `:24 type WarmupCall = Literal["parse", "embed"]`, `:46 "model_warmup_failed"`, `:61 asyncio.gather(`.
  - Imports only stdlib, `ports`, `query.semantic`: PASS (`warmup.py:10-17`).
  - `SearchService.warm_up` with flag-off short-circuit: PASS. Evidence: `service.py:236 async def warm_up`, `:242 if not self._settings.semantic_enabled:`, `:244 await warm_up_models(...)`.
- **Tests:** `test_s04_ac59_*` x3, `test_s04_ac60_failures_logged_not_raised`, `test_s04_ac61_warm_up_leaves_no_search_state`, `test_s04_ac62_flag_off_makes_no_call` collected; test command: 6 passed.

### P04g-T6: Wire the warm-up at API start and eval start
- **Status:** Implemented
- **Files:** `api/app.py`, `bootstrap/api.py`, `bootstrap/eval.py`, `tests/unit/api/test_startup_hook.py` (new), `tests/unit/adapters/test_serve_entry.py`, `tests/unit/eval/test_bootstrap_eval.py`: all exist
- **Criteria:**
  - Optional `startup` hook, lifespan only when given, `startup_hook_failed` with `error_type`: PASS. Evidence: `app.py:162 def _startup_lifespan(`, `:171 "startup_hook_failed"`, `:186 startup: StartupHook | None = None`, `:188 lifespan = _startup_lifespan(startup) if startup is not None else None`. Imports stdlib/fastapi/starlette/query/domain only.
  - `_serve` passes hook only with flag on: PASS. Evidence: `bootstrap/api.py:176 startup=services.search.warm_up if settings.semantic_enabled else None,` (only change in that file).
  - Eval preflight-then-warm-up: PASS. Evidence: `bootstrap/eval.py:114 def wants_warm_up`, `:119 async def run_preflight_and_warm_up(`, `:131 if failure is None and warm is not None:`, `:201 warm=services.search.warm_up if wants_warm_up(opts.modes) else None`.
- **Tests:** test_startup_hook.py (ac59 x2, ac60, ac62), test_serve_entry.py (ac59, ac62 x2), test_bootstrap_eval.py (ac59, ac60 x2, ac62) collected; test command: 53 passed, 108 deselected.

### P04g-T7: Integration on planted data, full suites and the fake eval gate
- **Status:** Implemented
- **Files:** `tests/integration/test_search_planted.py`: exists
- **Criteria:**
  - New integration test with `parse_timeout_ms=0`, `run(..., "hybrid")`, `gazetteer_fallback`, explicit `c_10067` for `pc_brk_001_location_only_01`: PASS. Evidence: lines 311, 326, 331, 340-343.
  - S04-AC-63 integration: PASS. `-m integration -k test_s04_ac63_` collected `test_s04_ac63_forced_degrade_returns_place_contacts`; `pytest -q -m integration tests/integration/test_search_planted.py`: 7 passed.
  - Integration regression: PASS. `pytest -q -m integration`: 212 passed (211 planning baseline + 1 new).
  - Fake eval gate: PASS. `hcs eval --modes lexical,semantic,hybrid --gate --out $TMPDIR/eval_report_p04g.json` (TMPDIR = session scratchpad): `gate PASS (12 rules)`, `safety access_control 0/1008 explain 0/204 adversarial 0/72`, `exit 0 (success)`; comparison command: `all cells unchanged`. `data/eval_report.json` not overwritten (mtime 2026-11-30 00:06, before this phase).
  - S05-AC-15 eval marker: PASS. `pytest -q -m eval tests/eval`: 7 passed.

### Definition-of-done collect check
`pytest --collect-only -q -k "test_s04_acNN_"` lists tests for each of S04-AC-59..68 (59: 7, 60: 4, 61: 1, 62: 5, 63: 18 incl. integration, 64: 6, 65: 3, 66: 4, 67: 2, 68: 1).

## Orphaned changes

None attributed to P04g. `git diff --name-only ae9fbc9` plus untracked files show four paths outside
the P04g owned-path union:

- `specs/SPEC-04-query-api.md` (modified, mtime 15:29:42)
- `docs/adr/README.md` (modified, mtime 15:30:03; adds the ADR-014 row only)
- `docs/adr/ADR-014-parse-timeout-resilience.md` (new, mtime 15:30:10)
- `plans/PLAN-SPEC-04-timeout.md` (new, mtime 16:08:41; the plan under verification)

These are the SDD inputs this plan cites in its header (amended SPEC-04 ACs S04-AC-59..68, ADR-014)
and the plan itself, produced by the spec-creator and implementation-planner steps. All four
predate the first implementer write (`domain/fusion.py` mtime 16:10:12). Responsible step:
spec / ADR / plan authoring, not P04g. No change to `pyproject.toml`, `uv.lock`, `ports.py`,
`config.py`, `domain/models.py`, `domain/filters.py`, `api/routes.py`, `api/schemas.py`,
`api/static/**`, `src/contact_search/eval/**`, `indexes/**`, `tests/fakes/search/{app,models,geocoder,scenario}.py`,
or `eval/golden_hand.jsonl`. They should be committed together with this phase's checkpoint.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |
