# ARCH-REVIEW-SPEC-02 (code-review, phase P02c)

Base: `d639c80`. Scope: the files changed since the base, plus untracked files, that fall inside the P02c owned paths in `plans/PLAN-SPEC-02-places.md`:

- `src/contact_search/ports.py`
- `src/contact_search/adapters/gazetteer.py`
- `src/contact_search/adapters/fake_models.py`
- `src/contact_search/bootstrap/api.py`
- `src/contact_search/domain/extraction.py`
- `src/contact_search/ingestion/pipeline.py`
- `tests/fakes/ingest.py`
- `tests/fakes/search/geocoder.py`
- `tests/unit/foundation/test_ports.py`
- `tests/unit/foundation/test_gazetteer.py`
- `tests/unit/foundation/test_fake_models.py`
- `tests/unit/ingestion/test_extraction.py`
- `tests/unit/ingestion/test_pipeline_documents.py`
- `tests/unit/ingestion/test_pipeline_places.py` (untracked)
- `tests/integration/test_ingestion_idempotency.py`

Changed docs, specs, ADRs and the plan are outside the P02c owned paths and were not reviewed.

## Step 1: import contracts

`uv run lint-imports --no-cache` reports **10 kept, 0 broken**. All contracts held: ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08.

## Step 2: checks

- **ARCH-02.** `ports.Geocoder.find_places(self, text: str) -> list[GeoMatch]` uses only `domain.models.GeoMatch`. The port returns entries only, with no text spans.
- **ARCH-01.** `domain/extraction.needs_model` gains a required keyword, `has_place_mention: bool`. It is still pure and has no adapter import.
- **ARCH-03.** `ingestion/pipeline.py` reaches the scan only through `self.deps.geocoder.find_places` (the port). `_first_mention` is a pure helper that reads `GeoMatch.precision`.
- **ARCH-06.** `bootstrap/api.PlaceNameGeocoder` now extends `ports.Geocoder`, which keeps it a structural superset. The import change is limited to `ports`.
- **SEC-P2.**
  - The grep for `SecurityScope(` construction outside `domain/security.py` finds nothing.
  - No `SearchStore` signature changed.
  - Place mentions only feed `_geo_fields`. They do not reach keys, links, `tenant_id` or scope: the code reads `match = await self._geocode(..., signals.addresses)`, then `_first_mention(mentions)`, then zips.
- **SEC-P3.**
  - Model `addresses` still arrive only as `validated` from `_extract` → `validate_*`, then through `merge_signals`.
  - Gazetteer mentions are not LLM output.
  - The fake extractor no longer uses the gazetteer. Its `parse_query` path keeps `use_gazetteer=True` by default, so query behaviour is unchanged.
- **SEC-LEAK and logging.** `_place_mentions` logs only `doc_id` and `type(exc).__name__`. It does not log warehouse text. This matches the existing `_geocode` handler.
- **Error handling.** A `GeocoderError` from `find_places` means no mentions, as AC-21 requires. Any other exception still dead-letters the document at the per-document boundary, as before.
- **TEST-01.**
  - The new and changed unit tests do not import `openai` or `langchain_openai`, and they use no Mongo client or sockets.
  - The new integration test sits in a module with `pytestmark = pytest.mark.integration`.
  - `pytest --collect-only` collects all 121 tests in the touched unit files cleanly.
- **SEC-INJ, SEC-SECRET and SEC-UI.** No pipeline builders, API schemas, static UI or secrets are in the changed files.
- **P1-LEX.** The query side (`query/**`) is unchanged. `find_places` is used only by ingestion.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| (none) | | | | | | |

## Verdict
PASS: no violations. Checked: code-review of the 15 P02c in-scope files listed above, against ARCH-01..08 (lint-imports), SEC-P2, SEC-P3, TEST-01, P1-LEX, SEC-INJ, SEC-SECRET and SEC-LEAK.
