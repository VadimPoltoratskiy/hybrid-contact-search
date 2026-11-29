# Verification: PLAN-SPEC-05 Offline evaluation and release gate (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-05.md   **Phase(s):** P05   **BASE_SHA:** 247c10844277dbf03d7eac96d4d3dc8395ac7f4d

## Summary

| Status | Count |
|---|---|
| Implemented | 9 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 3 |
| Orphaned changes | 0 |

Phase-wide: ruff check pass (owned paths and `src tests`), ruff format --check pass (26 files already formatted), mypy pass (82 source files, no issues), lint-imports pass (10 kept, 0 broken, ARCH-08 KEPT).
Hermetic suite `uv run pytest -q -m "not integration and not eval"`: 928 passed (1 warning from P00's intentional `test_s00_ac9_tcp_blocked_for_unmarked_tests`, not P05).
`uv run pytest -q tests/unit/eval`: 180 passed. Docker Atlas was up (healthy). `uv run pytest -q -m eval tests/eval`: 7 passed in 64s.

AC coverage loop (DoD): `for n in 1..28: pytest --collect-only -k "s05_acN_"` printed nothing missing. Collected per AC (all markers):
ac1=5 ac2=25 ac3=12 ac4=3 ac5=3 ac6=3 ac7=2 ac8=5 ac9=4 ac10=7 ac11=2 ac12=3 ac13=5 ac14=4 ac15=7 ac16=19 ac17=18 ac18=2 ac19=1 ac20=2 ac21=2 ac22=17 ac23=4 ac24=3 ac25=2 ac26=24 ac27=2 ac28=1.

## Per-task status

### P05-T1: Metric definitions and gate rules (`domain/metrics`)
- **Status:** Implemented
- **Files:** `src/contact_search/domain/metrics.py`: exists; `tests/unit/eval/test_metrics.py`: exists
- **Criteria:**
  - Constants `METRICS_VERSION="1"`, `CUTOFF=10`, `QUALITY_CLASSES`, `MIN_ROWS_PER_CLASS=5`, `GATE_METRICS`, `GATE_RULES`: PASS (metrics.py:18-28)
  - `relevance_vector`, `recall_at_k`, `reciprocal_rank`, `ndcg_at_k` (uses `math.log2`), `first_relevant_rank`, `mean`, `evaluate_gate`, frozen `GateRuleResult`: PASS (metrics.py:36-120). Imports are stdlib only.
  - S05-AC-12/13/14/15: PASS. Tests use `math.isclose(rel_tol=1e-12)` and the 0.50004 vs 0.50001 case.
  - Note: the `GateRuleResult` field is named `cls`, because `class` is a Python keyword. This is not a gap.
- **Tests:** 13 collected; the plan's command passed (`13 passed`)

### P05-T2: `hcs eval` flag parsing (`eval/options`)
- **Status:** Implemented
- **Files:** `src/contact_search/eval/options.py`, `tests/unit/eval/test_options.py`: exist
- **Criteria:**
  - `ALLOWED_MODES`, frozen `EvalOptions`, `UsageError`, `parse_args`, `usage_message`: PASS
  - `_Parser(prog="hcs eval", add_help=False, allow_abbrev=False, exit_on_error=False)` with `error()` raising `UsageError`: PASS (options.py:32-41)
  - S05-AC-6: PASS. The test introspects `parser._actions`.
  - S05-AC-16: PASS
- **Tests:** 17 collected; the plan's command passed (`17 passed`)

### P05-T3: Golden set loading, validation, freeze checks and synth ground truth
- **Status:** Implemented
- **Files:** `eval/golden.py`, `eval/ground_truth.py`, `tests/unit/eval/{conftest,test_golden,test_ground_truth,test_isolation}.py`: all exist
- **Criteria:**
  - `GOLDEN_HAND_FILE`, `MANIFEST_FILE`, `default_golden_path` (`parents[3]`), `GoldenRow.ranked`, `load_hand`, `derive_planted`, `planted_fingerprint` (`sort_keys`, compact separators), `validate_rows`, `check_freeze`, `check_min_rows`, `file_sha256`: PASS
  - `SOURCE_KEYS` with the 6 sources and key columns, `pq.read_table(columns=[key,"tenant_id","agent_id"])`, `contact_visible`, `chunk_visible`, `out_of_scope_chunk_ids`: PASS
  - S05-AC-1/2/3/4/7 and the `s05_ac22_ground_truth_*` tests: PASS
  - Notes (not gaps): `load_manifest` and `ManifestMissing` are in `golden.py`, not `ground_truth.py`. A missing hand file is returned as a `Defect` instead of raising `GoldenFileMissing`. Both still satisfy the S05-AC-2 test.
- **Tests:** 45 collected; the plan's command passed (`45 passed`)

### P05-T4: Author and freeze `eval/golden_hand.jsonl`, and pin its hash
- **Status:** Implemented
- **Files:** `eval/golden_hand.jsonl`, `tests/unit/eval/test_golden_pin.py`, `tests/unit/eval/test_golden_seed42.py`: exist
- **Criteria:**
  - The file has 19 lines: 1 meta row plus 18 query rows, `H-001`..`H-016`, `H-A01` and `H-A02`. Each of 2 tenants has 2 rows each of name, typo, location_only and descriptive, plus 1 adversarial row with a `base_query`: PASS
  - The meta row has seed 42, today 2026-06-01, a 64-hex `planted_sha256` and metrics_version "1": PASS
  - LF-only line endings with a trailing newline: PASS
  - S05-AC-5: PASS. `shasum` gives `c40d2197...a788c`, which equals `GOLDEN_HAND_SHA256` (test_golden_pin.py:11).
  - Plan step 4, the per-row derivation rule in the handback report: NOT CHECKABLE from files.
- **Tests:** 8 collected; the plan's command passed (`8 passed`)

### P05-T5: Mode execution and per-row scoring (`eval/modes`)
- **Status:** Implemented
- **Files:** `src/contact_search/eval/modes.py`, `tests/unit/eval/test_modes.py`: exist
- **Criteria:**
  - `ModeOutcome` fields: PASS
  - `run_mode`, which catches `Exception` around the query call only: PASS
  - `score_row`, `new_lead_hit`, `team_lead_for`, and `model_dump` normalisation: PASS
  - No `asyncio.gather` anywhere in `eval/`: PASS
  - S05-AC-8/9/10/11/12/27/28: PASS
- **Tests:** 19 collected; the plan's command passed (`19 passed`)

### P05-T6: Safety sweeps (`eval/safety`)
- **Status:** Implemented
- **Files:** `src/contact_search/eval/safety.py`, `tests/unit/eval/test_safety.py`: exist
- **Criteria:**
  - `Violation(check, query_id, mode, user_id, offending_id)`: PASS
  - `SafetySummary.has_violations` and a sorted violation list: PASS
  - Access, explain-probe, cross-scope and adversarial sweeps, with users sorted by `user_id`: PASS
  - No `SecurityScope(` in eval: PASS
  - S05-AC-22/23/24/25: PASS
- **Tests:** 11 collected; the plan's command passed (`11 passed`)

### P05-T7: Report, standard output, exit codes and orchestration
- **Status:** Implemented
- **Files:** `eval/report.py`, `eval/runner.py`, `tests/unit/eval/test_report.py`, `tests/unit/eval/test_runner.py`: exist
- **Criteria:**
  - `EXIT`, `resolve_exit`, `exit_line`, `build_report` with keys in Contracts order (`report_version`..`problems`), `render_json` and `render_stdout`: PASS
  - `run_eval` calls `open_runtime()` only after the golden checks and the `hcs seed contacts` presence check: PASS
  - No `print(` in `eval/`: PASS
  - The test covers all 16 combinations through `itertools.product(..., repeat=4)`: PASS
  - The sentinels `PASSAGE-SENTINEL-7781`, `EXPLAIN-SENTINEL-1199` and `sk-` are asserted absent: PASS
  - S05-AC-2/3/4/6/14/15/17/18/19/20/21/25/26/27: PASS
- **Tests:** 42 collected (1 deselected); the plan's command passed (`42 passed, 1 deselected`)

### P05-T8: Composition root and `hcs eval` entry point (`bootstrap/eval`)
- **Status:** Implemented
- **Files:** `src/contact_search/bootstrap/eval.py`, `tests/unit/eval/test_bootstrap_eval.py`: exist
- **Criteria:**
  - `main`, `build_services` (calls `api_boot.build_query_services(settings.model_copy(update={"semantic_enabled": True}), ...)`), `run_preflight` with all 7 failure names and fixes, `config_invalid` mapping, `functools.partial(run_preflight, db, settings, embedder)`, `api_boot.load_registry`, `api_boot.resolve_now`, `mongo_client_module.create_client`, `golden.default_golden_path()`, `REPORT_FILE="eval_report.json"`, and `client.close()` in `finally`: PASS
  - S05-AC-11:
    - the embedder is called once (`embed_query`);
    - the `build_query_services` spy sees `semantic_enabled is True` and the other fields equal;
    - the `load_registry` spy shows `registry_calls == [data_dir/"users.json"]`.

    PASS
  - S05-AC-16/17/21/26: PASS
  - CLI: `uv run hcs eval --modes semantic --gate` gives rc=2, and `uv run hcs eval --modes foo` gives rc=2. Both print the allowed values and end with `exit 2 (usage error)`: PASS
- **Tests:** 24 collected; the plan's command passed (`24 passed`)

### P05-T9: Golden-set evaluation against Docker Atlas (`-m eval`)
- **Status:** Implemented
- **Files:** `tests/eval/conftest.py`, `tests/eval/test_eval_e2e.py`: exist
- **Criteria:**
  - `pytestmark = pytest.mark.eval`: PASS
  - The dedicated `HCS_DB=hcs_eval_pytest`, asserted in every test: PASS
  - The fixture fails rather than skips: PASS
  - All 7 named tests are present: PASS
  - S05-AC-15/20/22/23/24/26 (e2e): PASS
- **Tests:** 7 collected; `docker compose up -d --wait && uv run pytest -q -m eval tests/eval` passed (`7 passed in 64.21s`)

### Definition-of-done extras
- AC-7 grep (`golden_hand.jsonl|manifest.json` outside eval/synth): printed nothing. PASS
- SEC-P2 grep (`SecurityScope(` in eval and bootstrap/eval): printed nothing. PASS
- Clock grep (`datetime.now|date.today|time.time` in eval and metrics): printed nothing. PASS
- `src/contact_search/eval/__init__.py` is 0 bytes and was not edited. PASS
- NOT CHECKABLE: `uv run hcs eval --modes lexical,semantic,hybrid --gate` against the developer default DB after the full BLUEPRINT sequence. It was not run, to avoid touching the developer DB and `.env`. The equivalent run in `hcs_eval_pytest` (`test_s05_ac15_e2e_gate_exits_zero`) passes.
- NOT CHECKABLE: "With Docker stopped, `hcs eval` exits 3". Docker was not stopped, because it is shared state. The equivalent closed-port test `test_s05_ac26_unreachable_atlas_exits_3` passes.

## Orphaned changes
- None. `git diff --name-only BASE_SHA` is empty. Every untracked file is under the P05 owned paths: `domain/metrics.py`, `eval/*` (not `__init__.py`), `bootstrap/eval.py`, `eval/golden_hand.jsonl`, `tests/unit/eval/*` and `tests/eval/*`. `pyproject.toml` and `uv.lock` are unchanged. `eval/golden_hand.jsonl` is new and not yet committed, so it is not a change to frozen data.

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |

Not-checkable items, which do not block PASS:
- P05-T4 step 4: the derivation-rule handback is not file-checkable.
- DoD: the default-DB `hcs eval --gate` run. It is covered by the passing e2e equivalent.
- DoD: the Docker-stopped exit 3. It is covered by the passing closed-port e2e test.
