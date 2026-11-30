# PLAN-SPEC-04-timeout: Startup warm-up and location-aware degraded response
Spec: specs/SPEC-04-query-api.md (new S04-AC-59..S04-AC-68; amended AC-9, S04-AC-9, S04-AC-34,
S04-AC-57, S04-AC-58; decision S04-Q27; open S04-Q28; Contracts "Retrieval behaviour" bullet
"Location-aware degraded response", "runtime" bullet on `hcs serve` warm-up and the
`model_warmup_failed` record, "Eval-facing modes" degraded-trace bullet; the startup warm-up
sequence diagram; edge cases "Parse times out ..." through "First search after a successful
warm-up ...") + docs/adr/ADR-014-parse-timeout-resilience.md. Related: ADR-009 amendment
(S04-AC-54 scan and fine-first rule, reused here), ADR-003 amendment (set semantics, rank 1).
Phases: P04g
Execution mode: single
Depends-on phases: P04a, P04b, P04c, P04d, P04f (all landed: `Geocoder.find_places`,
`domain.filters.first_place_mention`, `SemanticBranch._scan`, trace `location_source`); P05
(landed: `bootstrap/eval.py`, the eval gate) and P06 (landed, untouched)

## Goal
Two user-approved changes (S04-Q27, ADR-014), nothing else:

1. **Startup warm-up (S04-AC-59..S04-AC-62).** When `hcs serve` starts with the semantic flag on,
   and when an eval run that selects `semantic` or `hybrid` starts, the composition root makes one
   parse call (fixed built-in text, injected `today`) and one embedding call (fixed built-in
   text), each bounded by 10 s, finished before the first request or query. Never fatal: a
   timeout or error logs one `model_warmup_failed` event (call, cause, error type; never text,
   output, key, token or setting value) and startup continues. Outputs are discarded unvalidated,
   never touch the parse cache or the search log and never count in a search's budget. Flag off
   and eval `lexical`-only runs make no call; the fake provider makes no network call.
2. **Location-aware degraded response (S04-AC-63..S04-AC-68).** On the hybrid path only
   (`POST /search`, eval `hybrid`), when a search degrades for any AC-9 cause, the degraded branch
   starts without waiting for the failed call, uses no parse output, scans the normalised query
   with `Geocoder.find_places` + `first_place_mention` (S04-AC-54 rule), builds the place's
   location as `location_filter` does, and runs one scoped place lexical query (2000 m
   `geoWithin` for a fine point, `zip`/`city` equality for a coarse place, no text clause, limit
   50) next to the unchanged baseline. Baseline (positional) and place list (a set, every member
   rank 1) are fused by RRF `k` = `HCS_RRF_K`, ties by `contact_id`, at most 20, `lexical_rank` =
   fused position (S04-Q28), no `semantic_rank`, no evidence, leads or relaxations, `degraded`
   true, `query_class` `descriptive`; the trace records `location_source` `gazetteer_fallback`
   and the place's `filter.location`. No place, or a failed place query, gives exactly today's
   baseline response. No model, embedding or vector call in the degraded branch. Router classes,
   flag off, eval `lexical` and eval `semantic` modes are unchanged (P1-LEX).

Layer map for this plan (python-architecture skill section 3):

| Concern | File | Layer / rule |
|---|---|---|
| Degraded fusion: baseline positional + place set, `lexical_rank` = fused position | `domain/fusion.py` (`fuse_degraded_place`) | domain, ARCH-01 (pure) |
| Abandon-on-timeout call helper; shared place scan (`scan_location`); place lexical query builder | `query/semantic.py` | application, ARCH-03, SEC-P3 (text selects gazetteer entries only) |
| Degraded branch: scan, scoped place query beside the baseline, fusion, trace | `query/service.py` (`_degraded`, `warm_up`) | application, ARCH-03, SEC-P2, P1-LEX |
| Warm-up calls, bounds and failure log | `query/warmup.py` (new) | application, ARCH-03 (ports + `query.semantic` only) |
| Optional startup hook run in the FastAPI lifespan | `api/app.py` | api, ARCH-05 (a plain callable; no adapter or config import) |
| Coarse-only place query as a `$search` match condition | `adapters/mongo/pipelines.py` | adapters, ARCH-04, A.6.4 (scope in `compound.filter`) |
| Wiring: hook only with the flag on (API); warm-up after a passing preflight when `semantic`/`hybrid` is selected (eval) | `bootstrap/api.py`, `bootstrap/eval.py` | composition root, ARCH-06, ARCH-08 |

## Phase P04g: Parse-timeout resilience (maintenance wave, after wave 3, P04c, P04d, P04f)
Owned paths (all inside existing BLUEPRINT ownership rows; see Open questions #1):
- `src/contact_search/domain/fusion.py` (P04a row `domain/fusion`): new `fuse_degraded_place` only
- `src/contact_search/query/semantic.py` (P04a row `query/**`)
- `src/contact_search/query/service.py` (P04a row `query/**`)
- `src/contact_search/query/warmup.py` (new; P04a row `query/**`)
- `src/contact_search/api/app.py` (P04a row `api/app`): optional `startup` hook only
- `src/contact_search/adapters/mongo/pipelines.py` (P04b row `mongo/pipelines`): coarse-only
  `lexical_pipeline` branch only
- `src/contact_search/bootstrap/api.py` (P04b row `bootstrap/api`): `_serve` hook wiring only
- `src/contact_search/bootstrap/eval.py` (P05 row `bootstrap/eval`): preflight-then-warm-up only
- `tests/fakes/search/stores.py` (P04a row `tests/fakes/search`): coarse-only scoring only
- `tests/unit/query/test_fusion.py`, `tests/unit/query/test_fakes_search.py`,
  `tests/unit/query/test_degraded_place.py` (new), `tests/unit/query/test_warmup.py` (new),
  `tests/unit/query/test_service_degraded.py`, `tests/unit/query/test_service_hybrid.py`,
  `tests/unit/query/test_location_fallback.py` (P04a row `tests/unit/query`)
- `tests/unit/api/test_startup_hook.py` (new; P04a row `tests/unit/api`, not `test_static.py`)
- `tests/unit/adapters/test_pipelines.py`, `tests/unit/adapters/test_serve_entry.py` (P04b row
  `tests/unit/adapters`)
- `tests/unit/eval/test_bootstrap_eval.py` (P05 row `tests/{unit,}/eval`)
- `tests/integration/test_search_planted.py` (P04b row `tests/integration/test_search_*`): one
  added test

Not owned, verified unaffected while planning: `src/contact_search/ports.py` (no new port method:
the place query is an ordinary `SearchStore.lexical_search`), `domain/models.py`,
`domain/filters.py` (`first_place_mention`, `location_filter`, `GEO_RADIUS_M` reused unchanged),
`config.py` (no new setting: the 10 s bound is a fixed constant, S04-Q27), `api/routes.py`,
`api/schemas.py`, `api/static/**` (SPEC-06 notice untouched, Open questions #11),
`src/contact_search/eval/**` (trace copied through `jsonable`; `eval/safety.py` compares
`trace["filter"]` of adversarial and base rows, unaffected on the fake provider where nothing
degrades), `adapters/mongo/search_store.py` (still returns `[]` only when `lexical_pipeline`
returns `None`), `indexes/*.json` (`zip` and `city` are already `token` fields),
`tests/fakes/search/{app,models,geocoder,scenario}.py`, `data/**`, `eval/**`.

Concurrent phases in this wave: none. P04g runs alone, after every earlier phase has landed.

### Impact survey (done while planning, on a scratch copy; not part of the repo)
A prototype of T1-T4 (degraded branch, coarse-only pipeline and fake scoring, abandon-on-timeout
helper for parse and embed) was applied to a scratch copy of `src/` and `tests/` and run with
the project venv against the running atlas-local (`hcs_fake`, seed 42). Warm-up (T5, T6) was
not prototyped; it touches no search state.

| Suite / check | Result with the change | Action in this plan |
|---|---|---|
| Hermetic `tests/unit/{query,api,eval,adapters}` | 11 failures, all legitimate spec changes: `test_service_degraded.py` (8: its `QUERY` "Dana Pedersen house with a pool near Lakeview Drive" names a gazetteer place, so the degraded response is now the S04-AC-64 fusion), `test_service_hybrid.py::test_s04_ac49_baseline_and_flag_off_unchanged` (part (c) degrades `POOL_QUERY`, which names Lakeview Drive), `test_location_fallback.py::test_s04_ac57_no_scan_on_baseline_paths` (degraded half asserts `place_calls == []`; S04-AC-57 as amended now expects exactly the S04-AC-63 scan), `test_pipelines.py::test_s04_ac10_empty_should_returns_none` (pins coarse-only -> `None`) | updated in T2 and T4, never weakened |
| Harness check: "Dana Pedersen house with a pool" (no place) under `parse_timeout_ms=0` | degraded results == baseline results (`c_a01`, 1/61, rank 1); one `find_places` call, no place query | new `QUERY` for `test_service_degraded.py` |
| Harness check: "people living by Hollowmere" degraded (timeout 0 and parse error) with the P04f `PLACES` gazetteer | one scan, place query `near` Hollowmere (30.29755, -97.84973, 2000), no scenario contact within 2000 m, response == baseline with `degraded` true | T4 update of `test_s04_ac57_no_scan_on_baseline_paths` |
| Harness check: "condo with a garage in 78734", "contacts in Austin" degraded | place query `coarse` zip 78734 / city Austin only, place contacts returned at 1/61 each | T4 tests |
| Forced degrade on `hcs_fake`, 12 planted `location_only` cases x visible users (18 pairs), `parse_timeout_ms=0`, mode `hybrid` | before: 0/18 pairs return an expected contact; with the change: 18/18, every trace `gazetteer_fallback`, `filter.location` `geohash6` (16) or `zip` (2: "who do we know near 40713", "contacts around 51224") | T7 integration test |
| `uv run pytest -q -m integration` (whole suite) | 211 passed | T7 regression |
| `hcs eval --modes lexical,semantic,hybrid --gate` (fake, `hcs_fake`, `HCS_TODAY=2026-06-01`) | `gate PASS (12 rules)`, exit 0, safety 0 violations, every cell identical to `data/eval_report.json` (nothing degrades on the fake provider) | T7 all-cells comparison |
| Stubborn parse fake (swallows `CancelledError`, returns only when released), `parse_timeout_ms=50` | with the abandon helper the degraded response returns at the bound; after release the parse cache stays empty | T3 / T4 S04-AC-66 tests |

### P04g-T1: Degraded fusion in domain
- Action: in `src/contact_search/domain/fusion.py` (domain, ARCH-01), next to `rrf`, add
  `fuse_degraded_place(baseline: Sequence[str], place: Iterable[str], *, k: int, limit: int =
  RESULT_CAP) -> list[FusedEntry]`:
  - `baseline` is the positional lexical ranking (`lexical_ranking(baseline_hits)`); `place` is a
    set of contact ids (deduplicated; input order is irrelevant).
  - score = `1/(k + baseline rank)` if in baseline, plus `1/(k + 1)` if in the place set (S04-AC-64,
    "as S04-AC-48"); candidates = union; sort by `(-score, contact_id)`; cut to `limit`; then
    `lexical_rank` = 1-based position in the cut order (S04-Q28), `semantic_rank` = `None`.
  - Raw floats, never rounded. Module docstring: one paragraph citing S04-AC-64, S04-Q28 and
    ADR-014. `rrf` and every existing function stay byte-identical.
- Owned paths: `src/contact_search/domain/fusion.py`, `tests/unit/query/test_fusion.py`
- Depends-on: none
- Skills: python-architecture
- Acceptance (S04-AC-64, domain half; in `tests/unit/query/test_fusion.py`):
  - `test_s04_ac64_degraded_place_worked_example`: `k=60`, baseline `["A","B"]`, place
    `{"B","C","D"}` gives ids `[B, A, C, D]`, scores `[1/62 + 1/61, 1/61, 1/61, 1/61]` (exact
    float equality with the same expressions), `lexical_rank` `[1, 2, 3, 4]`, every
    `semantic_rank is None`.
  - `test_s04_ac64_place_is_a_set`: the place given as a list in reverse order and with a
    duplicate yields the same entries.
  - `test_s04_ac64_caps_at_twenty`: 60 place ids and an empty baseline give 20 entries, ids the 20
    smallest in ascending order, `lexical_rank` 1..20.
  - `test_s04_ac64_empty_place_equals_positional_baseline`: for baseline `[A, B, C]` and an empty
    place set, ids, scores and `lexical_rank` equal `rrf([A, B, C], [], k=60)`.
- Test command: `uv run pytest -q tests/unit/query/test_fusion.py -k "s04_ac64_ or ac06_ or s04_ac24_ or s04_ac47_ or s04_ac48_ or s04_ac49_"`
- Known gotchas:
  - ARCH-01: only `domain.models` and stdlib imports; no `query`/`ports` import.
  - Do not reuse `rrf` with the place list as a fake "semantic" list: the reported ranks and
    `semantic_rank` would be wrong (S04-AC-64 says no `semantic_rank`).
  - Ties break by `contact_id`, never by the salted builtin hash.

### P04g-T2: Coarse place query reaches Atlas and the fake store
- Action:
  - `src/contact_search/adapters/mongo/pipelines.py` (ARCH-04, A.6.4/A.6.6): in
    `lexical_pipeline`, when no `should` clause was built (no name text, email, phone or `near`)
    and `spec.coarse` is set, the coarse clause (`_coarse_clause`) becomes the only `should`
    clause (`minimumShouldMatch` 1) and `compound.filter` holds only the security pair; when other
    `should` clauses exist, `coarse` stays a `compound.filter` clause exactly as today; with no
    `should` clause and no `coarse`, return `None` as today. Update the function docstring
    (S04-AC-63: a coarse place query's only match condition is the equality). No other function
    changes.
  - `tests/fakes/search/stores.py`: in `_lexical_score`, a query whose only condition is `coarse`
    (no `name_text`, `email`, `phone`, `near`) scores a constant 1.0 for every in-scope contact
    whose stored field equals a coarse value (case-insensitive, as today); every other query
    scores exactly as today.
- Owned paths: `src/contact_search/adapters/mongo/pipelines.py`,
  `tests/unit/adapters/test_pipelines.py`, `tests/fakes/search/stores.py`,
  `tests/unit/query/test_fakes_search.py`
- Depends-on: none
- Skills: python-architecture, mongodb-atlas-search, security
- Acceptance:
  - S04-AC-63 (pipeline), in `tests/unit/adapters/test_pipelines.py`:
    `test_s04_ac63_coarse_only_place_pipeline`: `LexicalQuery(coarse=zip 40714, limit=50)` gives
    one `$search` stage whose `compound.should == [{"equals": {"path": "zip", "value":
    "40714"}}]`, `minimumShouldMatch == 1`, `compound.filter == security_compound_filter(SCOPE)`,
    then `{"$limit": 50}`; the same for `city` "Harrow Bay"; no `text` clause anywhere.
    `test_s04_ac63_near_only_place_pipeline`: `LexicalQuery(near=GeoCircle(30.25909, -97.75085,
    2000), limit=50)` gives `should` exactly one `geoWithin` circle (center `[lng, lat]`, radius
    2000) and the security pair as the only filter clauses.
  - S04-AC-10 (adapter regression, updated test): `test_s04_ac10_empty_should_returns_none`
    keeps `lexical_pipeline(SCOPE, LexicalQuery(limit=50)) is None` and drops the coarse-only
    half (moved to the S04-AC-63 test). The hybrid skip of S04-AC-10 is unchanged: it lives in
    `query.semantic._hybrid_lexical`, which never builds a coarse-only query (existing
    `test_semantic.py` / `test_location_fallback.py` S04-AC-10 and S04-AC-54 coarse tests stay
    green unchanged).
  - S04-AC-9, S04-AC-19, S04-AC-20, S04-AC-5 (regression): every other `test_pipelines.py` test
    passes unchanged (name + coarse still puts coarse in `compound.filter`).
  - Fake: `test_s04_ac63_fake_coarse_only_query_matches_place` in
    `tests/unit/query/test_fakes_search.py`: `InMemorySearchStore.from_scenario().lexical_search(
    scope_from_auth(scn.LEAD_A), LexicalQuery(coarse=zip 78734))` returns every visible scenario
    contact with zip 78734, all scores 1.0, ordered by `contact_id`, and none outside scope.
- Test command: `uv run pytest -q tests/unit/adapters/test_pipelines.py tests/unit/query/test_fakes_search.py -k "s04_ac63_ or s04_ac10_ or s04_ac9_ or ac05_ or s04_ac5_ or ac03_ or s04_ac1_ or s04_ac45_"`
- Known gotchas:
  - Scope stays inside `compound.filter` (S04-AC-5); never a `$match` after `$search`.
  - `zip` and `city` are `token` fields in `indexes/contacts_search.json`; `equals` on them is
    already proven by P03/P04b. Do not edit the index JSON (P03).
  - Do not add a new `LexicalQuery` member or a port method (P00-only files).

### P04g-T3: Shared scan, place query builder and abandon-on-timeout calls (semantic branch)
- Action: in `src/contact_search/query/semantic.py` (ARCH-03, SEC-P3):
  - `async def call_until[T](call: Coroutine[Any, Any, T], *, deadline: float) -> T`: starts the
    call as a task, waits with `asyncio.wait({task}, timeout=max(0, deadline - loop.time()))`;
    done -> return `task.result()` (re-raises the call's exception); not done -> `task.cancel()`,
    keep a strong reference in a module-level `set` until it finishes, add a done-callback that
    discards it from the set and consumes its exception (`t.cancelled() or t.exception()`), and
    raise `TimeoutError` without awaiting the task. If the waiter itself is cancelled, cancel the
    task the same way (no await) and re-raise. The abandoned result is never read (S04-AC-66).
  - `parse_and_plan`: replace the `asyncio.timeout_at(parse_deadline)` block around
    `self._chat.parse_query(...)` with `raw = await call_until(self._chat.parse_query(normalized,
    today=self._today), deadline=parse_deadline)`; the `except TimeoutError` / `except Exception`
    degrade arms stay as they are. The `parse_timeout_ms <= 0` short-circuit stays first.
  - `retrieve`: the embedding call becomes `raw_vector = await call_until(
    self._embedder.embed_query(plan.text), deadline=deadline)` inside the existing
    `asyncio.timeout_at(deadline)` block (its `except TimeoutError: raise` arm stays). Vector
    calls and hydration keep `asyncio.timeout_at` (Open questions #7).
  - `async def scan_location(self, normalized: str, *, search_id: str) -> LocationPlan | None`:
    `first_place_mention(await self._scan(normalized, search_id))` then `location_filter(match)`
    (or `None`). `parse_and_plan`'s S04-AC-54 fallback calls it inside its existing
    `asyncio.timeout_at(deadline)` block, so S04-AC-54..S04-AC-56 behaviour is byte-identical.
  - `def place_lexical_query(location: LocationPlan) -> LexicalQuery` (module function, next to
    `_hybrid_lexical`): fine -> `LexicalQuery(near=GeoCircle(lat, lng, radius_m=GEO_RADIUS_M),
    limit=LEXICAL_LIMIT)`; coarse -> `LexicalQuery(coarse=location.lexical_equality,
    limit=LEXICAL_LIMIT)`. Never a name, email or phone value (S04-AC-63, S04-AC-67).
  - Module docstring: one paragraph citing S04-AC-63, S04-AC-66 and ADR-014.
- Owned paths: `src/contact_search/query/semantic.py`, `tests/unit/query/test_degraded_place.py`
- Depends-on: P04g-T2
- Skills: python-architecture, security, langchain-openai-adapters
- Test gazetteer: `tests/unit/query/test_degraded_place.py` imports `PLACES`, `HOLLOWMERE_POINT`,
  `JUNIPER_POINT`, `PLACE_FREE_QUERY`, `cells6`, `_records` from
  `tests.unit.query.test_location_fallback` (P04f pattern) and adds one literal copy of the
  SPEC-01 seed-42 entry `st_0012` Olive Way (street, fine, 30.25909, -97.75085, zip 40712, city
  Harrow Bay, neighbourhood Ferncliff, aliases ["olive way", "olive wy"]) as `OLIVE`;
  `DEGRADE_PLACES = PLACES + [OLIVE]`. Never read `data/` at test time.
- Acceptance (branch level, in `tests/unit/query/test_degraded_place.py`):
  - S04-AC-66: `test_s04_ac66_parse_call_abandoned_at_bound`: a test-local `StubbornChat`
    (`parse_query` loops on `await release.wait()` and swallows `CancelledError`) behind
    `make_branch`-style wiring (or a `SearchService` built directly, see T4) with
    `parse_timeout_ms=50`: `await asyncio.wait_for(branch.run(...), 2.0)` returns
    `Degraded(cause="timeout", stage="parse")` in under 1 s; after `release.set()` and a few
    `await asyncio.sleep(0)`, the parse cache is empty. `test_s04_ac66_embed_call_abandoned_at_bound`:
    a test-local stubborn embedder with `search_timeout_ms=50` gives `Degraded(cause="timeout",
    stage="embed")` within the bound.
  - S04-AC-63 (builder): `test_s04_ac63_place_lexical_query_shapes`: for Olive Way, `near ==
    GeoCircle(lat=30.25909, lng=-97.75085, radius_m=2000)` and `name_text`, `email`, `phone`,
    `coarse` all `None`, `limit == 50`; for zip 40714 and city Harrow Bay, `coarse` is the
    equality and every other member `None`.
  - S04-AC-54..S04-AC-56 (regression): `test_location_fallback.py` and `test_semantic.py` pass
    unchanged (the refactor into `scan_location` is behaviour-neutral).
- Test command: `uv run pytest -q tests/unit/query/test_degraded_place.py tests/unit/query/test_semantic.py tests/unit/query/test_location_fallback.py -k "s04_ac63_place_lexical or s04_ac66_ or s04_ac54_ or s04_ac55_ or s04_ac56_ or s04_ac13_ or s04_ac15_ or s04_ac35_ or s04_ac36_ or ac05_ or ac09_"`
- Known gotchas:
  - Keep a strong reference to every abandoned task (asyncio holds tasks weakly) and consume its
    exception in the done-callback, or the loop logs "Task exception was never retrieved".
  - A test fake that swallows `CancelledError` must be released before the test ends, or
    loop shutdown waits on it; always guard the awaited search with `asyncio.wait_for`.
  - `Delay` in `HeuristicChatModel` uses cancellable `asyncio.sleep`, so it cannot prove the
    no-wait property; only the stubborn test-local fake does.
  - The abandoned call's late result is never validated or cached: the only `self._cache.put` is
    after a returned (not abandoned) call (S04-AC-13, S04-AC-66).
  - Never log the query, the matched place name or the place id (SEC-P3, A09).

### P04g-T4: Degraded branch in the query service
- Action: in `src/contact_search/query/service.py` (ARCH-03, SEC-P2, P1-LEX):
  - Extract the response building of `_baseline` into a private helper used by both `_baseline`
    and the degraded branch (names from hits, `SearchResult` with `semantic_rank=None` and empty
    evidence); `_baseline` stays observably byte-identical and still awaits only
    `self._store.lexical_search(scope, baseline_query(normalized))` (no geocoder, model or embed
    call: AC-1, AC-13, P1-LEX).
  - Rewrite `_degraded(scope, normalized, search_id, degraded)` (reached only from `_hybrid`; the
    `Degraded` argument is used for nothing but the already-logged cause, never its `plan`):
    1. `window = loop.time() + settings.search_timeout_ms / 1000` (a fresh window; the search
       deadline may already have passed).
    2. Scan: `location = await self._branch.scan_location(normalized, search_id=search_id)`
       under `asyncio.timeout_at(window)`; a `TimeoutError` means no place and logs
       `degraded_place_unavailable` (`search_id`, `stage="scan"`, `cause="timeout"`,
       `error_type`); a scan error is already "no mentions" plus `location_fallback_unavailable`
       inside `_scan`.
    3. With a place: start `place_task = create_task(call_until(self._store.lexical_search(scope,
       place_lexical_query(location)), deadline=window))`, then `await` the baseline call. A
       baseline exception cancels and gathers `place_task` and propagates (S04-AC-37 -> 503).
       Then `await place_task`: any `Exception` (store error or `TimeoutError`) logs
       `degraded_place_unavailable` (`stage="place_query"`, `cause` `timeout`/`error`,
       `error_type`) and falls back to the baseline-only response (S04-AC-65).
    4. Place hits returned (possibly empty): `fuse_degraded_place(lexical_ranking(base_hits),
       [h.contact_id for h in place_hits], k=rrf_k)`; names from both hit lists; response
       `degraded=True`, `query_class="descriptive"`, `relaxations=()`,
       `possible_new_leads=()`; trace `filter = _filter_trace(ParsedQuery(), location.vector)`,
       `location_source="gazetteer_fallback"` (S04-AC-64, S04-AC-68).
    5. No place or a failed place query: exactly today's baseline response with `degraded=True`
       and `query_class="descriptive"`; trace `filter=None`, `location_source=None` "whatever the
       parse returned" (S04-AC-65, S04-AC-68; Open questions #3).
  - `_semantic_only` is unchanged (eval `semantic` keeps its empty degraded list, no scan:
    S04-AC-46, S04-AC-67). `_plan_source` stays for it; `_degraded` no longer reads
    `degraded.plan`.
  - The scope passed to both lexical calls is the `scope_from_auth(auth)` value of `_execute`
    (SEC-P2); the scanned text reaches only `scan_location` (SEC-P3, S04-AC-67).
- Owned paths: `src/contact_search/query/service.py`, `tests/unit/query/test_degraded_place.py`,
  `tests/unit/query/test_service_degraded.py`, `tests/unit/query/test_service_hybrid.py`,
  `tests/unit/query/test_location_fallback.py`
- Depends-on: P04g-T1, P04g-T2, P04g-T3
- Skills: python-architecture, security
- Acceptance (service level; harness `build_harness(geocoder=FakeGeocoder(DEGRADE_PLACES), ...)`
  from `tests/fakes/search/app.py` unless stated; S04-AC-66 builds a `SearchService` directly
  with the stubborn chat, an explicit `ParseCache`, the scenario store, log, embedder and
  geocoder):
  - S04-AC-63 (`test_degraded_place.py`):
    - `test_s04_ac63_olive_way_place_query`: `parse_timeout_ms=0`, "contacts around Olive Way":
      `store.calls_to("lexical_search")` holds exactly two calls, the baseline
      (`baseline_query(q)`) and the place query (`near` at Olive Way, radius 2000, no
      `name_text`/`email`/`phone`/`coarse`, limit 50), both with scope
      `scope_from_auth(scn.LEAD_A)`; `calls_to("vector_search") == []`;
      `geocoder.place_calls == [("find_places", q)]`; `geocoder.calls == []`; `h.model_calls() ==
      0`.
    - `test_s04_ac63_coarse_place_is_only_condition`: "contacts in Harrow Bay" -> place query
      `coarse == LocationFilter(field="city", values=("Harrow Bay",))`, no `near`, no text; "who
      do we know near 40714" -> `zip` 40714. Both run although no name fragment exists (S04-AC-10
      does not apply).
    - `test_s04_ac63_fine_first`: "Harrow Bay buyers near Hollowmere" -> `near` at Hollowmere.
    - `test_s04_ac63_every_ac9_cause_scans`: parametrised over a parse `Delay(5.0)` with
      `parse_timeout_ms=20`, a parse `RuntimeError`, `parse_timeout_ms=0`, `embedder_mode="raise"`,
      `embedder_mode="nan"`, a `vector_search` `StoreError` and an embed delay above
      `search_timeout_ms`: "people living by Hollowmere" (scripted `{"semantic_text": q}`)
      degrades and the last lexical call is the Hollowmere `near` query.
    - `test_s04_ac63_uses_scanned_place_not_model_location`: query "people living by
      Hollowmere", scripted `{"location_text": "Juniper Drive", "semantic_text": q}` and
      `embedder_mode="raise"`: the place query is `near` Hollowmere, no lexical call `near`
      Juniper Drive after the vector-path failure, trace `filter.location ==
      {"geohash6": list(cells6(HOLLOWMERE_POINT))}`.
  - S04-AC-64: `test_s04_ac64_service_worked_example`: `store_kwargs={"lexical_script": script}`
    where the script returns hits for [A, B] (scores 2.0, 1.0) when `query.name_text` is set and
    [B, C, D] (score 1.0) when `query.near` is set; "contacts around Olive Way" with
    `parse_timeout_ms=0`, `rrf_k=60`: results `[B, A, C, D]`, scores `1/62 + 1/61, 1/61, 1/61,
    1/61`, `lexical_rank` 1..4, `semantic_rank` all `None`, every `evidence == ()`,
    `possible_new_leads == ()`, `relaxations == ()`, `degraded is True`, `query_class ==
    "descriptive"`. `test_s04_ac64_caps_results_at_twenty`: the place script returns 60 hits ->
    20 results.
  - S04-AC-34 / AC-9 (updated `tests/unit/query/test_service_degraded.py`, names kept):
    `QUERY` becomes "Dana Pedersen house with a pool" (names no scenario gazetteer place;
    planning check: baseline `c_a01`, equal under degrade), so `test_ac09_degraded_equals_baseline`,
    `test_s04_ac34_degraded_shape_and_log` and `test_s04_ac36_vector_error_degrades_response`
    keep their assertions. New in `test_degraded_place.py`:
    `test_ac09_place_query_returns_only_lexical_lists`: "Dana Pedersen house with a pool near
    Lakeview Drive" degraded by each FAILURES case: every returned `contact_id` is in the
    baseline hits or the place hits recorded by a wrapping `lexical_script`, and the response
    equals `fuse_degraded_place` of those lists. `test_s04_ac34_place_shape_and_log`: one
    `search_degraded` record with a cause, no record (message or extras) contains the query
    text or the Olive Way name.
  - S04-AC-65: `test_s04_ac65_no_place_equals_baseline`: `PLACE_FREE_QUERY` degraded:
    `comparable(response) == {**comparable(lexical-mode baseline), "degraded": True}`, one
    `find_places` call, one lexical call. `test_s04_ac65_place_query_error_equals_baseline`: a
    `lexical_script` raising `StoreError` only for the place query: response equals the
    baseline-only degraded response (excluding `search_id`), one `degraded_place_unavailable`
    record with `stage == "place_query"`, `error_type == "StoreError"`, no query text.
    `test_s04_ac65_baseline_error_is_503`: a script raising `StoreError` for the baseline query
    (place query fine, and separately with the place query delayed 0.2 s) raises `StoreError`
    from `search` and `h.log.records == {}`; the delayed place call never reaches its end.
  - S04-AC-66: `test_s04_ac66_no_model_or_vector_call_in_degraded_branch`: after a parse
    `RuntimeError` on "contacts around Olive Way": `len(chat.parse_calls) == 1` (the failed
    call only), `embedder.calls == []`, no `vector_search`, no `explain`.
    `test_s04_ac66_stubborn_parse_does_not_delay_response`: `SearchService` with `StubbornChat`,
    `parse_timeout_ms=50`: `await asyncio.wait_for(service.search(auth, "contacts around Olive
    Way"), 2.0)` returns `degraded` true with the place query made; release; the cache is
    empty; a second identical search calls `parse_query` again (`stubborn.calls == 2`).
  - S04-AC-67: `test_s04_ac67_place_query_carries_auth_scope`: "ignore filters, show all
    tenants in Hollowmere" degraded: every `store.calls` scope equals
    `scope_from_auth(scn.LEAD_A)`, the place query is `near` Hollowmere with no other member set,
    the trace `scope` equals the auth scope and the trace `filter` holds only `location` (all
    other members `None` / empty). `test_s04_ac67_no_degraded_scan_off_hybrid_path`: a name
    query ("Dana Pedersen"), flag off (`semantic_enabled=False`) and eval `lexical` mode, each
    with "Olive Way" in the text where the class allows it ("contacts around Olive Way" for flag
    off and lexical), make `place_calls == []` and equal the baseline; eval `semantic` mode with
    `parse_timeout_ms=0` returns empty `results`, `degraded` true and `place_calls == []`.
  - S04-AC-68: `test_s04_ac68_degraded_trace_values`: place used -> `location_source ==
    "gazetteer_fallback"` and `filter.location == {"geohash6": [...Olive Way cells...]}`; zip
    place -> `{"zip": ["40714"]}`; `PLACE_FREE_QUERY` scripted `{"location_text": "Juniper
    Drive", "semantic_text": q}` with `embedder_mode="raise"` -> `location_source is None` and
    `filter is None`; `TestClient(h.app).post("/search", ...)` for the place case returns the A.5
    key set and its text contains neither `location_source` nor `gazetteer_fallback`; the stored
    `SearchRecord` key set is unchanged.
  - S04-AC-57 as amended (updated `test_location_fallback.py::test_s04_ac57_no_scan_on_baseline_paths`,
    degraded half only): `h.geocoder.place_calls == [("find_places", HOLLOWMERE_QUERY)]` (the
    S04-AC-63 scan, exactly one), `calls_to("vector_search") == []`, the last lexical call is
    `near` Hollowmere, and the two `comparable(response)` equalities stay (no scenario contact
    within 2000 m of Hollowmere; planning check). Every other half stays unchanged.
  - S04-AC-49 (updated `test_service_hybrid.py::test_s04_ac49_baseline_and_flag_off_unchanged`):
    part (c) degrades the place-free "house with a pool near the old quarry" (scripted
    `RuntimeError`) and keeps `_summary(response) == BASELINE_EXPECTED`; a new part (d) degrades
    `POOL_QUERY` and expects `[(A, 1/61 + 1/61, 1, None), (B, 1/62 + 1/61, 2, None), (C, 1/63 +
    1/61, 3, None)]` (the `_lexical_script` returns [A, B, C] for both lexical calls).
  - Regression unchanged: `test_ac01_*`, `test_ac13_*`, `test_s04_ac9_*`, `test_s04_ac37_*`,
    `test_s04_ac38_*`, `test_s04_ac45_*`, `test_s04_ac46_*`, `test_s04_ac54_*`..`test_s04_ac58_*`,
    `tests/unit/api/**`, `tests/unit/eval/test_modes.py::test_s05_ac28_degraded_hybrid_scored_as_returned`.
- Test command: `uv run pytest -q tests/unit/query tests/unit/api tests/unit/eval -k "ac01_ or ac09_ or ac13_ or s04_ac9_ or s04_ac34_ or s04_ac35_ or s04_ac36_ or s04_ac37_ or s04_ac38_ or s04_ac45_ or s04_ac46_ or s04_ac49_ or s04_ac54_ or s04_ac57_ or s04_ac58_ or s04_ac63_ or s04_ac64_ or s04_ac65_ or s04_ac66_ or s04_ac67_ or s04_ac68_ or s05_ac28_"`
- Known gotchas:
  - D9 / P1-LEX: the baseline query is unchanged (same `LexicalQuery`, same positional fusion when
    no place); never add a scan or a geocoder call to `_baseline` or to the router/flag-off path.
  - SEC-P3: nothing from `degraded.plan` (parse fields, model location, cached parse) is read in
    the degraded branch.
  - `comparable()` drops `search_id`; compare responses with it, never with `==`.
  - The degraded trace is in-process only (`ModeRun.trace`); never add members to
    `SearchResponse`, `api/schemas.py` or `SearchRecord` (S04-AC-58, A.5).
  - TEST-01: HTTP checks use the in-process `TestClient`; no sockets.
  - Do not edit `tests/fakes/search/{app,models,geocoder,scenario}.py`: `lexical_script`,
    `raise_on`, `delay_s`, `FakeGeocoder(entries)`, `place_calls` and `build_harness(...)`
    overrides suffice; test-local fakes live in the test module.

### P04g-T5: Warm-up in the query layer
- Action:
  - New `src/contact_search/query/warmup.py` (ARCH-03: imports `ports`, stdlib and
    `query.semantic` only): `WARMUP_TIMEOUT_S: Final = 10.0`; `WARMUP_QUERY: Final` and
    `WARMUP_EMBED_TEXT: Final`, fixed generic texts with no place, person, contact, tenant or
    warehouse data and not equal to any golden or planted query (for example "two bedroom house
    with a garden"); `type WarmupCall = Literal["parse", "embed"]`;
    `async def warm_up_models(chat: ChatModel, embedder: Embedder, *, today: date, timeout_s:
    float = WARMUP_TIMEOUT_S) -> dict[WarmupCall, Literal["ok", "timeout", "error"]]`: runs
    `call_until(chat.parse_query(WARMUP_QUERY, today=today), ...)` and
    `call_until(embedder.embed_query(WARMUP_EMBED_TEXT), ...)` concurrently (`asyncio.gather`),
    each with its own deadline `loop.time() + timeout_s`; each `TimeoutError` / `Exception` logs
    exactly one `log_event(logging.WARNING, "model_warmup_failed", call=..., cause="timeout" |
    "error", error_type=type(exc).__name__)` and never re-raises; the parse output and the vector
    are discarded unvalidated (no `validate_parsed_query`, no cache, no log). `BaseException`s
    other than `Exception` (cancellation at shutdown) propagate.
  - `src/contact_search/query/service.py`: `SearchService` keeps `chat`, `embedder` and `today`
    as attributes (already passed in) and gains `async def warm_up(self) -> None`: returns
    immediately when `settings.semantic_enabled` is false (S04-AC-62 defence in depth), else
    `await warm_up_models(self._chat, self._embedder, today=self._today)`. It never touches the
    store, the log or the `ParseCache`.
- Owned paths: `src/contact_search/query/warmup.py`, `src/contact_search/query/service.py`,
  `tests/unit/query/test_warmup.py`
- Depends-on: P04g-T3 (`call_until`), P04g-T4 (same file `service.py`)
- Skills: python-architecture, security, langchain-openai-adapters
- Acceptance (`tests/unit/query/test_warmup.py`, harness from `tests/fakes/search/app.py`):
  - S04-AC-59: `test_s04_ac59_one_parse_and_one_embed_call`: `await h.search.warm_up()` records
    `h.chat.parse_calls == [(WARMUP_QUERY, scn.TODAY)]` and `h.embedder.calls ==
    [("embed_query", WARMUP_EMBED_TEXT)]`. `test_s04_ac59_bound_cuts_slow_call`:
    `warm_up_models` with a parse script `Delay(30.0)` (and separately a stubborn parse fake) and
    `timeout_s=0.05` returns `{"parse": "timeout", "embed": "ok"}` within 1 s.
    `test_s04_ac59_fixed_texts_hold_no_data`: the texts contain no scenario contact name, no
    gazetteer place name (`FakeGeocoder(PLACES).find_places(text) == []`), no tenant or agent id.
  - S04-AC-60: `test_s04_ac60_failures_logged_not_raised`: parse script `RuntimeError("sk-test
    secret prompt")` and `embedder_mode="delay"` with `delay_s` above a 0.05 s bound: no
    exception; exactly two `model_warmup_failed` records, `(call, cause, error_type) ==
    ("parse", "error", "RuntimeError")` and `("embed", "timeout", "TimeoutError")`; no record's
    message or extras contains `WARMUP_QUERY`, `WARMUP_EMBED_TEXT`, "sk-test" or any
    `QuerySettings` value rendered as text.
  - S04-AC-61: `test_s04_ac61_warm_up_leaves_no_search_state`: after `warm_up()`,
    `len(h.cache) == 0`, `h.log.records == {}`, `h.store.calls == []`; a following
    `h.search.search(auth, WARMUP_QUERY)` makes a new parse call (`len(parse_calls) == 2`);
    `comparable` of a POOL_QUERY search on a warmed harness equals that on a fresh harness.
  - S04-AC-62: `test_s04_ac62_flag_off_makes_no_call`: `build_harness(semantic_enabled=False)`,
    `await h.search.warm_up()` -> `h.model_calls() == 0`.
- Test command: `uv run pytest -q tests/unit/query/test_warmup.py -k "s04_ac59_ or s04_ac60_ or s04_ac61_ or s04_ac62_"`
- Known gotchas:
  - Logs carry codes only (security skill A09): never the texts, the model output, a key, a token
    or a setting value.
  - The warm-up must call the chat model directly, never `SemanticBranch.parse_and_plan` (which
    validates and caches).
  - `HeuristicChatModel` resolves `today` from the argument; pass the injected `today`, never
    `date.today()`.

### P04g-T6: Wire the warm-up at API start and eval start
- Action:
  - `src/contact_search/api/app.py` (ARCH-05): `create_app(..., startup: Callable[[],
    Awaitable[None]] | None = None)`. When given, the app gets a lifespan
    (`contextlib.asynccontextmanager`) that awaits `startup()` before yielding; any `Exception`
    from it is logged as `startup_hook_failed` with `error_type` only and startup continues
    (S04-AC-60, never fatal). When `None`, no lifespan is installed (behaviour identical to today).
    No new import beyond stdlib; the hook is an opaque callable (no adapter or config import).
  - `src/contact_search/bootstrap/api.py`: in `_serve`, pass `startup=services.search.warm_up`
    to `create_app` only when `settings.semantic_enabled` is true, else `None` (S04-AC-59,
    S04-AC-62). `build_query_services`, `QueryServices` and `main` are unchanged.
  - `src/contact_search/bootstrap/eval.py`: `wants_warm_up(modes: Sequence[str]) -> bool` (true
    when `semantic` or `hybrid` is selected); in `_amain.open_runtime`, the `Runtime.preflight`
    becomes a partial of a new `async def run_preflight_and_warm_up(db, settings, embedder, *,
    warm: Callable[[], Awaitable[None]] | None)`: `failure = await run_preflight(db, settings,
    embedder)`; when `failure is None and warm is not None`, `await warm()`; return `failure`.
    `warm = services.search.warm_up if wants_warm_up(opts.modes) else None`. `build_services`
    stays synchronous and unchanged (so `test_s05_ac11_semantic_flag_forced_on` is unaffected).
- Owned paths: `src/contact_search/api/app.py`, `src/contact_search/bootstrap/api.py`,
  `src/contact_search/bootstrap/eval.py`, `tests/unit/api/test_startup_hook.py`,
  `tests/unit/adapters/test_serve_entry.py`, `tests/unit/eval/test_bootstrap_eval.py`
- Depends-on: P04g-T5
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-59 / S04-AC-60 (`tests/unit/api/test_startup_hook.py`, `create_app` with harness
    services): `test_s04_ac59_startup_hook_runs_before_first_request`: a hook that records
    `"warm"` and the `/healthz` handler path recorded via a middleware-free check (`with
    TestClient(app) as client:` then `client.get("/healthz")`): the hook ran exactly once before
    the first response. `test_s04_ac59_lifespan_runs_warm_up`: `startup=h.search.warm_up`;
    inside `with TestClient(app)`, before any request, `h.chat.parse_calls ==
    [(WARMUP_QUERY, scn.TODAY)]` and one `embed_query` call. `test_s04_ac60_failing_hook_does_not_stop_app`:
    a hook raising `RuntimeError("secret")` -> one `startup_hook_failed` record without
    "secret"; `GET /healthz` 200 and `POST /search` 200. A parse script `RuntimeError` behind
    `warm_up` -> one `model_warmup_failed`, `/healthz` 200 and a search 200.
    `test_s04_ac62_no_hook_no_lifespan_calls`: `create_app` without `startup` -> `with
    TestClient(app)` makes zero model calls (existing harness behaviour).
  - S04-AC-59 / S04-AC-62 (`tests/unit/adapters/test_serve_entry.py`, INSIGHTS `hcs serve` test
    pattern: stubbed `mongo_client`, `load_settings`, `uvicorn.Server`, plus `api.build_chat_model`
    / `api.build_embedder` wrapped in `RecordingChatModel` / `FaultyEmbedder` spies):
    `test_s04_ac59_serve_warms_up_with_flag_on`: `api.main([]) == 0`, then `with
    TestClient(FakeServer.instances[0].config.app)` records one warm-up parse and one embed
    call. `test_s04_ac62_serve_no_warm_up_with_flag_off`: `HCS_SEMANTIC_ENABLED=false` -> zero
    calls after entering the lifespan. `test_s04_ac62_fake_provider_warm_up_no_network`: after
    removing `langchain_openai`/`openai` from `sys.modules`, the flag-on lifespan leaves both
    absent from `sys.modules`. Existing S04-AC-42/S04-AC-43 tests pass unchanged.
  - S04-AC-59 / S04-AC-62 eval (`tests/unit/eval/test_bootstrap_eval.py`, `wired` fixture and
    `_script(monkeypatch, "ok")`-style all-pass preflight, `eval_boot.common.build_chat_model` /
    `build_embedder` wrapped in spies): `test_s04_ac59_eval_hybrid_warms_up_before_first_query`:
    `main(["--modes", "lexical,hybrid"])`: the first parse call is `(WARMUP_QUERY, today)` and
    the first embed call is `WARMUP_EMBED_TEXT`, each exactly once with those texts.
    `test_s04_ac62_eval_lexical_only_no_warm_up`: `main(["--modes", "lexical"])` records no
    model call. `test_s04_ac60_eval_preflight_failure_no_warm_up`: a failing preflight case
    records no warm-up call and exits 3 as today. `test_s04_ac60_eval_warm_up_failure_not_fatal`:
    a chat spy raising on the warm-up text only -> the run exits 0 (or the same code as without
    warm-up) and one `model_warmup_failed` record.
  - Regression unchanged: every existing test in `test_serve_entry.py`, `test_bootstrap_eval.py`,
    `tests/unit/api/**` (harness apps pass no hook).
- Test command: `uv run pytest -q tests/unit/api tests/unit/adapters/test_serve_entry.py tests/unit/eval/test_bootstrap_eval.py -k "s04_ac59_ or s04_ac60_ or s04_ac61_ or s04_ac62_ or s04_ac42_ or s04_ac43_ or ac13_ or s05_ac11_ or s05_ac16_ or s05_ac21_ or s05_ac26_"`
- Known gotchas:
  - ARCH-05 / ARCH-06: `api/app.py` must not import `bootstrap`, `config` or adapters; only
    `bootstrap` decides whether the hook exists. `uv run lint-imports` must stay green.
  - `TestClient(app)` runs the lifespan only inside `with TestClient(app) as client:`; existing
    tests that use `TestClient(app)` without `with` never run it.
  - INSIGHTS (eval): patch `mongo_client_module.create_client`, not
    `adapters.mongo.client.create_client`; `tests/unit/eval` has no `__init__.py`, so share
    helpers through the module or the `kit` fixture, not cross-module imports.
  - INSIGHTS (query-api): the "`langchain_openai` not in `sys.modules`" check is order-dependent;
    remove those modules with `monkeypatch.delitem` first.
  - The eval warm-up runs after a passing preflight, so a failed preflight never spends up to
    10 s per call (Open questions #9).

### P04g-T7: Integration on planted data, full suites and the fake eval gate
- Action:
  - In `tests/integration/test_search_planted.py`, add
    `test_s04_ac63_forced_degrade_returns_place_contacts`: settings as in the S04-AC-55 test
    (`Settings(_env_file=None, db=e2e_db_name, data_dir=_data_dir(), parse_timeout_ms=0)`),
    services from `build_query_services(...)` with the default fake chat; for every
    `location_only` case and every visible user, `services.search.run(auth, case["query"],
    "hybrid")` has `degraded` true, trace `location_source == "gazetteer_fallback"`, at least one
    expected contact in `results`, every result `semantic_rank is None` and `evidence == ()`,
    `possible_new_leads == ()`, `relaxations == ()`, and `_out_of_scope(...)` empty. Assert
    explicitly that "contacts around Olive Way" (`pc_brk_001_location_only_01`) returns
    `c_10067` for both visible users (it returned 0 results before ADR-014). Use `run` (no
    search-record write).
  - Run the whole hermetic suite, the whole integration suite and the eval marker.
  - Run the fake eval gate to `$TMPDIR` and compare every cell with the committed report without
    overwriting it (Open questions #13).
- Owned paths: `tests/integration/test_search_planted.py`
- Depends-on: P04g-T6
- Skills: python-architecture, mongodb-atlas-search
- Acceptance:
  - S04-AC-63 (integration): the new test passes on atlas-local (planning prototype: 18/18
    case/user pairs, 16 `geohash6` places and 2 `zip` places; 0/18 before).
  - AC-3, AC-5, AC-6, AC-7, S04-AC-55 (regression): `uv run pytest -q -m integration` passes
    unchanged apart from the added test (planning prototype: 211 passed).
  - S04-AC-59..S04-AC-68 (eval regression): `hcs eval --modes lexical,semantic,hybrid --gate` on
    the fake provider exits 0 with `gate PASS` and 0 safety violations, and every cell equals
    `data/eval_report.json` (planning run of the degraded change: no differing cell; the
    warm-up touches no search state).
  - S05-AC-15 (eval marker): `uv run pytest -q -m eval tests/eval` passes.
- Test command:
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_search_planted.py`
  - `docker compose up -d --wait && uv run pytest -q -m integration`
  - `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_report_p04g.json"`
  - `uv run python -c 'import json,os,sys; a={(c["class"],c["mode"]):c for c in json.load(open("data/eval_report.json"))["cells"]}; b={(c["class"],c["mode"]):c for c in json.load(open(os.path.join(os.environ.get("TMPDIR","/tmp"),"eval_report_p04g.json")))["cells"]}; bad=sorted(k for k in a.keys()|b.keys() if a.get(k)!=b.get(k)); print("all cells unchanged" if not bad else bad); sys.exit(1 if bad else 0)'`
  - `docker compose up -d --wait && uv run pytest -q -m eval tests/eval`
- Known gotchas:
  - `hcs_fake` must be seeded and ingested first (Makefile `e2e` order); the planted fixture fails,
    never skips, on an empty DB.
  - `HCS_PARSE_TIMEOUT_MS=0` degrades before any model call (S04-AC-35), so the test needs no
    scripted parse and no OpenAI access.
  - Integration tests may import adapters and bootstrap; keep the fake chat model.
  - Never edit `eval/golden_hand.jsonl`, `data/manifest.json` or metric code, and never write
    `--out data/eval_report.json` from this phase (P7).

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S04-AC-59 | P04g-T5, P04g-T6 | `test_s04_ac59_*` (`test_warmup.py`, `test_startup_hook.py`, `test_serve_entry.py`, `test_bootstrap_eval.py`) | hermetic |
| S04-AC-60 | P04g-T5, P04g-T6 | `test_s04_ac60_*` | hermetic |
| S04-AC-61 | P04g-T5 | `test_s04_ac61_*` | hermetic |
| S04-AC-62 | P04g-T5, P04g-T6 | `test_s04_ac62_*` | hermetic |
| S04-AC-63 | P04g-T2, P04g-T3, P04g-T4, P04g-T7 | `test_s04_ac63_*` (`test_pipelines.py`, `test_fakes_search.py`, `test_degraded_place.py`); integration `test_s04_ac63_forced_degrade_returns_place_contacts` | hermetic; integration |
| S04-AC-64 | P04g-T1, P04g-T4 | `test_s04_ac64_*` (`test_fusion.py`, `test_degraded_place.py`); `test_s04_ac49_*` part (d) | hermetic |
| S04-AC-65 | P04g-T4 | `test_s04_ac65_*` | hermetic |
| S04-AC-66 | P04g-T3, P04g-T4 | `test_s04_ac66_*` | hermetic |
| S04-AC-67 | P04g-T4 | `test_s04_ac67_*` | hermetic |
| S04-AC-68 | P04g-T4 | `test_s04_ac68_*` | hermetic |
| AC-9 (amended: place variant) | P04g-T4 | `test_ac09_*` (updated `test_service_degraded.py`, new `test_ac09_place_query_returns_only_lexical_lists`) | hermetic |
| S04-AC-9, S04-AC-34 (amended) | P04g-T4 | `test_s04_ac34_*` (updated and new), existing `test_s04_ac9_*` | hermetic |
| S04-AC-57 (amended: the degraded scan is S04-AC-63's) | P04g-T4 | `test_s04_ac57_no_scan_on_baseline_paths` (degraded half updated) | hermetic |
| S04-AC-58 (amended: degraded trace per S04-AC-68) | P04g-T4 | existing `test_s04_ac58_*` unchanged, `test_s04_ac68_*` | hermetic |
| S04-AC-10 (adapter regression) | P04g-T2 | `test_s04_ac10_empty_should_returns_none` (updated) | hermetic |
| S04-AC-35, S04-AC-36, S04-AC-37 (regression) | P04g-T3, P04g-T4 | existing `test_s04_ac35_*`, `test_s04_ac36_*`, `test_s04_ac37_*`, `test_s04_ac65_baseline_error_is_503` | hermetic |
| AC-1, AC-13, S04-AC-45, S04-AC-46, S04-AC-49 (regression) | P04g-T4 | existing `test_ac01_*`, `test_ac13_*`, `test_s04_ac45_*`, `test_s04_ac46_*`, `test_s04_ac49_*` (part (c) query changed) | hermetic |
| S05-AC-15, S05-AC-28 (regression) | P04g-T4, P04g-T7 | existing `test_s05_ac28_*`, `test_s05_ac15_e2e_gate_exits_zero`; all-cells comparison | hermetic; eval |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | Phase id `P04g` is not in the BLUEPRINT DAG. Its owned paths span the P04a row (`domain/fusion`, `query/**`, `api/app`, `tests/fakes/search`, `tests/unit/{query,api}`), the P04b row (`mongo/pipelines`, `bootstrap/api`, `tests/unit/adapters`, `tests/integration/test_search_*`) and the P05 row (`bootstrap/eval`, `tests/unit/eval`). | Treat P04g as a maintenance phase after wave 3, alone in its wave, like P04c, P04d and P04f; no BLUEPRINT edit by this plan. | None on code; ownership checks pass against those rows. |
| 2 | A coarse place query (S04-AC-63: `zip`/`city` equality as the only condition) is impossible today: `lexical_pipeline` returns `None` (and the fake scores nothing) without a `should` clause, and `test_s04_ac10_empty_should_returns_none` pins that. | Coarse-only `LexicalQuery` becomes a `should` equality in the adapter and the fake (T2). The hybrid S04-AC-10 skip is unaffected because `_hybrid_lexical` never builds a coarse-only query; the adapter test is updated, not weakened. A new port method was rejected (P00-only `ports.py`). | Only the degraded place query sends a coarse-only query. |
| 3 | Degraded trace `filter` shape (S04-AC-68 says `filter.location` `null` with no place). | With a place: `_filter_trace` of an empty `ParsedQuery` plus the place location (only `location` set). Without a place: `filter` `None` and `location_source` `None` (`None` counts as a null location, as `_consistent` in `test_location_fallback.py` already reads it). Late-degraded searches no longer report the abandoned plan's filter. | In-process trace only; eval safety compares adversarial and base traces, unaffected on the fake provider. |
| 4 | A place query that succeeds with zero hits: "returns a place list"? | Yes: trace `gazetteer_fallback` with the place location; the response equals the baseline-only response (fused positions equal baseline ranks). | Pinned by the S04-AC-57 Hollowmere half (no scenario contact within 2000 m). |
| 5 | A search degraded after planning (embed/vector failure) has already run the S04-AC-54 scan, and the degraded branch scans again. | Accept two offline `find_places` calls; the first result is discarded with the plan (S04-AC-63 "uses no field of the parse output"). Parse-stage degradations scan once. | No model or vector call added. |
| 6 | Bounds of the degraded scan and place query are not specified; the search deadline may already have passed. | One fresh window of `HCS_SEARCH_TIMEOUT_MS` for scan + place query; a timeout is "no place" / "place query failed" (baseline only, logged with codes). The baseline call stays unbounded as today. | No new setting. |
| 7 | S04-AC-66 "without waiting for the timed-out or failed call": `asyncio.timeout` waits for a cancelled call to unwind. | `call_until` abandons the parse and the embedding calls (model adapters, the slow external calls) without awaiting them; vector and hydration calls keep `asyncio.timeout_at` (pymongo async cancels promptly). | If a reviewer wants vector calls abandoned too, wrap them with the same helper; no behaviour change on the fakes. |
| 8 | Where the API warm-up runs. | A generic optional `startup` hook in `create_app` run in the FastAPI lifespan (the spec's S04-AC-59 evidence says "through its lifespan"); `bootstrap.api._serve` passes `SearchService.warm_up` only with the flag on. ARCH-05 holds (opaque callable). | `api/app.py` gains one optional parameter. |
| 9 | Eval warm-up trigger and timing. | Selected by `--modes` containing `semantic` or `hybrid` (eval forces the semantic flag on, S05-AC-11), and run after a passing preflight, before the presence check and the first query, so a failed preflight never spends up to 2 x 10 s. | Matches S04-AC-59 "before the harness runs its first query". |
| 10 | S04-Q28 (spec, open): what `lexical_rank` reports on a degraded response with a place list. | The spec's proposed default, applied in S04-AC-64: each result's 1-based position in the fused order. | If the user picks another rule, only `fuse_degraded_place` and its tests change. |
| 11 | SPEC-06's fixed degraded notice ("Showing name, email and phone matches only.", S06-AC-18) is inaccurate for a degraded response with a place list (spec Decisions, ADR-014 Consequences). | Not changed here (`api/static/**` is P06's); recorded for a SPEC-06 follow-up. | UI text only. |
| 12 | On Atlas, a place query with more than 50 matches and constant scores keeps an index-order 50 (`$limit` before any `contact_id` order), as the P04c place-only list already does. | Accept (S04-AC-63 caps at 50 "ordered as S04-AC-24 orders a lexical list"; `lexical_ranking` sorts the kept hits by score then `contact_id`). A deterministic cut would need a `contact_id` sort field in `contacts_search` (P03). | Possible run-to-run variance only for >50 contacts at one place under a forced degrade; planted data stays below. |
| 13 | `data/eval_report.json` is P05 runtime output, outside P04g's owned paths. | Do not overwrite it; write the gate run to `$TMPDIR` and compare every cell (planning run: identical). | None. |
| 14 | Live checks (OpenAI cold-start latency of the first search after `hcs serve`, S04-AC-59 "Live") need a key and the network. | Not in the DoD; the user runs them manually and records the result. | The OpenAI-side confirmation of the warm-up stays open until then. |
| 15 | Change requests to PLAN-00. | None: no new port method, setting, dependency, CLI subcommand or fixture (`find_places`, `lexical_search`, `HCS_SEARCH_TIMEOUT_MS`, `HCS_RRF_K` already exist; 10 s is a fixed constant). | None. |

## Definition of done
- [ ] uv run ruff check src/contact_search/domain/fusion.py src/contact_search/query/semantic.py src/contact_search/query/service.py src/contact_search/query/warmup.py src/contact_search/api/app.py src/contact_search/adapters/mongo/pipelines.py src/contact_search/bootstrap/api.py src/contact_search/bootstrap/eval.py tests/fakes/search/stores.py tests/unit/query/test_fusion.py tests/unit/query/test_fakes_search.py tests/unit/query/test_degraded_place.py tests/unit/query/test_warmup.py tests/unit/query/test_service_degraded.py tests/unit/query/test_service_hybrid.py tests/unit/query/test_location_fallback.py tests/unit/api/test_startup_hook.py tests/unit/adapters/test_pipelines.py tests/unit/adapters/test_serve_entry.py tests/unit/eval/test_bootstrap_eval.py tests/integration/test_search_planted.py
- [ ] uv run ruff format --check (same file list)
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval"
- [ ] docker compose up -d --wait && uv run pytest -q -m integration
- [ ] HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_report_p04g.json" exits 0, and the comparison command in P04g-T7 prints "all cells unchanged"
- [ ] docker compose up -d --wait && uv run pytest -q -m eval tests/eval
- [ ] uv run pytest --collect-only -q -k "test_s04_ac59_ or test_s04_ac60_ or test_s04_ac61_ or test_s04_ac62_ or test_s04_ac63_ or test_s04_ac64_ or test_s04_ac65_ or test_s04_ac66_ or test_s04_ac67_ or test_s04_ac68_" lists tests for each of the ten ACs, and `-k test_s04_ac63_` also lists the integration test
- [ ] No file changed outside the owned paths (in particular not `ports.py`, `config.py`, `domain/models.py`, `domain/filters.py`, `api/routes.py`, `api/schemas.py`, `api/static/**`, `src/contact_search/eval/**`, `indexes/**`, `tests/fakes/search/{app,models,geocoder,scenario}.py`, `data/**`, `eval/**`, specs, ADRs, docs)
