# Verification: PLAN-SPEC-04-query-places, query-side gazetteer fallback (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-04-query-places.md   **Phase(s):** P04f   **BASE_SHA:** 9e711c5

## Summary

| Status | Count |
|---|---|
| Implemented | 4 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes | 0 attributable to P04f (2 upstream spec/ADR amendments listed for the record) |

Phase-wide checks: ruff check passed (`All checks passed!` on the 10 DoD paths), ruff format --check passed (`10 files already formatted`), mypy src passed (`Success: no issues found in 82 source files`), lint-imports passed (`Contracts: 10 kept, 0 broken.`), and the hermetic suite passed (`1085 passed, 218 deselected`). Docker atlas-local was up (`vector_rag_llm_search-atlas-1 Up 23 hours (healthy)`).

DoD collect check: `pytest --collect-only -q -k "test_s04_ac54_ or test_s04_ac55_ or test_s04_ac56_ or test_s04_ac57_ or test_s04_ac58_ or s02_ac41_pipeline_uses_shared"` collected 28 tests. Every one of S04-AC-54..58 has tests, and the list includes `tests/integration/test_search_planted.py::test_s04_ac55_planted_location_only_found_without_model_location`.

## Per-task status

### P04f-T1: Shared fine-first mention rule in domain; ingestion reuses it
- **Status:** Implemented
- **Files:** `src/contact_search/domain/filters.py`, `src/contact_search/ingestion/pipeline.py`, `tests/unit/query/test_location_filter.py` and `tests/unit/ingestion/test_pipeline_places.py` all exist.
- **Criteria:**
  - `first_place_mention` in domain/filters: PASS. `filters.py:318: def first_place_mention(mentions: Sequence[GeoMatch]) -> GeoMatch | None:`. The docstring cites S02-AC-41 and S04-AC-54, and the body is the moved `_first_mention` body (`if mention.precision == "fine"` ... `return mentions[0] if mentions else None`).
  - The ingestion private copy is removed and the shared rule is used: PASS. `grep _first_mention pipeline.py` finds no match. Line 41 has `from contact_search.domain.filters import first_place_mention` and line 411 has `match = first_place_mention(mentions)`. The diff touches only the import, the deleted function and the call site.
  - S04-AC-54 rule tests: PASS. The 4 `test_s04_ac54_first_place_mention_*` tests are collected in `test_location_filter.py`.
  - S02-AC-41 single source: PASS. `test_s02_ac41_pipeline_uses_shared_fine_first_rule` asserts `not hasattr(pipeline, "_first_mention")` and `pipeline.first_place_mention is filters.first_place_mention`.
  - S02-AC-37..42 and AC-11 regression: PASS. The ingestion tests are unchanged apart from the one added test.
- **Tests:** the T1 test command passed (`38 passed, 174 deselected`).

### P04f-T2: Location step fallback and `location_source` in the semantic branch
- **Status:** Implemented
- **Files:** `src/contact_search/query/semantic.py`, `tests/unit/query/test_semantic.py` and `tests/unit/query/test_location_fallback.py` (new, untracked) all exist.
- **Criteria:**
  - `type LocationSource = Literal["model", "gazetteer_fallback"]`: PASS (`semantic.py:66`).
  - `SearchPlan.location_source` and `SemanticOutcome.location_source`: PASS (`semantic.py:81` and `:103`). Both are filled: `location_source=source` at `:212` and `location_source=plan.location_source` at `:312`.
  - The fallback runs only when `location is None`, scans `normalized` under `asyncio.timeout_at(deadline)` (`:197`), maps a timeout to `_degrade("timeout", "geocode", ...)`, and logs `location_fallback_unavailable` with `reason="geocoder_error"` on other errors (`:224`). The pick uses `first_place_mention` (`:201`). PASS.
  - The module docstring paragraph cites S04-AC-54..S04-AC-58 and the ADR-009 amendment: PASS (lines 15-22).
  - The 3 existing tests were updated as the plan specifies: PASS. The diff shows `PLACE_FREE_QUERY` added. `test_s04_ac15` now expects Lakeview Drive's 9 geohash6 cells. `test_s04_ac21` gained a third half (fallback on `POOL_QUERY`, `gazetteer_fallback`, the drop log kept). The `test_ac05` Atlantis half now uses the place-free query.
  - The S04-AC-54 branch tests (hollowmere, fine_beats_earlier_coarse, two_fine, coarse_only, no_place, not_geocodable_and_malformed, cached, scan_error, scan_timeout) are all collected: PASS.
- **Tests:** the T2 test command passed (`28 passed, 23 deselected`).

### P04f-T3: Trace member `location_source` and service-level behaviour
- **Status:** Implemented
- **Files:** `src/contact_search/query/service.py`, `tests/unit/query/test_service_modes.py` and `tests/unit/query/test_location_fallback.py` all exist.
- **Criteria:**
  - `_Run.location_source` (`service.py:91`) is set at every `_Run(` site (`:211/216`, `:228/233` None; `:306/311` and `:350/355` `outcome.location_source`; `:319/324` and `:341/346` `_plan_source(...)`). `_plan_source` is at `:135`. PASS.
  - The trace has a top-level `"location_source": result.location_source` (`:183`): PASS.
  - The HTTP and record shapes are unchanged: PASS. `grep -rn location_source src/contact_search/api src/contact_search/domain/contracts.py src/contact_search/eval` finds no match, and `test_s04_ac58_http_and_record_shapes_unchanged` passes.
  - S04-AC-55, 56, 57 and 58 tests are collected: PASS. They are `test_s04_ac55_fallback_equals_model_location` (5 parametrised rows, one with features), `test_s04_ac55_fallback_fine_relaxes_coarse_never`, `test_s04_ac56_model_location_never_overridden`, the four `test_s04_ac57_*` tests and the two `test_s04_ac58_*` tests.
  - S04-AC-46 updated test: PASS. `lexical.trace == {"scope", "filter": None, "location_source": None, "relaxations": []}` and `hybrid.trace["location_source"] == "model"`.
- **Tests:** the T3 test command passed (`93 passed, 278 deselected`).

### P04f-T4: Integration on planted data, full suites and the fake eval gate
- **Status:** Implemented
- **Files:** `tests/integration/test_search_planted.py` exists, with the added test.
- **Criteria:**
  - S04-AC-55 integration test: PASS. The added test uses `build_geocoder(settings)` and a `HeuristicChatModel(..., parse_script=script)` over `p.cases("location_only")`. It calls `services.search.run(auth, case["query"], "hybrid")`, checks `location_source != "gazetteer_fallback"`, and runs the `_evidence_problems` and `_out_of_scope` checks.
  - Integration regression: PASS. `uv run pytest -q -m integration tests/integration/test_search_planted.py` gave `6 passed in 3.83s`, and `uv run pytest -q -m integration` gave `211 passed, 1092 deselected`.
  - Fake eval gate: PASS. `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out $TMPDIR/eval_report_p04f.json` printed `gate PASS (12 rules)` and `safety access_control 0/1008 explain 0/204 adversarial 0/72`, and exited 0. The plan's comparison command printed `all cells unchanged` and exited 0.
  - `data/eval_report.json` was not overwritten: PASS. Its shasum was `343dd4d7...` both before and after the run.
  - S05-AC-15 eval marker: PASS. `uv run pytest -q -m eval tests/eval` gave `7 passed`.
- **Tests:** all 5 T4 commands passed.

## Orphaned changes

Changed files are `git diff --name-only 9e711c5` plus untracked files. The wave union is the P04f owned paths plus `plans/PLAN-SPEC-04-query-places.md`.

- The 10 owned files, plus the untracked `tests/unit/query/test_location_fallback.py`, are owned by P04f.
- `plans/PLAN-SPEC-04-query-places.md` (untracked) is the plan under verification and is in the wave union.
- `specs/SPEC-04-query-api.md` and `docs/adr/ADR-009-offline-gazetteer.md` (both modified) are outside the P04f owned paths, but the P04f implementer did not make these changes:
  - They are the spec and ADR amendments that the plan header names as its inputs: S04-AC-54..58, S04-Q26, and "ADR-009 Amendment 2026-11-29".
  - At BASE_SHA, SPEC-04 contains `S04-AC-54` 0 times and now contains it 21 times. ADR-009 contained `Amendment` 0 times and now contains it once.
  - The mtimes show both files were written before the plan and the code: spec 23:27:19, ADR 23:27:36, plan 23:38:33, first code edit 23:39.
  - This matches the precedent in VERIFICATION-P04d and VERIFICATION-P02c. They are listed for the record and belong in the same checkpoint commit.
- There are no changes to `pyproject.toml`, `uv.lock`, `tests/fakes/**`, `src/contact_search/eval/**`, `ports.py`, `api/**`, `eval/**`, `data/**` or `tests/conftest.py`. The command `git diff --name-only 9e711c5 -- <those paths>` printed nothing.

## Not covered (informational, from the plan's Open questions)
- Open question #7: the live OpenAI check (10 searches of "people living by Hollowmere" under `HCS_MODEL_PROVIDER=openai`) is not in the DoD and was not run, because it needs the network and an API key. It stays open until the user runs it by hand.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |
