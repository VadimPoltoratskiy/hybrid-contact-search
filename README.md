# Hybrid Lexical + Semantic Contact Search (`hcs`)

Find CRM contacts by what you remember, not only by their name.

> *"the couple selling the 3-bed with a pool near Lakeview Drive, sometime last spring"*

This project adds a **semantic retrieval path** next to an unchanged **lexical** (Atlas Search)
path. Warehouse records such as showing notes, call summaries, emails, open-house sign-ins,
listings and CRM events become metadata-enriched chunks in a MongoDB Atlas Vector Search index.
The two result lists are fused per contact with Reciprocal Rank Fusion, and **every semantic match
carries its evidence**: the passage, its source and its date.

It is a working implementation of a design study for an invented real-estate CRM
([`docs/design/DESIGN.md`](docs/design/DESIGN.md)). It runs entirely on a laptop: synthetic
Parquet data replaces BigQuery, an offline gazetteer replaces Azure Maps, and
`mongodb/mongodb-atlas-local` in Docker replaces Atlas. Models are OpenAI through LangChain, with
deterministic offline fakes as the default.

**For the full explanation, read [`docs/SYSTEM-OVERVIEW.md`](docs/SYSTEM-OVERVIEW.md).**

## Why

Agents lose leads when search fails: they forgot the name, made a typo the fuzzy matcher can't
bridge, or the contact never had a name (an open-house sign-in, a call, a note on a listing). The
agent then creates a duplicate contact or loses the lead. The data to find that contact usually
exists, but it is spread over warehouse records that name search cannot reach.

## What it does

- **One search box** for name, email, phone, typo, location and descriptive queries.
- **A router** sends name, email and phone queries straight to the lexical path: no model call,
  no vector search, no added latency.
- **Query understanding**: descriptive queries are parsed into a closed filter schema (place,
  property type, beds, features, intent, timeframe). LLM output is validated and never trusted.
- **Filtered vector search** with geohash pre-filters and stepwise relaxation (timeframe, then
  wider area, then features), reported to the user.
- **Contact-level RRF fusion** of the lexical and semantic lists.
- **Evidence and explanations**: 1-3 passages per semantic match, plus an on-demand, cited
  "why this contact?" line.
- **Possible new leads**: matching records not yet linked to any contact.
- **Server-side access control** on every retriever: tenant and agent scope come from the token,
  never from the model.
- **Graceful degradation**: if a model call fails or times out, results fall back to lexical
  search plus model-free place and chunk lookups, marked `degraded`.
- **Incremental, idempotent ingestion**: watermarks, content hashes, rule-first extraction (the
  LLM sees only leftovers, once per document), and a dead-letter store.
- **A feature flag**: with the semantic path off, the system behaves exactly like lexical-only
  search.

## Architecture

```mermaid
flowchart LR
  PQ[(Synthetic Parquet<br/>warehouse)] --> ING[hcs ingest<br/>normalise, hash, chunk,<br/>extract, geo, link, embed]
  ING --> K[(contact_chunks<br/>Vector Search)]
  UI[Browser UI] --> API[hcs serve<br/>FastAPI]
  API --> R{router}
  R -- name / email / phone --> LEX[$search on contacts]
  R -- descriptive --> P[parse + validate<br/>+ geocode]
  P --> LEX
  P --> VEC[$vectorSearch on<br/>contact_chunks]
  LEX --> F[RRF fusion<br/>+ evidence]
  VEC --> F
  F --> API
  C[(contacts<br/>Atlas Search)] --- LEX
  K --- VEC
```

The package `contact_search` uses a ports-and-adapters layout: a pure `domain`, async `ports`,
application services (`ingestion`, `query`), `adapters` (pymongo, OpenAI, fakes, gazetteer), `api`
and a `bootstrap` composition root. `import-linter` enforces the layer rules on every commit.

| Layer | Path |
|---|---|
| Pure logic: router, filter validation, security scope, fusion, relaxation, geohash, extraction rules, metrics | [`src/contact_search/domain/`](src/contact_search/domain/) |
| Ports (Protocols) | [`src/contact_search/ports.py`](src/contact_search/ports.py) |
| Ingestion pipeline | [`src/contact_search/ingestion/`](src/contact_search/ingestion/) |
| Query service | [`src/contact_search/query/`](src/contact_search/query/) |
| MongoDB, OpenAI, fake models, gazetteer | [`src/contact_search/adapters/`](src/contact_search/adapters/) |
| FastAPI routes, auth, static UI | [`src/contact_search/api/`](src/contact_search/api/) |
| Composition root, one entry point per CLI command | [`src/contact_search/bootstrap/`](src/contact_search/bootstrap/) |
| Synthetic data generator | [`src/contact_search/synth/`](src/contact_search/synth/) |
| Evaluation harness | [`src/contact_search/eval/`](src/contact_search/eval/) |
| Index definitions | [`indexes/`](indexes/) |

**Stack:** Python 3.13, uv, FastAPI, pymongo (async), MongoDB Atlas Search and Vector Search
(atlas-local), LangChain (`ChatOpenAI`, `OpenAIEmbeddings`, text splitter), pyarrow, rapidfuzz,
vanilla JS.

## Quickstart

Requirements: [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync
make hooks                          # once per clone: enable the git pre-commit gate
docker compose up -d --wait         # local Atlas (mongod + mongot)

uv run hcs synth --seed 42          # generate the synthetic warehouse into data/
uv run hcs indexes apply --wait     # create search, vector and secondary indexes
uv run hcs seed contacts            # load contacts
uv run hcs ingest --all             # build chunks; prints reconciliation and a digest
uv run hcs serve                    # http://localhost:8000/
```

Sign in to the UI with a token from `data/users.json`. Each tenant has a team lead, who sees all
agents, and a restricted agent, who sees only their own records. Then try a name
(`Dana Pedersen`), a typo, a place (`contacts around Olive Way`) or a description
(`client buying a 5-bed house, keen on pool, by Copper Way`, a planted case in tenant `brk_001`).

Or call the API directly:

```bash
curl -s -X POST http://localhost:8000/search \
  -H "Authorization: Bearer <token>" -H 'Content-Type: application/json' \
  -d '{"query":"client buying a 5-bed house, keen on pool, by Copper Way"}'
```

### Live OpenAI models (optional)

Everything above runs offline with deterministic fakes. To use OpenAI, copy `.env.example` to
`.env`, set `OPENAI_API_KEY`, and run with `HCS_MODEL_PROVIDER=openai HCS_DB=hcs_openai`
(defaults: `gpt-4.1-mini`, `text-embedding-3-small` at 512 dimensions). Never commit `.env`.

## Tests and checks

```bash
uv run pytest -m "not integration and not eval"     # hermetic suite, no network (the commit gate runs this)
uv run pytest -m integration                        # needs Docker Atlas
uv run ruff check src tests && uv run ruff format src tests
uv run lint-imports                                 # layer rules ARCH-01..08
uv run mypy src
uv run hcs eval --modes lexical,semantic,hybrid --gate
make e2e                                            # full verification sequence, end to end
```

Hermetic tests have sockets disabled and always use the fake models. Tests for design acceptance
criteria are named `test_acNN_*`, so `uv run pytest --collect-only -q -k ac03` lists the tests
for AC-3.

## Results

Golden-set evaluation, hybrid mode, recall@10 / MRR / nDCG@10
([full report](verifications/EVAL-REPORT.md)):

| Query class | Lexical only | Hybrid, fake models | Hybrid, live OpenAI |
|---|---|---|---|
| name | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 |
| typo | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 |
| location only | 0.00 / 0.00 / 0.00 | 1.00 / 0.59 / 0.69 | 1.00 / 0.56 / 0.67 |
| descriptive | 0.03 / 0.03 / 0.03 | 1.00 / 0.94 / 0.95 | 1.00 / 0.84 / 0.88 |

Release gate (hybrid >= lexical everywhere, and better on location and descriptive queries):
**pass** on both providers. 0 access-control violations in 1,152 cross-tenant and
restricted-agent probes. The data is synthetic and the planted cases make recall partly built in;
see the caveats in [`docs/SYSTEM-OVERVIEW.md`](docs/SYSTEM-OVERVIEW.md#92-evaluation).

## Documentation

| Document | Contents |
|---|---|
| [`docs/SYSTEM-OVERVIEW.md`](docs/SYSTEM-OVERVIEW.md) | Purpose, value, architecture, pipelines, security, evaluation |
| [`docs/design/DESIGN.md`](docs/design/DESIGN.md) | The original design study: spec, acceptance criteria AC-1..13, cost model, rollout |
| [`docs/design/BLUEPRINT.md`](docs/design/BLUEPRINT.md) | Implementation plan: layout, layer rules, adjustments, phase DAG |
| [`docs/constitution.md`](docs/constitution.md) | Principles P1-P7 and how each is checked |
| [`docs/adr/`](docs/adr/) | 15 architecture decision records |
| [`BUILD-REPORT.md`](BUILD-REPORT.md) | How the repo was built, and every post-build improvement with its measured effect |
| [`specs/`](specs/), [`plans/`](plans/), [`verifications/`](verifications/) | Spec-driven development artifacts |
| [`CLAUDE.md`](CLAUDE.md) | Development workflow and rules for Claude Code agents |

## How it was built

The repo was built with spec-driven development run by Claude Code agents
([`.claude/`](.claude/)): spec, plan, plan review, parallel implementers on disjoint paths, then a
plan verifier and an architecture reviewer, with a bounded fix loop. Every commit passes a git
pre-commit gate (ruff, import-linter, mypy, hermetic pytest). See
[`BUILD-REPORT.md`](BUILD-REPORT.md).

## License

Copyright 2026 Vadym.

Licensed under the [Apache License, Version 2.0](LICENSE). You may not use this project except in
compliance with the License. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
CONDITIONS OF ANY KIND, either express or implied. See the License for the specific language
governing permissions and limitations under the License.
