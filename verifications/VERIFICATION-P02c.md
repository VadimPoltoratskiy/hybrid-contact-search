# Verification: PLAN-SPEC-02-places, rule-first gazetteer place mentions and an honest fake extractor (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-02-places.md   **Phase(s):** P02c (T1..T7)   **BASE_SHA:** d639c80

## Summary

| Status | Count |
|---|---|
| Implemented | 7 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes (attributable to this phase) | 0 |

Phase-wide: ruff check pass (`All checks passed!`, 15 owned files), ruff format --check pass
(`15 files already formatted`), mypy pass (`Success: no issues found in 82 source files`),
lint-imports pass (`Contracts: 10 kept, 0 broken.`). Hermetic suite
`-m "not integration and not eval"`: `1031 passed, 217 deselected, 1 warning` (the warning is the
expected `SocketBlockedError` from `test_s00_ac9_tcp_blocked_for_unmarked_tests`). Docker
atlas-local up (healthy).

## Per-task status

### P02c-T1: `Geocoder.find_places` port, gazetteer adapter and every implementer
- **Status:** Implemented
- **Files:** `ports.py`, `adapters/gazetteer.py`, `bootstrap/api.py`, `tests/fakes/ingest.py`,
  `tests/fakes/search/geocoder.py`, `tests/unit/foundation/test_ports.py`,
  `tests/unit/foundation/test_gazetteer.py`, `tests/unit/ingestion/test_pipeline_documents.py`: exist (all in `git diff --name-only d639c80`)
- **Criteria:**
  - Port method: PASS. `ports.py:59: async def find_places(self, text: str) -> list[GeoMatch]:`; module docstring `ports.py:6`.
  - Adapter: PASS. `gazetteer.py:139: async def find_places(...)`; docstring `gazetteer.py:7`.
  - `PlaceNameGeocoder` superset: PASS. `bootstrap/api.py:63: class PlaceNameGeocoder(Geocoder, Protocol):`.
  - Fakes: PASS. `tests/fakes/ingest.py:461`, `tests/fakes/search/geocoder.py:26`; `_Failing.find_places` at `test_pipeline_documents.py:227`.
- **Tests:** `-k s02_ac37` collects `test_s02_ac37_geocoder_port_declares_find_places`, the 4 `test_s02_ac37_find_places_*`, `test_s02_ac37_fakes_match_adapter_scan`. Plan command (`... -k "s00_ac8 or s00_ac12 or s02_ac37 or s04_ac1 or s02_ac21"`): `32 passed, 53 deselected`. Regression `test_s04_ac1_fakes_satisfy_ports` + `test_s02_ac21_geocoder_error_is_no_match`: `2 passed`. `mypy src`: pass.

### P02c-T2: Honest fake extractor
- **Status:** Implemented
- **Files:** `adapters/fake_models.py`, `tests/unit/foundation/test_fake_models.py`: exist
- **Criteria:**
  - S02-AC-40 extraction never uses the gazetteer: PASS. `fake_models.py:347: self._capitalised_runs(text, address_spans, use_gazetteer=False)`; `_heuristic_extract` (lines 331-360) contains no `self._gazetteer` reference; `_HOUSE_NUMBER_BEFORE_RE` no longer present.
  - `parse_query` path still uses gazetteer: PASS. `fake_models.py:275: matches = self._gazetteer.scan(query)`.
- **Tests:** `-k s02_ac40` collected 4 (`postal_address_reported`, `bare_street_not_reported`, `output_independent_of_gazetteer`, `extract_never_reads_gazetteer`). `-k "s00_ac4 or s02_ac40"`: `10 passed`; `tests/unit/query`: `204 passed`.

### P02c-T3: Rules-step place scan, A7 candidate order and the leftover rule
- **Status:** Implemented
- **Files:** `domain/extraction.py`, `ingestion/pipeline.py`, `tests/unit/ingestion/test_extraction.py`, `tests/unit/ingestion/test_pipeline_places.py` (untracked, new): exist
- **Criteria:**
  - `needs_model(..., has_place_mention: bool)` required keyword: PASS. `extraction.py:282`, `extraction.py:292: location_unresolved = not structured_addresses and not zips and not has_place_mention`.
  - Scan after hash skip, before `needs_model`: PASS. `pipeline.py` `mentions = await self._place_mentions(doc)` precedes `extraction.needs_model(... has_place_mention=bool(mentions))`; `_place_mentions` (`pipeline.py:460-466`) catches `GeocoderError`, logs type name only.
  - A7 order addresses, mentions, zips: PASS (`pipeline.py:422-426`).
- **Tests:** collected `test_s02_ac13_place_scan_before_extract` (1), `-k s02_ac37` pipeline tests (9 items), `-k s02_ac38` 4 hermetic, `-k s02_ac39` 3, `test_ac11_skipped_document_runs_no_place_scan` (1). Plan command (`tests/unit/ingestion -k "ac10 or ... or s02_ac39"`): `53 passed, 152 deselected`.

### P02c-T4: Integration test, seed-42 fresh-ingest check and rebuild note
- **Status:** Implemented
- **Files:** `tests/integration/test_ingestion_idempotency.py`: exists
- **Criteria:**
  - New integration test: PASS. collected `tests/integration/test_ingestion_idempotency.py::test_s02_ac38_synth_street_mentions_have_geohash6`.
  - ADRs not edited by the implementer: PASS (ADR-004/007 mtimes 19:47:25 predate every implementation edit, first at 20:04:28; see Orphaned changes).
- **Tests:** `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ingestion_idempotency.py`: `23 passed in 23.92s`. Seed-42 check: see T7 (same block).

### P02c-T5: Fine-first rule place mentions in A7 (S02-Q17)
- **Status:** Implemented
- **Files:** `ingestion/pipeline.py`, `tests/unit/ingestion/test_pipeline_places.py`: exist
- **Criteria:**
  - Typed helper: PASS. `pipeline.py:273: def _first_mention(mentions: Sequence[GeoMatch]) -> GeoMatch | None:`; reads `mention.precision == "fine"` (`pipeline.py:282`).
  - A7 uses it: PASS. `pipeline.py:424: match = _first_mention(mentions)`; no `mentions[0]` left in `_prepare` (only the helper's fallback at line 284).
  - Comment and docstring: PASS. `pipeline.py:10-11` "rule place mentions, fine first and then coarse, each in text order ... S02-AC-37, S02-AC-41"; `pipeline.py:419-420`.
  - Superseded test removed: PASS. `pytest --collect-only -k coarse_mention_earlier_in_text_wins_as_written`: `no tests collected (1248 deselected)`.
  - New section and docstring: PASS. `test_pipeline_places.py:382: # ---- S02-AC-41 (P02c-T5)`; module docstring lines 3-4 name S02-AC-41 and S02-AC-42.
- **Tests:** `-k s02_ac41` collected 8: `fine_mention_beats_earlier_coarse` (4 params), `coarse_only_keeps_text_order` (2), `model_address_still_beats_mentions`, `city_before_street_with_key_makes_no_call`. Plan command (`tests/unit/ingestion -k "... or s02_ac41"`): `61 passed, 144 deselected`; `mypy src`: pass.

### P02c-T6: Fake extractor drops street-like runs from person names (S02-Q18)
- **Status:** Implemented
- **Files:** `adapters/fake_models.py`, `tests/unit/foundation/test_fake_models.py`, `tests/unit/ingestion/test_pipeline_places.py`: exist
- **Criteria:**
  - `_STREET_TYPE_WORDS` (17 words, pattern order) and `_STREET_TYPES`: PASS. `fake_models.py:150-169`.
  - `_ADDRESS_RE` byte-identical: PASS. Base `d639c80` pattern `\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}(?:Street|St|Drive|Dr|Lane|Ln|Road|Rd|Avenue|Ave|Court|Ct|Way|Place|Pl|Boulevard|Blvd)\b`; runtime `_ADDRESS_RE.pattern` prints the same string.
  - Skip run whose last token is a street type: PASS. `fake_models.py:348: if run[-1].text in _STREET_TYPES: continue`.
  - Docstrings: PASS. module `fake_models.py:8`, `_heuristic_extract` `fake_models.py:335`.
  - Pipeline section: PASS. `test_pipeline_places.py:459: # ---- S02-AC-42 (P02c-T6)`.
- **Tests:** `-k s02_ac42` collected 28: `street_run_not_a_person_name` (21 = 4 texts + 17 words), `ordinary_name_still_reported` (3), `city_name_may_be_reported`, `address_pattern_unchanged`, `street_type_words_are_the_ac40_set` (extra), `city_name_produces_no_link`. Plan commands: `test_fake_models.py -k "s00_ac4 or s02_ac40 or s02_ac42"`: `37 passed`; `tests/unit/ingestion -k "s02_ac23 or s02_ac38 or s02_ac41 or s02_ac42"`: `22 passed`; `tests/unit/query`: `204 passed`.

### P02c-T7: Seed-42 fresh-ingest and eval regression re-run
- **Status:** Implemented (verification-only task; re-run here by the verifier)
- **Files:** none owned
- **Criteria:**
  - Integration file passes incl. `test_s02_ac38_synth_street_mentions_have_geohash6`: PASS (`23 passed`).
  - Seed-42 script into fresh `hcs_p02c_check` (dropped first), scratch `HCS_DATA_DIR=$TMPDIR/hcs_p02c_data`: PASS. Output `total read=2460 upserted=2448 skipped=0 dlq=12 chunks_written=2456 chunks_deleted=0 llm_calls=1961`, `digest=sha256:e774833c5e53d047aeb98c94e688e5ba1f072176989a32b85e88bd692428b4ed`, `P02c seed-42 check OK ('2460', '2448', '0', '12', '1961')`. `llm_calls` equals the T4 planning figure (1961).
  - Eval gate: PASS. `hcs indexes wait` (1228/1228 per tenant), `hcs eval --modes lexical,semantic,hybrid --gate --out $TMPDIR/eval_report_p02c.json`: `safety access_control 0/1008 explain 0/204 adversarial 0/72`, `exit 0 (success)`. Cell comparison: `cells unchanged` (exit 0).
  - Scratch DB dropped: PASS. `"hcs_p02c_check" in list_database_names()` -> `False`. `hcs_fake` and `hcs_openai` still present.
  - `data/` not written: PASS. `data/eval_report.json` mtime 16:49:53, `data/manifest.json` 14:56:15, `eval/golden_hand.jsonl` 14:09:26 (all before this phase).

## Orphaned changes
`git diff --name-only d639c80` plus untracked files, compared with the P02c owned paths (and `plans/PLAN-SPEC-02-places.md`, given in the wave union):

- `ports.py`, `adapters/gazetteer.py`, `adapters/fake_models.py`, `bootstrap/api.py`, `domain/extraction.py`, `ingestion/pipeline.py`, `tests/fakes/ingest.py`, `tests/fakes/search/geocoder.py`, `tests/unit/foundation/test_{ports,gazetteer,fake_models}.py`, `tests/unit/ingestion/test_{extraction,pipeline_documents}.py`, `tests/unit/ingestion/test_pipeline_places.py` (untracked), `tests/integration/test_ingestion_idempotency.py`: owned by P02c.
- `plans/PLAN-SPEC-02-places.md` (untracked): in the wave union.
- `docs/adr/ADR-004-rule-first-extraction.md`, `docs/adr/ADR-007-model-substitution.md`, `specs/SPEC-02-ingestion.md` (modified): outside the P02c owned paths, but **not attributable to the implementer**. They are the spec/ADR amendments the plan header names as its inputs (ADR-004/ADR-007 "Amendment 2026-11-29", S02-AC-37..42). At BASE_SHA the spec has 0 occurrences of `S02-AC-37` and `S02-AC-41` (now 10 of `S02-AC-41`), and both ADRs have 0 `Amendment` (now 1 each). mtimes: ADRs 19:47:25, before the first T1 edit (20:04:28); SPEC-02 20:19:38 (the S02-Q17/Q18 addendum), before the addendum plan (20:26:59) and the T5/T6 edits (20:27:55-20:30:29). Listed for the record; they belong in the same checkpoint commit as P02c.
- Addendum scope (DoD): the only files modified after the addendum plan was written are `ingestion/pipeline.py`, `tests/unit/foundation/test_fake_models.py`, `tests/unit/ingestion/test_pipeline_places.py`, `adapters/fake_models.py`, matching the four T5/T6 paths. Every other P02c file has an mtime of 20:09:33 or earlier.
- No change to `pyproject.toml`, `uv.lock`, `eval/**`, `domain/rules.py`, `query/**`, `adapters/openai_models.py` or `tests/conftest.py` (`git diff --name-only d639c80 -- ...`: empty).

## Verdict

**PASS**

All seven tasks are implemented. Every claimed criterion (S02-AC-13, -37, -38, -39, -40, -41, -42, AC-11) has collected, passing tests, the seed-42 digest, `llm_calls` and eval cells are unchanged, and the phase-wide checks pass. The full DoD `uv run pytest -q -m integration` run was not repeated, because `test_search_planted.py` writes search records into the e2e DB. The task-level integration command (`test_ingestion_idempotency.py`) was run and passes.

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |
