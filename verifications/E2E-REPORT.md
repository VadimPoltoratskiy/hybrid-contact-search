# E2E Report: BLUEPRINT "Verification" sequence

- **Run date:** 2026-11-29 (wall clock). Pinned clock: `HCS_TODAY=2026-06-01`
- **Environment:** `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01`, macOS (Darwin 24.6.0), Docker `mongodb/mongodb-atlas-local:8.0.38` (pinned digest)
- **Models:** chat `heuristic-v1` (HeuristicChatModel), embedder `hashing-v1@512` (HashingEmbedder)
- **Method:** the steps of `make e2e` (which implements the BLUEPRINT sequence) were run one at a time so that each step's output could be captured. Like `make e2e`, the run first drops `hcs_fake` to start from a clean state. The API smoke test was broader than the Makefile's curl checks. It covered all 97 queries (18 hand-golden, 66 planted, 6 email probes, 6 phone probes and 1 name probe), plus an in-process run with spies to count model calls and a capture with the semantic flag off.
- **Overall verdict: PASS.** Every step exited 0, and every acceptance check below passed.

## Summary

| # | Step | Result | ACs |
|---|---|---|---|
| 1 | `docker compose up -d --wait` | PASS | infra |
| 2 | `uv sync --locked` | PASS | - |
| 3 | Static checks: ruff check, ruff format --check, lint-imports, mypy | PASS | ARCH-01..08 |
| 4 | Hermetic tests | PASS (931 passed) | TEST-01, all unit ACs |
| 5 | Drop `hcs_fake`, `hcs synth --seed 42` | PASS | determinism |
| 6 | `hcs indexes apply --wait` | PASS | - |
| 7 | `hcs seed contacts` | PASS | - |
| 8 | `hcs ingest --all` (run 1) | PASS | AC-12 |
| 9 | `hcs ingest --all` (run 2) | PASS | AC-11 |
| 10 | `hcs ingest --all --retry-window run-000001` | PASS | AC-10, AC-11, AC-12 |
| 11 | DB check: DLQ fields, chunk duplicates | PASS | AC-10, AC-12 |
| 12 | `hcs indexes wait` | PASS | - |
| 13 | `pytest -m integration` | PASS (209 passed) | AC-3, AC-5, AC-6, AC-7 |
| 14 | `hcs serve` smoke test, semantic flag on | PASS | AC-1, AC-6, AC-7, B4 relaxations |
| 15 | `hcs serve` with `HCS_SEMANTIC_ENABLED=false` | PASS | AC-13 |
| 16 | `hcs eval --modes lexical,semantic,hybrid --gate` | PASS (exit 0) | eval gate, AC-3 safety |

## Step detail

### 1. Atlas container
```
$ docker compose up -d --wait
 Container vector_rag_llm_search-atlas-1  Running
 Container vector_rag_llm_search-atlas-1  Waiting
 Container vector_rag_llm_search-atlas-1  Healthy
exit=0
```
**PASS**

### 2. Dependencies
```
$ uv sync --locked
Resolved 71 packages in 6ms
Checked 69 packages in 1ms
```
**PASS**

### 3. Static checks
```
$ uv run ruff check src tests          -> All checks passed!                    exit=0
$ uv run ruff format --check src tests -> 194 files already formatted           exit=0
$ uv run lint-imports                  -> ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b, 08 KEPT
                                          Contracts: 10 kept, 0 broken.          exit=0
$ uv run mypy src                      -> Success: no issues found in 82 source files  exit=0
```
**PASS**: all layer contracts ARCH-01..08 are kept.

### 4. Hermetic test suite
```
$ uv run pytest -q -m "not integration and not eval"
931 passed, 216 deselected, 1 warning in 24.51s
exit=0
```
**PASS**. The single warning comes from pytest-socket blocking a `getaddrinfo` call, which is the expected TEST-01 behaviour.

### 5. Clean DB and synth
```
$ python -c '... c.drop_database("hcs_fake") ...'   -> dropped hcs_fake
$ uv run hcs synth --seed 42
synth seed=42 today=2026-06-01 batch=1 data_dir=data
tenants=2 agents=8 contacts=300 users=4
source=showing_notes rows=600 corrupt=2 injection=2
source=call_summaries rows=400 corrupt=2 injection=2
source=email_log rows=500 corrupt=2 injection=2
source=open_house_signins rows=240 corrupt=2 injection=2
source=listing_descriptions rows=120 corrupt=2 injection=2
source=crm_activity rows=600 corrupt=2 injection=2
planted_cases=66 planted_digest=sha256:430d2703d130df7247ce870a7abf219a9ef5aaa82b232b0888fdd83757658011
exit=0
```
**PASS**. There are **12 planted corrupt rows** (2 per source across 6 sources).

### 6. Search indexes
```
$ uv run hcs indexes apply --wait
contacts.contacts_search: created
contact_chunks.contact_chunks_vec: created
contacts.contacts_search: queryable (READY) after 1.0s
contact_chunks.contact_chunks_vec: queryable (READY) after 0.0s
exit=0
```
**PASS**

### 7. Seed contacts
```
$ uv run hcs seed contacts
seed contacts: read=300 upserted=300 rejected=0 deleted=0
  tenant=brk_001 read=150 upserted=150 rejected=0 deleted=0
  tenant=brk_002 read=150 upserted=150 rejected=0 deleted=0
exit=0
```
**PASS**

### 8. Ingest run 1 (AC-12)
```
$ uv run hcs ingest --all
ingest run=run-000001 retry_of=none upper_bound=2026-06-01T23:59:59Z db=hcs_fake embedding_model=hashing-v1@512
source=showing_notes read=600 upserted=598 skipped=0 dlq=2 chunks_written=604 ...
source=call_summaries read=400 upserted=398 skipped=0 dlq=2 chunks_written=400 ...
source=email_log read=500 upserted=498 skipped=0 dlq=2 chunks_written=498 ...
source=open_house_signins read=240 upserted=238 skipped=0 dlq=2 chunks_written=238 ...
source=listing_descriptions read=120 upserted=118 skipped=0 dlq=2 chunks_written=118 ...
source=crm_activity read=600 upserted=598 skipped=0 dlq=2 chunks_written=598 ...
total read=2460 upserted=2448 skipped=0 dlq=12 chunks_written=2456 chunks_deleted=0 llm_calls=1985
digest=sha256:e774833c5e53d047aeb98c94e688e5ba1f072176989a32b85e88bd692428b4ed
exit=0
```
- Reconciliation: read 2460 = upserted 2448 + skipped 0 + dlq 12. This holds for every source and for the total. **PASS**
- DLQ count is 12, matching the 12 planted corrupt rows, and the run continued past them. **PASS (AC-12)**
- D1 = `sha256:e774833c...b4ed`

### 9. Ingest run 2 (AC-11)
```
$ uv run hcs ingest --all
ingest run=run-000002 retry_of=none ...
source=... read=0 upserted=0 skipped=0 dlq=0 ...   (all 6 sources)
total read=0 upserted=0 skipped=0 dlq=0 chunks_written=0 chunks_deleted=0 llm_calls=0
digest=sha256:e774833c5e53d047aeb98c94e688e5ba1f072176989a32b85e88bd692428b4ed
exit=0
```
**PASS (AC-11)**: `upserted=0` on every source line and on the total, and the digest is unchanged. Run 2 reads 0 rows because the watermark advanced after run 1. The hash-skip path under AC-11 is exercised fully in step 10.

### 10. Retry the run 1 window (AC-10, AC-11)
```
$ uv run hcs ingest --all --retry-window run-000001
ingest run=run-000003 retry_of=run-000001 upper_bound=2026-06-01T23:59:59Z ...
source=showing_notes read=600 upserted=0 skipped=598 dlq=2 chunks_written=0 ... llm_calls=0
... (all sources: upserted=0, skipped=read-2, dlq=2, chunks_written=0, llm_calls=0)
total read=2460 upserted=0 skipped=2448 dlq=12 chunks_written=0 chunks_deleted=0 llm_calls=0
digest=sha256:e774833c5e53d047aeb98c94e688e5ba1f072176989a32b85e88bd692428b4ed
exit=0
```
- The digest equals D1. **PASS (AC-10)**
- The same window is re-read: all 2448 unchanged documents are hash-skipped, with `llm_calls=0` and `chunks_written=0`. **PASS (AC-11)**
- The same 12 corrupt rows go to the DLQ again, and the run continues. **PASS (AC-12)**

### 11. Direct DB check (`hcs_fake`)
```
collections: ['contact_chunks', 'contacts', 'dead_letter', 'ingest_state', 'search_log']
dead_letter docs total: 24   keys: [at, doc_id, reason, run_id, stage]
by stage: normalise/run-000001 = 12, normalise/run-000003 = 12
sample: {run_id: run-000001, stage: normalise, doc_id: showing_notes:84284, reason: missing_agent_id}
sample: {run_id: run-000001, stage: normalise, doc_id: call_summaries:5067, reason: empty_text}
contact_chunks docs: 2456   distinct _id: 2456   duplicate chunk_id: 0
```
**PASS**. Each DLQ entry carries its stage and reason (AC-12). After the retry the chunk set has no duplicates: 2456 chunks, equal to run 1's `chunks_written` (AC-10).

### 12. Index catch-up
```
$ uv run hcs indexes wait
contacts.contacts_search: tenant=brk_001 searchable 150/150
contacts.contacts_search: tenant=brk_002 searchable 150/150
contact_chunks.contact_chunks_vec: tenant=brk_001 searchable 1228/1228
contact_chunks.contact_chunks_vec: tenant=brk_002 searchable 1228/1228
exit=0
```
**PASS**

### 13. Integration tests (AC-3, AC-5, AC-6, AC-7)
```
$ uv run pytest -q -m integration
209 passed, 938 deselected, 1 warning in 142.53s
exit=0
```
**PASS**. The one warning is cosmetic: `test_s00_ac9_atlas_fixture_fails_when_unreachable` has a stray `@pytest.mark.asyncio` mark on a sync test (`tests/integration/test_atlas_capabilities.py:958`).

### 14. API smoke test, semantic flag on (AC-1, AC-6, AC-7, relaxations)
`uv run hcs serve &`, then wait for `GET /healthz` to return `{"status":"ok"}`. The token is the `team_lead` token from `data/users.json`.

curl checks:
```
POST /search {"query":"Dana Pedersen"}
  query_class=name degraded=false relaxations=[] n_results=1 with_evidence=0 new_leads=0
  c_20012 "Dana Valentine" lexical_rank=1 semantic_rank=None
POST /search {"query":"house with a pool near Lakeview Drive"}
  query_class=descriptive relaxations=[] n_results=20 with_evidence=20 new_leads=5
  c_20117 semantic_rank=1 evidence=(open_house_signins, 2026-01-23, "Loved the pool.")
POST /search {"query":"seller of a 3-bed house that has a balcony, on Alder Lane"}
  query_class=descriptive relaxations=["widen_geohash5","drop_features"] n_results=20 with_evidence=19
POST /search {"query":"seller with a waterfront townhouse with a wine cellar on Alder Lane in the last 7 days"}
  query_class=descriptive relaxations=["widen_geohash5","drop_features"] n_results=20 with_evidence=19
```

Broader capture of 97 queries over HTTP. Every response was HTTP 200, and email and phone probes for 6 real contacts returned that contact at rank 1 with no evidence.

AC-1 check: in-process against the same Atlas DB, wired with the served `build_query_services` and call-counting spies around the chat model and embedder:
```
routed_class=descriptive  n= 50 hybrid_chat_calls= 50 hybrid_embed_calls= 50 lexical_mode_model_calls=0
routed_class=email        n=  6 hybrid_chat_calls=  0 hybrid_embed_calls=  0 lexical_mode_model_calls=0
routed_class=name         n= 35 hybrid_chat_calls=  0 hybrid_embed_calls=  0 lexical_mode_model_calls=0
routed_class=phone        n=  6 hybrid_chat_calls=  0 hybrid_embed_calls=  0 lexical_mode_model_calls=0
in-process hybrid vs HTTP flag-on: compared 97 queries: 97 identical, 0 differ
```
- **AC-1 PASS**: name, email and phone queries make zero chat and embedder calls, return no evidence and have `relaxations=[]` (P1-LEX).
- **AC-6 / AC-7 PASS**: descriptive queries return fused contact-level results, and each semantically matched contact carries evidence with source and event date.
- Relaxations are reported when filtered vector retrieval is widened (`widen_geohash5`, `drop_features`). **PASS**

The server was stopped afterwards, and `/healthz` stopped answering.

### 15. API with `HCS_SEMANTIC_ENABLED=false` (AC-13)
The server was restarted with `HCS_SEMANTIC_ENABLED=false`, and the same 97 queries were sent over HTTP.
```
flag-off HTTP vs in-process lexical mode:  compared 97 queries: 97 identical, 0 differ
flag-off HTTP vs flag-on HTTP:             47 identical, 50 differ (all 50 are flag-on class 'descriptive')
flag-off: any evidence? False  any semantic_rank? False  any new leads? False  any relaxations? False  statuses: {200}
POST /search {"query":"house with a pool near Lakeview Drive"} (flag off)
  {"query_class":"descriptive","degraded":false,"relaxations":[],"results":[],"possible_new_leads":[]}
```
**AC-13 PASS**: with the flag off, the comparison covers query_class, degraded, relaxations, possible_new_leads, and per contact the contact_id, score, lexical_rank, semantic_rank and evidence. All of these are identical to the lexical-only baseline on every query. Name, email and phone queries are unchanged between flag on and flag off. The server was stopped afterwards.

### 16. Evaluation gate
```
$ uv run hcs eval --modes lexical,semantic,hybrid --gate
hcs eval  provider=fake  chat=heuristic-v1  embed=hashing-v1@512  db=hcs_fake  seed=42  date=2026-06-01
gate    PASS  (12 rules)
safety  access_control 0/1008  explain 0/204  adversarial 0/72
report  data/eval_report.json
exit 0 (success)
```
**PASS**. See `verifications/EVAL-REPORT.md` for the full table.

## AC traceability

| AC | Evidence in this run | Verdict |
|---|---|---|
| AC-1 | Spy counts: 0 chat and 0 embed calls across 47 name, email and phone queries. Name query curl gave `relaxations=[]` and no evidence | PASS |
| AC-3 | Integration suite passed (209). Eval safety: access_control 0/1008 violations, adversarial 0/72 | PASS |
| AC-5 | Integration suite passed. Location relaxation `widen_geohash5` observed over HTTP | PASS |
| AC-6 | Integration suite passed. HTTP results are contacts with RRF scores and lexical/semantic ranks | PASS |
| AC-7 | Integration suite passed. Every descriptive result with `semantic_rank` carried evidence (source, event_date) | PASS |
| AC-10 | Retry-window digest equals D1 (`sha256:e774833c...b4ed`). 2456 chunks, 0 duplicate chunk_id | PASS |
| AC-11 | Run 2 `upserted=0`. Retry run `skipped=2448 upserted=0 llm_calls=0` | PASS |
| AC-12 | `dlq=12` equals 12 planted corrupt rows. DLQ docs carry stage and reason, and the run continued | PASS |
| AC-13 | Flag-off HTTP equals lexical mode on 97 of 97 queries | PASS |

## Notes (not failures)
- The Makefile's e2e recipe does not itself check the DLQ count against the planted corrupt rows, or flag-off against lexical. This run checked both manually (steps 8, 11 and 15).
- The scratchpad smoke helper wrote nothing into the repo. The HTTP queries added rows to `hcs_fake.search_log` (DB only). `hcs synth` and `hcs eval` regenerated `data/` and `data/eval_report.json`, which is the expected output of those commands.
- The optional live OpenAI run and the manual UI walk-through were not part of this task and were not run.

## Atlas edge cases (2026-11-30)

Stress validation of PLAN-SPEC-03-atlas-edges (P03d: E1 ghost READY, E2 stuck stale entry; S03-AC-28..S03-AC-33) against the live atlas-local container (`mongodb/mongodb-atlas-local:8.0.38`, up and healthy). The fake provider was used (`HCS_MODEL_PROVIDER=fake`, `HCS_EMBED_DIMS=512`). Only scratch databases named `hcs_atlasval_*` were used, and every one was dropped at the end. `hcs_fake`, `hcs_openai` and the existing `hcs_test_*` databases were not touched. The acceptance criteria below were registered before the run and were not changed. The harness scripts and their raw JSON results are in the session scratchpad (`atlas_val/scenario_{a,b,c}.py`, `result_{a,b,c}.json`). They are not part of the repo.

**Verdict: ACCEPTED.** (a) 30/30, (b) 10/10, (c) 10/10 and 10/10. Hermetic and integration suites green.

| Check | Pre-registered criterion | Result |
|---|---|---|
| (a) drop, then apply | 30/30 runs of [`apply --wait` on the scratch DB, `dropDatabase`, immediately `HCS_DB=<scratch> uv run hcs indexes apply --wait`]: exit 0, both `created` and READY, then a real probe (1 contact + 1 chunk of 512 dims) returned by `$search` and `$vectorSearch` within 30 s. Report ghost windows seen by a parallel listing poller | **30/30 PASS**. Ghost READY window seen in **6/30** runs (see below) |
| (b) drop while PENDING | 10/10 runs of [create both indexes, drop the DB while `contact_chunks_vec` is listed `PENDING`, then `uv run hcs indexes apply --wait`]: exit 0 within the spec limit, both READY | **10/10 PASS** (12 attempts; 2 were discarded before the apply because the first listing was already `BUILDING`) |
| (c) live, no churn | 10 consecutive applies on a healthy DB with live READY indexes: all `unchanged`, ids never change, no drop issued | **10/10 PASS** (CLI, ids polled) and **10/10 PASS** (in-process, command-monitored) |

### (a) Drop, then immediate apply (E1, S03-AC-29..S03-AC-31)
- The apply was launched 0.012 to 0.060 s after `dropDatabase` returned. Apply plus wait took 0.37 to 2.94 s (median 1.78 s). Every run printed `contacts.contacts_search: created`, `contact_chunks.contact_chunks_vec: created` and two `queryable (READY)` lines. After each run, both listed ids differed from the ids before the drop (30/30).
- Real probe: the inserted contact and chunk were returned by `$search` and `$vectorSearch` in 0.91 to 1.04 s (30/30, limit 30 s).
- Ghost window (parallel poller, about every 20 ms): the listing showed the **old** id as `READY` and `queryable: true` after the post-drop empty listing in **6/30** runs (runs 4, 5, 10, 16, 17, 29). Each time it was `contacts_search`. The window ran 0.26 to 0.54 s after the drop, then the entry turned `DOES_NOT_EXIST` and left the listing. A loose count of 14/30 also counted polls that started before `dropDatabase` returned, so it is not reported as the result.
- Supplementary, not a criterion: 30 more drop-then-apply runs went in-process through the same CLI entry point (`bootstrap.indexes.amain`), with `_classify` wrapped. Apply itself classified a READY listing as `ghost` in **15/30** runs, for both `contacts_search` and `contact_chunks_vec`. All 30 still ended `created` and READY, and the real probe succeeded. Before the fix, an apply that read inside the window reported `unchanged` and left no index (ADR-008 amendment).

### (b) Drop while the vector index is PENDING (E2, S03-AC-32, S03-AC-33)
- The DB was dropped 0.011 to 0.015 s after `create_search_index`, with the vector index listed `PENDING`. Apply plus wait exited 0 in 1.94 to 4.05 s (median 3.35 s). The `created` lines were printed by 4.01 s. The spec limit is 150 s for the apply phase (120 s stale path from first observation, plus a 30 s startup budget) and 270 s in total (plus a 120 s READY wait). Both indexes were READY, and a real probe succeeded in 10/10 runs.
- **Not reproduced: the stuck entry.** The old `DOES_NOT_EXIST` vector entry left the listing by itself within 0.0 to 0.60 s in every run, so the 10 s stuck threshold was never reached and the guarded drop was never issued on real Atlas. Six more exploratory attempts (0, 2000 or 5000 pre-filled chunks; dropped while `PENDING`, `BUILDING` or `READY`) also cleared within 0.8 s, and all exited 0. On real Atlas, the guarded-drop path is still evidenced only by the scripted offline tests (`tests/integration/test_store_offline.py`, S03-AC-32 and S03-AC-33), as in VERIFICATION-P03d.

### (c) Healthy DB, live READY indexes (S03-AC-29 / S03-AC-31 no-regression)
- CLI: 10 runs of `uv run hcs indexes apply` printed exactly `contacts.contacts_search: unchanged` and `contact_chunks.contact_chunks_vec: unchanged`, exit 0, 0.27 to 0.31 s each. A parallel poller (about every 20 ms) saw only the original id and status `READY` for both indexes, and the index was never missing from the listing.
- In-process, with a global pymongo `CommandListener` on the scratch DB: 10 more applies all printed `unchanged`. The commands sent were `aggregate`, `createIndexes`, `explain`, `listCollections` and `listIndexes`. There was **no** `dropSearchIndex`, `updateSearchIndex`, `createSearchIndexes` or document write. Each run sent exactly 2 `explain` probes (one per managed index, S03-AC-31). The `createIndexes` is the existing secondary-index path: the partial `dead_letter` index is always sent by design (S03-AC-26), and the server treats it as a no-op. It does not touch search indexes.

### Suites
```
uv run ruff check src tests          All checks passed!
uv run ruff format --check src tests 208 files already formatted
uv run lint-imports                  Contracts: 10 kept, 0 broken.
uv run mypy src                      Success: no issues found in 85 source files
uv run pytest -q -m "not integration and not eval"   1250 passed, 297 deselected, 1 warning in 56.20s
uv run pytest -q -m integration                      289 passed, 1258 deselected, 1 warning in 178.94s
```
The integration suite was run twice, and it passed 289/289 both times. The one warning is the existing asyncio-mark warning on `test_s00_ac9_atlas_fixture_fails_when_unreachable` in `test_atlas_capabilities.py`. The hermetic warning is the intentional socket-block test.

### Notes
- (a) follows the pre-registered `uv run hcs` launch. Apply's stdout does not say whether it read a ghost, so the 6/30 is what the poller saw, not what apply classified. The supplementary in-process loop has no `uv` start-up delay and instruments apply directly. It shows apply meeting a ghost in 15/30 runs and still passing.
- No code was changed by this validation.
