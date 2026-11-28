# Plan: Hybrid Lexical + Semantic Contact Search, built with a full SDD flow

## Context
Build the pet project described in `/Users/vpolto/Public/Portfolio/design/hybrid-contact-search/DESIGN.md`, which is portfolio project #14, "Hybrid Lexical & Semantic Lead Search". The design already covers the constitution (P1–P7), acceptance criteria AC-1..AC-13, data contracts, the ingestion pipeline (A1–A10), the query path (B1–B7), ADRs, and a 6-phase pet-project plan.

The target directory `/Users/vpolto/Public/ML/vector_rag_llm_search` contains only a `.claude/` folder copied from DevDigest, a TypeScript project, and is not a git repo. This plan does two things:
1. Rewrites that SDD tooling for a Python project. The flow is spec → plan → plan review → implementer(s) → plan-verifier ∥ architecture-reviewer → bounded fix loop.
2. Uses that tooling to deliver all design phases 0–5.

**Decisions you made:**
- All phases 0–5.
- Local `mongodb/mongodb-atlas-local` running in Docker.
- OpenAI models through LangChain, with deterministic fakes in every test.
- Agents rewritten in place.
- A static HTML/vanilla JS UI served by FastAPI.
- The B1 router lives inside FastAPI.

**Defaults I chose:**
- An offline gazetteer replaces Azure Maps.
- BigQuery is replaced by local Parquet.
- Python is pinned to 3.13 through uv.

## Design adjustments (recorded as ADRs / spec defaults)
- **D3, ADR-012:** use pymongo directly (async) for `$search` and `$vectorSearch`. LangChain is used only for `ChatOpenAI`, `OpenAIEmbeddings` and the text splitter, so the security filter stays explicit.
- **D4, ADR-007:** the parse timeout is configurable, 200 ms for the fake provider and about 1500 ms for OpenAI. With a fixed 200 ms, live OpenAI calls would almost always fall back to degraded results.
- **D5:** group chunks into contacts in pure Python, not with `$unwind/$group`. This keeps unlinked chunks as "possible new leads" and enforces the rule that a low-confidence link is never the only reason a contact appears.
- **D6, closes an AC-3 leak:** semantic contact IDs are re-hydrated through `contacts` with the security filter. `explain` re-fetches chunks by ID within the caller's scope and never trusts passage text sent by the client.
- **D7, AC-4:** the LLM adapter returns a raw dict. `domain/filters.validate_parsed_query` drops invalid fields one at a time and logs each drop.
- **D8:** every chunk carries at least one `agent_id`. A row without one goes to the DLQ.
- **D9:** the lexical baseline is the flag-off pipeline. AC-1, AC-9, AC-13 and eval's "lexical" mode all reuse it.
- **D10:** links are stored as `links:[{contact_id,confidence,method}]` plus `contact_ids[]`.
- **D11:** no tiktoken and no Faker. A character splitter and seeded in-repo name lists keep tests offline and the golden set stable.
- **D12:** B7 feedback is kept minimal: `search_log` plus `POST /search/{id}/events`.
- **D14:** one database per provider (`hcs_fake`, `hcs_openai`), with a guard that refuses to ingest when the index dimensions don't match the config.

## Repo layout (package `contact_search`, CLI `hcs`)
```
CLAUDE.md README.md pyproject.toml uv.lock .python-version .env.example .gitignore docker-compose.yml Makefile
docs/design/DESIGN.md  docs/constitution.md  docs/adr/ADR-001..012  docs/INSIGHTS.md
specs/SPEC-01..06  plans/PLAN-00, PLAN-SPEC-01..06  verifications/
indexes/{contacts_search,contact_chunks_vec}.json   eval/golden_hand.jsonl   data/ (gitignored, generated)
src/contact_search/
  cli.py config.py ports.py
  domain/     pure: models contracts vocab geohash normalize hashing rules extraction entity_resolution
              filters router security fusion relaxation metrics
  ingestion/  extract normalise chunking pipeline              (A2–A10)
  query/      service explain                                   (B1–B7)
  adapters/   openai_models fake_models gazetteer mongo/{client,ingest_store,contact_directory,indexes,seed,pipelines,search_store,search_log}
  api/        app auth schemas routes static/{index.html,app.js,styles.css}
  synth/  eval/  bootstrap/ (composition root)
tests/ conftest.py fakes/ unit/ integration/ eval/
```
**Layer rules**, enforced by import-linter, grep and pytest-socket, and cited by the architecture-reviewer:

| ID | Rule |
|---|---|
| ARCH-01 | `domain` is pure: stdlib, pydantic and rapidfuzz only. |
| ARCH-02 | `ports` imports `domain` only. |
| ARCH-03 | `ingestion` and `query` import `domain` and `ports` only. Exceptions: the splitter and pyarrow. |
| ARCH-04 | `adapters` never imports application code or `api`. |
| ARCH-05 | `api` imports `query`, `domain` and `ports` only. |
| ARCH-06 | Only `bootstrap` imports `adapters` and `config`. |
| ARCH-07 | `synth` is isolated. |
| ARCH-08 | `eval` reaches adapters only through `bootstrap`. |
| TEST-01 | Unit tests are hermetic: no sockets, no openai import. |
| SEC-P2 | `SecurityScope` is built only from `AuthContext`, and it is a required argument on every `SearchStore` method. |
| SEC-P3 | LLM output enters only through `validate_*` functions. |
| SEC-UI | The UI uses `textContent` only. |
| P1-LEX | The name, email, phone and flag-off paths never call `ChatModel` or `Embedder`. |

**Test naming:** tests for design ACs are named `test_acNN_*`; tests for spec-local criteria are named `test_s0N_acK_*`. Markers are `integration` (Docker Atlas) and `eval`; unmarked tests are hermetic.

## Step S0: preflight (main session, done by me before the Workflow)
1. `git init` and an initial commit, so the verifier and reviewer can diff against a fixed base SHA.
   - Later commits happen only as checkpoint commits after each wave passes its gate.
   - By approving this plan you approve those checkpoint commits.
   - I never push.
2. Copy DESIGN.md into `docs/design/`. Write `CLAUDE.md`, `docs/constitution.md` (P1–P7, each with how it is checked), and ADR-001..006 transcribed from the design, with 005 and 006 marked superseded by 010. Add the new ADRs:

   | ADR | Decision |
   |---|---|
   | 007 | Model substitution |
   | 008 | Local Atlas |
   | 009 | Offline gazetteer |
   | 010 | Parquet + CLI runner |
   | 011 | Router in FastAPI |
   | 012 | pymongo direct |

3. **Rewrite `.claude/`:**

   **Agents** (model IDs updated):

   | Agent | Model | Change |
   |---|---|---|
   | `spec-creator` | opus-5-5 | Rewrite for this project. |
   | `implementation-planner` | opus-5-5 | Rewrite for this project. |
   | `implementer` | sonnet-5-5 | Stays inside its owned paths; runs ruff on those paths, plus mypy, lint-imports and pytest; never adds dependencies; no network access. |
   | `plan-verifier` | sonnet-5-5 | Checks with `pytest --collect-only -k acNN`; finds scope creep with `git diff $BASE_SHA` plus untracked files; writes `verifications/VERIFICATION-<id>.md`. |
   | `architecture-reviewer` | opus-5-5 | Read-only; runs `lint-imports` first and cites ARCH/SEC IDs; adds a plan-review mode; takes over security review. |
   | `researcher` | sonnet-5-5 | Kept, lightly edited. |
   | `brainstorm`, `doc-writer`, `security-reviewer`, `test-writer` | — | Deleted. |

   `agents/README.md` is rewritten to describe the new flow.

   **Command:** `commands/implement.md` is rewritten for a single plan.
   - Steps: record the base SHA → run implementer waves → run verifier ∥ reviewer → one combined fix backlog.
   - At most 3 fix iterations, stopping early if an iteration makes no progress. It never commits.

   **Hooks:**
   - The commit gate runs `ruff`, `lint-imports`, `mypy` and the hermetic `pytest` for changes under `src/` and `tests/`.
   - The devdigest MCP hook is deleted.
   - The stop-insights hook now nudges toward `docs/INSIGHTS.md` only when the working tree is dirty.

   **Settings:**
   - `settings.json`: remove the GitHub, pnpm and devdigest entries. Add env `HCS_MODEL_PROVIDER=fake`. Allow `uv`, `pytest`, `ruff`, `mypy`, `lint-imports`, `hcs`, `docker compose` and read-only git commands. Deny `Read(.env)` and `git push`.
   - `settings.local.json`: remove the devdigest entry.

   **Skills:**
   - Delete all TypeScript/DevDigest skills: drizzle, fastify, next, react\*, ui-architecture, onion, postgresql, typescript-expert, zod, pr-self-review, dependency-checker, run-plan, workflow-retro.
   - Keep `mermaid-diagram`. Keep `security`, adapted to FastAPI, pymongo and LLMs, with Mongo operator injection, prompt injection and `textContent` added. Keep `engineering-insights`, pointed at `docs/INSIGHTS.md`.
   - Add three new skills:
     - `python-architecture`: the layer map, ARCH rule IDs and the ports-and-fakes policy.
     - `mongodb-atlas-search`: patterns for `$search` and `$vectorSearch`, index JSON, waiting until an index is queryable, mongot lag, and atlas-local connection details.
     - `langchain-openai-adapters`: dict-schema structured output, prompts that pass text as quoted data, `dimensions=`, timeouts and backoff, and the fakes' contract.
4. Check that Docker is running. **You need to start Docker Desktop first; it is currently down.**

## Phase DAG for the implementers
| Phase | Wave | Owned paths (disjoint within a wave) | Depends on | Acceptance |
|---|---|---|---|---|
| P00 foundation | 0 | pyproject/uv.lock/compose/Makefile/README, cli, config, ports, domain/{models,contracts,vocab,geohash,normalize}, adapters/{openai_models,fake_models,gazetteer}, mongo/client, bootstrap/common, tests/conftest, tests/unit/foundation, tests/integration/test_atlas_capabilities.py | specs | `uv sync` and static checks green; geohash test vectors and neighbours pass; `HashingEmbedder` is deterministic (blake2b); the heuristic fake parses correctly; **Atlas capability test** passes |
| P01 synth | 1 | synth/**, bootstrap/synth, tests/unit/synth | P00 | 2 tenants, 6 sources, gazetteer, users.json, planted cases (misspelt, no-name, location-only, descriptive, duplicates, corrupt rows, injection notes); manifest; output identical for a given seed |
| P02a ingestion (hermetic) | 1 | domain/{hashing,rules,extraction,entity_resolution}, ingestion/**, tests/fakes/ingest, tests/unit/ingestion | P00 | AC-10/11/12; LLM called once per document, for leftovers only; JW ≥ 0.9 within the same geohash6; shrink-delete; reconciliation; injection resistance |
| P04a query + API (hermetic) | 1 | domain/{filters,router,security,fusion,relaxation}, query/**, api/{app,auth,schemas,routes}, tests/fakes/search, tests/unit/{query,api} | P00 | AC-1, 2, 3 (unit), 4, 6, 7, 8, 9, 13; relaxation order and notices; explain stays within scope |
| P03 store + indexes | 1 | mongo/{ingest_store,contact_directory,indexes,seed}, indexes/*.json, bootstrap/indexes, related integration tests | P00 + capability test | Idempotent index apply, then wait until queryable; seeding; smoke hits for both search types; dimension guard |
| P02b ingestion on Mongo | 2 | bootstrap/ingest, tests/integration/test_ingestion_idempotency.py | P02a, P03 | AC-10/11/12 against real Mongo; `hcs ingest` prints the reconciliation line and a digest |
| P04b Mongo search | 2 | mongo/{pipelines,search_store,search_log}, bootstrap/api, tests/unit/adapters, tests/integration/test_search_*, test_access_control | P03, P04a | AC-3 integration across tenants and restricted agents (contacts, chunks, evidence, explain); AC-5 geohash6 + 8 neighbours, falling back to zip or city; AC-6/7 end to end |
| P06 UI | 2 | api/static/**, tests/unit/api/test_static.py | P04a | Search box, evidence chips, "why" button, relaxation and degraded notices, possible new leads; SEC-UI |
| P05 eval | 3 | domain/metrics, eval/** (golden_hand frozen once committed), bootstrap/eval, tests/{unit,}/eval | P01, P02b, P04b | recall@10, MRR, nDCG@10 per class × mode; **gate: hybrid ≥ lexical on every class and > lexical on location-only and descriptive**; the report names provider and model |

Only P00 may edit `pyproject.toml`, `uv.lock`, `cli.py` and `conftest.py`. `cli.py` dispatches lazily to `bootstrap.<x>:main`, which each later phase owns. Because owned paths are disjoint, implementers in the same wave can share one working tree; no worktrees are needed.

## Orchestration: Workflow scripts (ultracode), one per stage, so I stay in the loop
Workflow agents run as `general-purpose` with an instruction to "read and follow `.claude/agents/<role>.md`", so the rewritten roles apply without restarting the session.

| Stage | Agents | Gate and cap |
|---|---|---|
| S1 specs | 6× spec-creator in parallel (SPEC-01..06, NN pre-assigned) | I collect all `[NEEDS CLARIFICATION]` items into one question batch for you, then apply your answers. At most 2 rounds. |
| S2 plans | 7× implementation-planner (PLAN-00 + 6), given the master DAG and owned-path table | (a) A mechanical check that every AC and S0N-AC is covered and owned paths in a wave are disjoint. (b) architecture-reviewer in plan-review mode. (c) Your approval. At most 2 revisions. |
| S3 wave 0 | implementer(P00), then the capability test | Verifier ∥ reviewer, then a fix loop of at most 3 iterations. **If the capability test fails, stop and revisit ADR-008.** |
| S4 waves 1–3 | Parallel implementers per wave | Each plan gets verifier ∥ reviewer, then one combined backlog (Missing/Partial plus CRITICAL/WARNING) routed to the owning implementer. At most 3 iterations, stopping on no progress. A checkpoint commit follows each wave. |
| S5 integration | `pytest -m integration`, everything | All green; at most 2 fix iterations. |
| S6 E2E + eval | The script below, producing `E2E-REPORT.md` and `EVAL-REPORT.md` | The eval gate must pass. Fixes may **not** change the golden set, planted cases or metric definitions without your approval (P7). At most 2 iterations, then I hand you the per-class table. |
| S7 close | engineering-insights → `docs/INSIGHTS.md` | Summary plus a UI walk-through checklist. |

## Key risks, checked by the P00 capability test
- atlas-local supports `create_search_index(type="vectorSearch")` with filter fields, and the index can be polled until `queryable`.
- `$vectorSearch` supports `$in` on array fields, date ranges and `$and`.
- `$search` supports `equals`/`in` on token fields inside `compound.filter`, `geoWithin` circle, and fuzzy text.
- mongot lag after writes is handled by `wait_until_searchable`. This is the main source of flaky tests.
- If compound `should` is empty, the lexical retriever is skipped.
- Which current small OpenAI chat model supports function calling is confirmed at P00. `temperature` is sent only if the model accepts it.

## Verification (end to end, `make e2e`)
```
docker compose up -d --wait && uv sync
uv run ruff check src tests && uv run lint-imports && uv run mypy src
uv run pytest -m "not integration and not eval"
export HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01
uv run hcs synth --seed 42 && uv run hcs indexes apply --wait && uv run hcs seed contacts
uv run hcs ingest --all     # run 1: read=upserted+skipped+dlq, digest D1, DLQ == planted corrupt rows (AC-12)
uv run hcs ingest --all     # run 2: upserted=0 (AC-11)
uv run hcs ingest --all --retry-window <run1>   # digest == D1 (AC-10)
uv run hcs indexes wait && uv run pytest -m integration          # AC-3, AC-5, AC-6/7
uv run hcs serve &   # curl: name query → no LLM calls; descriptive → evidence + relaxations; flag off == lexical (AC-13)
uv run hcs eval --modes lexical,semantic,hybrid --gate           # must exit 0
```
- **Optional live run** (reported, not gating): the same sequence with `HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai`. It needs `OPENAI_API_KEY`.
- **Manual UI walk-through** at `http://localhost:8000/`: go through every planted case as a team-lead token, then again as a restricted-agent token.

---

## Appendix A — Implementation details (binding defaults for specs/plans)

### A.1 Fakes (tests and default provider)
- **HashingEmbedder**: signed feature hashing via `hashlib.blake2b` (never Python `hash()` — salted per process). Features: lower-cased word unigrams + char 3-grams, stopwords removed; L2-normalised; `dims = HCS_EMBED_DIMS` (default 512). **No synonym map tuned to the golden set** (P7 honesty).
- **HeuristicChatModel** (deterministic):
  - `parse_query`: gazetteer terms → `location_text`; vocab → features / property type / beds / intent; fixed relative-date table ("last spring", "last summer", "last year", "this year", "last month", …) resolved against injected `today`; remaining text → `semantic_text`; capitalised name-like tokens → `name_fragment`.
  - `extract_signals`: leftover person names (capitalised bigrams), address-like spans.
  - `explain`: template citing chunk ids.
  - Scriptable per input (dict of input → raw output) for adversarial tests: extra `tenant_id` field, invalid enum, malformed JSON, exceptions, delays.
- Both fakes satisfy the same ports as the OpenAI adapters; all ports are `async`.

### A.2 OpenAI adapter
- `ChatOpenAI(model=HCS_CHAT_MODEL)`; `with_structured_output(<json-schema dict>, method="function_calling")` → raw dict (never a Pydantic class at the adapter — validation is domain's job, AC-4).
- Send `temperature=0` only if the model supports it (reasoning models reject it).
- `OpenAIEmbeddings(model="text-embedding-3-small", dimensions=HCS_EMBED_DIMS)`; batches of 16; exponential backoff on 429.
- Prompts pass user query / warehouse text as **quoted data** inside a fixed prompt.
- No tiktoken (downloads BPE on first use): character splitter, 1600 chars ≈ 400 tokens, 200 overlap.

### A.3 Config (pydantic-settings, prefix `HCS_`)
`MODEL_PROVIDER` (fake|openai, default fake), `CHAT_MODEL`, `EMBED_MODEL`, `EMBED_DIMS` (512), `MONGODB_URI` (default `mongodb://localhost:27017/?directConnection=true`), `DB` (hcs_fake / hcs_openai), `SEMANTIC_ENABLED` (true), `PARSE_TIMEOUT_MS` (200 fake / 1500 openai), `SEARCH_TIMEOUT_MS`, `TODAY` (clock override), `DATA_DIR` (./data), `RRF_K` (60), `LINK_CONFIDENCE_MIN` (0.9), `QUERY_MAX_LEN` (300).

### A.4 Auth (pet project)
`data/users.json` (generated by synth): bearer token → `{user_id, tenant_id, visible_agent_ids[], role}`; per tenant one team-lead (all agents) and one restricted agent (own id only). `api/auth.py` resolves `Authorization: Bearer <token>` → `AuthContext`; `domain/security.py` builds `SecurityScope` from it (SEC-P2).

### A.5 API surface
- `POST /search` `{query}` → `{search_id, query_class, degraded, relaxations[], results:[{contact_id, name, score, lexical_rank?, semantic_rank?, evidence:[{chunk_id, text, source, event_date}]}], possible_new_leads:[{chunk_id, text, source, event_date}]}`
- `POST /search/{search_id}/explain` `{contact_id, chunk_ids[]}` → `{text, citations[]}` — chunks re-fetched under scope, must be linked to contact (D6).
- `POST /search/{search_id}/events` `{type: click|open, contact_id}`.
- `GET /` → static UI. `GET /healthz`.
- Errors never leak internals; query capped at `QUERY_MAX_LEN`.

### A.6 Atlas specifics (verify in P00 capability test)
1. Pinned `mongodb/mongodb-atlas-local` tag; `docker compose up -d --wait` with healthcheck; `?directConnection=true`.
2. `create_search_index(SearchIndexModel(definition, name, type="vectorSearch"))` incl. filter fields; poll `list_search_indexes(name)` until `queryable is True`.
3. `$vectorSearch.filter` supports `$in` on array fields, date ranges, `$and`.
4. `$search` security filter must be **Atlas Search operators** (`equals`/`in` on `token`-mapped fields inside `compound.filter`), not MQL `$match` after `$search` (that filters after limit). `geoWithin` circle on `geo` mapping; `text` with `fuzzy.maxEdits: 2`.
5. mongot is eventually consistent after writes → `wait_until_searchable(coll, expected_count)` helper used by integration fixtures and `hcs indexes wait`.
6. Empty compound `should` → skip lexical retriever; else `minimumShouldMatch: 1`.

### A.7 Lexical baseline (D9)
Flag-off path = `$search` compound over the raw query: fuzzy text on first/last name, equals on normalised email, equals on E.164 phone, + security filter. Reused by AC-1, AC-9 fallback, AC-13, eval "lexical" mode.

### A.8 Libraries (pin in P00)
fastapi, uvicorn, pydantic, pydantic-settings, pymongo≥4.13 (AsyncMongoClient), pyarrow, rapidfuzz, langchain-core, langchain-openai, langchain-text-splitters. Dev: pytest, pytest-asyncio, pytest-socket, httpx, ruff, mypy, import-linter. **No** Faker, tiktoken, langchain-mongodb, geohash libs (in-repo `domain/geohash.py`, verify `(57.64911, 10.40744)` → `u4pruydqqvj`).

### A.9 Test conventions
- Design ACs: `test_acNN_<what>` (two-digit, e.g. `test_ac03_…`); spec-local: `test_s0N_acK_<what>`. Verify via `uv run pytest --collect-only -q -k ac03`.
- Markers: `integration` (needs Docker Atlas), `eval`. Unmarked = hermetic; `pytest-socket` disables sockets for them; `conftest.py` forces `HCS_MODEL_PROVIDER=fake` and removes `OPENAI_API_KEY`.
- Fakes for stores live in `tests/fakes/` (in-memory + call-recording spies).

### A.10 Determinism
`HCS_TODAY` overrides the clock; synth is seeded (`random.Random(seed)`), in-repo name lists; same seed → byte-identical outputs.
