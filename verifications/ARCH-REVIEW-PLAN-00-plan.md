# ARCH-REVIEW-00 (plan-review): plans/PLAN-00-foundation.md (P00)

Context read: CLAUDE.md, docs/constitution.md, docs/design/BLUEPRINT.md (phase DAG, layer rules, Appendix A), python-architecture skill (6.1 contracts, 6.2 allowlist, 6.3 greps, section 7 conftest), SPEC-02 Contracts 9 (15 DLQ codes confirmed), SPEC-04 S04-AC-30/31/39 (search-record ownership lives in the query service, so `SearchLog.get_search(search_id)` without scope is fine). PLAN-SPEC-01..06 were read only for owned-path, dependency and request reconciliation.

## Checks that passed
- **Layer placement (ARCH-01..08):**
  - `domain/{models,contracts,vocab,geohash,normalize}` use stdlib and pydantic only.
  - `ports.py` imports `domain` only and has exactly seven Protocols.
  - Every `SearchStore` method takes `scope: SecurityScope` first, with no default (SEC-P2). Construction of `SecurityScope` is kept out of `src/`, and P04a's `domain/security.py` is the only builder.
  - `adapters/{gazetteer,fake_models,openai_models,mongo/client}` import only `domain` and third-party code. `openai` and `langchain_openai` are imported lazily.
  - `bootstrap/common.py` is the only P00 module that imports `config` and `adapters`.
  - `cli.py` dispatches by string.
  - The import-linter contracts are the skill's 11, plus `tiktoken` in the ARCH-01/02 forbidden lists.
- **Owned paths:**
  - P00 is alone in wave 0.
  - The paths match the BLUEPRINT P00 row. The extra files are `.python-version`, `.env.example` and the empty package and test `__init__.py` skeleton, which no other plan claims; PLAN-SPEC-01/02/03/04 explicitly defer to P00 for them.
  - `api/static/` and `indexes/*.json` are left alone.
  - Only P00 touches `pyproject.toml`, `uv.lock`, `cli.py` and `tests/conftest.py`.
- **Dependencies:** the runtime set is exactly the ten A.8 packages, and the dev set matches A.8. No other plan asks for a new dependency (PLAN-SPEC-02 R7 confirms its three are already in A.8). tiktoken and openai come in transitively only, and S00-AC-1/10/13 assert they are never declared or loaded on the fake path.
- **AC coverage:**
  - P00 owns no design AC.
  - S00-AC-1..15 each map to at least one task, with concrete assertions and `test_s00_acK_*` tests.
  - The `-k` patterns use a trailing underscore (`s00_ac1_`), so they never collide with `s00_ac10_`.
  - The integration capability test runs with `-m integration`; the hermetic tests run unmarked.
- **Constitution:**
  - P2: scope is required on every `SearchStore` method.
  - P3: function schemas have no tenant, agent, scope or coordinate properties; `ChatModel` returns raw `object`; prompts pass text as JSON-quoted data.
  - P7: the vocabulary has no golden-set synonyms; `HashingEmbedder` uses blake2b.
  - Secrets: `mongodb_uri` and `openai_api_key` are `SecretStr`; `AtlasUnavailable` never shows the URI; the registry loader's errors never show the token; compose binds to loopback with a pinned digest.
- **Wave ordering:** the task DAG is acyclic. Lazy conftest imports break the T6/T7/T10 to T12 cycle.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| 1 | WARNING | TEST-01 (localhost-only integration sockets, OQ-11) | `plans/PLAN-00-foundation.md:470-471` (also :1062) | "`integration`- and `eval`-marked items get `enable_socket` and `allow_hosts([\"127.0.0.1\", \"::1\"])`". pytest-socket's `pytest_runtest_setup` checks `enable_socket` first and returns, so `allow_hosts` is never applied. No S00-AC-9 test checks the localhost restriction. | Add only `allow_hosts(...)`, which is enough under the global `--disable-socket`. Add a pytester check that an integration-marked test is blocked from a non-loopback IP. | MEDIUM |
| 2 | WARNING | Test-command plausibility (S00-AC-9) | `plans/PLAN-00-foundation.md:1079-1086`, `:1263-1266` | `test_s00_ac9_unknown_marker_rejected` ("gets a collection error"), `test_s00_ac9_env_forced` (OPENAI_API_KEY "via pytester") and `test_s00_ac9_atlas_fixture_fails_when_unreachable` ("`failed=1, skipped=0`") all run in pytester's isolated tmp rootdir, which has no project ini and no `tests/conftest.py`. The result is a warning instead of an error, `_hermetic_env` never runs, and `atlas_uri` is reported as "fixture not found" (an error, not a failure). | Say how to load the harness: `pytester.makeconftest(Path("tests/conftest.py").read_text())` plus `pytester.makepyprojecttoml(...)` with the project `[tool.pytest.ini_options]` (or `-c <repo>/pyproject.toml`). Set env through `monkeypatch.setenv` before `runpytest_subprocess`. | HIGH |
| 3 | WARNING | Test-spec correctness (S00-AC-15 vs S00-AC-6) | `plans/PLAN-00-foundation.md:1161-1163` | "every `Settings.model_fields` name appears as `HCS_<UPPER>`". `openai_api_key` is a model field (:775-776) that must be read from `OPENAI_API_KEY`, not `HCS_OPENAI_API_KEY` (:780-781). | Exclude `openai_api_key` from the HCS_ check, assert `OPENAI_API_KEY=` separately, and assert `HCS_OPENAI_API_KEY` is absent. | HIGH |
| 4 | SUGGESTION | Owned-path discipline (intra-plan) | `plans/PLAN-00-foundation.md:587-589`, `:1153` | T1 and T13 both own `tests/unit/foundation/test_project.py`. Depends-on serialises them, so it is safe. | Move T13's `test_s00_ac15_*` tests into their own file. | HIGH |
| 5 | SUGGESTION | P4 / e2e reproducibility | `plans/PLAN-00-foundation.md:1127-1128` | The e2e reset drops `hcs_fake` through `MongoClient(DEFAULT_URI)` and ignores an exported `HCS_MONGODB_URI`. | Use `os.environ.get("HCS_MONGODB_URI", DEFAULT_URI)`. | MEDIUM |

## Verdict
ISSUES FOUND: 5 (0 CRITICAL, 3 WARNING, 2 SUGGESTION).

Checked: plan-review of plans/PLAN-00-foundation.md (P00, wave 0) against ARCH-01..08, TEST-01, SEC-P2, SEC-P3, SEC-UI (n/a at P00), P1-LEX (n/a at P00), P1-P7, owned-path disjointness against the BLUEPRINT DAG and PLAN-SPEC-01..06, the dependency policy (A.8), and S00-AC-1..15 coverage and test-command plausibility.
