# PLAN-SPEC-04-fusion: Fusion set semantics for a place-only lexical list
Spec: specs/SPEC-04-query-api.md (S04-AC-24 as amended, S04-AC-47, S04-AC-48, S04-AC-49, S04-Q23,
Contracts "Fusion", edge cases at lines 613-618) + docs/adr/ADR-003 "Amendment (2026-11-29): a
constant-score lexical list is a set"
Phases: P04c
Execution mode: single
Depends-on phases: P04a, P04b (both landed); P05 (landed) for the eval-gate check only

## Goal
On the hybrid path, a lexical list built from the fine-location `geoWithin` clause alone (no
name fragment, so every hit carries the same constant score) is fused as a set, not a ranking:
if the validated parse carries content beyond the place (`property.type`, non-null
`property.beds`, non-empty `property.features`, `intent` or `timeframe`) the lexical list gets no
fusion weight and only semantic contacts are returned (S04-AC-47); otherwise every lexical
member gets fusion lexical rank 1 and RRF with `k = HCS_RRF_K` combines it with the semantic
positional ranks (S04-AC-48). Name-fragment hybrid searches, the lexical baseline and flag-off
keep positional fusion; reported `lexical_rank` stays positional everywhere; the decision reads
validated parse fields and the built lexical clauses only (S04-AC-49).

Layer map for this plan (python-architecture skill section 3):

| Concern | File | Layer / rule |
|---|---|---|
| Content predicate, place-only predicate, fusion-mode choice, RRF with a lexical mode | `domain/fusion.py` | domain, ARCH-01 (pure: imports only `domain.models` / stdlib), ADR-003 amendment |
| Passing the validated parse and built `LexicalQuery` to the fusion choice | `query/service.py` (`_hybrid` -> `_fuse` call site only) | application, ARCH-03 |

## Phase P04c: Fusion set semantics (maintenance wave, after wave 3)
Owned paths (all inside existing BLUEPRINT ownership; see Open questions #1):
- `src/contact_search/domain/fusion.py` (P04a row: `domain/fusion`)
- `src/contact_search/query/service.py`, the `_fuse` signature and the `_hybrid` call site only
  (P04a row: `query/**`)
- `tests/unit/query/test_fusion.py` (P04a row: `tests/unit/query`; there is no
  `tests/unit/domain/` directory, the existing fusion unit file is this one)
- `tests/unit/query/test_service_hybrid.py` (P04a row: `tests/unit/query`)
- `tests/integration/test_search_end_to_end.py` (P04b row: `tests/integration/test_search_*`)

Concurrent phases in this wave: none. P04c runs alone, after P04a, P04b, P06 and P05 have landed.

### Impact survey (done while planning, on a scratch copy; not part of the repo)
A scratch prototype of the rule (the T1/T2 design below) was applied to a copy of the tree and
the suites were run against it, so the expectation changes below are measured, not guessed:

| Suite | Result with the rule | Action in this plan |
|---|---|---|
| Hermetic `-m "not integration and not eval"` (931 tests) | all pass unchanged | no existing hermetic expectation changes; new tests added (T1, T2) |
| `tests/integration/test_search_end_to_end.py` | 1 failure: `test_ac06_contacts_only_in_rrf_order` recomputes every score as `1/(k+lexical_rank) + 1/(k+semantic_rank)`, which S04-AC-47 now legitimately changes for the three fine-location content queries | updated in T3 (exact per-mode expectation, never weakened) |
| `tests/integration/test_search_pipelines.py`, `test_access_control.py` | store-level / scope-level, never call fusion | none |
| `tests/integration/test_search_planted.py` | not run during planning (it writes search records into the e2e DB); its assertions are set membership ("an expected contact is among results"), not order | run in T3; update only if a planted descriptive case's expected contact was lexical-only (not expected, see T3 gotchas) |
| `uv run hcs eval --modes lexical,semantic,hybrid --gate` (fake, `hcs_fake`, `HCS_TODAY=2026-06-01`) | `gate PASS (12 rules)`, exit 0; name and typo cells identical to `data/eval_report.json`; location_only hybrid 0.9688/0.5536/0.6299 -> 1.0000/0.6063/0.7022; descriptive hybrid 1.0000/0.6019/0.6994 -> 1.0000/0.9129/0.9346 (recall@10 / MRR / nDCG@10), matching the ADR-003 amendment evidence table | checked in T3 |

Files that reference fused results but were confirmed unaffected (grep for `lexical_rank`, `rrf`,
`.score`, `POOL_QUERY`, `Lakeview`): `tests/unit/query/{test_fusion,test_service_hybrid,
test_service_modes,test_service_record,test_service_scope,test_service_degraded,
test_service_routing,test_fakes_search,test_filters}.py`, `tests/unit/api/test_search_route.py`,
`tests/unit/eval/{test_modes,test_runner,test_bootstrap_eval}.py`,
`tests/unit/adapters/test_search_store.py`. Many of them use "house with a pool near Lakeview
Drive", which is a content query with a fine location (S04-AC-47 applies), but in the scenario
every geo-list contact is also in the semantic list, so their assertions still hold. They are
not edited.

### P04c-T1: Pure fusion-mode choice and set-aware RRF (domain)
- Action: in `src/contact_search/domain/fusion.py` (domain, ARCH-01, ADR-003 amendment):
  - `type LexicalFusion = Literal["positional", "set", "ignored"]`.
  - `has_content_beyond_place(parsed: ParsedQuery) -> bool`: true iff
    `parsed.property.type is not None or parsed.property.beds is not None or
    parsed.property.features or parsed.intent is not None or parsed.timeframe is not None`.
    `beds == 0` counts as content (it is "not null"). `name_fragment`, `location_text` and
    `semantic_text` never count.
  - `is_place_only_lexical(lexical: LexicalQuery | None) -> bool`: true iff `lexical is not
    None` and its only `should` clause is the fine-location circle: `near is not None` and
    `name_text`, `email`, `phone` are all `None`. `coarse` is ignored: it is a
    `compound.filter`, not a `should` clause (see `adapters/mongo/pipelines.py`), so it does not
    change the constant score.
  - `choose_lexical_fusion(parsed: ParsedQuery, lexical: LexicalQuery | None) -> LexicalFusion`:
    `"positional"` unless `is_place_only_lexical(lexical)`; then `"ignored"` if
    `has_content_beyond_place(parsed)` else `"set"`. Exactly these two parameters: no query
    class, no golden row, no hit scores (S04-AC-49, P7).
  - Extend `rrf(lexical, semantic, *, k, limit=RESULT_CAP, lexical_fusion: LexicalFusion =
    "positional")`:
    - `"positional"`: today's behaviour byte for byte (S04-AC-24). The default keeps the
      baseline call site and `_semantic_only` unchanged.
    - `"set"`: the lexical term is `1 / (k + 1)` for every lexical member (S04-AC-48).
    - `"ignored"`: the candidate set is the semantic list only; the score is `1 / (k +
      semantic rank)` (S04-AC-47).
    - In every mode `FusedEntry.lexical_rank` is the 1-based positional rank from `lexical`
      when the contact is in it, else `None` (S04-AC-49); `semantic_rank` as today. Sort by
      `(-score, contact_id)` and slice to `limit` after the mode is applied, so the 20-cap fills
      with semantic contacts under `"ignored"`. Keep the summation order lexical term first,
      then semantic term, starting from `0.0`, so tests can compare floats with `==`.
  - Update the module and `rrf` docstrings to cite S04-AC-47..S04-AC-49 and the ADR-003
    amendment. No new constants, no settings.
- Owned paths: `src/contact_search/domain/fusion.py`, `tests/unit/query/test_fusion.py`
- Depends-on: none
- Skills: python-architecture
- Acceptance:
  - S04-AC-47: `test_s04_ac47_ignored_lexical_worked_example`: k=60, lexical `[A, B, C]`,
    semantic `[C, D]`, `lexical_fusion="ignored"` gives `[C, D]` with scores `1/61`, `1/62`;
    C has `lexical_rank` 3 and `semantic_rank` 1; D has `lexical_rank` None, `semantic_rank`
    2; A and B absent. `test_s04_ac47_ignored_cap_fills_with_semantic`: 25 lexical-only ids
    plus 25 semantic ids returns 20 entries, all with a `semantic_rank`.
  - S04-AC-48: `test_s04_ac48_set_lexical_worked_example`: same lists, `"set"` gives order
    `[C, A, B, D]`, scores `1/61 + 1/61`, `1/61`, `1/61`, `1/62`; reported `lexical_rank` 1, 2,
    3 for A, B, C. `test_s04_ac48_k_changes_scores`: k=10 gives `1/11 + 1/11`, `1/11`, `1/11`,
    `1/12`.
  - S04-AC-49 / S04-AC-24: `test_s04_ac49_positional_default_unchanged`: same lists with the
    default (and with explicit `"positional"`) give C `1/63 + 1/61`, A `1/61`, B `1/62`, D
    `1/62` (Contracts worked-example row 3); the existing `test_ac06_*` / `test_s04_ac24_*`
    tests stay untouched and green.
  - S04-AC-49: `test_s04_ac49_content_predicate_fields`: parametrised over
    `ParsedQuery(property=ParsedProperty(type="house"))`, `beds=0`, `features=("pool",)`,
    `intent="seller"`, `timeframe=DateRange(...)` -> true each; `ParsedQuery()`,
    `ParsedQuery(name_fragment="x", location_text="Lakeview Drive", semantic_text="y")` ->
    false.
  - S04-AC-49: `test_s04_ac49_place_only_predicate`: `LexicalQuery(near=circle)` true;
    `near=circle, coarse=LocationFilter(field="zip", ...)` true; adding `name_text`, `email`
    or `phone` false; `near=None` false; `None` false.
  - S04-AC-49: `test_s04_ac49_choose_mode_matrix`: (place-only, content) -> `"ignored"`;
    (place-only, no content) -> `"set"`; (name fragment + near, content) -> `"positional"`;
    (None, anything) -> `"positional"`.
  - S04-AC-49: `test_s04_ac49_choice_reads_parse_and_clauses_only`:
    `list(inspect.signature(choose_lexical_fusion).parameters) == ["parsed", "lexical"]`, and
    the annotations are `ParsedQuery` and `LexicalQuery | None` (no `QueryClass`, no golden
    row type).
- Test command: `uv run pytest -q tests/unit/query/test_fusion.py -k "test_ac06_ or test_s04_ac24_ or test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_"`
- Known gotchas:
  - Domain stays pure (ARCH-01): import `LexicalQuery`, `ParsedQuery` from
    `contact_search.domain.models` only; nothing from `query`, `adapters`, `bootstrap`,
    `config` or `ports`. `uv run lint-imports` must stay green.
  - Do not round scores ("raw floats, never rounded", existing docstring). `1/61 + 1/61 ==
    2/61` holds exactly in IEEE doubles; still write expectations in the implementation's
    summation order.
  - The rule never inspects hit scores ("constant score" is a property of the clause shape,
    not something to detect from the data).
  - Ties keep `contact_id` ascending; never `hash()`.
  - mypy strict: `LexicalFusion` is a PEP 695 `type` alias, as `Mode` in `query/service.py`.

### P04c-T2: Hybrid call site and service-level tests
- Action: in `src/contact_search/query/service.py` (application, ARCH-03):
  - import `LexicalFusion` and `choose_lexical_fusion` from `domain.fusion`;
  - `_fuse(..., lexical_fusion: LexicalFusion = "positional")` passes it through to `rrf`;
  - `_hybrid` calls `self._fuse(outcome, lex_hits, search_id, query_class,
    lexical_fusion=choose_lexical_fusion(outcome.parsed, outcome.lexical_spec))`.
    `outcome.parsed` is the validated, unrelaxed parse and `outcome.lexical_spec` is
    `plan.lexical`, the built (never relaxed) lexical query (S04-AC-23, spec edge case line
    618).
  - Leave `_baseline` (`rrf(lexical_ranking(hits), [], k=...)`), `_degraded` and
    `_semantic_only` exactly as they are: they use the positional default (S04-AC-49: baseline,
    degraded, flag off, eval lexical mode). No change to `_record`, routing, the trace, or
    `SearchResult` construction: `lexical_rank=e.lexical_rank` is already positional.
- Owned paths: `src/contact_search/query/service.py`,
  `tests/unit/query/test_service_hybrid.py`
- Depends-on: P04c-T1
- Skills: python-architecture, security
- Acceptance (all via `build_harness` from `tests/fakes/search/app.py`, no fake edits needed:
  it already takes `parse_script`, `store_kwargs={"lexical_script": ..., "vector_script": ...}`
  and QuerySettings overrides such as `rrf_k`, `semantic_enabled`). Shared fixture inside the
  test module: A, B, C, D = `scn.DANA, scn.LEE, scn.MARIA, scn.PRIYA` (`c_a01 < c_a02 < c_a03 <
  c_a05`, all visible to `scn.LEAD_A`, so they hydrate); `lexical_script` returns
  `LexicalHit`s for A, B, C with the same score (e.g. 1.0); `vector_script` returns one
  `VectorHit` linked (confidence 1.0) to C with score 0.9 and one linked to D with score 0.8,
  on every call (relaxation calls return the same list, so the semantic list is `[C, D]`
  regardless of relaxations). Parse raw base: `{"location_text": "Lakeview Drive",
  "semantic_text": "..."}` (the fake gazetteer resolves "Lakeview Drive" to a fine point, so
  the hybrid lexical query has `near` set and `name_text` None).
  - S04-AC-47: `test_s04_ac47_content_drops_geo_list`: with `rrf_k=60` and
    `"property": {"features": ["pool"]}`, `search()` returns contact ids `[C, D]`, scores
    `1/61`, `1/62`; C `lexical_rank` 3, `semantic_rank` 1; A and B absent; exactly one
    `lexical_search` call was made. Parametrised repeat with each of `{"property": {"type":
    "house"}}`, `{"property": {"beds": 0}}`, `{"intent": "seller"}`, `{"timeframe": {"from":
    "2026-03-01", "to": "2026-05-31"}}` alone gives the same ids, scores and ranks.
  - S04-AC-48: `test_s04_ac48_place_only_set`: parse with only the location gives ids `[C,
    A, B, D]`, scores `1/61 + 1/61`, `1/61`, `1/61`, `1/62`, reported `lexical_rank` 1, 2, 3 for
    A, B, C and `semantic_rank` 1, 2 for C, D; evidence present only on C and D (S04-AC-27
    unchanged).
  - S04-AC-49: `test_s04_ac49_name_fragment_positional`: base parse plus `"name_fragment":
    "Dana"` (lexical script ignores the fragment and still returns A, B, C) gives C `1/63 +
    1/61`, A `1/61`, B `1/62`, D `1/62`, order `[C, A, B, D]` by `(-score, id)`.
  - S04-AC-49: `test_s04_ac49_dropped_content_is_place_only`: base parse plus `"intent":
    "landlord"` (not in the enum, dropped by `validate_parsed_query`) gives the S04-AC-48
    result exactly.
  - S04-AC-49: `test_s04_ac49_baseline_and_flag_off_unchanged`: (a) with
    `semantic_enabled=False`, the content query from S04-AC-47 returns the baseline response
    (positional scores `1/61`, `1/62`, `1/63` over the lexical script's list, no
    `semantic_rank`, no evidence) and equals `_baseline` output computed with `rrf(...,
    lexical_fusion="positional")`; (b) a name-class query ("Pedersen") returns positional
    lexical scores; (c) a scripted parse exception (degraded) returns the baseline with
    `degraded` true and positional scores.
  - S04-AC-49: `test_s04_ac49_choice_spy_receives_parse_and_clauses`: monkeypatch
    `contact_search.query.service.choose_lexical_fusion` with a recording wrapper; one hybrid
    content search records exactly one call whose args are `(ParsedQuery, LexicalQuery)` and
    no other value (no `QueryClass` string, no golden row); the name-class, flag-off and
    degraded searches record zero calls.
  - S04-AC-45 still holds: `test_s04_ac45_same_input_same_response` (existing,
    `tests/unit/query/test_service_modes.py`) stays green unchanged.
- Test command: `uv run pytest -q tests/unit/query -k "test_s04_ac45_ or test_s04_ac46_ or test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_ or test_ac06_ or test_s04_ac24_"`
- Known gotchas:
  - Read the decision inputs from `SemanticOutcome` (`parsed`, `lexical_spec`), never from
    `_filter_trace` (that trace shows the relaxed vector location, e.g. `geohash5` after
    `widen_geohash5`) and never from `query_class`.
  - Relaxation never touches the lexical clauses (S04-AC-23), so S04-AC-47/48 apply even after
    `drop_timeframe` / `drop_features`; the existing
    `test_s04_ac12_budget_with_three_relaxations` must stay green.
  - Lexical baseline (D9, P1-LEX): `_baseline` keeps calling `rrf` with the default; it must
    not import or await anything new.
  - `names` for results still come from `lex_hits` and hydrated refs; under `"ignored"` every
    returned contact is semantic, so it is hydrated and named.
  - Scope (SEC-P2) is untouched: every store call still carries `scope_from_auth`; the
    scripted lexical/vector fakes must still be called with that scope (existing
    `test_ac03_every_store_call_carries_auth_scope` stays green).
  - Do not edit `tests/fakes/search/**` (P04a-owned, not in this phase); the existing script
    hooks are sufficient.

### P04c-T3: Integration expectation update, planted run and eval gate
- Action:
  - In `tests/integration/test_search_end_to_end.py`, update
    `test_ac06_contacts_only_in_rrf_order`, the only test the rule legitimately breaks (it
    recomputes every score positionally):
    - add a module constant `FUSION: dict[str, LexicalFusion]` giving the expected mode of
      every query in `QUERIES`, derived from the S04-AC-47..49 rule and the heuristic parse
      (verified while planning): `"house with a pool on Lakeview Drive"` -> `"ignored"`,
      `"house with a pool on Lakeview Drive last spring"` -> `"ignored"`, `"Maria asked about
      a house with a garden near Lakeview"` -> `"ignored"` (the heuristic parse has no name
      fragment here), `"condo with a garage in 78734"` -> `"positional"` (lexical skipped,
      S04-AC-10), `"Pedersn"` -> `"positional"` (baseline);
    - extend `QUERIES` with `"Dana Pedersen house with a pool near Lakeview Drive"`
      (`"positional"`, both lists non-empty, so AC-6 keeps a positional two-list case on real
      Atlas) and `"who do we know near Lakeview Drive"` (`"set"`), so each mode is exercised
      end to end; `test_ac07_one_to_three_evidence_with_source_and_date` iterates the same
      tuple and gains coverage;
    - expected score per result: lexical term `1/(RRF_K + lexical_rank)` for `"positional"`,
      `1/(RRF_K + 1)` for `"set"`, `0` for `"ignored"`; plus semantic term `1/(RRF_K +
      semantic_rank)`; still asserted with `==`;
    - for `"ignored"` queries additionally assert every result has a `semantic_rank`
      (S04-AC-47: only semantic contacts returned);
    - rank contiguity: `semantic_rank` always `1..n`; `lexical_rank` `1..n` for
      `"positional"` and `"set"`; for `"ignored"` the returned lexical ranks are distinct and
      within `1..50` (a dropped geo-only contact leaves a gap by design, S04-AC-47 worked
      example "C: lexical 3"). Keep `assert fused_both > 0`, the uniqueness, contact-only and
      `(-score, contact_id)` order assertions unchanged.
    - Planning prototype result for the updated test on atlas-local: 5 passed, `fused_both ==
      24`.
  - Run `tests/integration/test_search_planted.py` unchanged. Its assertions are set
    membership; update it only if a failure is proven to come from S04-AC-47 dropping a
    lexical-only expected contact, and then record it under Open questions rather than
    loosening the assertion (P7: never change planted cases or expectations to pass).
  - Run the fake eval gate and compare against the committed report without overwriting it
    (see Open questions #3).
- Owned paths: `tests/integration/test_search_end_to_end.py`
- Depends-on: P04c-T2
- Skills: python-architecture, mongodb-atlas-search
- Acceptance:
  - AC-6, S04-AC-47, S04-AC-48, S04-AC-49 (integration): `test_ac06_contacts_only_in_rrf_order`
    passes with exact per-mode scores on atlas-local; the other end-to-end tests pass unchanged.
  - AC-3, AC-7, S04-AC-7, S04-AC-19, S04-AC-26 (planted): all
    `tests/integration/test_search_planted.py` tests pass unchanged.
  - S04-AC-49 (eval): `hcs eval --modes lexical,semantic,hybrid --gate` on the fake provider
    exits 0 with `gate PASS`; the `name` and `typo` cells (all three modes) equal those in
    `data/eval_report.json`; location_only and descriptive hybrid are at least the previous
    values (planning run: 1.0000/0.6063/0.7022 and 1.0000/0.9129/0.9346); safety violations 0.
  - S05-AC-15 (eval marker): `uv run pytest -q -m eval tests/eval` passes.
- Test command:
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_search_end_to_end.py tests/integration/test_search_planted.py`
  - `docker compose up -d --wait && uv run pytest -q -m integration`
  - `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_report_p04c.json"`
  - `uv run python -c 'import json,os,sys; a={(c["class"],c["mode"]):c for c in json.load(open("data/eval_report.json"))["cells"]}; b={(c["class"],c["mode"]):c for c in json.load(open(os.path.join(os.environ.get("TMPDIR","/tmp"),"eval_report_p04c.json")))["cells"]}; bad=[k for k in a if k[0] in ("name","typo") and a[k]!=b[k]]; print("name/typo unchanged" if not bad else bad); sys.exit(1 if bad else 0)'`
  - `docker compose up -d --wait && uv run pytest -q -m eval tests/eval`
- Known gotchas:
  - The e2e DB `hcs_fake` must be seeded and ingested first (Makefile `e2e` order: synth,
    indexes apply --wait, seed contacts, ingest --all, indexes wait). The planted tests fail,
    never skip, on an empty DB.
  - mongot lags writes: `test_search_end_to_end.py`'s module fixture already calls
    `wait_until_searchable`; keep it.
  - `test_search_end_to_end.py` uses an isolated per-module DB that is dropped at teardown;
    the planted tests and the eval run read `hcs_fake` (planted searches write search records
    there, as they always have).
  - Import `LexicalFusion` from `contact_search.domain.fusion` in the integration test for the
    `FUSION` annotation; do not import `choose_lexical_fusion` to compute the expectation (that
    would make the test tautological); the table is the independent oracle.
  - Never edit `eval/golden_hand.jsonl`, `data/manifest.json` (planted cases) or metric code
    (P7). Never write `--out data/eval_report.json` from this phase.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S04-AC-24 (amended: defers to 47/48 for place-only lists; positional otherwise) | P04c-T1, P04c-T2 | `test_s04_ac24_*` (existing, unchanged), `test_s04_ac49_positional_default_unchanged`, `test_s04_ac49_name_fragment_positional` | hermetic |
| S04-AC-47 | P04c-T1, P04c-T2, P04c-T3 | `test_s04_ac47_*`; integration `test_ac06_contacts_only_in_rrf_order` ("ignored" rows) | hermetic; integration |
| S04-AC-48 | P04c-T1, P04c-T2, P04c-T3 | `test_s04_ac48_*`; integration `test_ac06_contacts_only_in_rrf_order` ("set" row) | hermetic; integration |
| S04-AC-49 | P04c-T1, P04c-T2, P04c-T3 | `test_s04_ac49_*`; eval gate name/typo comparison | hermetic; eval |
| AC-6 (unchanged wording, regression) | P04c-T3 | `test_ac06_*` | hermetic; integration |
| S04-AC-45 (regression) | P04c-T2 | `test_s04_ac45_*` (existing) | hermetic |
| AC-3, AC-7, S04-AC-7, S04-AC-19, S04-AC-26 (regression on planted data) | P04c-T3 | `tests/integration/test_search_planted.py` (existing) | integration |
| S05-AC-15 (regression, gate) | P04c-T3 | `test_s05_ac15_e2e_gate_exits_zero` (existing) | eval |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | Phase id `P04c` is not in the BLUEPRINT DAG / owned-path table (it lists P04a and P04b only). | Treat P04c as a maintenance phase after wave 3 whose owned paths are a strict subset of P04a (`domain/fusion`, `query/**`, `tests/unit/query`) and P04b (`tests/integration/test_search_*`). No BLUEPRINT edit by this plan; a docs owner may add a P04c row or footnote. | None on code; ownership checks pass against the P04a/P04b rows. |
| 2 | Plan file name `plans/PLAN-SPEC-04-fusion.md` differs from the `PLAN-SPEC-NN.md` convention; `plans/PLAN-SPEC-04.md` already exists for P04a/P04b. | Keep the caller-assigned name; it is an addendum to PLAN-SPEC-04. The `implement` skill takes it by path. | None. |
| 3 | `data/eval_report.json` is the committed previous report; refreshing it is outside P04c's owned paths (P05 runtime output). | Do not overwrite it in P04c; write the gate run to `$TMPDIR` and compare name/typo cells. Refresh it (`uv run hcs eval --modes lexical,semantic,hybrid --gate`) in a separate, user-approved step. | The committed report shows pre-amendment hybrid numbers until refreshed. |
| 4 | The ADR-003 amendment caveat requires re-running the gate on both providers after implementation; the OpenAI run needs a key and network and is not hermetic. | DoD covers the fake provider only. The user runs `HCS_MODEL_PROVIDER=openai uv run hcs eval --modes lexical,semantic,hybrid --gate --out <path>` manually and records the result. | Release gate on OpenAI stays open until that run. |
| 5 | The caller's owned paths name `tests/unit/domain/test_fusion*.py`; no `tests/unit/domain/` exists and the BLUEPRINT puts fusion unit tests under `tests/unit/query`. | Use the existing `tests/unit/query/test_fusion.py`; put service-level tests in the existing `tests/unit/query/test_service_hybrid.py` (no new test file). | None. |
| 6 | A hybrid `LexicalQuery` may carry both `near` and `coarse` (`_hybrid_lexical` sets `coarse` from `location.lexical_equality`). | `coarse` is a `compound.filter`, not a `should` clause, so it does not stop the list being place-only (spec: "fine-location `geoWithin` clause as its only `should` clause"). Pinned in `test_s04_ac49_place_only_predicate`. | If the spec owner reads it otherwise, flip one predicate and one test row. |
| 7 | Change requests to PLAN-00. | None: no new setting (`rrf_k` already exists), port, dependency, CLI subcommand or fixture. | None. |

## Definition of done
- [ ] uv run ruff check src/contact_search/domain/fusion.py src/contact_search/query/service.py tests/unit/query/test_fusion.py tests/unit/query/test_service_hybrid.py tests/integration/test_search_end_to_end.py
- [ ] uv run ruff format --check src/contact_search/domain/fusion.py src/contact_search/query/service.py tests/unit/query/test_fusion.py tests/unit/query/test_service_hybrid.py tests/integration/test_search_end_to_end.py
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval"
- [ ] docker compose up -d --wait && uv run pytest -q -m integration
- [ ] HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01 uv run hcs eval --modes lexical,semantic,hybrid --gate --out "${TMPDIR:-/tmp}/eval_report_p04c.json" exits 0, and the name/typo comparison command in P04c-T3 prints "name/typo unchanged"
- [ ] docker compose up -d --wait && uv run pytest -q -m eval tests/eval
- [ ] uv run pytest --collect-only -q -k "test_s04_ac47_ or test_s04_ac48_ or test_s04_ac49_" lists tests in both tests/unit/query/test_fusion.py and tests/unit/query/test_service_hybrid.py
- [ ] No file changed outside the owned paths (in particular not `tests/fakes/**`, `data/**`, `eval/**`, specs, ADRs, docs)
