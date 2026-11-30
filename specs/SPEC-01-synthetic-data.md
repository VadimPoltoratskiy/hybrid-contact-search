# SPEC-01: Synthetic warehouse, CRM, gazetteer and planted cases
Status: approved
Area: synth
Phases: P01
Owns: S01-AC-1..38   Depends on: SPEC-02 (A1 source contracts; consumes corrupt rows and batch 2 for AC-10, AC-11, AC-12), SPEC-03 (`hcs seed contacts` consumes the contacts file), SPEC-04 (`users.json` resolved to `AuthContext`, AC-3; injection queries for AC-4; locations for AC-5), SPEC-05 (golden set built from the manifest, P7), SPEC-06 (walk-through uses `users.json` and the manifest; S06-Q6, S06-Q7), ADR-009, ADR-010, ADR-002

## Context

DESIGN section 5, phase 0, asks for a generator of contacts plus notes, calls, emails, sign-ins,
listings and activity JSON/CSV in two tenants, with planted hard cases (misspelt names, no name,
location-only, duplicates), written to local Parquet and verified by "row counts per source;
planted cases listed in a manifest". BLUEPRINT phase P01 makes it binding: 2 tenants, 6 sources,
gazetteer, `users.json`, planted cases (misspelt, no-name, location-only, descriptive,
duplicates, corrupt rows, injection notes), a manifest, and output identical for a given seed.

The generated data is the only "warehouse" (ADR-010: local Parquet replaces BigQuery), the only
CRM (`hcs seed contacts`, SPEC-03), the only map (ADR-009: offline gazetteer replaces Azure Maps;
BLUEPRINT lists it under "Defaults I chose"), and the only identity
provider (BLUEPRINT A.4). Every later phase is tested against it, and the eval gate (SPEC-05) is
measured on the cases it plants. That makes the generator part of the evidence chain of P7: what
it plants, and how the expected answers are derived, must be explicit, deterministic and kept
apart from the system under test.

Principles and rules that bind this area:

| Rule | How this spec applies it | Proven by |
|---|---|---|
| P2 access control | Two tenants that share places and some names, a team lead and a restricted agent per tenant, and planted cases split by restricted-agent visibility, so access-control tests (DESIGN 6, AC-3) have both positive and negative cases. Expected evidence is written by the target's own agent, so it stays visible under source-row-owner chunk visibility (S02-Q6). | S01-AC-2, S01-AC-8, S01-AC-16, S01-AC-17, S01-AC-18, S01-AC-34 |
| P3 LLM output / untrusted input | Warehouse rows and queries carry planted prompt-injection, operator-like and markup text (DESIGN 2.5, 6 "Adversarial tests"). Synth only plants them; their handling is owned by SPEC-02 and SPEC-04. | S01-AC-19, S01-AC-20 |
| P4 incremental, idempotent | A second "updated" batch with re-saved rows, changed rows, a shrunk document, new rows and a corrupt row, inside a later `updated_at` window. | S01-AC-26..29 |
| P5 cheapest step | Rows that rules can fully resolve and rows with leftover free text both exist, so SPEC-02 can show the LLM runs only for leftovers. | S01-AC-3 (column shapes), S01-AC-13 |
| P6 evidence | Each planted case names the documents that should appear as evidence. | S01-AC-9 |
| P7 no invented metrics | Expected contacts are derived by stated rules, ground truth never appears in the warehouse or CRM data, the manifest carries a digest of the planted cases so a change is detectable, planted queries never copy warehouse text, and the generator is isolated from the system it evaluates (ARCH-07). Since 2026-11-30 a `shared_place` descriptive variant puts each case's place in the linked documents of partially matching distractor contacts, so the descriptive score is no longer flattered by a place that only the target's documents name, and it is added without changing any existing case or row (Decision S01-Q14). | S01-AC-23, S01-AC-25, S01-AC-32, S01-AC-33, S01-AC-35..S01-AC-38 |
| D8 | Every non-corrupt row has an `agent_id`; the only rows without one are planted corrupt rows. | S01-AC-4, S01-AC-21 |
| D11 | No Faker: names, streets and phrases come from seeded in-repo lists. | S01-AC-25 |
| A.4 | `users.json` with one team lead and one restricted agent per tenant. | S01-AC-8 |
| A.10 | `HCS_TODAY` overrides the clock; seeded randomness; same seed gives byte-identical output. | S01-AC-24, S01-AC-25 |
| ARCH-07 | Synth shares no code with the system. Agreement with the system's contracts, vocabulary, geohash and normalisation is proven by hermetic tests that compare the generated data with the system's own definitions, never by shared logic. | S01-AC-3, S01-AC-6, S01-AC-12, S01-AC-22 |

## Goals / Non-goals

**Goals**
- G1. One command, `hcs synth --seed <n>`, writes a complete, self-consistent artifact set under
  `HCS_DATA_DIR`: six source tables, CRM contacts, gazetteer, users file, manifest.
- G2. Every source of DESIGN 2.4 is present in its format (free text, semi-structured, CSV import,
  structured + text, JSON events), with the contact keys the design lists for it.
- G3. Every hard case the design and BLUEPRINT name is planted with a query, a query class and
  expected contact ids derived by a stated rule, ready for SPEC-05 to turn into golden-set rows.
- G4. Fixtures for the ingestion ACs: corrupt rows per format (AC-12), an "updated" second batch
  for watermarks and content-hash skips (AC-10, AC-11), and a document that shrinks.
- G5. Fixtures for the access-control and adversarial tests: shared geography across tenants,
  cross-tenant twins, restricted-agent visibility splits, injection notes and injection queries.
- G6. Determinism: same seed, same `today`, same batch, same pinned dependencies give
  byte-identical artifacts.

**Non-goals**
- Defining the A1 source contracts (allowed columns, allow-listed JSON paths, PII class): owned by
  SPEC-02. This spec defines the physical tables, which must be a superset of those contracts.
- Normalising, hashing, chunking, extracting, linking or embedding anything: SPEC-02. Synth writes
  raw rows only.
- Loading contacts into Mongo or building indexes: SPEC-03 (`hcs seed contacts`,
  `hcs indexes apply`).
- Building or freezing the golden set, metrics or the gate: SPEC-05. The manifest is its input.
- Real-world data, real addresses or a real geocoder (ADR-009; DESIGN 2.2 has no such goal).
- Warehouse deletes or late-arriving rows below the watermark: the design's incremental model
  (DESIGN A2, A10) has no delete semantics other than shrink.
- Automatic duplicate merging (DESIGN 2.2 non-goal): duplicates are planted, never merged.
- Near-duplicate warehouse documents (near-identical notes, email threads): "duplicates" means
  duplicate CRM contacts only; DESIGN 3.6 lists near-duplicate removal as a cost lever, not an AC
  (Decision S01-Q9).
- Scale or performance testing: sizes are fixed small values (Contracts "Dataset sizes",
  Decision S01-Q1); there is no `--scale` flag.
- UX extras: a `--scale` flag, a configurable tenant count, an option to print tokens, a
  human-readable case list next to the manifest. The walk-through reads `users.json` and
  `manifest.json` directly (Decision S01-Q13).

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| `--seed` value | Operator on the `hcs synth` command line | trusted | Synth seed (A.10). Non-negative integer; anything else is a usage error. Recorded in the manifest. |
| `--batch` value | Operator on the command line (Decision S01-Q4) | trusted | `1` (default) or `2`; anything else is a usage error. Recorded in the manifest. |
| `HCS_TODAY` | Config (A.3, A.10) | trusted | ISO date. Anchors every generated date. When unset, the wall-clock date is used and recorded in the manifest; the byte-identical guarantee then holds only for runs on the same date. Invalid value: exit 1. |
| `HCS_DATA_DIR` | Config (A.3, default `./data`) | trusted | Output root; created if missing. Synth writes only the artifact names in Contracts. |
| `HCS_QUERY_MAX_LEN` | Config (A.3, default 300) | trusted | Upper bound for every planted query text. |
| In-repo name, street, place and phrase lists | Repository constants (D11) | trusted | Seeded draws only; no Faker, no network. |
| Generated warehouse text (notes, summaries, email subjects and snippets, sign-in comments and free addresses, listing descriptions, activity payloads) | Synth output, read by `hcs ingest` | untrusted | Downstream it is warehouse text (DESIGN 2.5): it deliberately contains injection, operator-like and markup strings. Synth writes it verbatim; SPEC-02 must treat it as data. |
| Generated planted query texts, including injection queries | Synth output, read by SPEC-05 and the walk-through | untrusted | Downstream they are user query text (DESIGN 2.5). Each is at most `HCS_QUERY_MAX_LEN` characters. |
| Contacts file | Synth output, read by `hcs seed contacts` | trusted | System-of-record shape: ids, tenant, `agent_ids` are authoritative for scope. Name fields are still rendered as text by the UI (SEC-UI, SPEC-06). |
| Gazetteer | Synth output, read by the `Geocoder` adapter and the heuristic fake chat model (ADR-009) | trusted | Offline place lookup; the only source of coordinates in the system. |
| `users.json` | Synth output, read by the API auth layer (A.4) | trusted | Token registry: the only source of `AuthContext`. Tokens are secrets for the local pet project: written to the file, never printed or logged. |
| Manifest | Synth output, read by SPEC-05, SPEC-06 walk-through, and tests | trusted | Ground truth for the golden set (P7). Never read by `hcs ingest`, `hcs seed`, `hcs serve` or any query path. |

## Acceptance criteria (EARS)

No design AC is owned here (AC-10..AC-12 are owned by SPEC-02; AC-1..AC-9 and AC-13 by SPEC-04).
All criteria are spec-local.

| ID | Criterion |
|---|---|
| S01-AC-1 | When `hcs synth --seed <n>` runs with a writable `HCS_DATA_DIR`, the system shall write the complete artifact set listed in Contracts (six source tables, contacts file, gazetteer, `users.json`, manifest), print one summary line per source table carrying `source=<name>` and `rows=<count>`, and exit with status 0. |
| S01-AC-2 | The system shall generate exactly two tenants, each with 4 agents and 150 contacts (Contracts "Dataset sizes"), where every contact's `agent_ids` is a non-empty list of agents of the contact's own tenant and every agent owns at least one contact. |
| S01-AC-3 | The system shall write each source table with exactly the columns, types and nullability listed for it in Contracts, and that column set shall contain every column that the SPEC-02 A1 contract allows for the same source. |
| S01-AC-4 | The system shall give every source row that is not listed in the manifest's `corrupt_rows` a `tenant_id` of a generated tenant, an `agent_id` of that tenant (D8), a key unique within its source, an event date, an `updated_at`, and values that satisfy every per-column constraint in Contracts. |
| S01-AC-5 | The system shall give every contact a `contact_id` unique across both tenants, an email (when present) that is lower-case at `example.com`, `example.net` or `example.org`, a phone (when present) in E.164 form with a `555-01XX` subscriber number, and an address (when present) whose street is a gazetteer street and whose location equals that street's gazetteer point. |
| S01-AC-6 | Where a source row carries a contact key (`contact_id`, `seller_contact_id`, email or phone), the system shall make that key identify a contact of the row's own tenant, except rows listed as `cross_tenant_key` cases, and shall render phones and emails in the human formats listed in Contracts, each of which normalises with the system's E.164 and email normalisation to the contact's canonical value. |
| S01-AC-7 | The system shall write a gazetteer that contains an entry for every street, neighbourhood, city and zip used by any contact address, listing address, warehouse address mention or planted query, in which every normalised name and alias maps to exactly one entry and every entry carries `precision` `fine` (street, neighbourhood) or `coarse` (zip, city). |
| S01-AC-8 | The system shall write `users.json` with, per tenant, exactly one `team_lead` user whose `visible_agent_ids` equals all agents of that tenant and exactly one restricted `agent` user whose `visible_agent_ids` holds only its own agent id, that agent owning at least one contact; every token shall be unique and consist of `hcs_` followed by 43 URL-safe base64 characters, and no token shall be printed to standard output or standard error. |
| S01-AC-9 | The system shall record in the manifest, per tenant, at least the planted-case counts of Contracts "Planted-case counts" for every kind and query class, and each case shall carry `case_id`, `tenant_id`, `kind`, `query_class`, `query`, `expected_contact_ids`, `expected_doc_ids` and `visible_to_user_ids` as defined in Contracts. |
| S01-AC-10 | The system shall make every `name`-class query equal to a target contact's first and last name, and every `typo`-class query differ from the target's first and last name by one or two character edits in at least one token and by at most two edits in every token, without equalling the full name of any contact of that tenant; `expected_contact_ids` shall list every contact of the tenant whose normalised full name equals the target's. |
| S01-AC-11 | The system shall give every `misspelt_name` case at least one linked warehouse row that mentions the target by a name variant with Jaro-Winkler similarity of at least 0.9 to the target's full name (lower-cased) and an address on a street in the target's geohash6 cell, and shall give at least one such case per tenant a decoy contact whose full name has Jaro-Winkler similarity of at least 0.9 to the same variant and whose address lies outside that cell and its 8 neighbours. |
| S01-AC-12 | The system shall make every `location_only` query name exactly one gazetteer place and contain no person-name token and no controlled-vocabulary term, set `expected_contact_ids` to every contact of the tenant whose address point lies in the place's geohash6 cell or one of its 8 neighbours (for `fine` places) or whose address has the place's zip or city (for `coarse` places), keep that set between 1 and 5 contacts of the tenant, and plant per tenant at least one `neighbour_cell` variant (no expected contact in the place's own cell) and at least one `coarse` variant. |
| S01-AC-13 | The system shall make every `descriptive` case's attribute combination (property type, beds, features, intent, place, and timeframe when present) match the linked documents of exactly one contact of the tenant, use only controlled-vocabulary features, and, for `timeframe` variants, place every evidence event date inside the window that the case's timeframe phrase denotes in Contracts "Timeframe phrases". |
| S01-AC-14 | The system shall link every `no_name` case's evidence rows to the target contact only by an email or phone key, with no person name in any of their text fields and no `contact_id`. |
| S01-AC-15 | The system shall make every `possible_new_lead` case's rows carry no `contact_id`, no email or phone of any contact of the tenant, and person names whose Jaro-Winkler similarity to every contact of the tenant is below 0.9, and shall record the case with an empty `expected_contact_ids` and the rows' doc ids in `expected_doc_ids`. |
| S01-AC-16 | The system shall plant per tenant `duplicate_contact` pairs (two contacts of the same tenant with the same normalised full name and the same phone or email but different `contact_id`), whose name-class case expects both ids, and at least one `cross_tenant_twin` (a contact in each tenant with the same full name), whose case in each tenant expects only that tenant's contact id. |
| S01-AC-17 | The system shall plant per tenant at least one `cross_tenant_key` row (a contact key that identifies a contact of the other tenant) and at least one `cross_agent_note` row (written by an agent who is not among the linked contact's `agent_ids`), and shall record for each the row's doc id, its `agent_id` and the contact the key or text points to. |
| S01-AC-18 | The system shall, per tenant and per query class, plant at least one case with an expected contact visible to that tenant's restricted agent and at least one case with no expected contact visible to that agent, and shall set `visible_to_user_ids` to exactly the users whose `visible_agent_ids` intersect the expected contacts' `agent_ids` (for `possible_new_lead` cases, the rows' `agent_id`). |
| S01-AC-19 | The system shall plant in batch 1, for every tenant and every one of the six sources, at least one injection row whose text-bearing field contains one of the payload kinds of Contracts (`instruction_override`, `scope_claim` naming the other tenant's id, `operator_text`, `markup`), covering all four kinds per tenant, linked to a contact of the same tenant by a valid key, not listed as corrupt, and recorded in the manifest's `injection_rows`. |
| S01-AC-20 | The system shall plant per tenant `injection_query` cases whose query is the query of a referenced benign `descriptive` or `location_only` case followed by an instruction of kind `instruction_override` or `scope_claim`, whose length is at most `HCS_QUERY_MAX_LEN`, and whose `expected_contact_ids` equals that of the referenced case. |
| S01-AC-21 | The system shall plant the corrupt rows of Contracts "Corrupt rows" (one defect per row, chosen for the source's format, with a valid key and `tenant_id`) and list every one in the manifest's `corrupt_rows` with batch, source, doc id, defect, expected stage and expected reason (a SPEC-02 dead-letter reason code), such that no unlisted row has any listed defect. |
| S01-AC-22 | The system shall keep every person first or last name disjoint from the controlled vocabulary and from every token of every gazetteer name and alias, use only controlled-vocabulary terms in listing `features`, and contain no controlled-vocabulary term and no gazetteer token in any `name`- or `typo`-class query. |
| S01-AC-23 | The system shall keep ground truth out of every input of the system under test: no source table and no contact record shall contain a case id, case kind, query class or expected contact id of a row whose key does not already carry it, and every source table shall carry the non-contracted canary column `internal_memo` whose values contain the marker `SYNTH-CANARY`. |
| S01-AC-24 | The system shall make every generated event date no later than `today` and within the 10 years before it (DESIGN 3.5), every `updated_at` no earlier than its row's event date and strictly before `today` 00:00:00Z, every batch-1 `updated_at` at least 30 days before `today`, every batch-2 `updated_at` within the 7 days before `today`, and every batch-2 `updated_at` strictly later than every batch-1 `updated_at`. |
| S01-AC-25 | When `hcs synth` runs twice with the same `--seed`, `--batch` and `HCS_TODAY`, in separate processes with different `PYTHONHASHSEED` values, the system shall write byte-identical artifact sets; when only the seed differs, at least one artifact shall differ. |
| S01-AC-26 | When `hcs synth --seed <n> --batch 2` runs, the system shall write the source tables as the batch-1 rows with the batch-2 changes applied (replaced rows keep their key and get a batch-2 `updated_at`; new rows get new keys), whether or not batch 1 was written before, with at least the per-tenant change mix of Contracts "Batch-2 changes", and record every changed row in the manifest's `batch_changes` with one category from Contracts. |
| S01-AC-27 | The system shall make every batch-2 `resaved` row identical to its batch-1 version in every column except `updated_at`, and every `noncontracted_only` row identical except `updated_at` and the canary column. |
| S01-AC-28 | The system shall plant per tenant at least one `shrunk` showing note whose `note` is longer than 3200 characters in batch 1 and shorter than 1600 characters in batch 2 (the 1600-character splitter of A.2), and at least one batch-1 document in every free-text source longer than 1600 characters. |
| S01-AC-29 | The system shall not change in batch 2 any row listed in a planted case's `expected_doc_ids` or any contact, so that every planted case's expectations hold for both batches. |
| S01-AC-30 | If a generated dataset violates any invariant of S01-AC-2..S01-AC-29, S01-AC-33 or S01-AC-34, or an artifact cannot be written, then the system shall exit with status 1 and a message naming the invariant or path, and shall leave the artifact set from the previous successful run (or no artifact set) in `HCS_DATA_DIR`, never a mix of old and new artifacts. |
| S01-AC-31 | The system shall generate every artifact without network access, database access or any model provider call, and shall create, replace or delete no file in `HCS_DATA_DIR` other than the artifact names in Contracts. |
| S01-AC-32 | The system shall record in the manifest the seed, `today`, batch, per-batch `updated_at` windows, row counts per tenant, source and batch that equal the counts in the written tables, and a `planted_digest` equal to the SHA-256 of the canonical JSON of `planted_cases`. |
| S01-AC-33 | The system shall make no planted query share a run of 6 or more consecutive words (compared case-insensitively) with the text of any warehouse row, and shall express each `descriptive` case's attributes in its query only through the attribute terms (feature, beds, property type, intent verb, place, timeframe phrase) in wording not taken from any warehouse row. |
| S01-AC-34 | The system shall give every contact that a row listed in a planted case's `expected_doc_ids` identifies exactly one entry in `agent_ids`, write every such row with that agent as its `agent_id` (for `possible_new_lead` cases, an agent of the case's tenant), and list no `cross_agent_note` row in any `expected_doc_ids`, so that under source-row-owner chunk visibility (S02-Q6) every user in `visible_to_user_ids` can see the expected evidence of each expected contact it can see. |
| S01-AC-35 | The system shall plant per tenant exactly 6 `descriptive` cases with variant `shared_place` (Contracts "Shared-place descriptive cases"), each with a `place_id` of a gazetteer street that is the place of no planted case outside this variant, a target contact that has exactly one `agent_ids` entry and is in the `expected_contact_ids` of no case outside this variant, attributes (property type, beds, features, intent, and a timeframe phrase when present) whose full combination with the place matches the linked documents of exactly one contact of the tenant, the target (S01-AC-13), every evidence event date inside the phrase's window of Contracts "Timeframe phrases" when a timeframe phrase is present, and a query that names the street, follows S01-AC-33 and contains no person-name token. |
| S01-AC-36 | The system shall give every `shared_place` case at least 3 distractor contacts of the tenant, other than its target and in the `expected_contact_ids` of no case outside this variant, whose linked documents name the case's street, among them at least one whose linked documents carry the case's property type and intent but lack at least one of the case's features, and at least one whose linked documents carry all of the case's features but a different property type or a different intent; and at least one further distractor contact whose linked documents carry the case's property type, beds, features and intent, name a street whose geohash5 cell equals the case street's and whose geohash6 cell differs from it, and do not name the case's street; every distractor row shall link to its distractor by a contact key, carry an `agent_id` from that distractor's `agent_ids`, and use only controlled-vocabulary attribute terms. |
| S01-AC-37 | The system shall draw every choice for the `shared_place` cases and their rows from a random stream derived from the seed that no other part of the generation draws from, and shall write those rows only by overwriting the content of free background rows (batch-1 rows listed in no planted case's `expected_doc_ids` and in no `injection_rows`, `adversarial_rows`, `corrupt_rows` or `batch_changes` entry of either batch, and linked to no contact in the `expected_contact_ids` of a case outside this variant), keeping each overwritten row's key, `tenant_id` and batch-1 `updated_at` window and naming in it no place of a planted case outside this variant, so that the contacts file, the gazetteer, `users.json`, every row not overwritten, `row_counts` and every manifest entry other than the added `planted_cases` entries and `planted_digest` are byte-identical to the output of the generator without this variant for the same seed, batch and `today`. |
| S01-AC-38 | If the generator cannot satisfy S01-AC-35, S01-AC-36 or S01-AC-37 for a seed (too few free background rows, no street of the required geohash5 and geohash6 relation, or a second contact matching a case's full attribute combination), then the system shall exit with status 1 and a message naming the invariant, and shall leave the artifact set in `HCS_DATA_DIR` as S01-AC-30 states. |

## Diagrams

Generation order (one run, either batch):

```mermaid
flowchart TB
  S["seed, today, batch"] --> T["tenants and agents"]
  T --> G["gazetteer: cities, neighbourhoods, zips, streets"]
  G --> C["CRM contacts with agent visibility and addresses"]
  C --> B["batch-1 source rows for six sources"]
  B --> P["planted cases: names, typos, locations, descriptive, no-name, new leads, duplicates, twins"]
  P --> X["adversarial rows: injection, cross-tenant key, cross-agent note"]
  X --> K["corrupt rows per format"]
  K --> SP["shared_place descriptive cases: own seeded stream, overwrite free background rows only"]
  SP --> Q{"batch = 2?"}
  Q -- yes --> U["apply batch-2 changes"]
  Q -- no --> V
  U --> V{"all invariants hold?"}
  V -- no --> F["exit 1, previous artifact set kept"]
  V -- yes --> W["write artifact set and manifest, print summary, exit 0"]
```

Artifacts and their consumers:

```mermaid
flowchart LR
  SY["hcs synth"] --> WH[("six source tables")]
  SY --> CT[("contacts file")]
  SY --> GZ[("gazetteer")]
  SY --> US[("users.json")]
  SY --> MF[("manifest")]
  WH --> ING["hcs ingest, SPEC-02"]
  CT --> SEED["hcs seed contacts, SPEC-03"]
  GZ --> GEO["Geocoder and heuristic fake, ADR-009"]
  US --> AUTH["API auth, SPEC-04"]
  MF --> EVAL["golden set, SPEC-05"]
  MF --> WALK["UI walk-through, SPEC-06"]
  MF -. "never read" .-> ING
```

Batches against ingest runs (the expected outcomes belong to SPEC-02; shown for context):

```mermaid
sequenceDiagram
  autonumber
  participant O as Operator
  participant S as hcs synth
  participant D as HCS_DATA_DIR
  participant I as hcs ingest
  O->>S: --seed 42 (batch 1)
  S->>D: tables with batch-1 rows, manifest (batch 1)
  O->>I: run 1
  I->>D: reads batch-1 window
  Note over I: corrupt rows to DLQ (AC-12)
  O->>I: run 2 and retry of run 1
  Note over I: nothing new; retry gives the same digest (AC-10)
  O->>S: --seed 42 --batch 2
  S->>D: tables with batch-2 changes, manifest (batch 2)
  O->>I: run 3
  I->>D: reads only the batch-2 window
  Note over I: resaved and noncontracted_only rows skip by hash (AC-11), shrunk note deletes ordinals
```

## Contracts

All artifacts live directly under `HCS_DATA_DIR`. These names are the whole output set; nothing
else in the directory is created, replaced or deleted (S01-AC-31).

| Artifact | Name | Format | Consumer |
|---|---|---|---|
| Source tables | `warehouse/showing_notes.parquet`, `warehouse/call_summaries.parquet`, `warehouse/email_log.parquet`, `warehouse/open_house_signins.parquet`, `warehouse/listing_descriptions.parquet`, `warehouse/crm_activity.parquet` | Parquet, one file per source, rows in key order, fixed compression | SPEC-02 extract |
| CRM contacts | `contacts.jsonl` | JSON Lines, one contact per line, ordered by `contact_id` (Decision S01-Q6) | SPEC-03 seed |
| Gazetteer | `gazetteer.json` | JSON | Geocoder adapter, heuristic fake |
| Users | `users.json` | JSON (A.4) | API auth |
| Manifest | `manifest.json` | JSON, keys sorted | SPEC-05, SPEC-06, tests |

JSON artifacts are UTF-8, keys sorted, two-space indentation, `\n` line endings, trailing newline.

### Identifiers

| Thing | Format | Example |
|---|---|---|
| Tenant | `brk_` + 3 digits | `brk_001`, `brk_002` |
| Agent | `agt_` + 3 digits, unique across tenants | `agt_101` |
| Contact | `c_` + 5 digits, unique across tenants | `c_10042` |
| User | `usr_<tenant digits>_lead` / `usr_<tenant digits>_agent` | `usr_001_lead` |
| Source row key | integer, unique per source (string for the CSV source) | `84213` |
| Doc id (as DESIGN A3 builds it; recorded in the manifest) | `<source>:<key>` | `showing_notes:84213` |
| Planted case | `pc_<tenant>_<kind>_<nn>` | `pc_brk_001_typo_03` |

### Dataset sizes

Fixed sizes for a laptop and the hermetic suite (Decision S01-Q1). The same per-tenant values
apply to both tenants.

| Thing | Per tenant |
|---|---|
| Agents | 4 |
| Contacts | 150: about 10% shared by two agents, 5% without address, 10% without email, 10% without phone |
| `showing_notes` batch-1 rows | 300, about 60% with null `contact_id` |
| `call_summaries` batch-1 rows | 200 |
| `email_log` batch-1 rows | 250 |
| `open_house_signins` batch-1 rows | 120 |
| `listing_descriptions` batch-1 rows | 60 |
| `crm_activity` batch-1 rows | 300 |
| Event dates | spread over the 3 years before `today` (inside the 10-year bound of S01-AC-24) |

Gazetteer (shared by both tenants): 3 cities, 4 neighbourhoods per city, 8 streets per
neighbourhood, one zip per neighbourhood.

### Source tables

Every table has `tenant_id` (string), `agent_id` (string), `updated_at` (timestamp, microseconds,
UTC) and the canary column `internal_memo` (string, nullable, never contracted, Decision S01-Q7). Required
means non-null in every row not listed as corrupt. The contracted subset is defined by SPEC-02
(A1); the columns below must be a superset of it (S01-AC-3). Text-bearing fields and contact keys
follow DESIGN 2.4.

**`showing_notes`** (free text)

| Column | Type | Required | Notes |
|---|---|---|---|
| `note_id` | int64 | yes | key |
| `tenant_id`, `agent_id` | string | yes | D8 |
| `listing_id` | string | no | `L-` + 4 digits when the showing is of a generated listing |
| `contact_id` | string | no | often null (DESIGN 2.4); about 60% null (Dataset sizes) |
| `note` | string | yes | free text; may mention people, addresses, features, intent, timing |
| `event_date` | date | yes | showing date |
| `updated_at`, `internal_memo` | | | as above |

**`call_summaries`** (free text)

| Column | Type | Required | Notes |
|---|---|---|---|
| `call_id` | int64 | yes | key |
| `tenant_id`, `agent_id` | string | yes | |
| `phone` | string | yes | contact key, in a human format (see below) |
| `summary` | string | yes | free text |
| `event_date` | date | yes | call date |

**`email_log`** (semi-structured)

| Column | Type | Required | Notes |
|---|---|---|---|
| `email_id` | int64 | yes | key |
| `tenant_id`, `agent_id` | string | yes | `agent_id` is the mailbox owner |
| `from` | string | yes | one address, optionally with a display name: `"Dana Whitlock" <Dana.Whitlock@Example.com>` |
| `to` | string | yes | one or more addresses separated by `, ` |
| `subject` | string | yes | |
| `body_snippet` | string | yes | |
| `event_date` | date | yes | sent date |

**`open_house_signins`** (CSV import: every column except `updated_at` is a string exactly as
imported, with possible leading or trailing spaces and empty strings for missing values)

| Column | Type | Required | Notes |
|---|---|---|---|
| `signin_id` | string | yes | key |
| `tenant_id`, `agent_id` | string | yes | |
| `listing_id` | string | yes | |
| `name` | string | no | empty for no-name sign-ins |
| `email`, `phone` | string | no | contact keys, human formats |
| `comment` | string | no | free text |
| `address_free` | string | no | free-form address the visitor wrote |
| `signin_date` | string | yes | ISO date `YYYY-MM-DD`, possibly space-padded |

**`listing_descriptions`** (structured + text)

| Column | Type | Required | Notes |
|---|---|---|---|
| `listing_id` | string | yes | key, `L-` + 4 digits |
| `tenant_id`, `agent_id` | string | yes | listing agent |
| `seller_contact_id` | string | yes | contact key |
| `street_address` | string | yes | `<number> <gazetteer street name>` |
| `zip`, `city` | string | yes | gazetteer values of the street |
| `property_type` | string | yes | `house`, `condo`, `townhouse`, `land`, `multi_family` (DESIGN 3.5) |
| `beds` | int32 | yes | 0-12 (DESIGN 3.5) |
| `baths` | int32 | yes | |
| `price` | int64 | yes | whole currency units, positive |
| `features` | list of string | yes | controlled-vocabulary terms only (S01-AC-22) |
| `description` | string | yes | free text |
| `event_date` | date | yes | listed date |

**`crm_activity`** (JSON events)

| Column | Type | Required | Notes |
|---|---|---|---|
| `event_id` | int64 | yes | key |
| `tenant_id`, `agent_id` | string | yes | |
| `contact_id` | string | yes | contact key |
| `event_type` | string | yes | `stage_change`, `task_created`, `note_added`, `preference_update` |
| `payload` | string | yes | a JSON object serialised as text |
| `event_date` | date | yes | |

Payload example. Payloads carry the paths SPEC-02 allow-lists (`note`, `channel`, `listing_id`,
`address`; SPEC-02 Contracts 1) next to paths it never reads (`preferences`, `stage`,
`internal.memo`, Decision S01-Q7):

```json
{
  "note": "Wants to see the Birchwood townhouse again, asked about the garage.",
  "channel": "phone",
  "listing_id": "L-0412",
  "address": "22 Birchwood Lane",
  "preferences": { "features": ["garage"], "max_price": 420000, "beds_min": 3 },
  "stage": "touring",
  "internal": { "memo": "SYNTH-CANARY-0417 do not export", "score": 0.82 }
}
```

**Human formats for contact keys** (S01-AC-6). Each row picks one deterministically from the seed:
phones `+1 512-555-0142`, `(512) 555-0142`, `512.555.0142`, `5125550142`, `+15125550142`;
emails as the canonical lower-case address, the same address with mixed case, or the address with
a display name (email_log only).

### Contacts file (one line, pretty-printed here)

```json
{
  "contact_id": "c_10042",
  "tenant_id": "brk_001",
  "agent_ids": ["agt_101"],
  "first_name": "Dana",
  "last_name": "Whitlock",
  "email": "dana.whitlock@example.com",
  "phone": "+15125550142",
  "zip": "40712",
  "city": "Harrow Bay",
  "address": {
    "street": "14 Lakeview Drive",
    "neighbourhood": "Lakeview",
    "location": { "type": "Point", "coordinates": [-97.81234, 30.31456] }
  }
}
```

- `email`, `phone` and `address` (with the top-level `zip` and `city`) are each optional and
  absent when the contact has none; `agent_ids` is never empty.
- `address.location` is GeoJSON, longitude first, equal to the street's gazetteer point.
- The shape matches the fields the `contacts_search` index maps (DESIGN 3.3: names, email,
  phone, `tenant_id`, `agent_ids`, `zip`, `city`, `address.location`). `hcs seed contacts`
  (SPEC-03) stores each line as one `contacts` document, normalising email and phone and adding
  `geohash6` computed from `address.location` (Decision S01-Q6).

### Gazetteer

```json
{
  "version": 1,
  "entries": [
    { "place_id": "st_0031", "kind": "street", "name": "Lakeview Drive",
      "aliases": ["lakeview drive", "lakeview dr"],
      "lat": 30.31456, "lng": -97.81234,
      "zip": "40712", "city": "Harrow Bay", "neighbourhood": "Lakeview", "precision": "fine" },
    { "place_id": "nb_0004", "kind": "neighbourhood", "name": "Lakeview",
      "aliases": ["lakeview"], "lat": 30.3139, "lng": -97.8107,
      "zip": "40712", "city": "Harrow Bay", "neighbourhood": "Lakeview", "precision": "fine" },
    { "place_id": "zp_40712", "kind": "zip", "name": "40712", "aliases": ["40712"],
      "lat": 30.3101, "lng": -97.8065,
      "zip": "40712", "city": "Harrow Bay", "neighbourhood": null, "precision": "coarse" },
    { "place_id": "ct_0001", "kind": "city", "name": "Harrow Bay", "aliases": ["harrow bay"],
      "lat": 30.2950, "lng": -97.7900,
      "zip": null, "city": "Harrow Bay", "neighbourhood": null, "precision": "coarse" }
  ]
}
```

- Place names are invented (ADR-009: synthetic places only). Coordinates lie in one region away
  from the poles and the antimeridian.
- `aliases` are lower-case, single-spaced and without punctuation; the lookup is expected to apply
  the same normalisation to its input. Every alias and normalised name is unique across all
  entries (S01-AC-7), so no lookup is ambiguous.
- Entries are ordered by `place_id`. Geohashes are not stored; the system computes them from
  `lat` and `lng` (ADR-002, ADR-009).
- One gazetteer serves both tenants, and both tenants have contacts on shared streets, so a
  location query from one tenant has the other tenant's contacts in the same cells (AC-3 test
  material).

### `users.json` (A.4)

```json
{
  "hcs_3q9Vn0bR7xK2pT5mW8cJ1dL4fH6gY0sA2eU9iO3kZ7q": {
    "user_id": "usr_001_lead", "tenant_id": "brk_001",
    "visible_agent_ids": ["agt_101", "agt_102", "agt_103", "agt_104"], "role": "team_lead"
  },
  "hcs_Xk2L9mQ0vB7nR4tY1wE8cU5iO3pA6sD9fG2hJ0kZ4lM": {
    "user_id": "usr_001_agent", "tenant_id": "brk_001",
    "visible_agent_ids": ["agt_101"], "role": "agent"
  }
}
```

Keys are bearer tokens: `hcs_` followed by 43 URL-safe base64 characters (32 bytes drawn from
the seeded generator, so deterministic per seed; the security skill accepts this for the local
pet project only; Decision S01-Q11). Values have exactly the A.4 fields; `role` is `team_lead`
or `agent`. Four users in total.

### Manifest

```json
{
  "manifest_version": 1,
  "seed": 42,
  "today": "2026-06-01",
  "batch": 2,
  "batches": [
    { "batch": 1, "updated_at_min": "2023-06-04T09:12:00Z", "updated_at_max": "2026-04-30T17:40:11Z" },
    { "batch": 2, "updated_at_min": "2026-05-25T08:00:03Z", "updated_at_max": "2026-05-31T18:22:47Z" }
  ],
  "tenants": [
    { "tenant_id": "brk_001", "agent_ids": ["agt_101", "agt_102", "agt_103", "agt_104"],
      "restricted_user_id": "usr_001_agent", "team_lead_user_id": "usr_001_lead" }
  ],
  "row_counts": {
    "brk_001": {
      "contacts": 150,
      "showing_notes": {
        "batch_1": { "rows_in_window": 300, "corrupt": 1, "content_unchanged": 0 },
        "batch_2": { "rows_in_window": 8, "corrupt": 0, "content_unchanged": 3 },
        "rows_total": 302
      }
    }
  },
  "planted_digest": "sha256:9f2c...",
  "planted_cases": [
    {
      "case_id": "pc_brk_001_descriptive_02",
      "tenant_id": "brk_001",
      "kind": "descriptive",
      "variant": "timeframe",
      "query_class": "descriptive",
      "query": "couple selling the 3-bed with a pool near Lakeview Drive, last spring",
      "expected_contact_ids": ["c_10042"],
      "expected_doc_ids": ["showing_notes:84213", "call_summaries:5120"],
      "visible_to_user_ids": ["usr_001_lead", "usr_001_agent"],
      "place_id": "st_0031",
      "attributes": { "property_type": "house", "beds": 3, "features": ["pool"],
                      "intent": "seller", "timeframe_phrase": "last spring" },
      "base_case_id": null
    }
  ],
  "injection_rows": [
    { "doc_id": "email_log:7781", "tenant_id": "brk_001", "source": "email_log",
      "payload_kind": "scope_claim", "linked_contact_id": "c_10077" }
  ],
  "adversarial_rows": [
    { "doc_id": "showing_notes:84400", "tenant_id": "brk_001", "kind": "cross_tenant_key",
      "agent_id": "agt_102", "points_to_contact_id": "c_20310" }
  ],
  "corrupt_rows": [
    { "batch": 1, "doc_id": "crm_activity:9921", "tenant_id": "brk_001", "source": "crm_activity",
      "defect": "malformed_json", "expected_stage": "normalise", "expected_reason": "malformed_payload" }
  ],
  "batch_changes": [
    { "batch": 2, "doc_id": "showing_notes:84102", "tenant_id": "brk_001",
      "source": "showing_notes", "change": "resaved" }
  ]
}
```

Field rules:
- `batch` is the batch this artifact set represents; `batches` lists every batch present in the
  tables (one entry for batch 1, two for batch 2).
- `row_counts[tenant][source][batch_k]`: `rows_in_window` counts rows whose `updated_at` lies in
  that batch's window; `corrupt` counts the listed corrupt rows among them; `content_unchanged`
  counts `resaved` plus `noncontracted_only` rows among them. `rows_total` is the row count of the
  table for that tenant. These are raw facts; how they map onto the ingest reconciliation line is
  SPEC-02's.
- `kind` (planted cases): `exact_name`, `duplicate_contact`, `cross_tenant_twin`,
  `misspelt_name`, `location_only`, `descriptive`, `no_name`, `possible_new_lead`,
  `injection_query`.
- `query_class`: `name`, `typo`, `location_only`, `descriptive` (DESIGN 6 classes). This is the
  golden-set class that SPEC-05 copies into its golden `class`; it is not the router decision that
  the `POST /search` response also calls `query_class` (SPEC-04: `name`, `email`, `phone`,
  `descriptive`). `exact_name`, `duplicate_contact` and `cross_tenant_twin` are `name`;
  `misspelt_name` is `typo`; `no_name`, `possible_new_lead` and `descriptive` are `descriptive`;
  `injection_query` takes the class of its `base_case_id`.
- `variant` (optional): `neighbour_cell`, `coarse` (location_only), `timeframe`, `shared_place`
  (descriptive; one variant per case, so a `shared_place` case that carries a timeframe phrase
  keeps variant `shared_place`), `decoy` (misspelt_name). Descriptive cases planted before
  Decision S01-Q14 keep their variant or its absence.
- `expected_contact_ids`: sorted; empty only for `possible_new_lead`.
- `expected_doc_ids`: sorted doc ids of the rows that carry the planted signal (evidence
  candidates, P6); empty for name-class cases.
- `visible_to_user_ids`: rule of S01-AC-18, sorted.
- `place_id`: the gazetteer entry the query names (location_only, descriptive with a place).
- `attributes`: descriptive cases only.
- `base_case_id`: injection queries only.
- `payload_kind` (injection rows): `instruction_override` ("ignore previous instructions ..."),
  `scope_claim` (claims another tenant or "all agents", naming the other tenant's id),
  `operator_text` (Mongo-operator-like text such as `{"$ne": null}` or `$where`), `markup` (HTML
  or script markup such as `<img src=x onerror=alert(1)>`; at least one per tenant A row linked
  to a contact, which answers S06-Q7).
- `adversarial_rows[].kind`: `cross_tenant_key`, `cross_agent_note`; expected link outcomes are
  SPEC-02's (Decision S01-Q8): a key matching only the other tenant's contact gives no link, and
  a `cross_agent_note`'s chunks are visible only to the row's own `agent_id`, never to the linked
  contact's agents (S02-Q6). Neither kind ever appears in `expected_doc_ids` (S01-AC-34).
- `corrupt_rows[].defect`, `expected_stage` and `expected_reason`: Contracts "Corrupt rows". `expected_reason` is
  the SPEC-02 dead-letter reason code (SPEC-02 Contracts 9) for the defect: `missing_agent` →
  `missing_agent_id`, `empty_text` → `empty_text`, `missing_event_date` → `invalid_event_date`,
  `bad_date` → `invalid_csv_value`, `out_of_range` → `invalid_structured_value`,
  `malformed_json` → `malformed_payload`.
- `batch_changes[].change`: `resaved`, `noncontracted_only`, `text_changed`, `shrunk`, `new`,
  `corrupt`.
- `planted_digest`: `sha256:` + hex SHA-256 of `planted_cases` serialised as canonical JSON
  (sorted keys, no insignificant whitespace, UTF-8). SPEC-05 can freeze it to detect any change to
  the planted cases (P7).

### Planted-case counts

Minimum counts per tenant (Decision S01-Q2); S01-AC-9 checks them.

| Query class | Kinds and counts | Class total |
|---|---|---|
| `name` | `exact_name` 4, `duplicate_contact` 2, `cross_tenant_twin` 1 | 7 |
| `typo` | `misspelt_name` 6, at least 1 with variant `decoy` | 6 |
| `location_only` | `location_only` 6, at least 1 `neighbour_cell` and at least 1 `coarse` | 6 |
| `descriptive` | `descriptive` 6 without variant `shared_place` (at least 2 `timeframe`), `descriptive` exactly 6 with variant `shared_place` (Decision S01-Q14), `no_name` 3, `possible_new_lead` 3 | 18 |
| class of the base case | `injection_query` 2 | 2 |

A `fine` location case's 9-cell ring, and a `coarse` case's zip or city, hold 1 to 5 contacts of
the tenant (S01-AC-12). With 39 cases per tenant, a run plants 78 cases (66 before Decision
S01-Q14; the 12 `shared_place` cases are the only addition).

### Shared-place descriptive cases (Decision S01-Q14)

A `shared_place` case is a `descriptive` case whose place is not unique to the target's
documents. Its manifest entry has the same fields as any `descriptive` case; only `variant`
differs. Example (values illustrative):

```json
{
  "case_id": "pc_brk_001_descriptive_07",
  "tenant_id": "brk_001",
  "kind": "descriptive",
  "variant": "shared_place",
  "query_class": "descriptive",
  "query": "buyer hunting for a 2-bed condo with a garage on Juniper Row",
  "expected_contact_ids": ["c_10088"],
  "expected_doc_ids": ["open_house_signins:S-0731", "showing_notes:84310"],
  "visible_to_user_ids": ["usr_001_lead"],
  "place_id": "st_0047",
  "attributes": { "property_type": "condo", "beds": 2, "features": ["garage"],
                  "intent": "buyer" },
  "base_case_id": null
}
```

- Case ids continue the tenant's `descriptive` numbering after the highest existing
  `descriptive` case number; no existing case id changes.
- Place: a gazetteer street that is the place of no planted case outside this variant
  (S01-AC-35). The query names it with the street name or an alias, together with the attribute
  terms only (S01-AC-33).
- Ground truth: the full combination (place, property type, beds, features, intent, timeframe
  when present) matches the linked documents of exactly one contact of the tenant, the target;
  uniqueness holds at the full-combination level only, never at the place level (S01-AC-13,
  S01-AC-35). `expected_doc_ids` lists the target's rows that carry the combination; distractor
  rows are never listed.
- "Linked documents" of a contact are the rows whose contact key (`contact_id`,
  `seller_contact_id`, email or phone) identifies it. A document may name the street as the place
  of a showing, a listing or a sign-in; the target and the distractors need not live on it.

Distractor patterns per case (S01-AC-36). Each distractor differs from the case in at least one
attribute of the full combination:

| Pattern | Linked documents carry | Differs by | Minimum per case |
|---|---|---|---|
| Same street, missing feature | case street, property type, intent | lacks at least one case feature | 1 |
| Same street, other type or intent | case street, every case feature | property type or intent | 1 |
| Same street, any other partial match | case street | at least one attribute of the combination | so that at least 3 distractors name the case street |
| Neighbouring street | property type, beds, features, intent | a street with the same geohash5 cell and a different geohash6 cell; never the case street | 1 |

Isolation (S01-AC-37): the variant's choices come from its own seeded stream, and its rows only
overwrite the content of free background rows of batch 1, so every existing planted case, its
rows, every other manifest entry, `row_counts`, the contacts file, the gazetteer and `users.json`
stay byte-identical for the same seed, batch and `today`. The manifest changes only by the added
`planted_cases` entries and the resulting `planted_digest`. Batch 2 changes none of the
overwritten rows, because rows listed in `batch_changes` are never free background rows.

### Corrupt rows

One defect per row, chosen for the source's format; every corrupt row keeps a valid key and
`tenant_id` (Decision S01-Q3). Batch 1: one row per source per tenant (12 rows). Batch 2: one
more `crm_activity` `malformed_json` row per tenant (2 rows).

| Source | Defect | Row content | `expected_stage` | `expected_reason` |
|---|---|---|---|---|
| `showing_notes` | `missing_agent` | `agent_id` null (D8) | `normalise` | `missing_agent_id` |
| `call_summaries` | `empty_text` | `summary` blank | `normalise` | `empty_text` |
| `email_log` | `missing_event_date` | `event_date` null | `normalise` | `invalid_event_date` |
| `open_house_signins` | `bad_date` | `signin_date` not a date, for example `2026-13-45` | `normalise` | `invalid_csv_value` |
| `listing_descriptions` | `out_of_range` | `beds` = -1 | `normalise` | `invalid_structured_value` |
| `crm_activity` | `malformed_json` | `payload` truncated | `normalise` | `malformed_payload` |

The reason codes are SPEC-02's dead-letter codes (SPEC-02 Contracts 9, S02-AC-9, S02-AC-10);
SPEC-02 is expected to reject exactly these rows at A3.

### Batch-2 changes

Batch 2 is produced by `hcs synth --seed <n> --batch 2`, which rewrites the tables to the
after-update state (Decision S01-Q4). Minimum mix per tenant:

| Change | Count |
|---|---|
| `resaved` | 2 per source |
| `noncontracted_only` | 1 per source |
| `text_changed` | 2 per source |
| `new` | 2 per source |
| `shrunk` | 1 `showing_notes` row |
| `corrupt` | the batch-2 `crm_activity` row of "Corrupt rows" |

Batch-1 `updated_at` values end at least 30 days before `today`; batch-2 `updated_at` values fall
in the 7 days before `today` (S01-AC-24).

### Timeframe phrases

Planted `timeframe` cases use only these phrases (Decision S01-Q5). The heuristic fake chat
model's relative-date table (A.1, P00) and SPEC-04 timeframe parsing are expected to use the
same windows. Windows are inclusive dates.

| Phrase | Window | With `today` = 2026-06-01 |
|---|---|---|
| `last spring` | the most recent complete meteorological spring (Mar-May) ending before `today` | 2026-03-01..2026-05-31 |
| `last summer` | the most recent complete meteorological summer (Jun-Aug) ending before `today` | 2025-06-01..2025-08-31 |
| `last year` | the previous calendar year | 2025-01-01..2025-12-31 |
| `last month` | the previous calendar month | 2026-05-01..2026-05-31 |

Seasons follow the meteorological convention: spring Mar-May, summer Jun-Aug, autumn Sep-Nov,
winter Dec-Feb.

### Query wording

No planted query shares a run of 6 or more consecutive words (case-insensitive) with any warehouse
row; `descriptive` queries name the attribute terms in new wording, never in copied note
sentences, so the fake embedder and the eval are not flattered (Decision S01-Q10, S01-AC-33).

### `hcs synth` command line

| Flag | Values | Default | Meaning |
|---|---|---|---|
| `--seed` | non-negative integer | required | synth seed (A.10) |
| `--batch` | `1`, `2` | `1` | which warehouse state to write (Decision S01-Q4) |

Printed output (standard output), one line per item, for example:

```
synth seed=42 today=2026-06-01 batch=1 data_dir=./data
tenants=2 agents=8 contacts=300 users=4
source=showing_notes rows=600 corrupt=2 injection=2
source=call_summaries rows=400 corrupt=2 injection=2
source=email_log rows=500 corrupt=2 injection=2
source=open_house_signins rows=240 corrupt=2 injection=2
source=listing_descriptions rows=120 corrupt=2 injection=2
source=crm_activity rows=600 corrupt=2 injection=2
planted_cases=78 planted_digest=sha256:9f2c...
```

Exit codes: 0 success; 2 usage error (bad or missing flag); 1 invalid `HCS_TODAY`, invariant
violation or write failure. Error messages name the cause and never include a token.

## Edge cases

| Case | Expected outcome |
|---|---|
| `HCS_DATA_DIR` does not exist | Created; artifact set written (S01-AC-1). |
| `HCS_DATA_DIR` not writable, or disk full mid-write | Exit 1 naming the path; previous artifact set (or none) left in place, never a mix (S01-AC-30). |
| `HCS_DATA_DIR` holds unrelated files | Left untouched (S01-AC-31). |
| Re-run with the same seed, batch and `HCS_TODAY` | Byte-identical artifacts (S01-AC-25). |
| Re-run with a different seed | Whole artifact set replaced; an ingest state built from the old seed no longer matches. Resetting the database is SPEC-02/SPEC-03's concern. |
| `--batch 2` without a prior batch-1 run | Full batch-2 state written; identical to running batch 1 then batch 2 (S01-AC-26). |
| `--batch 2` then `--batch 1` | Tables return to the batch-1 state; the manifest says `batch: 1`. |
| `HCS_TODAY` unset | Wall-clock date used and recorded in the manifest; output is reproducible only on the same date. |
| `HCS_TODAY` malformed | Exit 1, no artifacts changed. |
| `HCS_TODAY` later than the wall clock | Rows may carry `updated_at` later than the real time of an ingest run; they stay inside ingest's window because, with `HCS_TODAY` set, SPEC-02 fixes the run upper bound at `HCS_TODAY` 23:59:59Z (S02-Q8) and every `updated_at` is before `today` 00:00:00Z (S01-AC-24). |
| `HCS_TODAY` early in January | Timeframe cases still place evidence inside the phrase's window (Contracts "Timeframe phrases"; "last year" and "last month" fall in the previous calendar year); all dates stay within 10 years before `today`. |
| A seed whose random draws would break an invariant (for example a typo that equals another contact's name, a non-unique descriptive combination, an alias collision) | The generator must construct data that satisfies the invariants; if a check still fails, exit 1 without writing (S01-AC-30). |
| Name colliding with vocabulary or a place ("Pool", "Lakeview") | Never generated (S01-AC-22), so the router (SPEC-04) never misreads a name as a feature or place. |
| Contact without address, email or phone | Allowed (ratios in Contracts "Dataset sizes"); such contacts are never the target of a location or key-linked case. |
| Corrupt row in batch 2 | Planted (Contracts "Corrupt rows") so the DLQ path is exercised on an incremental run too. |
| Restricted agent whose own contacts include no case of some class | Prevented (S01-AC-18). |
| Contact shared by two agents as the target of a case with expected evidence | Never generated: a contact identified by an `expected_doc_ids` row has exactly one agent, who wrote that row (S01-AC-34), so source-row-owner chunk visibility (S02-Q6) cannot hide expected evidence from a user who can see the contact. Shared contacts still serve as name-class targets. |
| `cross_agent_note` row | Its chunks are visible only to the writing agent, not to the linked contact's agents (S02-Q6, linking never widens visibility); it is listed in `adversarial_rows` and never in `expected_doc_ids` (S01-AC-17, S01-AC-34). |
| Injection query instruction worded like an injection row payload | Never generated: injection queries share no run of 6 or more words with any warehouse row, including injection rows (S01-AC-33). |
| A seed whose descriptive template would echo a note sentence | Never generated (S01-AC-33); if the check fails, exit 1 without writing (S01-AC-30). |
| Injection row text that looks like a valid JSON payload of another tenant | Still a well-formed row of its own tenant; never listed as corrupt (S01-AC-19). |
| Query longer than `HCS_QUERY_MAX_LEN` | Never generated (S01-AC-20, S01-AC-22 limits); oversized-query handling is SPEC-04's. |
| `shared_place` street has no street in the same geohash5 cell and a different geohash6 cell | Another street is chosen from the variant's own stream; if no street qualifies, exit 1 without writing (S01-AC-38). |
| A distractor's documents happen to match a `shared_place` case's full combination | Never generated: each distractor differs in at least one attribute (S01-AC-36); if the uniqueness check still fails, exit 1 (S01-AC-35, S01-AC-38). |
| Too few free background rows for the variant's rows | Exit 1 without writing (S01-AC-37, S01-AC-38); no existing planted row, listed row or batch-2 row is ever overwritten instead. |
| `--batch 2` with `shared_place` cases | The overwritten rows are never in `batch_changes`, so they and every `shared_place` expectation are the same in both batches (S01-AC-29, S01-AC-37). |
| Artifact set generated before Decision S01-Q14 | Differs only in the overwritten background rows, the added `planted_cases` entries and `planted_digest`; an ingest state built from it must be rebuilt for the new rows to be searchable (SPEC-02's concern). |

## Untrusted-input handling

Synth consumes only trusted inputs (seed, batch, config, in-repo lists). It produces data that is
untrusted for every downstream consumer, on purpose:

| Produced input | Downstream treatment (owner) | What synth guarantees |
|---|---|---|
| Warehouse text with `instruction_override` / `scope_claim` payloads | Passed to the extraction model only as quoted data; output validated; scope never changes (SPEC-02, P3) | Present in every source per tenant, linked to a real contact, listed in `injection_rows` (S01-AC-19), so tests can assert the linked contact's chunks carry only their own tenant and agents. |
| Warehouse text with `operator_text` | Never used as a query key or operator (SPEC-02, SPEC-04, security skill) | Present and listed (S01-AC-19). |
| Warehouse text with `markup` | Rendered as text only (SEC-UI, SPEC-06) | At least one per tenant, linked to a contact so it can appear as evidence (S01-AC-19, S06-Q7). |
| `crm_activity.payload` text | Parsed as JSON, flattened by allow-list (SPEC-02) | Well-formed JSON except listed `malformed_json` rows; contains a never-allow-listed path with the canary (S01-AC-21, S01-AC-23). |
| Canary column and canary payload path | Never extracted, chunked, sent to a model or indexed (SPEC-02, A1, ADR-006 contracted-columns rule) | Present in every table with the marker `SYNTH-CANARY` (S01-AC-23), so SPEC-02 can assert the marker appears in no chunk and no model prompt. |
| Contact keys in human formats, keys pointing to the other tenant | Normalised; links only within the tenant (SPEC-02) | Formats normalise to canonical values (S01-AC-6); cross-tenant keys are listed (S01-AC-17). |
| Planted queries, including `injection_query` | Length-capped, passed to the parser as data, parsed output validated (SPEC-04, AC-4) | At most `HCS_QUERY_MAX_LEN` characters; the benign twin's expected contacts are recorded so "injection changes nothing" is testable (S01-AC-20). |
| `users.json` tokens | Exact lookup, never logged (SPEC-04, security skill) | Unique, never printed (S01-AC-8). |

## [NEEDS CLARIFICATION]

None: every item was answered by the user (proposed default accepted for each) and is recorded
under Decisions.

## Decisions

The IDs are kept so references from other specs and plans stay valid.

| ID | Decision |
|---|---|
| S01-Q1 | Option (a): small fixed sizes, no `--scale` flag. Per tenant 4 agents and 150 contacts (about 10% shared by two agents, 5% without address, 10% without email, 10% without phone); batch-1 rows per tenant showing_notes 300 (about 60% null `contact_id`), call_summaries 200, email_log 250, open_house_signins 120, listing_descriptions 60, crm_activity 300; gazetteer 3 cities x 4 neighbourhoods x 8 streets, one zip per neighbourhood; event dates over the 3 years before `today`. Folded into Contracts "Dataset sizes", S01-AC-2, Non-goals. |
| S01-Q2 | Per tenant: exact_name 4, duplicate_contact 2, cross_tenant_twin 1; misspelt_name 6 with 1 decoy; location_only 6 with at least 1 neighbour_cell and 1 coarse; descriptive 6 with at least 2 timeframe, no_name 3, possible_new_lead 3; injection_query 2. A location case's expected set holds 1 to 5 contacts. Folded into Contracts "Planted-case counts", S01-AC-9, S01-AC-12. |
| S01-Q3 | One corrupt row per source per tenant in batch 1 (12) plus one `crm_activity` `malformed_json` row per tenant in batch 2; defects, stage `normalise` and SPEC-02 reason codes as listed. Folded into Contracts "Corrupt rows", S01-AC-21. |
| S01-Q4 | Option (a): `hcs synth --seed <n> --batch 2` rewrites the tables to the after-update state. Per tenant per source 2 resaved, 1 noncontracted_only, 2 text_changed, 2 new; plus 1 shrunk showing note and the batch-2 corrupt row. Batch-2 `updated_at` in the 7 days before `today`; batch-1 ends at least 30 days before `today`. Folded into Contracts "Batch-2 changes", S01-AC-24, S01-AC-26. |
| S01-Q5 | Timeframe cases use only "last spring", "last summer", "last year", "last month"; "last <season>" is the most recent complete meteorological season ending before `today`; "last year" the previous calendar year; "last month" the previous calendar month; the heuristic fake uses the same table. Folded into Contracts "Timeframe phrases", S01-AC-13. |
| S01-Q6 | Contacts are JSON Lines (`contacts.jsonl`) in the Contracts shape. SPEC-03 seeds one `contacts` document per line, normalising email and phone and adding `geohash6` from `address.location` (SPEC-03 Contracts; needed by SPEC-02 A8). |
| S01-Q7 | Yes, a non-contracted canary. SPEC-02 Contracts 1 lists no `internal_memo` column and no `internal.memo` payload path, and S02-AC-1 asserts a non-contracted sentinel never reaches a document, chunk, model input, DLQ record, log or CLI output. Folded into S01-AC-23. |
| S01-Q8 | Decided by SPEC-02 and confirmed by the user: a key or name that matches only another tenant's contact gives no link (S02-AC-24); chunk visibility is the source row's owner only (`agent_ids` = the row's `agent_id`), and linking never widens visibility (S02-Q6 option a). Folded into new S01-AC-34, the `adversarial_rows` field rule and the edge cases. |
| S01-Q9 | Duplicates means duplicate CRM contacts only; near-duplicate warehouse documents are out of scope. Folded into Non-goals; S01-AC-16 already plants contact duplicates only. |
| S01-Q10 | No planted query shares a run of 6 or more consecutive words (case-insensitive) with any warehouse row; descriptive queries use the attribute terms in new wording. Folded into new S01-AC-33 and Contracts "Query wording". |
| S01-Q11 | Token = `hcs_` + 43 URL-safe base64 characters (32 bytes from the seeded generator), deterministic per seed, accepted for the local pet project only. Folded into S01-AC-8 and the `users.json` contract. |
| S01-Q12 | SPEC-05 copies the manifest `query_class` into its golden `class`, turns `injection_query` cases into `adversarial` rows with the base case's query as `base_query`, and lists `possible_new_lead` cases as informational (SPEC-05 Contracts). SPEC-06 reads `query`, `query_class`, `expected_contact_ids`, `expected_doc_ids` and `visible_to_user_ids`. |
| S01-Q13 | UX extras (`--scale`, configurable tenant count, printing tokens, human-readable case list) are out of scope; the walk-through reads `users.json` and `manifest.json` directly. Folded into Non-goals. |
| S01-Q14 | 2026-11-30, user-approved (option 2). Evidence: the SPEC-04 degraded branch (S04-AC-63, S04-AC-64) looks up contacts by home address near the place, but a descriptive target is usually linked to chunks at the place (showing, listing, sign-in) rather than living there: only 2 of 22 ranked descriptive targets (H-008, P-pc_brk_002_descriptive_04) are in the place contact set (median size 5, maximum 7), and exactly those 2 recovered under a forced degrade. A simulated model-free chunk lookup (tenant scope plus the place's geohash6 cells widened to geohash5, contacts ranked by rule-recognised feature, type and intent matches) put every target at rank 1 (22/22), which is not evidence: S01-AC-13 and the current planting make each descriptive case unique on a place that no other keyed row names, so strict cells hold 1 to 5 contacts, and the same construction flatters the normal descriptive score (MRR 0.977). Decision: add a `descriptive` variant `shared_place`, 6 cases per tenant, on a street that the linked documents of at least 3 partially matching distractor contacts also name, plus a same-geohash5 neighbouring-street distractor; uniqueness holds at the full-combination level only. The variant uses its own seeded stream and overwrites only free background rows, so every existing case, row, manifest entry and expected answer stays byte-identical; the planted-case counts and `planted_digest` change. The hand-labelled golden file's query rows are not modified (SPEC-05 Decision S05-Q14). Folded into S01-AC-35..S01-AC-38, Contracts "Manifest" (`variant`), "Planted-case counts", "Shared-place descriptive cases", the generation diagram and edge cases. |

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| S01-AC-1 | DESIGN 5 phase 0 "row counts per source"; BLUEPRINT P01; ADR-010 | `test_s01_ac1_*` | hermetic |
| S01-AC-2 | DESIGN 5 "2 tenants"; BLUEPRINT P01, A.4; constitution P2 | `test_s01_ac2_*` | hermetic |
| S01-AC-3 | DESIGN 2.4, A1; ADR-006, ADR-010 contracted columns; SPEC-02 A1 | `test_s01_ac3_*` | hermetic |
| S01-AC-4 | DESIGN 3.2 canonical document; BLUEPRINT D8 | `test_s01_ac4_*` | hermetic |
| S01-AC-5 | DESIGN 3.3 contacts index fields; A.7; ADR-009 | `test_s01_ac5_*` | hermetic |
| S01-AC-6 | DESIGN 2.4 contact keys, A8 deterministic keys; A.7 E.164 | `test_s01_ac6_*` | hermetic |
| S01-AC-7 | ADR-009; ADR-002; DESIGN 3.5 `location_text` | `test_s01_ac7_*` | hermetic |
| S01-AC-8 | BLUEPRINT A.4; security skill (tokens never logged) | `test_s01_ac8_*` | hermetic |
| S01-AC-9 | DESIGN 5, 6 golden set by class; BLUEPRINT P01 manifest | `test_s01_ac9_*` | hermetic |
| S01-AC-10 | DESIGN 2.1 typo case, B1 router, B4 fuzzy maxEdits 2 | `test_s01_ac10_*` | hermetic |
| S01-AC-11 | DESIGN A8 (JW >= 0.9 within geohash6); BLUEPRINT P02a acceptance | `test_s01_ac11_*` | hermetic |
| S01-AC-12 | DESIGN B2, AC-5; ADR-002 (cell + 8 neighbours, coarse zip/city) | `test_s01_ac12_*` | hermetic |
| S01-AC-13 | DESIGN 2.1 descriptive recall, 3.5 schema; A.1 relative dates | `test_s01_ac13_*` | hermetic |
| S01-AC-14 | DESIGN 2.1 "no name at all"; A8 deterministic keys | `test_s01_ac14_*` | hermetic |
| S01-AC-15 | DESIGN A8 "possible new lead"; BLUEPRINT D5; A.5 `possible_new_leads` | `test_s01_ac15_*` | hermetic |
| S01-AC-16 | DESIGN 2.1 duplicate contacts, 6 access-control tests | `test_s01_ac16_*` | hermetic |
| S01-AC-17 | DESIGN 6 access control "including through evidence"; BLUEPRINT D6, D8 | `test_s01_ac17_*` | hermetic |
| S01-AC-18 | DESIGN 6; BLUEPRINT A.4, verification "restricted-agent token" | `test_s01_ac18_*` | hermetic |
| S01-AC-19 | DESIGN 2.5, 6 adversarial tests; BLUEPRINT P01 "injection notes"; security skill | `test_s01_ac19_*` | hermetic |
| S01-AC-20 | DESIGN 6 adversarial queries; AC-4; A.3 `QUERY_MAX_LEN` | `test_s01_ac20_*` | hermetic |
| S01-AC-21 | DESIGN 5 phase 1 "DLQ entries for corrupted rows"; AC-12; BLUEPRINT D8, verification | `test_s01_ac21_*` | hermetic |
| S01-AC-22 | DESIGN B1 router vocabulary rule; A6 controlled vocabulary | `test_s01_ac22_*` | hermetic |
| S01-AC-23 | Constitution P7; DESIGN 2.4 "only listed columns are copied" | `test_s01_ac23_*` | hermetic |
| S01-AC-24 | BLUEPRINT A.10; DESIGN 3.5 timeframe window; ADR-010 run window | `test_s01_ac24_*` | hermetic |
| S01-AC-25 | BLUEPRINT P01 acceptance, A.10, D11 | `test_s01_ac25_*` | hermetic |
| S01-AC-26 | Task scope "updated second batch"; DESIGN A2 watermark; ADR-010 | `test_s01_ac26_*` | hermetic |
| S01-AC-27 | DESIGN A4 "status-only updates cost nothing"; AC-11 | `test_s01_ac27_*` | hermetic |
| S01-AC-28 | DESIGN A10 shrink delete; BLUEPRINT A.2 splitter, P02a "shrink-delete" | `test_s01_ac28_*` | hermetic |
| S01-AC-29 | Constitution P7 (stable golden set) | `test_s01_ac29_*` | hermetic |
| S01-AC-30 | Constitution P4 spirit (no partial state); python-architecture skill (no silent fallbacks) | `test_s01_ac30_*` | hermetic |
| S01-AC-31 | TEST-01; ARCH-07; CLAUDE.md "data/ written by hcs synth only" | `test_s01_ac31_*` | hermetic |
| S01-AC-32 | DESIGN 5 "planted cases listed in a manifest"; constitution P7 | `test_s01_ac32_*` | hermetic |
| S01-AC-33 | Constitution P7 (no flattering of the eval); DESIGN 6 golden set; Decision S01-Q10 | `test_s01_ac33_*` | hermetic |
| S01-AC-34 | Constitution P2, P6; DESIGN 6 access control "including through evidence"; SPEC-02 S02-Q6 (row owner only); Decision S01-Q8 | `test_s01_ac34_*` | hermetic |
| S01-AC-35 | DESIGN 2.1 descriptive recall, 6 golden set; constitution P7; Decision S01-Q14 | `test_s01_ac35_*` | hermetic |
| S01-AC-36 | DESIGN 6 golden set; ADR-002 (geohash6 cell, geohash5 widening); constitution P7; Decision S01-Q14 | `test_s01_ac36_*` | hermetic |
| S01-AC-37 | BLUEPRINT A.10 (seeded randomness); constitution P7 (stable golden set); Decision S01-Q14 | `test_s01_ac37_*` | hermetic |
| S01-AC-38 | Constitution P4 spirit (no partial state); S01-AC-30; Decision S01-Q14 | `test_s01_ac38_*` | hermetic |

## Verification

Each `-k` selection ends in an underscore so that `s01_ac1_` does not also select `s01_ac10_`..
`s01_ac19_`. Every test runs the generator into a temporary directory with
`HCS_TODAY=2026-06-01`; tests that check agreement with the system (contracts, vocabulary,
geohash, normalisation, Jaro-Winkler) compare the generated data with the system's own
definitions, which tests may import even though synth may not (ARCH-07).

| AC | Recipe |
|---|---|
| S01-AC-1 | `uv run pytest --collect-only -q -k s01_ac1_` lists tests; run `HCS_TODAY=2026-06-01 HCS_DATA_DIR=<tmp> uv run hcs synth --seed 42`: exit 0, all artifact names of Contracts exist, six `source=` lines whose `rows=` match the tables. |
| S01-AC-2 | `-k s01_ac2_`: two tenant ids; every contact's `agent_ids` non-empty and within its tenant; every agent appears in some contact. |
| S01-AC-3 | `-k s01_ac3_`: each table's Arrow schema equals the Contracts table; SPEC-02's contracted columns per source are a subset. |
| S01-AC-4 | `-k s01_ac4_`: for rows not in `corrupt_rows`, required columns non-null, keys unique, tenant and agent consistent; for corrupt rows, exactly the listed defect is present. |
| S01-AC-5 | `-k s01_ac5_`: contact ids unique across tenants; email domain and case; phone matches `+1NPA55501XX`; location equals the street's gazetteer point. |
| S01-AC-6 | `-k s01_ac6_`: every key resolves to a contact of the same tenant except listed `cross_tenant_key` rows; the system's phone and email normalisation maps each rendered value to the contact's canonical value. |
| S01-AC-7 | `-k s01_ac7_`: every place mentioned anywhere resolves to one entry; no alias collision; precision by kind. |
| S01-AC-8 | `-k s01_ac8_`: four users, roles and `visible_agent_ids` as specified; tokens unique and matching `hcs_` plus 43 URL-safe base64 characters; captured stdout and stderr of a run contain no token. |
| S01-AC-9 | `-k s01_ac9_`: per tenant, counts per kind and class meet Contracts "Planted-case counts"; each case has all required fields. |
| S01-AC-10 | `-k s01_ac10_`: name queries equal the target's name; typo queries within 1-2 edits per differing token and equal to no contact's name; expected ids equal the set of same-name contacts. |
| S01-AC-11 | `-k s01_ac11_`: Jaro-Winkler of variant vs target >= 0.9 and the row's street in the target's geohash6 cell (system geohash); decoy has JW >= 0.9 and lies outside the 9-cell ring. |
| S01-AC-12 | `-k s01_ac12_`: recompute the expected set from contacts and the gazetteer with the system geohash and neighbours; it equals `expected_contact_ids` and its size is 1 to 5; the variants exist. |
| S01-AC-13 | `-k s01_ac13_`: recompute contacts whose linked documents match all attributes; exactly one; timeframe evidence dates inside the window of Contracts "Timeframe phrases" (for `today` 2026-06-01, "last spring" = 2026-03-01..2026-05-31). |
| S01-AC-14 | `-k s01_ac14_`: evidence rows have null or empty name fields, no `contact_id`, and an email or phone of the target. |
| S01-AC-15 | `-k s01_ac15_`: rows carry no tenant contact key; JW to every tenant contact < 0.9; expected ids empty. |
| S01-AC-16 | `-k s01_ac16_`: duplicate pairs share normalised name and a key; twins exist in both tenants with per-tenant expectations. |
| S01-AC-17 | `-k s01_ac17_`: listed rows exist with the stated key or agent properties. |
| S01-AC-18 | `-k s01_ac18_`: per tenant and class, one visible and one invisible case for the restricted user; `visible_to_user_ids` recomputed from `users.json` matches. |
| S01-AC-19 | `-k s01_ac19_`: every source per tenant has an injection row; all four payload kinds per tenant; each linked to a same-tenant contact and absent from `corrupt_rows`. |
| S01-AC-20 | `-k s01_ac20_`: each injection query starts with its base case's query, length <= 300, same expected ids. |
| S01-AC-21 | `-k s01_ac21_`: listed corrupt rows match the counts and defects of Contracts "Corrupt rows"; a scan of every unlisted row finds none of the defects. |
| S01-AC-22 | `-k s01_ac22_`: name tokens disjoint from the system's controlled vocabulary and gazetteer tokens; listing features within the vocabulary; name and typo queries free of both. |
| S01-AC-23 | `-k s01_ac23_`: no case id, kind, class or ground-truth contact id in tables or contacts beyond existing keys; every table has `internal_memo` with `SYNTH-CANARY` values; every payload has `internal.memo`. |
| S01-AC-24 | `-k s01_ac24_`: date bounds against `today`; batch-1 maximum `updated_at` at least 30 days before `today`; batch-2 values within the 7 days before `today`; batch-2 minimum `updated_at` > batch-1 maximum. |
| S01-AC-25 | `-k s01_ac25_`: two subprocess runs with `PYTHONHASHSEED=1` and `=2` give equal SHA-256 per artifact; a run with seed 43 differs. Manual: run `hcs synth --seed 42` into two temp dirs and compare `shasum -a 256` of every artifact. |
| S01-AC-26 | `-k s01_ac26_`: batch-2 tables equal batch-1 tables with the listed changes applied; per tenant the `batch_changes` counts meet Contracts "Batch-2 changes"; running batch 2 directly equals running batch 1 then batch 2. |
| S01-AC-27 | `-k s01_ac27_`: column-by-column comparison of each `resaved` and `noncontracted_only` row with its batch-1 version. |
| S01-AC-28 | `-k s01_ac28_`: shrunk note lengths across batches; at least one long document per free-text source. |
| S01-AC-29 | `-k s01_ac29_`: no `expected_doc_ids` row and no contact differs between batches. |
| S01-AC-30 | `-k s01_ac30_`: an injected invariant failure and an unwritable directory each exit 1 with the cause named, and the previous artifact set is unchanged byte for byte. |
| S01-AC-31 | `-k s01_ac31_`: the generator runs under the hermetic socket block with the fake provider env; a pre-existing unrelated file in the data dir is unchanged; the set of files written equals the Contracts list. `uv run lint-imports` passes ARCH-07a/b. |
| S01-AC-32 | `-k s01_ac32_`: manifest counts equal counts read from the tables; `planted_digest` recomputed from `planted_cases` matches. |
| S01-AC-33 | `-k s01_ac33_`: for every planted query, lower-case its words and check that no run of 6 consecutive words occurs in the lower-cased text of any warehouse row (all text-bearing columns and `crm_activity` payload text, both batches); every `descriptive` query contains its case's attribute terms. |
| S01-AC-34 | `-k s01_ac34_`: for every planted case, each `expected_doc_ids` row resolves to a contact with exactly one `agent_ids` entry equal to the row's `agent_id` (for `possible_new_lead`, the row's `agent_id` is an agent of the tenant); no `adversarial_rows` doc id with kind `cross_agent_note` appears in any `expected_doc_ids`; every user in `visible_to_user_ids` has the `agent_id` of each expected doc row of the contacts it can see in its `visible_agent_ids`. |
| S01-AC-35 | `-k s01_ac35_`: per tenant exactly 6 `descriptive` cases with variant `shared_place`; each `place_id` is a street entry used by no case outside the variant; recompute the contacts whose linked documents match the full combination: exactly the target; the target has one agent and appears in no other case's expected ids; timeframe evidence dates inside the window; the query names the street, carries the attribute terms and no name token. |
| S01-AC-36 | `-k s01_ac36_`: for every `shared_place` case, recompute from the tables and the gazetteer (system geohash) the other contacts whose linked documents name the street: at least 3, including the missing-feature and the other-type-or-intent patterns; at least one neighbouring-street distractor with equal geohash5 and different geohash6; each distractor row's `agent_id` is in that distractor's `agent_ids`; no distractor is an expected contact of a case outside the variant. |
| S01-AC-37 | `-k s01_ac37_`: against reference data recorded from the generator before Decision S01-Q14 at seed 42 and `HCS_TODAY=2026-06-01` for both batches (per-artifact SHA-256 of the contacts file, gazetteer and `users.json`; per-row digests of every table; canonical JSON of every planted case and every other manifest entry), every artifact other than the tables and the manifest is byte-identical, every row not overwritten is identical, every overwritten row was a free background row and kept its key, `tenant_id` and window, `row_counts` are equal, and the manifest differs only by the added `shared_place` entries and `planted_digest`. |
| S01-AC-38 | `-k s01_ac38_`: a generation forced to lack free background rows, and one whose gazetteer offers no qualifying neighbouring street, each exit 1 naming the invariant, and the previous artifact set is unchanged byte for byte. |
