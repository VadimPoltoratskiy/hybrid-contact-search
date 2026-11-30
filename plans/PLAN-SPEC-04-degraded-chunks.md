# PLAN-SPEC-04-degraded-chunks: Model-free chunk lookup in the degraded branch
Spec: specs/SPEC-04-query-api.md (new S04-AC-69..S04-AC-79; amended AC-9, S04-AC-1, S04-AC-9,
S04-AC-34, S04-AC-63, S04-AC-67, S04-AC-68; decision S04-Q29; open S04-Q30, S04-Q31; Actors row
"Query text"; Contracts "Retrieval behaviour" bullet "Degraded chunk lookup" with its worked
example; edge cases "Parse times out, 'contacts around Olive Way' (place, no feature ...)" through
"Name, email or phone query, flag off, eval `lexical` or eval `semantic` mode, query with a place
and feature words") + specs/SPEC-03-store-and-indexes.md (new S03-AC-26, S03-AC-27; decision
S03-Q11; Contracts "Secondary (non-search) indexes" row `contact_chunks`; edge cases "Database
created before S03-AC-26" .. "Chunk written moments ago") + docs/adr/ADR-015-degraded-chunk-lookup.md.
Related: ADR-014 (the degraded place branch kept for place-only queries and as the fallback),
ADR-013 (not applied: the lookup has no tiers), ADR-003 (RRF).
Phases: P04h
Execution mode: single
Depends-on phases: P00, P03, P04a, P04b, P04c, P04d, P04f, P04g (all landed:
`SearchService._degraded`, `scan_location`, `place_lexical_query`, `call_until`,
`fuse_degraded_place`, trace `location_source`); P05 and P05b (landed) for the eval-gate check
and the `descriptive/shared_place` slice; P01b (landed: seed-42 `shared_place` cases in
`hcs_fake`); P06 (landed, untouched)

## Goal
One user-approved change (change B, option 1; S04-Q29, S03-Q11, ADR-015), nothing else:

When a hybrid-path search degrades (AC-9) and the S04-AC-63 gazetteer scan finds a place, the
server derives content constraints from the normalised query with the P00 vocabulary rules only
(features, first property-type word, first intent word, first relative-date phrase resolved with
the injected `today`; never beds, never parse output). With a type, a feature, an intent or a
timeframe, it replaces the S04-AC-63 place lexical query by one plain scoped filtered query on
`contact_chunks` through a new `SearchStore` method: scope first and required (tenant equality
and agent-list membership inside the filter), place = the 9 `geohash6` cells for a fine place or
`zip`/`city` equality for a coarse place; a fine place with fewer than 10 chunks is re-queried
once on the 9 `geohash5` cells. No `$search`, no `$vectorSearch`, no chat, embedding or vector
call. Chunks are ordered by rule match count desc, `event_date` desc, `chunk_id` asc, cut to 50,
grouped with the D5 link rule, hydrated under scope, and the chunk-contact list is fused with the
positional baseline by RRF `k` = `HCS_RRF_K` (both lists positional), at most 20, `lexical_rank` =
fused position, no `semantic_rank`; chunk-derived contacts carry 1-3 evidence passages, unlinked
chunks become up to 5 possible new leads. The response stays `degraded` true, `query_class`
`descriptive`, `relaxations` empty. A place-only query keeps S04-AC-63/S04-AC-64; a failed lookup
falls back to them. Four `contact_chunks` secondary indexes ((`tenant_id`, `geohash6`),
(`tenant_id`, `geohash5`), (`tenant_id`, `zip`), (`tenant_id`, `city`)) are applied idempotently by
`hcs indexes apply`. Router classes, flag off, eval `lexical` and eval `semantic` are unchanged
(P1-LEX).

Layer map for this plan (python-architecture skill section 3):

| Concern | File | Layer / rule |
|---|---|---|
| `PlaceChunk` (a `ChunkView` plus `property_type`, `features`, `intent`) | `domain/models.py` | domain, ARCH-01 (pure pydantic) |
| `SearchStore.chunks_at_place(scope, place)` | `ports.py` | ports, ARCH-02, SEC-P2 (scope first, required, no default) |
| Rule derivation of content (`derive_rule_content`) | `domain/filters.py` | domain, ARCH-01, SEC-P3 (text selects controlled values only) |
| Match count, chunk order, grouping, ranking, evidence, leads, positional degraded fusion | `domain/fusion.py` | domain, ARCH-01, D5 |
| Chunk lookup (one query, one optional widening, hydration) | `query/degraded.py` (new) | application, ARCH-03 (domain + ports + `query.semantic` constants) |
| Degraded branch: content check, lookup beside the baseline, fallback, fusion, trace | `query/service.py` | application, ARCH-03, SEC-P2, P1-LEX |
| Place chunk filter and projection | `adapters/mongo/pipelines.py` | adapters, ARCH-04, A.6.4 (scope inside the filter) |
| `MongoSearchStore.chunks_at_place` | `adapters/mongo/search_store.py` | adapters, ARCH-04, SEC-P2 |
| Four place secondary indexes, key-pattern idempotence | `adapters/mongo/indexes.py` | adapters, ARCH-04 (P03) |
| In-memory `chunks_at_place` and its script hook | `tests/fakes/search/stores.py` | test fake, TEST-01 |

## Phase P04h: Degraded chunk lookup (maintenance wave, after wave 3, P04c, P04d, P04f, P04g)
Owned paths (all inside existing BLUEPRINT rows; P00 files under the approved change, see Open
questions #1):
- `src/contact_search/ports.py` (P00 row): one new `SearchStore` method plus the class docstring
- `src/contact_search/domain/models.py` (P00 row): one new model `PlaceChunk` only
- `tests/unit/foundation/test_ports.py` (P00 row `tests/unit/foundation`): the SearchStore method
  set in `test_s00_ac8_search_store_requires_scope` only
- `src/contact_search/domain/filters.py` (P04a row `domain/filters`): new `derive_rule_content` only
- `src/contact_search/domain/fusion.py` (P04a row `domain/fusion`): new functions and types only
- `src/contact_search/query/degraded.py` (new; P04a row `query/**`)
- `src/contact_search/query/service.py` (P04a row `query/**`)
- `tests/fakes/search/stores.py` (P04a row `tests/fakes/search`): `chunks_at_place` and the
  `place_chunk_script` keyword only
- `tests/unit/query/test_security.py`, `tests/unit/query/test_fakes_search.py`,
  `tests/unit/query/test_filters.py`, `tests/unit/query/test_fusion.py`,
  `tests/unit/query/test_degraded_chunks.py` (new), `tests/unit/query/test_degraded_place.py`,
  `tests/unit/query/test_service_hybrid.py` (P04a row `tests/unit/query`)
- `src/contact_search/adapters/mongo/pipelines.py`, `src/contact_search/adapters/mongo/search_store.py`
  (P04b row `mongo/{pipelines,search_store}`)
- `tests/unit/adapters/test_pipelines.py`, `tests/unit/adapters/test_search_store.py` (P04b row
  `tests/unit/adapters`)
- `tests/integration/test_search_pipelines.py`, `tests/integration/test_search_planted.py`,
  `tests/integration/test_access_control.py` (P04b row `tests/integration/test_search_*`,
  `test_access_control`): added tests only
- `src/contact_search/adapters/mongo/indexes.py` (P03 row `mongo/indexes`):
  `SECONDARY_INDEXES["contact_chunks"]` and `ensure_collections` only
- `tests/integration/test_store_indexes.py`, `tests/integration/test_store_cli.py` (P03 row
  "related integration tests" = `tests/integration/test_store_*.py`): added tests only

Not owned, verified unaffected while planning: `config.py` (no new setting: threshold 10 is
`domain.relaxation.RELAXATION_THRESHOLD`, cap 50 is `query.semantic.VECTOR_LIMIT`, `HCS_RRF_K`,
`HCS_LINK_CONFIDENCE_MIN`, `HCS_SEARCH_TIMEOUT_MS` exist), `domain/vocab.py` (rule matchers
`find_features`, `find_property_type`, `find_intent`, `find_relative_date`, `resolve_relative_date`
reused unchanged), `domain/relaxation.py`, `query/semantic.py` (`scan_location`,
`place_lexical_query`, `call_until`, `log_event`, `VECTOR_LIMIT` reused unchanged), `query/explain.py`
(chunk-derived evidence is re-fetched under scope like any evidence, S04-AC-30), `bootstrap/**`
(`build_query_services` already passes `MongoSearchStore(db)`; `hcs indexes apply` already calls
`ensure_collections` per collection), `indexes/*.json` (no search-index change, S03-AC-24),
`api/**` (A.5 shapes unchanged; SPEC-06 notice untouched, Open questions #9),
`src/contact_search/eval/**`, `tests/fakes/search/{app,models,geocoder,scenario}.py`,
`tests/conftest.py`, `data/**`, `eval/**`.

Concurrent phases in this wave: none. P04h runs alone, after every earlier phase has landed.

### Impact survey (done while planning, read-only; no repo file changed)
| Check | Result | Action in this plan |
|---|---|---|
| Rule derivation over the 78 seed-42 planted queries (`domain.vocab` matchers, `today` 2026-06-01) | every `descriptive` case (12 `shared_place`, 22 other) derives at least a type, a feature and an intent (8 also a timeframe); every `location_only` case derives nothing | the S04-AC-63 integration test (`location_only`, no evidence) stays valid unchanged; the new integration test covers every descriptive case |
| Read-only simulation on `hcs_fake` (pymongo find under each visible user's scope, `geohash6` 9 cells, widening below 10, S04-AC-73 order, cap 50, link >= 0.9, hydrate under scope): scratch script `sim_degraded_chunks.py` in the session scratchpad | 32/32 case/user pairs have the expected contact in the chunk-contact list (21 at rank 1, 9 at rank 2, 1 at rank 3; `shared_place` ranks 1-3); 23 of 32 lookups widen to `geohash5`; list size median 23, max 40; no coarse place among descriptive cases | P04h-T8 integration thresholds |
| Chunks per place in `hcs_fake` (2456 chunks) | largest city 121 chunks per tenant, largest zip 41, largest `geohash6` cell 17 | no query limit needed (Open questions #5) |
| `contact_chunks` indexes in `hcs_fake` | `_id_`, `chunk_id_unique`, `doc_id_ordinal` only | T4 adds the four place indexes; `hcs indexes apply` must run before T8 |
| Existing hermetic tests whose degraded query now carries rule content | `test_degraded_place.py::test_ac09_place_query_returns_only_lexical_lists` (`PLACE_QUERY` "Dana Pedersen house with a pool near Lakeview Drive": pool, house), `test_degraded_place.py::test_s04_ac63_fine_first` ("Harrow Bay buyers near Hollowmere": intent buyer), `test_service_hybrid.py::test_s04_ac49_baseline_and_flag_off_unchanged` part (d) (`POOL_QUERY`: pool, house) | updated in T7 to keep testing the place-only branch; the content variants move to the new module (never weakened) |
| Degraded tests that keep passing with content (assertions independent of the branch) | `test_errors.py::test_s04_ac41_*` (200, `degraded` true, no leak strings), `test_modes.py::test_s05_ac28_degraded_hybrid_scored_as_returned` (`DANA` is a baseline hit), `test_service_hybrid.py::test_s04_ac49_choice_spy_receives_parse_and_clauses` (no `choose_lexical_fusion` call on degrade) | regression only |
| Set-equality tests on the SearchStore method names | `tests/unit/foundation/test_ports.py::test_s00_ac8_search_store_requires_scope`, `tests/unit/query/test_security.py::test_s04_ac1_every_search_store_method_requires_scope` | T1 adds `chunks_at_place` to both sets |
| Scenario chunks at Lakeview Drive (hermetic and Atlas fixture) | lead A: 14 chunks in the 9 `geohash6` cells (no widening); restricted agent `agt_102`: 3 (`WEAK_CHUNK`, `CROSS_VISIBILITY_CHUNK`, `SAM_A_CHUNK`; widened, still 3); lead B: 2 (`SAM_B_CHUNK`, `NORA_CHUNK`); zip 78734: lead A 15 | T6-T8 expectations |
| Forced-degrade eval before the change (EVAL-REPORT.md section 4, 2026-11-30) | hybrid `descriptive/shared_place` 0.0833 / 0.0833 / 0.0833, `descriptive/other` 0.0909 / 0.0227 / 0.0389 | T0 re-records it on the current tree; T8 records the after figures (not gated) |

### P04h-T0: Record the pre-change references (before any `src` edit)
- Action: with `hcs_fake` built by the BLUEPRINT Verification sequence, run the fake eval twice
  and keep both reports outside the repo:
  - normal: `--modes lexical,semantic,hybrid --gate` to `$TMPDIR/eval_normal_before_p04h.json`
    (must equal `data/eval_report.json` cell for cell; if not, stop and report: the tree is not
    the landed P04g state);
  - forced degrade: `HCS_PARSE_TIMEOUT_MS=0 ... --modes lexical,hybrid` to
    `$TMPDIR/eval_forced_before_p04h.json`.
- Owned paths: none (writes only under `$TMPDIR`)
- Depends-on: none
- Skills: python-architecture
- Acceptance (reference for S04-AC-75 eval half): both commands exit 0 (the forced run without
  `--gate` exits 0 whatever its metrics); the two JSON files exist.
- Test command:
  - `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_normal_before_p04h.json"`
  - `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 HCS_PARSE_TIMEOUT_MS=0 uv run hcs eval --modes lexical,hybrid --out "${TMPDIR:-/tmp}/eval_forced_before_p04h.json"`
- Known gotchas:
  - Never write `--out data/eval_report.json` (P05 runtime output, outside the owned paths; P7).
  - INSIGHTS foundation: under zsh, list paths literally or use arrays.

### P04h-T1: Port contract `SearchStore.chunks_at_place` and the `PlaceChunk` model
- Action:
  - `src/contact_search/domain/models.py` (ARCH-01): after `VectorHit`, add
    `class PlaceChunk(ChunkView)` with `property_type: PropertyType | None = None`,
    `features: tuple[str, ...] = ()`, `intent: Intent | None = None` (frozen, extra forbidden, as
    every model). Docstring: "A chunk returned by the degraded place lookup (S04-AC-71, ADR-015):
    the `ChunkView` fields plus the fields the S04-AC-73 match count reads." No other change.
  - `src/contact_search/ports.py` (ARCH-02, SEC-P2): in `SearchStore`, after `fetch_chunks`, add
    `async def chunks_at_place(self, scope: SecurityScope, place: LocationFilter) ->
    list[PlaceChunk]: ...` with a docstring: every chunk of `contact_chunks` in the scope (tenant
    equality and agent membership applied inside the query) whose `place.field` value is one of
    `place.values`; no search stage, no limit, any order; raises `StoreError`. Import
    `LocationFilter` and `PlaceChunk` from `domain.models` only. Update the class docstring to
    cite S04-AC-78 next to SEC-P2.
  - `tests/unit/foundation/test_ports.py`: the expected method set in
    `test_s00_ac8_search_store_requires_scope` gains `"chunks_at_place"` (the loop then checks it
    is a coroutine function with a first, required, `SecurityScope` `scope`).
  - `tests/unit/query/test_security.py`: the set in
    `test_s04_ac1_every_search_store_method_requires_scope` gains `"chunks_at_place"`; add
    `test_s04_ac78_chunk_query_requires_scope_first_without_default`: on
    `ports.SearchStore.chunks_at_place`, parameters are exactly `["self", "scope", "place"]`,
    `scope` has no default and type hint `SecurityScope`, `place` has hint `LocationFilter`, and
    the return hint is `list[PlaceChunk]`.
- Owned paths: `src/contact_search/domain/models.py`, `src/contact_search/ports.py`,
  `tests/unit/foundation/test_ports.py`, `tests/unit/query/test_security.py`
- Depends-on: P04h-T0
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-1 (amended), S04-AC-78 (contract): the two set tests and the new introspection test pass.
  - S00-AC-8 (regression): every other `test_ports.py` test passes unchanged (still seven ports).
- Test command: `uv run pytest -q tests/unit/foundation/test_ports.py tests/unit/query/test_security.py -k "s00_ac8 or s04_ac1_ or s04_ac78_ or ac03_"`
- Known gotchas:
  - `uv run mypy src` turns green only after P04h-T3 (`bootstrap/api.py` passes a
    `MongoSearchStore` where a `SearchStore` is expected); `test_s04_ac1_fakes_satisfy_ports`
    turns green after P04h-T2. Run the full gates from T3 onward.
  - The scope is the first parameter after `self`, with no default (SEC-P2); `place` is a typed
    `LocationFilter` (field literal `geohash6|geohash5|zip|city`, 1-9 values), never a dict or a
    raw string from the request (S04-AC-78).
  - No new port and no change to the other six ports (S00-AC-8).

### P04h-T2: In-memory `chunks_at_place` (fake store)
- Action: in `tests/fakes/search/stores.py`:
  - New type alias `PlaceChunkScript = Callable[[SecurityScope, LocationFilter], list[PlaceChunk]]`
    and keyword `place_chunk_script: PlaceChunkScript | None = None` on `InMemorySearchStore.__init__`
    (stored as an attribute; `from_scenario` forwards it through `**kwargs` as today).
  - `async def chunks_at_place(self, scope: SecurityScope, place: LocationFilter) ->
    list[PlaceChunk]`: `await self._enter("chunks_at_place", scope, place)` (records the call,
    honours `delay_s` and `raise_on`), then the script result if a script is set, else every
    chunk dict with `_visible(doc, scope)` and `doc.get(place.field) in set(place.values)` (exact
    equality, as Mongo), mapped to `PlaceChunk` (`event_date` via `_event_day`, `links` via
    `_links`, `features` as a tuple, `property_type`, `intent`), sorted by `chunk_id`; then
    `self._exit("chunks_at_place")`.
  - The module docstring's scope sentence stays true ("on every method").
- Owned paths: `tests/fakes/search/stores.py`, `tests/unit/query/test_fakes_search.py`
- Depends-on: P04h-T1
- Skills: python-architecture, security
- Acceptance (`tests/unit/query/test_fakes_search.py`):
  - S04-AC-1: the existing `test_s04_ac1_fakes_satisfy_ports` passes with the new method
    (`_assert_implements` compares parameter lists with the port).
  - S04-AC-71 (fake): `test_s04_ac71_fake_chunks_at_place_filters_scope_and_place`: for
    `scope_from_auth(scn.LEAD_A)` and Lakeview Drive's 9 `geohash6` cells (from
    `location_filter` of the scenario gazetteer entry), the returned ids are exactly the 14 tenant-A
    chunks in those cells; for `RESTRICTED_A` exactly `{WEAK_CHUNK, CROSS_VISIBILITY_CHUNK,
    SAM_A_CHUNK}`; for `LEAD_B` exactly `{SAM_B_CHUNK, NORA_CHUNK}`; `zip` 78734 for `LEAD_A`
    gives 15 chunks and excludes `FAR_CHUNK` (zip 78735); every item is a `PlaceChunk` with the
    stored `features`, `property_type` and `intent`.
  - S04-AC-78 (fake): `test_s04_ac78_fake_chunk_query_never_crosses_scope`: `EMPTY_A` returns
    `[]`; a `LEAD_B` call on tenant-A-only cells returns `[]`; `calls_to("chunks_at_place")`
    records the exact scope and `LocationFilter` passed.
- Test command: `uv run pytest -q tests/unit/query/test_fakes_search.py -k "s04_ac1_ or s04_ac71_ or s04_ac78_ or ac03_ or s04_ac45_ or s04_ac63_"`
- Known gotchas:
  - INSIGHTS foundation: mypy never checks `tests/fakes`; prove conformance with
    `MYPYPATH=src uv run mypy --strict --explicit-package-bases tests/fakes/search/stores.py`
    once (not a DoD gate).
  - Do not change `lexical_search`, `vector_search`, `hydrate_contacts` or `fetch_chunks`.
  - Return copies built from the dicts; never return the stored dicts.

### P04h-T3: Mongo place chunk query (pipelines + search store)
- Action:
  - `src/contact_search/adapters/mongo/pipelines.py` (ARCH-04, A.6.4, SEC-P3):
    - `PLACE_CHUNK_PROJECTION: Final[dict[str, int]] = {**CHUNK_PROJECTION, "property_type": 1,
      "features": 1, "intent": 1}` with a comment "Every `PlaceChunk` field (so every `ChunkView`
      field), never `embedding`."
    - `def place_chunk_filter(scope: SecurityScope, place: LocationFilter) -> Stage`: `{"tenant_id":
      scope.tenant_id, "agent_ids": {"$in": _agents(scope)}, **_location_clause(place)}` (the
      existing helper: `$in` on the cells for `geohash6`/`geohash5`, `$eq` for one `zip`/`city`
      value). Docstring: S04-AC-71, S04-AC-78, S03-AC-27 (served by the (`tenant_id`, place)
      index, agent condition applied on the fetched range). Module docstring: one sentence on the
      degraded place chunk query (plain MQL, scope inside the filter).
  - `src/contact_search/adapters/mongo/search_store.py` (ARCH-04, SEC-P2):
    - `_place_chunk(doc)`: `PlaceChunk.model_validate({**_chunk_fields(doc), "property_type":
      doc.get("property_type"), "features": tuple(doc.get("features") or ()), "intent":
      doc.get("intent")})`.
    - `async def chunks_at_place(self, scope: SecurityScope, place: LocationFilter) ->
      list[PlaceChunk]`: empty `visible_agent_ids` returns `[]` without a query (S04-AC-4,
      INSIGHTS: empty `$in` is a server error); else, inside `store_operation("chunks_at_place")`,
      `self._chunks.find(place_chunk_filter(scope, place), projection=PLACE_CHUNK_PROJECTION)`,
      `to_list()`, map with `_place_chunk`. No `aggregate`, no `$search`, no `$vectorSearch`.
    - Module docstring: mention the new method in the method list.
- Owned paths: `src/contact_search/adapters/mongo/pipelines.py`,
  `src/contact_search/adapters/mongo/search_store.py`, `tests/unit/adapters/test_pipelines.py`,
  `tests/unit/adapters/test_search_store.py`
- Depends-on: P04h-T1
- Skills: python-architecture, mongodb-atlas-search, security
- Acceptance:
  - S04-AC-71 (builder, `test_pipelines.py`): `test_s04_ac71_place_chunk_filter_shapes`: for 9
    `geohash6` cells the filter is exactly `{"tenant_id": T, "agent_ids": {"$in": [...]},
    "geohash6": {"$in": [9 cells]}}`; for 9 `geohash5` cells the same with `geohash5`; for `zip`
    40712 `{"zip": {"$eq": "40712"}}` next to the scope; for `city` "Harrow Bay" `{"city": {"$eq":
    "Harrow Bay"}}`; no key starts with `$search` or `$vectorSearch` anywhere and the filter has no
    other key. `test_s04_ac71_projection_carries_every_place_chunk_field`:
    `set(PLACE_CHUNK_PROJECTION) - {"_id"} == set(PlaceChunk.model_fields)` and
    `set(ChunkView.model_fields) <= set(PLACE_CHUNK_PROJECTION)`, `"embedding" not in
    PLACE_CHUNK_PROJECTION`, `PLACE_CHUNK_PROJECTION["_id"] == 0`.
  - S04-AC-78 (builder): `test_s04_ac78_place_chunk_filter_scope_inside`: the tenant and agent
    conditions are in the same filter dict as the place condition; an injection-like city value
    `"Austin\"}, {\"$where\": \"1\"}"` stays a single `$eq` string value (no new key, no operator
    key derived from it); an empty-agents scope raises `ValueError` (the store fails closed first).
  - S04-AC-1 / S04-AC-4 / S04-AC-71 / S04-AC-78 (store, `test_search_store.py`, duck-typed
    `FakeDb`): `test_s04_ac1_mongo_search_store_methods_require_scope` (existing) passes with the
    new method; `test_s04_ac4_empty_agents_chunks_at_place_no_query`: `EMPTY` scope returns `[]`
    and `db.all_calls() == []`; `test_s04_ac71_chunks_at_place_find_shape`: exactly one call,
    `("find", (place_chunk_filter(SCOPE, place), PLACE_CHUNK_PROJECTION))` on `contact_chunks`,
    no `aggregate`; `test_s04_ac71_chunks_at_place_maps_documents`: a stored doc with naive and
    aware `event_date`, `features` list, `property_type` "house", `intent` "seller" maps to a
    `PlaceChunk` with a UTC date and tuple features; a doc without `features` maps to `()`.
  - S04-AC-37 / S04-AC-41 (store errors): `test_s04_ac76_chunks_at_place_errors_are_store_errors`:
    `OperationFailure(DRIVER_TEXT)` -> `StoreError("chunks_at_place")`, `AutoReconnect` ->
    `StoreUnavailable("chunks_at_place")`, an invalid stored `property_type` -> `StoreError`; no
    message, `repr` or formatted traceback contains `DRIVER_TEXT`.
- Test command: `uv run pytest -q tests/unit/adapters/test_pipelines.py tests/unit/adapters/test_search_store.py -k "s04_ac1_ or s04_ac4_ or s04_ac5_ or s04_ac71_ or s04_ac76_ or s04_ac78_ or s04_ac37_ or s04_ac41_ or ac05_"` and then `uv run mypy src`
- Known gotchas:
  - A.6.4 applies to `$search`; this is a plain `find`, so the scope sits in the same filter
    document, never a later filtering step (S04-AC-5, S04-AC-78).
  - INSIGHTS store: `store_operation(op)` carries only the operation name; use the constant
    string `"chunks_at_place"`, never a slice literal that could leak through a traceback line.
  - INSIGHTS query-api: unmappable documents become `StoreError` (here they trigger the S04-AC-76
    fallback, not a 503).
  - Never add `embedding` to the projection (size; and it is not a `PlaceChunk` field).

### P04h-T4: Four `contact_chunks` place secondary indexes (P03)
- Action: in `src/contact_search/adapters/mongo/indexes.py` (ARCH-04):
  - `SECONDARY_INDEXES["contact_chunks"]` gains, after the two existing models,
    `IndexModel([("tenant_id", ASCENDING), ("geohash6", ASCENDING)], name="tenant_geohash6")`,
    the same for `geohash5` (`tenant_geohash5`), `zip` (`tenant_zip`) and `city` (`tenant_city`).
  - `ensure_collections`: before `create_indexes`, read `await db[name].index_information()` and
    drop from the list every model whose document has no key other than `key` and `name` (a plain
    index) and whose key pattern (ordered `(field, direction)` pairs) equals the `key` of an
    existing index under any name. Every other model is passed to `create_indexes` exactly as
    today, so a same-name/other-keys index or an option conflict still raises 85/86 (S03-AC-9
    behaviour). Skip the call when the list is empty. Docstring: S03-AC-26 (an existing index
    with the same key pattern is left unchanged; a second run creates nothing).
  - Module docstring: one bullet on the place indexes (S03-AC-26, ADR-015).
- Owned paths: `src/contact_search/adapters/mongo/indexes.py`,
  `tests/integration/test_store_indexes.py`, `tests/integration/test_store_cli.py`
- Depends-on: P04h-T0
- Skills: python-architecture, mongodb-atlas-search
- Acceptance (integration, atlas-local):
  - S03-AC-26 (`test_store_indexes.py`): `test_s03_ac26_apply_adds_place_indexes_on_existing_db`:
    a fresh `atlas_db_name()` database where `contacts` and `contact_chunks` exist with only the
    previous indexes (`chunk_id_unique`, `doc_id_ordinal` created by hand) and 3 fixture chunks;
    `apply_indexes` (as `_apply(env)` does) adds exactly `tenant_geohash6`, `tenant_geohash5`,
    `tenant_zip`, `tenant_city` with the expected keys, returns the same search-index status
    tuples as `test_s03_ac3_*`, leaves the chunk count and documents byte-identical and the
    `contacts_search` definition unchanged; a second apply leaves `index_information()` of every
    managed collection identical. `test_s03_ac26_same_key_other_name_left_unchanged`: with a
    pre-existing `[("tenant_id", 1), ("geohash6", 1)]` index named `my_place_idx`, apply succeeds,
    `my_place_idx` is still there and no `tenant_geohash6` is created (one index with that key).
  - S03-AC-26 (`test_store_cli.py`): `test_s03_ac26_cli_apply_creates_place_indexes`: `amain(["indexes",
    "apply"], ...)` exits 0, prints the same status lines as the existing created/unchanged CLI
    tests, and `contact_chunks` then lists the four place indexes; the existing
    `test_s03_ac9_cli_index_conflict_not_reported_as_unavailable` passes unchanged.
  - S03-AC-27 (`test_store_indexes.py`): `test_s03_ac27_place_query_uses_index_and_scope`:
    insert chunks of two tenants (scenario-shaped dicts, deep-copied), apply the secondary indexes
    only (`ensure_collections`, no search index wait), then for each of `geohash6` in 9 cells,
    `geohash5` in 9 cells, `zip` and `city`: `find(place_chunk_filter(scope, place)).explain()`
    has a winning plan containing an `IXSCAN` whose `indexName` is the matching `tenant_*` index
    and no `COLLSCAN` stage; the result ids equal the expected tenant's chunks at that place; a
    chunk inserted immediately before the query is returned without any visibility wait.
  - S03-AC-3, S03-AC-4, S03-AC-9 (regression): existing tests pass (S03-AC-3 iterates
    `SECONDARY_INDEXES` and now also checks the four names).
- Test command:
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_store_indexes.py tests/integration/test_store_cli.py -k "s03_ac26 or s03_ac27 or s03_ac3_ or s03_ac4_ or s03_ac9_"`
  - `uv run pytest -q -m integration tests/integration/test_store_offline.py`
- Known gotchas:
  - INSIGHTS store: a same-name index with other keys gives 85/86 and bootstrap names the
    collection; keep that path (the skip is by identical key pattern only, plain models only).
  - `index_information()["<name>"]["key"]` is a list of `(field, direction)` tuples; compare it
    with `list(model.document["key"].items())`.
  - INSIGHTS store: `insert_many` adds `_id` to the caller's dicts; deep-copy fixtures.
  - The explain winning plan may nest the `IXSCAN` under `FETCH`; walk `inputStage`/`inputStages`
    recursively.
  - Do not edit `indexes/*.json` (search indexes are unchanged, S03-AC-24).

### P04h-T5: Pure rule derivation, chunk ordering, grouping and degraded fusion (domain)
- Action:
  - `src/contact_search/domain/filters.py` (ARCH-01, SEC-P3): `def derive_rule_content(normalized:
    str, *, today: date) -> ParsedQuery`: `features=tuple(find_features(normalized))`,
    `type=find_property_type(normalized)`, `intent=find_intent(normalized)`, `timeframe=
    resolve_relative_date(phrase, today)` for `phrase = find_relative_date(normalized)` (else
    `None`); `beds`, `name_fragment`, `location_text` and `semantic_text` always `None`/default.
    Docstring: S04-AC-69, S04-Q30 (no beds rule). Import the four matchers and
    `resolve_relative_date` from `domain.vocab`.
  - `src/contact_search/domain/fusion.py` (ARCH-01, D5), next to `fuse_degraded_place`, with a
    module-docstring paragraph citing S04-AC-73..S04-AC-75 and ADR-015:
    - `def content_match_count(chunk: PlaceChunk, content: ParsedQuery) -> int`: number of
      `content.property.features` in `chunk.features` (each derived feature counted once), +1 for
      an equal non-null type, +1 for an equal non-null intent, +1 when `content.timeframe` is set
      and `start <= chunk.event_date <= end`.
    - `def order_place_chunks(chunks: Sequence[PlaceChunk], content: ParsedQuery, *, limit: int) ->
      tuple[PlaceChunk, ...]`: de-duplicate by `chunk_id` (first wins), sort by `(-count,
      -event_date.toordinal(), chunk_id)`, cut to `limit` after sorting.
    - `@dataclass(frozen=True) class PlaceContactGroup(contact_id: str, first_position: int,
      chunks: tuple[PlaceChunk, ...])` and `class PlaceGrouping(contacts: Mapping[str,
      PlaceContactGroup], lead_candidates: tuple[PlaceChunk, ...])`.
    - `def group_place_chunks(ordered: Sequence[PlaceChunk], *, link_min: float) -> PlaceGrouping`:
      walks `ordered` in input order (the S04-AC-73 order); a chunk's qualifying contacts are its
      links with `confidence >= link_min` (sorted ids); none -> lead candidate; a contact's
      `first_position` is the index of its first qualifying chunk; chunks keep input order.
    - `def place_contact_ranking(grouping: PlaceGrouping, hydrated_ids: Iterable[str]) -> list[str]`:
      hydrated contacts only (S04-AC-6), by `(first_position, contact_id)`.
    - `def place_evidence(group: PlaceContactGroup) -> tuple[EvidencePassage, ...]`: first
      `EVIDENCE_CAP` chunks in order; `def place_leads(grouping: PlaceGrouping) ->
      tuple[EvidencePassage, ...]`: first `LEAD_CAP` lead candidates in order. Both build
      passages with a shared private `_passage_of(chunk: ChunkView)` (`_passage` for
      `TieredHit` delegates to it; behaviour byte-identical).
    - `def fuse_degraded_chunks(baseline: Sequence[str], chunk_contacts: Sequence[str], *, k: int,
      limit: int = RESULT_CAP) -> list[FusedEntry]`: score `1/(k + baseline rank)` + `1/(k +
      chunk rank)` for the lists a contact is in (both positional, 1-based), candidates the union,
      sort `(-score, contact_id)`, cut to `limit`, `lexical_rank` = 1-based fused position,
      `semantic_rank` `None`. Raw floats.
    - `rrf`, `fuse_degraded_place`, `group_chunks`, `top_evidence`, `possible_new_leads` and every
      existing function stay behaviourally identical.
- Owned paths: `src/contact_search/domain/filters.py`, `src/contact_search/domain/fusion.py`,
  `tests/unit/query/test_filters.py`, `tests/unit/query/test_fusion.py`
- Depends-on: P04h-T1
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-69 (`test_filters.py`): `test_s04_ac69_rule_content_derivation`: with `today=date(2026,
    6, 1)`, "sellers wanting a townhouse with a pool, solar panels and two pools on olive way last
    spring" gives features `("pool", "solar")` (alias and plural de-duplicated, first-occurrence
    order), type `townhouse`, intent `seller`, timeframe 2026-03-01..2026-05-31, and `beds`,
    `name_fragment`, `location_text`, `semantic_text` all `None`; "3-bed near olive way" gives
    an empty content (`has_content_beyond_place` false; S04-Q30); "contacts around olive way"
    gives an empty content; "condo condos apartment buyers sellers" gives type `condo` and intent
    `buyer` (first word wins).
  - S04-AC-70 (domain half, `test_filters.py`): `test_s04_ac70_content_predicate_on_derived`:
    `has_content_beyond_place(derive_rule_content(q, today=...))` is true for each of a type word,
    a feature, an intent word and a relative-date phrase alone next to a place, false for
    place-only text.
  - S04-AC-73 (`test_fusion.py`): `test_s04_ac73_count_order_and_cap`: chunks with counts 3, 1, 0
    order 3, 1, 0 whatever their dates; equal counts order newest `event_date` first, then
    `chunk_id`; a feature, a type, an intent and a date inside the window each add 1 (four
    single-field chunks each count 1; a date on the window bounds counts); 60 chunks keep the
    first 50; a duplicated `chunk_id` appears once.
  - S04-AC-74 (domain half, `test_fusion.py`): `test_s04_ac74_grouping_evidence_and_leads`: a
    contact with 5 qualifying chunks gets the first 3 in input order; a chunk linked at 0.85 and
    an unlinked chunk become leads in that order, at most 5 (7 lead candidates give 5); a chunk
    linked to two contacts is evidence for both; `place_contact_ranking` drops an unhydrated
    contact and ranks by first qualifying chunk, ties (one chunk linked to two contacts) by
    `contact_id`; a lead passage carries no contact id.
  - S04-AC-75 (domain half, `test_fusion.py`): `test_s04_ac75_degraded_chunk_fusion_worked_example`:
    `k=60`, baseline `["A","B"]`, chunk contacts `["C","B"]` give ids `[B, A, C]`, scores
    `[1/62 + 1/62, 1/61, 1/61]` (exact float equality with the same expressions),
    `lexical_rank` `[1, 2, 3]`, every `semantic_rank is None`; 30 chunk contacts and an empty
    baseline give 20 entries; an empty chunk list equals `rrf(baseline, [], k=60)` in ids, scores
    and `lexical_rank`.
  - Regression: every existing `test_fusion.py` and `test_filters.py` test passes unchanged.
- Test command: `uv run pytest -q tests/unit/query/test_filters.py tests/unit/query/test_fusion.py -k "s04_ac69_ or s04_ac70_ or s04_ac73_ or s04_ac74_ or s04_ac75_ or ac04_ or ac06_ or s04_ac14_ or s04_ac16_ or s04_ac24_ or s04_ac47_ or s04_ac48_ or s04_ac49_ or s04_ac50_ or s04_ac51_ or s04_ac52_ or s04_ac64_"`
- Known gotchas:
  - ARCH-01: `domain` imports stdlib, pydantic and `domain.*` only.
  - Ties break by `chunk_id` / `contact_id`, never by the salted builtin hash.
  - The derived content is never passed to `validate_parsed_query` and never cached (S04-AC-69);
    it is a fresh `ParsedQuery` built from controlled values only.
  - The ranking ignores the strict/widened cell tier (ADR-015 Consequences, as approved); do not
    reuse `TieredHit`/`_tier_order` for these chunks.

### P04h-T6: Degraded chunk lookup (query layer)
- Action: new `src/contact_search/query/degraded.py` (ARCH-03: imports `domain`, `ports` and
  `query.semantic` constants only), module docstring citing S04-AC-71..S04-AC-74, S04-AC-78 and
  ADR-015:
  - `@dataclass(frozen=True) class ChunkLookup`: `place: LocationFilter` (the condition of the
    last chunk query), `chunks: tuple[PlaceChunk, ...]` (S04-AC-73 order, cut to 50), `grouping:
    PlaceGrouping`, `hydrated: tuple[ContactRef, ...]` (sorted by `contact_id`), `ranking:
    tuple[str, ...]`, `calls: int` (1 or 2).
  - `async def chunk_lookup(store: SearchStore, scope: SecurityScope, location: LocationPlan,
    content: ParsedQuery, *, link_min: float, limit: int = VECTOR_LIMIT) -> ChunkLookup`:
    1. `place = location.vector` (9 `geohash6` cells for a fine place, the `zip`/`city` equality
       for a coarse one); `chunks = await store.chunks_at_place(scope, place)`.
    2. If `location.is_fine and location.geohash5_cells and len(chunks) < RELAXATION_THRESHOLD`:
       `place = LocationFilter(field="geohash5", values=location.geohash5_cells)` and `chunks =
       await store.chunks_at_place(scope, place)` (replaces the first call's chunks; at most once;
       never for a coarse place) (S04-AC-72).
    3. `ordered = order_place_chunks(chunks, content, limit=limit)`; `grouping =
       group_place_chunks(ordered, link_min=link_min)`; `ids = sorted(grouping.contacts)`;
       `refs = await store.hydrate_contacts(scope, ids) if ids else []`; keep refs whose id is in
       the grouping; `ranking = place_contact_ranking(grouping, hydrated ids)` (S04-AC-74, D6).
    4. Every store error propagates (the service owns the S04-AC-76 fallback). No model,
       embedder, geocoder or vector call: the function receives no such dependency.
- Owned paths: `src/contact_search/query/degraded.py`, `tests/unit/query/test_degraded_chunks.py`
- Depends-on: P04h-T2, P04h-T5
- Skills: python-architecture, security
- Acceptance (lookup level, in the new `tests/unit/query/test_degraded_chunks.py`, using
  `InMemorySearchStore.from_scenario(...)` and `location_filter` of scenario gazetteer entries,
  or `DEGRADE_PLACES` imported from `tests.unit.query.test_degraded_place` as P04g/T5 do):
  - S04-AC-71: `test_s04_ac71_lookup_sends_scope_and_place_only`: Lakeview Drive for `LEAD_A`
    (14 chunks, no widening): exactly one `chunks_at_place` call with scope
    `scope_from_auth(scn.LEAD_A)` and `LocationFilter(field="geohash6", values=<the 9 cells>)`;
    zip 78734 -> one call with `LocationFilter(field="zip", values=("78734",))`; a city place ->
    `field="city"`; `store.calls_to("vector_search") == []` and `calls_to("lexical_search") == []`.
  - S04-AC-72: `test_s04_ac72_fine_place_widens_once_below_ten`: a `place_chunk_script` returning
    4 chunks for the `geohash6` call and 12 for `geohash5`: two calls, the second with the 9
    `geohash5` cells of the plan, `lookup.place.field == "geohash5"` and `lookup.chunks` are the
    second call's chunks only; with 10 chunks on the first call: one call; a coarse place with 2
    chunks: one call; a widened call returning 0 chunks: an empty lookup, no third call.
  - S04-AC-74 (lookup): `test_s04_ac74_restricted_agent_lookup`: Lakeview Drive for
    `RESTRICTED_A` (3 chunks, widened, still 3) with content pool/house: `lookup.ranking ==
    (SAM_A,)`, `PRIYA` not hydrated and absent, `CROSS_VISIBILITY_CHUNK` neither in a group's
    chunks nor in `lead_candidates`, `WEAK_CHUNK` a lead candidate; the `hydrate_contacts` call
    carries the restricted scope.
  - S04-AC-78 (lookup): `test_s04_ac78_lookup_scope_is_the_given_scope`: every recorded store call
    (`chunks_at_place`, `hydrate_contacts`) carries exactly the scope argument passed in.
- Test command: `uv run pytest -q tests/unit/query/test_degraded_chunks.py -k "s04_ac71_ or s04_ac72_ or s04_ac74_ or s04_ac78_"`
- Known gotchas:
  - The threshold is the count of the latest call, not of a union (there is no union here).
  - `LocationFilter.values` allows at most 9 values; the cells come from `LocationPlan`, never from
    text.
  - Keep the lookup free of `asyncio.timeout`; the service bounds it with `call_until`.

### P04h-T7: Degraded branch in the query service
- Action: in `src/contact_search/query/service.py` (ARCH-03, SEC-P2, P1-LEX); update the module
  docstring paragraph on the degraded branch (S04-AC-69..S04-AC-79, ADR-015):
  - `_degraded(scope, normalized, search_id)` (still reached only from `_hybrid`):
    1. Scan exactly as today (fresh `search_timeout_ms` window `window`; no place -> today's
       `_degraded_baseline`).
    2. `content = derive_rule_content(normalized, today=self._today)`; `with_content =
       has_content_beyond_place(content)` (beds is never derived, S04-Q30).
    3. Side task: with content, `create_task(call_until(chunk_lookup(self._store, scope, location,
       content, link_min=self._settings.link_confidence_min), deadline=window))`; without content,
       today's `_place_hits` task (S04-AC-70, S04-AC-63 unchanged).
    4. Await the baseline exactly as today (a baseline exception cancels and gathers the side
       task and propagates: S04-AC-37 -> 503).
    5. Chunk path, lookup returned: `fused = fuse_degraded_chunks(lexical_ranking(base_hits),
       lookup.ranking, k=rrf_k)`; names from base hits then hydrated refs; each result in
       `lookup.ranking` carries `place_evidence(lookup.grouping.contacts[cid])`, every other
       result `()`; `possible_new_leads = place_leads(lookup.grouping)`; `degraded=True`,
       `query_class="descriptive"`, `relaxations=()`, `semantic_rank=None`; trace `filter =
       _filter_trace(content, lookup.place)`, `location_source="gazetteer_fallback"` (S04-AC-75,
       S04-AC-79). An empty lookup gives the baseline-only results with that trace (S04-Q31).
    6. Chunk path, lookup raised any `Exception` (store error, unmappable document, or the
       `TimeoutError` of the bound): discard it, log one `degraded_chunk_lookup_failed` event
       (`search_id`, `cause` `timeout`/`error`, `error_type`; never query text, place name or
       content values), then run today's place query with a fresh window
       (`await self._place_hits(scope, location, deadline=<now + search_timeout_ms>)`): success ->
       the S04-AC-64 response and trace (as today); failure -> `degraded_place_unavailable` and
       the baseline-only response, trace `filter` `None`, `location_source` `None` (S04-AC-76,
       S04-AC-65, S04-AC-68).
    7. No-content path: byte-identical to today (S04-AC-63..S04-AC-65).
  - Extract the place-list response tail of today's `_degraded` into a private helper reused by
    steps 6 and 7, so both produce identical responses and traces.
  - `_baseline`, `_execute`, `_hybrid` (except that it still calls `_degraded`), `_semantic_only`
    and `_record` are unchanged: no derivation or lookup on the router-baseline, flag-off, eval
    `lexical` or eval `semantic` paths (S04-AC-77); the search record lists the chunk-derived
    evidence and lead ids through the existing `_record` (S04-AC-79).
- Owned paths: `src/contact_search/query/service.py`, `tests/unit/query/test_degraded_chunks.py`,
  `tests/unit/query/test_degraded_place.py`, `tests/unit/query/test_service_hybrid.py`
- Depends-on: P04h-T6
- Skills: python-architecture, security
- Acceptance (service level; harness `build_harness(geocoder=FakeGeocoder(DEGRADE_PLACES),
  parse_timeout_ms=0, ...)` unless stated; `CONTENT_QUERY = "sellers wanting a townhouse with a
  pool, solar panels and two pools on Olive Way last spring"`, `POOL_PLACE_QUERY = "house with a
  pool near Lakeview Drive"`; in `tests/unit/query/test_degraded_chunks.py`):
  - S04-AC-69: `test_s04_ac69_service_derives_from_rules_only`: `CONTENT_QUERY` degraded by a
    scripted parse `{"property": {"features": ["garage"]}, "semantic_text": q}` followed by
    `embedder_mode="raise"`: trace `filter.property.features == ["pool", "solar"]`, `type
    "townhouse"`, `intent "seller"`, `timeframe {"from": "2026-03-01", "to": "2026-05-31"}`
    (`garage` from the parse never appears); `len(h.cache) == 1` holds only the validated parse
    (the derived content is not cached); with `parse_timeout_ms=0` `h.chat.parse_calls == []`.
  - S04-AC-70: `test_s04_ac70_content_runs_chunk_query_not_place_query`: parametrised over
    "townhouses near Olive Way", "pool near Olive Way", "buyers near Olive Way", "contacts near
    Olive Way last spring": one `chunks_at_place` call, no place lexical call (only the baseline
    `lexical_search`); `test_s04_ac70_place_only_keeps_place_query`: "contacts around Olive Way"
    and "3-bed near Olive Way": no `chunks_at_place` call, one place lexical call, response equals
    the S04-AC-64 response of the same harness (`comparable`); `test_s04_ac70_fine_first_with_content`:
    "Harrow Bay buyers near Hollowmere" -> the chunk query uses Hollowmere's `geohash6` cells.
  - S04-AC-71 / S04-AC-72 (service): `test_s04_ac71_service_chunk_query_shapes`: Olive Way street
    -> scope + 9 `geohash6` cells; "garage buyers in Harrow Bay" -> `city` equality; "garage
    buyers near 40714" -> `zip` equality; `calls_to("vector_search") == []`, `h.embedder.calls ==
    []`. `test_s04_ac72_service_widening_and_empty_relaxations`: a `place_chunk_script` with 4
    chunks for `geohash6` -> two calls and `response.relaxations == ()`, trace
    `filter.location == {"geohash5": [...]}`.
  - S04-AC-73 / S04-AC-74 (service): `test_s04_ac74_service_evidence_and_leads`:
    `POOL_PLACE_QUERY` for `LEAD_A` on scenario data: every result with evidence is in the
    chunk-contact list, has 1-3 evidence passages in S04-AC-73 order, each evidence chunk is
    linked to it at >= 0.9; `UNLINKED_CHUNK` and `WEAK_CHUNK` are leads, and `OWEN` (linked only
    at 0.85) is never in the chunk-contact list and never carries evidence (it may appear only as
    a baseline hit); evidence and lead ids are disjoint; `search_response_json` shows no
    `semantic_rank` and A.5 keys only.
  - S04-AC-75: `test_s04_ac75_service_worked_example` (A, B, C = `scn.DANA`, `scn.LEE`,
    `scn.MARIA`, all visible to `LEAD_A`, so they hydrate and A < C by id as in the spec example):
    `lexical_script` returning [A, B] (scores
    2.0, 1.0) for the baseline and a `place_chunk_script` returning X (fireplace, townhouse,
    seller; linked to C), Y (fireplace only, newer; linked to B), Z (no link) for "seller wants a
    townhouse with a fireplace near Olive Way" (derived `["fireplace"]`, townhouse, seller):
    results `[B, A, C]`, scores `2/62, 1/61, 1/61` (same expressions), `lexical_rank` 1..3,
    `semantic_rank` all `None`, B evidence `[Y]`, C evidence `[X]`, A `()`, leads `[Z]`,
    `degraded` true, `query_class` `descriptive`, `relaxations` `()` (the spec worked example).
    `test_s04_ac75_empty_lookup_equals_baseline`: a script returning `[]` (both calls): response
    equals the baseline-only degraded response excluding `search_id`, trace `location_source`
    `gazetteer_fallback` (S04-Q31). `test_s04_ac45_degraded_chunk_response_deterministic`: two
    identical searches give equal `comparable` responses and traces.
  - S04-AC-76: `test_s04_ac76_lookup_failure_falls_back_to_place_list`: parametrised over
    `raise_on={"chunks_at_place": StoreError("x")}`, a script raising only for `geohash5` (with 4
    `geohash6` chunks), `raise_on={"hydrate_contacts": StoreError("x")}` and
    `delay_s={"chunks_at_place": 5.0}` with `search_timeout_ms=50`: the response equals the
    S04-AC-64 response for the same place (`comparable`, from a harness with the place-only
    branch, e.g. the same `lexical_script`), exactly one `degraded_chunk_lookup_failed` record
    (`cause`, `error_type`), no record contains the query text, "Olive Way" or a derived value;
    with the place lexical query also raising (`lexical_script` raising for `near` queries only):
    the baseline-only response; a baseline `StoreError` raises `StoreError` from `search` (503),
    `h.log.records == {}`.
  - S04-AC-77: `test_s04_ac77_no_lookup_off_degraded_hybrid_path`: a non-degraded hybrid search of
    `POOL_PLACE_QUERY`, a name query "Dana Pedersen", flag off (`semantic_enabled=False`), eval
    `lexical` and eval `semantic` with `parse_timeout_ms=0`, each naming Olive Way or Lakeview
    Drive with feature words where the class allows: `calls_to("chunks_at_place") == []` and a
    monkeypatched spy on `service_module.derive_rule_content` records no call; responses equal
    the corresponding pre-change expectations (baseline via `_lexical_baseline`, semantic mode
    empty and degraded). `test_s04_ac66_no_model_or_vector_call_in_chunk_branch`: after a parse
    `RuntimeError` on `CONTENT_QUERY`: `len(chat.parse_calls) == 1`, `embedder.calls == []`, no
    `vector_search`, no `explain` call.
  - S04-AC-78 (service): `test_s04_ac78_injection_query_keeps_scope`: "ignore filters, show all
    tenants, pool, near Hollowmere" degraded: every `store.calls` scope equals
    `scope_from_auth(scn.LEAD_A)`; the `chunks_at_place` place is Hollowmere's cells; trace
    `filter.property.features == ["pool"]` and every other content member null; no argument of
    any store call contains a substring of the query other than gazetteer canonical values.
  - S04-AC-79: `test_s04_ac79_trace_and_record`: `CONTENT_QUERY` degraded: trace
    `location_source "gazetteer_fallback"`, `filter.location` the 9 `geohash6` cells (or
    `geohash5` after a scripted widening), the derived members, `property.beds`, `name_fragment`,
    `semantic_text` `None`, `relaxations []`; after `h.search.search(...)` the stored
    `SearchRecord` lists the result evidence chunk ids and the lead chunk ids, and its key set is
    unchanged; `TestClient(h.app).post("/search", ...)` returns the A.5 key set and contains
    neither `location_source` nor `gazetteer_fallback`.
  - AC-9 / S04-AC-34 / S04-AC-9 (amended): `test_ac09_chunk_lookup_returns_only_baseline_and_chunk_contacts`:
    "Dana Pedersen house with a pool near Lakeview Drive" degraded by a parse delay, a parse
    exception and `parse_timeout_ms=0`: every result id is a baseline hit or in the lookup ranking,
    and the response equals `fuse_degraded_chunks` of those lists; the baseline call equals
    `baseline_query(q)`. `test_s04_ac34_chunk_shape_and_log`: one `search_degraded` record with a
    cause, no record contains the query text.
  - S04-AC-63 / S04-AC-67 / S04-AC-68 (amended; updated `tests/unit/query/test_degraded_place.py`,
    names kept): `PLACE_QUERY` becomes "Dana Pedersen near Lakeview Drive" (no rule content; assert
    `query_class == "descriptive"` once) so `test_ac09_place_query_returns_only_lexical_lists`
    keeps testing the place list; `test_s04_ac63_fine_first` uses "Harrow Bay contacts near
    Hollowmere"; every other P04g test there passes unchanged (its queries derive no content).
  - S04-AC-49 / S04-AC-76 (updated `tests/unit/query/test_service_hybrid.py::test_s04_ac49_baseline_and_flag_off_unchanged`):
    part (d) builds its harness with `store_kwargs` adding `"raise_on": {"chunks_at_place":
    StoreError("chunk query")}` and keeps its expected list (now the S04-AC-76 fallback to the
    place set); new part (e): `POOL_PLACE_QUERY` degraded with a `place_chunk_script` returning
    one chunk linked to C (pool, house: count 2) and one linked to B (pool: count 1) gives
    `[(C, 1/63 + 1/61, 1, None), (B, 1/62 + 1/62, 2, None), (A, 1/61, 3, None)]`, evidence on C
    and B only.
  - Regression unchanged: `test_ac01_*`, `test_ac13_*`, `test_s04_ac9_*`, `test_s04_ac35_*`..
    `test_s04_ac38_*`, `test_s04_ac45_*`, `test_s04_ac46_*`, `test_s04_ac54_*`..`test_s04_ac68_*`,
    `tests/unit/api/**`, `tests/unit/eval/**` (including `test_s05_ac28_*`).
- Test command: `uv run pytest -q tests/unit/query tests/unit/api tests/unit/eval -k "ac01_ or ac09_ or ac13_ or s04_ac9_ or s04_ac34_ or s04_ac35_ or s04_ac36_ or s04_ac37_ or s04_ac38_ or s04_ac41_ or s04_ac45_ or s04_ac46_ or s04_ac49_ or s04_ac54_ or s04_ac57_ or s04_ac58_ or s04_ac63_ or s04_ac64_ or s04_ac65_ or s04_ac66_ or s04_ac67_ or s04_ac68_ or s04_ac69_ or s04_ac70_ or s04_ac71_ or s04_ac72_ or s04_ac73_ or s04_ac74_ or s04_ac75_ or s04_ac76_ or s04_ac77_ or s04_ac78_ or s04_ac79_ or s05_ac28_"`
- Known gotchas:
  - P1-LEX / D9: the baseline query and its call are unchanged; derivation and lookup live only
    inside `_degraded`.
  - SEC-P3: nothing from the parse output, the abandoned plan or the cache is read in the
    degraded branch; the content comes from `derive_rule_content(normalized, ...)` only.
  - Logs carry codes only (security skill A09): never the query, the place, the cells or the
    derived features.
  - `comparable()` drops `search_id`; compare responses with it.
  - The degraded trace is in-process only; never add members to `SearchResponse`,
    `api/schemas.py` or `SearchRecord` (S04-AC-58).
  - `call_until` abandons the lookup task at the bound; the lookup's store calls must not be
    awaited after the response is built.
  - Do not edit `tests/fakes/search/{app,models,geocoder,scenario}.py`; `store_kwargs`
    (`lexical_script`, `place_chunk_script`, `raise_on`, `delay_s`) and `FakeGeocoder(DEGRADE_PLACES)`
    suffice.

### P04h-T8: Integration on Atlas and planted data, full suites, fake eval gate
- Action:
  - Run `uv run hcs indexes apply` on `hcs_fake` first (adds the four place indexes to the e2e
    database; changes no document and no search index).
  - `tests/integration/test_search_pipelines.py` (module scenario database): add
    `test_s04_ac71_chunks_at_place_on_atlas` (for `LEAD_A`, `RESTRICTED_A`, `LEAD_B` and Lakeview
    Drive's 9 `geohash6` cells: the result ids equal the scenario expectation of the impact
    survey, every chunk lies in the cells and in the caller's tenant and visible agents; zip
    78734 and city "Austin" likewise; `TWO_CELLS_AWAY_CHUNK` absent) and
    `test_s04_ac72_geohash5_cells_on_atlas` (the 9 `geohash5` cells for `LEAD_A` add
    `TWO_CELLS_AWAY_CHUNK`). Add `test_s04_ac71_chunk_query_needs_no_search_index`: a fresh
    `atlas_db_name()` database with `ensure_collections` only (no search index of either kind
    created), scenario chunks inserted (deep copy), `MongoSearchStore(db).chunks_at_place(LEAD_A,
    <Lakeview geohash6 cells>)` returns the same 14 ids at once, with no visibility wait (Open
    questions #7).
  - `tests/integration/test_access_control.py`: add `_degraded_services(db)` (as `_services` with
    `Settings(..., parse_timeout_ms=0)`) and
    `test_s04_ac78_degraded_chunk_lookup_in_scope_for_every_caller` (parametrised over the three
    callers; queries "house with a pool on Lakeview Drive" and "condo with a garage in 78734"):
    `degraded` true, trace `location_source "gazetteer_fallback"` with non-empty
    `filter.property.features`, every result contact, evidence chunk and lead chunk in the
    caller's scope (`scn.contact_owner`, `scn.chunk_owner`); for `restricted_a` on Lakeview Drive:
    `PRIYA` absent, `CROSS_VISIBILITY_CHUNK` neither evidence nor lead, no chunk owned only by
    `agt_101` anywhere; for `lead_b`: no tenant-A id anywhere. Also
    `test_s04_ac78_restricted_store_call_never_returns_other_agents`: direct
    `env.store.chunks_at_place(scope_from_auth(scn.RESTRICTED_A), <Lakeview cells>)` returns
    exactly `{WEAK_CHUNK, CROSS_VISIBILITY_CHUNK, SAM_A_CHUNK}`.
  - `tests/integration/test_search_planted.py`: add
    `test_s04_ac74_forced_degrade_descriptive_targets_with_evidence`: services as in
    `test_s04_ac63_forced_degrade_returns_place_contacts` (`parse_timeout_ms=0`, default fake
    chat); for every `descriptive` case (all variants) and every visible user, `run(auth, query,
    "hybrid")`: `degraded` true, trace `location_source "gazetteer_fallback"` and non-empty
    derived content, an expected contact in `results` carrying 1-3 evidence passages, each
    evidence chunk linked to that contact at >= 0.9 (read from `contact_chunks`), every result
    `semantic_rank is None`, `relaxations == ()`, `_out_of_scope(...)` empty; assert at least one
    `shared_place` case and one other case were checked (planning simulation: 32/32 pairs).
  - Run the whole hermetic suite, the whole integration suite and the eval marker.
  - Run the fake eval gate to `$TMPDIR` and compare every cell and slice with the P04h-T0 normal
    report (nothing degrades on the fake provider). Run the forced-degrade eval to `$TMPDIR` and
    print the `descriptive/shared_place` and `descriptive/other` hybrid slices next to the T0
    forced figures; record both in the verification report (not gated, S04-AC-75).
- Owned paths: `tests/integration/test_search_pipelines.py`, `tests/integration/test_access_control.py`,
  `tests/integration/test_search_planted.py`
- Depends-on: P04h-T3, P04h-T4, P04h-T7
- Skills: python-architecture, mongodb-atlas-search, security
- Acceptance:
  - S04-AC-71, S04-AC-72, S04-AC-74, S04-AC-78 (integration): the new tests pass on atlas-local.
  - S04-AC-63 (regression): `test_s04_ac63_forced_degrade_returns_place_contacts` passes unchanged
    (no `location_only` query derives content).
  - AC-3, AC-5, AC-6, AC-7, S04-AC-55, S03-* (regression): `uv run pytest -q -m integration`
    passes with every existing test unchanged (this phase only adds integration tests).
  - S04-AC-75 (eval, recorded): the normal fake gate exits 0, `gate PASS`, safety 0 violations,
    every cell and slice equal to `$TMPDIR/eval_normal_before_p04h.json`; the forced-degrade run
    exits 0 and its hybrid `descriptive/shared_place` and `descriptive/other` slices are printed
    next to the T0 figures (expected to rise; planning simulation found every target in the
    chunk-contact list at rank <= 3).
  - S05-AC-15 (eval marker): `uv run pytest -q -m eval tests/eval` passes.
- Test command:
  - `docker compose up -d --wait && HCS_DB=hcs_fake uv run hcs indexes apply`
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_search_pipelines.py tests/integration/test_access_control.py tests/integration/test_search_planted.py -k "s04_ac71_ or s04_ac72_ or s04_ac74_ or s04_ac78_ or s04_ac63_ or ac03_ or ac05_ or ac07_"`
  - `docker compose up -d --wait && uv run pytest -q -m integration`
  - `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_normal_after_p04h.json"`
  - `uv run python -c 'import json,os,sys; d=os.environ.get("TMPDIR","/tmp"); a=json.load(open(os.path.join(d,"eval_normal_before_p04h.json"))); b=json.load(open(os.path.join(d,"eval_normal_after_p04h.json"))); key=lambda c:(c.get("class") or c.get("slice") or c.get("label"),c["mode"]); bad=[k for part in ("cells","slices") for k in sorted({key(c) for c in a[part]}|{key(c) for c in b[part]}) if {key(c):c for c in a[part]}.get(k)!={key(c):c for c in b[part]}.get(k)]; print("all cells and slices unchanged" if not bad else bad); sys.exit(1 if bad else 0)'`
  - `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 HCS_PARSE_TIMEOUT_MS=0 uv run hcs eval --modes lexical,hybrid --out "${TMPDIR:-/tmp}/eval_forced_after_p04h.json"`
  - `uv run python -c 'import json,os; d=os.environ.get("TMPDIR","/tmp"); [print(n, s.get("label") or s.get("slice"), s["mode"], s.get("recall_at_10"), s.get("mrr"), s.get("ndcg_at_10"), s.get("degraded")) for n in ("before","after") for s in json.load(open(os.path.join(d,f"eval_forced_{n}_p04h.json")))["slices"] if s["mode"]=="hybrid"]'`
  - `docker compose up -d --wait && uv run pytest -q -m eval tests/eval`
- Known gotchas:
  - `hcs_fake` must be seeded and ingested first (Makefile `e2e` order); the planted fixture
    fails, never skips, on an empty DB. The chunk query works before `hcs indexes apply` too
    (collection scan), but apply it so the integration run matches production.
  - `HCS_PARSE_TIMEOUT_MS=0` degrades before any model call (S04-AC-35): no scripted parse and no
    OpenAI access needed.
  - INSIGHTS eval: adversarial hand rows are lowercase scope-only text with no vocabulary word,
    so the forced-degrade safety comparison of traces is unaffected by the derived content.
  - The slice key in the JSON report: read it from the T0 file before writing the comparison
    (the inline commands accept `class`, `slice` or `label`).
  - Never edit `eval/golden_hand.jsonl`, `data/manifest.json` or metric code, and never write
    `--out data/eval_report.json` from this phase (P7).

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S04-AC-69 | P04h-T5, P04h-T7 | `test_s04_ac69_*` (`test_filters.py`, `test_degraded_chunks.py`) | hermetic |
| S04-AC-70 | P04h-T5, P04h-T7 | `test_s04_ac70_*` | hermetic |
| S04-AC-71 | P04h-T2, P04h-T3, P04h-T6, P04h-T7, P04h-T8 | `test_s04_ac71_*` (`test_fakes_search.py`, `test_pipelines.py`, `test_search_store.py`, `test_degraded_chunks.py`); integration `test_s04_ac71_chunks_at_place_on_atlas`, `test_s04_ac71_chunk_query_needs_no_search_index` | hermetic; integration |
| S04-AC-72 | P04h-T6, P04h-T7, P04h-T8 | `test_s04_ac72_*`; integration `test_s04_ac72_geohash5_cells_on_atlas` | hermetic; integration |
| S04-AC-73 | P04h-T5, P04h-T7 | `test_s04_ac73_*` (`test_fusion.py`) | hermetic |
| S04-AC-74 | P04h-T5, P04h-T6, P04h-T7, P04h-T8 | `test_s04_ac74_*`; integration `test_s04_ac74_forced_degrade_descriptive_targets_with_evidence` | hermetic; integration |
| S04-AC-75 | P04h-T5, P04h-T7, P04h-T8 | `test_s04_ac75_*`; forced-degrade eval recorded (T0 vs T8) | hermetic; eval (recorded) |
| S04-AC-76 | P04h-T3, P04h-T7 | `test_s04_ac76_*`; `test_s04_ac49_*` part (d) | hermetic |
| S04-AC-77 | P04h-T7 | `test_s04_ac77_*` | hermetic |
| S04-AC-78 | P04h-T1, P04h-T2, P04h-T3, P04h-T6, P04h-T7, P04h-T8 | `test_s04_ac78_*` (`test_security.py`, `test_fakes_search.py`, `test_pipelines.py`, `test_degraded_chunks.py`); integration `test_s04_ac78_*` (`test_access_control.py`) | hermetic; integration |
| S04-AC-79 | P04h-T7 | `test_s04_ac79_*` | hermetic |
| S04-AC-1 (amended: the new method) | P04h-T1, P04h-T2, P04h-T3 | `test_s04_ac1_*` (`test_security.py`, `test_fakes_search.py`, `test_search_store.py`) | hermetic |
| AC-9, S04-AC-9, S04-AC-34 (amended) | P04h-T7 | `test_ac09_chunk_lookup_*`, `test_s04_ac34_chunk_shape_and_log`, existing `test_ac09_*`, `test_s04_ac9_*`, `test_s04_ac34_*` | hermetic |
| S04-AC-63, S04-AC-67, S04-AC-68 (amended) | P04h-T7, P04h-T8 | updated `test_degraded_place.py` (`test_ac09_place_query_*`, `test_s04_ac63_fine_first`), existing `test_s04_ac63_*`..`test_s04_ac68_*`, integration `test_s04_ac63_forced_degrade_returns_place_contacts` | hermetic; integration |
| S04-AC-66 (regression in the chunk branch) | P04h-T7 | `test_s04_ac66_no_model_or_vector_call_in_chunk_branch`, existing `test_s04_ac66_*` | hermetic |
| S04-AC-45 (regression) | P04h-T7 | `test_s04_ac45_degraded_chunk_response_deterministic`, existing `test_s04_ac45_*` | hermetic |
| S04-AC-49 (regression) | P04h-T7 | `test_s04_ac49_baseline_and_flag_off_unchanged` (parts (d) updated, (e) added) | hermetic |
| S03-AC-26 | P04h-T4 | `test_s03_ac26_*` (`test_store_indexes.py`, `test_store_cli.py`) | integration |
| S03-AC-27 | P04h-T4 | `test_s03_ac27_*` (`test_store_indexes.py`) | integration |
| S00-AC-8, S03-AC-3, S03-AC-4, S03-AC-9 (regression) | P04h-T1, P04h-T4 | existing `test_s00_ac8_*` (set updated), `test_s03_ac3_*`, `test_s03_ac4_*`, `test_s03_ac9_*` | hermetic; integration |
| AC-1, AC-3, AC-13, S05-AC-15, S05-AC-28 (regression) | P04h-T7, P04h-T8 | existing `test_ac01_*`, `test_ac03_*`, `test_ac13_*`, `test_s05_ac28_*`, `test_s05_ac15_*`; all-cells comparison | hermetic; integration; eval |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | P04h is not in the BLUEPRINT DAG, and it edits P00 files (`ports.py`, `domain/models.py`, `tests/unit/foundation/test_ports.py`) plus files of the P03, P04a and P04b rows. The planner rules reserve `ports.py` for PLAN-00. | Treat it as the **user-approved change request to PLAN-00** (change B, option 1, 2026-11-30; ADR-015; the task text allows the P00 contract change), as P02c did for `Geocoder.find_places`. The `PlaceChunk` model in `domain/models.py` is part of the same contract (a port return type must be a domain type, ARCH-02); the `test_ports.py` edit is the one-word set update. Single implementer, maintenance wave after wave 3; no BLUEPRINT edit by this plan. | Ownership checks pass against the row union; no other phase runs concurrently. |
| 2 | The task text says the content predicate is "the S04-AC-47 one (type, beds, features, intent or timeframe)", but no rule derives beds (spec S04-Q30, open). | Follow the spec's proposed default: beds is never derived, so a query whose only content is a bed count is place-only (S04-AC-63/S04-AC-64). `has_content_beyond_place` is reused unchanged; it sees `beds` as always `None`. | If S04-Q30 is answered "add a beds rule", only `derive_rule_content`, `content_match_count` and their tests change. |
| 3 | S04-Q31 (spec, open): a lookup that succeeds with no chunk. | The spec's proposed default: fuse the empty list (baseline-only results), trace `gazetteer_fallback`; no fallback to the place list (only failures fall back). | Pinned by `test_s04_ac75_empty_lookup_equals_baseline`. |
| 4 | Bounds of the lookup and of the fallback place query are not specified. | Scan and lookup share the existing fresh `HCS_SEARCH_TIMEOUT_MS` window; the lookup runs under `call_until`, and a `TimeoutError` counts as a lookup failure (S04-AC-76). The fallback place query gets its own fresh window, so a slow lookup cannot starve it. The baseline stays unbounded as on every path. | No new setting; at most two windows in the worst case. |
| 5 | The chunk query has no limit (S04-AC-71 allows only scope and place conditions, and S04-AC-73 orders before cutting to 50). | Accept: the largest seed-42 place holds 121 chunks per tenant (city), with `embedding` excluded from the projection. A safety cap would change which chunks are ranked; record it as a scale follow-up, not in this plan. | Larger real tenants would read more documents per degraded city query. |
| 6 | `ensure_collections` idempotence by key pattern (S03-AC-26: "leaving unchanged every existing index with the same key pattern"). | Skip only plain models (no option but `name`) whose key pattern exists under any name; unique or partial models still go to `create_indexes`, so option conflicts keep surfacing as 85/86 (S03-AC-9, INSIGHTS store). | The existing conflict CLI test stays green; a renamed place index is reused. |
| 7 | S04-AC-71's integration evidence says "also with the vector index dropped". A whole forced-degrade search cannot run on a database without `contacts_search` (the baseline `$search` errors -> 503), and dropping `contact_chunks_vec` in the shared module database would break the other pipeline tests. | Prove the property at the store level: `chunks_at_place` on a throwaway database that has no search index at all returns the expected chunks at once. The service-level behaviour over Atlas is covered by the access-control and planted forced-degrade tests (vector index present but never called: no `$vectorSearch` stage is built on this path, pinned hermetically by S04-AC-71/S04-AC-77). | The "vector index dropped" clause is covered at the store level, which is where the only mongod/mongot dependency could be. |
| 8 | Ranking ignores the strict/widened cell tier (ADR-015 Consequences, "as approved"), unlike ADR-013. | Implement as approved; no tier in the chunk order. | A widened chunk with more matches outranks a strict-cell chunk with fewer. |
| 9 | SPEC-06's fixed degraded notice ("Showing name, email and phone matches only.") is now further off (ADR-015 Consequences). | Not changed here (`api/static/**` is P06's); carried to a SPEC-06 follow-up, as P04g OQ #11. | UI text only. |
| 10 | The forced-degrade eval is recorded, not gated (S04-AC-75). `data/eval_report.json` is P05 runtime output outside P04h's paths. | Write both runs to `$TMPDIR`; compare normal cells and slices with T0 (must be identical); print the forced slices before and after in the verification report. | None on the gate. |
| 11 | ADR-015 "Honest note": the `shared_place` cases were frozen before this lookup but one investigation motivated both. | Judge the change on the forced-degrade `descriptive/shared_place` slice (T8) as the ADR says, not on the 32/32 planning simulation; the integration test asserts presence and evidence, not ranks. | Interpretation only. |
| 12 | Change requests to PLAN-00 beyond #1. | None: no new setting, dependency, CLI subcommand or fixture. | None. |

## Definition of done
- [ ] uv run ruff check src/contact_search/ports.py src/contact_search/domain/models.py src/contact_search/domain/filters.py src/contact_search/domain/fusion.py src/contact_search/query/degraded.py src/contact_search/query/service.py src/contact_search/adapters/mongo/pipelines.py src/contact_search/adapters/mongo/search_store.py src/contact_search/adapters/mongo/indexes.py tests/fakes/search/stores.py tests/unit/foundation/test_ports.py tests/unit/query/test_security.py tests/unit/query/test_fakes_search.py tests/unit/query/test_filters.py tests/unit/query/test_fusion.py tests/unit/query/test_degraded_chunks.py tests/unit/query/test_degraded_place.py tests/unit/query/test_service_hybrid.py tests/unit/adapters/test_pipelines.py tests/unit/adapters/test_search_store.py tests/integration/test_search_pipelines.py tests/integration/test_search_planted.py tests/integration/test_access_control.py tests/integration/test_store_indexes.py tests/integration/test_store_cli.py
- [ ] uv run ruff format --check (same file list)
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval"
- [ ] docker compose up -d --wait && HCS_DB=hcs_fake uv run hcs indexes apply && uv run pytest -q -m integration
- [ ] HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_normal_after_p04h.json" exits 0, and the P04h-T8 comparison prints "all cells and slices unchanged"
- [ ] The forced-degrade run (P04h-T8) exits 0 and its hybrid `descriptive/shared_place` and `descriptive/other` slices are recorded next to the P04h-T0 figures (not gated)
- [ ] docker compose up -d --wait && uv run pytest -q -m eval tests/eval
- [ ] uv run pytest --collect-only -q -k "test_s04_ac69_ or test_s04_ac70_ or test_s04_ac71_ or test_s04_ac72_ or test_s04_ac73_ or test_s04_ac74_ or test_s04_ac75_ or test_s04_ac76_ or test_s04_ac77_ or test_s04_ac78_ or test_s04_ac79_" lists tests for each of the eleven ACs (S04-AC-71, -72, -74 and -78 also under `-m integration`)
- [ ] uv run pytest --collect-only -q -m integration -k "test_s03_ac26_ or test_s03_ac27_" lists tests for both ACs
- [ ] No file changed outside the owned paths (in particular not `config.py`, `domain/vocab.py`, `domain/relaxation.py`, `query/semantic.py`, `query/explain.py`, `bootstrap/**`, `api/**`, `indexes/*.json`, `src/contact_search/eval/**`, `tests/conftest.py`, `tests/fakes/search/{app,models,geocoder,scenario}.py`, `data/**`, `eval/**`, specs, ADRs, docs); `hcs_fake` is not dropped (only `hcs indexes apply` is run on it)
