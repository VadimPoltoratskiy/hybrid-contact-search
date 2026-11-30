# SPEC-03: Store and indexes
Status: approved
Area: store
Phases: P03
Owns: S03-AC-1..S03-AC-33   Depends on: SPEC-01 (synthetic CRM contacts, gazetteer coordinates), SPEC-02 (chunk document content, `embedding_model` value, AC-10, AC-11, AC-12, caller of the dimension and embedding-model guards, S02-AC-29 refusal code), SPEC-04 (consumer of both indexes and of the `contact_chunks` place secondary indexes, S04-AC-71; AC-3, AC-5, AC-13; `search_log` record shape), P00 foundation (Atlas capability test, shared search-visibility wait, email/phone normalisation, geohash), ADR-001, ADR-002, ADR-007, ADR-008, ADR-012, ADR-015

## Context

DESIGN 3.3 defines the store: `contact_chunks` with the `contact_chunks_vec` Vector Search
index, the existing `contacts` collection with its `contacts_search` Atlas Search index
(extended with a `geo` mapping on `address.location` and `token` mappings on `zip` and `city`),
and `ingest_state` with watermarks, hashes and a dead-letter store. DESIGN 7 step 1 "Expand"
creates these "while nothing reads them yet; lexical search is unchanged", and DESIGN 5 phase 2
asks for index definitions applied by script plus smoke queries that return hits.

BLUEPRINT phase P03 makes this concrete for the pet project: idempotent index apply, then a
wait until queryable; seeding `contacts` from the synthetic CRM; smoke hits for both search
types; and the dimension guard (D14), extended by the embedding-model guard (S03-AC-25,
Decisions S03-Q3) so vectors from different providers never mix in one index (ADR-007). The store runs on `mongodb/mongodb-atlas-local` (ADR-008),
one database per provider (`hcs_fake`, `hcs_openai`, ADR-007), queried with pymongo directly
(ADR-012). mongot is eventually consistent after writes (BLUEPRINT A.6.5), so this area also
owns the `hcs indexes wait` step that makes writes visible to search before tests and eval run.
D12 adds the `search_log` collection, which this spec creates; its record shape belongs to
SPEC-04. ADR-015 adds four `contact_chunks` secondary indexes on the tenant and a place field,
which serve SPEC-04's model-free degraded chunk lookup (S04-AC-71) from mongod, without mongot
(S03-AC-26, S03-AC-27).

This spec also owns the Mongo-side behaviour of the two ingestion-facing stores in the P03
owned paths (BLUEPRINT DAG): the ingest store (hashes, chunk upsert, shrink-delete, DLQ,
watermark) and the contact directory (deterministic-key and geohash6 candidate lookups for A8).
SPEC-02 owns what the pipeline does with them (AC-10, AC-11, AC-12); this spec owns what the
store guarantees.

Binding principles for this area:
- **P1** (lexical never degraded): the name, email and phone mappings of `contacts_search` are
  the lexical baseline (A.7, D9). Creating or filling the semantic collections never changes
  them or their results (S03-AC-24, supporting AC-13 owned by SPEC-04).
- **P2** (scope from the server): `tenant_id` and `agent_ids` are `token` mappings in
  `contacts_search` and `filter` fields in `contact_chunks_vec`, so the security scope can be
  applied inside both indexes before the limit (A.6.4). Every seeded contact carries a tenant
  and at least one agent. Contact-directory lookups never cross tenants (S03-AC-21).
- **P3** (LLM output untrusted): no model is called in this area. Values derived from
  untrusted text are stored only as values at fixed field paths, never as keys or operators.
- **P4** (idempotent): index apply, contact seeding and chunk upserts can be re-run with the
  same result (S03-AC-4, S03-AC-14, S03-AC-17).
- **P5** (cheapest step): an unchanged index is never rebuilt (S03-AC-4), and an existing
  secondary index is never rebuilt (S03-AC-26).
- **P6** (evidence): stored chunks keep `text`, `source` and `event_date`, which SPEC-04 returns
  as evidence.
- **P7** (no invented metrics): this area computes no metrics and never writes to
  `HCS_DATA_DIR`, the golden set or the planted cases.

## Goals / Non-goals

**Goals**
- G1. Two committed index definitions, `contacts_search` and `contact_chunks_vec`, whose field
  lists match DESIGN 3.3 and BLUEPRINT A.6, with the vector dimensions taken from
  `HCS_EMBED_DIMS` at apply time.
- G2. `hcs indexes apply [--wait]`: creates the managed collections, their secondary indexes
  and both search indexes idempotently, and optionally waits until both are queryable.
- G3. `hcs indexes wait`: waits until both indexes are queryable and every stored contact and
  chunk is visible to search, per tenant.
- G4. `hcs seed contacts`: loads the synthetic CRM contacts into `contacts`, normalised so the
  lexical baseline matches exactly and the contact directory can resolve entities.
- G5. The dimension guard (D14) and the embedding-model guard (S03-AC-25) that ingestion runs
  before it writes anything.
- G6. Store guarantees for chunk upsert, shrink-delete, hashes, watermarks, runs, DLQ and
  contact-directory lookups.
- G7. Smoke queries on the real definitions that return hits for both search types, and that
  prove the expand step leaves lexical results unchanged.

**Non-goals**
- Building `$search` or `$vectorSearch` query pipelines for the API, relaxation, fusion,
  hydration and explain: SPEC-04 (P04b).
- What a chunk contains, how it is chunked, extracted, linked or embedded, and when hashes and
  watermarks are committed: SPEC-02.
- Generating the synthetic CRM, gazetteer or tokens: SPEC-01.
- The `search_log` record shape and the events route: SPEC-04 (D12).
- Dual-field re-embedding migration for a model change (DESIGN 7.5): a separately approved
  step, not part of this spec.
- Atlas quantisation and reduced-memory index options (DESIGN 3.6 lever 4): out of scope.
- Dedicated Search Nodes, cloud clusters and production sizing (DESIGN 3.6): out of scope; the
  ADR-008 fallback to a cloud URI needs no change here.
- Automatic merging of duplicate contacts (DESIGN 2.2 non-goal): planted duplicates are seeded
  as separate contacts.
- A `--timeout` flag on `hcs indexes apply --wait` or `hcs indexes wait`, and any
  `hcs indexes status` or `hcs indexes smoke` subcommand: the wait limits stay fixed and the
  smoke queries stay integration tests (Decisions S03-Q8).
- An `autocomplete` mapping on `first_name` or `last_name`: the lexical baseline (A.7) uses
  fuzzy `text` only and its name mappings stay untouched under P1 (Decisions S03-Q9).
- Writing invalid synthetic contact rows to `dead_letter`: that collection stays reserved for
  ingestion stages (DESIGN 3.3; Decisions S03-Q6).

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| Operator running `hcs indexes apply`, `hcs indexes wait`, `hcs seed contacts` | local shell | trusted | Only the documented subcommands and flags; no free-form input reaches Mongo. |
| `HCS_MONGODB_URI`, `HCS_DB`, `HCS_EMBED_DIMS`, `HCS_EMBED_MODEL`, `HCS_MODEL_PROVIDER`, `HCS_DATA_DIR` | config (A.3) | trusted | Read in the composition root; the URI is never printed (it may carry credentials under the ADR-008 cloud fallback). |
| Index definitions `contacts_search`, `contact_chunks_vec` | committed repository data (BLUEPRINT layout) | trusted | Applied as given, except `numDimensions`, which is set from `HCS_EMBED_DIMS`. |
| Index metadata returned by the search-index listing (status, queryable, latest definition, message) | atlas-local / mongot | trusted | Used for idempotency, readiness and the dimension guard; a server message is printed only on failure. |
| Liveness-probe explain output (presence of the mongot `lucene` index metadata) | atlas-local / mongot | trusted | Read only for presence of the metadata section; an error or a missing section counts as "not confirmed"; never printed except the index name and status in a failure message (S03-AC-31). |
| Synthetic CRM contact rows (names, email, phone, coordinates, tenant, agents) | `hcs synth` output, SPEC-01 | untrusted | Typed and range-checked per field; email and phone normalised with the shared P00 normalisation; stored only as values at fixed paths; invalid rows rejected (S03-AC-16). |
| Chunk documents written through the ingest store | SPEC-02 pipeline, derived from warehouse text and validated LLM output | untrusted | Written as whole replacement documents keyed only by `chunk_id`; no field value is used as a key, path or operator; shape checks in Edge cases. |
| `doc_id`, `source`, `run_id`, `stage`, `reason`, hashes, watermark values | SPEC-02 pipeline | untrusted | Stored as values only; lookups use them as equality values on fixed fields. |
| `embedding_model` values on stored chunks, read by the embedding-model guard | `contact_chunks`, written by the SPEC-02 pipeline | untrusted | Compared by equality with the configured embedder's `<model>@<dims>` identifier; printed only inside the S03-AC-25 refusal message; never used as a key, path or operator. |
| Tenant of a contact-directory lookup | the document being resolved (SPEC-02, from the source row) | untrusted | Used only as an equality value; every lookup is restricted to that one tenant (S03-AC-21). |
| Smoke-test fixture chunks and query vectors | integration fixtures using the deterministic hashing fake embedder (A.1) | trusted | Written to an isolated test database; never to `hcs_fake` or `hcs_openai`. |

## Acceptance criteria (EARS)

| ID | Criterion |
|---|---|
| S03-AC-1 | The system shall define the `contacts_search` index (type `search`) on `contacts` with dynamic mapping off and exactly these mappings: `first_name` and `last_name` as `string`; `email` as `token` with a lowercase normaliser; `phone`, `tenant_id`, `agent_ids`, `zip` and `city` as `token`; and `address.location` as `geo`. |
| S03-AC-2 | The system shall define the `contact_chunks_vec` index (type `vectorSearch`) on `contact_chunks` with one `vector` field on `embedding` using `cosine` similarity and `numDimensions` equal to `HCS_EMBED_DIMS` at apply time, plus `filter` fields on exactly `tenant_id`, `agent_ids`, `zip`, `city`, `neighbourhood`, `geohash5`, `geohash6`, `property_type`, `features`, `intent` and `event_date`. |
| S03-AC-3 | When `hcs indexes apply` runs, the system shall create each missing managed collection (`contacts`, `contact_chunks`, `ingest_state`, `dead_letter`, `search_log`) and its secondary indexes, create each missing managed search index, and print one line per managed search index, `contacts_search` first, naming the collection, the index and one status of `created`, `updated` or `unchanged`. |
| S03-AC-4 | When `hcs indexes apply` runs and a managed search index already holds the desired definition, ignoring fields the server adds by default, the system shall report it `unchanged` and issue no update for it. |
| S03-AC-5 | When `hcs indexes apply` runs and a managed search index holds a definition that differs from the desired one in anything other than the vector `numDimensions`, the system shall apply the desired definition to that index idempotently (`contacts_search`: in-place update; `contact_chunks_vec`: drop and recreate under the same name, Decisions S03-Q10), report it `updated`, and leave all documents, secondary indexes and unmanaged search indexes untouched. |
| S03-AC-6 | If `hcs indexes apply` finds an existing `contact_chunks_vec` whose `numDimensions` differs from `HCS_EMBED_DIMS`, then the system shall leave that index unchanged and exit non-zero with a message naming both dimension values and `HCS_DB`, and stating that a dimension change needs a separate database or the DESIGN 7.5 migration. |
| S03-AC-7 | Where `--wait` is given to `hcs indexes apply`, the system shall exit 0 only after both managed search indexes report `queryable` true and status `READY`, printing the elapsed time for each. |
| S03-AC-8 | If a managed search index reports status `FAILED`, or is not both `queryable` and `READY` within 120 seconds of the wait starting, then the system shall exit non-zero with a message naming the index, its last status and the server's message. |
| S03-AC-9 | If the search service rejects or cannot answer search-index commands when `hcs indexes apply` or `hcs indexes wait` starts, then the system shall retry with backoff for up to 30 seconds before exiting non-zero with a message that says to run `docker compose up -d --wait`. |
| S03-AC-10 | When `hcs indexes wait` runs, the system shall first wait as in S03-AC-7, then, for each tenant present in `contacts` and in `contact_chunks`, wait until the number of documents that tenant's search through `contacts_search` and `contact_chunks_vec` returns equals that tenant's document count in the collection, and exit non-zero naming the index, tenant, expected and observed counts if that does not happen within 30 seconds per index and tenant. |
| S03-AC-11 | When an ingest run starts, the system shall read the `numDimensions` of `contact_chunks_vec` from the server and compare it with `HCS_EMBED_DIMS` before reading any source or writing any document. |
| S03-AC-12 | If the `contact_chunks_vec` `numDimensions` differs from `HCS_EMBED_DIMS` at the start of an ingest run, then the system shall refuse the run, exit with status 2 (the `hcs ingest` refusal code, SPEC-02 S02-AC-29) with a message naming the configured dimensions, the index dimensions and `HCS_DB`, and write nothing to any collection. |
| S03-AC-13 | When `hcs seed contacts` runs on a source with at least one valid row, the system shall write one `contacts` document per valid synthetic contact, keyed by `contact_id`, with `email` in the shared normalised form, `phone` in E.164, `address.location` as a GeoJSON Point with longitude first, and `geohash6` computed from that location, delete every stored contact of a tenant present in the source whose `contact_id` is absent from the source, and print the counts read, upserted, rejected and deleted, in total and per tenant. |
| S03-AC-14 | When `hcs seed contacts` runs again on the same synthetic output, the system shall leave the set of `contact_id` values, every stored field value and the document count of `contacts` identical to the previous run. |
| S03-AC-15 | When `hcs seed contacts` reads two or more synthetic contacts with distinct `contact_id` values and similar names or keys (planted duplicates), the system shall store each of them as a separate contact. |
| S03-AC-16 | If a synthetic contact row lacks `contact_id`, `tenant_id`, `first_name` or `last_name`, has a missing or empty `agent_ids`, has a field of the wrong type, or has coordinates outside latitude -90..90 or longitude -180..180, then the system shall skip that row, count it as rejected with its reason, continue seeding the remaining rows, and exit with status 0 when at least one row was valid. |
| S03-AC-17 | The system shall keep at most one `contact_chunks` document per `chunk_id`, enforced by a unique index, so that a retried or repeated upsert of the same chunk replaces the stored document instead of adding one. |
| S03-AC-18 | When the ingest store upserts the chunks of a document with a new chunk count n, the system shall delete every stored chunk of that `doc_id` whose `ordinal` is n or greater, and keep every other document's chunks unchanged. |
| S03-AC-19 | If writing some documents' chunks fails within one batch, then the ingest store shall still apply the writes of the other documents in that batch and report each failed `doc_id` with a reason, so that the caller can dead-letter it (AC-12, SPEC-02). |
| S03-AC-20 | The ingest store shall persist and return, by key: the content hash and last run id per `doc_id`; one watermark per `source`; and per `run_id`, the run upper bound together with the per-source lower bound in force when that run started. |
| S03-AC-21 | The contact directory shall answer deterministic-key lookups (by `contact_id`, normalised email, E.164 phone) and geohash6 candidate lookups only with contacts whose `tenant_id` equals the tenant given for the lookup, returning `contact_id`, `first_name` and `last_name` for each. |
| S03-AC-22 | When contacts are seeded and visible to search, the system shall return the expected seeded contact from `contacts_search` for each smoke query: a fuzzy name query with two edits (`maxEdits` 2), an `equals` on the normalised email, an `equals` on the E.164 phone, an `equals` on `zip`, an `equals` on `city`, and a `geoWithin` circle of 2000 m around the contact's location; and the `geoWithin` query shall exclude a seeded contact located outside the circle. |
| S03-AC-23 | When fixture chunks of two tenants and several agents are stored and visible to search, the system shall return, for a `contact_chunks_vec` query whose filter combines `tenant_id` equality, `agent_ids` `$in`, `geohash6` `$in`, `features` `$in` and an `event_date` range, exactly the fixture `chunk_id` values that satisfy every condition, and the `contacts_search` smoke queries run with `tenant_id` `equals` and `agent_ids` `in` inside `compound.filter` shall exclude every contact of the other tenant and of agents outside the list. |
| S03-AC-24 | When `contact_chunks_vec` is created or updated and documents are written to `contact_chunks`, `ingest_state` and `dead_letter`, the system shall leave the stored `contacts_search` definition unchanged and return the same `contact_id` list, in the same order, for every S03-AC-22 smoke query as before those writes. |
| S03-AC-25 | If, at the start of an ingest run, `contact_chunks` in `HCS_DB` holds at least one chunk whose `embedding_model` differs from the configured embedder's `<model>@<dims>` identifier, then the system shall refuse the run before reading any source, exit with status 2 (the `hcs ingest` refusal code, SPEC-02 S02-AC-29) with a message naming the configured `embedding_model`, one stored `embedding_model` that differs and `HCS_DB`, and write nothing to any collection. |
| S03-AC-26 | When `hcs indexes apply` runs, the system shall ensure that `contact_chunks` carries the secondary indexes (`tenant_id`, `geohash6`), (`tenant_id`, `geohash5`), (`tenant_id`, `zip`) and (`tenant_id`, `city`), creating each one that is missing, also on a database whose collections and other indexes already exist, leaving unchanged every existing index with the same key pattern, and changing no document, search index, search-index status line or other secondary index; a second run shall create nothing. |
| S03-AC-27 | When `contact_chunks` holds chunks of two tenants and a plain query filters on `tenant_id` equality together with `geohash6` or `geohash5` membership in a list of cells, or with `zip` or `city` equality, the system shall answer it from mongod with a winning plan that scans the matching S03-AC-26 index (no collection scan), and shall return exactly the fixture chunks of that tenant that satisfy the place condition, without waiting for search-index visibility. |
| S03-AC-28 | If the search-index listing shows a managed search index with status `DOES_NOT_EXIST` or `DELETING` (a stale entry, for example right after its database or collection was dropped), then the system shall treat that index as absent: `hcs indexes apply` shall wait until the listing no longer shows it, within the 120-second index wait limit, then create it with the desired definition and report it `created` (a lost create race is still re-read as for a concurrent apply, never an "already exists" error); neither `hcs indexes apply` (S03-AC-6) nor the ingest dimension guard (S03-AC-11, S03-AC-12) shall compare the stale entry's `numDimensions` with `HCS_EMBED_DIMS` or refuse because of it; and if the entry is still listed after 120 seconds, `hcs indexes apply` shall exit non-zero naming the index and its last status. |
| S03-AC-29 | When `hcs indexes apply` finds a managed search index listed with status `READY` and `queryable` true, the system shall run the liveness probe (S03-AC-31) on it before reporting it `unchanged` (S03-AC-4), updating it (S03-AC-5) or refusing on its `numDimensions` (S03-AC-6); if the probe does not confirm that the search engine serves the index (a ghost entry, for example within about a second of its database being dropped), then the system shall treat the entry as stale exactly as S03-AC-28 does: never report `unchanged` for it, never compare its `numDimensions`, wait until the listing no longer shows that index, then create it and report `created`. |
| S03-AC-30 | While `hcs indexes apply --wait` or `hcs indexes wait` waits for a managed search index (S03-AC-7, S03-AC-10), the system shall report that index `queryable (READY)` and move on only after the listing shows it `READY` and `queryable` true and the liveness probe (S03-AC-31) confirms that the search engine serves it; if the probe has not confirmed it within the 120-second wait limit, then the system shall exit non-zero as in S03-AC-8, naming the index, its last listed status and that the search engine does not serve it. |
| S03-AC-31 | The system shall confirm that a listed managed search index is live only by a read-only liveness probe: an explain (query-planner verbosity, no documents returned) of a one-result query on that index, `$search` for `contacts_search` and `$vectorSearch` with a query vector of the listed definition's `numDimensions` for `contact_chunks_vec`, which confirms the index only when the explain reports the search engine's index metadata (`lucene` metadata from mongot); a probe error, a missing explain section or missing `lucene` metadata shall count as "not confirmed", never as live; the probe shall write nothing, run at most once per managed index per listing read, and add no fixed sleep or settle window to a run in which every index is live. |
| S03-AC-32 | If a managed search index stays listed with status `DOES_NOT_EXIST` or `DELETING` under the same id for longer than the stuck-entry threshold (Contracts "Stale and ghost search-index entries") while `hcs indexes apply` waits for it to leave the listing (S03-AC-28), then the system shall re-read the listing immediately before dropping, drop that index by name only when the re-read still shows the same id with status `DOES_NOT_EXIST` or `DELETING`, treat an "index not found" answer to the drop (code 27) as already gone, wait until the listing no longer shows the name, then create the index and report `created`; it shall never drop an entry whose re-read shows another id or any other status (`PENDING`, `BUILDING`, `READY`, `STALE`, `FAILED`), and never drop an index that is not one of the two managed search indexes. |
| S03-AC-33 | If, within the 120-second index wait limit counted from the first stale or ghost observation of a managed search index, `hcs indexes apply` has not seen that index leave the listing and issued its create (S03-AC-28, S03-AC-29, S03-AC-32), then the system shall stop waiting and exit non-zero with a message naming the index, its last listed status and whether a guarded drop was issued, and shall not report `created` or `unchanged` for that index. |

## Diagrams

`hcs indexes apply`, per managed search index (S03-AC-3..S03-AC-9):

```mermaid
flowchart TD
  S([apply starts]) --> R{search service answers?}
  R -- "no, retry up to 30 s" --> R
  R -- "still no" --> F1[exit non-zero: start atlas-local]
  R -- yes --> C[create missing collections and secondary indexes]
  C --> L{index exists?}
  L -- no --> CR[create with desired definition] --> P1[print created]
  L -- "listed DOES_NOT_EXIST or DELETING (S03-AC-28)" --> G{gone from listing within the stuck-entry threshold?}
  G -- yes --> CR
  G -- no --> RL{"re-read: same id, still DOES_NOT_EXIST or DELETING? (S03-AC-32)"}
  RL -- yes --> DROP["drop by name (code 27 = already gone)"] --> GG{gone within the 120 s limit?}
  RL -- "gone" --> CR
  RL -- "other id or other status" --> L
  GG -- yes --> CR
  GG -- no --> F4[exit non-zero: index, last status, drop issued]
  L -- "listed READY and queryable" --> PR{"liveness probe confirms? (S03-AC-29, S03-AC-31)"}
  PR -- "no (ghost)" --> G
  PR -- yes --> D
  L -- "listed PENDING, BUILDING, STALE or FAILED" --> D{vector numDimensions differs from HCS_EMBED_DIMS?}
  D -- yes --> F2[leave index, exit non-zero: dimension mismatch]
  D -- no --> E{desired definition already held?}
  E -- yes --> P2[print unchanged]
  E -- no --> K{index type?}
  K -- search --> U[update in place] --> P3[print updated]
  K -- vectorSearch --> DR["drop, wait until gone, recreate (S03-Q10)"] --> P3
  P1 --> W{--wait?}
  P2 --> W
  P3 --> W
  W -- no --> OK([exit 0])
  W -- yes --> Q{"queryable, READY and probe-confirmed within 120 s? (S03-AC-30)"}
  Q -- yes --> OK
  Q -- "FAILED or timeout" --> F3[exit non-zero: index, status, message]
```

Search index lifecycle as observed by the wait (S03-AC-7, S03-AC-8):

```mermaid
stateDiagram-v2
  [*] --> PENDING: created
  PENDING --> BUILDING
  BUILDING --> READY: queryable
  BUILDING --> FAILED
  READY --> BUILDING: search updated in place (old definition stays queryable)
  READY --> [*]: vectorSearch dropped for a definition change
  [*] --> PENDING: vectorSearch recreated (not queryable until READY)
  READY --> [*]: wait returns
  FAILED --> [*]: wait exits non-zero
  READY --> DELETING: dropped (index or database)
  DELETING --> DOES_NOT_EXIST
  DOES_NOT_EXIST --> [*]: listing clears; apply then creates (S03-AC-28)
  DOES_NOT_EXIST --> [*]: stuck past the threshold; guarded drop clears it (S03-AC-32)
```

Ghost entry after a database drop (S03-AC-29): the listing first shows the dropped index
`READY` and `queryable` under its old id, but the probe finds no `lucene` metadata; it then
turns `DOES_NOT_EXIST` and leaves the listing (ADR-008 "Amendment (2026-11-30)"):

```mermaid
stateDiagram-v2
  [*] --> GhostReady: database dropped, collections recreated
  GhostReady --> DOES_NOT_EXIST: within about 0.6 s
  DOES_NOT_EXIST --> [*]: listing clears
  note right of GhostReady
    READY, queryable true, old id, same definition;
    probe: no lucene metadata, so treated as stale
  end note
```

Expand order and where the guard and the visibility wait sit (BLUEPRINT "Verification"):

```mermaid
sequenceDiagram
  autonumber
  participant O as Operator
  participant H as hcs
  participant A as atlas-local (mongod + mongot)
  O->>H: hcs synth --seed 42 (SPEC-01)
  O->>H: hcs indexes apply --wait
  H->>A: create collections, secondary indexes, contacts_search, contact_chunks_vec
  H->>A: poll until both queryable and READY
  O->>H: hcs seed contacts
  H->>A: upsert contacts by contact_id, delete stale
  O->>H: hcs ingest --all (SPEC-02)
  H->>A: read contact_chunks_vec numDimensions (dimension guard)
  H->>A: look for a chunk with another embedding_model (embedding-model guard)
  alt dimensions or embedding_model differ
    H-->>O: refuse, exit 2, nothing written
  else both match
    H->>A: upsert chunks, hashes, watermark, DLQ (ingest store)
  end
  O->>H: hcs indexes wait
  H->>A: queryable and READY, then per-tenant search counts == collection counts
  H-->>O: exit 0, integration tests and eval may run
```

## Contracts

### CLI

All three subcommands use `HCS_MONGODB_URI` and `HCS_DB` and act on that one database.
Exit status is 0 on success and non-zero on any failure named in the criteria. Messages never
include the URI, a token, an API key or a contact's field values.

`hcs indexes apply [--wait]`: example output for a fresh database:

```text
contacts.contacts_search: created
contact_chunks.contact_chunks_vec: created
contacts.contacts_search: queryable (READY) after 3.1s
contact_chunks.contact_chunks_vec: queryable (READY) after 4.0s
```

A second run prints `unchanged` for both and, with `--wait`, returns once both are READY.
Required tokens per line: `<collection>.<index>`, then a status word (`created`, `updated`,
`unchanged`, `queryable (READY)`); the elapsed time format is free.

`hcs indexes wait`: queryable lines as above, then one line per index and tenant:

```text
contacts.contacts_search: tenant=brk_001 searchable 120/120
contact_chunks.contact_chunks_vec: tenant=brk_001 searchable 842/842
```

`hcs seed contacts`: reads the synthetic CRM contacts file `contacts.jsonl` from `HCS_DATA_DIR`
(SPEC-01 Contracts "Contacts file") and prints:

```text
seed contacts: read=240 upserted=238 rejected=2 deleted=0
  tenant=brk_001 read=120 upserted=119 rejected=1 deleted=0
  tenant=brk_002 read=120 upserted=119 rejected=1 deleted=0
  rejected: missing agent_id=1 bad coordinates=1
```

Seed outcomes (Decisions S03-Q5, S03-Q6): invalid rows are skipped and counted with a reason,
and the run exits 0 when at least one row is valid (S03-AC-16). When the source has at least
one valid row, stored contacts of the tenants present in the source whose `contact_id` is
absent from it are deleted and counted in `deleted=` (S03-AC-13). A missing source, or a source
with no valid row, exits non-zero and changes nothing, so no tenant is ever emptied by accident.
Tenants absent from the source are left untouched.

Failure messages (examples; wording free, named values required):

```text
error: contact_chunks_vec has numDimensions=1536 but HCS_EMBED_DIMS=512 (HCS_DB=hcs_fake). Use a database per provider or migrate per DESIGN 7.5.
error: contact_chunks holds embedding_model=text-embedding-3-small@512 but the configured embedder is hashing-v1@512 (HCS_DB=hcs_fake). Use a database per provider or migrate per DESIGN 7.5.
error: contacts_search not queryable after 120s (last status BUILDING): <server message>
error: search service not reachable after 30s; run `docker compose up -d --wait`
```

### Settings consumed (A.3; no new settings)

`HCS_MONGODB_URI`, `HCS_DB`, `HCS_EMBED_DIMS` (default 512), `HCS_EMBED_MODEL`,
`HCS_MODEL_PROVIDER`, `HCS_DATA_DIR`. The wait limits (120 s per index, 30 s per index and
tenant, 30 s startup retry) are fixed values from the `mongodb-atlas-search` skill, not
settings, and no CLI flag overrides them (Decisions S03-Q8).

### Synthetic CRM contact (consumed from SPEC-01)

One JSON object per line of `contacts.jsonl`, in the SPEC-01 shape (Decisions S03-Q1). Required
per row: `contact_id` (string), `tenant_id` (string), `agent_ids` (non-empty list of strings),
`first_name`, `last_name` (strings). Optional: `email` (string), `phone` (string), `zip`, `city`
(strings, gazetteer canonical spelling), and `address` with `street`, `neighbourhood` (strings)
and `location` (GeoJSON Point, `[lng, lat]` numbers from the gazetteer, ADR-009).

### `contacts` document (written by `hcs seed contacts`)

```json
{
  "contact_id": "c_33910",
  "tenant_id": "brk_017",
  "agent_ids": ["agt_552"],
  "first_name": "Dana",
  "last_name": "Pedersen",
  "email": "dana.pedersen@example.test",
  "phone": "+15125550143",
  "zip": "78734",
  "city": "Austin",
  "address": { "street": "14 Lakeview Drive", "neighbourhood": "Lakeview",
               "location": { "type": "Point", "coordinates": [-97.9731, 30.3615] } },
  "geohash6": "9v6kpm"
}
```

- Required: `contact_id` (unique), `tenant_id`, `agent_ids` (at least one), `first_name`,
  `last_name`.
- Optional: `email`, `phone`, `zip`, `city`, `address.street`, `address.neighbourhood`,
  `address.location`, `geohash6`. A contact with no coordinates has neither `address.location`
  nor `geohash6`. Absent values are omitted, not stored as empty strings.
- The seed stores the SPEC-01 fields as given, except that it normalises `email` and `phone` and
  adds `geohash6`; it adds no other field.
- `email` and `phone` use the same P00 normalisation as the lexical baseline (A.7), so `equals`
  matches exactly. `zip` and `city` are stored in the gazetteer's canonical form, which is the
  form SPEC-04 sends in lexical `equals` filters.
- `geohash6` serves the A8 candidate lookup (DESIGN 3.2: "same tenant with matching geohash6").
- The seed adds no timestamps, so S03-AC-14 holds byte for byte on field values.

### `contacts_search` index definition (type `search`, collection `contacts`)

```json
{
  "mappings": {
    "dynamic": false,
    "fields": {
      "first_name": { "type": "string" },
      "last_name":  { "type": "string" },
      "email":      { "type": "token", "normalizer": "lowercase" },
      "phone":      { "type": "token" },
      "tenant_id":  { "type": "token" },
      "agent_ids":  { "type": "token" },
      "zip":        { "type": "token" },
      "city":       { "type": "token" },
      "address":    { "type": "document", "fields": { "location": { "type": "geo" } } }
    }
  }
}
```

The `mongodb-atlas-search` skill example adds a lowercase normaliser to `city`; this spec
leaves `city` without one and relies on canonical-form values on both sides (S03-AC-22 checks
the match), because the case behaviour of `equals` against a normalised token is not verified
for the pinned tag. The lexical baseline fields are `first_name`, `last_name`, `email`, `phone`
plus the scope fields; `zip`, `city` and `address.location` are the DESIGN 3.3 extension that
lets lexical retrieval use parsed filters (AC-5 lexical side, SPEC-04).

### `contact_chunks_vec` index definition (type `vectorSearch`, collection `contact_chunks`)

```json
{
  "fields": [
    { "type": "vector", "path": "embedding", "numDimensions": 512, "similarity": "cosine" },
    { "type": "filter", "path": "tenant_id" },
    { "type": "filter", "path": "agent_ids" },
    { "type": "filter", "path": "zip" },
    { "type": "filter", "path": "city" },
    { "type": "filter", "path": "neighbourhood" },
    { "type": "filter", "path": "geohash5" },
    { "type": "filter", "path": "geohash6" },
    { "type": "filter", "path": "property_type" },
    { "type": "filter", "path": "features" },
    { "type": "filter", "path": "intent" },
    { "type": "filter", "path": "event_date" }
  ]
}
```

`numDimensions` in the committed definition is a placeholder; the applied value is
`HCS_EMBED_DIMS`. The filter fields cover every pre-filter SPEC-04 needs: scope (`tenant_id`,
`agent_ids`, AC-3), location (`geohash6` cell plus 8 neighbours, `geohash5` for relaxation,
`zip` or `city` for coarse matches, AC-5, ADR-002), and the parsed filters (`property_type`,
`features`, `intent`, `event_date`). `contact_ids`, `links` and `doc_id` are not filter fields;
hydration and explain fetch by id outside the vector index (D6).

### `contact_chunks` document (content owned by SPEC-02)

```json
{
  "chunk_id": "showing_notes:84213:0",
  "doc_id": "showing_notes:84213",
  "ordinal": 0,
  "tenant_id": "brk_017",
  "agent_ids": ["agt_552"],
  "contact_ids": ["c_33910"],
  "links": [{ "contact_id": "c_33910", "confidence": 0.94, "method": "name_geohash6" }],
  "source": "showing_notes",
  "event_date": { "$date": "2023-04-18T00:00:00Z" },
  "text": "Met the couple at 14 Lakeview Dr, they want to sell before summer; pool needs work...",
  "zip": "78734", "city": "Austin", "neighbourhood": "Lakeway",
  "geohash5": "9v6kp", "geohash6": "9v6kpm",
  "property_type": "house", "beds": 3, "features": ["pool"],
  "intent": "seller",
  "embedding": [0.0123, -0.0456],
  "embedding_model": "<model>@<dims>"
}
```

Store-level constraints this spec guarantees or requires: `chunk_id` unique (S03-AC-17) and
equal to `doc_id + ":" + ordinal` (DESIGN A5); `ordinal` present for shrink-delete
(S03-AC-18); `event_date` a BSON date, never a string, or date-range filters match nothing;
`agent_ids` non-empty (D8); `embedding` length equal to the index `numDimensions`; `links`
plus `contact_ids` per D10. The `links[].method` values and the `embedding_model` format are
SPEC-02's; the values above are illustrative.

### `ingest_state` documents (Decisions S03-Q2, aligned with SPEC-02 Contracts 9)

```json
{ "_id": "doc:showing_notes:84213", "kind": "doc", "doc_id": "showing_notes:84213", "tenant_id": "brk_017", "content_hash": "<sha256 hex>", "last_run_id": "<run_id>" }
{ "_id": "watermark:showing_notes", "kind": "watermark", "source": "showing_notes", "watermark": { "$date": "2026-05-31T23:00:00Z" }, "last_run_id": "<run_id>" }
{ "_id": "run:<run_id>", "kind": "run", "run_id": "<run_id>", "retry_of": null, "run_upper_bound": { "$date": "2026-06-01T23:59:59Z" }, "windows": { "showing_notes": { "from": { "$date": "2026-05-31T23:00:00Z" }, "to": { "$date": "2026-06-01T23:59:59Z" } } } }
```

DESIGN 3.3 gives `{doc_id, content_hash, last_run_id}` and one watermark document per source;
ADR-010 stores `run_upper_bound` with `run_id` so `--retry-window <run_id>` re-reads the same
window, which also needs the lower bound per source. A source with no watermark yet has no
watermark document; the store returns "none" for it. The `run_id` and hash formats are
SPEC-02's.

### `dead_letter` document

```json
{ "run_id": "<run_id>", "stage": "normalise", "doc_id": "open_house_signins:771", "reason": "invalid_csv_value", "at": { "$date": "2026-06-01T00:00:03Z" } }
```

Fields exactly as DESIGN 3.3: `run_id`, `stage`, `doc_id`, `reason`, `at`. Stage values and
reason codes are SPEC-02's (Contracts 9). The record holds no source row or warehouse text. A
record with a non-null `doc_id` is unique per (`run_id`, `stage`, `doc_id`); writing the same
triple again replaces it. Records with `doc_id` null (a row without an id, SPEC-02) are each
kept.

### `search_log`

Created empty by `hcs indexes apply` with a unique secondary index on `search_id`. The record
shape and writes are SPEC-04's (B7, D12).

### Secondary (non-search) indexes created by `hcs indexes apply`

| Collection | Index | Purpose |
|---|---|---|
| `contacts` | `contact_id` unique | seed upsert key, hydration (D6) |
| `contacts` | (`tenant_id`, `email`), (`tenant_id`, `phone`), (`tenant_id`, `geohash6`) | contact-directory lookups (S03-AC-21) |
| `contact_chunks` | `chunk_id` unique | upsert key (S03-AC-17) |
| `contact_chunks` | (`doc_id`, `ordinal`) | shrink-delete (S03-AC-18) |
| `contact_chunks` | (`tenant_id`, `geohash6`), (`tenant_id`, `geohash5`), (`tenant_id`, `zip`), (`tenant_id`, `city`) | SPEC-04 degraded chunk lookup by place under the tenant scope (S04-AC-71, S04-AC-72; S03-AC-26, S03-AC-27; ADR-015). The agent-visibility condition is applied in the same query on the fetched index range. |
| `ingest_state` | `_id` per kind (layout above) | one hash per doc, one watermark per source, one record per run |
| `dead_letter` | (`run_id`, `stage`, `doc_id`) unique where `doc_id` is non-null; `run_id` | idempotent DLQ writes; per-run counts |
| `search_log` | `search_id` unique | SPEC-04 lookups |

### Stale and ghost search-index entries (S03-AC-28..S03-AC-33)

Observed on atlas-local 8.0.38 (mongot 1.80.0); measurements in ADR-008
"Amendment (2026-11-30)".

- **Stale entry**: listed with status `DOES_NOT_EXIST` or `DELETING`. Absent for apply and the
  dimension guard (S03-AC-28).
- **Ghost entry**: listed `READY` and `queryable` true, but the liveness probe does not confirm
  it. The listing offers no field that tells a ghost from a live index (same keys `id`,
  `latestVersion`, `name`, `queryable`, `status`, `type`; same `latestDefinition`; no message,
  no collection identity), and queries against a ghost return an empty result with no error,
  exactly like a live index on an empty collection. Treated as stale (S03-AC-29).
- **Stuck entry**: a stale entry that keeps the same id past the stuck-entry threshold (seen
  when the database is dropped while a just-created `vectorSearch` index is still `PENDING`;
  it stayed listed for more than 5 minutes). A create under that name is then a silent no-op,
  so apply clears it with the guarded drop (S03-AC-32).
- **Liveness probe** (S03-AC-31): explain with query-planner verbosity, one result,
  read-only. `contacts_search`: a `$search` on the index. `contact_chunks_vec`: a
  `$vectorSearch` whose query vector length equals the listed definition's `numDimensions`.
  Confirmed only when the explain carries the mongot `lucene` index metadata. Cost: one call per
  managed index per listing read (8 to 21 ms each in the spike).
- **Limits**: stuck-entry threshold 10 s (proposed default, [NEEDS CLARIFICATION] 1); the
  120-second index wait limit bounds the whole stale, ghost and stuck path per index, from the
  first observation to the create (S03-AC-33); the wait for READY after the create keeps its own
  120-second limit (S03-AC-8). No new setting and no CLI flag (Decisions S03-Q8).
- Failure messages (wording free, named values required):

```text
error: contact_chunks_vec still listed after 120s (last status DOES_NOT_EXIST, guarded drop issued); stale search-index entry not cleared
error: contacts_search not queryable after 120s (last status READY): listed READY but not served by the search engine
```

### Ingest store and contact directory (consumed by SPEC-02)

Described as behaviour; exact signatures are fixed in the P00 ports and aligned with SPEC-02.

- Ingest store: read the content hash for a list of `doc_id`; replace all chunks of a document
  and delete its shrunk ordinals (S03-AC-17, S03-AC-18), reporting failed `doc_id`s with a
  reason (S03-AC-19); commit hashes for documents that were written; read and advance the
  watermark per source; record and read a run's bounds (S03-AC-20); append dead-letter records.
- Contact directory: find contacts in one tenant by `contact_id`, by normalised email or by
  E.164 phone; find candidate contacts in one tenant by `geohash6`; each result carries
  `contact_id`, `first_name`, `last_name` (S03-AC-21). Jaro-Winkler matching and confidence
  are SPEC-02's.

### Dimension guard (consumed by SPEC-02 at the start of `hcs ingest`)

Input: the configured `HCS_EMBED_DIMS` and the server's current `contact_chunks_vec`
definition. Output: pass, or a refusal that names configured dimensions, index dimensions and
`HCS_DB` (S03-AC-11, S03-AC-12). When the index is missing, `hcs ingest` refuses with exit 2
and a hint to run `hcs indexes apply --wait` (SPEC-02 S02-AC-29; Decisions S03-Q4). A
listed `contact_chunks_vec` with status `DOES_NOT_EXIST` or `DELETING` counts as missing: its
`numDimensions` is never compared, so it never yields a dimension refusal (S03-AC-28;
Decisions S03-Q12).

### Embedding-model guard (consumed by SPEC-02 at the start of `hcs ingest`)

Input: the configured embedder's `embedding_model` identifier (`<model>@<dims>`, format owned
by SPEC-02 S02-AC-27) and the `embedding_model` values already stored in `contact_chunks` of
`HCS_DB`. Output: pass when `contact_chunks` is empty or every stored chunk carries the
configured identifier; otherwise a refusal with exit 2 that names the configured value, one
differing stored value and `HCS_DB`, before any source is read and with nothing written
(S03-AC-25; Decisions S03-Q3, which also answers SPEC-02 S02-Q12). It runs together with the
dimension guard; both must pass. The remedy is a database per provider (ADR-007) or the
DESIGN 7.5 migration.

## Edge cases

| Case | Expected outcome |
|---|---|
| Fresh database, no collections | `hcs indexes apply` creates the five collections, their secondary indexes and both search indexes; prints `created` twice (S03-AC-3). |
| Second `hcs indexes apply` with no changes | Both `unchanged`; no rebuild; with `--wait`, returns as soon as both report READY (S03-AC-4). |
| Committed definition changed (for example a new filter field) | `updated`. For `contacts_search`, the old definition stays queryable while the new one builds. For `contact_chunks_vec`, the index is dropped and recreated, so semantic search is briefly unavailable until it is `READY` again (Decisions S03-Q10). `--wait` waits for READY with the new definition, not only `queryable` (S03-AC-5, S03-AC-7). |
| `HCS_EMBED_DIMS` changed for an existing database | apply refuses, index untouched (S03-AC-6); ingest refuses (S03-AC-12). The remedy is another `HCS_DB` or the DESIGN 7.5 migration. |
| `HCS_DB` of the other provider with the same dimensions | Dimension guard passes; the embedding-model guard finds stored chunks with the other `embedding_model` and refuses with exit 2, naming both values and `HCS_DB`; nothing written (S03-AC-25). |
| Same provider, same dimensions, but a different model id (for example `HCS_EMBED_MODEL` changed) | Refused by the embedding-model guard (S03-AC-25); the remedy is another `HCS_DB` or the DESIGN 7.5 migration. |
| Empty `contact_chunks` (first ingest) | Embedding-model guard passes; only the dimension guard applies. |
| Ingest started before `hcs indexes apply` | Refuse with exit 2 and a message to run `hcs indexes apply --wait`; nothing written (SPEC-02 S02-AC-29). |
| Unmanaged search index present on `contacts` or `contact_chunks` | Left untouched and not reported (S03-AC-5). |
| `hcs indexes apply` right after the database was dropped and recreated, while the listing still shows both indexes with status `DOES_NOT_EXIST` (or `DELETING`), `queryable` false and the old ids | Each stale entry is treated as absent: apply waits until the listing no longer shows it, then creates the index and prints `created`; never `unchanged` for a stale entry; no dimension refusal from the stale vector entry, even if its `numDimensions` differs from `HCS_EMBED_DIMS`; with `--wait`, waits for READY as in S03-AC-7. An entry stuck past the stuck-entry threshold is cleared by the guarded drop (S03-AC-32). If the entry is still listed after 120 s, non-zero exit naming the index and last status (S03-AC-28, Decisions S03-Q12). `PENDING`, `BUILDING`, `READY`, `STALE` and `FAILED` entries keep the existing behaviour. |
| `hcs indexes apply` right after a database drop, while the listing shows both indexes `READY` and `queryable` true under their old ids (ghost entries, intermittent, gone within about 0.6 s) | The probe finds no `lucene` metadata, so each entry is treated as stale: never `unchanged`, no dimension refusal, wait until gone, then `created`; with `--wait`, READY only once the probe confirms the new index (S03-AC-29..S03-AC-31). |
| A live `READY` index on an empty collection | The probe confirms it (`lucene` metadata present, zero documents); apply reports `unchanged` as before; queries return nothing, which is not a ghost signal (S03-AC-31). |
| Probe raises an error or the explain lacks `lucene` metadata for an index that stays `READY` under the same id | Counted as not confirmed: apply keeps waiting for the entry to leave the listing and exits non-zero after 120 s naming the index and last status `READY` (S03-AC-29, S03-AC-33); a `READY` entry is never dropped (S03-AC-32). |
| `hcs indexes wait` or `apply --wait` sees `READY` and `queryable` on a ghost | Not reported `queryable (READY)`; the entry then turns `DOES_NOT_EXIST` or leaves the listing, and the wait exits non-zero within 120 s naming the index and last status (S03-AC-30, S03-AC-8); a re-run of `hcs indexes apply` recreates it. |
| Database dropped while a just-created `contact_chunks_vec` is still `PENDING`; the listing then shows `DOES_NOT_EXIST` indefinitely and a create is a silent no-op | After the stuck-entry threshold, apply re-reads, drops the same-id stale entry by name, waits until gone (about 0.02 s in the spike), creates and reports `created`; total within 120 s (S03-AC-32, S03-AC-33). |
| Guard re-read just before the drop shows another id or a non-stale status (for example a concurrent apply already recreated the index) | No drop; apply re-evaluates the new entry as usual (probe, `unchanged` or `updated`) (S03-AC-32). |
| Guarded drop answers "index not found" (code 27) | Treated as already gone; apply continues to the create (S03-AC-32). |
| Stuck entry still listed after the guarded drop, until 120 s | Non-zero exit naming the index, last status and that a drop was issued; no `created` line (S03-AC-33). |
| `hcs ingest` while `contact_chunks_vec` is listed only as `DOES_NOT_EXIST` or `DELETING` | Treated as a missing index: exit 2 with the `hcs indexes apply --wait` hint (SPEC-02 S02-AC-29), never a dimension refusal; nothing written (S03-AC-28). |
| Two `hcs indexes apply` runs at once | The loser of a create race re-reads the index and reports `unchanged` or `updated`, never an error for "already exists". |
| mongot not up yet after `docker compose up -d --wait` | Retry with backoff for up to 30 s, then a non-zero exit naming the remedy (S03-AC-9). |
| Atlas unreachable (Docker down) | Non-zero exit with the `docker compose up -d --wait` hint; the URI is not printed. |
| Index stuck in PENDING or BUILDING, or FAILED | Non-zero exit after 120 s, or at once on FAILED, naming the index, last status and server message (S03-AC-8). |
| mongot lag right after seed, ingest, replace or shrink-delete | Searches may miss new documents or still return deleted ones; `hcs indexes wait` and integration fixtures wait until per-tenant search counts equal collection counts (S03-AC-10). Fixed sleeps are never used. |
| Empty `contacts` or `contact_chunks` for a tenant | That tenant has nothing to wait for; the line prints `0/0`. |
| More chunks for one tenant than the `$vectorSearch` candidate ceiling (10000) | The visibility check probes with the embeddings of the most recently written chunks and requires their `chunk_id`s in the results, instead of a full count (`mongodb-atlas-search` skill section 8). |
| Synthetic contacts source missing | `hcs seed contacts` exits non-zero and changes nothing. |
| Synthetic contacts source with zero valid rows | Exits non-zero and changes nothing; stale-contact deletion never empties a tenant by accident (Decisions S03-Q5). |
| Contact row with empty `agent_ids`, missing `tenant_id` or names, wrong types, out-of-range coordinates | Rejected with a counted reason, not written to `dead_letter`; the rest are seeded and the run exits 0 (S03-AC-16, Decisions S03-Q6). |
| Same `contact_id` twice in the source | The first row in source order is seeded; later rows are rejected as `duplicate contact_id`. |
| Planted duplicate contacts (distinct ids, similar names or keys) | Stored separately (S03-AC-15). |
| Contact without coordinates | Stored without `address.location` and `geohash6`; never matched by `geoWithin` or a geohash6 candidate lookup; still found by name, email or phone. |
| Contact with email in mixed case or phone in a local format | Stored normalised; the S03-AC-22 email and phone smoke queries match the normalised value. |
| Re-seed after synth with a different seed | Contacts of the source's tenants that are not in the new source are deleted and counted in `deleted=` (S03-AC-13, Decisions S03-Q5); contacts of tenants absent from the source are kept; chunks linked to deleted contacts are not touched (re-ingest re-links). |
| Chunk whose `event_date` is not a date, or whose `agent_ids` is empty | The ingest store reports that `doc_id` as failed with a reason (S03-AC-19); SPEC-02 dead-letters it (D8, AC-12). |
| Chunk whose `embedding` length differs from the index dimensions | Reported as failed for its `doc_id`; the guard (S03-AC-12) makes this unreachable in a normal run. |
| Document shrank from 3 chunks to 1 | Ordinals 1 and 2 of that `doc_id` are deleted; other documents untouched (S03-AC-18). |
| Partial bulk failure | Other documents' writes are kept; failed ones reported (S03-AC-19); hashes are committed only for written documents. |
| Same DLQ triple written twice within a run | One record (Decisions S03-Q2 uniqueness). |
| Email or phone that exists only in another tenant | Contact directory returns nothing for this tenant (S03-AC-21). |
| Cross-tenant and restricted-agent scope in smoke queries | Other tenant's and other agents' contacts and chunks excluded inside the index (S03-AC-23). |
| Database created before S03-AC-26 (place indexes absent) | `hcs indexes apply` creates the four `contact_chunks` place indexes, reports both search indexes as before (`unchanged` when unchanged) and changes no document (S03-AC-26). Until it runs, the SPEC-04 chunk query still answers, through a collection scan. |
| A place index already exists under another name with the same key pattern | Left unchanged; never an index-conflict error, never a duplicate (S03-AC-26). |
| Chunk written moments ago | Visible to the plain place query at once (mongod), even while mongot has not indexed it yet (S03-AC-27). |
| Semantic flag off (`HCS_SEMANTIC_ENABLED=false`) | No effect on this area: collections and indexes stay; nothing has to be reverted to roll back (DESIGN 7.4, AC-13 owned by SPEC-04). |

## Untrusted-input handling

| Input | Cap / normalise | Validate | Never | Proven by |
|---|---|---|---|---|
| Synthetic CRM contact rows | email and phone through the shared P00 normalisation; GeoJSON built with longitude first; geohash6 computed in-repo | required fields present; strings are strings, coordinates are numbers in range, `agent_ids` non-empty | used as a field name, path or operator; a non-string value (for example an object) stored as a name, email or phone | S03-AC-13, S03-AC-16, S03-AC-22 |
| Chunk documents from ingestion | none here (SPEC-02 caps and validates) | `chunk_id` present; `event_date` a date; `agent_ids` non-empty; embedding length equals index dimensions | used as a filter other than equality on `chunk_id` and `doc_id`; any key copied into a query | S03-AC-17, S03-AC-18, S03-AC-19 |
| `doc_id`, `source`, `run_id`, hashes, watermarks, DLQ `reason` | stored as given | equality lookups on fixed fields only | interpreted as a key or operator; a DLQ record carrying source text | S03-AC-20, Contracts `dead_letter` |
| Tenant of a contact-directory lookup | none | must be a string | omitted from a lookup; widened to several tenants | S03-AC-21 |
| Search-index metadata from the server | none | status and `numDimensions` read from known fields; a missing field counts as "not ready" or "mismatch" | trusted over the committed definition when deciding `unchanged`; a `DOES_NOT_EXIST` or `DELETING` entry taken as an existing index; a `READY` entry trusted as live without the liveness probe; an entry dropped without a same-id stale re-read just before the drop | S03-AC-4, S03-AC-6, S03-AC-8, S03-AC-12, S03-AC-28..S03-AC-32 |
| `embedding_model` on stored chunks | none | equality comparison with the configured identifier only; a chunk without `embedding_model` counts as "differs" | used as a key, path or operator; a stored value accepted as the configured model | S03-AC-25 |

No query text, request body or LLM output enters this area. SEC-P2 (scope from the auth
context) is enforced by SPEC-04; this spec makes it enforceable inside the index by mapping
`tenant_id` and `agent_ids` as `token` and as vector `filter` fields (S03-AC-1, S03-AC-2,
S03-AC-23). SEC-P3, SEC-UI and D6 do not apply here: no LLM call, no UI, no explain.

## [NEEDS CLARIFICATION]

Earlier items were answered by the user and are recorded under Decisions. Open since the
2026-11-30 amendment (S03-Q13):

| # | Question | Proposed default | Affects |
|---|---|---|---|
| 1 | How long may a `DOES_NOT_EXIST` or `DELETING` entry stay listed under the same id before apply treats it as stuck and issues the guarded drop? The approved fix says "a short bounded wait" without a number. | 10 s: normal stale entries left the listing within about 1.5 s in every spike run (ghost `DOES_NOT_EXIST` phase about 0.5 to 0.7 s), so 10 s is more than 6 times the longest normal clear-out and still leaves over 100 s of the 120-second limit for the drop, the wait until gone and the create. A fixed value, not a setting (S03-Q8). | S03-AC-32, S03-AC-33, Contracts "Stale and ghost search-index entries" |
| 2 | Should the ingest dimension guard (S03-AC-11, S03-AC-12) also run the liveness probe on a `READY` `contact_chunks_vec` entry? A ghost can only be listed within about 0.6 s of a database drop, and ingest is preceded by `hcs indexes apply --wait`, which now never succeeds on a ghost (S03-AC-30). | No: out of scope for this amendment; the guard keeps S03-AC-28 behaviour. | S03-AC-11, S03-AC-12 |

## Decisions

IDs are kept so references from this and other specs stay valid.

| ID | Decision |
|---|---|
| S03-Q1 | SPEC-01 writes `contacts.jsonl` (JSON Lines) in the shape of SPEC-01 Contracts "Contacts file"; Contracts "Synthetic CRM contact" follows it. |
| S03-Q2 | `ingest_state` uses `kind` plus a deterministic `_id` per kind, aligned with SPEC-02 Contracts 9; the run record holds `retry_of`, `run_upper_bound` and per-source `windows`; `dead_letter` is unique on (`run_id`, `stage`, `doc_id`) for non-null `doc_id`. |
| S03-Q3 | Embedding-model guard accepted (same answer as SPEC-02 S02-Q12 option (a)): besides the D14 dimension guard, ingest refuses with exit 2 when stored chunks carry an `embedding_model` other than the configured `<model>@<dims>`, naming both values and `HCS_DB`, writing nothing. Enforces ADR-007 "vectors from different providers never mix in one index". New criterion S03-AC-25. |
| S03-Q4 | Per SPEC-02 S02-AC-29: a missing `contact_chunks_vec` refuses the ingest run with exit 2 before any row is read, and the message says to run `hcs indexes apply --wait`. |
| S03-Q5 | Re-seed deletes stored contacts of the tenants present in the source whose `contact_id` is absent from it and prints them in `deleted=`, but only when the source has at least one valid row; a missing or wholly invalid source changes nothing (S03-AC-13, Contracts "Seed outcomes"). |
| S03-Q6 | Invalid synthetic contact rows are skipped, counted with a reason, and the seed continues and exits 0; they are never written to `dead_letter`, which stays reserved for ingestion stages; a missing or wholly invalid source exits non-zero (S03-AC-16). |
| S03-Q7 | Per BLUEPRINT's phase DAG, P03 owns "related integration tests" only, so every S03 criterion is evidenced by `integration` tests. |
| S03-Q8 | Out of scope: no `--timeout` flag and no `hcs indexes status` or `hcs indexes smoke` subcommand; the wait limits stay fixed (120 s, 30 s) and the smoke queries stay integration tests (Non-goals). |
| S03-Q9 | Out of scope: no `autocomplete` mapping on `first_name` or `last_name`; the lexical baseline (A.7) keeps fuzzy `text` only (P1; Non-goals). |
| S03-Q10 | Amended 2026-11-29, after the P00 gate (approved by the user). atlas-local 8.0.38 (mongot 1.80.0) rejects `updateSearchIndex` on a `vectorSearch` index with code 2 `BadValue` (`"mappings" is required`), and adding `type` gives code 40415. A drop and recreate under the same name reaches `READY` in under a second (`tests/integration/test_atlas_capabilities.py`). S03-AC-5 therefore reads "definition change applied idempotently (vector: drop and recreate)". A `contact_chunks_vec` definition change is dropped, polled until it is gone from `list_search_indexes`, recreated, and waited on until queryable. `contacts_search` keeps the in-place update. The brief window in which the vector index cannot be queried is accepted for this project; production Atlas supports in-place update. A `numDimensions` change is still refused (S03-AC-6) and never recreated (ADR-008 "Decision update (2026-11-29)"). |
| S03-Q11 | 2026-11-30, user-approved (SPEC-04 Decision S04-Q29, change B; ADR-015). SPEC-04's degraded branch gains a model-free chunk lookup that reads `contact_chunks` by tenant and place with a plain query, not through `contact_chunks_vec`. Four secondary indexes serve it: (`tenant_id`, `geohash6`), (`tenant_id`, `geohash5`), (`tenant_id`, `zip`), (`tenant_id`, `city`), created idempotently by `hcs indexes apply` with the other secondary indexes, also on an existing database. Cost: four more index entries per chunk write and the index storage; no search-index definition changes, so `contacts_search` and the lexical baseline are untouched (S03-AC-24). Folded into S03-AC-26, S03-AC-27, Contracts "Secondary (non-search) indexes" and edge cases. |
| S03-Q12 | 2026-11-30, bug fix P03c (requested by the user: "fix hcs indexes apply"). Reproduced on a scratch database: after both search indexes were created and READY, the database was dropped, the collections recreated, and `hcs indexes apply` run at once. The search-index listing still returned both indexes with status `DOES_NOT_EXIST`, `queryable` false and their old ids; apply took them as existing, found the definitions equal, reported `unchanged` and created nothing; the wait then saw the entries vanish and failed with `contacts_search not queryable (last status MISSING)`. Decision: a listed managed search index with status `DOES_NOT_EXIST` or `DELETING` is absent for apply and for the dimension guard. Apply waits, bounded like the S03-Q10 "wait until gone" step (120 s), until the listing no longer shows it, then creates it; the create-race path still holds; the guard never compares a stale entry's `numDimensions`. The wait for queryable and READY (S03-AC-7, S03-AC-8, S03-AC-10) keeps its semantics. `PENDING`, `BUILDING`, `READY`, `STALE` and `FAILED` are unchanged. New criterion S03-AC-28. |
| S03-Q13 | 2026-11-30, user-approved fix ("fix both Atlas edge cases"), after S03-Q12 (commit 4d3bff3) and a spike on atlas-local 8.0.38 (mongot 1.80.0); measurements in ADR-008 "Amendment (2026-11-30)". **E1 ghost READY**: in some database-drop runs the listing first shows the dropped index `READY` and `queryable` under its old id (from about 0.08 to 0.10 s after the collections are recreated until 0.115 to 0.604 s), then `DOES_NOT_EXIST`, then nothing; an apply reading inside that window reported `unchanged`, the wait succeeded on the ghost, and no index was left. No listing field, id timestamp, collection identity or query result tells a ghost from a live index (the oplog comparison of the id timestamp with the collection's create entry was not deterministic). The explain `lucene` metadata did, with 0 mismatches across about 60 live and about 160 ghost or stale samples. Decision: apply and the wait confirm every `READY` and `queryable` entry with that read-only probe; an unconfirmed entry is stale (S03-AC-28 path) and is recreated (S03-AC-29..S03-AC-31). A settle re-read (several polls over at least 5 times the longest observed ghost, about 3 s) was considered and rejected, because the probe is deterministic and adds no wait to a normal run. **E2 stuck**: when the database is dropped while a just-created `vectorSearch` index is still `PENDING`, a `DOES_NOT_EXIST` entry can stay listed for more than 5 minutes and a create under that name is a silent no-op; a drop by name clears it in 0.013 to 0.023 s (5 of 5), a second drop raises code 27 `IndexNotFound`, and a create afterwards reaches `READY` in 0 to 0.27 s. An unguarded drop on a live `READY` index removes it at once, so the drop is guarded by a same-id stale re-read just before it. Decision: after the stuck-entry threshold, a guarded drop, code 27 treated as gone, wait until gone, then create, all within the 120-second index wait limit with a clear error otherwise (S03-AC-32, S03-AC-33). The stuck-entry threshold value is open ([NEEDS CLARIFICATION] 1, default 10 s). New criteria S03-AC-29..S03-AC-33. |

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| S03-AC-1 | DESIGN 3.3 "Existing contacts Atlas Search index"; BLUEPRINT A.6.4, A.7; `mongodb-atlas-search` skill section 3 | `test_s03_ac1_*` | integration |
| S03-AC-2 | DESIGN 3.3 Vector Search index; BLUEPRINT D14, A.3 `EMBED_DIMS`; ADR-001, ADR-002 | `test_s03_ac2_*` | integration |
| S03-AC-3 | DESIGN 5 phase 2, 7 step 1; BLUEPRINT P03 acceptance, D12 | `test_s03_ac3_*` | integration |
| S03-AC-4 | BLUEPRINT P03 "Idempotent index apply"; constitution P4, P5 | `test_s03_ac4_*` | integration |
| S03-AC-5 | BLUEPRINT P03; skill section 4 (update keeps old definition queryable); ADR-008 "Decision update (2026-11-29)"; Decisions S03-Q10 | `test_s03_ac5_*` | integration |
| S03-AC-6 | BLUEPRINT D14; ADR-007; DESIGN 7.5; skill section 4 "never silently re-create" | `test_s03_ac6_*` | integration |
| S03-AC-7 | BLUEPRINT A.6.2, P03 "wait until queryable"; ADR-008 | `test_s03_ac7_*` | integration |
| S03-AC-8 | BLUEPRINT A.6.2; skill section 4 (FAILED, 120 s) | `test_s03_ac8_*` | integration |
| S03-AC-9 | skill sections 1 and 4 (mongot starts after mongod, 30 s retry); ADR-008 | `test_s03_ac9_*` | integration |
| S03-AC-10 | BLUEPRINT A.6.5, "Key risks" (mongot lag); ADR-008; skill section 8 | `test_s03_ac10_*` | integration |
| S03-AC-11 | BLUEPRINT D14; ADR-007 | `test_s03_ac11_*` | integration |
| S03-AC-12 | BLUEPRINT D14, P03 "dimension guard"; ADR-007 | `test_s03_ac12_*` | integration |
| S03-AC-13 | BLUEPRINT P03 "seeding", A.7; DESIGN 3.2 A8, 3.3; ADR-002, ADR-009; Decisions S03-Q5 | `test_s03_ac13_*` | integration |
| S03-AC-14 | constitution P4; BLUEPRINT A.10 | `test_s03_ac14_*` | integration |
| S03-AC-15 | DESIGN 5 phase 0 (planted duplicates), 2.2 non-goal (no automatic merging) | `test_s03_ac15_*` | integration |
| S03-AC-16 | DESIGN 2.5, 3.3 (`dead_letter` for ingestion stages); BLUEPRINT D8 (agent required); security skill (operator injection); Decisions S03-Q6 | `test_s03_ac16_*` | integration |
| S03-AC-17 | DESIGN A5, A10; constitution P4; skill section 7 | `test_s03_ac17_*` | integration |
| S03-AC-18 | DESIGN A10 shrink-delete; BLUEPRINT P02a acceptance "shrink-delete" | `test_s03_ac18_*` | integration |
| S03-AC-19 | DESIGN A10, AC-12; skill section 7 (unordered bulk, error index to doc) | `test_s03_ac19_*` | integration |
| S03-AC-20 | DESIGN 3.3 `ingest_state`, A2; ADR-010 | `test_s03_ac20_*` | integration |
| S03-AC-21 | DESIGN A8; constitution P2; BLUEPRINT DAG (P03 owns the contact directory) | `test_s03_ac21_*` | integration |
| S03-AC-22 | DESIGN 5 phase 2 "smoke queries return hits", B4; BLUEPRINT A.6.4, A.7 | `test_s03_ac22_*` | integration |
| S03-AC-23 | BLUEPRINT P03 "smoke hits for both search types", A.6.3, A.6.4; constitution P2; AC-5 filter fields | `test_s03_ac23_*` | integration |
| S03-AC-24 | DESIGN 7 step 1 "lexical search is unchanged"; constitution P1; supports AC-13 (SPEC-04) | `test_s03_ac24_*` | integration |
| S03-AC-25 | ADR-007 (vectors from different providers never mix in one index); BLUEPRINT D14; SPEC-02 S02-AC-27 (`embedding_model` format), S02-AC-29 (exit 2), S02-Q12; Decisions S03-Q3 | `test_s03_ac25_*` | integration |
| S03-AC-26 | ADR-015; SPEC-04 S04-AC-71, S04-AC-72; constitution P4, P5; BLUEPRINT P03 "Idempotent index apply"; Decisions S03-Q11 | `test_s03_ac26_*` | integration |
| S03-AC-27 | ADR-015; SPEC-04 S04-AC-71, S04-AC-78; constitution P2; BLUEPRINT A.6.5 (mongot lag applies to search indexes only); Decisions S03-Q11 | `test_s03_ac27_*` | integration |
| S03-AC-28 | BLUEPRINT P03 "Idempotent index apply", D14; constitution P4; reproduction 2026-11-30 on a scratch database (Decisions S03-Q12); Decisions S03-Q10 (wait until gone) | `test_s03_ac28_*` | integration |
| S03-AC-29 | constitution P4, P5; BLUEPRINT P03 "Idempotent index apply", D14; ADR-008 "Amendment (2026-11-30)" (E1 ghost READY); Decisions S03-Q13 | `test_s03_ac29_*` | integration |
| S03-AC-30 | BLUEPRINT A.6.2, P03 "wait until queryable"; ADR-008 "Amendment (2026-11-30)" (ghost passes the listing-only wait); Decisions S03-Q13 | `test_s03_ac30_*` | integration |
| S03-AC-31 | ADR-008 "Amendment (2026-11-30)" (probe: 0 mismatches, about 60 live and 160 ghost or stale samples, 8 to 21 ms); constitution P5; Decisions S03-Q13 | `test_s03_ac31_*` | integration |
| S03-AC-32 | ADR-008 "Amendment (2026-11-30)" (E2 stuck entry, drop clears it, code 27 on a second drop, unguarded drop removes a live index); ADR-008 "Decision update (2026-11-29)" (drop, wait until gone, create); constitution P4; Decisions S03-Q13 | `test_s03_ac32_*` | integration |
| S03-AC-33 | `mongodb-atlas-search` skill section 4 (120 s limit); Decisions S03-Q8 (fixed limits), S03-Q12, S03-Q13 | `test_s03_ac33_*` | integration |

## Verification

All recipes assume `docker compose up -d --wait`. Coverage check for any criterion:
`uv run pytest --collect-only -q -k s03_acK` lists at least one test.

| AC | Recipe |
|---|---|
| S03-AC-1 | `uv run pytest -m integration -q -k s03_ac1`: after apply, the listed `contacts_search` definition has dynamic off and exactly the nine mappings. |
| S03-AC-2 | `uv run pytest -m integration -q -k s03_ac2`: with `HCS_EMBED_DIMS=512` and again with 256 in a fresh test database, the applied vector field has that `numDimensions`, `cosine`, and exactly the eleven filter paths. |
| S03-AC-3 | `uv run pytest -m integration -q -k s03_ac3`; manually `HCS_DB=hcs_fake uv run hcs indexes apply` on a dropped database prints `contacts.contacts_search: created` then `contact_chunks.contact_chunks_vec: created`, and the five collections exist. |
| S03-AC-4 | `uv run pytest -m integration -q -k s03_ac4`; run `uv run hcs indexes apply` twice: the second run prints `unchanged` twice and the index listing shows no new build. |
| S03-AC-5 | `uv run pytest -m integration -q -k s03_ac5`: add a filter field to the desired definition in the test, apply, observe `updated`, READY with the new field, unchanged document counts and an unmanaged test index still present. |
| S03-AC-6 | `uv run pytest -m integration -q -k s03_ac6`; manually `HCS_EMBED_DIMS=256 uv run hcs indexes apply` against a 512 database exits non-zero with both values and `HCS_DB`; the index still reports 512. |
| S03-AC-7 | `uv run pytest -m integration -q -k s03_ac7`; `uv run hcs indexes apply --wait` exits 0 and prints `queryable (READY)` with elapsed time for both indexes. |
| S03-AC-8 | `uv run pytest -m integration -q -k s03_ac8`: a deliberately invalid definition in a test database ends in FAILED, and the wait exits non-zero with index name, status and server message. |
| S03-AC-9 | `uv run pytest -m integration -q -k s03_ac9`: pointed at a closed local port, apply retries for about 30 s and exits non-zero with the `docker compose up -d --wait` hint and without the URI. |
| S03-AC-10 | `uv run pytest -m integration -q -k s03_ac10`: insert, replace and delete documents, then the wait converges and per-tenant counts match; in `make e2e`, `uv run hcs indexes wait` prints `searchable n/n` lines before `pytest -m integration`. |
| S03-AC-11 | `uv run pytest -m integration -q -k s03_ac11`: the guard reads `numDimensions` before any collection is touched (a spy store records no reads or writes before the check). |
| S03-AC-12 | `uv run pytest -m integration -q -k s03_ac12`; after P02b, `HCS_EMBED_DIMS=256 uv run hcs ingest --all` against a 512 database exits non-zero naming 256, 512 and `HCS_DB`, and collection counts and `ingest_state` are unchanged. |
| S03-AC-13 | `uv run pytest -m integration -q -k s03_ac13`; `uv run hcs seed contacts` after `hcs synth --seed 42` prints the totals and per-tenant lines; a sampled contact has normalised email, E.164 phone, `[lng, lat]` coordinates and a matching `geohash6`; re-seeding a fixture source with one contact removed prints `deleted=1` and leaves contacts of tenants absent from the source untouched; a fixture source with no valid row exits non-zero and the `contacts` count is unchanged. |
| S03-AC-14 | `uv run pytest -m integration -q -k s03_ac14`: seed twice, then the sorted export of all contacts (excluding `_id`) is identical and `deleted=0`. |
| S03-AC-15 | `uv run pytest -m integration -q -k s03_ac15`: every planted duplicate listed in the SPEC-01 manifest is a separate `contacts` document. |
| S03-AC-16 | `uv run pytest -m integration -q -k s03_ac16`: fixture rows with empty `agent_ids`, with an object in `email`, or with latitude 91 are rejected with reasons; valid rows are seeded; the run exits 0 and `dead_letter` gains no record. |
| S03-AC-17 | `uv run pytest -m integration -q -k s03_ac17`: upserting the same chunk twice leaves one document; a direct duplicate insert is rejected by the unique index. |
| S03-AC-18 | `uv run pytest -m integration -q -k s03_ac18`: upsert 3 chunks, then 1 for the same `doc_id`; only ordinal 0 remains and another document's chunks are unchanged. |
| S03-AC-19 | `uv run pytest -m integration -q -k s03_ac19`: a batch with one invalid chunk (string `event_date`) reports that `doc_id` with a reason and stores the other documents' chunks. |
| S03-AC-20 | `uv run pytest -m integration -q -k s03_ac20`: hashes, watermarks and run bounds written are read back by key; an unknown source returns "none". |
| S03-AC-21 | `uv run pytest -m integration -q -k s03_ac21`: an email and a geohash6 shared by contacts in two tenants return only the lookup tenant's contacts, with `contact_id`, `first_name`, `last_name`. |
| S03-AC-22 | `uv run pytest -m integration -q -k s03_ac22`: after seed and the visibility wait, each of the six smoke queries returns the expected `contact_id`; the out-of-circle contact is absent. |
| S03-AC-23 | `uv run pytest -m integration -q -k s03_ac23`: fixture chunks embedded with the hashing fake embedder in an isolated database; the combined filter returns exactly the expected `chunk_id`s; the scoped lexical queries return no other-tenant or other-agent contact. |
| S03-AC-24 | `uv run pytest -m integration -q -k s03_ac24`: record the smoke-query results and the `contacts_search` definition, create and update `contact_chunks_vec`, write chunks, `ingest_state` and `dead_letter` documents, wait, then compare: identical. In `make e2e`, the lexical curl checks after `hcs ingest --all` match those before it. |
| S03-AC-25 | `uv run pytest -m integration -q -k s03_ac25`: in an isolated database holding fixture chunks with `embedding_model` `text-embedding-3-small@512`, an ingest run configured with the fake embedder (`hashing-v1@512`) exits 2 naming both values and `HCS_DB`, a spy source records no reads, and every collection count and `ingest_state` are unchanged; with an empty `contact_chunks`, or chunks carrying `hashing-v1@512`, the guard passes. |
| S03-AC-26 | `uv run pytest -m integration -q -k s03_ac26`: on a test database created with the previous secondary-index set, apply adds exactly the four `contact_chunks` place indexes, prints the same search-index status lines, and leaves document counts and `contacts_search` unchanged; a second apply lists the same index set; with a pre-existing (`tenant_id`, `geohash6`) index under another name, apply succeeds and adds no duplicate. Manually: `uv run hcs indexes apply` then list the `contact_chunks` indexes. |
| S03-AC-27 | `uv run pytest -m integration -q -k s03_ac27`: fixture chunks of two tenants; for each of `geohash6` in 9 cells, `geohash5` in 9 cells, `zip` and `city`, the query plan's winning stage scans the matching place index (no `COLLSCAN`) and the result is exactly the expected tenant's chunks at that place; a chunk inserted just before the query is returned without a visibility wait. |
| S03-AC-28 | `uv run pytest -m integration -q -k s03_ac28`: on an isolated test database, apply with `--wait` until both indexes are READY, drop the database, recreate the collections and apply again at once: both lines read `created` (never `unchanged`), the wait reaches READY for both, and the listed index ids differ from the old ones. A listing stub that reports `DOES_NOT_EXIST` and `DELETING` entries (the vector one with other `numDimensions`) shows: apply waits until the entry is gone and then creates; no dimension refusal from apply or the ingest guard (ingest refuses with exit 2 and the `hcs indexes apply --wait` hint); an entry still listed after the limit exits non-zero naming the index and last status; a create that reports "already exists" is re-read; `PENDING`, `BUILDING`, `READY`, `STALE` and `FAILED` entries behave as before. Manually: `uv run hcs indexes apply --wait`, drop `HCS_DB`, run it again at once: exit 0 with `created` twice. |
| S03-AC-29 | `uv run pytest -m integration -q -k s03_ac29`: on an isolated test database with both indexes READY, a probe stub that reports no `lucene` metadata for the listed READY entries, followed by a listing that turns them `DOES_NOT_EXIST` and then drops them, makes apply print `created` for both (never `unchanged`), with no dimension refusal even when the ghost vector entry has other `numDimensions`. A real loop of at least 20 runs of apply `--wait`, drop the database, recreate the collections, apply `--wait` at once, ends every run with both indexes READY, probe-confirmed and with ids that differ from the pre-drop ids. A second apply on live indexes still prints `unchanged` twice (S03-AC-4 unaffected). |
| S03-AC-30 | `uv run pytest -m integration -q -k s03_ac30`: with a listing stub showing `READY` and `queryable` true and a probe stub showing no `lucene` metadata, the wait does not print `queryable (READY)` and exits non-zero naming the index, last status and "not served"; with the real server after a normal create, the wait prints `queryable (READY)` once the probe confirms. |
| S03-AC-31 | `uv run pytest -m integration -q -k s03_ac31`: against live indexes on an empty and on a filled collection, the probe confirms both indexes; against a dropped index (listing empty) and a stubbed explain error, it reports "not confirmed"; collection counts are unchanged after probing; a probe spy records at most one call per managed index per listing read, and an apply on live indexes adds no sleep (elapsed time within the S03-AC-4 run plus the probe calls). |
| S03-AC-32 | `uv run pytest -m integration -q -k s03_ac32`: on an isolated test database, create both indexes and drop the database at once while `contact_chunks_vec` is `PENDING`, recreate the collections, run apply: after the stuck-entry threshold it prints `created` for each stuck index, and `--wait` reaches READY. With stubs: a re-read that shows another id, or `READY`, `PENDING`, `BUILDING`, `STALE` or `FAILED`, issues no drop (a drop spy records none); a drop that answers code 27 continues to the create; an unmanaged search index is never dropped. |
| S03-AC-33 | `uv run pytest -m integration -q -k s03_ac33`: with a listing stub that keeps a `DOES_NOT_EXIST` entry under the same id after the guarded drop, and with a probe stub that never confirms a `READY` entry that stays listed, apply exits non-zero within the 120-second limit plus one poll, naming the index, last status and whether a drop was issued, and prints neither `created` nor `unchanged` for it. |
