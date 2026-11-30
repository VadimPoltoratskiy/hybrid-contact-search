# ARCH-REVIEW SPEC-04 (P04h, degraded chunk lookup): code-review

**Mode:** code-review, BASE_SHA `183129e`. **Scope:** P04h owned paths that changed. That is 23 tracked files plus 2 untracked: `src/contact_search/query/degraded.py` and `tests/unit/query/test_degraded_chunks.py`. Changes to `docs/`, `specs/` and `plans/` fall outside P04h's code-owned paths and were not reviewed.

## Step 1: Import contracts

`uv run lint-imports --no-cache` analysed 127 files and 617 dependencies. **10 contracts kept, 0 broken** (ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08).

## Step 2: Rule checks

| Rule | Evidence | Result |
|---|---|---|
| ARCH-01 | `domain/models.py` adds `PlaceChunk(ChunkView)`, which is plain pydantic. `domain/filters.py` adds `derive_rule_content`, which imports only from `domain.vocab`. `domain/fusion.py` adds pure functions that import only `domain.models`. | OK |
| ARCH-02 | `ports.py` imports `LocationFilter` and `PlaceChunk` from `domain.models` only. | OK |
| ARCH-03 | `query/degraded.py` imports `domain.*`, `ports` and `query.semantic.VECTOR_LIMIT`, which stays inside the `query` package. | OK |
| ARCH-04 | `adapters/mongo/{pipelines,search_store,indexes}.py` import no application code. | OK |
| SEC-P2 | `SearchStore.chunks_at_place(self, scope: SecurityScope, place: LocationFilter)` takes `scope` first, as a required argument with no default. `test_s00_ac8_*`, `test_s04_ac1_*` and the new `test_s04_ac78_*` lock this in. No `SecurityScope(` is constructed outside `domain/security.py`, and no optional scope was found. `place_chunk_filter` puts `tenant_id` equality and `agent_ids $in` in the same filter document as the place clause. `MongoSearchStore.chunks_at_place` fails closed on an empty `visible_agent_ids`. Chunk contacts are hydrated under the same scope (`store.hydrate_contacts(scope, ids)`), and only hydrated contacts are ranked or given evidence. | OK |
| SEC-P3 | `_degraded` reads no parse output. `derive_rule_content` uses the text only to pick controlled vocabulary values (`find_*`, `resolve_relative_date`) and copies no raw text into `ParsedQuery`. | OK |
| SEC-INJ | `place_chunk_filter` spreads `**_location_clause(place)`. `LocationFilter.field` is `Literal["geohash6","geohash5","zip","city"]` and its values are `tuple[str, ...]` (at most 9). The key therefore cannot be an operator and cannot collide with `tenant_id` or `agent_ids`. The query is plain `find`, with no `$where`, `$expr` or `$function`. | OK |
| P1-LEX | `derive_rule_content` and `chunk_lookup` are reached only from `_degraded`, which is called from `_hybrid` (service.py:324 and 343). `chunk_lookup` receives no `ChatModel`, `Embedder` or `Geocoder` dependency. `test_s04_ac66_no_model_or_vector_call_in_chunk_branch` and `test_s04_ac77_no_lookup_off_degraded_hybrid_path` are collected. | OK |
| SEC-LEAK | The lookup-failure log records only `cause` and `error_type`. `store_operation` wraps the find and the `PlaceChunk` mapping, and maps `PyMongoError`, `ValidationError` and `BadDocument` to `StoreError(operation)` without the driver message. | OK |
| TEST-01 | Neither `tests/unit` nor `tests/fakes` imports `openai` or `langchain_openai`. The changed unit tests use no Mongo client (the `test_serve_entry.py` match is outside this change). Every `tests/integration/*.py` module is marked (only `__init__.py` is unmarked). The fake `chunks_at_place` filters with `_visible(doc, scope)`. | OK |
| SEC-SECRET | No key patterns in `src` or `tests`. | OK |
| P3 indexes | `ensure_collections` skips a plain model only when an index with the same key pattern exists. Same-name models with different keys or options are still sent, so the 85/86 conflicts are kept (S03-AC-9). | OK |

## Findings

None.

## Verdict
PASS: no violations. Checked: code-review of P04h's owned changed files (`ports.py`, `domain/{models,filters,fusion}.py`, `query/{degraded,service}.py`, `adapters/mongo/{pipelines,search_store,indexes}.py`, `tests/fakes/search/stores.py`, and the changed unit and integration tests). Rule IDs covered: ARCH-01..08, SEC-P2, SEC-P3, SEC-INJ, SEC-LEAK, SEC-SECRET, TEST-01, P1-LEX.
