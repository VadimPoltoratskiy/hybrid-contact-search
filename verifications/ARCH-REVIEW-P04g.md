# ARCH-REVIEW SPEC-04 (P04g, parse-timeout resilience): code-review

**Mode:** code-review. **BASE_SHA:** `ae9fbc9`. **Plan:** `plans/PLAN-SPEC-04-timeout.md`, phase P04g.

**Files in scope:** files changed or untracked since the base, limited to the paths P04g owns:
- Source: `src/contact_search/domain/fusion.py`, `src/contact_search/query/semantic.py`, `src/contact_search/query/service.py`, `src/contact_search/query/warmup.py` (new), `src/contact_search/api/app.py`, `src/contact_search/adapters/mongo/pipelines.py`, `src/contact_search/bootstrap/api.py`, `src/contact_search/bootstrap/eval.py`
- Fakes: `tests/fakes/search/stores.py`
- Tests: `tests/unit/query/{test_fusion,test_fakes_search,test_degraded_place,test_warmup,test_service_degraded,test_service_hybrid,test_location_fallback}.py`, `tests/unit/api/test_startup_hook.py`, `tests/unit/adapters/{test_pipelines,test_serve_entry}.py`, `tests/unit/eval/test_bootstrap_eval.py`, `tests/integration/test_search_planted.py`

Some changed files are outside P04g's owned paths and were not reviewed: `docs/adr/README.md`, `docs/adr/ADR-014-parse-timeout-resilience.md`, `specs/SPEC-04-query-api.md` and `plans/PLAN-SPEC-04-timeout.md`. They are spec and plan artifacts, not P04g code.

## Step 1: import contracts

`uv run lint-imports --no-cache`: **10 kept, 0 broken** (ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08 all KEPT). `query/warmup.py` imports only `ports`, the standard library and `query.semantic`. `api/app.py` adds standard-library imports only.

## Step 2: rule checks

- **SEC-P2:** No new `SecurityScope(` is built outside `domain/security.py`, and no `scope` parameter is optional anywhere. Both lexical calls in the degraded branch (`self._store.lexical_search(scope, baseline_query(...))` and `_place_hits(scope, ...)`) use the `scope` passed in from `_hybrid`/`_execute`, which `scope_from_auth` builds. In `pipelines.py` the scope stays in `compound.filter` on the new coarse-only branch, and the query adds no `$match`.
- **SEC-P3:** `_degraded` no longer receives `Degraded.plan`, so no parse output reaches the degraded branch. The scanned text only picks gazetteer entries, through `scan_location`. `place_lexical_query` sets only `near` or `coarse`, both built from a gazetteer `LocationPlan`. The warm-up throws away the parse output and the vector without validating them. The only `ParseCache.put` still happens after a call that returned normally, never after an abandoned one.
- **SEC-INJ:** The new coarse-only `should` clause reuses `_coarse_clause`. Its `path` is `LocationFilter.field` and its value comes from the gazetteer, with no request or LLM key. `_hybrid_lexical` still returns `None` when it has no name and no `near`, so the hybrid path never sends a coarse-only query to Atlas. The only coarse-only query comes from `place_lexical_query`.
- **P1-LEX:** In `service.py`, `self._chat` and `self._embedder` are used only in `warm_up` (line 244), and the service never calls `warm_up` itself. `_degraded` is reached only from `_hybrid`. It makes geocoder, store and lexical calls but no model, embedding or vector call. `_baseline` still makes only one `lexical_search` call.
- **SEC-LEAK:** `startup_hook_failed`, `model_warmup_failed` and `degraded_place_unavailable` log codes and `error_type` only, never the query, the place, model output or setting values.
- **SEC-SECRET:** No key-shaped literals in the changed source or tests.
- **TEST-01:** The new unit tests do not import `openai` or `langchain_openai` and do not build a Mongo client. `test_serve_entry.py` swaps in a fake `uvicorn.Server`. `test_search_planted.py` keeps `pytestmark = [pytest.mark.integration, ...]`.
- **SEC-UI:** No changes under `api/static`.
- **Eval wiring (ARCH-08):** `bootstrap/eval.py` runs the warm-up only after the preflight passes, and only when `semantic` or `hybrid` is selected. The runner calls `preflight` once, in `_prepare`, so the warm-up does not repeat.
- **Collection:** `uv run pytest --collect-only -k "s04_ac59 ... s04_ac68"` collects 51 tests.

## Findings

None.

## Verdict
PASS: no violations. Checked: code-review of the P04g owned paths changed since `ae9fbc9`, against ARCH-01..08 (lint-imports), SEC-P2, SEC-P3, SEC-UI, P1-LEX, TEST-01, SEC-INJ, SEC-SECRET, SEC-LEAK and P1..P7.
