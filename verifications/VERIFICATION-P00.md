# Verification: PLAN-00 Foundation (iteration 2)

**Date:** 2026-11-29   **Plan:** plans/PLAN-00-foundation.md   **Phase(s):** P00   **BASE_SHA:** f50ed35dafa692b25e0ed307fc6eec6a1f8fbc25

## Summary

| Status | Count |
|---|---|
| Implemented | 14 |
| Partial (tests fail or criterion incomplete) | 1 (P00-T14) |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 0 (Docker up: `vector_rag_llm_search-atlas-1 Up (healthy)`, `127.0.0.1:27017->27017/tcp`, image `mongodb/mongodb-atlas-local:8.0.38@sha256:7320595f…eddaa`) |
| Orphaned changes | 0 |

Phase-wide (all re-run in iteration 2): `uv sync --locked` exit 0; ruff check **pass** (`All checks passed!`);
ruff format --check **pass** (`46 files already formatted`); mypy **pass** (`Success: no issues found in 23 source files`);
lint-imports **pass** (`Contracts: 10 kept, 0 broken.`, the only warnings are the two expected unmatched ARCH-03a
ignores); hermetic suite **pass** (`155 passed, 21 deselected, 1 warning`).
The integration capability gate still **fails**: `1 failed, 20 passed, 1 warning in 10.37s`.

AC coverage (`uv run pytest --collect-only -q -k "s00_acK_"`): K=1:7, 2:10, 3:6, 4:6, 5:20, 6:25, 7:16, 8:5,
9:12, 10:1, 11:13, 12:9, 13:10, 14:31, 15:5. Every S00-AC from 1 to 15 has at least one collected test.

### Change since iteration 1
`tests/integration/test_atlas_capabilities.py` was modified after the iteration-1 report (mtime 00:48 vs 00:45).
`test_s00_ac5_update_definition_reaches_ready` now catches the `OperationFailure`, records it, records a
drop-and-recreate fallback observation, and then calls `pytest.fail` on purpose. The comment says the fallback
"does NOT satisfy the in-place update capability; the test still fails". The underlying gap is unchanged.

## Per-task status

### P00-T1: Project scaffold, pinned dependencies and tool configuration
- **Status:** Implemented
- **Files:** `pyproject.toml`, `uv.lock`, `.python-version` (`3.13`), `README.md`: exist. Every listed `__init__.py` exists, and `find src tests -name __init__.py -size +0` prints nothing (all 0 bytes). `src/contact_search/api/static`: `No such file or directory`.
- **Criteria:** S00-AC-1 (configuration part): PASS (`uv sync --locked` exit 0; pin, marker, contract-name and skeleton tests pass). Observation carried from iteration 1: the plan says "eleven contracts" but names ten, and the skill section 6.1 has ten. The implementation has those ten (`10 kept`). This is a counting slip in the plan, not missing work.
- **Tests:** `-k s00_ac1_` collected 7. `uv sync --locked && uv run pytest -q tests/unit/foundation/test_project.py -k "s00_ac1_"`: pass (`4 passed, 5 deselected`).

### P00-T2: Domain models and closed contracts
- **Status:** Implemented
- **Files:** `domain/contracts.py`, `domain/models.py`, `test_models.py`, `test_contracts.py`: exist.
- **Criteria:** S00-AC-14 (models and contracts): PASS. `grep -rn 'SecurityScope(' src/contact_search | grep -v 'class SecurityScope'` prints nothing.
- **Tests:** test command: pass (`16 passed`).

### P00-T3: Geohash, normalisation and vocabulary
- **Status:** Implemented
- **Files:** `domain/geohash.py`, `domain/normalize.py`, `domain/vocab.py` and their three tests: exist.
- **Criteria:** S00-AC-2, S00-AC-11, S00-AC-14 (vocabulary): PASS. The `hash(` grep prints nothing.
- **Tests:** test command: pass (`38 passed`).

### P00-T4: Ports
- **Status:** Implemented
- **Files:** `ports.py`, `test_ports.py`: exist.
- **Criteria:** S00-AC-8: PASS. The SEC-P2 optional-scope grep prints nothing.
- **Tests:** `-k s00_ac8_` collected 5. Test command: pass (`5 passed`).

### P00-T5: Settings
- **Status:** Implemented
- **Files:** `config.py`, `test_config.py`: exist.
- **Criteria:** S00-AC-6 (settings): PASS.
- **Tests:** test command: pass (`10 passed`).

### P00-T6: Offline gazetteer adapter
- **Status:** Implemented
- **Files:** `adapters/gazetteer.py`, `test_gazetteer.py`: exist.
- **Criteria:** S00-AC-12: PASS.
- **Tests:** `-k s00_ac12_` collected 9. Test command: pass (`9 passed`).

### P00-T7: Deterministic fakes
- **Status:** Implemented
- **Files:** `adapters/fake_models.py`, `test_fake_models.py`: exist.
- **Criteria:** S00-AC-3, S00-AC-4: PASS. The `hash(` grep prints nothing.
- **Tests:** test command: pass (`12 passed`).

### P00-T8: OpenAI adapters
- **Status:** Implemented
- **Files:** `adapters/openai_models.py`, `test_openai_models.py`: exist.
- **Criteria:** S00-AC-13: PASS.
- **Tests:** test command: pass (`10 passed`).

### P00-T9: Mongo client helpers
- **Status:** Implemented
- **Files:** `adapters/mongo/client.py`, `test_mongo_client.py`: exist.
- **Criteria:** S00-AC-9 (helper part): PASS.
- **Tests:** test command: pass (`4 passed`).

### P00-T10: Composition-root helpers
- **Status:** Implemented
- **Files:** `bootstrap/common.py`, `test_bootstrap_common.py`: exist.
- **Criteria:** S00-AC-10, S00-AC-6 (wiring): PASS.
- **Tests:** `-k s00_ac10_` collected 1. Test command: pass (`16 passed`).

### P00-T11: CLI lazy dispatch
- **Status:** Implemented
- **Files:** `cli.py`, `test_cli.py`: exist.
- **Criteria:** S00-AC-7: PASS. `uv run hcs --help` exit 0. `uv run hcs synth --seed 1` prints `hcs synth: not implemented yet (contact_search.bootstrap.synth)` and exits 1.
- **Tests:** test command: pass (`16 passed`).

### P00-T12: Hermetic conftest and shared fixtures
- **Status:** Implemented
- **Files:** `tests/conftest.py`, `test_hermetic.py`: exist.
- **Criteria:** S00-AC-9: PASS. The TEST-01 grep over `tests/unit tests/fakes` prints nothing.
- **Tests:** test command: pass (`7 passed, 1 warning`; the warning is pytest-socket's expected getaddrinfo block).

### P00-T13: atlas-local compose, Makefile and .env.example
- **Status:** Implemented
- **Files:** `docker-compose.yml`, `Makefile`, `.env.example`: exist.
- **Criteria:** S00-AC-15: PASS. `docker compose config -q` exit 0. Manual check: `docker compose up -d --wait` reports `Healthy`.
- **Tests:** `-k s00_ac15_` collected 5. Test command: pass (`5 passed, 4 deselected`; compose config exit 0).

### P00-T14: Atlas capability test (A.6 gate for ADR-008)
- **Status:** **Partial** (unchanged from iteration 1)
- **Files:** `tests/integration/test_atlas_capabilities.py`: exists (modified since iteration 1).
- **Criteria:**
  - S00-AC-5 "every `test_s00_ac5_*` passes against the pinned image": **FAIL**. 19 of 20 ac5 tests pass. `test_s00_ac5_update_definition_reaches_ready` fails.
    - Evidence: `coll.update_search_index("upd_vec", updated)` on the `type="vectorSearch"` index raises `OperationFailure: "mappings" is required` (`code: 2, codeName: BadValue`). The test then calls `pytest.fail` at test_atlas_capabilities.py:437: `Failed: update_search_index on a vectorSearch index failed: {'code': 2, 'codeName': 'BadValue', 'errmsg': '"mappings" is required'}`.
    - Recorded observations in this run:
      - `search_update_status_transitions: ["PENDING/queryable=False", "READY/queryable=True"]`: the `type="search"` in-place update works.
      - `vector_update_fallback_drop_recreate: {"works": true, "latest_paths": ["embedding","tenant_id","intent"], "elapsed_s": 0.54}`: dropping and recreating the vector index reaches the new definition.
    - The plan says that if any A.6 assertion fails, stop and revisit ADR-008. Whether the cause is the server, the pymongo call, or the test construction, and whether a drop-and-recreate strategy for P03 is acceptable, is for the implementer, the reviewer or the user to decide. The verifier only records that the criterion is not met.
  - S00-AC-9 fail-not-skip: PASS (`test_s00_ac9_atlas_fixture_fails_when_unreachable` PASSED; the inner session reports `1 error` with `Atlas not reachable: ru...`).
  - [verify] observations from the passing tests, for the handback: `empty_in_list` raises code 8 for both `$search in: []` and `$vectorSearch $in: []`; `duplicate_index_create` with the same definition does not raise, and with a different definition raises `code 68 IndexAlreadyExists`.
- **Tests:** `-k s00_ac5_` collected 20. `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_atlas_capabilities.py -rA`: **fail** (`1 failed, 20 passed, 1 warning in 10.37s`).

### P00-T15: Static-check guard tests and final gate
- **Status:** Implemented
- **Files:** `tests/unit/foundation/test_static_guards.py`: exists.
- **Criteria:** S00-AC-1: PASS. The guards, ruff check, ruff format --check, lint-imports, mypy and the hermetic suite all exit 0.
- **Tests:** guards `3 passed`; hermetic `155 passed, 21 deselected`.

## Definition-of-done spot checks
- `uv sync --locked`: exit 0.
- Greps (`hash(`, openai imports in tests, `SecurityScope(`, optional scope): all print nothing.
- No file under `src/contact_search/api/static/`: confirmed.
- `uv run hcs --help`: exit 0. `uv run hcs synth --seed 1`: `not implemented yet`, exit 1.
- Capability gate: **fails** (see P00-T14).
- The [verify P00] handback list is the implementer's deliverable. The verifier cannot check it, but the observations are recorded above.

## Orphaned changes
None. `git diff --name-only f50ed35` is empty, so no tracked file was modified. Every untracked file from
`git ls-files --others --exclude-standard` is inside the P00 owned paths, except
`verifications/VERIFICATION-P00.md` and `verifications/ARCH-REVIEW-P00.md`. Those two are the workflow's own
verification reports, not implementer changes. `pyproject.toml` and `uv.lock` were changed by P00 only, which
is allowed. No frozen eval data was touched.

## Verdict

**GAPS FOUND**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| P00-T14 | S00-AC-5 not met: `test_s00_ac5_update_definition_reaches_ready` still fails. In-place `update_search_index` on the `vectorSearch` index `upd_vec` is rejected. Under the plan's rule this triggers "stop and revisit ADR-008". | `pytest -m integration tests/integration/test_atlas_capabilities.py -rA`: `1 failed, 20 passed`; `OperationFailure: "mappings" is required` (code 2 BadValue), `pytest.fail` at test_atlas_capabilities.py:437; recorded fallback `vector_update_fallback_drop_recreate.works=true` |
