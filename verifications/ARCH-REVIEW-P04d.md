# ARCH-REVIEW-SPEC-04 (P04d tiered relaxation): code-review

**Scope:** `git diff --name-only 588ab65` plus untracked files, limited to the P04d owned paths in `plans/PLAN-SPEC-04-tiered.md`. Five files are in scope:

- `src/contact_search/domain/fusion.py`
- `src/contact_search/query/semantic.py`
- `tests/unit/query/test_fusion.py`
- `tests/unit/query/test_semantic.py`
- `tests/unit/query/test_service_hybrid.py`

Two changed files are outside P04d's owned paths, so they were not reviewed: `specs/SPEC-04-query-api.md` (the spec amendment) and `plans/PLAN-SPEC-04-tiered.md` (untracked).

## Step 1: import contracts

`uv run lint-imports --no-cache`: **10 kept, 0 broken** (ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b, 08). `domain/fusion.py` still imports only `domain.models` and the stdlib. `query/semantic.py` imports `TieredHit` and `tiered_union` from `domain.fusion`, and it no longer imports `VectorHit`.

## Step 2: invariants checked

- **SEC-P2 (scope):**
  - No new `SecurityScope(` construction anywhere outside `domain/security.py`.
  - Every `vector_search(scope, spec)` and `hydrate_contacts(scope, ids)` call in `SemanticBranch.retrieve` still takes the auth-derived `scope`.
  - Every chunk in the union comes from a scoped call.
  - Hydration still uses `sorted(grouping.contacts)` under the scope (D6).
  - No tier or union data reaches a store call.
  - The `SearchStore` port, the Mongo adapter and the pipeline builders are unchanged.
- **SEC-P3 (LLM output):** the parse and vector validation path (`validate_parsed_query`, `validate_query_vector`) is unchanged. The new code works only on validated `VectorHit` values returned by the store.
- **P1-LEX:** `query/service.py` is unchanged, and the lexical and flag-off routes are untouched.
- **S04-AC-53 and correctness:**
  - The stop test still reads the latest call's `hits` (`if len(hits) >= RELAXATION_THRESHOLD`), not `tagged` or the union.
  - Each call's tier is `len(relaxations)` at the moment its hits are tagged.
  - One `embed_query` call and the same `spec.vector` are used for every call.
  - `tiered_union` and `group_chunks` run inside `asyncio.timeout_at(deadline)`, before `stage = "hydrate"`, so the S04-AC-35 time bound covers them.
  - A vector error on any call still returns `Degraded(error, vector)`.
  - The sort uses the tuple key `(tier, -score, chunk_id)`. Tier and score are never merged into one number, and no tie-break uses `hash()`.
  - The union is cut to `VECTOR_LIMIT` only after it is sorted.
- **Consumers of the changed types:**
  - `query/service.py` calls `semantic_ranking`, `top_evidence(...contacts[id].chunks)` and `possible_new_leads(grouping)` with signatures that still match.
  - Nothing in `eval/`, `api/`, `adapters/` or `bootstrap/` reads `Grouping`, `ContactGroup` or `SemanticOutcome.hits`.
  - `EvidencePassage` is unchanged, so the response shape is the same.
- **TEST-01 (hermetic tests):**
  - The test files add only `dataclasses`, `random` and `typing.Literal` imports.
  - There is no `openai`, `langchain_openai`, `MongoClient`, socket use or `hash(` in the changed tests.
- **SEC-INJ, SEC-SECRET, SEC-LEAK, SEC-UI:** no file in `api/`, `adapters/`, `static/` or config changed.
- **AC coverage:** `uv run pytest --collect-only -q -p no:cacheprovider -k "test_s04_ac50_ or test_s04_ac51_ or test_s04_ac52_ or test_s04_ac53_"` collects 27 tests across `test_fusion.py`, `test_semantic.py` and `test_service_hybrid.py`. These include `test_s04_ac51_h007_strict_tier_outranks_looser_hits` and `test_s04_ac51_h007_strict_tier_outranks_higher_scores`.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|

No findings.

## Verdict
PASS: no violations. Checked: code-review of the 5 P04d owned files changed since 588ab65 against ARCH-01..08 (lint-imports, 10/10 kept), SEC-P2, SEC-P3, P1-LEX, TEST-01, SEC-INJ, SEC-SECRET, SEC-LEAK and SEC-UI, the S04-AC-53 stop and call-count invariants, and collection of the S04-AC-50..S04-AC-53 tests.

