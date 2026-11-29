# ARCH-REVIEW-SPEC-04 (code-review, phase P04f: query-side gazetteer fallback)

BASE_SHA: `9e711c5`

Files in scope: files changed since the base, plus untracked files, that fall inside P04f's owned paths in `plans/PLAN-SPEC-04-query-places.md`:
- `src/contact_search/domain/filters.py`
- `src/contact_search/ingestion/pipeline.py`
- `src/contact_search/query/semantic.py`
- `src/contact_search/query/service.py`
- `tests/unit/query/test_location_filter.py`
- `tests/unit/query/test_location_fallback.py` (untracked, new)
- `tests/unit/query/test_semantic.py`
- `tests/unit/query/test_service_modes.py`
- `tests/unit/ingestion/test_pipeline_places.py`
- `tests/integration/test_search_planted.py`

Out of scope: `docs/adr/ADR-009-offline-gazetteer.md`, `specs/SPEC-04-query-api.md` and `plans/PLAN-SPEC-04-query-places.md` also changed, but P04f does not own them. They come from the spec and plan steps.

## Step 1: import contracts

`uv run lint-imports --no-cache` reported `Contracts: 10 kept, 0 broken.` ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08 are all KEPT.

## Step 2: rule checks

- **ARCH-01:** `domain/filters.py` gains only `first_place_mention(mentions: Sequence[GeoMatch])`. It is a pure function over `GeoMatch` and adds no new import.
- **ARCH-03:** `ingestion/pipeline.py` now imports `from contact_search.domain.filters import first_place_mention` and deletes its private `_first_mention`. The function body is the same, so ingestion behaves the same. `query/service.py` imports `LocationSource` from `query.semantic`, which stays inside the query layer.
- **SEC-P2:**
  - Searching for `SecurityScope(` outside `domain/security.py` finds nothing.
  - The fallback never touches the scope. `parse_and_plan` passes the scanned text only to `Geocoder.find_places`.
  - The chosen `GeoMatch` feeds only `location_filter(match)`, and from there `_hybrid_lexical(parsed, location)`.
  - `test_s04_ac57_injection_place_sets_location_only` guards this.
- **SEC-P3:**
  - The parse still goes through `validate_parsed_query` before use.
  - The fallback writes nothing into `parsed`.
  - `self._cache.put(normalized, ..., result.parsed)` is unchanged, so the cache still holds the validated parse.
  - The port returns gazetteer entries only (`ports.py:59-62`), never spans of the text.
- **P1-LEX:**
  - In `service.py`, the only await on the parse or plan step is `self._branch.parse_and_plan(...)`, at line 275 in `_hybrid`.
  - The baseline, empty-scope and lexical-mode `_Run(...)` sites only gained `location_source=None`.
  - `_baseline` gains no new await or `Geocoder` call.
  - `test_s04_ac57_no_scan_on_baseline_paths` asserts `place_calls == []` on the name, email, flag-off, degraded and eval-lexical paths.
- **SEC-LEAK:** `_scan` logs `location_fallback_unavailable` with only `search_id` and `reason="geocoder_error"`. It never logs the query, the place name or the place id. `location_source` is added only to the in-process `ModeRun.trace`. `SearchResponse`, `api/schemas.py` and `SearchRecord` are untouched, and `test_s04_ac58_http_and_record_shapes_unchanged` pins this.
- **Timeouts:**
  - The scan runs under `asyncio.timeout_at(deadline)`, the same branch deadline the model geocode uses.
  - A `TimeoutError` is re-raised from `_scan` and becomes `Degraded("timeout", "geocode")`.
  - Any other exception means no mentions, and the search is not degraded.
  - No new setting was added.
- **TEST-01:**
  - The new and changed unit tests import no `openai` or `langchain_openai` and no Mongo client.
  - The HTTP check uses the in-process `TestClient`.
  - `tests/integration/test_search_planted.py` keeps `pytestmark = [pytest.mark.integration, ...]`. The new test there uses `HeuristicChatModel`, the fake model.
- **AC test coverage:** `uv run pytest --collect-only -q -p no:cacheprovider` collected 28 tests for S04-AC-54..58 plus `test_s02_ac41_pipeline_uses_shared_fine_first_rule`, the integration S04-AC-55 test among them.
- **Updated existing tests:**
  - `test_s04_ac15_*`, `test_s04_ac21_*`, `test_ac05_coarse_zip_and_not_geocodable` and `test_s04_ac46_modes` change only what the amended spec requires.
  - For tests that need no location, the query switches to the place-free query.
  - Where a place is named, the fallback expectation is asserted.
  - No test was made weaker.

## Findings

None.

## Verdict
PASS: no violations. Checked: code-review of P04f's owned paths (`domain/filters.py`, `ingestion/pipeline.py`, `query/semantic.py`, `query/service.py` and the six owned test files) against ARCH-01..08 (lint-imports), SEC-P2, SEC-P3, P1-LEX, TEST-01 and SEC-LEAK. SEC-UI and SEC-INJ do not apply, because no UI or API schema file changed.
