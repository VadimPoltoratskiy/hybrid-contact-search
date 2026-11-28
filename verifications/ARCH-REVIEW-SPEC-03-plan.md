## Plan review: PLAN-SPEC-03 (phase P03, wave 1)

**Verdict: PASS.** I found no CRITICAL and no WARNING findings. There are 4 SUGGESTIONs, and none of them blocks approval.

### What I checked

**Layer placement.** The plan is clean on ARCH-01..08.
- The four `adapters/mongo/*` modules import only stdlib, pymongo/bson, `domain.*`, `ports` and `adapters.mongo.client` or their P03 siblings (`indexes`, `ingest_store`).
- `seed.py` uses only the P00 `domain.normalize` and `domain.geohash`.
- `bootstrap/indexes.py` is the only module that imports `config`, and it builds `Settings` inside `amain`.
- No P03 file imports ingestion, query, api, synth or eval.
- The smoke pipelines are written inline in the tests and do not import P04b `pipelines.py`.

**Ownership.** The owned paths match the BLUEPRINT row "P03 store + indexes": `mongo/{ingest_store,contact_directory,indexes,seed}`, `indexes/*.json`, `bootstrap/indexes` and related integration tests.
- They do not overlap the other wave-1 phases: P01 (`synth/**`, `bootstrap/synth`, `tests/unit/synth`), P02a (its domain modules, `ingestion/**`, `tests/fakes/ingest`, `tests/unit/ingestion`) or P04a (its domain modules, `query/**`, `api/*.py`, `tests/fakes/search`, `tests/unit/{query,api}`).
- `tests/integration/test_store_*.py` does not collide with the P00 `test_atlas_capabilities.py`, the P02b `test_ingestion_idempotency.py` or the P04b `test_search_*`/`test_access_control`.
- No other plan claims the optional `tests/unit/store/**`.
- The plan lists `pyproject.toml`, `uv.lock`, `cli.py`, `conftest.py`, `ports.py` and every `__init__.py` as read-only.
- It adds no dependencies; `pymongo.monitoring` is part of pymongo, which is already pinned per A.8.
- Several tasks share `test_store_offline.py`, but that is safe: `/implement` runs one implementer per phase, so tasks within a phase run in sequence.

**AC coverage.** SPEC-03 owns S03-AC-1..25 and no design AC-NN. Every one of the 25 maps to a task with named `test_s03_acK_*` tests (I extracted them by grep, 60+ test names). Each AC has integration evidence, as S03-Q7 requires. The DoD collect loop uses `-k "s03_ac${k}_"` with a trailing underscore, so `ac2` does not also match `ac20..25`.

**Test commands.** Every command is `uv run pytest -q -m integration tests/integration/test_store_<x>.py -k "s03_acK or ..."` on a path the task owns. Docker-backed runs are prefixed with `docker compose up -d --wait`.
- The `-k` expressions match the `test_s03_acK_` naming.
- No `-k` term picks up tests from another task's file.
- Unreachable-host tests use `127.0.0.1:1`, which the PLAN-00 `allow_hosts(["127.0.0.1","::1"])` permits.
- Integration tests wait with `wait_until_searchable` or `wait_ready`; no test uses `sleep`.

**Constitution P1..P7.**
- P1: no `ChatModel`/`Embedder` call anywhere in P03, and S03-AC-24 proves the lexical results are unchanged after the expand step.
- P2: each contact-directory query is `{"tenant_id": <str>, <fixed field>: {"$in": [str...]}}`. A non-string tenant raises `TypeError`. Smoke scope is applied inside `compound.filter` / `$vectorSearch.filter` and never as a `$match` after `$search`.
- P3: not applicable (no LLM). Untrusted keys are dropped and seed documents are built from a fixed key order.
- P4/P5: apply is idempotent with a field-set plus key-subset diff, chunks are upserted on a unique `chunk_id`, re-seeding is byte-identical, and an unchanged index is never updated.
- P6: chunks keep `text`, `source` and `event_date`.
- P7: P03 writes nothing to `HCS_DATA_DIR` or the golden set.

**Security.**
- SEC-P2 is not touched: P03 constructs no `SecurityScope`.
- SEC-INJ: equality and `$in` on fixed fields only, and operator-shaped input is rejected (S03-AC-16, S03-AC-21).
- SEC-LEAK: `store_errors()` raises fixed messages `from None`, and tests assert that neither `127.0.0.1` nor `:1` appears in `str(exc)` or the formatted traceback. Bootstrap never prints the URI.
- SEC-UI and SEC-P3 are not applicable.

**Wave ordering.** P03 depends only on P00 and the capability test. Its signatures match what later waves use: PLAN-00 `ports.IngestStore` and `ContactDirectory`, the `client.py` R4 shapes, P02a-T10's guard calls, and P05's use of `wait_for_search_service`, `read_vector_dims`, `wait_ready`, `wait_searchable` and `find_foreign_embedding_model`.

### Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| 1 | SUGGESTION | TEST-01 / P1..P7 | `plans/PLAN-SPEC-03.md:25-32, 933, 958` | The pure-logic tests go by default in `tests/integration/test_store_offline.py` with `pytestmark = pytest.mark.integration`. PLAN-00:470-471 gives integration items `enable_socket`, so "opens no socket" is not enforced, and these tests sit outside the commit-gate hermetic suite. Line 933 says "offline (unmarked)", which contradicts the default. | Get Open question 2 approved before wave 1. Otherwise add a module-local autouse `pytest_socket.disable_socket()` fixture to `test_store_offline.py`, and fix the line 933 wording. | HIGH |
| 2 | SUGGESTION | S03-AC-9 | `plans/PLAN-SPEC-03.md:174-176` | "PLAN-00 schedules no capability test for this code (R12 asks for one)" is stale: PLAN-00:1229 has `test_s00_ac5_startup_retry_codes`. That test records codes from the fixture's first index command, not after a container restart, so a P00 "no OperationFailure observed" record does not satisfy R12. | Reference the P00 test. Allow skipping the capture step only if the observation was taken after `docker compose restart`. | MEDIUM |
| 3 | SUGGESTION | S03-AC-12 / S03-AC-25 / S03-AC-11 | `plans/PLAN-SPEC-03.md:943, 956, 962-965, 1028` | R13(b) asks for `test_s03_ac12_*`/`test_s03_ac25_*` aliases in P02b. PLAN-SPEC-02:1020 (Open question 11) instead names `test_s02_ac29_dimension_guard_refuses` and `test_s02_ac36_embedding_model_guard_refuses` (PLAN-SPEC-02:822-825) as the end-to-end proof. P03's "no gate" fallback text would then send the verifier after a false gap. The "before reading any source" clause of S03-AC-11 is also met only by P02a-T10 and S02-AC-29, and is not marked as deferred. | Cite those two S02 tests as the P02b-gate evidence for S03-AC-12/25. Add the S03-AC-11 ordering clause to the deferral note. Make R13(b) optional. | HIGH |
| 4 | SUGGESTION | S03-AC-10 | `plans/PLAN-SPEC-03.md:333-338` | `wait_searchable` checks `expected <= candidate_ceiling` "for each managed index", but the fallback is a `$vectorSearch` content probe, so a large `contacts_search` tenant would run a vector probe. | Limit the ceiling and content probe to `contact_chunks_vec`. `contacts_search` always takes the count path. | MEDIUM |

## Verdict
PASS: no violations; 4 SUGGESTION items, none blocking. Checked in plan-review mode: `plans/PLAN-SPEC-03.md` (P03, wave 1) against BLUEPRINT (DAG, owned paths, Appendix A), the constitution, SPEC-03 and the plans of the concurrent phases P01, P02a and P04a. I also checked that the interfaces line up with PLAN-00, PLAN-SPEC-02 (P02b), PLAN-SPEC-04 (P04b) and PLAN-SPEC-05. Rules covered: ARCH-01..08, TEST-01, SEC-P2, SEC-P3, SEC-UI, P1-LEX, P1..P7, SEC-INJ, SEC-SECRET and SEC-LEAK, plus owned-path disjointness, AC coverage for S03-AC-1..25, test-command plausibility, no new dependencies, and wave ordering.