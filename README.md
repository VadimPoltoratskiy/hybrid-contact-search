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

The diagrams below go from the whole system down to single requests. The full description is in
[`docs/SYSTEM-OVERVIEW.md`](docs/SYSTEM-OVERVIEW.md).

### System at a glance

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

### Package layers

The package `contact_search` uses a ports-and-adapters layout. An arrow means "may import".
`import-linter` enforces these rules (ARCH-01..08) on every commit.

```mermaid
flowchart TB
  CLI["cli.py<br/>hcs command, lazy dispatch"] --> BOOT["bootstrap/<br/>composition root: the only place<br/>that wires adapters and config"]
  BOOT --> API["api/<br/>FastAPI routes, auth, static UI"]
  BOOT --> APP["ingestion/ and query/<br/>application services"]
  BOOT --> EVAL["eval/<br/>golden-set harness"]
  BOOT --> AD["adapters/<br/>pymongo, OpenAI, fakes, gazetteer"]
  API --> APP
  APP --> PORTS["ports.py<br/>async Protocols: ChatModel, Embedder,<br/>Geocoder, SearchStore, IngestStore, ..."]
  AD -. implements .-> PORTS
  PORTS --> DOM["domain/<br/>pure logic: router, validation, security scope,<br/>fusion, relaxation, geohash, rules, metrics"]
  APP --> DOM
  API --> DOM
  SYN["synth/<br/>isolated data generator"]
```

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

### Data model

A chunk is a passage from one warehouse record. It links to zero or more contacts; a chunk with
no link is shown as a possible new lead.

```mermaid
erDiagram
  contacts }o--o{ contact_chunks : "linked by contact_ids"
  ingest_state ||--o{ contact_chunks : "content hash per doc_id"
  ingest_state ||--o{ dead_letter : "run_id"
  search_log }o--o{ contacts : "results and clicks"
  contacts {
    string contact_id
    string tenant_id
    array agent_ids
    string first_name
    string last_name
    string email
    string phone
    geo address_location
  }
  contact_chunks {
    string chunk_id "doc_id:ordinal"
    string doc_id
    string tenant_id
    array agent_ids
    array links "contact_id, confidence, method"
    string text
    string source
    date event_date
    string geohash5
    string geohash6
    string zip_city_neighbourhood
    string property_type
    array features
    string intent
    vector embedding
    string embedding_model
  }
  ingest_state {
    string kind "doc, watermark or run"
    string content_hash
    datetime watermark
  }
  dead_letter {
    string run_id
    string stage
    string doc_id
    string reason
  }
  search_log {
    string search_id
    string query_class
    array relaxations
    array events
  }
```

`contacts` carries the Atlas Search index (fuzzy names, token email, phone, zip and city, `geo`
location). `contact_chunks` carries the Vector Search index with filter fields, plus four
`(tenant_id, place)` secondary indexes for degraded mode. Index definitions are in
[`indexes/`](indexes/).

### Ingestion pipeline

`hcs ingest` turns warehouse rows into chunks. It is incremental (a watermark per source) and
idempotent (a content hash per document and deterministic chunk ids), so a retry of the same
window reproduces the same chunks.

```mermaid
flowchart TB
  SRC[("Parquet warehouse<br/>notes, calls, emails, sign-ins,<br/>listings, CRM events")] --> A2
  A2["A2 Extract<br/>rows in the watermark window"] --> A3
  A3["A3 Normalise<br/>per-source parser to a canonical document"] --> A4
  A4{"A4 Content hash<br/>changed?"}
  A4 -- no --> SKIP["skip: no model or embedding cost"]
  A4 -- yes --> A5["A5 Chunk<br/>about 400 tokens, chunk_id = doc_id:ordinal"]
  A5 --> A6["A6 Extract metadata<br/>rules first: emails, phones, beds, prices,<br/>dates, features, gazetteer places;<br/>LLM only for leftovers, once per document"]
  A6 --> A7["A7 Geo-normalise<br/>gazetteer: zip, city, neighbourhood,<br/>geohash5 and geohash6"]
  A7 --> A8["A8 Entity resolution<br/>exact keys, then fuzzy name match<br/>in the same geohash6 cell"]
  A8 --> A9["A9 Embed<br/>header + text, batches of 16"]
  A9 --> A10["A10 Upsert by chunk_id<br/>delete shrunk chunks,<br/>then commit hashes and watermark"]
  A10 --> OUT[("contact_chunks")]
  A3 -. parse error .-> DLQ[("dead_letter<br/>stage + reason")]
  A6 -. invalid model output .-> DLQ
  A10 -. write error .-> DLQ
```

Every run prints a reconciliation line (`read = upserted + skipped + dead-lettered`) and a digest
of the chunk set.

### Query path

Every search runs under a `SecurityScope` (tenant plus visible agents) built from the bearer
token. The scope is AND-ed into every database query and never comes from model output. An empty
scope returns nothing without calling a store or a model.

```mermaid
flowchart TD
  REQ["POST /search + bearer token"] --> AUTH["auth: token to AuthContext<br/>to SecurityScope"]
  AUTH --> NORM["normalise, cap at 300 chars"]
  NORM --> ROUTER{"router<br/>pure, no model"}
  ROUTER -- "email, phone or name" --> BASE
  ROUTER -- descriptive --> FLAG{"semantic<br/>flag on?"}
  FLAG -- no --> BASE["lexical baseline<br/>$search: fuzzy name, email, phone"]
  FLAG -- yes --> PARSE["LLM parse to closed schema<br/>cached, time-boxed"]
  PARSE --> VALID["validate: drop unknown fields<br/>and values off the allow-lists"]
  VALID --> GEO["geocode the place on the server<br/>gazetteer fallback if the model missed it"]
  GEO --> LEX["$search on contacts<br/>fuzzy name, geoWithin 2 km, filters"]
  GEO --> VEC["embed semantic_text, then<br/>$vectorSearch on contact_chunks<br/>with pre-filters and tiered relaxation"]
  LEX --> FUSE["group chunks by contact<br/>RRF fusion, 1-3 evidence passages"]
  VEC --> FUSE
  PARSE -. timeout or error .-> DEG["degraded branch<br/>no model or vector calls"]
  VEC -. timeout or error .-> DEG
  BASE --> RESP["response: contacts, evidence,<br/>possible new leads, notices<br/>+ search_log entry"]
  FUSE --> RESP
  DEG --> RESP
```

### Ranking: relaxation tiers and fusion

When a filtered vector query returns fewer than 10 chunks, the filters relax one step at a time.
Steps that do not apply to the query are skipped. A chunk keeps the tier of the strictest call
that found it, so results that match more of the query rank first.

```mermaid
flowchart LR
  T0["tier 0<br/>geohash6 ring + features<br/>+ property + intent + dates"] -- "fewer than 10 hits" --> T1["tier 1<br/>drop the timeframe"]
  T1 -- "fewer than 10 hits" --> T2["tier 2<br/>widen to geohash5"]
  T2 -- "fewer than 10 hits" --> T3["tier 3<br/>drop the features"]
  T0 --> U
  T1 --> U
  T2 --> U
  T3 --> U["union of all calls<br/>order: tier, then score"]
  U --> G["group by contact<br/>a low-confidence link alone is not enough<br/>unlinked chunks become possible new leads"]
  G --> RRF["Reciprocal Rank Fusion<br/>score = sum of 1 / (60 + rank)"]
  L["lexical list from $search"] --> RRF
  RRF --> OUT["ranked contacts<br/>with evidence"]
```

A place-only lexical list scores every match the same, so fusion treats it as a set, not a
ranking ([ADR-003](docs/adr/ADR-003-application-side-rrf.md)). Each relaxation step is reported
to the UI.

### Degraded mode

If the parse or the embedding fails or times out, the response is marked `degraded` and uses no
model output at all. It still makes use of a place named in the query.

```mermaid
flowchart TD
  D["parse or embedding failed"] --> SCAN{"gazetteer scan of the<br/>query finds a place?"}
  SCAN -- no --> B["lexical baseline only"]
  SCAN -- yes --> RULES{"vocabulary rules find<br/>features, type or intent?"}
  RULES -- no --> PLACE["scoped place query on contacts<br/>fused with the baseline<br/>ADR-014"]
  RULES -- yes --> CHUNKS["indexed query on contact_chunks at the place<br/>ranked by rule matches, then recency<br/>returns evidence and leads, ADR-015"]
```

### Explaining a match

The "why this contact?" line is generated only on request. The server never trusts passage text
sent by the client.

```mermaid
sequenceDiagram
  autonumber
  participant UI as Browser UI
  participant API as FastAPI
  participant Log as search_log
  participant Store as SearchStore
  participant LLM as ChatModel
  UI->>API: POST /search/{id}/explain {contact_id, chunk_ids}
  API->>Log: load the caller's own search
  API->>API: keep chunk_ids that were evidence for this contact
  API->>Store: fetch_chunks(scope, chunk_ids)
  Store-->>API: only chunks the caller may see
  API->>API: keep chunks still linked to the contact
  API->>LLM: explain(query, passages as quoted data)
  LLM-->>API: raw output
  API->>API: validate_explanation: citations must be known chunk ids
  API-->>UI: {text, citations}, rendered with textContent
```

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
∏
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
