# Verification: PLAN-SPEC-04-tiered: Tiered relaxation union and (tier, score) ordering (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-04-tiered.md   **Phase(s):** P04d   **BASE_SHA:** 588ab65

## Summary

| Status | Count |
|---|---|
| Implemented | 4 (T1, T2, T3, T4) |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 (Docker was up; integration and eval ran) |
| Orphaned changes | 0 from P04d (2 upstream SDD artifacts noted below, not implementation scope creep) |

Phase-wide checks:
- `uv run ruff check <5 owned files>`: pass ("All checks passed!")
- `uv run ruff format --check <5 owned files>`: pass ("5 files already formatted")
- `uv run mypy src`: pass ("Success: no issues found in 82 source files")
- `uv run lint-imports`: pass ("Contracts: 10 kept, 0 broken.")
- `uv run pytest -q -m "not integration and not eval"`: pass (1058 passed, 217 deselected)

## Per-task status

### P04d-T1: Tiered union and (tier, score) ordering (domain)
- **Status:** Implemented
- **Files:** `src/contact_search/domain/fusion.py`: exists; `tests/unit/query/test_fusion.py`: exists
- **Criteria:**
  - `TieredHit` frozen dataclass with `tier`, `hit`, `chunk_id`/`score` properties: PASS. `fusion.py:41 @dataclass(frozen=True)`, `:42 class TieredHit`, `:52 def chunk_id(self) -> str`, `:56 def score(self) -> float`
  - `_tier_order` replaces `_by_score_then_chunk`: PASS. `:82 def _tier_order(h: TieredHit) -> tuple[int, float, str]` returns `(h.tier, -h.score, h.chunk_id)`; grep `_by_score_then_chunk`: no match
  - `tiered_union(tagged, *, limit)`: PASS. `:87`; sorts by `_tier_order`, `setdefault` per chunk_id, re-sorts, caps after ordering
  - `ContactGroup.best_tier` / `chunks: tuple[TieredHit, ...]`, `Grouping.lead_candidates: tuple[TieredHit, ...]`: PASS. `:60-71`
  - `group_chunks` sorts by `_tier_order` then dedupes: PASS. `:113 for hit in sorted(hits, key=_tier_order)`
  - `semantic_ranking` key `(best_tier, -best_score, contact_id)`: PASS. `:143`
  - `top_evidence` / `possible_new_leads` / `_passage` on `TieredHit`: PASS. `:232`, `:239`, `:244`
  - `rrf`, `lexical_ranking`, `has_content_beyond_place`, `is_place_only_lexical`, `choose_lexical_fusion` unchanged: PASS. `git diff 588ab65 -- fusion.py` changed lines: no match on any of those defs
  - Docstrings cite S04-AC-50..52, S04-Q24, ADR-013: PASS. `:16-18`, `:88`, `:102`, `:137`, `:240`, `:245`
  - Domain purity: imports are `collections.abc`, `dataclasses`, `typing`, `contact_search.domain.models` only; lint-imports green
  - `_hit` helper returns `TieredHit` (tier 0 default): PASS. `test_fusion.py:47`. Removed lines in the test diff are the docstring, and the old `_hit` signature only (no assertion removed)
- **Tests:** `-k "test_s04_ac50_ or test_s04_ac51_ or test_s04_ac52_"` in test_fusion.py collected 13 (all 12 plan-named tests plus `test_s04_ac51_group_chunks_keeps_strictest_tier_without_union`). Plan test command: `48 passed in 0.05s`

### P04d-T2: Tag each vector call with its tier (application)
- **Status:** Implemented
- **Files:** `src/contact_search/query/semantic.py`: exists; `tests/unit/query/test_semantic.py`: exists
- **Criteria:**
  - imports `TieredHit`, `tiered_union`: PASS. `from contact_search.domain.fusion import Grouping, TieredHit, group_chunks, tiered_union`
  - tagging after every call with `tier=len(relaxations)`: PASS. Two `tagged.extend(TieredHit(tier=len(relaxations), hit=h) for h in hits)` lines, after the initial call and after each step call
  - threshold on the latest call's `hits`: PASS. `if len(hits) >= RELAXATION_THRESHOLD:  # the latest call, never the union`
  - `union = tiered_union(tagged, limit=VECTOR_LIMIT)` then `group_chunks(union, ...)`, inside the timeout before hydrate: PASS (diff lines `+union = ...`, `+grouping = group_chunks(union, ...)`, before `stage = "hydrate"` in the diff ordering)
  - `SemanticOutcome.hits: tuple[TieredHit, ...]` holds `union`: PASS. `hits=union`
  - module docstring updated (S04-AC-50, S04-AC-53): PASS
- **Tests:** the 8 plan-named `test_s04_ac50_*` / `test_s04_ac53_*` tests in test_semantic.py were collected. Plan test command: `16 passed, 13 deselected in 0.21s`

### P04d-T3: Service-level regression (H-007 shape) and fusion on tiered ranks
- **Status:** Implemented
- **Files:** `tests/unit/query/test_service_hybrid.py`: exists. No source change, as planned (`query/service.py` is not in `git diff --name-only 588ab65`)
- **Criteria:**
  - `test_s04_ac51_h007_strict_tier_outranks_looser_hits` asserts relaxations `("widen_geohash5", "drop_features")`, 3 vector calls, 1 embed, 1 lexical, `H007_ORDER`, ranks 1..4, scores `0.0 + 1/(60+i)`, first evidence `STRICT_ID`; the comment cites the untiered order `[DANA, LEE, PRIYA, MARIA]`: PASS (`test_service_hybrid.py:352-363`)
  - the other 5 plan-named tests are present: PASS (collected)
- **Tests:** collected 6 in test_service_hybrid.py (`test_s04_ac51_h007_strict_tier_outranks_looser_hits`, `test_s04_ac51_set_fusion_uses_tiered_semantic_ranks`, `test_s04_ac51_positional_fusion_uses_tiered_semantic_ranks`, `test_s04_ac52_evidence_and_leads_tier_order_in_response`, `test_s04_ac50_tiered_response_deterministic`, `test_s04_ac53_trace_relaxations_unchanged`). Plan test command (`tests/unit/query -k ...`): `71 passed, 160 deselected in 0.44s`

### P04d-T4: Full regression, integration and eval gate
- **Status:** Implemented (verification-only task; no owned files)
- **Criteria:**
  - Hermetic suite: PASS. `1058 passed, 217 deselected, 1 warning in 24.91s`
  - Integration regression (end_to_end, pipelines, access_control, planted): PASS. `44 passed in 8.64s`
  - Full integration suite: PASS. `210 passed, 1065 deselected, 1 warning in 143.77s`
  - Fake eval gate (`--out` written to the session scratchpad via `TMPDIR`): PASS. `gate PASS (12 rules)`, `safety access_control 0/1008 explain 0/204 adversarial 0/72`, `exit 0`. Descriptive hybrid 1.0000/0.9773/0.9832, location_only hybrid 1.0000/0.5750/0.6854, location_only semantic MRR 0.1075. These match the plan's measured numbers (Open questions #6)
  - Comparison script: PASS. Printed `name/typo unchanged, descriptive not lower`, exit 0
  - `data/eval_report.json` not overwritten: PASS. md5 `c60f0ed1f73a6b32145831d3134dc098` before and after the gate run
  - Eval suite: PASS. `uv run pytest -q -m eval tests/eval`: `7 passed in 65.11s`
- **Tests:** DoD collect-only `-k "test_s04_ac50_ or test_s04_ac51_ or test_s04_ac52_ or test_s04_ac53_"`: `27/1275 tests collected`, covering all three owned test files and including `test_s04_ac51_h007_strict_tier_outranks_looser_hits`

## Orphaned changes

`git diff --name-only 588ab65` plus untracked files:

- `src/contact_search/domain/fusion.py`, `src/contact_search/query/semantic.py`, `tests/unit/query/test_fusion.py`, `tests/unit/query/test_semantic.py`, `tests/unit/query/test_service_hybrid.py`: owned by P04d
- `plans/PLAN-SPEC-04-tiered.md` (untracked): the plan under verification (implementation-planner output). Not implementation scope creep
- `specs/SPEC-04-query-api.md` (modified, +85/-?): outside P04d's owned paths. It is the SDD spec amendment that adds S04-AC-50..S04-AC-53, S04-Q24 and the ADR-013 references, and the plan cites it (plan line 2). The mtimes show it came before the plan and the code: spec 22:12:01, plan 22:23:46, `fusion.py` 22:25:04. It belongs to the spec-creator step, not to the P04d implementer, so it does not block this phase. The user should still know that it is uncommitted and goes into the same checkpoint commit

There were no changes to `pyproject.toml`, `uv.lock`, `domain/models.py`, `query/service.py`, `tests/fakes/**`, `tests/integration/**`, `eval/**` or `data/eval_report.json`.

## Not covered (informational, from the plan's Open questions)
- ADR-013 is still missing from `docs/adr/` (Open questions #4). Docstrings cite it by id. This is a docs-owner item and not a P04d deliverable
- A live OpenAI check of H-007 (Open questions #9) was not run here, because it is non-hermetic and has to be done by hand

## Verdict

**PASS**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none) | | |
