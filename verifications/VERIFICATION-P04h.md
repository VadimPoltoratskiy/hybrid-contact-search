# Verification: PLAN-SPEC-04-degraded-chunks, model-free chunk lookup in the degraded branch (iteration 1)

**Date:** 2026-11-30   **Plan:** plans/PLAN-SPEC-04-degraded-chunks.md   **Phase(s):** P04h   **BASE_SHA:** 183129e

## Summary

| Status | Count |
|---|---|
| Implemented | 9 (T0-T8) |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes | 0 (attributable to P04h; 4 upstream spec-step files listed below) |

Phase-wide: ruff check pass (`All checks passed!`, 25 DoD files), ruff format --check pass
(`25 files already formatted`), mypy pass (`Success: no issues found in 85 source files`),
lint-imports pass (`Contracts: 10 kept, 0 broken.`). Extra: `MYPYPATH=src mypy --strict
--explicit-package-bases tests/fakes/search/stores.py`: `Success: no issues found in 1 source file`.

Full suites: hermetic `pytest -m "not integration and not eval"`: **1235 passed**; integration
`pytest -m integration` (Docker atlas-local healthy): **224 passed**; eval marker
`pytest -m eval tests/eval`: **8 passed**.

## Per-task status

### P04h-T0: Record the pre-change references
- **Status:** Implemented
- **Files:** `$TMPDIR/eval_normal_before_p04h.json` (19:32): exists; `$TMPDIR/eval_forced_before_p04h.json` (19:32): exists. Both written before the first `src` edit (`ports.py`, `models.py` mtime 19:32:40).
- **Criteria:** normal reference equals `data/eval_report.json` cell for cell: PASS (plan comparison script printed `T0 normal == data/eval_report.json`).
- **Tests:** n/a (reference capture).

### P04h-T1: Port contract `SearchStore.chunks_at_place` and `PlaceChunk`
- **Status:** Implemented
- **Files:** `src/contact_search/domain/models.py`, `src/contact_search/ports.py`, `tests/unit/foundation/test_ports.py`, `tests/unit/query/test_security.py`: exist
- **Criteria:**
  - `PlaceChunk(ChunkView)` with `property_type`, `features`, `intent`: PASS. `models.py:295 class PlaceChunk(ChunkView):`
  - `chunks_at_place(scope, place)` on the port, docstring cites S04-AC-78: PASS. `ports.py:129`, `ports.py:113 ... (SEC-P2, S04-AC-78)`
  - S04-AC-1 / S00-AC-8 method sets gain `chunks_at_place`: PASS. `test_ports.py:68`, `test_security.py:22`
  - S04-AC-78 introspection test: PASS. `test_security.py:31 def test_s04_ac78_chunk_query_requires_scope_first_without_default`
- **Tests:** plan command: `8 passed, 1 deselected`.

### P04h-T2: In-memory `chunks_at_place` (fake store)
- **Status:** Implemented
- **Files:** `tests/fakes/search/stores.py`, `tests/unit/query/test_fakes_search.py`: exist
- **Criteria:**
  - `PlaceChunkScript` alias, `place_chunk_script` keyword, `chunks_at_place`: PASS. `stores.py:42`, `:98`, `:110`, `:290`
  - S04-AC-71 / S04-AC-78 (fake): PASS. `test_s04_ac71_fake_chunks_at_place_filters_scope_and_place`, `test_s04_ac78_fake_chunk_query_never_crosses_scope` present
- **Tests:** plan command: `6 passed`.

### P04h-T3: Mongo place chunk query
- **Status:** Implemented
- **Files:** `adapters/mongo/pipelines.py`, `adapters/mongo/search_store.py`, `tests/unit/adapters/test_pipelines.py`, `tests/unit/adapters/test_search_store.py`: exist
- **Criteria:**
  - `PLACE_CHUNK_PROJECTION`, `place_chunk_filter`: PASS. `pipelines.py:56`, `pipelines.py:242`
  - `_place_chunk`, `chunks_at_place` via `find` inside `store_operation("chunks_at_place")`: PASS. `search_store.py:118`, `:197`, `:202-203`
  - Named tests (`test_s04_ac71_place_chunk_filter_shapes`, `..._projection_carries_every_place_chunk_field`, `test_s04_ac78_place_chunk_filter_scope_inside`, `test_s04_ac4_empty_agents_chunks_at_place_no_query`, `test_s04_ac71_chunks_at_place_find_shape`, `..._maps_documents`, `test_s04_ac76_chunks_at_place_errors_are_store_errors`): all present
- **Tests:** plan command: `24 passed, 17 deselected`; `uv run mypy src`: pass.

### P04h-T4: Four `contact_chunks` place secondary indexes
- **Status:** Implemented
- **Files:** `adapters/mongo/indexes.py`, `tests/integration/test_store_indexes.py`, `tests/integration/test_store_cli.py`: exist
- **Criteria:**
  - `tenant_geohash6`, `tenant_geohash5`, `tenant_zip`, `tenant_city` in `SECONDARY_INDEXES["contact_chunks"]`: PASS. `indexes.py:87-90`
  - `ensure_collections` key-pattern skip of plain models via `index_information()`: PASS. `indexes.py:379-382` (`wanted = [m for m in models if not (_is_plain(m) and _model_key(m) in present)]`)
  - S03-AC-26 / S03-AC-27 tests: present (`test_s03_ac26_apply_adds_place_indexes_on_existing_db`, `test_s03_ac26_same_key_other_name_left_unchanged`, `test_s03_ac26_cli_apply_creates_place_indexes`, `test_s03_ac27_place_query_uses_index_and_scope`)
- **Tests:** `-m integration ... -k "s03_ac26 or s03_ac27 or s03_ac3_ or s03_ac4_ or s03_ac9_"`: `14 passed, 12 deselected`; `test_store_offline.py`: `61 passed`.

### P04h-T5: Pure rule derivation, chunk ordering, grouping, degraded fusion
- **Status:** Implemented
- **Files:** `domain/filters.py`, `domain/fusion.py`, `tests/unit/query/test_filters.py`, `tests/unit/query/test_fusion.py`: exist
- **Criteria:**
  - `derive_rule_content`: PASS. `filters.py:277`
  - `content_match_count`, `order_place_chunks`, `PlaceContactGroup`, `PlaceGrouping`, `group_place_chunks`, `place_contact_ranking`, `place_evidence`, `place_leads`, `fuse_degraded_chunks`, `_passage_of`: PASS. `fusion.py:278, 306-397`
  - S04-AC-69/70/73/74/75 domain tests present in `test_filters.py` / `test_fusion.py`
- **Tests:** plan command: `89 passed, 15 deselected`.

### P04h-T6: Degraded chunk lookup (query layer)
- **Status:** Implemented
- **Files:** `src/contact_search/query/degraded.py` (new), `tests/unit/query/test_degraded_chunks.py` (new): exist
- **Criteria:**
  - `ChunkLookup` dataclass, `chunk_lookup(...)`, imports domain/ports/`query.semantic.VECTOR_LIMIT` only: PASS. `degraded.py:15-31, 35, 44`
  - Lookup tests (`test_s04_ac71_lookup_sends_scope_and_place_only`, `test_s04_ac72_fine_place_widens_once_below_ten`, `test_s04_ac74_restricted_agent_lookup`, `test_s04_ac78_lookup_scope_is_the_given_scope`): present
- **Tests:** plan command: `8 passed, 23 deselected`.

### P04h-T7: Degraded branch in the query service
- **Status:** Implemented
- **Files:** `query/service.py`, `test_degraded_chunks.py`, `test_degraded_place.py`, `test_service_hybrid.py`: exist
- **Criteria:**
  - Derivation + content predicate + lookup + fallback event + fusion + evidence/leads + trace: PASS. `service.py:381 derive_rule_content`, `:382 has_content_beyond_place`, `:398 "degraded_chunk_lookup_failed"`, `:507 fuse_degraded_chunks`, `:518 place_evidence`, `:531 place_leads`, `:418/:472 gazetteer_fallback`
  - `test_degraded_place.py` `PLACE_QUERY` now "Dana Pedersen near Lakeview Drive" (`:74`), fine-first uses "Harrow Bay contacts near Hollowmere" (`:317`): PASS
  - `test_s04_ac49_baseline_and_flag_off_unchanged` part (d) `raise_on chunks_at_place` (`:272`), part (e) (`:285-317`): PASS
  - All 17 service-level named tests in the plan (S04-AC-69..79, AC-9, S04-AC-34, S04-AC-45, S04-AC-66): present in `test_degraded_chunks.py`
- **Tests:** plan command (query + api + eval units): `179 passed, 478 deselected`.

### P04h-T8: Integration on Atlas and planted data, full suites, fake eval gate
- **Status:** Implemented
- **Files:** `tests/integration/test_search_pipelines.py`, `test_access_control.py`, `test_search_planted.py`: exist; diffs vs BASE_SHA only add tests (only removed lines are two `import` lines that were widened).
- **Criteria:**
  - New integration tests present: `test_s04_ac71_chunks_at_place_on_atlas`, `test_s04_ac72_geohash5_cells_on_atlas`, `test_s04_ac71_chunk_query_needs_no_search_index`, `test_s04_ac78_degraded_chunk_lookup_in_scope_for_every_caller`, `test_s04_ac78_restricted_store_call_never_returns_other_agents`, `test_s04_ac74_forced_degrade_descriptive_targets_with_evidence`
  - `HCS_DB=hcs_fake uv run hcs indexes apply`: ran, search indexes `unchanged`
  - S04-AC-75 normal eval gate: exit 0, `gate PASS (12 rules)`, `safety access_control 0/1152 explain 0/252 adversarial 0/72`; comparison with T0: `all cells and slices unchanged` (re-run written to the session scratchpad so the implementer's `$TMPDIR` files are untouched)
  - Forced-degrade eval: exit 0 (recorded, not gated):

    | Run | Slice (hybrid) | recall@10 | MRR | nDCG@10 | n degraded |
    |---|---|---|---|---|---|
    | before (T0) | descriptive/shared_place | 0.0833 | 0.0833 | 0.0833 | 12 |
    | after | descriptive/shared_place | 1.0000 | 0.4861 | 0.6154 | 12 |
    | before (T0) | descriptive/other | 0.0909 | 0.0227 | 0.0389 | 28 |
    | after | descriptive/other | 1.0000 | 0.7424 | 0.8095 | 28 |
- **Tests:** targeted integration command: `20 passed, 29 deselected`; full `-m integration`: `224 passed`; `-m eval tests/eval`: `8 passed`.

### DoD collection checks
- `pytest --collect-only -k test_s04_acNN_` counts: ac69 3, ac70 13, ac71 9, ac72 3, ac73 1, ac74 4, ac75 3, ac76 8, ac77 1, ac78 9, ac79 1 (all eleven ACs covered).
- Under `-m integration`: s04_ac71 2, s04_ac72 1, s04_ac74 1, s04_ac78 4; s03_ac26 3, s03_ac27 1.

## Orphaned changes

`git diff --name-only 183129e` plus untracked files, compared with the P04h owned-path union:
every `src/` and `tests/` change is inside the owned paths. None of the explicitly not-owned
paths changed (`config.py`, `domain/vocab.py`, `domain/relaxation.py`, `query/semantic.py`,
`query/explain.py`, `bootstrap/**`, `api/**`, `indexes/*.json`, `src/contact_search/eval/**`,
`tests/conftest.py`, `tests/fakes/search/{app,models,geocoder,scenario}.py`, `eval/**`,
`pyproject.toml`, `uv.lock`). `hcs_fake` was not dropped (integration and eval runs against it passed).

Outside the union but attributable to the upstream spec/ADR step, not to P04h (the plan header
cites them as its inputs, and their mtimes, 19:16-19:17, predate the plan file at 19:31 and the
first `src` edit at 19:32:40):
- `specs/SPEC-03-store-and-indexes.md` (S03-AC-26/27, S03-Q11)
- `specs/SPEC-04-query-api.md` (S04-AC-69..79 and amendments)
- `docs/adr/ADR-015-degraded-chunk-lookup.md` (new)
- `docs/adr/README.md` (ADR index row)

These are not counted as P04h orphaned changes; they should be committed with the spec step.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |
