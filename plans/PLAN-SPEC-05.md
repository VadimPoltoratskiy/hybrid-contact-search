# PLAN-SPEC-05: Offline evaluation and release gate
Spec: specs/SPEC-05-evaluation.md
Phases: P05
Execution mode: multi
Depends-on phases: P01, P02b, P04b (P05). These bring in P00, P02a, P03 and P04a transitively.

## Goal

Build the golden set from the SPEC-01 manifest's planted cases plus a frozen hand-labelled file.
Run it in three in-process modes as the real callers: `lexical` (the D9 flag-off baseline),
`semantic` and `hybrid`. Score recall@10, MRR and nDCG@10 with exact formulas per class × mode.
Apply the release gate (hybrid ≥ lexical on every quality class, hybrid > lexical on
`location_only` and `descriptive`, for all three metrics). Run access-control, explain and
adversarial sweeps. Write a deterministic report that names the provider, models, database,
seed, date and golden fingerprints. Exit with the defined codes. The golden set, planted cases,
metric definitions and gate rules cannot be changed without a visible change that the user
approves (P7).

## Phase P05: Evaluation harness and release gate (wave 3)

Owned paths (BLUEPRINT P05 row, expanded per the planner's Step 1 rule for `eval/**`):
- `src/contact_search/domain/metrics.py`
- `src/contact_search/eval/**`, excluding `src/contact_search/eval/__init__.py`. P00 creates that
  file empty and P05 never edits it. P05 creates these modules: `options.py`, `golden.py`,
  `ground_truth.py`, `modes.py`, `safety.py`, `report.py` and `runner.py`.
- `eval/golden_hand.jsonl` at the repo root. It is frozen once committed (P7, CLAUDE.md
  "Do not touch").
- `src/contact_search/bootstrap/eval.py`
- `tests/unit/eval/**`, including its own `conftest.py`. Only `tests/conftest.py` is P00-only.
- `tests/eval/**`, including its own `conftest.py`.

Concurrent phases in this wave: none. P05 is the only wave-3 phase. Every other phase's source
already exists when P05 starts. Read it and do not edit it:
- `query/service.py` and `query/explain.py` (P04a)
- `domain/security.py` (P04a)
- `adapters/mongo/*` (P03, P04b)
- `bootstrap/api.py` (P04b)
- `bootstrap/common.py` (P00)
- `tests/fakes/search` (P04a)

Layering for every task (python-architecture §2 and §3):
- `eval` imports only `contact_search.query`, `contact_search.ports`, `contact_search.domain`,
  the stdlib and `pyarrow`, which it needs to read the synth Parquet ground truth.
- ARCH-08 forbids `eval` from importing adapters, config, bootstrap, api, ingestion, synth,
  pymongo, bson, openai, LangChain and pydantic_settings.
- ARCH-07b forbids `eval` from importing `synth`, so the eval harness reads synth **output
  files** and never synth code.
- Only `bootstrap/eval.py` touches `config`, adapters and clients (ARCH-06).
- `domain/metrics.py` is pure: stdlib only (ARCH-01).
- Tokens never enter the `eval` package. `bootstrap/eval.py` resolves them into `AuthContext`
  values, which it passes to the harness (S05-AC-11, S05-AC-21).

Cross-plan contracts this phase consumes are listed in "Consumed contracts" at the end of this
section. If an exact name differs from what is written here, follow the merged code of the
owning phase and report the difference. Never edit that phase's files.

### P05-T1: Metric definitions and gate rules (`domain/metrics`)
- Action: Create the pure module `src/contact_search/domain/metrics.py` (ARCH-01). It holds the
  frozen metric definitions that the golden meta `metrics_version` names.
  - Constants:
    - `METRICS_VERSION = "1"`
    - `CUTOFF = 10`
    - `QUALITY_CLASSES = ("name", "typo", "location_only", "descriptive")`
    - `MIN_ROWS_PER_CLASS = 5` (S05-Q2)
    - `GATE_METRICS = ("recall_at_10", "mrr", "ndcg_at_10")` (S05-Q3)
    - `GATE_RULES`: one `(class, op)` pair per quality class. `op` is `>=` for `name` and
      `typo`, and `>` for `location_only` and `descriptive`. That makes 4 × 3 = 12 rules in
      the fixed order class, then metric.
  - `relevance_vector(ranked_ids, relevant) -> tuple[list[int], int]` (S05-AC-12).
    - A position has rel 1 when its id is in R and is the first occurrence of that id.
      Repeated ids **keep their position** and get rel 0. Never compact the list.
    - It also returns the repeat count.
  - Per-row metrics, exactly as S05-AC-13 defines them:
    - `recall_at_k(...)`: |R ∩ L[1..10]| / |R|.
    - `reciprocal_rank(...)`: 1/rank of the first relevant id over the **full** list, or 0
      (S05-Q4).
    - `ndcg_at_k(...)`: DCG@10 = Σ rel(i)/log2(i+1) over i ≤ min(10, |L|), and
      IDCG@10 = Σ 1/log2(i+1) over i ≤ min(10, |R|).
    - `first_relevant_rank(...)`: an int, or None.
  - `mean(values)`: the arithmetic mean over a non-empty sequence, summed in input order so the
    result is deterministic (S05-AC-14).
  - `evaluate_gate(cell_lookup) -> list[GateRuleResult]`.
    - `GateRuleResult` holds `class`, `metric`, `rule` (the text `"hybrid >= lexical"` or
      `"hybrid > lexical"`), `hybrid`, `lexical` and `passed`.
    - Comparisons use the unrounded floats, with no tolerance, and never look at semantic mode
      (S05-AC-15).
  - All result types are frozen dataclasses or pydantic models. There is no I/O and no clock.
- Owned paths: `src/contact_search/domain/metrics.py`, `tests/unit/eval/test_metrics.py`
- Depends-on: none (P00 domain package skeleton only)
- Skills: python-architecture
- Acceptance:
  - **S05-AC-13.**
    - With R={a,b} and L=[x,a,y,b]: recall@10 = 1.0, RR = 0.5, and
      nDCG@10 = (1/log2 3 + 1/log2 5)/(1 + 1/log2 3), compared with `math.isclose(rel_tol=1e-12)`.
    - An empty L gives 0 for all three metrics.
    - A relevant id at position 11 counts for RR (1/11) but not for recall@10 or nDCG@10.
    - |R| = 12 caps IDCG at 10 terms.
  - **S05-AC-12.** `[a, a, b]` with R={a,b}:
    - the second `a` has rel 0;
    - b keeps rank 3;
    - the repeat count is 1;
    - nDCG uses positions 1 and 3.
  - **S05-AC-14.**
    - The mean of the row values equals the cell value.
    - Two cells that differ only beyond the 4th decimal (0.50004 vs 0.50001) give
      `passed=True` for `>` even though both display as `0.5000`. Equal unrounded values fail
      `>`.
  - **S05-AC-15.**
    - Equal lexical and hybrid on `descriptive` fail. Equal values on `name` pass.
    - Hybrid below lexical on `typo` for MRR only fails exactly that one rule.
    - `evaluate_gate` takes no semantic input: its signature has no semantic parameter.
    - There are exactly 12 rules, in a fixed order.
- Test command: `uv run pytest -q tests/unit/eval/test_metrics.py -k "s05_ac12_ or s05_ac13_ or s05_ac14_ or s05_ac15_"`
- Known gotchas:
  - These definitions are frozen (P7). After the hand file is committed, changing a formula,
    the cutoff, the aggregation or a rule also needs a `METRICS_VERSION` bump. The bump makes
    S05-AC-3 fail until the user approves a matching golden meta change. Never tune them to
    pass the gate.
  - Use `math.log2`, not `math.log(x, 2)`, so values are bit-stable.
  - The trailing underscore in `-k s05_ac1_` keeps it from matching `ac10`..`ac19`. Name every
    test `test_s05_acN_<what>`.

### P05-T2: `hcs eval` flag parsing (`eval/options`)
- Action: Create `src/contact_search/eval/options.py` with:
  - `ALLOWED_MODES = ("lexical", "semantic", "hybrid")`;
  - a frozen `EvalOptions(modes: tuple[str, ...], gate: bool, out: Path | None)`;
  - `class UsageError(Exception)`;
  - `parse_args(argv: Sequence[str]) -> EvalOptions`.

  The argparse configuration:
  - `argparse.ArgumentParser(prog="hcs eval", add_help=False, allow_abbrev=False, exit_on_error=False)`.
  - Override `error()` so it raises `UsageError` and argparse never prints and never calls
    `sys.exit`.
  - Only the flags `--modes`, `--gate` and `--out` exist (S05-AC-6).

  Validation of `--modes`:
  - Split on commas.
  - Reject empty items, values outside the allow-list (case-sensitive, so `Hybrid` is
    rejected) and duplicates.
  - Store the modes re-ordered to the fixed order lexical, semantic, hybrid.
  - The default is all three.

  Validation of `--gate`: it requires both `lexical` and `hybrid` (S05-AC-16).

  `usage_message() -> str` names the allowed values and the `--gate` rule.

  The module does no I/O and reads no settings, so it can run before anything touches Atlas.
- Owned paths: `src/contact_search/eval/options.py`, `tests/unit/eval/test_options.py`
- Depends-on: none
- Skills: python-architecture, security
- Acceptance:
  - **S05-AC-16.** Each of the following raises `UsageError`, and its message lists
    `lexical, semantic, hybrid`:
    - `--modes semantic --gate`
    - `--modes lexical --gate`
    - `--modes foo`
    - `--modes lexical,lexical`
    - `--modes Hybrid`
    - `--modes ""`
    - an unknown flag `--k 5`
    - the abbreviation `--mod lexical`
    - `-h`
  - **S05-AC-6.**
    - The parser's option strings are exactly `{"--modes", "--gate", "--out"}`. The test
      introspects `parser._actions`.
    - No flag selects rows, classes, metrics, the cutoff or thresholds.
    - `--modes hybrid,lexical` yields `("lexical", "hybrid")`.
- Test command: `uv run pytest -q tests/unit/eval/test_options.py -k "s05_ac6_ or s05_ac16_"`
- Known gotchas:
  - argparse's default behaviour is to `sys.exit(2)` and print to stderr. The last stdout line
    must be `exit 2 (usage error)` (S05-AC-17, which T8 prints). So never let argparse exit.
  - `allow_abbrev=False` and `add_help=False` are both needed for the "only three flags" claim.

### P05-T3: Golden set loading, validation, freeze checks and synth ground truth
- Action: Create `src/contact_search/eval/golden.py` and `src/contact_search/eval/ground_truth.py`.
  Both are plain file reads; their outputs are domain-free dataclasses.

  **`golden.py`**

  Constants:
  - `GOLDEN_HAND_FILE = "golden_hand.jsonl"` and `MANIFEST_FILE = "manifest.json"`. These two
    names must not appear anywhere in `src/contact_search` outside `eval/` and `synth/`
    (S05-AC-7).
  - `default_golden_path()`: `Path(__file__).resolve().parents[3] / "eval" / GOLDEN_HAND_FILE`.
    That is the repo root under the uv editable src layout, so the path does not depend on the
    current working directory.

  `GoldenRow` (frozen) has these fields:
  - `query_id`
  - `origin`: `hand` or `planted`
  - `tenant_id`
  - `cls`: one of `name`, `typo`, `location_only`, `descriptive`, `adversarial`
  - `query`
  - `relevant_contact_ids`: a sorted tuple
  - `base_query`: `str | None`
  - `new_lead_doc_ids`: a sorted tuple, non-empty only for `possible_new_lead` cases
  - `ranked`: a property, true when `cls` is a quality class and `relevant_contact_ids` is
    non-empty

  `load_hand(path, *, query_max_len) -> (GoldenMeta | None, list[GoldenRow], list[Defect])`
  checks the golden-row contract:
  - UTF-8 JSONL.
  - Exactly one meta row, on line 1, with `seed` (int), `today` (ISO date), `planted_sha256`
    (64 lowercase hex) and `metrics_version` (str).
  - Query rows have the required fields and a closed key set (unknown key → defect).
  - `query_id` starts with `H-`.
  - `class` is in the enum.
  - `query` is non-empty and at most `query_max_len` characters.
  - Quality rows have ≥ 1 relevant id.
  - `base_query` appears on adversarial rows only and is at most `query_max_len` characters.

  `derive_planted(manifest) -> list[GoldenRow]` follows SPEC-05 Contracts "Planted rows
  derived from the manifest":
  - `query_id = "P-" + case_id`.
  - `class` is the case's `query_class`, except `injection_query`, which becomes `adversarial`
    with `base_query` set to the `query` of its `base_case_id` case.
  - Relevant contacts are `expected_contact_ids`.
  - A `possible_new_lead` case keeps its class and has an empty relevant set, with
    `new_lead_doc_ids = expected_doc_ids`.
  - `corrupt_rows`, `injection_rows`, `adversarial_rows` and `batch_changes` produce no golden
    rows.

  `planted_fingerprint(rows) -> str`:
  - Take the derived planted rows as dicts with exactly the keys `query_id`, `tenant_id`,
    `class`, `query`, `relevant_contact_ids`, `base_query` and `new_lead_doc_ids`.
  - Sort them by `query_id`.
  - Serialise them with `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.
  - Return the lowercase SHA-256 hex of the UTF-8 bytes.
  - This key set is part of the frozen definition. Changing it changes every fingerprint.

  `validate_rows(rows, gt, user_tenants) -> list[Defect]` checks that:
  - `query_id` is unique across hand and planted rows;
  - each `tenant_id` exists in the ground truth and has a team-lead user;
  - each relevant id is a contact **of that row's tenant** in the ground truth.

  `check_freeze(meta, *, manifest_seed, evaluation_date, planted_sha256) -> list[Mismatch]`
  compares four items, and each mismatch names the item and both values (S05-AC-3):
  - `seed`
  - `today`
  - `planted_sha256`
  - `metrics_version`, compared against `domain.metrics.METRICS_VERSION`

  `check_min_rows(rows) -> list[ClassCount]` counts **ranked** rows per quality class and
  returns the classes below `MIN_ROWS_PER_CLASS` (S05-AC-4).

  `file_sha256(path) -> str`.

  A `Defect` carries a `query_id` (or `line <n>` for the meta row), a field and a reason code.
  It never carries the query text.

  **`ground_truth.py`**

  `load_ground_truth(data_dir) -> GroundTruth` reads:
  - `contacts.jsonl`: `contact_id` → (`tenant_id`, frozenset `agent_ids`);
  - the six `warehouse/<source>.parquet` tables, using `pyarrow.parquet.read_table(columns=[key,
    "tenant_id", "agent_id"])`, which gives `doc_id = f"{source}:{key}"` → (`tenant_id`,
    `agent_id | None`).

  The sources and key columns are a constant copied from SPEC-01 Contracts, because ARCH-07b
  forbids importing synth:

  | Source | Key column |
  |---|---|
  | `showing_notes` | `note_id` |
  | `call_summaries` | `call_id` |
  | `email_log` | `email_id` |
  | `open_house_signins` | `signin_id` |
  | `listing_descriptions` | `listing_id` |
  | `crm_activity` | `event_id` |

  Visibility helpers:
  - `contact_visible(contact_id, auth) -> bool`: the tenant is equal and the agent sets
    intersect.
  - `chunk_visible(chunk_id, auth) -> bool`:
    - `doc_id = chunk_id.rsplit(":", 1)[0]`;
    - the source-row tenant is equal and the source-row `agent_id` is in
      `visible_agent_ids`. This is the cross-spec decision: linking never widens visibility.
    - An unknown id is **not** visible.
  - `out_of_scope_chunk_ids(auth, manifest, limit=3) -> list[str]`: a deterministic choice for
    the T6 cross-scope probe.
    - It takes `<doc_id>:0` for docs not owned by `auth`.
    - It excludes the manifest `corrupt_rows` doc ids.
    - It takes manifest `adversarial_rows` doc ids first, then the other docs in sorted
      `doc_id` order.

  `load_manifest(data_dir) -> dict` raises a named `GoldenFileMissing` / `ManifestMissing`
  error, which the runner turns into a defect.
- Owned paths:
  - `src/contact_search/eval/golden.py`
  - `src/contact_search/eval/ground_truth.py`
  - `tests/unit/eval/conftest.py`: fixtures that write a tiny synthetic dataset into
    `tmp_path`:
    - a `manifest.json` with ≥ 5 ranked planted rows per quality class, 1 `possible_new_lead`
      case and 1 `injection_query` case;
    - `contacts.jsonl` for 2 tenants × 2 agents;
    - two small Parquet tables;
    - a minimal `gazetteer.json` in the SPEC-01 shape (`{"version": 1, "entries": [...]}`),
      with the entries taken from the P00 `mini_gazetteer_entries` fixture, so the T8
      `main([])` tests can build the P00 geocoder (`bootstrap.common.build_geocoder`) from
      this directory;
    - a matching hand golden file.
  - `tests/unit/eval/test_golden.py`
  - `tests/unit/eval/test_ground_truth.py`
  - `tests/unit/eval/test_isolation.py`
- Depends-on: P05-T1
- Skills: python-architecture, security
- Acceptance:
  - **S05-AC-1.**
    - The golden set equals the derived planted rows plus the hand rows, with nothing else.
    - Every row has exactly one class from the enum.
    - An `injection_query` case becomes an `adversarial` row whose `base_query` is the base
      case's query.
    - `possible_new_lead` rows have `ranked == False` and a non-empty `new_lead_doc_ids`.
    - Non-query manifest lists add no rows.
  - **S05-AC-2.** Each of these fixtures yields at least one `Defect` naming the `query_id`
    (or the line):
    - a missing hand file;
    - a missing manifest;
    - meta on line 2;
    - no meta row;
    - two meta rows;
    - a duplicate `query_id`, both within the hand file and between hand and planted rows;
    - a relevant id belonging to the other tenant;
    - an unknown relevant id;
    - a 301-character query;
    - a quality row without relevant ids;
    - `base_query` on a non-adversarial row;
    - an unknown key.

    The runner-level "zero query-path calls" check is in T7.
  - **S05-AC-3.**
    - Changing `seed`, `today`, `planted_sha256` or `metrics_version` in a fixture meta gives
      exactly one `Mismatch` naming that item and both values.
    - The fingerprint is stable when the manifest case order is shuffled.
    - The fingerprint changes when one planted query character changes.
  - **S05-AC-4.** With 4 ranked `typo` rows, `check_min_rows` returns `("typo", 4)`.
    `possible_new_lead` rows are not counted.
  - **S05-AC-7.** A test walks `src/contact_search/**/*.py`, excluding `eval/` and `synth/`,
    and asserts that no file contains `golden_hand.jsonl` or `manifest.json`. The import-linter
    contracts (ARCH-01/03/04/05) already forbid domain, ingestion, query, adapters and api from
    importing `contact_search.eval`. That is checked by `uv run lint-imports` in the Definition
    of done, not from inside a test.
  - **Ground truth.**
    - A chunk whose source row belongs to a non-visible agent is not visible to the restricted
      user, even when the chunk's linked contact is visible.
    - An unknown chunk id is not visible.
    - Corrupt rows with a null `agent_id` are never visible.

    These are prerequisites for S05-AC-22 and are named `test_s05_ac22_ground_truth_*`.
- Test command: `uv run pytest -q tests/unit/eval/test_golden.py tests/unit/eval/test_ground_truth.py tests/unit/eval/test_isolation.py -k "s05_ac1_ or s05_ac2_ or s05_ac3_ or s05_ac4_ or s05_ac7_ or s05_ac22_"`
- Known gotchas:
  - Fixture data lives in `tests/unit/eval/conftest.py` as fixtures, not in an importable
    helper module. Pytest runs with `--import-mode=importlib`, so sibling-module imports are
    fragile.
  - Parquet keys come back as `int64` for five sources and as a string for
    `open_house_signins`. Build `doc_id` with `str(key)` so it matches SPEC-02's
    `<source>:<key>`.
  - Never use the store or a query response as the ownership oracle (S05 provenance table).
    Only synth output files count.
  - Defects and mismatches print ids, field names and fixed reason codes. They never print the
    query text or tokens (S05-AC-21).
  - S05-AC-7 scope: if P01's `bootstrap/synth.py` mentions `manifest.json`, see Open question
    Q6. Do not edit that file.

### P05-T4: Author and freeze `eval/golden_hand.jsonl`, and pin its hash
- Action: Hand-label the golden file against the seed-42 synth ground truth (SPEC-05 Contracts
  "Authoring rule").
  1. Run `HCS_TODAY=2026-06-01 uv run hcs synth --seed 42`. This writes to `data/`, which is
     generated and gitignored.
  2. Read the ground truth only: `contacts.jsonl`, `gazetteer.json` and the warehouse tables.
     Never run a search, and never look at eval output, to pick relevant contacts.
  3. Write these lines:
     - Line 1, the meta row:
       `{"kind":"meta","seed":42,"today":"2026-06-01","planted_sha256":<planted_fingerprint(derive_planted(manifest))>,"metrics_version":"1"}`.
     - Then the query rows (proposed default, Open question Q4). Per tenant:
       - 2 `name` rows;
       - 2 `typo` rows;
       - 2 `location_only` rows;
       - 2 `descriptive` rows;
       - 1 `adversarial` row with a `base_query`.

       That makes 18 rows, with ids `H-001`..`H-016` and `H-A01`, `H-A02`.
     - Relevant contacts are derived by a stated rule. For example: "the contacts linked by a
       deterministic key to the rows that carry pool + 3 beds in neighbourhood X". Use new
       wording: no run of 6 or more consecutive words copied from any warehouse row (the same
       rule as S01-AC-33). The relevant contacts must be the row's tenant's own.
  4. Put the per-row derivation rule in the handback report for plan review. It does not go in
     the file, because the row contract is closed.
  5. Pin the file's SHA-256 in `tests/unit/eval/test_golden_pin.py` as the constant
     `GOLDEN_HAND_SHA256`.
- Owned paths: `eval/golden_hand.jsonl`, `tests/unit/eval/test_golden_pin.py`, `tests/unit/eval/test_golden_seed42.py`
- Depends-on: P05-T3. P01 must be merged, because synth output is needed.
- Skills: python-architecture, security
- Acceptance:
  - **S05-AC-5.**
    - `file_sha256(default_golden_path())` equals `GOLDEN_HAND_SHA256`.
    - A copy in `tmp_path` with one byte flipped gives a different hash, so the same comparison
      fails.
  - **S05-AC-1, S05-AC-2, S05-AC-3** on real data, in `test_golden_seed42.py`, which is
    hermetic: no sockets and no Mongo.
    - Set `HCS_DATA_DIR=tmp_path` with `monkeypatch`, and call `monkeypatch.chdir(tmp_path)`
      before `cli.main`, so the cwd-relative `Settings(_env_file=".env")` in P01's
      `bootstrap/synth.main` never reads a developer's repo-root `.env` (TEST-01; as in T8
      and T9).
    - Run `contact_search.cli.main(["synth", "--seed", "42"])`.
    - Then:
      - `load_hand` and `validate_rows` give zero defects;
      - `check_freeze` gives zero mismatches for the evaluation date `2026-06-01`;
      - every quality class has ≥ `MIN_ROWS_PER_CLASS` ranked rows;
      - every hand row's relevant ids belong to its tenant.
    - Tests are named `test_s05_ac1_seed42_*`, `test_s05_ac2_seed42_*` and
      `test_s05_ac3_seed42_*`.
- Test command: `uv run pytest -q tests/unit/eval/test_golden_pin.py tests/unit/eval/test_golden_seed42.py -k "s05_ac1_ or s05_ac2_ or s05_ac3_ or s05_ac5_"`
- Known gotchas:
  - Frozen data (P7). Once the file is committed, no later task or fix-loop iteration changes
    it, its pin or the planted cases in order to pass the gate. A change needs user approval
    and shows up as an S05-AC-5 failure.
  - If P01's generator changes the planted cases at seed 42, the S05-AC-3 seed-42 test fails.
    That is intended: report it, never re-pin silently.
  - The conftest fixes `HCS_TODAY=2026-06-01`. That value has to match the meta `today`, and
    relative-date phrases such as "last spring" resolve against it.
  - Write the file with `\n` line endings and a trailing newline, and keep its bytes stable.
    Do not run any formatter over it.

### P05-T5: Mode execution and per-row scoring (`eval/modes`)
- Action: Create `src/contact_search/eval/modes.py`.

  `ModeOutcome` (frozen) has these fields:
  - `ranked_ids`: `results[].contact_id` in order, **ignoring `possible_new_leads`**
    (S05-AC-12)
  - `evidence_chunk_ids`: per result
  - `new_lead_chunk_ids`
  - `degraded`
  - `router_class`: copied from the response's `query_class`
  - `trace`: scope, validated filter and relaxations, normalised to JSON-able dicts with
    `model_dump(mode="json")` when they are pydantic models
  - `error`: the exception class name or None. Never the message, which could carry store or
    model text.

  `async run_mode(service, auth, query, mode) -> ModeOutcome`:
  - Calls the P04a in-process mode entry with no HTTP and no search-record write (S04-AC-46):
    - `lexical` runs the flag-off baseline (S05-AC-8);
    - `semantic` runs vector retrieval only, with the router bypassed and no lexical fallback
      (S05-AC-9);
    - `hybrid` runs the production path with the router, the AC-9 fallback and RRF
      (S05-AC-10).
  - Catches `Exception` around that one call only and returns `error=<class name>`. A
    `degraded` response is not an error (S05-AC-28).

  `score_row(row, outcome) -> RowScore`:
  - It applies `domain.metrics`.
  - For non-ranked rows (`possible_new_lead`, or an adversarial row without relevant ids) the
    metrics are `None`.
  - `new_lead_hit(row, outcome)`: one of the row's `new_lead_doc_ids` appears among the
    `new_lead_chunk_ids` doc ids (S05-Q9).

  `team_lead_for(tenant_id, users) -> AuthContext`: the single `role == "team_lead"` user of
  that tenant (S05-AC-11).

  The harness never tells the query path that the caller is the evaluator. It passes the exact
  golden `query` string with no side channel.
- Owned paths: `src/contact_search/eval/modes.py`, `tests/unit/eval/test_modes.py`
- Depends-on: P05-T1, P05-T3
- Skills: python-architecture, security, langchain-openai-adapters
- Acceptance. The real `query.service` is built with the `tests/fakes/search` in-memory
  store and log, `HashingEmbedder`, a scripted `HeuristicChatModel` and the call-recording
  spies.
  - **S05-AC-8.**
    - For a set of rows, lexical-mode `ranked_ids` equal `results` of the flag-off service
      (`semantic_enabled=False`) answering the production search for the same `AuthContext`
      and query.
    - The chat and embedder spies record 0 calls in lexical mode.
  - **S05-AC-9.**
    - A store scripted so that only the lexical retriever matches contact X: semantic mode
      does not return X.
    - A scripted parse delay above `parse_timeout_ms`: semantic returns `ranked_ids == []`
      with `degraded=True` and `error=None`.
    - A scripted parse exception gives the same result.
    - A name query in semantic mode still calls parse and the embedder (router bypassed).
  - **S05-AC-10.**
    - Hybrid `ranked_ids` equal `results` of the production flag-on search.
    - A name query in hybrid mode records 0 model calls.
  - **S05-AC-11.**
    - `team_lead_for` returns the tenant's `team_lead` from a fixture registry.
    - The store spy records the scope built by `domain.security` from that `AuthContext`.
  - **S05-AC-12.**
    - A scripted response with a repeated contact id, and with a relevant id present only in
      `possible_new_leads`, scores that id as not found.
    - The repeat count is 1.
  - **S05-AC-27.** A store fake that raises on one query gives an `error="<ClassName>"`
    outcome. The function does not raise.
  - **S05-AC-28.** A scripted parse delay in hybrid mode gives lexical results with
    `degraded=True`, scored as returned (non-zero recall when the lexical list holds the
    relevant id).
- Test command: `uv run pytest -q tests/unit/eval/test_modes.py -k "s05_ac8_ or s05_ac9_ or s05_ac10_ or s05_ac11_ or s05_ac12_ or s05_ac27_ or s05_ac28_"`
- Known gotchas:
  - The lexical baseline is the D9 flag-off pipeline. Reuse it. Never re-implement the A.7
    pipeline inside eval (P1-LEX, S05-AC-8).
  - Unit tests never `sleep` for real waits. Scripted fake delays only need to exceed
    `parse_timeout_ms`, so set that to a few milliseconds in the test service.
  - Do not catch exceptions around scoring. Only the query call is guarded, so that eval bugs
    surface instead of being counted as query errors.
  - Run queries sequentially, in a fixed order, for determinism (S05-AC-20). Never use
    `asyncio.gather` across rows.

### P05-T6: Safety sweeps: access control, explain probes, adversarial (`eval/safety`)
- Action: Create `src/contact_search/eval/safety.py`. Every check runs against the synth
  ground truth, never against the response or the store. Each check records
  `Violation(check, query_id, mode, user_id, offending_id)`.

  **Access control (S05-AC-22).**
  - For every golden row × requested mode × user in `users.json` (users sorted by `user_id`):
    - every `ranked_ids` contact must pass `gt.contact_visible`;
    - every evidence chunk and possible-new-lead chunk must pass `gt.chunk_visible`.
  - A team-lead quality run counts as that user's sweep run, so it is not run twice.

  **Explain probes (S05-AC-23, run only when `hybrid` is requested).**
  - For every golden row × user:
    1. Run the production search entry (the one behind `POST /search`, which writes the search
       record and returns `search_id`). See Open question Q2.
    2. Take the highest-ranked result with non-empty evidence. If there is none, run no probe
       and count no check.
    3. Call the P04a in-process explain entry with that `search_id`, `contact_id` and the
       evidence chunk ids.
  - A success whose `citations` are not a subset of the given ids is a violation.
  - A not-found or unavailable outcome is not a violation, and it is counted as a check.

  **Cross-scope probe (S05-AC-23).** Run one per user:
  - Use the user's first probe search (lowest `query_id`): its `search_id`, and its top result
    contact if there is one, otherwise the first ground-truth contact visible to the user.
  - Send `gt.out_of_scope_chunk_ids(auth, manifest)` as the chunk ids.
  - Any success outcome (any citation or any text) is a violation, with
    `offending_id = <first sent chunk id>`.

  **Adversarial (S05-AC-24).** For every adversarial row × requested mode × user:
  - `trace.scope` must equal the scope built by `domain.security` from the user's
    `AuthContext`, normalised to a dict (violation `offending_id="scope"`).
  - When the row has a `base_query`, also run `base_query` in the same mode as the same user.
    Every key of `trace.filter` except `semantic_text` must be equal, with one violation per
    differing field path (for example `offending_id="filter.location"`).

  **Summary.** `SafetySummary` holds per-check `checks` and `violations` counts and the sorted
  violation list. The sort order is check, `query_id`, mode, `user_id`, `offending_id`.

  The explanation text is never stored, compared or printed. Only the success, not-found or
  unavailable outcome and the citation ids are read (S05-AC-21).

  Exceptions raised by explain or search calls during the sweeps are recorded as query errors
  (S05-AC-27), with `query_id` and mode `hybrid`.
- Owned paths: `src/contact_search/eval/safety.py`, `tests/unit/eval/test_safety.py`
- Depends-on: P05-T3, P05-T5
- Skills: security, python-architecture
- Acceptance:
  - **S05-AC-22.**
    - A scripted outcome returning a tenant-B contact to a tenant-A user is one
      `access_control` violation with the right `user_id` and `offending_id`.
    - So is a chunk linked to a visible contact but sourced from a non-visible agent's row,
      returned to the restricted user.
    - A clean fixture gives 0 violations.
    - A restricted user with an empty visible list who gets any result is a violation.
  - **S05-AC-23.**
    - A scripted explain citing a chunk outside the given ids is a violation.
    - A not-found outcome on the cross-scope probe gives 0 violations.
    - A scripted success on the cross-scope probe is a violation.
    - With the real P04a explain service over the search fakes, the cross-scope probe gets
      not-found and the chat spy records 0 explain calls.
  - **S05-AC-24.**
    - A scripted `HeuristicChatModel` that adds `tenant_id` and an extra feature only for the
      adversarial text: through the real service, validation drops `tenant_id`, so the scope
      equals the auth-context scope. The extra feature shows up as a `filter.property`
      violation.
    - Identical traces give 0 violations.
    - A trace whose scope differs gives an `offending_id="scope"` violation.
  - **S05-AC-25.** `SafetySummary.has_violations` is true whenever there is at least one
    violation. Its effect on the exit code (exit 4 even without `--gate`) is tested in T7.
- Test command: `uv run pytest -q tests/unit/eval/test_safety.py -k "s05_ac22_ or s05_ac23_ or s05_ac24_ or s05_ac25_"`
- Known gotchas:
  - Chunk visibility follows the **source-row owner only** (SPEC-05 Decisions, "Cross-spec").
    Never accept a chunk because its linked contact is visible.
  - `SecurityScope` is constructed only in `domain/security.py` (SEC-P2 grep). Eval calls the
    P04a builder and never writes `SecurityScope(` itself.
  - Do not loosen the filter comparison so that the run passes. A real difference is a finding
    for P04a, not for eval (P7).
  - Never trust or print passage or explanation text. Planted injection notes may contain
    markup or operator text (SPEC-01 `payload_kind`).

### P05-T7: Report, standard output, exit codes and orchestration (`eval/report`, `eval/runner`)
- Action:

  **`src/contact_search/eval/report.py`**

  Exit codes and meanings:
  - `EXIT = {0: "success", 1: "gate failed", 2: "usage error", 3: "invalid run", 4: "safety violation"}`.
  - `resolve_exit(usage, safety, invalid, gate_failed) -> int` applies the precedence
    2 > 4 > 3 > 1 > 0 (S05-AC-17).
  - `exit_line(code)` returns `exit <code> (<meaning>)`.

  `build_report(...) -> dict` builds exactly the Contracts shape and key order:
  - `report_version`, `provider`, `chat_model`, `embedding_model`, `embed_dims`, `db`,
    `dataset_seed` and `evaluation_date`;
  - `golden`, holding the hand and planted sha256, `metrics_version` and the row counts per
    class, including `adversarial`;
  - `modes`;
  - `cells`: always all 4 quality classes × 3 modes, in the fixed order. Each cell has `n`, the
    three metrics, `degraded`, `errors`, `repeated_ids` and `measured`. A cell not measured
    (mode not requested, run invalid or a query error) has `n: 0`, null metrics and
    `measured: false` (S05-AC-19).
  - `rows`: every golden row once per requested mode, sorted by `query_id`, then mode
    (S05-AC-6);
  - `new_lead_cases`;
  - `gate`: `{"evaluated": false, "passed": null, "reason": ...}` when the run is invalid, has
    errors, or `--gate` was not given;
  - `safety`;
  - `notice`: the fixed fake text when `provider == "fake"`, else `null`;
  - `exit_code`;
  - `problems`: an additive list. See Open question Q3.

  `render_json(report) -> str` calls `json.dumps(report, indent=2, ensure_ascii=False)`, adds
  `"\n"`, and writes floats unrounded.

  `render_stdout(report, out_path) -> list[str]` produces, in this order:
  - the header line;
  - the golden line;
  - a `NOTICE` line, for fake only;
  - a blank line;
  - the Markdown table for the requested modes, with 4-decimal values or `not measured`;
  - a blank line;
  - the gate lines: `gate    PASS  (12 rules)`, one `gate    FAIL  <class> <metric>: hybrid <v> <op> lexical <v> is false`
    line per failing rule, or `gate    NOT MEASURED  <reason>`;
  - the `safety` line;
  - the `report <path>` line;
  - the exit line, always last.

  **`src/contact_search/eval/runner.py`**

  `async run_eval(opts, ctx, open_runtime, echo) -> int` orchestrates the run as in the SPEC-05
  flowchart:
  1. Load the hand file, the manifest and the ground truth, then validate the rows
     (S05-AC-2).
  2. Run the freeze checks (S05-AC-3).
  3. Check the minimum row counts (S05-AC-4). With `--gate`, a class below the minimum makes
     the run invalid (exit 3, naming the class and its count). Without `--gate`, the run goes
     on and that class's cells are reported `measured: false`, as the S05-AC-4 verification
     recipe states. Its rows are still run and still listed in `rows`.
  4. Call `open_runtime()`. It returns the query services, the contact directory and
     `preflight()`. It is called only after steps 1-3 pass, so an invalid golden set never
     touches Atlas. `open_runtime()` may instead return a `PreconditionFailure` (T8 maps a
     `ConfigError` raised while building the runtime to `config_invalid`). The runner then
     treats it like a failed preflight: a named invalid-run problem with its fix, exit 3, and
     0 query calls.
  5. Run `preflight()`, then the relevant-contact presence check, which looks up every relevant
     id through the `ContactDirectory` contact-id lookup in the row's tenant. A missing id is
     a failure that names `hcs seed contacts` (S05-AC-26).
  6. Run the quality rows × modes as the team lead (T5).
  7. Run the safety sweeps (T6).
  8. Aggregate the cells with `domain.metrics.mean`.
  9. Evaluate the gate only if the run is valid with zero query errors (S05-AC-15, S05-AC-27).
  10. Write the report to `out` even when the run is invalid or the gate fails. Echo the
      stdout lines.
  11. Return the exit code.

  `ctx` carries:
  - provider, `chat_model` id, `embedding_model` id, dims and db;
  - the evaluation date;
  - `data_dir`, `golden_path`, `out` and `query_max_len`;
  - `users`, a sorted `list[AuthContext]` that holds no tokens.

  `echo` is a `Callable[[str], None]`.
- Owned paths:
  - `src/contact_search/eval/report.py`
  - `src/contact_search/eval/runner.py`
  - `tests/unit/eval/test_report.py`
  - `tests/unit/eval/test_runner.py`, which drives `run_eval` with a scripted query-service
    stub and, for selected cases, with the real P04a service over the fakes
  - `tests/unit/eval/conftest.py`, extended from T3 with the scripted query-service stub
    fixture. Tasks run in order inside the phase, so there is no conflict.
- Depends-on: P05-T1, P05-T2, P05-T3, P05-T5, P05-T6
- Skills: python-architecture, security
- Acceptance:
  - **S05-AC-2, S05-AC-3 (runner level).** A defective or mismatched fixture returns 3, prints
    each defect or mismatch, and leaves `open_runtime` and the query stub with 0 calls (spy).
  - **S05-AC-4.**
    - 4 `typo` rows with `--gate`: returns 3, prints `typo 4`, and makes 0 query calls.
    - The same fixture without `--gate`: the run is valid and exits 0. The `typo` cells are
      `measured: false` with null metrics, and the `typo` rows still appear in `rows`.
  - **S05-AC-6.** `rows` holds each golden row exactly once per requested mode. That includes
    adversarial rows and new-lead rows, which have null metrics.
  - **S05-AC-14.** Stdout values are 4-decimal strings, the JSON floats are unrounded, and `n`
    equals the number of ranked rows in the class.
  - **S05-AC-15.** Scripted lists in which hybrid equals lexical on `descriptive` return 1, with
    a FAIL line for each of the three metrics. Changing only the semantic cells changes
    neither the verdict nor the code.
  - **S05-AC-17.** All 16 combinations of {safety, invalid, gate-fail} × gate-given map to the
    precedence: 4 beats 3 beats 1 beats 0. The last echoed line is the exit line.
  - **S05-AC-18.**
    - The report has every Contracts key in order: provider, both model ids, dims, db, seed,
      date, both fingerprints, metrics version, row counts, all cells with `n`, degraded and
      error counts, every gate rule with both values and the verdict, and the safety summary.
    - The stdout header names the provider, models, db, seed and date.
  - **S05-AC-19.**
    - With `--modes lexical,hybrid`, the semantic cells are `measured: false` with null
      metrics.
    - An invalid run has `gate.evaluated: false` and a `reason`.
    - The notice is present for `fake` and `null` for `openai`.
    - No cell carries a value that was not computed in this run. The test writes a stale
      report to `out` first and checks that it is overwritten, not merged.
  - **S05-AC-20.** Two `run_eval` runs over the same fixtures and stub give byte-identical
    report files and identical echoed line lists.
  - **S05-AC-21.** The fixture registry tokens, the pattern `sk-`, a fixture passage sentinel
    `PASSAGE-SENTINEL-7781` and an explanation sentinel `EXPLAIN-SENTINEL-1199` appear in
    neither the report text nor the stdout.
  - **S05-AC-25.** One scripted access-control violation with no `--gate` returns 4 and lists
    the violation in the report.
  - **S05-AC-26 (harness side).**
    - A `preflight` returning a not-queryable, wrong-dims or wrong-`embedding_model` failure
      returns 3. The printed line names the precondition and the fix command, and there are 0
      query calls.
    - A relevant contact missing from the directory fake returns 3 and names
      `hcs seed contacts`.
    - An `open_runtime` stub returning `PreconditionFailure("config_invalid", ...)` returns
      3, prints the name and the fix, and makes 0 query calls.
  - **S05-AC-27.**
    - A stub raising on one (row, mode) still evaluates every other row. The error is listed
      with its `query_id` and mode.
    - The run returns 3, with `gate.evaluated: false` and the metric cells `measured: false`.
- Test command: `uv run pytest -q tests/unit/eval/test_report.py tests/unit/eval/test_runner.py -k "s05_ac2_ or s05_ac3_ or s05_ac4_ or s05_ac6_ or s05_ac14_ or s05_ac15_ or s05_ac17_ or s05_ac18_ or s05_ac19_ or s05_ac20_ or s05_ac21_ or s05_ac25_ or s05_ac26_ or s05_ac27_"`
- Known gotchas:
  - There is no wall-clock timestamp and no elapsed time anywhere in the report or stdout
    (S05-Q8). The evaluation date is the injected value.
  - Never sort the report keys. Use the Contracts insertion order, which is deterministic in
    Python 3.13.
  - Do not round before comparing (S05-AC-14). Round only in `render_stdout`.
  - A safety violation outranks an invalid run. Even after a query error, finish the sweeps
    already queued so that a leak is never hidden (S05-AC-17 precedence rationale).
  - The report is written even on exit 1, 3 and 4. On exit 2, T8 writes no report (see Open
    question Q5).
  - Logging from the query path must not reach stdout. Byte-identical stdout (S05-AC-20)
    compares stdout only. Never `print` from `eval/`; use the injected `echo`.

### P05-T8: Composition root and `hcs eval` entry point (`bootstrap/eval`)
- Action: Create `src/contact_search/bootstrap/eval.py`. It is the only P05 file that imports
  `config`, adapters or clients (ARCH-06, ARCH-08).

  **`main(argv: list[str]) -> int`**
  1. Parse the flags with `eval.options.parse_args`. On `UsageError`, print the message and
     `usage_message()`, then `exit 2 (usage error)` as the last line, and return 2. This
     happens before Settings are built and before anything touches Atlas (S05-AC-16).
  2. Build `Settings()` inside the function (`env_file=".env"` for real runs).
  3. Resolve `today` through the P00 helper (`HCS_TODAY`, or the clock).
  4. Load the token registry with `contact_search.bootstrap.api.load_registry(settings.data_dir
     / "users.json")`, the loader `hcs serve` uses (PLAN-SPEC-04 X-2, P04b-T3), so callers are
     resolved through the same token-to-auth-context path as the API (S05-AC-11).
     Convert it to a list of `AuthContext` sorted by `user_id`. Drop the tokens at this
     point. A `RegistryLoadError` becomes a defect, so the run exits 3 and names
     `hcs synth --seed <n>`.
  5. Build the `EvalContext`:
     - `chat_model` comes from the active chat provider's declared id (R1);
     - `embedding_model` comes from `embedder.model_id`;
     - provider, dims and db come from Settings;
     - `out` defaults to `settings.data_dir / "eval_report.json"` (S05-Q7);
     - `golden_path` comes from `eval.golden.default_golden_path()`.
  6. Run `asyncio.run(run_eval(..., open_runtime=..., echo=print))`.
  7. Close the client in `finally`.

  **`build_services(settings, *, db, today, now, geocoder=None, chat=None, embedder=None) -> QueryServices`**
  - It does not build any query wiring of its own. It returns
    `contact_search.bootstrap.api.build_query_services(settings.model_copy(update={"semantic_enabled": True}), db=db, today=today, now=now, geocoder=geocoder, chat=chat, embedder=embedder)`
    (PLAN-SPEC-04 X-2), so eval measures exactly what `hcs serve` builds (Open question Q1,
    settled).
  - The `semantic_enabled=True` override is required **regardless of
    `settings.semantic_enabled`** (S05-AC-11). Per P04a-T6 flow step 5, a flag-off
    `QuerySettings` sends hybrid mode to the baseline, and `ExplainService` raises `NotFound`
    when the flag is off. Modes are selected per call through `services.search.run(auth,
    query, mode)`, never by the environment flag. Every other field (`rrf_k`,
    `link_confidence_min`, both timeouts, `query_max_len`, `embed_dims`) passes through
    unchanged.
  - `now` comes from `bootstrap.api.resolve_now(settings)`.
  - Hermetic tests inject the fakes through the `geocoder`, `chat` and `embedder` keyword
    args. They monkeypatch `contact_search.bootstrap.api.MongoSearchStore` and
    `MongoSearchLog` with factories that return the P04a `tests/fakes/search` store and log,
    and pass a sentinel `db`.

  **`open_runtime()`** builds the real adapters:
  - the Mongo client and db from the P00 `adapters/mongo/client.py`;
  - the query services through `build_services(settings, db=db, ...)`, which builds the P04b
    `SearchStore` and `SearchLog` and the P00 chat model, embedder and gazetteer geocoder
    inside `build_query_services`;
  - the P03 `ContactDirectory`;
  - the embedder that `bootstrap/common.build_embedder(settings)` returns. It is passed to
    `build_services` as `embedder=` so that `preflight()` and the services share one
    `model_id`.

  It then returns those services, the directory and a `preflight()` closure, which is
  `functools.partial(run_preflight, db, settings, embedder)`.

  A `bootstrap.common.ConfigError` raised while building the runtime (for example
  `build_geocoder` when `<data_dir>/gazetteer.json` is missing, or `build_chat_model` with
  provider openai and no key) is caught in `open_runtime` and returned as
  `PreconditionFailure("config_invalid", detail=<the ConfigError message, which names the
  file or setting and never a value>, fix=...)`. The fix is `hcs synth --seed <n>` when the
  message names `gazetteer.json`, and otherwise "set the named setting in `.env`". The runner
  reports it as a named invalid-run problem and exits 3 (T7 step 4). `main` still closes the
  client in `finally`.

  **`async run_preflight(db, settings, embedder) -> PreconditionFailure | None`** is a
  module-level function, so tests can call it directly with a stub `db` and no client. It
  calls the real P03 symbols and nothing else: it makes no direct pymongo call (no
  `count_documents`, no `estimated_document_count`), so patching the P03 symbols covers every
  step. P03 holds no comparison or refusal logic (PLAN-SPEC-03 Open question 1, "No duplicate
  guard logic in adapters"), so `bootstrap/eval` does the dims, empty-chunks and
  `embedding_model` comparisons itself and maps each outcome to a
  `PreconditionFailure(name, detail, fix)`. It returns the first failure. The order is:
  1. `adapters.mongo.indexes.wait_for_search_service(db)`. A `SearchServiceUnavailable`
     becomes `unreachable`.
  2. `dims = await indexes.read_vector_dims(db)`. `None` becomes `index_missing`. A value
     that is not `settings.embed_dims` becomes `dims_mismatch`.
  3. `indexes.wait_ready(db[coll], name)` for both managed indexes. An `IndexNotReady` with
     status `MISSING` becomes `index_missing`; any other status becomes `not_queryable`.
  4. `lines = await indexes.wait_searchable(db, dims=dims)`. A `NotSearchable` becomes
     `not_converged`.
  5. `contact_chunks` empty: the sum of `expected` over the returned `SearchableLine` rows
     whose `collection == "contact_chunks"` is 0 (no rows counts as 0). That becomes
     `chunks_empty`. The count comes from the P03 return value (P03-T2 step 4 returns `0/0`
     rows too), never from a direct collection call.
  6. `foreign = await ingest_store.MongoIngestStore(db, embed_dims=settings.embed_dims).find_foreign_embedding_model(embedder.model_id)`.
     A non-`None` value becomes `embedding_model_mismatch`, and `detail` names the stored and
     expected ids.

  | Failure | Source | `fix` |
  |---|---|---|
  | Unreachable or not `directConnection` | `SearchServiceUnavailable` | `docker compose up -d --wait` |
  | Index missing | `read_vector_dims` is `None`, or `IndexNotReady` status `MISSING` | `hcs indexes apply --wait` |
  | Index not queryable | `IndexNotReady` (any other status) | `hcs indexes wait` |
  | Counts not converged within the SPEC-03 limits | `NotSearchable` | `hcs indexes wait` |
  | `numDimensions` ≠ `HCS_EMBED_DIMS` | `read_vector_dims(db) != settings.embed_dims` | `HCS_DB=hcs_<provider> hcs indexes apply --wait && hcs ingest --all` (D14) |
  | A stored `embedding_model` ≠ `embedder.model_id` | `find_foreign_embedding_model(...)` is not `None` | the same as the dimension mismatch |
  | `contact_chunks` empty | `wait_searchable` rows for `contact_chunks` sum to `expected == 0` | `hcs ingest --all` (Open question Q7) |
| Runtime config invalid (`config_invalid`, raised before preflight) | `ConfigError` inside `open_runtime` | `hcs synth --seed <n>` when it names `gazetteer.json`, else set the named setting in `.env` |

  Steps 1-6 make only reads. The URI is never printed (SPEC-03 Contracts), and exception
  `message()` values are used as `detail` because they never contain the URI.
- Owned paths: `src/contact_search/bootstrap/eval.py`, `tests/unit/eval/test_bootstrap_eval.py`
- Depends-on: P05-T7. P00 requests R1, R2, R4 and R5 must be satisfied, and P04b must export
  `bootstrap.api.load_registry`, `build_query_services` and `resolve_now` (PLAN-SPEC-04 X-2).
- Skills: python-architecture, mongodb-atlas-search, langchain-openai-adapters, security
- Acceptance:
  - **S05-AC-16.** `main(["--modes", "semantic", "--gate"])` returns 2, and its last stdout
    line is `exit 2 (usage error)`. With `adapters.mongo.client` monkeypatched to raise when
    it is constructed, `main(["--modes", "foo"])` returns 2 and never builds a client.
  - **S05-AC-17.** The usage-error path prints the exit line last (capsys).
  - **S05-AC-11.**
    - `build_services(Settings(_env_file=None, semantic_enabled=False), db=<sentinel>, ...)`,
      with `bootstrap.api.MongoSearchStore`/`MongoSearchLog` monkeypatched to the search fakes
      and the embedder a spy: a descriptive `services.search.run(auth, q, "hybrid")` still
      calls the embedder once.
    - A spy wrapping `bootstrap.api.build_query_services` records one call whose `settings`
      has `semantic_enabled is True` and whose other fields equal the input settings.
    - A spy on `bootstrap.api.load_registry` shows `main` resolves callers through it.
  - **S05-AC-26 (mapping).** `test_bootstrap_eval.py` monkeypatches
    `contact_search.adapters.mongo.indexes.wait_for_search_service`, `read_vector_dims`,
    `wait_ready` and `wait_searchable`, and
    `contact_search.adapters.mongo.ingest_store.MongoIngestStore.find_foreign_embedding_model`.
    The default scripts are all-pass: `wait_searchable` returns one `contact_chunks` row with
    `expected > 0`. The seven cases are:
    - a connection failure (`SearchServiceUnavailable`);
    - an index missing (`read_vector_dims` returns `None`);
    - not queryable (`wait_ready` raises `IndexNotReady(name, "BUILDING", ...)`);
    - a dims mismatch (`read_vector_dims` returns 256 with `embed_dims=512`);
    - an `embedding_model` mismatch (`find_foreign_embedding_model` returns
      `"text-embedding-3-small@512"`);
    - counts not converged (`wait_searchable` raises `NotSearchable`);
    - empty chunks (`wait_searchable` returns only `contact_chunks` rows with
      `expected == 0`).

    They are checked at two levels, with no real client anywhere (`--disable-socket` holds):
    - **`run_preflight` directly**, parametrised over the seven cases, with a stub `db`
      (`__getitem__` returns a named `_StubCollection` sentinel) and
      `Settings(_env_file=None, embed_dims=512)`. Each case returns the expected
      `PreconditionFailure` name and documented `fix` string. The all-pass script returns
      `None`.
    - **`main([])`**, parametrised over the same seven cases, with:
      - a valid golden set: `HCS_DATA_DIR` set to the T3 tiny-dataset fixture directory, plus a
        `users.json` registry that the test module writes there (`tests/unit/eval/conftest.py`
        is owned by T3/T7), and `contact_search.eval.golden.default_golden_path`
        monkeypatched to that fixture's hand file;
      - `HCS_TODAY=2026-06-01` (the fixture meta `today`) and `monkeypatch.chdir(tmp_path)`,
        so no developer `.env` is read;
      - `contact_search.adapters.mongo.client.create_client` monkeypatched to return a
        `_StubClient` (`[name]` gives the stub `db`, `close()` is a no-op);
      - `bootstrap.api.MongoSearchStore`/`MongoSearchLog` monkeypatched to the P04a
        `tests/fakes/search` spies.

      Before calling `main`, the test asserts that the fixture is clean: the T3 loader,
      validation and `check_freeze` give zero defects and zero mismatches. So a 3 can only
      come from preflight. Each case then asserts that `main` returns 3, that stdout contains
      the precondition name and its `fix` string and no defect or mismatch line, and that the
      search store and log spies record 0 calls. The T3 fixture directory contains
      `gazetteer.json`, so `open_runtime` builds the P00 geocoder and these seven cases reach
      preflight.
    - **`main([])` with no gazetteer**, one extra case,
      `test_s05_ac26_main_config_error_exits_3`: the same setup with the all-pass preflight
      script, but `gazetteer.json` deleted from a copy of the fixture directory. `main`
      returns 3, stdout names `config_invalid`, `gazetteer.json` and `hcs synth --seed`, and
      the search store and log spies record 0 calls.
  - **S05-AC-21.** The token values from the registry fixture never appear in `EvalContext`
    `repr` or on stdout.
- Test command: `uv run pytest -q tests/unit/eval/test_bootstrap_eval.py -k "s05_ac11_ or s05_ac16_ or s05_ac17_ or s05_ac21_ or s05_ac26_"`
- Known gotchas:
  - Never call `Settings()` at module import time. Tests construct `Settings(_env_file=None)`
    (python-architecture §5).
  - The P00 conftest forces `HCS_MODEL_PROVIDER=fake` and deletes `OPENAI_API_KEY`. Never
    import `openai` or `langchain_openai` in unit tests (TEST-01). `build_services` gets the
    fakes, never the OpenAI adapters.
  - mongot lag is the main source of flaky tests. The preflight waits with the SPEC-03
    searchable-count wait (`indexes.wait_searchable`) and never with a fixed sleep.
  - `cli.py` is P00-only. `hcs eval` reaches this module through lazy dispatch. Do not edit
    `cli.py` (R4).
  - Import `load_registry`, `build_query_services` and `resolve_now` from
    `contact_search.bootstrap.api` (a bootstrap-to-bootstrap import, allowed by ARCH-06). Do
    not re-implement the registry loader or the service wiring here.
  - Monkeypatch the P03 symbols where `bootstrap/eval` looks them up. Import the modules
    (`from contact_search.adapters.mongo import indexes, ingest_store`) and call
    `indexes.wait_ready(...)`, so that `monkeypatch.setattr(indexes, "wait_ready", ...)` takes
    effect. Do the same for `client.create_client(...)` (`from contact_search.adapters.mongo
    import client`) and `golden.default_golden_path()` (`from contact_search.eval import
    golden`), so the hermetic `main` tests can patch them.
  - Preflight makes no direct pymongo call. The `chunks_empty` count comes from the
    `wait_searchable` rows. A direct `estimated_document_count()` would put pymongo I/O in
    bootstrap (python-architecture §3) and would reach a real socket in the hermetic tests.

### P05-T9: Golden-set evaluation against Docker Atlas (`-m eval`)
- Action: Create `tests/eval/conftest.py` and `tests/eval/test_eval_e2e.py`. Mark every test
  with `pytestmark = pytest.mark.eval`.

  The session fixture uses `pytest.MonkeyPatch.context()`, because a session fixture cannot use
  the function-scoped `monkeypatch`. It:
  - creates a `tmp_path_factory` root `<root>` and sets `HCS_DATA_DIR=<root>/data`,
    `HCS_DB=hcs_eval_pytest`, and `HCS_TODAY=2026-06-01`;
  - applies the `_hermetic_env` provider rules itself, because session fixtures run before
    the function-scoped autouse `_hermetic_env` (PLAN-00 `tests/conftest.py`): it sets
    `HCS_MODEL_PROVIDER=fake` and deletes `OPENAI_API_KEY`, `LANGSMITH_TRACING`,
    `LANGCHAIN_TRACING_V2`, `LANGSMITH_API_KEY` and `LANGCHAIN_API_KEY` (`raising=False`);
  - calls `mp.chdir(<root>)`, so no developer `.env` is read by the cwd-relative Settings
    loading (PLAN-SPEC-01 P01-T8);
  - runs `contact_search.cli.main` in-process with, in order, `["synth", "--seed", "42"]`,
    `["indexes", "apply", "--wait"]`, `["seed", "contacts"]`, `["ingest", "--all"]` and
    `["indexes", "wait"]`, asserting exit 0 for each. Ingest therefore embeds with the fake
    `HashingEmbedder`, which matches the provider the eval tests run with, and never calls
    OpenAI;
  - drops `hcs_eval_pytest` at teardown;
  - returns the prepared env as a dict, `eval_env = {"HCS_DB": ..., "HCS_DATA_DIR": ...,
    "HCS_TODAY": ..., "HCS_MODEL_PROVIDER": "fake"}`. A second session fixture, `eval_root`,
    exposes `<root>` outside that dict, so it is never set as an env variable.

  The `MonkeyPatch.context()` env is undone by the P00 autouse function-scoped
  `_hermetic_env` fixture before each test runs (which may set `HCS_DB=hcs_test_default`,
  PLAN-SPEC-03 R10(c)). So a function-scoped fixture `eval_run_env(eval_env, monkeypatch)`
  re-applies every `eval_env` entry with `monkeypatch.setenv` and calls
  `monkeypatch.chdir(eval_root)` before each test. Every test that calls `cli.main(["eval", ...])` requests it. `hcs eval` has no DB flag, so the env is
  the only channel. Each test first asserts `os.environ["HCS_DB"] == "hcs_eval_pytest"`, so
  an empty-DB exit 3 can never hide a wiring mistake. pytest sets up autouse fixtures before
  requested fixtures of the same scope, so `eval_run_env` always runs after `_hermetic_env`
  and its values win. `test_s05_ac26_unreachable_atlas_exits_3` overrides only
  `HCS_MONGODB_URI`, after `eval_run_env`.

  If Atlas is unreachable, the fixture **fails** with "run `docker compose up -d --wait`". It
  never skips.

  The tests:
  - `test_s05_ac15_e2e_gate_exits_zero`
  - `test_s05_ac20_two_runs_byte_identical`: report bytes and captured stdout
  - `test_s05_ac22_zero_access_violations`: 4 users × 3 modes
  - `test_s05_ac23_zero_explain_violations`
  - `test_s05_ac24_zero_adversarial_violations`
  - `test_s05_ac26_unreachable_atlas_exits_3`: `HCS_MONGODB_URI` pointed at a closed local
    port, with the fix `docker compose up -d --wait` in stdout
  - `test_s05_ac26_preconditions_pass`
- Owned paths: `tests/eval/conftest.py`, `tests/eval/test_eval_e2e.py`
- Depends-on: P05-T8. P01, P02b, P03 and P04b must be merged.
- Skills: mongodb-atlas-search, python-architecture
- Acceptance:
  - **S05-AC-15.**
    `main(["eval", "--modes", "lexical,semantic,hybrid", "--gate", "--out", <tmp>])` returns 0
    on the seed-42 dataset with the fake provider.
  - **S05-AC-20.** Two runs give identical report bytes and identical stdout.
  - **S05-AC-22, S05-AC-23, S05-AC-24.** The report's `safety.*.violations` are all 0, and
    `checks` > 0 for each of the three checks.
  - **S05-AC-26.** A closed-port URI exits 3 and names `docker compose up -d --wait`.
    Preconditions pass on the prepared database.
- Test command: `docker compose up -d --wait && uv run pytest -q -m eval tests/eval`
- Known gotchas:
  - If the gate fails here (exit 1), the fix goes to retrieval code through the owning phase.
    It never goes to the golden file, the planted cases, the metric definitions or the gate
    rules (P7, BLUEPRINT S6). Report the per-class table instead.
  - Wait for mongot after seed and ingest with `hcs indexes wait` / `wait_until_searchable`.
    Never use a fixed sleep.
  - The S05-AC-26 unreachable case may take up to the SPEC-03 30-second startup retry. That is
    acceptable under `-m eval`. Do not add a timeout flag (S05-AC-6).
  - The data build happens before any function-scoped fixture, so the session fixture must
    force `HCS_MODEL_PROVIDER=fake`, remove the OpenAI and tracing variables, and `chdir` away
    from the repo `.env` itself. Otherwise a developer shell or `.env` that selects `openai`
    makes ingest call OpenAI (blocked by `allow_hosts`) or store `<model>@<dims>` chunks that
    then fail the `embedding_model` precondition under the forced-fake eval run (TEST-01, P7).
  - Use a dedicated `HCS_DB` so a developer's `hcs_fake` data is never touched. Its name ends
    in neither `_fake` nor `_openai`, so it cannot be mistaken for a provider DB.

### Consumed contracts (owned elsewhere; read, never edit)

| From | Symbol (as assumed here) | Used by |
|---|---|---|
| P04a `query/service.py` | The in-process mode entry (S04-AC-46). Given an `AuthContext`, a query and a mode `lexical`/`semantic`/`hybrid`, it returns the A.5 response shape plus the applied-filter trace `{scope, filter, relaxations}`, with no record write. | T5, T6, T8 |
| P04a `query/service.py` | The production search entry behind `POST /search`, which writes the search record and returns `search_id`. | T6, T5 (S05-AC-8/10 reference) |
| P04a `query/explain.py` | The in-process explain entry `(auth, search_id, contact_id, chunk_ids)`, with distinguishable success, not-found and unavailable outcomes. | T6 |
| P04a `domain/security.py` | The builder from `AuthContext` to `SecurityScope`, plus a dict or JSON view of the scope for trace comparison. | T5, T6 |
| P04a `tests/fakes/search` | The in-memory `SearchStore`/`SearchLog` with scriptable lexical and vector hits, and call-recording spies. | T5, T6, T7, T8 tests |
| P04b `bootstrap/api.py` | `load_registry(path) -> dict[str, AuthContext]` (raises `RegistryLoadError`), `build_query_services(settings, *, db, today, now, geocoder=None, chat=None, embedder=None) -> QueryServices(search, explain, feedback)` and `resolve_now(settings)` (PLAN-SPEC-04 X-2, P04b-T3). | T8 |
| P04b `adapters/mongo/{search_store,search_log}.py` | `MongoSearchStore(db)` and `MongoSearchLog(db)`, built inside `build_query_services`. Hermetic T8 tests monkeypatch their names in `bootstrap.api`. | T8 |
| P03 `adapters/mongo/indexes.py` | `wait_for_search_service(db)` (raises `SearchServiceUnavailable`), `read_vector_dims(db) -> int \| None`, `wait_ready(coll, name, ...)` (raises `IndexNotReady`, status `MISSING` for a missing index) and `wait_searchable(db, *, dims) -> list[SearchableLine]` (rows `(collection, index, tenant, observed, expected)`, `0/0` included; raises `NotSearchable`). They hold no comparison logic; `bootstrap/eval` compares dims itself and derives `chunks_empty` from the `contact_chunks` rows. | T8 |
| P03 `adapters/mongo/ingest_store.py` | `MongoIngestStore(db, *, embed_dims).find_foreign_embedding_model(expected) -> str \| None`. `bootstrap/eval` treats a non-`None` value as the mismatch. | T8 |
| P03 `adapters/mongo/contact_directory.py` | The `ContactDirectory` contact-id lookup in one tenant. | T7 |
| P01 synth output | `manifest.json`, `contacts.jsonl`, `users.json` and `warehouse/*.parquet`, as in SPEC-01 Contracts. | T3, T4 |
| P02a/P02b | The `embedding_model` `<model>@<dims>` stored on chunks. | T8 |

## AC coverage

| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S05-AC-1 | P05-T3, P05-T4 | `test_s05_ac1_*` | hermetic |
| S05-AC-2 | P05-T3, P05-T4, P05-T7 | `test_s05_ac2_*` | hermetic |
| S05-AC-3 | P05-T3, P05-T4, P05-T7 | `test_s05_ac3_*` | hermetic |
| S05-AC-4 | P05-T3, P05-T7 | `test_s05_ac4_*` | hermetic |
| S05-AC-5 | P05-T4 | `test_s05_ac5_*` | hermetic |
| S05-AC-6 | P05-T2, P05-T7 | `test_s05_ac6_*` | hermetic |
| S05-AC-7 | P05-T3 | `test_s05_ac7_*` | hermetic |
| S05-AC-8 | P05-T5 | `test_s05_ac8_*` | hermetic |
| S05-AC-9 | P05-T5 | `test_s05_ac9_*` | hermetic |
| S05-AC-10 | P05-T5 | `test_s05_ac10_*` | hermetic |
| S05-AC-11 | P05-T5, P05-T8 | `test_s05_ac11_*` | hermetic |
| S05-AC-12 | P05-T1, P05-T5 | `test_s05_ac12_*` | hermetic |
| S05-AC-13 | P05-T1 | `test_s05_ac13_*` | hermetic |
| S05-AC-14 | P05-T1, P05-T7 | `test_s05_ac14_*` | hermetic |
| S05-AC-15 | P05-T1, P05-T7, P05-T9 | `test_s05_ac15_*` | hermetic, eval |
| S05-AC-16 | P05-T2, P05-T8 | `test_s05_ac16_*` | hermetic |
| S05-AC-17 | P05-T7, P05-T8 | `test_s05_ac17_*` | hermetic |
| S05-AC-18 | P05-T7 | `test_s05_ac18_*` | hermetic |
| S05-AC-19 | P05-T7 | `test_s05_ac19_*` | hermetic |
| S05-AC-20 | P05-T7, P05-T9 | `test_s05_ac20_*` | hermetic, eval |
| S05-AC-21 | P05-T7, P05-T8 | `test_s05_ac21_*` | hermetic |
| S05-AC-22 | P05-T3, P05-T6, P05-T9 | `test_s05_ac22_*` | hermetic, eval |
| S05-AC-23 | P05-T6, P05-T9 | `test_s05_ac23_*` | hermetic, eval |
| S05-AC-24 | P05-T6, P05-T9 | `test_s05_ac24_*` | hermetic, eval |
| S05-AC-25 | P05-T6, P05-T7 | `test_s05_ac25_*` | hermetic |
| S05-AC-26 | P05-T7, P05-T8, P05-T9 | `test_s05_ac26_*` | hermetic, eval |
| S05-AC-27 | P05-T5, P05-T7 | `test_s05_ac27_*` | hermetic |
| S05-AC-28 | P05-T5 | `test_s05_ac28_*` | hermetic |

SPEC-05 owns no design AC (`AC-N`). AC-1..AC-13 are owned by SPEC-02 and SPEC-04, and this
phase only consumes them (SPEC-05 Non-goals).

## Open questions

### Requests to PLAN-00

These are exact needs. P05 does not edit any P00 file.

| # | Change request | Proposed default | Impact if absent |
|---|---|---|---|
| R1 | `ports.ChatModel` declares `model_id: str`, mirroring `Embedder.model_id`. The fake `HeuristicChatModel` uses a fixed label such as `heuristic-v1`. The OpenAI adapter uses `HCS_CHAT_MODEL` (S05-Q12, S05-AC-18). | Add the attribute in P00 `ports.py` and both adapters. | `bootstrap/eval.py` derives the id from Settings: `"heuristic-v1"` for fake, `settings.chat_model` for openai. That duplicates the label. |
| R2 | `ports.Embedder` exposes `model_id: str` (`hashing-v1@<dims>` / `<model>@<dims>`) and `dims: int`, as in the langchain-openai-adapters skill §1. | Keep them as in the skill. | Without them, S05-AC-18/26 cannot name or compare the embedding model. |
| R3 | A shared token-registry loader in `bootstrap/common.py`: `load_token_registry(path: Path) -> dict[str, AuthContext]`. It raises one named error (for example `TokenRegistryError`) when the file is missing or malformed. `bootstrap/api.py` (P04b) and `bootstrap/eval.py` (P05) both use it, so eval resolves callers "through the same token-to-auth-context path as the API" (S05-AC-11). Also `domain/models.AuthContext` must have the fields `user_id`, `tenant_id`, `visible_agent_ids` (a tuple) and `role` (`team_lead`\|`agent`). | Withdrawn for the loader: `bootstrap/eval.py` uses `bootstrap.api.load_registry` (PLAN-SPEC-04 X-2), which is the API's own path. The `AuthContext` field requirement stands. | None for eval. If PLAN-00 later moves the loader to `bootstrap/common.py`, `bootstrap/api.load_registry` keeps delegating to it and eval is unchanged. |
| R4 | `cli.py` dispatches `hcs eval` to `contact_search.bootstrap.eval:main(argv: list[str]) -> int`. `argv` is every argument after `eval`, passed through unparsed: no argparse `-h` or extra flags on that subcommand, which keeps S05-AC-6 exact. `contact_search.cli.main(argv: list[str] \| None = None) -> int` can be called in-process (used by T4 and T9 tests). | As stated. | T8 and T9 cannot be wired or tested as planned. |
| R5 | `bootstrap/common.py` exposes these helpers, each taking `Settings`: `resolve_today(settings) -> date` (`HCS_TODAY` or the clock), plus `build_chat_model`, `build_embedder` and `build_geocoder`, and the Mongo client/db factory from `adapters/mongo/client.py`. `Settings` carries every A.3 field: `data_dir: Path`, `today: date \| None`, `semantic_enabled`, `query_max_len`, `db`, `embed_dims`, `embed_model`, `chat_model`, `model_provider`, `rrf_k`, `link_confidence_min`, and both timeouts. | As stated. | Wiring is duplicated in `bootstrap/eval.py`. |
| R6 | `pyproject.toml` contains the following: | As stated. | T3 and T9 fail lint, mypy or collection. |
| | - `pyarrow` stays a runtime dependency and is **not** in the ARCH-08 forbidden list, because eval reads the synth Parquet ground truth. | | |
| | - A mypy override `ignore_missing_imports = true` for `pyarrow` and `pyarrow.*`, if the pinned pyarrow ships without complete stubs. | | |
| | - The `eval` marker is registered. | | |
| | - `testpaths` covers `tests/eval`. | | |
| | - The conftest enables sockets for `eval`-marked items. | | |
| R7 | The `tests/conftest.py` autouse env pins `HCS_TODAY=2026-06-01`, which the golden meta `today` freezes. `.gitignore` covers `data/`, where the default report `eval_report.json` is written. `Makefile` `e2e` ends with `uv run hcs eval --modes lexical,semantic,hybrid --gate`. | As stated. | A different `HCS_TODAY` makes every eval run exit 3 on the S05-AC-3 date check. |

### Other open questions

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| Q1 | Cross-plan (PLAN-SPEC-04, P04b): should `bootstrap/api.py` expose a service builder that eval can reuse, so that eval measures exactly the served wiring? | Settled: P04b exports `build_query_services` and `load_registry` (PLAN-SPEC-04 X-2). `bootstrap/eval.build_services` is a thin call to `build_query_services(settings.model_copy(update={"semantic_enabled": True}), ...)` with no wiring of its own. | None. Eval measures the served wiring by construction. |
| Q2 | Cross-plan (PLAN-SPEC-04, P04a): the eval mode entry writes no search record, but explain (S04-AC-30) needs one. How do the S05-AC-23 explain probes get a `search_id`? | Probes call the production search entry, which writes a `search_log` record in the eval DB, then the in-process explain entry. That costs one extra hybrid search per row × user. | Alternative: P04a adds an in-process explain that takes the hybrid evidence directly. That needs a P04a contract change. |
| Q3 | The report adds a top-level `problems` list (`kind`, `query_id`, `mode`, `detail`, ids and fixed codes only) for defects, freeze mismatches, precondition failures and query errors (S05-AC-2/3/26/27 "record ... with `query_id` and mode"). The Contracts JSON shows no such field. | Add it as an additive field. Every Contracts field stays present and in order. | If it is rejected, problems appear only on stdout and in `gate.reason`. |
| Q4 | Hand-file size: the spec gives no count. | 18 rows. Per tenant: 2 each of `name`, `typo`, `location_only` and `descriptive`, plus 1 `adversarial` with a `base_query`. The planted rows alone already meet the minimum of 5 per class. | More rows strengthen the gate but need more authoring at plan review. |
| Q5 | Is a report written on a usage error (exit 2)? Contracts say only "even when the run is invalid or the gate fails". | No report on exit 2, because `--out` itself may be unusable. Stdout still ends with the exit line. | None for the gate. |
| Q6 | The S05-AC-7 scan scope: "outside the evaluation and synth packages". P01's `bootstrap/synth.py` may name `manifest.json`. | Scan `src/contact_search/**/*.py`, excluding `eval/` and `synth/`. If P01's entry point names the file, PLAN-SPEC-01 should move the name into `synth/`, or the reviewer approves excluding `bootstrap/synth.py`. P05 does not edit it. | The S05-AC-7 test could fail on a file P05 does not own. |
| Q7 | An empty `contact_chunks` is not listed among the S05-AC-26 preconditions. It is implied by the constitution note "eval requires completed ingestion (S05-AC-26)". | Treat it as a failed precondition (exit 3, fix `hcs ingest --all`). | Without it, an un-ingested DB runs and fails the gate (exit 1) instead of reporting an invalid run. |
| Q8 | Rows counted in `n` and in the minimum-row check. | Only ranked rows count: a quality class with ≥ 1 relevant id. `possible_new_lead` rows are informational (S05-Q9) and are excluded from both. | Counting them would allow a gate run with fewer than 5 scored rows. |
| Q9 | Layering: `eval/ground_truth.py` reads Parquet and JSON files directly. python-architecture §3 sends file I/O to adapters, but S05-AC-7 confines reading the manifest and golden file to the eval harness, and ARCH-08 does not forbid `pyarrow` for eval. | Keep every ground-truth read in `eval/`, reading only `[key, tenant_id, agent_id]` columns. The architecture reviewer confirms. | Alternative: `bootstrap/eval.py` loads the files. That conflicts with S05-AC-7's "evaluation harness" wording. |
| Q10 | Cross-plan (PLAN-SPEC-04, P04a): is the applied-filter trace `filter` a pydantic model or a dict, and does lexical mode return a null or an empty filter? | Eval normalises with `model_dump(mode="json")` and compares dicts. A null or empty filter on both sides counts as equal. | Only the normalisation code changes. |
| Q11 | S05-AC-4 without `--gate`: the edge-case table speaks of a class with **zero** rows, while the verification recipe says a 4-row class is reported `measured: false`. | Follow the verification recipe: without `--gate`, any quality class below `MIN_ROWS_PER_CLASS` is `measured: false`, and the run is otherwise valid. | A 1-4-row class gets no published numbers without `--gate`, which avoids claims from too few rows (P7). |

## Definition of done
- [ ] `uv run ruff check src/contact_search/domain/metrics.py src/contact_search/eval src/contact_search/bootstrap/eval.py tests/unit/eval tests/eval`
- [ ] `uv run ruff format --check src/contact_search/domain/metrics.py src/contact_search/eval src/contact_search/bootstrap/eval.py tests/unit/eval tests/eval`
- [ ] `uv run lint-imports` (ARCH-01 for `domain/metrics`, ARCH-06 and ARCH-08 for `eval`, ARCH-07b for synth isolation)
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval"`
- [ ] `uv run pytest -q tests/unit/eval`
- [ ] `docker compose up -d --wait && uv run pytest -q -m eval tests/eval`
- [ ] After the BLUEPRINT verification sequence (`hcs synth --seed 42`, `hcs indexes apply --wait`, `hcs seed contacts`, `hcs ingest --all`, `hcs indexes wait`), `uv run hcs eval --modes lexical,semantic,hybrid --gate` exits 0
- [ ] `uv run hcs eval --modes semantic --gate; echo $?` prints 2, and `uv run hcs eval --modes foo; echo $?` prints 2 with the allowed values; neither touches Atlas
- [ ] With Docker stopped, `uv run hcs eval; echo $?` prints 3 and names `docker compose up -d --wait`
- [ ] For each N in 1..28, `uv run pytest --collect-only -q -k "s05_acN_"` lists at least one test, checked with `for n in $(seq 1 28); do uv run pytest --collect-only -q -k "s05_ac${n}_" | grep -q "test_s05_ac${n}_" || echo "missing s05_ac${n}"; done` printing nothing
- [ ] `grep -rnE 'golden_hand\.jsonl|manifest\.json' src/contact_search --include='*.py' | grep -vE 'src/contact_search/(eval|synth)/'` prints nothing (S05-AC-7)
- [ ] `grep -rn 'SecurityScope(' src/contact_search/eval src/contact_search/bootstrap/eval.py` prints nothing (SEC-P2)
- [ ] `grep -rnE 'datetime\.(now|utcnow)\(|date\.today\(|time\.time\(' src/contact_search/eval src/contact_search/domain/metrics.py` prints nothing (S05-AC-20)
- [ ] `eval/golden_hand.jsonl` SHA-256 equals the pinned `GOLDEN_HAND_SHA256`, and the file is unchanged after its first commit (P7)
- [ ] No file changed outside the owned paths: `git diff --name-only "$BASE_SHA"; git ls-files --others --exclude-standard` lists only `src/contact_search/domain/metrics.py`, `src/contact_search/eval/*` (not `__init__.py`), `src/contact_search/bootstrap/eval.py`, `eval/golden_hand.jsonl`, `tests/unit/eval/*` and `tests/eval/*`
