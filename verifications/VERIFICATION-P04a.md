# Verification: PLAN-SPEC-04 Query path and search API, phase P04a (iteration 1)

**Date:** 2026-11-29   **Plan:** plans/PLAN-SPEC-04.md   **Phase(s):** P04a (T1-T8)   **BASE_SHA:** 1ca2c78e4c6cd0587a0be317351404ba254ddab4

## Summary

| Status | Count |
|---|---|
| Implemented | 8 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 |
| Orphaned changes | 0 |

Phase-wide:
- `ruff check` on P04a owned paths: **pass** ("All checks passed!"); `ruff format --check`: pass (47 files already formatted).
- `mypy src`: **fail, not attributable to P04a**. 13 errors in 3 files, all P01-owned: `src/contact_search/synth/gazetteer.py` (11), `src/contact_search/synth/render.py` (1), `src/contact_search/bootstrap/synth.py` (1). `mypy` over the 16 P04a source files (`domain/{filters,router,security,fusion,relaxation}.py`, `query/`, `api/`): "Success: no issues found in 16 source files". This belongs in the P01 verification and is not a P04a gap.
- `lint-imports`: **pass** (Contracts: 10 kept, 0 broken; ARCH-03b query and ARCH-05 api KEPT).
- Full P04a suite `uv run pytest -q tests/unit/query tests/unit/api`: 240 passed in 2.40s.

## Per-task status

### P04a-T1: Security scope and router
- **Status:** Implemented
- **Files:** `src/contact_search/domain/security.py`, `src/contact_search/domain/router.py`, `tests/unit/query/test_security.py`, `tests/unit/query/test_router.py`: exist
- **Criteria:**
  - `scope_from_auth`, `scope_is_empty`, `scope_as_dict`: PASS (security.py:11,15,20)
  - SEC-P2, only place constructing `SecurityScope(`: PASS (`grep -rn "SecurityScope(" src/`: only security.py:12 plus the class definition in models.py:46)
  - router re-exports P00 `normalize_query`, defines `build_exclusion_terms`, `classify`: PASS (router.py:13,16,26,49)
  - P1-LEX grep `ChatModel|Embedder|ports` in router.py: PASS (no match)
  - S04-AC-1, AC-3, S04-AC-8 tests: PASS
- **Tests:** all 4 named tests collected; test command: 22 passed

### P04a-T2: Closed-schema validation, location filter, explanation and vector validation
- **Status:** Implemented
- **Files:** `src/contact_search/domain/filters.py`, `tests/unit/query/test_filters.py`, `tests/unit/query/test_location_filter.py`: exist
- **Criteria:**
  - `validate_parsed_query`, `clamp_timeframe`, `embed_text`, `LocationPlan`, `location_filter`, `validate_explanation`, `validate_query_vector`, `FieldDrop`, `ValidationResult`, `ExplanationResult`: PASS (filters.py:56-360)
  - constants `TIMEFRAME_WINDOW_YEARS`, `EXPLAIN_MAX_CHARS=300`, `GEO_RADIUS_M=2000`, `MAX_FEATURES`: PASS (filters.py:38-41; window and max features aliased to P00 constants)
  - grep `tenant_id|agent_ids|visible_agent` in filters.py: PASS (no match)
  - AC-4, S04-AC-14..20, S04-AC-32, S04-AC-36 tests: PASS
- **Tests:** all named tests collected (`test_s04_ac16_*`: 6); test command: 43 passed

### P04a-T3: Relaxation plan, grouping, RRF and evidence
- **Status:** Implemented
- **Files:** `src/contact_search/domain/relaxation.py`, `src/contact_search/domain/fusion.py`, `tests/unit/query/test_relaxation.py`, `tests/unit/query/test_fusion.py`: exist
- **Criteria:**
  - `DROP_TIMEFRAME`, `WIDEN_GEOHASH5`, `DROP_FEATURES`, `RELAXATION_THRESHOLD=10`, `plan_steps`, `apply_step`: PASS (relaxation.py:15-42)
  - `RESULT_CAP=20`, `LEAD_CAP=5`, `EVIDENCE_CAP=3`, `group_chunks`, `semantic_ranking`, `lexical_ranking`, `rrf`, `top_evidence`, `possible_new_leads`: PASS (fusion.py:15-119)
  - no Python `hash()`: PASS (no match)
  - AC-6, S04-AC-6, S04-AC-22..28 tests: PASS
- **Tests:** all 12 named tests collected; test command: 12 passed

### P04a-T4: Search fakes, spies and the shared scenario
- **Status:** Implemented
- **Files:** `tests/fakes/search/{__init__.py (0 bytes),stores.py,models.py,geocoder.py,scenario.py}`, `tests/unit/query/test_fakes_search.py`: exist
- **Criteria:**
  - `InMemorySearchStore` with `lexical_script`, `vector_script`, `raise_on`, `delay_s`, `calls`, `timeline`: PASS (stores.py:85-133)
  - `InMemorySearchLog` with `raise_on_write`, `raise_on_event`: PASS (stores.py:276-286)
  - `RecordingChatModel`, `FaultyEmbedder` modes ok/raise/wrong_length/nan/delay: PASS (models.py:12,15,47)
  - `FakeGeocoder.place_names()`: PASS (geocoder.py:11,25)
  - `GAZETTEER_ENTRIES`, `Scenario.as_domain()`: PASS (scenario.py:45,395)
  - no `openai`/`langchain_openai` import, no `hash()` in fakes: PASS (no match)
  - S04-AC-1, AC-3, S04-AC-45 tests: PASS
- **Tests:** 3 named tests collected; test command: 3 passed

### P04a-T5: Parse cache and semantic branch
- **Status:** Implemented
- **Files:** `src/contact_search/query/parse_cache.py`, `src/contact_search/query/semantic.py`, `tests/unit/query/test_parse_cache.py`, `tests/unit/query/test_semantic.py`, `tests/unit/query/test_prompts.py`: exist
- **Criteria:**
  - `ParseCache` over `OrderedDict`, `PARSE_CACHE_SIZE=1024`: PASS (parse_cache.py:7,13,16-21)
  - `LEXICAL_LIMIT=50`, `NUM_CANDIDATES=200`, `VECTOR_LIMIT=50`, `SemanticBranch`, `SemanticOutcome`, `Degraded`, `parse_and_plan`: PASS (semantic.py:44-126)
  - `parse_timeout_ms <= 0` handled explicitly: PASS (semantic.py:129)
  - SEC-P3, `.parse_query(` result feeds `validate_parsed_query`: PASS (semantic.py:138 then 143)
  - no `date.today()`/`datetime.now()` in `query/`: PASS (no match); no bare `except Exception: pass`: PASS (no match)
  - Note (not a criterion): the parse bound uses `asyncio.timeout_at(parse_deadline)` instead of the plan's `asyncio.timeout(parse_timeout_ms/1000)`; the timeout tests pass.
  - S04-AC-13, AC-4, S04-AC-15/17/19/20/21/22/23/35/36/37, AC-5, AC-9, S04-AC-6, S04-AC-44 tests: PASS
- **Tests:** all named tests collected (`test_s04_ac13_*`: 5); test command: 31 passed

### P04a-T6: Search service (routing, baseline, hybrid fusion, record, eval modes)
- **Status:** Implemented
- **Files:** `src/contact_search/query/service.py`, `tests/unit/query/test_service_{routing,hybrid,degraded,scope,record,modes}.py`: exist
- **Criteria:**
  - `QuerySettings` frozen dataclass, `ModeRun`, `InvalidQuery`, `SearchService.search`, `SearchService.run`, `secrets.token_hex(16)`: PASS (service.py:59-189)
  - concurrent retrievers via `asyncio.gather`: PASS (service.py:272)
  - AC-1/2/3/7/9/13, S04-AC-4/5/7/9/10/11/12/25/26/27/28/34/36/37/38/40/45/46 tests: PASS
- **Tests:** all 26 named tests collected; test command: 54 passed, 114 deselected

### P04a-T7: Explain and feedback services
- **Status:** Implemented
- **Files:** `src/contact_search/query/explain.py`, `src/contact_search/query/feedback.py`, `tests/unit/query/test_explain.py`, `tests/unit/query/test_feedback.py`: exist
- **Criteria:**
  - `ExplainService`, `NotFound`, `ExplanationUnavailable`, `explain(...)`, timeout via `asyncio.timeout(search_timeout_ms/1000)`: PASS (explain.py:21-93)
  - SEC-P3, LLM output only through `validate_explanation`: PASS (explain.py:102)
  - `FeedbackService.record_event`: PASS (feedback.py:17,22)
  - AC-8, AC-3, S04-AC-30..33, S04-AC-39, S04-AC-40, S04-AC-44 tests: PASS
- **Tests:** all named tests collected (`test_s04_ac30_*`: 3, `test_s04_ac32_*`: 4, `test_s04_ac39_*`: 3); test command: 18 passed

### P04a-T8: HTTP API, auth, static mount, error bodies and the test app
- **Status:** Implemented
- **Files:** `src/contact_search/api/{auth,schemas,routes,app}.py`, `tests/fakes/search/app.py`, `tests/unit/api/{conftest,test_auth,test_request_validation,test_search_route,test_explain_events_routes,test_errors,test_app_surface}.py`: exist. `tests/unit/api/test_static.py` (P06) not created; `src/contact_search/api/static/` not created (correct, P06-owned).
- **Criteria:**
  - `make_auth_dependency`, case-insensitive `bearer`, 401 on failure: PASS (auth.py:14-31); no registry parser in `api/`: PASS
  - request models `extra="forbid", strict=True`; `chunk_ids` 1-3; `type: Literal["click","open"]`; `search_response_json`, `explanation_json`: PASS (schemas.py:18-64)
  - routes declare no body parameter, `_read_body` with `model_validate_json` and `RequestValidationError(exc.errors(include_input=False))`, events 204: PASS (routes.py:30-69)
  - `create_app`, `/healthz`, `docs_url=None, redoc_url=None, openapi_url=None`, `StaticFiles(..., check_dir=False)` at `/static`, CSP and nosniff middleware, fixed error bodies and handlers for `RequestValidationError`, HTTP exceptions, `InvalidQuery`, `NotFound`, `ExplanationUnavailable`, `StoreError`, `Exception`: PASS (app.py:36-187)
  - no `pymongo` in `api/`: PASS (no match)
  - `build_harness`/`Harness`, fixtures `harness`, `api_client`, `async_client`: PASS (fakes/search/app.py:29,52; conftest.py:13-25)
  - S04-AC-2/3/11/29/31/32/33/37/39/40/41/42, AC-1, AC-8, AC-13 tests: PASS
- **Tests:** all named tests collected (`test_s04_ac2_*`: 4, `test_s04_ac3_*`: 2, `test_s04_ac42_*`: 4); test command: 72 passed

## Orphaned changes
None. `git diff --name-only $BASE_SHA` is empty (no tracked file modified, so `pyproject.toml`, `uv.lock`, `cli.py`, `tests/conftest.py` untouched). Every untracked file falls inside the wave's owned-path union (P01 `synth/**`, `bootstrap/synth.py`, `tests/unit/synth/**`; P02a domain/ingestion files, `tests/fakes/ingest.py`, `tests/unit/ingestion/**`; P03 `adapters/mongo/{ingest_store,contact_directory,indexes,seed}.py`, `indexes/*.json`, `bootstrap/indexes.py`, `tests/integration/test_store_*.py`; P04a paths above). `verifications/*.md` are workflow reports, not phase output. No frozen eval data changed.

## Verdict

**PASS**

All 8 P04a tasks are delivered, every claimed criterion has a collected, passing test, ruff and lint-imports pass, and mypy is clean on the P04a sources. The repo-wide `mypy src` failure comes only from P01-owned files and belongs to the P01 verification.

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| (none for P04a) | | |
