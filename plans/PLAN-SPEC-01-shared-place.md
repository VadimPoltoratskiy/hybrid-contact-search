# PLAN-SPEC-01-shared-place: `shared_place` descriptive variant and the per-variant eval slice
Spec: specs/SPEC-01-synthetic-data.md (S01-AC-35, S01-AC-36, S01-AC-37, S01-AC-38; S01-AC-9,
S01-AC-13, S01-AC-32, S01-AC-33, S01-AC-34 as amended by Decision S01-Q14; Contracts "Manifest"
`variant`, "Planted-case counts", "Shared-place descriptive cases"; edge cases lines 727-731) +
specs/SPEC-05-evaluation.md (S05-AC-29; Decision S05-Q14; Contracts "Planted rows derived from the
manifest" slice label, "JSON report" `slices`, "Standard output" slice table; open S05-Q15,
S05-Q16)
Phases: P01b, P05b
Execution mode: multi
Depends-on phases: P01 (P01b); P05 (P05b). Both landed. P01b and P05b do not depend on each other
and run in parallel in one maintenance wave after wave 3.

## Goal
SPEC-01 adds the `descriptive` variant `shared_place`: 6 cases per tenant whose street is also
named by the linked documents of at least 3 partially matching distractor contacts, plus a
neighbouring-street distractor in the same geohash5 cell and a different geohash6 cell, so
uniqueness holds only for the full attribute combination, never for the place alone (S01-AC-35,
S01-AC-36). The variant draws from its own seeded stream and only overwrites free background rows,
so every earlier artifact, row, case and expected answer stays byte-identical. Only the added
`planted_cases` entries and `planted_digest` change (S01-AC-37). If the variant cannot be built,
the run exits 1 (S01-AC-38). SPEC-05 adds an informational per-variant slice table
(`descriptive/shared_place` against `descriptive/other`) for every mode. Class cells, metric
definitions and gate rules stay unchanged (S05-AC-29).

User approval: the relayed user request "go ahead with options 2 and 1". This plan is option 2
(SPEC-01 Decision S01-Q14, SPEC-05 Decision S05-Q14). `eval/golden_hand.jsonl` is not modified
by this plan (see Open questions #1).

Layer map (python-architecture skill):

| Concern | File | Layer / rule |
|---|---|---|
| Variant stage: street, target and distractor choice; row overwrite; cases | `synth/plant_shared_place.py` (new) | synth, ARCH-07 (stdlib, pyarrow and rapidfuzz only; no `domain`, `ports` or `adapters` import) |
| New query and row templates | `synth/lists.py` (new tuples only) | synth, ARCH-07 |
| Stage wiring, S01-AC-38 error mapping | `synth/generate.py` | synth, ARCH-07 |
| Batch-2 selection ignores the variant; batch-2 change targets | `synth/batches.py` | synth, ARCH-07 |
| One "linked documents carry attribute X" definition; checks for S01-AC-9/13/35/36/37 | `synth/invariants.py` | synth, ARCH-07 |
| Slice label from the manifest `variant` | `eval/golden.py` | eval, ARCH-08 (pure; no adapter import) |
| Slice aggregation (same code path as class cells) | `eval/runner.py` | eval, ARCH-08 |
| `slices` JSON member and the stdout slice table | `eval/report.py` | eval, ARCH-08 |

### Impact survey (done while planning, read-only, on the current tree)
| Item | Measured | Consequence for this plan |
|---|---|---|
| Hermetic suite `uv run pytest -q -m "not integration and not eval"` | 1140 passed, 219 deselected (27 s) | baseline for both phases |
| Seed-42 planted cases | 66 (12 `descriptive`, 2 tenants); `planted_digest` `sha256:430d2703d130df72…`; eval planted fingerprint `81ffcefe577175f3…` = golden meta `planted_sha256` | after P01b: 78 cases, both values change |
| Seed-42 artifact SHA-256 prefixes, batch 1 | contacts.jsonl `308f951c304d7632`, gazetteer.json `f96d58207ca4056e`, users.json `bf820892c4341fb4`, manifest.json `b40ea7e0c5315b56`, call_summaries `94034d5155b087b4`, crm_activity `82424b21f72ee826`, email_log `1f8136969ade9312`, listing_descriptions `d4ade1433496778d`, open_house_signins `fea93089ae84361e`, showing_notes `c74bfa82980ecc49` | P01b-T1 pins full values and per-row digests; cross-check against these prefixes |
| Seed-42 artifact SHA-256 prefixes, batch 2 | contacts/gazetteer/users as batch 1; manifest.json `4296f8812c908558`, call_summaries `0027132af76f6245`, crm_activity `477731abcd680b83`, email_log `06d9b58dc23fb809`, listing_descriptions `e3f31ad0e6801b59`, open_house_signins `daee58cf33ce85a2`, showing_notes `b79df6b35490812c` | same |
| Seed-42 gazetteer | 96 streets in 36 geohash5 cells; every street has a geohash5 sibling; 64 streets are no planted place, 52 of them have a non-planted geohash5 sibling | a neighbouring street exists for every case at seed 42 (S01-AC-36) |
| Free background rows per tenant at seed 42, after removing batch-2 picks and rows linked to non-variant expected contacts | brk_001: showing_notes keyed 86, crm_activity 221, listing_descriptions 42; brk_002: 91 / 212 / 38 | ample for 6 cases × (2-3 target rows + 4 distractors × 1-2 rows) |
| Eligible contacts (in no non-variant `expected_contact_ids`) at seed 42, brk_001 | 117, of them 104 with exactly one agent | ample for 6 targets + 24 distractors per tenant |
| `batches.apply_batch2` | candidate pool = rows not in `manifest_doc_ids()`; background streets exclude places of `descriptive`/`no_name`/`possible_new_lead` cases | unchanged, new `shared_place` doc ids and places would change the batch-2 picks and new rows. P01b-T2 computes both sets from the cases outside the variant |
| `invariants._covers` | aggregates all linked non-corrupt rows of a contact: words of every text column (crm payload JSON included, so `preferences.features` counts), `N-bed`, seller listings' structured columns; intent `seller` holds for any listing the contact sells | distractor "lacks feature X" and "other intent" must hold over the contact's background rows too. The generator checks candidates with the same definition (P01b-T2) |
| `tests/unit/eval/test_golden_seed42.py::test_s05_ac3_seed42_no_freeze_mismatch` (P05-owned, not edited) | passes now | **fails once P01b lands** (planted fingerprint ≠ golden meta). Blocked on S05-Q15 (Open questions #1) |
| `tests/eval/**` and `hcs eval --gate` | pass now | exit 3 (S05-AC-3) once P01b lands, until S05-Q15 is resolved |
| `tests/integration/test_search_planted.py::test_ac07_planted_descriptive_evidence` (P04b-owned) | iterates every `kind == "descriptive"` case | will include the 12 `shared_place` cases after a re-ingest; may fail with the fakes (Open questions #4) |

## Phase P01b: synth `shared_place` variant (maintenance wave, after wave 3; parallel with P05b)
Owned paths (inside the BLUEPRINT row "P01 synth": `synth/**, tests/unit/synth`):
- `src/contact_search/synth/**`, concretely:
  - `src/contact_search/synth/plant_shared_place.py` (new)
  - `src/contact_search/synth/lists.py`
  - `src/contact_search/synth/generate.py`
  - `src/contact_search/synth/batches.py`
  - `src/contact_search/synth/invariants.py`
  - `src/contact_search/synth/model.py` (only if a constant such as `SHARED_PLACE_VARIANT` is
    added; no dataclass field change)
- `tests/unit/synth/**`, concretely:
  - `tests/unit/synth/baseline_seed42.json` (new, reference data, T1)
  - `tests/unit/synth/capture_baseline.py` (new, T1; not collected: no `test_` prefix)
  - `tests/unit/synth/seed42_check.py` (new, T6; not collected)
  - `tests/unit/synth/test_shared_place.py` (new)
  - `tests/unit/synth/test_planted_cases.py`, `tests/unit/synth/test_artifacts.py` (count
    updates and mutations)

`src/contact_search/synth/__init__.py` stays empty. Not edited: `src/contact_search/bootstrap/synth.py`
(the summary already prints `planted_cases=` and `planted_digest=` from `RunSummary`),
`render.py`, `writer.py` and `schemas.py` (unless a task proves a need; report it first).

Concurrent phases in this wave: **P05b**: `src/contact_search/eval/**`, `tests/unit/eval/**`,
`tests/eval/**`. P01b never touches them.

### P01b-T1: Record the pre-variant reference data (before any `src` edit)
- Action: write `tests/unit/synth/capture_baseline.py`. It runs the **current, unmodified**
  generator (`generate.generate(Params(seed=42, today=2026-06-01, batch=b, query_max_len=300))`
  plus `render.render`) for b = 1 and 2, and writes `tests/unit/synth/baseline_seed42.json`. It
  refuses to overwrite an existing file. Per batch the file holds:
  - `artifacts`: full SHA-256 of every rendered artifact name;
  - `rows`: `{doc_id: digest}` for every row of every table. The digest is the first 16 hex
    characters of SHA-256 over `json.dumps([[k, v] for k, v in row.columns.items()],
    default=<isoformat for date and datetime>, ensure_ascii=False)`, so column order counts;
  - `planted_cases`: `{case_id: sha256(canonical JSON of case.to_dict())}` (keys sorted, no
    whitespace);
  - `manifest_other`: SHA-256 of the canonical JSON of the manifest without `planted_cases` and
    `planted_digest`;
  - `row_counts`: the manifest `row_counts` value;
  - `planted_digest`.
  Run it once and keep both the script and the JSON. Add `test_s01_ac37_baseline_matches_current_generator`
  to `test_shared_place.py`. Until T3 it checks the current generator against the file. T3
  changes it to run with the variant stage disabled.
- Owned paths: `tests/unit/synth/capture_baseline.py`, `tests/unit/synth/baseline_seed42.json`,
  `tests/unit/synth/test_shared_place.py`
- Depends-on: none (must run first in P01b)
- Skills: python-architecture
- Acceptance: S01-AC-37 (reference data, Verification row: "reference data recorded from the
  generator before Decision S01-Q14"). The JSON artifact hashes start with the Impact-survey
  prefixes. The new test passes on the unmodified tree.
- Test command: `uv run python tests/unit/synth/capture_baseline.py && uv run pytest -q tests/unit/synth/test_shared_place.py -k s01_ac37_baseline`
- Known gotchas: capture before touching `src`, or the reference is worthless (P7). The file is
  about 0.3 MB. That is acceptable, and it avoids depending on `git` history. Use
  `--import-mode=importlib` imports (`from tests.unit.synth ...` works because
  `tests/unit/synth/__init__.py` exists). Datetimes must serialise with `isoformat()`, never
  `str()` of a naive value.

### P01b-T2: Batch-2 isolation and one shared attribute definition (no output change)
- Action:
  1. `batches.py`: in `apply_batch2`, compute `reserved` and `excluded` only from planted cases
     whose `variant != "shared_place"` (reservations unchanged). The candidate lists, `rng.sample`
     picks, new rows and `Ctx.open_streets` are then exactly those of the generator without the
     variant (S01-AC-37). Add `change_targets(ds: Dataset, params: Params) -> frozenset[str]`.
     It calls `apply_batch2(ds, params)` and returns the doc ids of every `batch_changes` entry
     whose change is not `new` or `corrupt`. That is one selection definition, never a copy of
     the sampling logic. It reads no `params.batch` (S01-AC-26).
  2. `invariants.py`: extract the body of `_covers` into public, pure helpers over the existing
     index:
     - `AttributeProfile` (words, beds, seller listings, named place ids, built from a contact's
       non-corrupt linked rows exactly as `_covers` does today);
     - `profile_of(ix, contact_id)`;
     - predicates `has_type`, `has_beds`, `has_feature`, `has_intent`, `names_place`;
     - `covers(profile, attributes, entry)`.
     `_covers` becomes a call to them with the result unchanged. Rename `_Index` to `Index`
     (keep `_Index = Index` if tests import it), so the generator can build one over a frozen
     `Builder`. The generator then uses the checker's exact definition of "linked documents carry
     the attribute". The independent check is the system-side test oracle in
     `tests/unit/synth/test_planted_cases.py` (ARCH-07 note: sharing inside synth is allowed;
     sharing with the system is not).
- Owned paths: `src/contact_search/synth/batches.py`, `src/contact_search/synth/invariants.py`
- Depends-on: P01b-T1
- Skills: python-architecture
- Acceptance: S01-AC-37 (precondition), S01-AC-13 (definition unchanged). The full synth suite
  is green, `test_s01_ac37_baseline_matches_current_generator` still passes (no byte change),
  and `change_targets` of the seed-42 batch-1 dataset equals the non-new doc ids in the batch-2
  manifest `batch_changes`.
- Test command: `uv run pytest -q tests/unit/synth`
- Known gotchas: S01-AC-26: `generate_batch1` must still not read `params.batch`. Calling
  `apply_batch2(pre, params)` with batch-1 params is fine because it reads only `seed` and `today`.
  `synth/**` uses explicit `raise`, never `assert` (INSIGHTS synth 2026-11-29; S101 is not
  ignored). Keep `frozenset`/sorted iteration so nothing depends on `PYTHONHASHSEED`.

### P01b-T3: The `shared_place` stage
- Action:
  1. `lists.py`: add **new** tuples only. Never append to an existing tuple: existing code
     indexes `DESCRIPTIVE_QUERY_TEMPLATES` etc. with `% len(...)`, so appending would change
     existing queries. New tuples:
     - `SHARED_PLACE_QUERY_TEMPLATES`: slots `{verb} {beds} {type} {features} {place} {tf}`; each
       contains `{beds}-bed`; worded apart from every row template;
     - target row templates, or reuse of the existing `EVIDENCE_*` templates, which are already
       worded apart from queries;
     - distractor row templates with attribute subsets: street + type + beds + intent + other
       feature; street + features + beds + other type or verb; street + type + features + other
       beds; neighbour street + type + beds + features + verb.
     All of them use only controlled-vocabulary terms (`FEATURES`, `DESCRIPTIVE_TYPES`,
     `INTENT_VERBS`) and no person name.
  2. `plant_shared_place.py`: `build(b, geography, ctx, *, batch2_targets: frozenset[str]) -> None`.
     It runs per tenant with `rng = sub_rng(seed, f"shared_place:{tenant_id}")`, a label no other
     stage uses.
     - Free background rows: keys still in `b.free[(t, source)]` for `showing_notes` (only rows
       with a non-null `contact_id`, so the keyed/unkeyed share stays exact), `crm_activity` and
       `listing_descriptions`. Excluded are every doc id in `batch2_targets`, any manifest list
       (`expected_doc_ids`, `injection_rows`, `adversarial_rows`, `corrupt_rows`) and
       `b.reservations`, plus any row whose keys link to a contact in a non-variant
       `expected_contact_ids` (S01-AC-37). Iterate in key order, then choose with `rng`.
     - Case street: a gazetteer street (`st_…`) that is not a place of any planted case, not in
       the geohash6 ring9 of a non-variant `fine` place (for example a `neighbour_cell` point), and
       not in a non-variant `coarse` place's zip. Each case street is distinct within the tenant.
       Neighbour street: same geohash5 (synth `geo.encode(...,5)`), different geohash6, and
       under the same exclusions. It is never a case street of the tenant.
     - Target: a contact of the tenant with exactly one `agent_ids` entry, in no non-variant
       `expected_contact_ids`. Distractors: 4 per case (patterns below), eligible under the same
       rule. Agents may be any number. Targets and distractors are pairwise distinct across the
       tenant's 6 cases.
     - Attributes: type from `DESCRIPTIVE_TYPES`, beds 1-5, 1-2 sorted features, intent.
       Spread the intents like `plant_descriptive`, with at least one `seller`. Cases 2 and 5 of
       each tenant carry a timeframe phrase from `dates.feasible_phrases(today)`, and their evidence
       dates are drawn inside the window (`_evidence_date` logic). The variant stays
       `shared_place`.
     - Target rows: seller intent gives a listing row (`seller_contact_id`, `street_address` on
       the case street, structured type, beds and features) plus a keyed note. Other intents give
       a keyed note plus a `crm_activity` row. Every target row's `agent_id` is the target's
       single agent (S01-AC-34). `expected_doc_ids` = these rows.
     - Distractor rows: one or two per distractor, each keyed to the distractor
       (`contact_id`/`seller_contact_id`), `agent_id` from the distractor's `agent_ids`. Patterns
       per case: (A) same street + type + beds + intent, one case feature replaced by another
       feature; (B) same street + every feature + beds, other type or other intent; (C) same
       street + type + every feature + intent, other beds; (D) neighbour street + type + beds +
       every feature + intent, never the case street. Each candidate distractor is accepted only
       if `profile_of` after the overwrite still lacks the differing attribute over **all** its
       linked rows, background rows included. Otherwise take the next candidate from the stream.
     - Overwrite rules: keep the row's key, `tenant_id` and existing `internal_memo` canary (reuse
       it as the crm `payload.internal.memo`, so `b.canary` never advances). Draw a new
       `event_date` and `updated_at` with `dates.draw_batch1_updated_at`, which stays in the
       batch-1 window. For crm rows, set `event_type="note_added"`, `payload.address` = house
       number + street, and `payload.preferences.features` = exactly the row's intended features
       (or `[]`), never a random draw. Pop a random `listing_id`.
     - Verification before commit, per tenant: freeze, build `invariants.Index`, and check every
       shared case: exactly one contact `covers` the full combination (the target); at least 3
       non-target eligible contacts name the street; patterns A, B and D hold. Apply the same check
       to `batches.apply_batch2(frozen, params)`, whose new and `text_changed` rows could add a
       feature word. On failure, restore the tenant's touched rows and `free` lists and retry
       from the same stream (bounded, for example 25 attempts per case). Then raise
       `SharedPlaceInfeasible(code, detail)`, where code is one of `S01-AC-35`, `S01-AC-36` or
       `S01-AC-37` and detail names the tenant, case number and missing item. Never write text
       or tokens in it.
     - Cases: `cases.make_case(b, t, "descriptive", nn, query, [target], docs, variant="shared_place",
       place_id=street.place_id, attributes={...})`, where `nn` continues after the tenant's
       highest existing `descriptive` number (07..12 at seed 42).
  3. `generate.py`: in `generate_batch1`, after `plant_semantic.plant_coarse_evidence`, compute
     `targets = batches.change_targets(b.freeze(), params)`, then call
     `plant_shared_place.build(b, geography, ctx, batch2_targets=targets)`. `run` (and
     `generate`) turn `SharedPlaceInfeasible` into
     `SynthInvariantError([Violation("S01-AC-38", f"{code} {detail}")])` before any write, so
     `bootstrap/synth.py` exits 1 unchanged (S01-AC-30, S01-AC-38). Update the module and stage
     docstrings (diagram order: the variant is the last batch-1 stage).
  4. Update `test_s01_ac37_baseline_matches_current_generator` (T1) to
     `monkeypatch.setattr(plant_shared_place, "build", <no-op>)`. The disabled run must still
     equal the reference byte for byte.
- Owned paths: `src/contact_search/synth/plant_shared_place.py`, `src/contact_search/synth/lists.py`,
  `src/contact_search/synth/generate.py`, `src/contact_search/synth/model.py` (constant only),
  `tests/unit/synth/test_shared_place.py`
- Depends-on: P01b-T2
- Skills: python-architecture
- Acceptance: S01-AC-35, S01-AC-36, S01-AC-37, S01-AC-38 (construction). `generate(params(1))`
  and `generate(params(2))` at seed 42 pass `invariants.check` (the T4 checks included). The
  variant-disabled run equals `baseline_seed42.json`. `uv run hcs synth --seed 42` prints
  `planted_cases=78`.
- Test command: `uv run pytest -q tests/unit/synth -k "s01_ac35 or s01_ac36 or s01_ac37 or s01_ac38 or s01_ac30"`
- Known gotchas:
  - `make_case` appends to `b.planted_cases`, and `freeze` sorts by `case_id`. The new entries
    sort between `descriptive_06` and the next kind, so existing entries keep their content and
    relative order.
  - `injection_query` bases are chosen before this stage and must not change: never call
    `plant_injection_queries` again.
  - `take_slot` uses an arbitrary `rng`. Use only the variant's stream, and pick from a
    pre-filtered candidate list rather than calling `take_slot` on the unfiltered pool.
  - `make_payload` draws random `preferences.features` and an `address` on a random open
    street. Override both after the call, or build the payload directly.
  - The seller intent holds for any listing the contact sells (`_covers`). A pattern-B
    distractor with "other intent" for a seller case must sell no listing at all.
  - Background rows mention random features (`{feature}` templates) and random open streets, so
    always decide with `profile_of`, never from the rows just written.
  - The INSIGHTS synth note on all-blank sign-ins: this stage does not write sign-ins.
    Overwritten rows always keep a non-empty text column.
  - Determinism: sorted candidate lists, `sub_rng` only, and no set iteration order (A.10,
    S01-AC-25).

### P01b-T4: Runtime invariants for the variant (S01-AC-30 self-check)
- Action (`invariants.py`):
  - `_ac9`: `MIN_CASES["descriptive"]` still means "at least 6" for cases with
    `variant != "shared_place"` (at least 2 `timeframe`). Add: exactly 6 `descriptive` cases with
    variant `shared_place` per tenant (Contracts "Planted-case counts").
  - `_ac13`: check the evidence window whenever `attributes.timeframe_phrase` is a string
    (`timeframe` and `shared_place`). Existing behaviour for other cases is unchanged.
  - New `_ac35`: for each `shared_place` case, `place_id` is a street entry and is the place of no
    non-variant case. The target has exactly one agent and appears in no non-variant
    `expected_contact_ids`. The query names the street (name or alias, through `places_in`),
    contains no person-name token (reuse the S01-AC-22 name check) and passes the S01-AC-33 term
    check (already generic for `descriptive`).
  - New `_ac36`: over eligible non-target contacts of the tenant, at least 3 name the street,
    including at least one pattern A (type and intent, lacks a feature) and one pattern B (every
    feature, and either the case type is absent while another descriptive type is present, or the
    case intent is absent while another intent is present). At least one pattern D contact
    carries type, beds, features and intent, names a street with equal geohash5 and different
    geohash6, and does not name the case street.
  - New `_ac37`: no `shared_place` `expected_doc_ids` entry is in `batch_changes`, in any other
    case's `expected_doc_ids`, or in `injection_rows`, `adversarial_rows`, `corrupt_rows` or
    `reservations`. No row that names a `shared_place` street names a place of a non-variant case
    (`places_in`).
  - Register them in `check` in AC order. Update the module docstring range to
    "S01-AC-2..29 and 33..37" (S01-AC-38 is raised by the stage).
- Owned paths: `src/contact_search/synth/invariants.py`, `tests/unit/synth/test_artifacts.py`
  (add `MUTATIONS` entries for `S01-AC-35`, `S01-AC-36`, `S01-AC-37`)
- Depends-on: P01b-T3
- Skills: python-architecture
- Acceptance: S01-AC-9, S01-AC-13, S01-AC-35, S01-AC-36, S01-AC-37 (self-check). Seed-42 batch 1
  and batch 2 (with baseline) give `[]`. Each new mutation is detected. Example mutations: set a
  shared case's `expected_contact_ids` to a distractor; strip the street from every distractor
  row; add a shared expected doc id to `batch_changes`.
- Test command: `uv run pytest -q tests/unit/synth/test_artifacts.py -k "s01_ac30"`
- Known gotchas: `_case_replace(ds, "descriptive")` picks the first case by kind, which is
  `descriptive_01` (not the variant). The new mutations must select by `variant`. Violation
  details carry ids only, never text (module contract).

### P01b-T5: Hermetic tests for the variant (system-side oracle)
- Action: complete `tests/unit/synth/test_shared_place.py` and update
  `tests/unit/synth/test_planted_cases.py`. Tests use `tests/unit/synth/oracle.py` and `support.py`
  (system geohash, vocab and normalisation), never synth helpers, to recompute expectations
  (ARCH-07).
  - `test_s01_ac9_case_counts_and_fields`: `classes["descriptive"] >= 18`. Exactly 6
    `("descriptive", "shared_place")` per tenant, and at least 6 descriptive cases outside the
    variant with at least 2 `timeframe`.
  - `test_s01_ac35_six_cases_per_tenant_and_place_rules`: count; `place_id` starts with `st_` and
    is no non-variant case's place; target has one agent and is in no other case's expected ids;
    query names the street, has no name token (oracle names) and has the attribute terms; case ids
    continue the numbering (`_07`..`_12` at seed 42).
  - `test_s01_ac13_*` (the existing test covers all `descriptive` cases, so the variant is
    included automatically) plus `test_s01_ac35_unique_only_at_full_combination`: oracle
    `_covers` gives exactly the target; and `test_s01_ac35_place_alone_is_not_unique`: at least 4
    contacts of the tenant (target plus 3 or more) have linked rows naming the street.
  - `test_s01_ac35_timeframe_evidence_in_window`: for phrase-carrying cases, every expected doc's
    event date is inside `oracle.timeframe_window`.
  - `test_s01_ac36_distractor_patterns`: recompute patterns A, B and D (and the 3 or more count)
    from the tables with the system geohash (`domain.geohash`) for geohash5/geohash6. Each
    overwritten distractor row (from the T5 diff below) links by a contact key to a distractor,
    has `agent_id` in that distractor's `agent_ids`, and uses only vocab terms. No distractor is
    an expected contact of a non-variant case.
  - `test_s01_ac37_byte_identity_except_additions[batch1|batch2]`: against
    `baseline_seed42.json`:
    - `contacts.jsonl`, `gazetteer.json` and `users.json` SHA-256 equal;
    - same doc-id set and equal row digests except an "overwritten" set. Every overwritten doc
      id was free in the reference: not listed in any reference manifest list, reservation or
      `batch_changes`, and not linked to a reference expected contact. It kept its key, its
      `tenant_id` and an `updated_at` in the batch-1 window;
    - every overwritten row is linked to a shared target or distractor;
    - every reference `planted_cases` digest is unchanged;
    - `manifest_other` and `row_counts` are equal;
    - the only new case ids are the 12 `shared_place` ones;
    - `planted_digest` differs and equals the recomputed digest.
  - `test_s01_ac37_variant_stream_is_isolated`: re-seeding the variant label (monkeypatch
    `plant_shared_place` to use another label) changes only shared rows and cases, not any
    reference digest.
  - `test_s01_ac37_batch2_never_touches_variant_rows`: no shared expected doc id and no
    overwritten row is in batch-2 `batch_changes`. Shared cases are identical in both batches.
  - `test_s01_ac25_*` (existing, subprocess) stays green. Add
    `test_s01_ac37_deterministic_across_seeds[42,43,7]`: two in-process runs are equal and
    `invariants.check` is `[]` for both batches. This covers feasibility beyond seed 42.
  - `test_s01_ac38_no_free_rows_exits_1_and_keeps_previous_set` and
    `test_s01_ac38_no_neighbour_street_exits_1_and_keeps_previous_set`: write a seed-42 set with
    `cli.main(["synth", "--seed", "42"])` into a tmp `HCS_DATA_DIR`, then monkeypatch the stage's
    candidate seams (`plant_shared_place.free_rows` returning `[]`, and
    `plant_shared_place.neighbour_streets` returning `[]`). The next run exits 1, stderr names
    `S01-AC-38`, and every artifact is byte-identical to before (reuse the S01-AC-30 test helpers).
- Owned paths: `tests/unit/synth/test_shared_place.py`, `tests/unit/synth/test_planted_cases.py`,
  `tests/unit/synth/support.py` (helpers only, if needed)
- Depends-on: P01b-T4
- Skills: python-architecture
- Acceptance: S01-AC-9, S01-AC-13, S01-AC-25, S01-AC-35, S01-AC-36, S01-AC-37, S01-AC-38. The
  named tests exist and pass. `uv run pytest --collect-only -q -k "s01_ac35 or s01_ac36 or s01_ac37 or s01_ac38"`
  lists at least one test each.
- Test command: `uv run pytest -q tests/unit/synth -k "s01_ac9 or s01_ac13 or s01_ac25 or s01_ac35 or s01_ac36 or s01_ac37 or s01_ac38"`
- Known gotchas: session fixtures `ds_b1`/`ds_b2` are shared, so never mutate them. Use
  `dataclasses.replace`. The INSIGHTS foundation note on capturing `cli.main` output from
  module or session scope applies, as do the `chdir` and `HCS_*` scrubbing pattern of
  `tests/unit/eval/test_golden_seed42.py` (no developer `.env` read, TEST-01). Seeds 43 and 7
  add about 4 s.

### P01b-T6: Seed-42 synth into a scratch `HCS_DATA_DIR` and full regression
- Action: add `tests/unit/synth/seed42_check.py` with `main(data_dir: str) -> int`, runnable as
  a script. It loads `manifest.json` and the tables from `data_dir` and asserts:
  - `planted_cases` = 78 and 39 per tenant, of them 6 `shared_place` per tenant;
  - every reference case id is present with an unchanged canonical digest (from
    `baseline_seed42.json`);
  - `row_counts`, the `manifest_other` digest and the contacts, gazetteer and users digests equal
    the reference;
  - `planted_digest` differs from the reference value.
  It prints `planted_cases=…`, `planted_digest=…` and the SPEC-05 planted fingerprint, computed
  with its own copy of the SPEC-05 canonical-JSON rule (no import of `contact_search.eval`), for
  the S05-Q15 decision. Exit 0 on success, 1 with the failing item. Wrap it in
  `test_s01_ac37_cli_seed42_scratch_run`, which runs the CLI into `tmp_path` with the
  `test_golden_seed42.py` env pattern. Then run the regression commands below.
- Owned paths: `tests/unit/synth/seed42_check.py`, `tests/unit/synth/test_shared_place.py`
- Depends-on: P01b-T5
- Skills: python-architecture
- Acceptance: S01-AC-32 (counts and digest), S01-AC-37 (pre-existing case ids and expected
  answers unchanged). Manual scratch run below prints `planted_cases=78` and the checker exits 0.
  Hermetic suite: everything passes except the single expected failure
  `tests/unit/eval/test_golden_seed42.py::test_s05_ac3_seed42_no_freeze_mismatch` (Open
  questions #1). Report it with the printed fingerprint and never re-pin it.
- Test command:
  ```bash
  uv run pytest -q tests/unit/synth
  SCR="$(mktemp -d)" && (cd "$SCR" && HCS_DATA_DIR="$SCR/data" HCS_TODAY=2026-06-01 \
    uv run --project /Users/vpolto/Public/ML/vector_rag_llm_search hcs synth --seed 42) \
    && (cd /Users/vpolto/Public/ML/vector_rag_llm_search && uv run python tests/unit/synth/seed42_check.py "$SCR/data")
  SCR2="$(mktemp -d)" && (cd "$SCR2" && HCS_DATA_DIR="$SCR2/data" HCS_TODAY=2026-06-01 \
    uv run --project /Users/vpolto/Public/ML/vector_rag_llm_search hcs synth --seed 42 --batch 2) \
    && (cd /Users/vpolto/Public/ML/vector_rag_llm_search && uv run python tests/unit/synth/seed42_check.py "$SCR2/data")
  uv run pytest -q -m "not integration and not eval"
  ```
- Known gotchas: run the CLI from the scratch dir so no repository `.env` is picked up. Never
  write into the repository `data/`, which is regenerated only by the user's own `hcs synth`
  (CLAUDE.md). zsh does not word-split unquoted variables (INSIGHTS foundation), so quote every
  path. The batch-2 run must also give 78 cases, and its `batch_changes` digest is part of
  `manifest_other`.

## Phase P05b: eval per-variant slice table (maintenance wave, after wave 3; parallel with P01b)
Owned paths (inside the BLUEPRINT row "P05 eval": `eval/**`, `tests/{unit,}/eval`; the
repo-root `eval/golden_hand.jsonl` is **not** touched):
- `src/contact_search/eval/golden.py`
- `src/contact_search/eval/runner.py`
- `src/contact_search/eval/report.py`
- `tests/unit/eval/test_slices.py` (new)
- `tests/unit/eval/test_report.py` (`TOP_KEYS` and `build_report` helper update)
- `tests/eval/test_eval_e2e.py` (one `eval`-marked test)

Not edited: `src/contact_search/domain/metrics.py` (formulas, `METRICS_VERSION`, `GATE_RULES`,
`QUALITY_CLASSES`), `src/contact_search/bootstrap/eval.py`, `tests/unit/eval/conftest.py` (tests
build slice manifests from `dataset.manifest` copies), `tests/unit/eval/test_golden_pin.py`,
`tests/unit/eval/test_golden_seed42.py`, `eval/golden_hand.jsonl`.

Concurrent phases in this wave: **P01b**: `src/contact_search/synth/**`, `tests/unit/synth/**`.
P05b never touches them.

### P05b-T1: Slice labels and slice aggregation
- Action:
  - `golden.py`: add `SLICES: Final = ("descriptive/shared_place", "descriptive/other")` and
    `slice_labels(manifest: Mapping[str, Any], rows: Sequence[GoldenRow]) -> dict[str, str]`.
    It maps the `query_id` of every `descriptive` row to `descriptive/shared_place` when the row
    is planted (`P-` + `case_id`) and the manifest case has `variant == "shared_place"` (read with
    `.get("variant")`, which is optional). Every other `descriptive` row, hand rows included, maps
    to `descriptive/other`. `GoldenRow`, `derive_planted`, `planted_fingerprint` and
    `_FINGERPRINT_KEYS` stay unchanged, so the fingerprint definition is unchanged (S05-AC-29
    Contracts).
  - `runner.py`: factor the per-cell aggregation of `_cells` into one helper (rows, scores,
    measured rule, means, degraded, errors). Then `_cells` produces exactly today's values, and a
    new `_slices(rows, scores, modes, labels, *, valid, short_classes)` reuses that helper per
    slice × mode. A slice is measured iff the mode is requested, the run is valid, `descriptive`
    is not a short class (S05-AC-4), the slice has at least one ranked row and every metric is
    present. Otherwise it gets `n=0`, `None` metrics and `measured=False` (S05-AC-19). Degraded
    and error counts are taken over all of the slice's rows, like the cell's `mine`. So the two
    slices' `n`, degraded and errors sum to the `descriptive` cell's. Pass slices to the report;
    `_gate` keeps its signature and reads cells only (S05-AC-15).
- Owned paths: `src/contact_search/eval/golden.py`, `src/contact_search/eval/runner.py`
- Depends-on: none
- Skills: python-architecture
- Acceptance: S05-AC-29 (aggregation), S05-AC-14, S05-AC-15 unchanged. Existing
  `tests/unit/eval` stays green except for the `build_report` signature, which T2 updates.
- Test command: `uv run pytest -q tests/unit/eval -k "s05_ac14 or s05_ac15 or s05_ac29"`
- Known gotchas: the unit fixture manifest (`tests/unit/eval/conftest.py`) has no `variant` key.
  `possible_new_lead` rows are class `descriptive` but not ranked: they belong to
  `descriptive/other` for degraded and errors and never count in `n`. Do not touch
  `metrics_version` or the gate rules (P7, S05-AC-6).

### P05b-T2: `slices` in the JSON report and the stdout slice table
- Action (`report.py`):
  - Add a `SliceCell` dataclass (`slice`, `cls`, `mode`, `n`, three metrics, `degraded`,
    `errors`, `measured`). `build_report(..., slices=...)` emits `"slices"` directly after
    `"cells"`, with entries keyed in the order `slice, class, mode, n, recall_at_10, mrr,
    ndcg_at_10, degraded, errors, measured`.
  - Slice order: `descriptive/shared_place` then `descriptive/other`, and inside a slice the
    modes lexical, semantic, hybrid (Contracts).
  - `REPORT_VERSION` stays `"1"` (S05-Q16 default).
  - `render_stdout`: after the class table and its blank line, print the slice table with the
    exact Contracts header (`| slice                    | mode     | n   | recall@10 | MRR    | nDCG@10 | degraded | errors |`
    and its separator). It shows only requested modes, 4-decimal values and `not measured` for
    `None`, followed by a blank line and then the gate line. The gate line still reads only
    `gate.rules`.
- Owned paths: `src/contact_search/eval/report.py`, `src/contact_search/eval/runner.py` (pass-through)
- Depends-on: P05b-T1
- Skills: python-architecture, security
- Acceptance: S05-AC-29 (report shape), S05-AC-18 (key order), S05-AC-20 (deterministic), S05-AC-21
  (no tokens or text: slices carry labels and numbers only).
- Test command: `uv run pytest -q tests/unit/eval -k "s05_ac18 or s05_ac20 or s05_ac21 or s05_ac29"`
- Known gotchas: keys keep insertion order and are never sorted (`render_json` uses no
  `sort_keys`). No search ids in output (INSIGHTS eval 2026-11-29). The slice label column is
  24 characters wide.

### P05b-T3: Slice tests
- Action:
  - `tests/unit/eval/test_report.py`: `TOP_KEYS` gains `"slices"` after `"cells"`. The local
    `_report` helper passes `slices=`. Add `test_s05_ac29_slice_keys_and_order` and
    `test_s05_ac29_stdout_slice_table_after_class_table` (header exact, `not measured` rendering,
    position before the `gate` line).
  - `tests/unit/eval/test_slices.py` (uses the `kit`/`dataset` fixtures). Copy `dataset.manifest`,
    set `variant: "shared_place"` on some planted `descriptive` cases (add more descriptive cases
    to the copy if the fixture has fewer than 2), call `_rehash`-style rewrites of the manifest and
    meta, and run `run_eval` with scripted `StubSearch` outputs. Tests:
    - `test_s05_ac29_one_entry_per_slice_and_mode_in_order`;
    - `test_s05_ac29_slice_values_are_row_means`: hand-computed means for a script with known
      ranks;
    - `test_s05_ac29_slices_partition_the_descriptive_cell`: `n`, degraded and errors sum to the
      cell; the cell equals the mean over all its rows;
    - `test_s05_ac29_hand_rows_are_other`;
    - `test_s05_ac29_gate_ignores_slices`: no rule has a slice; relabelling cases changes slice
      values while `cells`, `gate` and the exit code stay byte-identical;
    - `test_s05_ac29_no_shared_place_cases_not_measured`: the fixture without `variant` gives
      `descriptive/shared_place` `measured: false` and `n: 0`, and `descriptive/other` equals the
      `descriptive` cell;
    - `test_s05_ac29_unrequested_mode_not_measured`;
    - `test_s05_ac29_two_runs_byte_identical`.
  - `tests/eval/test_eval_e2e.py`: `test_s05_ac29_e2e_both_slices_measured` (`eval` marker,
    reusing the session `eval_runs`): both slices are present for every mode with `n > 0`, and
    slice `n` sums to the `descriptive` cell's `n`.
- Owned paths: `tests/unit/eval/test_report.py`, `tests/unit/eval/test_slices.py`,
  `tests/eval/test_eval_e2e.py`
- Depends-on: P05b-T2
- Skills: python-architecture
- Acceptance: S05-AC-29 (Verification row in full). `uv run pytest --collect-only -q -k s05_ac29`
  lists the unit tests and the eval test.
- Test command: `uv run pytest -q tests/unit/eval -k s05_ac29` (eval test after the wave:
  `docker compose up -d --wait && uv run pytest -q -m eval tests/eval -k s05_ac29`)
- Known gotchas: `tests/unit/eval` has no `__init__.py`, so helpers come through the `kit`
  fixture, never `import conftest` (INSIGHTS eval). With the fake provider, capitalised words in
  added fixture queries become name fragments (INSIGHTS eval), so keep added queries lowercase. The
  eval-marked test cannot pass until P01b has landed **and** S05-Q15 is resolved, because the
  e2e run exits 3 on the planted fingerprint (Open questions #1). Do not edit
  `eval/golden_hand.jsonl` or `GOLDEN_HAND_SHA256`.

### P05b-T4: Regression
- Action: run the P05b gates and the hermetic suite. Confirm that the class cells, gate rules
  and exit code for the unit fixture are unchanged against the pre-change behaviour (existing
  `s05_ac14`/`s05_ac15`/`s05_ac20` tests unchanged and green).
- Owned paths: none (read-only run)
- Depends-on: P05b-T3
- Skills: python-architecture
- Acceptance: S05-AC-14, S05-AC-15, S05-AC-20, S05-AC-29. Hermetic suite green. If P01b has
  landed in the shared tree, the only failure allowed is
  `test_s05_ac3_seed42_no_freeze_mismatch` (Open questions #1).
- Test command: `uv run pytest -q tests/unit/eval && uv run pytest -q -m "not integration and not eval"`
- Known gotchas: P01b runs in the same working tree. A transient P01b state can break
  `test_golden_seed42.py`. Report that and do not fix it (not owned).

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S01-AC-9 (amended counts) | P01b-T4, P01b-T5 | `test_s01_ac9_*` | hermetic |
| S01-AC-13 (full-combination uniqueness, window when a phrase is present) | P01b-T2, P01b-T4, P01b-T5 | `test_s01_ac13_*` | hermetic |
| S01-AC-25 (determinism) | P01b-T5 | `test_s01_ac25_*` | hermetic |
| S01-AC-30 (self-check, no partial write) | P01b-T3, P01b-T4 | `test_s01_ac30_*` | hermetic |
| S01-AC-32 (manifest counts, digest) | P01b-T6 | `test_s01_ac32_*`, `test_s01_ac37_cli_seed42_scratch_run` | hermetic |
| S01-AC-33 (query wording, attribute terms) | P01b-T3, P01b-T4 | `test_s01_ac33_*` (existing, now covers 78 cases) | hermetic |
| S01-AC-34 (single-agent expected evidence) | P01b-T3 | `test_s01_ac34_*` (existing, covers the variant) | hermetic |
| S01-AC-35 | P01b-T3, P01b-T4, P01b-T5 | `test_s01_ac35_*` | hermetic |
| S01-AC-36 | P01b-T3, P01b-T4, P01b-T5 | `test_s01_ac36_*` | hermetic |
| S01-AC-37 | P01b-T1, P01b-T2, P01b-T3, P01b-T4, P01b-T5, P01b-T6 | `test_s01_ac37_*` | hermetic |
| S01-AC-38 | P01b-T3, P01b-T5 | `test_s01_ac38_*` | hermetic |
| S05-AC-29 | P05b-T1, P05b-T2, P05b-T3 | `test_s05_ac29_*` | hermetic, eval |
| S05-AC-14, S05-AC-15, S05-AC-18, S05-AC-20, S05-AC-21 (regression: unchanged semantics, new key order) | P05b-T1, P05b-T2, P05b-T4 | `test_s05_ac14_*`, `test_s05_ac15_*`, `test_s05_ac18_*`, `test_s05_ac20_*`, `test_s05_ac21_*` | hermetic |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | **S05-Q15 (open in SPEC-05, blocking for the eval gate).** `eval/golden_hand.jsonl` meta pins `planted_sha256 = 81ffcefe…02ad` (the 66 planted rows). The 12 `shared_place` rows change the planted fingerprint, and this plan does not modify the golden file (task constraint; CLAUDE.md P7). | The spec default: change only the meta row's `planted_sha256` to the seed-42 fingerprint printed by P01b-T6, keep every `H-…` row byte-identical, and re-pin `GOLDEN_HAND_SHA256` in `tests/unit/eval/test_golden_pin.py` in the same reviewed diff. This needs the user's explicit approval and is **not** planned here. | Until resolved: `test_s05_ac3_seed42_no_freeze_mismatch` fails in the hermetic suite (so the commit gate blocks), `hcs eval` exits 3 (S05-AC-3), and every `tests/eval` test, including the new `s05_ac29` e2e test, fails. Neither phase may re-pin. |
| 2 | S05-Q16: does `report_version` change when `slices` is added? | Keep `"1"` (additive member). | P05b-T2. |
| 3 | The spec's JSON example shows `measured` only for not-measured slices. | Always emit `measured` on slice entries, as cells already do (additive and consistent). | `test_s05_ac29_slice_keys_and_order` pins it. |
| 4 | Change request to the P04b owner: `tests/integration/test_search_planted.py::test_ac07_planted_descriptive_evidence` requires every `kind == "descriptive"` case's target in hybrid results for every visible user. After a re-ingest of the new seed-42 data it includes the 12 harder `shared_place` cases, which the fakes may miss. | Measure after both phases land (`hcs synth --seed 42`, `hcs seed contacts`, `hcs ingest --all`, then `-m integration`). If it fails, the owner of P04b decides whether to scope that test to `variant != "shared_place"` (the variant is measured by eval slices instead). Not in this plan's owned paths. | Integration suite only; no gate effect. A stale ingest state must be rebuilt before integration or eval runs (SPEC-01 edge case line 731). |
| 5 | Street eligibility is stricter than the spec: besides "no planted place", a `shared_place` case or neighbouring street is also outside the ring9 of non-variant `fine` places (`neighbour_cell` points) and outside non-variant `coarse` zips. | Adopt it. It keeps new chunks out of existing location cases' place filters, and seed 42 still has 52 qualifying streets. | Fewer candidate streets; S01-AC-38 is more likely only for exotic seeds. |
| 6 | Full-combination uniqueness is checked with the existing `_covers` semantics, which ignore the timeframe. | Keep it. Ignoring the timeframe is stricter (more contacts could match), so uniqueness with the timeframe follows. | None. |
| 7 | The user approved "options 2 and 1". This plan is option 2 only. | If the option-1 plan runs in the same wave, its owned paths must be disjoint from `src/contact_search/synth/**`, `src/contact_search/eval/**`, `tests/unit/synth/**`, `tests/unit/eval/**` and `tests/eval/**`. | Scheduling only. |
| 8 | P01b and P05b are maintenance phases inside the BLUEPRINT rows P01 and P05; the DAG has no row for them (precedent: P02c, P04d). | Treat them as sub-phases with the parent rows' ownership. | None. |

## Definition of done
- [ ] P01b: `uv run ruff check src/contact_search/synth tests/unit/synth`
- [ ] P01b: `uv run ruff format --check src/contact_search/synth tests/unit/synth`
- [ ] P05b: `uv run ruff check src/contact_search/eval tests/unit/eval tests/eval`
- [ ] P05b: `uv run ruff format --check src/contact_search/eval tests/unit/eval tests/eval`
- [ ] `uv run lint-imports` (ARCH-07 synth isolation, ARCH-08 eval)
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q tests/unit/synth` and `uv run pytest -q tests/unit/eval` green
- [ ] `uv run pytest -q -m "not integration and not eval"` green, except
      `tests/unit/eval/test_golden_seed42.py::test_s05_ac3_seed42_no_freeze_mismatch` until the user
      resolves Open questions #1
- [ ] Seed-42 scratch runs (P01b-T6 commands, batch 1 and 2): `planted_cases=78`;
      `seed42_check.py` exits 0 (counts, unchanged reference case ids and expected answers,
      unchanged contacts, gazetteer, users and `row_counts`)
- [ ] `uv run pytest --collect-only -q -k "s01_ac35 or s01_ac36 or s01_ac37 or s01_ac38 or s05_ac29"`
      lists a test for every owned AC
- [ ] After Open questions #1 is resolved (outside this plan):
      `docker compose up -d --wait && uv run pytest -q -m eval tests/eval` and
      `uv run hcs eval --modes lexical,semantic,hybrid --gate` exits 0, with the slice table printed
      after the class table
- [ ] `eval/golden_hand.jsonl`, `tests/unit/eval/test_golden_pin.py`, `domain/metrics.py`,
      `bootstrap/**` and `data/` unchanged; no file changed outside each phase's owned paths
