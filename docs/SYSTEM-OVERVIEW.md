# System overview: Hybrid Lexical + Semantic Contact Search

This document explains what the system is for, why it is built the way it is, and how its parts
fit together. It sits between the short [README](../README.md) and the detailed sources:

- [`docs/design/DESIGN.md`](design/DESIGN.md): the design study and source of truth (read-only).
- [`docs/design/BLUEPRINT.md`](design/BLUEPRINT.md): the binding implementation plan for this repo.
- [`docs/constitution.md`](constitution.md): principles P1-P7 and the checks that enforce them.
- [`docs/adr/`](adr/): 15 architecture decision records.
- [`verifications/EVAL-REPORT.md`](../verifications/EVAL-REPORT.md) and
  [`verifications/E2E-REPORT.md`](../verifications/E2E-REPORT.md): measured results.

---

## 1. Purpose

Real-estate agents lose leads because they cannot find a contact they already have. A CRM's name
search handles typos, but agents often remember something else:

- where the property was ("near Lakeview Drive");
- what was discussed ("the couple selling the 3-bed with a pool, sometime last spring");
- nothing about the name at all, because the contact came from an open-house sign-in sheet, a
  call or a note on a listing.

The information needed to answer those queries usually exists, spread over millions of warehouse
records in different shapes: showing notes, call summaries, email logs, open-house sign-ins,
listing descriptions and CRM activity events. When search fails, the agent creates a **duplicate
contact** or the lead is **lost**.

This project adds a **semantic retrieval path** next to the existing lexical one, so a single
search box answers name, typo, location and descriptive queries. Warehouse records become
**chunks**: text passages enriched with extracted metadata (place, property type, features,
intent, date) and linked to contacts. Every semantic match carries the **evidence** that produced
it.

It is a working pet-project implementation of a design study for *Homestead CRM*, an invented
real-estate CRM. The design targets a 2023 production stack (BigQuery, Azure Data Factory, Azure
OpenAI, Azure Maps, MongoDB Atlas). This repo keeps every interface but swaps the cloud services
for local, deterministic stand-ins, so the whole system runs on a laptop and every test is offline.

## 2. Value

| Outcome | How the system delivers it | How it would be measured |
|---|---|---|
| Fewer lost leads | Location and descriptive queries find contacts the name search cannot | Search success rate, zero-result rate |
| Fewer duplicate contacts | Existing contacts surface before an agent creates a new one | New contacts created within 10 minutes of a failed search |
| Revenue from dormant records | Chunks linked to no contact are shown as "possible new leads" | Leads created from search |
| Faster follow-up | One search box instead of browsing listings and notes | Median time to find |
| Trust in results | Each semantic match shows the passage, source and date behind it | Explanation clicks, feedback |

The design is also built to be **cheap to run**:

- **One store.** Vectors live in the same MongoDB Atlas cluster that already serves Atlas Search:
  no second search engine, no sync pipeline, one access-control model.
- **A router.** Name, email and phone queries, usually the majority, never touch a model or the
  vector index.
- **Rules before models, documents before chunks.** Deterministic parsers extract what they can;
  the LLM sees only the leftovers, once per document. The design estimates this at 3-4x cheaper
  extraction.
- **Deltas only.** A watermark plus a content hash per document means a re-run pays only for
  changed records.
- **Generation on demand.** The "why did this match" explanation is generated only when the
  agent asks for it.

## 3. Principles

Every decision is checked against the constitution ([`docs/constitution.md`](constitution.md)):

| # | Principle | What it means here |
|---|---|---|
| P1 | The lexical path is never degraded | Name, email and phone queries behave exactly as before. The semantic path is additive and behind a flag. |
| P2 | Access control is enforced on the server | Tenant and agent visibility come from the auth context and are applied to every retriever. Nothing an LLM produces can widen what a user sees. |
| P3 | LLM output is untrusted input | Parsed filters are validated against a closed schema; unknown fields and out-of-list values are dropped and logged. |
| P4 | Ingestion is incremental and idempotent | Any run can be retried with the same result, with no duplicate chunks and no repaid work. |
| P5 | Pay for the cheapest step that works | Rules before models, small models before large ones, generation only on demand. |
| P6 | Evidence over assertion | Every semantic match shows its passage, source and date. |
| P7 | No invented metrics | Quality claims come from a frozen golden set, with the provider and model named in the report. |

## 4. Architecture

### 4.1 From the design to this repo

| Design (production, 2023) | This repo | ADR |
|---|---|---|
| Google BigQuery warehouse | Seeded synthetic Parquet files (`hcs synth`) | [010](adr/ADR-010-parquet-cli-runner.md) |
| Azure Data Factory + Container Apps Job | `hcs ingest` CLI runner | [010](adr/ADR-010-parquet-cli-runner.md) |
| Azure Maps geocoding | Offline gazetteer generated with the data | [009](adr/ADR-009-offline-gazetteer.md) |
| MongoDB Atlas cluster | `mongodb/mongodb-atlas-local` in Docker (mongod + mongot) | [008](adr/ADR-008-local-atlas.md) |
| Azure OpenAI `gpt-35-turbo`, `ada-002` | OpenAI `gpt-4.1-mini`, `text-embedding-3-small` at 512 dims, through LangChain; deterministic fakes by default | [007](adr/ADR-007-model-substitution.md) |
| Router in the NestJS contacts service | Router inside the FastAPI search service, plus a semantic feature flag | [011](adr/ADR-011-router-in-fastapi.md) |
| LangChain retrievers | Direct pymongo `$search` / `$vectorSearch` pipelines, so the security filter stays explicit | [012](adr/ADR-012-pymongo-direct.md) |

Decisions kept from the design: Atlas Vector Search in the same cluster
([001](adr/ADR-001-atlas-vector-search.md)), geohash strings as vector pre-filters
([002](adr/ADR-002-geohash-string-filters.md)), application-side Reciprocal Rank Fusion
([003](adr/ADR-003-application-side-rrf.md)), and rule-first, document-level extraction
([004](adr/ADR-004-rule-first-extraction.md)).

### 4.2 Context

```mermaid
flowchart LR
  subgraph LOCAL["Local data (replaces BigQuery)"]
    SYN[hcs synth<br/>seeded generator]
    PQ[(Parquet warehouse<br/>6 sources, 2 tenants)]
    GZ[(gazetteer.json<br/>users.json<br/>contacts.jsonl)]
  end
  subgraph APP["contact_search (Python 3.13)"]
    ING[hcs ingest<br/>A2-A10 pipeline]
    API[hcs serve<br/>FastAPI search API + UI]
    EV[hcs eval<br/>golden-set harness]
  end
  subgraph MODELS["Models (port-based)"]
    FAKE[Fakes: HashingEmbedder,<br/>HeuristicChatModel]
    OAI[OpenAI via LangChain]
  end
  subgraph ATLAS["atlas-local (Docker)"]
    C[(contacts<br/>Atlas Search index)]
    K[(contact_chunks<br/>Vector Search index)]
    S[(ingest_state, DLQ,<br/>search_log)]
  end
  SYN --> PQ
  SYN --> GZ
  PQ --> ING
  GZ --> ING
  ING --> K
  ING <--> S
  ING -.-> MODELS
  API -.-> MODELS
  API --> C
  API --> K
  API --> S
  EV --> API
  UI[Browser UI] -- "bearer token + query" --> API
```

### 4.3 Package layers

The package `contact_search` follows a ports-and-adapters layout. `import-linter` enforces the
import rules on every commit.

```mermaid
flowchart TB
  CLI[cli.py<br/>lazy dispatch] --> BOOT
  BOOT[bootstrap/<br/>composition root] --> API_L[api/<br/>FastAPI, auth, static UI]
  BOOT --> ING_L[ingestion/<br/>A2-A10]
  BOOT --> Q_L[query/<br/>B1-B7]
  BOOT --> EVAL_L[eval/<br/>harness]
  BOOT --> AD[adapters/<br/>mongo, openai, fakes, gazetteer]
  BOOT --> CFG[config.py]
  API_L --> Q_L
  ING_L --> PORTS[ports.py<br/>Protocols]
  Q_L --> PORTS
  AD --> PORTS
  PORTS --> DOM[domain/<br/>pure logic]
  ING_L --> DOM
  Q_L --> DOM
  API_L --> DOM
  SYNTH[synth/<br/>isolated]
```

| Layer | Contents | Rule |
|---|---|---|
| `domain/` | Models, contracts, controlled vocabulary, geohash, normalisation, hashing, extraction rules, entity resolution, filter validation, router, security scope, fusion, relaxation, metrics | ARCH-01: pure, stdlib + pydantic + rapidfuzz only |
| `ports.py` | `ChatModel`, `Embedder`, `Geocoder`, `IngestStore`, `ContactDirectory`, `SearchStore`, `SearchLog` (async Protocols) | ARCH-02: imports `domain` only |
| `ingestion/`, `query/` | Application services | ARCH-03: `domain` and `ports` only |
| `adapters/` | pymongo stores and pipelines, OpenAI models, fake models, gazetteer | ARCH-04: never imports application code |
| `api/` | Routes, auth, schemas, static UI | ARCH-05: `query`, `domain`, `ports` only |
| `bootstrap/` | Wires adapters into services; one entry point per CLI command | ARCH-06: the only importer of `adapters` and `config` |
| `synth/` | Synthetic data generator | ARCH-07: isolated |
| `eval/` | Evaluation harness | ARCH-08: reaches adapters only through `bootstrap` |

Extra invariants, checked by tests or grep:

- **SEC-P2:** `SecurityScope` is built only from `AuthContext` and is a required argument of every
  `SearchStore` method.
- **SEC-P3:** model output enters the system only through `validate_*` functions.
- **SEC-UI:** the UI writes text with `textContent` only.
- **P1-LEX:** the name, email, phone and flag-off paths never call `ChatModel` or `Embedder`.
- **TEST-01:** unit tests are hermetic: no sockets, no `openai` import.

### 4.4 Collections and indexes

| Collection | Holds | Indexes |
|---|---|---|
| `contacts` | Seeded CRM contacts | Atlas Search `contacts_search` ([`indexes/contacts_search.json`](../indexes/contacts_search.json)): fuzzy name text, token email / phone / zip / city / tenant / agents, `geo` on `address.location` |
| `contact_chunks` | One document per chunk: text, links to contacts, tenant and agent ids, source, event date, zip / city / neighbourhood, geohash5 / geohash6, property type, beds, features, intent, embedding, embedding model | Vector Search `contact_chunks_vec` ([`indexes/contact_chunks_vec.json`](../indexes/contact_chunks_vec.json)) with filter fields; four secondary indexes `(tenant_id, geohash6 / geohash5 / zip / city)` for degraded mode |
| `ingest_state` | Per-document content hash, per-source watermark, run records | - |
| dead-letter | `{run_id, stage, doc_id, reason, at}` | - |
| `search_log` | Search id, query class, relaxations, results, click and open events | - |

Each model provider gets its own database (`hcs_fake`, `hcs_openai`). Ingestion refuses to run if
the vector index dimensions do not match the configured embedder.

---

## 5. Ingestion pipeline (A2-A10)

`hcs ingest --all` reads the Parquet warehouse and writes chunks. It is incremental (watermark per
source) and idempotent (content hash per document, deterministic chunk ids).

```mermaid
flowchart TB
  A2[A2 Incremental extract<br/>updated_at in watermark window] --> A3
  A3[A3 Normalise<br/>per-source parser to canonical document] --> A4
  A4{A4 Content hash<br/>changed?}
  A4 -- no --> SKIP[skip: no model cost]
  A4 -- yes --> A5[A5 Chunk<br/>1600 chars, 200 overlap]
  A5 --> A6[A6 Extract metadata<br/>rules first; model once per document<br/>for leftovers only]
  A6 --> A7[A7 Geo-normalise<br/>gazetteer: zip, city,<br/>neighbourhood, geohash5/6]
  A7 --> A8[A8 Entity resolution<br/>link chunks to contacts]
  A8 --> A9[A9 Embed<br/>header + chunk text, batches of 16]
  A9 --> A10[A10 Upsert by chunk_id<br/>shrink-delete, commit hashes + watermark]
  A3 -. parse error .-> DLQ[(dead-letter)]
  A6 -. invalid output .-> DLQ
  A10 -. write error .-> DLQ
```

| Step | What happens |
|---|---|
| A2 Extract | Rows with `updated_at` inside `(watermark, run upper bound]`. The upper bound is fixed at run start, so `--retry-window <run_id>` replays exactly the same window (AC-10). |
| A3 Normalise | One parser per source maps a row to a canonical document (`doc_id`, tenant, source, text, attrs, contact keys, event date). JSON events are flattened by an allow-list of paths. Only contracted columns are read. |
| A4 Hash | `sha256(normalised text + canonical attrs)`. An unchanged document stops here: no extraction, no embedding (AC-11). |
| A5 Chunk | LangChain character splitter. `chunk_id = doc_id:ordinal`, which makes upserts idempotent. Most records are one chunk. |
| A6 Extract | Rules first: emails, phones, zips, prices, beds, dates, feature vocabulary, and gazetteer place names. The model is called once per document, and only when free text remains that the rules could not resolve, through function calling with a closed schema. Output is validated; invalid output goes to the DLQ. Warehouse text is passed as quoted data, so instructions planted in notes do not change behaviour. |
| A7 Geo | Places resolve through the gazetteer to lat/lng, zip, city, neighbourhood and geohash prefixes at precision 5 (~4.9 km) and 6 (~1.2 km). `$vectorSearch` pre-filters do not support geo operators, so location becomes string fields. |
| A8 Link | Deterministic keys first (contact id, normalised email, E.164 phone), then a fuzzy name match (Jaro-Winkler >= 0.9) among contacts in the same tenant and geohash6 cell. Links carry a confidence and a method. Chunks with no link are kept: they become possible new leads. |
| A9 Embed | The chunk text is embedded with a short header (`[showing note | 2026-04 | Lakeview, ...]`). The embedding model id is stored on every chunk. |
| A10 Upsert | Bulk replace by `chunk_id`; chunks beyond a shrunk document's new count are deleted. Hashes and the watermark are committed only after a successful write. The run prints a reconciliation line, `read = upserted + skipped + dead-lettered`, and a digest of the chunk set. |

Every chunk carries at least one agent id; a row without one is dead-lettered. A chunk is visible
only to the owner of its source row.

## 6. Query path (B1-B7)

`POST /search` with a bearer token and a query string.

```mermaid
sequenceDiagram
  autonumber
  participant U as UI
  participant A as FastAPI (auth + routes)
  participant Q as SearchService
  participant M as ChatModel / Embedder
  participant G as Gazetteer
  participant DB as Atlas (contacts + contact_chunks)
  U->>A: POST /search {query} + Bearer token
  A->>Q: AuthContext + query
  Q->>Q: B1 router: email / phone / name / descriptive
  alt name, email or phone (or semantic flag off)
    Q->>DB: $search lexical baseline (security filter)
  else descriptive
    Q->>M: B2 parse to filter schema (cached, time-boxed)
    Q->>Q: validate, drop unknown fields
    Q->>G: geocode place (gazetteer fallback if the parse missed it)
    par lexical
      Q->>DB: $search on contacts (compound + filters)
    and semantic
      Q->>M: embed semantic_text
      Q->>DB: $vectorSearch on contact_chunks (pre-filter), relax in tiers
    end
    Q->>Q: group chunks by contact, RRF fusion, attach evidence
  end
  Q->>DB: write search_log
  Q-->>U: ranked contacts + evidence + possible new leads + notices
  U->>A: POST /search/{id}/explain (on demand)
  A->>Q: re-fetch chunks under scope, explain from them only
```

**B1 Router.** Pure function over the normalised text. Email and phone patterns, then short
name-like queries (1-3 alphabetic tokens with no feature, property, intent, date or gazetteer
words), go to the lexical baseline only: no model call, no vector call (AC-1). Everything else is
`descriptive`. With `HCS_SEMANTIC_ENABLED=false` every query takes the baseline, so the system
behaves exactly as lexical-only (AC-13).

**B2 Query understanding.** The chat model parses the query into the closed filter schema:
`name_fragment`, `location_text`, `property {type, beds, features}`, `intent`,
`timeframe {from, to}`, `semantic_text`. Relative dates ("last spring") resolve against `today`
(`HCS_TODAY` pins it). The parse is cached by normalised text and bounded by
`HCS_PARSE_TIMEOUT_MS`. Validation drops each invalid field separately and logs it (AC-4). The
location is geocoded **on the server**: a fine place becomes a geohash6 cell plus its 8
neighbours, a coarse one a zip or city (AC-5). If the model returned no location, a gazetteer scan
of the query text fills it in (ADR-009 amendment).

**B3 Security filter.** `SecurityScope` (tenant plus visible agent ids) comes from the token and
is AND-ed onto every retriever: Atlas Search `equals`/`in` clauses inside `compound.filter`, and
the `$vectorSearch` pre-filter. It is never derived from parsed output (AC-3). Semantic contact ids
are re-hydrated through `contacts` under the same scope.

**B4 Retrievers.** Run in parallel:

- *Lexical* on `contacts`: compound `$search` with fuzzy name text (`maxEdits: 2`), a `geoWithin`
  2 km circle for a fine place, token filters, and the security filter. Skipped when it has no
  `should` clause.
- *Semantic* on `contact_chunks`: `$vectorSearch` with a pre-filter on scope, geohash cells or
  zip/city, features, property type, intent and date range.

When the filtered vector query returns too few chunks, filters relax in steps: drop the
timeframe, widen geohash6 to geohash5, then drop the features. Each step is reported to the UI.
Hits are **tiered** (ADR-013): a chunk keeps the tier of the strictest call that found it, so a
result that satisfies more of the query outranks one that satisfies fewer.

**B5 Fusion.** Chunks are grouped into contacts in Python. A low-confidence link is never the only
reason a contact appears; unlinked chunks become possible new leads. Contacts are ranked by
Reciprocal Rank Fusion, `score(c) = sum over lists of 1 / (k + rank)`, with `k = 60` (AC-6). A
place-only lexical list scores every match the same, so fusion treats it as a set rather than a
ranking (ADR-003 amendment).

**B6 Evidence and explanation.** Each semantic contact carries 1-3 evidence passages with source
and event date (AC-7). `POST /search/{id}/explain` generates a one-line explanation only when asked
(AC-8). It re-fetches the cited chunks under the caller's scope, checks they are linked to the
contact, and never trusts passage text sent by the client.

**B7 Feedback.** `search_log` stores the search id, query class, relaxations and results;
`POST /search/{id}/events` records clicks and opens. Query text is stored only for descriptive
searches.

### 6.1 Degraded mode

If the parse or embedding call fails or times out, the response is marked `degraded: true` and
falls back to the lexical baseline (AC-9). The degraded branch makes no model, embedding or vector
call, but it does not give up on the place:

- **Place only** ("contacts around Olive Way"): a gazetteer scan finds the place; a scoped place
  query is fused with the baseline (ADR-014).
- **Place plus content** ("3-bed with a pool on Rowan Road"): vocabulary rules derive features,
  property type and intent; a plain indexed query on `contact_chunks` at the place ranks chunks by
  rule matches and recency, and returns evidence and leads as on the normal path (ADR-015).

The API also warms up the model clients at startup, so a cold first call does not degrade the
first user search (ADR-014).

### 6.2 API surface

| Endpoint | Purpose |
|---|---|
| `POST /search` `{query}` | `{search_id, query_class, degraded, relaxations[], results[{contact_id, name, score, lexical_rank?, semantic_rank?, evidence[]}], possible_new_leads[]}` |
| `POST /search/{id}/explain` `{contact_id, chunk_ids[]}` | `{text, citations[]}` |
| `POST /search/{id}/events` `{type, contact_id}` | Records a click or open |
| `GET /` | Static UI: search box, result cards, evidence chips, "why" button, relaxation and degraded notices, possible new leads |
| `GET /healthz` | Liveness |

Auth is a bearer token resolved against `data/users.json`, generated by synth: per tenant, one
team lead who sees all agents and one restricted agent who sees only their own records. Queries
are capped at `HCS_QUERY_MAX_LEN` (300). Errors never leak internals.

## 7. Security model

| Threat | Control |
|---|---|
| Cross-tenant or cross-agent leak | Server-built `SecurityScope` is a required argument on every store method and filters every retriever, hydration, evidence fetch and explanation (P2, SEC-P2). The eval harness probes it on every run. |
| Prompt injection in queries or warehouse notes | Text goes to the model as quoted data in a fixed prompt; output is function-call JSON validated against a closed schema; unknown fields such as an injected `tenant_id` are dropped (P3, SEC-P3). Synth plants injection notes and adversarial queries. |
| MongoDB operator injection | Filters are built from validated values and gazetteer canonical values, never from raw strings. |
| XSS through warehouse text | The UI writes every string with `textContent` (SEC-UI). |
| Secrets | `OPENAI_API_KEY` only in `.env` (never committed, never read by tests); the warm-up logs no prompts or keys. |
| Model misbehaviour | Timeouts fall back to lexical results; the lexical path never depends on a model (P1-LEX). |

## 8. Models and fakes

All models sit behind the `ChatModel` and `Embedder` ports. The provider is chosen by
`HCS_MODEL_PROVIDER`:

- **`fake` (default).** `HashingEmbedder` uses signed feature hashing over word unigrams and
  character 3-grams with `blake2b`, L2-normalised, 512 dims. `HeuristicChatModel` parses queries
  with the vocabulary, the gazetteer and a fixed relative-date table. Both are deterministic, need
  no network, and are scriptable for adversarial tests. Neither has a synonym map tuned to the
  golden set.
- **`openai`.** `ChatOpenAI` with `with_structured_output(..., method="function_calling")`
  returning a raw dict (validation is the domain's job), and `OpenAIEmbeddings` with
  `dimensions=512`, batched with backoff on 429. Live runs are optional and never gate a check.

## 9. Synthetic data and evaluation

### 9.1 Data

`hcs synth --seed 42` generates, byte-identically for the same seed:

- 2 tenants, 8 agents, 300 contacts and 4 users;
- 6 warehouse sources, 2,460 rows in total: `showing_notes`, `call_summaries`, `email_log`,
  `open_house_signins`, `listing_descriptions` and `crm_activity`;
- a gazetteer of streets, neighbourhoods, cities and zips;
- 78 planted cases with known answers: misspelt names, no-name records, location-only and
  descriptive queries (including a harder `shared_place` variant with distractors on the same
  street), duplicates, and possible new leads;
- 12 corrupt rows (2 per source) that must be dead-lettered and 12 prompt-injection notes.

A full ingest gives 2,448 upserted documents, 12 dead letters and 2,456 chunks. A second run
upserts nothing; a retried window reproduces the same digest.

### 9.2 Evaluation

`hcs eval --modes lexical,semantic,hybrid --gate` runs the golden set (planted cases plus
hand-labelled queries in [`eval/golden_hand.jsonl`](../eval/golden_hand.jsonl)) through each mode
and reports recall@10, MRR and nDCG@10 per query class. The **release gate**: hybrid >= lexical on
every class and metric, and hybrid > lexical on `location_only` and `descriptive`. It also runs
safety sweeps: access-control probes, explain-scope checks and adversarial queries.

Latest results (recall@10 / MRR / nDCG@10, hybrid mode; from
[`EVAL-REPORT.md`](../verifications/EVAL-REPORT.md), section "Degraded chunk lookup"):

| Class | n | Lexical | Hybrid, fake models | Hybrid, live OpenAI |
|---|---|---|---|---|
| name | 18 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 |
| typo | 16 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 |
| location_only | 16 | 0.00 / 0.00 / 0.00 | 1.00 / 0.59 / 0.69 | 1.00 / 0.56 / 0.67 |
| descriptive | 34 | 0.03 / 0.03 / 0.03 | 1.00 / 0.94 / 0.95 | 1.00 / 0.84 / 0.88 |

Gate: PASS on both providers. Safety: 0 violations in 1,152 access-control probes, 252 explain
checks and 72 adversarial checks. Possible new leads found: 6/6 in hybrid, 0/6 lexical.

How to read these numbers:

- Lexical scores near zero on location and descriptive queries by construction: the baseline
  searches only name, email and phone. That gap is what the semantic path exists to close.
- Recall@10 of 1.0 on descriptive queries is partly built in: most planted cases sit on a street
  no other record names. MRR and the harder `shared_place` slice (hybrid MRR 0.86 fake, about 0.63
  to 0.71 live) are the informative figures.
- Fake-model numbers measure the deterministic fakes, not OpenAI quality. Live OpenAI numbers
  come from single runs, and a few rows degrade per run on parse timeouts.

## 10. Operating it

| Command | Does |
|---|---|
| `docker compose up -d --wait` | Starts atlas-local (pinned image digest, loopback only) |
| `uv run hcs synth --seed 42` | Generates `data/` |
| `uv run hcs indexes apply --wait` | Creates or updates search, vector and secondary indexes and waits until they are queryable |
| `uv run hcs seed contacts` | Loads contacts |
| `uv run hcs ingest --all [--retry-window RUN_ID]` | Runs the pipeline; prints per-source counts, reconciliation and digest |
| `uv run hcs serve` | API and UI on `http://localhost:8000/` |
| `uv run hcs eval --modes lexical,semantic,hybrid --gate` | Golden-set evaluation; non-zero exit on a failed gate |
| `make e2e` | The full verification sequence end to end |

Configuration uses environment variables with the `HCS_` prefix (see
[`.env.example`](../.env.example)): `MODEL_PROVIDER`, `CHAT_MODEL`, `EMBED_MODEL`, `EMBED_DIMS`,
`MONGODB_URI`, `DB`, `SEMANTIC_ENABLED`, `PARSE_TIMEOUT_MS` (200 fake / 1500 OpenAI),
`SEARCH_TIMEOUT_MS`, `TODAY`, `DATA_DIR`, `RRF_K`, `LINK_CONFIDENCE_MIN`, `QUERY_MAX_LEN`.

Atlas-local notes: a vector index cannot be updated in place, so a definition change drops and
recreates it; mongot is eventually consistent after writes, so tests and `hcs indexes wait` poll
until documents are searchable; after a database drop mongot can briefly list a "ghost" index, so
`indexes apply` confirms an index is really served with an explain probe (ADR-008).

## 11. How it was built

The repo was built with a spec-driven flow run by Claude Code agents defined in
[`.claude/`](../.claude/): spec, plan, plan review, parallel implementers on disjoint owned paths,
then a plan verifier and an architecture reviewer, with a bounded fix loop. The artifacts are
kept: [`specs/`](../specs/), [`plans/`](../plans/), [`verifications/`](../verifications/). Every
commit passes a git pre-commit gate (`ruff`, `lint-imports`, `mypy`, hermetic `pytest`).
[`BUILD-REPORT.md`](../BUILD-REPORT.md) tells the story, including each post-build improvement
and its measured effect; [`docs/INSIGHTS.md`](INSIGHTS.md) records lessons learned.

## 12. Known limits

- The fake query parser reads the gazetteer, so offline query-side numbers are more optimistic
  than live OpenAI.
- The first live parse can take about 1.4-1.5 s against the 1.5 s default budget; raising
  `HCS_PARSE_TIMEOUT_MS` is an open product decision.
- Several fixes were chosen while looking at the same golden queries. A development / held-out
  tenant split, criteria fixed before measuring, and live runs as out-of-sample checks mitigate
  this; they do not remove it.
- Latency figures come from a laptop against local Docker Atlas and do not predict a production
  cluster.
- Non-goals by design: a chat assistant, replacing Atlas Search, sub-minute freshness, and
  automatic merging of duplicate contacts.
