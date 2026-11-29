# PLAN-SPEC-04-tiered: Tiered relaxation union and (tier, score) ordering
Spec: specs/SPEC-04-query-api.md (S04-AC-50, S04-AC-51, S04-AC-52, S04-AC-53; S04-AC-22,
S04-AC-24, S04-AC-26, S04-AC-27 as amended; S04-Q24; Contracts "Tiered relaxation" and
"Grouping (D5)" at lines 434-465; edge cases at lines 643-649) + ADR-013 (cited by the spec, not
yet in `docs/adr/`, see Open questions #4)
Phases: P04d
Execution mode: single
Depends-on phases: P04a, P04b, P04c (all landed); P05 (landed) for the eval-gate check only

## Goal
Every vector call of a search's relaxation loop is a tier (tier 0 is the unrelaxed call, tier i
the call after the i-th applied step). The retrieved chunks are the union of all calls. Each
chunk keeps the tier and the raw score of the first (strictest) call that returned it. The union
is ordered by tier ascending, then score descending, then `chunk_id` ascending, and capped at
the vector `limit` 50 (S04-AC-50). Semantic contacts rank by their best (tier, score) pair
(S04-AC-51). Evidence and possible new leads follow the same order (S04-AC-52). The stop
condition, step order, `relaxations`, call count, single query vector, scope and zip/city
filters stay as they are (S04-AC-53). RRF and the set-semantics fusion (S04-AC-24,
S04-AC-47..S04-AC-49) consume the tiered semantic ranks unchanged. Displayed scores stay raw.

Layer map for this plan (python-architecture skill section 3):

| Concern | File | Layer / rule |
|---|---|---|
| `TieredHit`, `tiered_union`, the (tier, score, id) order, grouping, contact ranking, evidence and lead ordering | `domain/fusion.py` | domain, ARCH-01 (pure: imports only `domain.models` / stdlib), D5 |
| Tagging each call's hits with the call's tier, passing the tagged hits to `tiered_union`, threshold on the latest call | `query/semantic.py` (`SemanticBranch.retrieve`, `SemanticOutcome.hits`) | application, ARCH-03 |

`query/service.py` needs no change: `_fuse` calls `semantic_ranking`, `top_evidence` and
`possible_new_leads` with the same signatures, and their element type changes only inside
`domain/fusion.py`. `domain/models.py` needs no change (Open questions #3).

## Phase P04d: Tiered relaxation (maintenance wave, after wave 3 and P04c)
Owned paths (all inside the P04a row of the BLUEPRINT: `domain/fusion`, `query/**`,
`tests/unit/query`; see Open questions #1):
- `src/contact_search/domain/fusion.py`
- `src/contact_search/query/semantic.py`
- `tests/unit/query/test_fusion.py`
- `tests/unit/query/test_semantic.py`
- `tests/unit/query/test_service_hybrid.py`

Not owned, run as regression only (no edit expected; measured below): `tests/fakes/search/**`,
`src/contact_search/query/service.py`, `src/contact_search/domain/models.py`, every
`tests/integration/test_search_*.py`, `tests/integration/test_access_control.py`, `tests/eval/**`,
`data/**`, `eval/**`.

Concurrent phases in this wave: none. P04d runs alone, after P04a, P04b, P04c, P06 and P05 have
landed.

### Impact survey (done while planning, on a scratch copy; not part of the repo)
A scratch prototype of the T1/T2 design below (a `TieredHit` dataclass in `domain/fusion.py`,
tagging and `tiered_union` in `query/semantic.py`) was applied to a copy of `src/` and `tests/`
and run with the project venv against the running atlas-local. The expectation changes below are
measured, not guessed:

| Suite | Result with the rule | Action in this plan |
|---|---|---|
| Hermetic `-m "not integration and not eval"` (1031 tests) | all pass. The only edit needed is mechanical: the `_hit` helper in `tests/unit/query/test_fusion.py` must return a `TieredHit` (tier 0) because `group_chunks` / `top_evidence` now take tiered hits. No assertion changes. | helper change in T1; new tests in T1-T3 |
| `tests/integration/test_search_end_to_end.py`, `test_search_pipelines.py`, `test_access_control.py` | 39 passed unchanged | run in T4 |
| `tests/integration/test_search_planted.py` | 5 passed unchanged (set-membership assertions) | run in T4 |
| `-m eval tests/eval` | 7 passed unchanged | run in T4 |
| `hcs eval --modes lexical,semantic,hybrid --gate` (fake, `hcs_fake`, `HCS_TODAY=2026-06-01`) | `gate PASS (12 rules)`, exit 0, safety 0/1008, 0/204, 0/72. Name and typo cells identical to the pre-change run, and `data/eval_report.json` equals that pre-change run. Descriptive semantic and hybrid 1.0000/0.9129/0.9346 -> 1.0000/0.9773/0.9832 (recall@10 / MRR / nDCG@10). Location_only hybrid 1.0000/0.6063/0.7022 -> 1.0000/0.5750/0.6854. Location_only semantic MRR 0.1077 -> 0.1075. | checked in T4; the location_only dip is recorded under Open questions #6 |
| H-007 regression (service level, fakes, test below) | fails on the current code (order `[c_a01, c_a02, c_a05, c_a03]`, strict-tier contact at rank 3), passes with the rule (`[c_a05, c_a03, c_a01, c_a02]`) | added in T3 |

Consumers checked by grep (`group_chunks`, `semantic_ranking`, `top_evidence`,
`possible_new_leads`, `ContactGroup`, `best_score`, `lead_candidates`, `Grouping`,
`SemanticOutcome`, `.hits`, `VectorHit`): `query/service.py` (call sites only, signatures
compatible), `tests/unit/query/test_fusion.py` (helper), `tests/unit/query/test_semantic.py`
(reads `h.chunk_id` from `outcome.hits` and `outcome.grouping.lead_candidates`, still valid
through the `TieredHit.chunk_id` property). Nothing in `src/contact_search/eval/**`,
`adapters/**`, `api/**` or `bootstrap/**` reads grouping or vector hits. The
`SearchStore.vector_search` port, the Mongo adapter and the in-memory fake keep returning
`list[VectorHit]`.

### P04d-T1: Tiered union and (tier, score) ordering (domain)
- Action: in `src/contact_search/domain/fusion.py` (domain, ARCH-01, D5, S04-Q24):
  - Add `@dataclass(frozen=True) class TieredHit: tier: int; hit: VectorHit`, with read-only
    properties `chunk_id -> self.hit.chunk_id` and `score -> self.hit.score`. The score is the
    raw vector score of the tier's call. It is never adjusted or combined with the tier
    (S04-AC-50).
  - Replace `_by_score_then_chunk` with `_tier_order(h: TieredHit) -> tuple[int, float, str]`
    returning `(h.tier, -h.score, h.chunk_id)`, used by every ordering below.
  - Add `tiered_union(tagged: Sequence[TieredHit], *, limit: int) -> tuple[TieredHit, ...]`.
    For each `chunk_id` it keeps the element that comes first in `_tier_order`, so it gets the
    lowest tier and that tier's score. A duplicate inside one tier keeps the higher score (Open
    questions #5). It sorts the kept elements by `_tier_order` and returns the first `limit`.
    The result does not depend on the input order. `limit` is a required keyword: domain does
    not import `VECTOR_LIMIT` from `query` (ARCH-01).
  - `ContactGroup` becomes `contact_id`, `best_tier: int`, `best_score: float`,
    `chunks: tuple[TieredHit, ...]`. `best_tier`/`best_score` are the pair of the contact's
    first qualifying chunk in `_tier_order` (S04-AC-51), not the maximum score. `chunks` is
    sorted by `_tier_order`. `Grouping.lead_candidates: tuple[TieredHit, ...]` is sorted by
    `_tier_order`.
  - `group_chunks(hits: Sequence[TieredHit], *, link_min: float) -> Grouping`: first sort the
    input by `_tier_order`, then dedupe by `chunk_id`. This keeps the strictest tier even if
    a caller skips `tiered_union`. The link rules are unchanged: only links at or above
    `link_min` count (S04-AC-25), and a chunk with no qualifying link becomes a lead candidate
    (S04-AC-26). A contact's best pair therefore comes from qualifying chunks only.
  - `semantic_ranking`: key `(g.best_tier, -g.best_score, g.contact_id)`. Hydrated contacts
    only (S04-AC-6), as today.
  - `top_evidence(chunks: Sequence[TieredHit])` and `possible_new_leads(grouping)`: sort by
    `_tier_order`, then cap at `EVIDENCE_CAP` / `LEAD_CAP` (S04-AC-52). `_passage` takes a
    `TieredHit` and builds `EvidencePassage` from `.hit`, with the same fields as today.
    `EvidencePassage` has no score field, so the response shape does not change.
  - `rrf`, `lexical_ranking`, `has_content_beyond_place`, `is_place_only_lexical` and
    `choose_lexical_fusion` stay byte for byte (S04-AC-24, S04-AC-47..S04-AC-49).
  - Update the module docstring and the docstrings of `tiered_union`, `group_chunks`,
    `semantic_ranking`, `top_evidence` and `possible_new_leads` to cite S04-AC-50..S04-AC-52,
    S04-Q24 and ADR-013. Add no new constants and no settings.
- `tests/unit/query/test_fusion.py`, mechanical change: `_hit(chunk_id, score, *links, tier: int
  = 0) -> TieredHit` wraps the same `VectorHit`, and `TieredHit` joins the imports. Tier 0
  everywhere is an untiered search (spec edge case line 643), so every existing assertion
  (`test_ac06_*`, `test_s04_ac24_*`..`test_s04_ac28_*`, `test_s04_ac6_*`,
  `test_s04_ac47_*`..`test_s04_ac49_*`) stays as it is, including
  `grouping.contacts["A"].best_score == 0.9`.
- Owned paths: `src/contact_search/domain/fusion.py`, `tests/unit/query/test_fusion.py`
- Depends-on: none
- Skills: python-architecture
- Acceptance (new tests in `tests/unit/query/test_fusion.py`):
  - S04-AC-50: `test_s04_ac50_first_tier_and_its_raw_score_kept`: the tagged input is tier 0
    `a:0.50`; tier 1 `a:0.90`, `b:0.70`; tier 2 `b:0.95`, `c:0.99`. `tiered_union(...,
    limit=50)` gives `[(a, 0, 0.50), (b, 1, 0.70), (c, 2, 0.99)]` as `(chunk_id, tier, score)`,
    and each `score` is the identical float object value from the tier's hit (`==`, no
    arithmetic).
  - S04-AC-50: `test_s04_ac50_order_tier_score_chunk_id`: within a tier the higher score
    comes first, and equal scores go by `chunk_id` ascending. A lower tier with a lower score
    precedes a higher tier with a higher score.
  - S04-AC-50: `test_s04_ac50_tier0_chunk_absent_from_later_calls_stays`: a chunk only in tier
    0 is in the union with tier 0 (spec edge case line 645).
  - S04-AC-50: `test_s04_ac50_cap_keeps_stricter_tiers_first`: 9 tier-0 hits scoring 0.1 and
    50 tier-1 hits scoring 0.9..0.41 give exactly 50 entries: all 9 tier-0 hits first, then the
    41 best tier-1 hits by score (spec edge case line 646).
  - S04-AC-50: `test_s04_ac50_input_order_independent`: a reversed and a
    `random.Random(7).shuffle`d copy of the tagged input give the same tuple (S04-AC-45
    determinism). The test never calls `hash()`.
  - S04-AC-51 (H-007 table, domain level):
    `test_s04_ac51_h007_strict_tier_outranks_higher_scores`: tagged hits from the spec's
    worked example: `listing_descriptions:L-1104:0` (c_10018) at tier 0, 0.7635;
    `listing_descriptions:L-1029:0` (c_10044) at tier 1, 0.7629; `showing_notes:84410:0`
    (c_10058) at tier 2, 0.7737; `showing_notes:84015:0` (c_10120) at tier 2, 0.7636. The
    L-1104 chunk is also repeated at tiers 1 and 2. `semantic_ranking(group_chunks(
    tiered_union(...)))` is `[c_10018, c_10044, c_10058, c_10120]`. The same hits all at tier
    0 give `[c_10058, c_10120, c_10018, c_10044]`, which proves that the tier causes the order.
  - S04-AC-51: `test_s04_ac51_best_pair_is_lowest_tier_not_max_score`: contact X has tier 0
    `0.50` and tier 2 `0.99`, so `best_tier == 0` and `best_score == 0.50`. Contact Y with
    tier 0 `0.60` ranks before X. Contact Z with tier 1 `0.98` ranks after X.
  - S04-AC-51: `test_s04_ac51_same_tier_by_score_then_contact_id`: at the same tier and score,
    `contact_id` ascending decides.
  - S04-AC-51 / S04-AC-25: `test_s04_ac51_weak_link_tier_never_counts`: a contact with a weak
    (0.85) link on a tier-0 chunk and a qualifying link on a tier-2 chunk has `best_tier == 2`.
    The tier-0 chunk is a lead candidate.
  - S04-AC-52: `test_s04_ac52_evidence_tier_first`: one tier-0 chunk scoring 0.5 and three
    tier-2 chunks scoring 0.9, 0.8 and 0.7 for one contact give evidence `[tier0, 0.9, 0.8]`
    (spec edge case line 648).
  - S04-AC-52: `test_s04_ac52_leads_tier_first_and_capped`: a weak-only tier-0 chunk scoring
    0.4 and an unlinked tier-1 chunk scoring 0.95 give leads with the tier-0 chunk first (spec
    edge case line 649). Seven lead candidates across tiers 0..2 give 5 leads in
    `_tier_order`.
  - S04-AC-50 (layering): `test_s04_ac50_tiered_hit_is_domain_and_frozen`: assigning
    `TieredHit.tier` raises `dataclasses.FrozenInstanceError`, and
    `TieredHit.__module__ == "contact_search.domain.fusion"`. `uv run lint-imports` stays
    green.
- Test command: `uv run pytest -q tests/unit/query/test_fusion.py -k "test_ac06_ or test_s04_ac24_ or test_s04_ac25_ or test_s04_ac26_ or test_s04_ac27_ or test_s04_ac28_ or test_s04_ac6_ or test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_ or test_s04_ac50_ or test_s04_ac51_ or test_s04_ac52_"`
- Known gotchas:
  - Domain stays pure (ARCH-01). `fusion.py` imports `VectorHit` from
    `contact_search.domain.models` and nothing from `query`, `adapters`, `bootstrap`, `config`
    or `ports`.
  - Do not touch `domain/models.py` or `VectorHit` (P00-frozen; Open questions #3). `TieredHit`
    is a plain frozen dataclass, like the existing `ContactGroup`, `Grouping` and `FusedEntry`.
    It never crosses a port.
  - Never combine tier and score into one number (for example `tier * 10 - score`). Always
    use the tuple key. Scores are raw floats, never rounded.
  - Ties use `chunk_id` / `contact_id`, never `hash()`.
  - Cap after ordering, never before. The union cap is not the result cap (`RESULT_CAP` 20).
  - mypy strict: annotate the `@property` returns. ruff line length is 100; the prototype's
    one-line `semantic_ranking` sort key exceeded it (E501), so wrap it.

### P04d-T2: Tag each vector call with its tier (application)
- Action: in `src/contact_search/query/semantic.py` (application, ARCH-03; S04-AC-50,
  S04-AC-53):
  - Import `TieredHit` and `tiered_union` from `contact_search.domain.fusion`.
  - In `SemanticBranch.retrieve`, keep `tagged: list[TieredHit]`. After every
    `vector_search` call, extend it with `TieredHit(tier=len(relaxations), hit=h)` for each
    hit of that call. That is tier 0 for the unrelaxed call and tier i after the i-th applied
    step, so the tier follows the calls actually made, never the step names (S04-Q24, P7).
  - Leave the loop structure as it is. `plan_steps`, `apply_step`, the `len(hits) >=
    RELAXATION_THRESHOLD` test on the **latest** call's `hits` (never on `tagged` or the union),
    `relaxations.append`, `vector_calls += 1`, one `embed_query` and the same `spec.vector`
    stay unchanged (S04-AC-53).
  - After the loop: `union = tiered_union(tagged, limit=VECTOR_LIMIT)` and `grouping =
    group_chunks(union, link_min=self._link_min)`. Hydration is unchanged: the ids are
    `sorted(grouping.contacts)` under `scope` (D6).
  - `SemanticOutcome.hits: tuple[TieredHit, ...]` holds `union`. `vector_spec` stays the last
    (most relaxed) spec, so the applied-filter trace stays the same (INSIGHTS query-api "Trace
    `filter.location` shows the location after relaxation").
  - A vector-store error on any call degrades the whole search as today (S04-AC-36). The
    partial `tagged` list is discarded.
  - Update the module docstring to say that relaxation keeps a tiered union (S04-AC-50,
    S04-AC-53).
- Owned paths: `src/contact_search/query/semantic.py`, `tests/unit/query/test_semantic.py`
- Depends-on: P04d-T1
- Skills: python-architecture, security
- Acceptance (new tests in `tests/unit/query/test_semantic.py`, via the existing `make_branch`
  and `store_kwargs={"vector_script": ...}`; a script tells calls apart by the query shape:
  `query.timeframe`, `query.location.field`, `query.features`):
  - S04-AC-50: `test_s04_ac50_hits_tagged_by_call_order`: `FULL_QUERY` and a script that
    returns a distinct single chunk per call (call 0: `geohash6` + timeframe; call 1:
    `geohash6`, no timeframe; call 2: `geohash5` + features; call 3: no features). The
    outcome has `relaxations == ("drop_timeframe", "widen_geohash5", "drop_features")`,
    `[h.tier for h in outcome.hits] == [0, 1, 2, 3]` and the matching chunk ids.
  - S04-AC-50: `test_s04_ac50_union_not_last_call`: `POOL_QUERY` (steps `widen_geohash5`,
    `drop_features`). Call 0 returns chunk S (0.76, linked to `scn.PRIYA`). Calls 1 and 2 do
    not return S. S is in `outcome.hits` with tier 0, and `scn.PRIYA` is in
    `outcome.grouping.contacts` with `best_tier == 0`.
  - S04-AC-50: `test_s04_ac50_union_capped_at_vector_limit`: call 0 returns 9 distinct hits
    scoring 0.1. Call 1 (the last step) returns 50 other hits scoring 0.9 and below.
    `len(outcome.hits) == VECTOR_LIMIT == 50`, and the first 9 are the tier-0 hits.
  - S04-AC-50: `test_s04_ac50_no_relaxation_single_tier`: a script returning
    `_synthetic_hits(10)` gives every hit tier 0, ordered by `(-score, chunk_id)`, exactly the
    untiered order (spec edge case line 643).
  - S04-AC-53: `test_s04_ac53_threshold_counts_latest_call_not_union`: `FULL_QUERY`. Call 0
    returns 6 distinct hits and calls 1..3 return 5 other distinct hits each, so the union
    reaches 10 or more after call 1 while every latest call returns fewer than 10. All three
    steps are applied, there are 4 vector calls, one embed call and a single vector
    (`len({c.arg.vector for c in calls}) == 1`).
  - S04-AC-53: `test_s04_ac53_stops_when_latest_call_meets_threshold`: call 0 returns 3 hits
    and call 1 returns 10, so `relaxations == ("drop_timeframe",)` and there are exactly 2
    vector calls.
  - S04-AC-53 / S04-AC-23: `test_s04_ac53_scope_and_zip_unchanged_with_tiers`: the
    `test_s04_ac23_scope_and_zip_unchanged` parse, with a script returning one distinct hit
    per call. Every call carries `SCOPE`, the zip filter, `num_candidates` 200 and `limit` 50.
    The hit tiers are `[0, 1, 2]`.
  - S04-AC-53 / S04-AC-36: `test_s04_ac53_later_call_error_still_degrades`: a script that
    raises `StoreError` only when `query.features == ()` (the last step) returns
    `Degraded(cause="error", stage="vector")`, and `hydrate_contacts` is never called.
  - Regression, unchanged: `test_s04_ac22_*`, `test_s04_ac23_*`, `test_s04_ac36_*` and
    `test_s04_ac6_unhydrated_contact_not_semantic`. The last one reads
    `h.chunk_id for h in outcome.hits`, which still works through the `TieredHit` property.
- Test command: `uv run pytest -q tests/unit/query/test_semantic.py -k "test_s04_ac50_ or test_s04_ac53_ or test_s04_ac22_ or test_s04_ac23_ or test_s04_ac36_ or test_s04_ac6_"`
- Known gotchas:
  - The tier is `len(relaxations)` read at the moment the call's hits are tagged, so it is
    always the call index. Never derive it from the `VectorQuery` shape or a step name.
  - The threshold reads the latest `hits`. Testing `len(tagged)` or `len(union)` would change
    the call count and break S04-AC-53 and the existing `test_s04_ac12_*` /
    `test_s04_ac22_*` call counts.
  - Scope (SEC-P2) is untouched. Every `vector_search` and `hydrate_contacts` call still takes
    the `scope` argument, and no tier or union data reaches a store call.
  - The S04-AC-35 bound already covers every relaxation call because the loop runs inside
    `asyncio.timeout_at(deadline)`. Keep the union work inside it, before `stage = "hydrate"`.
  - Do not edit `tests/fakes/search/**` (not in this phase). `vector_script` is called once per
    call with that call's `VectorQuery`, which is enough to script each tier.
  - With the default in-memory store (no script), each looser call returns a superset with the
    same scores (same vector, monotone filters), so the union has the last call's chunk set and
    only the order changes. This is why no existing hermetic assertion changes.

### P04d-T3: Service-level regression (H-007 shape) and fusion on tiered ranks
- Action: tests only, in `tests/unit/query/test_service_hybrid.py`, through the existing
  `build_harness` (`parse_script`, `store_kwargs={"vector_script": ..., "lexical_script":
  ...}`, `rrf_k=60`). No source change: `query/service.py` already passes the tiered
  `Grouping` to `semantic_ranking`, `top_evidence` and `possible_new_leads`. Shared helpers in
  the module: a `_tier_hit(chunk_id, contact_id | None, score, *, confidence=1.0, source=...)`
  builder (`None` gives no link), and an `_h007_script(scope, query)` that returns:
  - for `query.location.field == "geohash6"` (call 0): `[STRICT]`;
  - for `geohash5` with `query.features` (call 1): `[STRICT, TIER1]`;
  - otherwise (call 2): `[LOOSE1, LOOSE2, STRICT, TIER1]`.
  The hits are: `STRICT = listing_descriptions:L-1104:0` -> `scn.PRIYA`, 0.7635;
  `TIER1 = listing_descriptions:L-1029:0` -> `scn.MARIA`, 0.7629;
  `LOOSE1 = showing_notes:84410:0` -> `scn.DANA`, 0.7737;
  `LOOSE2 = showing_notes:84015:0` -> `scn.LEE`, 0.7636. All four contacts are visible to
  `scn.LEAD_A` and hydrate. The parse is `{"location_text": "Lakeview Drive", "property":
  {"features": ["pool"]}, "semantic_text": "pool house"}`, which gives a fine location plus one
  feature and no timeframe, the same shape as H-007 (3 vector calls).
- Owned paths: `tests/unit/query/test_service_hybrid.py`
- Depends-on: P04d-T2
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-51 (H-007 regression, prototyped while planning: fails on the current code, passes
    with T1+T2): `test_s04_ac51_h007_strict_tier_outranks_looser_hits`.
    `search(scn.LEAD_A, POOL_QUERY)` with `_h007_script` gives `relaxations ==
    ("widen_geohash5", "drop_features")`, 3 `vector_search` calls, 1 embed call, 1
    `lexical_search` call, and results `[PRIYA, MARIA, DANA, LEE]` with `semantic_rank`
    1..4 and scores `1/61, 1/62, 1/63, 1/64`. The place-only lexical list plus content is
    S04-AC-47 `"ignored"`, so the score equals the semantic term. PRIYA's first evidence
    passage is `listing_descriptions:L-1104:0`. The comment cites the untiered order
    `[DANA, LEE, PRIYA, MARIA]` that this test pins against.
  - S04-AC-51 (fusion consumes tiered ranks, S04-AC-48 "set"):
    `test_s04_ac51_set_fusion_uses_tiered_semantic_ranks`. The parse is `{"location_text":
    "Lakeview Drive", "semantic_text": "..."}` (place only, one step `widen_geohash5`, 2
    calls), with the module's `_lexical_script` (A, B, C = DANA, LEE, MARIA at score 1.0).
    The vector script returns `[PRIYA 0.70]` on `geohash6` and `[DANA 0.90, PRIYA 0.70]` on
    `geohash5`. Expected: PRIYA `semantic_rank` 1, DANA `semantic_rank` 2. The results are
    `[DANA, LEE, MARIA, PRIYA]` with scores `1/61 + 1/62`, `1/61`, `1/61`, `1/61` (ties by
    `contact_id`). The untiered result would give DANA `1/61 + 1/61`.
  - S04-AC-51 (positional fusion, S04-AC-24/49):
    `test_s04_ac51_positional_fusion_uses_tiered_semantic_ranks`: the same vector script plus
    `"name_fragment": "Dana"`. DANA's score is `1/61 + 1/62` (lexical rank 1, tiered semantic
    rank 2) and PRIYA's is `1/61`.
  - S04-AC-52: `test_s04_ac52_evidence_and_leads_tier_order_in_response`. For PRIYA, call 0
    returns `p:t0` at 0.50, plus an unlinked-weak chunk `w:t0` (PRIYA at confidence 0.85) at
    0.40. The last call returns `p:t2a` 0.90, `p:t2b` 0.80, `p:t2c` 0.70, an unlinked `u:t2`
    at 0.95, and repeats `p:t0`. PRIYA's evidence is `[p:t0, p:t2a, p:t2b]`.
    `possible_new_leads` is `[w:t0, u:t2]`, and no lead names PRIYA (S04-Q8). The search
    record in `h.log.records` holds the same evidence and lead chunk ids in the same order
    (S04-AC-38).
  - S04-AC-50 / S04-AC-45: `test_s04_ac50_tiered_response_deterministic`: two H-007 searches
    give the same `query_class`, `degraded`, `relaxations`, `results` (ids, names, scores,
    ranks, evidence) and `possible_new_leads`. Only `search_id` differs.
  - S04-AC-53: `test_s04_ac53_trace_relaxations_unchanged`: `h.search.run(scn.LEAD_A,
    POOL_QUERY, "hybrid")` with `_h007_script` gives a trace whose `relaxations` is
    `["widen_geohash5", "drop_features"]`, the same as the response, and whose
    `filter.location` is the `geohash5` cells. Eval `semantic` mode returns the same semantic
    order `[PRIYA, MARIA, DANA, LEE]`.
  - Regression, unchanged: `test_s04_ac12_budget_with_three_relaxations` (4 vector calls, 1
    lexical call), `test_ac07_*`, `test_s04_ac25_*`..`test_s04_ac28_*`,
    `test_s04_ac47_*`..`test_s04_ac49_*`, `test_ac03_every_store_call_carries_auth_scope`
    (`test_service_scope.py`) and `test_s04_ac45_*` (`test_service_modes.py`).
- Test command: `uv run pytest -q tests/unit/query -k "test_s04_ac50_ or test_s04_ac51_ or test_s04_ac52_ or test_s04_ac53_ or test_s04_ac12_ or test_s04_ac45_ or test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_ or test_ac07_ or test_ac03_"`
- Known gotchas:
  - `POOL_QUERY` in this module is "house with a pool near Lakeview Drive". Script the parse
    explicitly so the test does not depend on the heuristic parse. Also keep the "house" type
    out of the raw dict unless it is needed: any content field makes the place-only lexical
    list `"ignored"` (S04-AC-47).
  - Under `"ignored"` the default in-memory lexical retriever may still return geo contacts,
    but they are not returned (S04-AC-47), so asserting the exact result id list is valid. A
    returned contact may still report a positional `lexical_rank` (S04-AC-49), so assert
    `semantic_rank` and `score`, not `lexical_rank is None`.
  - The vector script must return fewer than 10 hits on calls 0 and 1, or relaxation stops
    early and the H-007 shape is lost.
  - Write the float expectations in the implementation's summation order (lexical term first,
    from `0.0`), as P04c did, and compare with `==`.
  - Do not edit `tests/fakes/search/**`.

### P04d-T4: Full regression, integration and eval gate
- Action: no file edits. Run the hermetic suite, the integration suite and the fake eval gate
  against the landed T1-T3, and compare the gate report with the committed one without
  overwriting it (Open questions #7). If an integration test fails, the implementer proves the
  failure comes from S04-AC-50..S04-AC-52, then records it under Open questions as a change
  request for the P04b-owned file, never loosening an assertion. The planning prototype saw no
  failure.
- Owned paths: none (verification only)
- Depends-on: P04d-T3
- Skills: python-architecture, mongodb-atlas-search
- Acceptance:
  - S04-AC-50..S04-AC-53 (hermetic): `uv run pytest -q -m "not integration and not eval"`
    passes (planning prototype: 1031 passed before the new tests).
  - AC-3, AC-5, AC-6, AC-7, S04-AC-7, S04-AC-19, S04-AC-26 (integration regression):
    `tests/integration/test_search_end_to_end.py`, `test_search_pipelines.py`,
    `test_access_control.py` and `test_search_planted.py` pass unchanged (planning prototype:
    39 + 5 passed).
  - S04-AC-51 (eval): the fake gate exits 0 with `gate PASS`, all safety counts 0, `name` and
    `typo` cells (all three modes) equal to `data/eval_report.json`, and descriptive hybrid
    MRR and nDCG@10 not below the committed values (planning run: 0.9773 / 0.9832 against
    0.9129 / 0.9346).
  - S05-AC-15 (regression): `uv run pytest -q -m eval tests/eval` passes (planning
    prototype: 7 passed).
- Test command:
  - `uv run pytest -q -m "not integration and not eval"`
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_search_end_to_end.py tests/integration/test_search_pipelines.py tests/integration/test_access_control.py tests/integration/test_search_planted.py`
  - `docker compose up -d --wait && uv run pytest -q -m integration`
  - `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_report_p04d.json"`
  - `uv run python -c 'import json,os,sys; a={(c["class"],c["mode"]):c for c in json.load(open("data/eval_report.json"))["cells"]}; b={(c["class"],c["mode"]):c for c in json.load(open(os.path.join(os.environ.get("TMPDIR","/tmp"),"eval_report_p04d.json")))["cells"]}; bad=[k for k in a if k[0] in ("name","typo") and a[k]!=b[k]]; d=("descriptive","hybrid"); bad+=[m for m in ("mrr","ndcg_at_10") if b[d][m]<a[d][m]]; print("name/typo unchanged, descriptive not lower" if not bad else bad); sys.exit(1 if bad else 0)'`
  - `docker compose up -d --wait && uv run pytest -q -m eval tests/eval`
- Known gotchas:
  - Seed and ingest the e2e DB `hcs_fake` first (Makefile `e2e` order: synth, indexes apply
    --wait, seed contacts, ingest --all, indexes wait). The planted tests fail, never skip, on
    an empty DB.
  - mongot lags writes. The integration fixtures already call `wait_until_searchable`; keep
    them.
  - `test_ac06_semantic_ranks_follow_best_chunk_score` (P04b-owned) asserts only contiguous
    ranks and the contact set, so it holds under tiering. Do not rename it in this phase (Open
    questions #8).
  - Never edit `eval/golden_hand.jsonl`, `data/manifest.json` or metric code (P7). Never write
    `--out data/eval_report.json` from this phase.
  - The eval gate and the comparison never need `OPENAI_API_KEY`. Do not source `.env`.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S04-AC-50 | P04d-T1, P04d-T2, P04d-T3 | `test_s04_ac50_*` (test_fusion.py, test_semantic.py, test_service_hybrid.py) | hermetic |
| S04-AC-51 | P04d-T1, P04d-T3, P04d-T4 | `test_s04_ac51_*` (including the H-007 regression `test_s04_ac51_h007_strict_tier_outranks_looser_hits` and the domain-level `test_s04_ac51_h007_strict_tier_outranks_higher_scores`); eval gate descriptive check | hermetic; eval |
| S04-AC-52 | P04d-T1, P04d-T3 | `test_s04_ac52_*` | hermetic |
| S04-AC-53 | P04d-T2, P04d-T3 | `test_s04_ac53_*`; existing `test_s04_ac12_*`, `test_s04_ac22_*`, `test_s04_ac23_*` unchanged | hermetic |
| S04-AC-22 (amended: union of every call) | P04d-T2 | `test_s04_ac50_hits_tagged_by_call_order`, `test_s04_ac50_union_not_last_call`; existing `test_s04_ac22_*` | hermetic |
| S04-AC-24 (amended: semantic list in (tier, score) order) | P04d-T1, P04d-T3 | existing `test_s04_ac24_*` (tier 0, unchanged); `test_s04_ac51_positional_fusion_uses_tiered_semantic_ranks` | hermetic |
| S04-AC-26 (amended: leads in tier order) | P04d-T1, P04d-T3 | existing `test_s04_ac26_*`; `test_s04_ac52_leads_tier_first_and_capped`, `test_s04_ac52_evidence_and_leads_tier_order_in_response` | hermetic |
| S04-AC-27 (amended: evidence in tier order) | P04d-T1, P04d-T3 | existing `test_s04_ac27_*`; `test_s04_ac52_evidence_tier_first` | hermetic |
| S04-AC-47..S04-AC-49 (regression, consume tiered ranks) | P04d-T1, P04d-T3 | existing `test_s04_ac47_*`..`test_s04_ac49_*`; `test_s04_ac51_set_fusion_uses_tiered_semantic_ranks` | hermetic |
| S04-AC-45 (regression) | P04d-T3 | existing `test_s04_ac45_*`; `test_s04_ac50_tiered_response_deterministic` | hermetic |
| AC-3, AC-5, AC-6, AC-7, S04-AC-7, S04-AC-19 (regression on Atlas) | P04d-T4 | existing `tests/integration/test_search_*.py`, `test_access_control.py` | integration |
| S05-AC-15 (regression, gate) | P04d-T4 | existing `test_s05_ac15_*` | eval |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | Phase id `P04d` is not in the BLUEPRINT DAG or owned-path table (it lists P04a and P04b; P04c set the precedent). | Treat P04d as a maintenance phase after wave 3 and P04c. Its owned paths are a strict subset of the P04a row (`domain/fusion`, `query/**`, `tests/unit/query`). This plan makes no BLUEPRINT edit. | None on code; ownership checks pass against the P04a row. |
| 2 | The plan file name `plans/PLAN-SPEC-04-tiered.md` differs from the `PLAN-SPEC-NN.md` convention. | Keep the name the caller assigned. It is an addendum to PLAN-SPEC-04, like PLAN-SPEC-04-fusion. | None. |
| 3 | Should the tier be a field on a domain model (`VectorHit` in `domain/models.py`)? | No. `domain/models.py` is P00-only, and `VectorHit` is the `SearchStore.vector_search` return type, so a field would also touch the Mongo adapter and the fake. `TieredHit` is a frozen dataclass in `domain/fusion.py`, next to `ContactGroup`/`Grouping`/`FusedEntry`, built by the application and never sent across a port. No change request to PLAN-00. | None. If a later spec wants the tier in the response or trace, that needs a spec change and a PLAN-00 model change request. |
| 4 | The spec cites ADR-013 (S04-Q24, Contracts, AC table), but `docs/adr/` has no ADR-013 file. | This plan does not write docs. Docstrings cite S04-Q24 and ADR-013 by id. A docs owner adds `docs/adr/ADR-013-*.md` with the H-007 evidence. | References dangle until the ADR lands; no code impact. |
| 5 | The spec does not cover a `chunk_id` repeated within one call. | `tiered_union` keeps the element first in `_tier_order` (same tier, so the higher score, then `chunk_id`). Atlas `$vectorSearch` never returns duplicates within one call, so this is only an order-independence guarantee, pinned by `test_s04_ac50_input_order_independent`. | None in practice. |
| 6 | Fake-provider metric shift: location_only hybrid goes 1.0000/0.6063/0.7022 -> 1.0000/0.5750/0.6854 (MRR/nDCG drop), and location_only semantic MRR goes 0.1077 -> 0.1075. Tiering puts chunks from the strict `geohash6` cells ahead of the `geohash5`-widened ones. Descriptive rises 0.9129/0.9346 -> 0.9773/0.9832. The gate still passes (12 rules). | Accept: it is the approved rule, and P7 forbids tuning for it. The T4 acceptance pins name/typo equality and descriptive not lower, and does not pin location_only. The user may want to look at the location_only drop with the OpenAI provider. | A small location_only hybrid ranking regression on the fakes; the release gate is unaffected. |
| 7 | `data/eval_report.json` is the committed P05 output and is outside P04d's owned paths. The planning run showed it equals the current pre-change run. | Do not overwrite it. Write the gate run to `$TMPDIR` and compare. Refresh it (`uv run hcs eval --modes lexical,semantic,hybrid --gate`) in a separate step the user approves. | The committed report shows pre-tiering numbers until refreshed. |
| 8 | Integration test `test_ac06_semantic_ranks_follow_best_chunk_score` (P04b-owned) is named after "best chunk score", but the semantic order is now (tier, score). | Leave it as it is: its assertions (contiguous ranks, contact set) still hold, and renaming is not a legitimate expectation change. Optionally rename it later in a P04b-scoped change. | Naming only. |
| 9 | Live verification of H-007 needs the OpenAI provider (key and network), which is not hermetic. | The DoD covers the fake provider and the hermetic H-007 replica. The user runs `HCS_MODEL_PROVIDER=openai uv run hcs eval --modes lexical,semantic,hybrid --gate --out <path>` by hand and checks that H-007's target contact is rank 1. | The OpenAI release gate stays open until that run. |
| 10 | Change requests to PLAN-00. | None: no new setting (the union cap equals the existing `VECTOR_LIMIT` constant, S04-Q24 "fixed constant"), port, model field, dependency, CLI subcommand or fixture. | None. |

## Definition of done
- [ ] uv run ruff check src/contact_search/domain/fusion.py src/contact_search/query/semantic.py tests/unit/query/test_fusion.py tests/unit/query/test_semantic.py tests/unit/query/test_service_hybrid.py
- [ ] uv run ruff format --check src/contact_search/domain/fusion.py src/contact_search/query/semantic.py tests/unit/query/test_fusion.py tests/unit/query/test_semantic.py tests/unit/query/test_service_hybrid.py
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval"
- [ ] docker compose up -d --wait && uv run pytest -q -m integration
- [ ] HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_report_p04d.json" exits 0, and the comparison command in P04d-T4 prints "name/typo unchanged, descriptive not lower"
- [ ] docker compose up -d --wait && uv run pytest -q -m eval tests/eval
- [ ] uv run pytest --collect-only -q -k "test_s04_ac50_ or test_s04_ac51_ or test_s04_ac52_ or test_s04_ac53_" lists tests in tests/unit/query/test_fusion.py, tests/unit/query/test_semantic.py and tests/unit/query/test_service_hybrid.py, including test_s04_ac51_h007_strict_tier_outranks_looser_hits
- [ ] No file changed outside the owned paths (in particular not `src/contact_search/domain/models.py`, `src/contact_search/query/service.py`, `tests/fakes/**`, `tests/integration/**`, `data/**`, `eval/**`, specs, ADRs, docs)
