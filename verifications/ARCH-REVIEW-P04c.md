# ARCH-REVIEW SPEC-04 (P04c: fusion set semantics), code-review

Base: `7c1413063c271f636bda322b47ff26c659250bcd`

## Scope
Changed files inside the P04c owned paths (`plans/PLAN-SPEC-04-fusion.md`):
- `src/contact_search/domain/fusion.py`
- `src/contact_search/query/service.py` (the `_fuse` signature and the `_hybrid` call site)
- `tests/unit/query/test_fusion.py`
- `tests/unit/query/test_service_hybrid.py`
- `tests/integration/test_search_end_to_end.py`

Out of scope: `docs/adr/ADR-003-application-side-rrf.md`, `specs/SPEC-04-query-api.md` and the untracked `plans/PLAN-SPEC-04-fusion.md`. These are not P04c code paths.

## Step 1: contracts
`uv run lint-imports --no-cache` reported 10 contracts kept and 0 broken (ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08).

## Step 2: checks
- **ARCH-01:** `domain/fusion.py` gains one import, from `contact_search.domain.models` (`LexicalQuery`, `ParsedQuery`). Everything else it uses is stdlib (`typing.Literal`). The module stays pure.
- **ARCH-03:** `query/service.py` gains imports from `contact_search.domain.fusion` only.
- **S04-AC-49 (decision inputs):** `choose_lexical_fusion(outcome.parsed, outcome.lexical_spec)` reads only two things:
  - `SemanticOutcome.parsed`, which is `plan.parsed`. This is the validated, unrelaxed parse.
  - `lexical_spec`, which is `plan.lexical`. This is the same `LexicalQuery` the lexical task ran with.

  The decision never reads a query class, a golden row or hit scores. The spy test `test_s04_ac49_choice_spy_receives_parse_and_clauses` checks this.
- **Positional paths keep their behaviour:**
  - The baseline (`service.py:231`) and the flag-off `_fuse` call (`service.py:318`) leave out `lexical_fusion`, so they get the `"positional"` default.
  - In the `rrf` `"positional"` branch the scores are the same as before the change.
  - The reported `lexical_rank` is still the positional `lex_rank` in every mode.
- **Place-only predicate:** `is_place_only_lexical` requires all of the following:
  - `near` is set;
  - `name_text`, `email` and `phone` are all None.

  It ignores `coarse`, which is a `compound.filter` and not a `should` clause. This matches the spec's edge cases. `_hybrid_lexical` builds `name_text` from `parsed.name_fragment`, so "no validated name fragment" is covered.
- **SEC-P2, SEC-P3, SEC-INJ:** no store calls, pipeline builders or scope handling changed. The fusion decision works only on validated domain models.
- **P1-LEX:** the change does not touch the lexical, email, phone or flag-off routing.
- **TEST-01:**
  - The new unit tests use `build_harness` and `Scripted` fakes. They do not import `openai` or `langchain_openai`, and they do not use a Mongo client.
  - The integration file keeps `pytestmark = [pytest.mark.integration, ...]`.
- **AC coverage:** `pytest --collect-only -k "ac47 or ac48 or ac49"` collects 36 tests across `test_fusion.py` and `test_service_hybrid.py`.
- **Integration expectation:** `test_ac06_contacts_only_in_rrf_order` now uses a per-query `FUSION` table written by hand, not computed with `choose_lexical_fusion`. It asserts the exact score for each mode, so the assertion is not weakened. It also asserts that the `set` mode and the name-fragment `positional` mode actually run with both lists non-empty.

## Findings
None.

## Verdict
PASS: no violations. Checked: code-review of the P04c owned paths changed since 7c14130 (fusion.py, service.py, test_fusion.py, test_service_hybrid.py, test_search_end_to_end.py). Rule IDs covered: ARCH-01..08 (lint-imports), SEC-P2, SEC-P3, SEC-INJ, P1-LEX, TEST-01, S04-AC-47..49 decision inputs.
