# Build report: Hybrid Lexical + Semantic Contact Search

This report covers how this repository was built and changed between 2026-11-28 and
2026-12-01: what was built, the method, every later change with its cause and result, and the
limits of the evidence. The design it implements is in
[`docs/design/DESIGN.md`](docs/design/DESIGN.md), and the approved implementation blueprint is in
[`docs/design/BLUEPRINT.md`](docs/design/BLUEPRINT.md).

## 1. What the project is

A working Python implementation of the "Hybrid Lexical & Semantic Lead Search" design study. It
finds CRM contacts by what an agent remembers (a street, a house, a conversation), not only by
name. It runs next to a lexical search and explains every semantic match with evidence passages.

- **Stack:**
  - Python 3.13 with uv;
  - FastAPI;
  - MongoDB Atlas Search and Atlas Vector Search, run locally with the `mongodb/mongodb-atlas-local` Docker image;
  - LangChain for the OpenAI chat and embedding models;
  - a static HTML and vanilla JavaScript UI.
- **Swapped in for the design's cloud services**, each recorded as an ADR in [`docs/adr/`](docs/adr/):
  - local Parquet files instead of BigQuery;
  - an offline gazetteer (a place-name list) instead of Azure Maps;
  - an `hcs` CLI instead of Azure Data Factory.
- **Model providers:**
  - Live runs use `gpt-4.1-mini` and `text-embedding-3-small` at 512 dimensions.
  - Every test uses deterministic offline fakes (`HashingEmbedder`, `HeuristicChatModel`).
  - Tests never touch the network.
- **Size:** about 18,000 lines of source in 85 files and 31,000 lines of tests in 123 files.
  There are 6 specs, 13 plans, 15 ADRs and 49 verification reports.

## 2. Development method: spec-driven development

The project uses a spec-driven development (SDD) toolchain defined in [`.claude/`](.claude/):

- **Agents**, in [`.claude/agents/`](.claude/agents/): `spec-creator`, `implementation-planner`, `implementer`,
  `plan-verifier` and `architecture-reviewer` (read-only, and also responsible for security
  review). There is also a `researcher` agent for fact-checking.
- **Skills**, in [`.claude/skills/`](.claude/skills/): `python-architecture` (layer map and rule IDs),
  `mongodb-atlas-search`, `langchain-openai-adapters`, `security`, `mermaid-diagram` and
  `engineering-insights`.
- **Command:** `/implement` runs one plan through the implementer waves and the quality gate.
- **Project documents:**
  - [`CLAUDE.md`](CLAUDE.md);
  - [`docs/constitution.md`](docs/constitution.md): principles P1–P7, each with the check that enforces it;
  - [`docs/adr/`](docs/adr/);
  - [`docs/INSIGHTS.md`](docs/INSIGHTS.md): learnings recorded during the build.
- **Architecture rules:**
  - import-linter enforces ARCH-01 to ARCH-08 on every gate: a pure domain layer, ports, an application layer (ingestion and query), adapters, the API layer, and a composition root (`bootstrap/`) that is the only place wiring them together.
  - The security rules are checked by test or by grep:
    - SEC-P2: the security scope always comes from the auth context;
    - SEC-P3: model output is always validated before use;
    - SEC-UI: no HTML injection in the UI.

Every change went through the same pipeline:

```mermaid
flowchart LR
  S[Spec<br/>EARS criteria] --> P[Plan<br/>owned paths, AC to test]
  P --> R[Plan review]
  R --> I[Implementers<br/>parallel on disjoint paths]
  I --> V[plan-verifier]
  I --> A[architecture-reviewer]
  V --> F{Fix loop<br/>max 3 rounds}
  A --> F
  F --> E[Evaluation<br/>fake + live OpenAI]
  E --> C[Gated commit]
```

Specs are in [`specs/`](specs/), plans in [`plans/`](plans/), and verification and architecture
review reports in [`verifications/`](verifications/).

## 3. Initial build (2026-11-29)

- **Specs:** six, SPEC-01 to SPEC-06, covering synthetic data, ingestion, store and indexes,
  query API, evaluation and UI. They raised 50 clarification items. The proposed defaults were
  accepted, and three were explicit owner decisions:
  - a chunk is visible only to the owner of its source row;
  - the release gate requires all three metrics (recall@10, MRR, nDCG@10);
  - the search log stores query text only for descriptive searches.
- **Plans:** seven, covering 72 tasks, with every acceptance criterion mapped to a test.
- **Implementation waves:**
  - **P00 foundation**, including an Atlas capability test. It found that atlas-local can't update a vector index in place, which led to a drop-and-recreate decision (ADR-008).
  - **Wave 1:** synthetic data (P01), offline ingestion (P02a), the offline query API (P04a), and store and indexes (P03).
  - **Wave 2:** ingestion against MongoDB (P02b), MongoDB search (P04b), and the UI (P06).
  - **Wave 3:** evaluation (P05).
- **What the system does**, each item checked by the gate:
  - **Ingestion** is incremental and idempotent:
    - the first run dead-letters exactly the planted bad rows (AC-12);
    - a second run upserts nothing (AC-11);
    - retrying the same window reproduces the same chunk digest (AC-10).
  - **Routing:** name, email and phone searches never call a model (AC-1).
  - **Feature flag:** turning the semantic flag off gives exactly the lexical results (AC-13).
  - **Security:** zero access-control violations in more than 1,000 cross-tenant and restricted-agent probes (AC-3).

## 4. Improvements after the initial build (2026-11-29 to 2026-11-30)

Each change below went through its own spec amendment, plan, gate and evaluation on both the fake
and the live OpenAI provider.

| # | Change | Cause found | Result |
|---|---|---|---|
| 1 | Fusion: a constant-score geo list is a set, not a ranking ([ADR-003](docs/adr/ADR-003-application-side-rrf.md) amendment) | The geo part of lexical search scores every match 1.0, so its "ranking" was contact-ID order | Descriptive hybrid MRR: fake 0.60 → 0.91, OpenAI 0.55 → 0.89 |
| 2 | Rule-first place detection in ingestion + honest fake extractor ([ADR-004](docs/adr/ADR-004-rule-first-extraction.md), [ADR-007](docs/adr/ADR-007-model-substitution.md)) | OpenAI doesn't extract bare street names, so 19 chunks lost their location; the fake extractor had been reading the gazetteer | New leads found with OpenAI: 0/6 → 6/6 |
| 3 | Tiered relaxation ([ADR-013](docs/adr/ADR-013-tiered-relaxation.md)) | Each relaxation step replaced the earlier, stricter results | H-007 back to rank 1. A refinement (R2) was rejected against criteria fixed in advance, and R1 was kept |
| 4 | Query-side gazetteer fallback ([ADR-009](docs/adr/ADR-009-offline-gazetteer.md) amendment) | `gpt-4.1-mini` missed "Hollowmere" as a location in about 40% of parses, and the miss stuck in the parse cache | Location resolved in 160/160 live runs |
| 5 | Startup warm-up + location-aware degraded response ([ADR-014](docs/adr/ADR-014-parse-timeout-resilience.md)) | The first model call took 2.2 s, beyond the 1.5 s parse limit, and a degraded search returned nothing useful | First requests not degraded (0/3 vs 1/3); degraded location-only queries found 16/16 |
| 6 | Harder "shared_place" descriptive test cases (SPEC-01, SPEC-05) | The test data planted each descriptive case on a street no other record mentions, which flattered every score | 12 new cases; honest hybrid MRR 0.86 fake / 0.71 OpenAI |
| 7 | Model-free chunk lookup in degraded mode ([ADR-015](docs/adr/ADR-015-degraded-chunk-lookup.md)) | Degraded search looked up contacts by home address, while the evidence lives in chunks at the place | Degraded descriptive recall@10 0.09 → 1.0, MRR 0.65, with evidence passages |
| 8 | Commit gate moved to a git pre-commit hook ([`.githooks/pre-commit`](.githooks/pre-commit)) | The Claude PreToolUse hook didn't run for commits made by workflow subagents, so a failing test got committed | Verified: a fresh worktree blocks a failing test at the pytest step |
| 9 | Atlas index edge cases after a database drop ([ADR-008](docs/adr/ADR-008-local-atlas.md) amendments, SPEC-03) | mongot briefly lists a dropped index as READY under its old id (a "ghost"), and can leave a stuck `DOES_NOT_EXIST` entry | 30/30 drop-then-apply runs succeed; a live index is never dropped |

Notes on the more technical items:

- **#1 Fusion.**
  - For a query with content beyond the place, the geo list is ignored, because vector search already pre-filters by geohash.
  - For a place-only query, every member of the geo list gets lexical rank 1, and semantic search orders them.
  - The rule was chosen offline using a development/held-out tenant split, then confirmed out of sample on live OpenAI data.
- **#3 Tiered relaxation.** Hits from stricter filter steps rank ahead of hits first seen at a looser step. It costs about 0.03–0.06 MRR on location-only queries. A paired offline replay of the alternative (R2), on the same captured hits, failed a criterion fixed in advance by one row.
- **#7 Degraded chunk lookup.**
  - A plain scoped filter on chunks at the place.
  - Ranked by rule-recognised features, property type and intent, then recency.
  - Backed by four new chunk indexes.
  - Added latency is within measurement noise.
- **#9 Ghost detection.** The search-index listing can't tell a ghost from a live index. Only the explain output does: it includes `metadata.lucene` only when mongot really serves the index. So `hcs indexes apply` now runs a read-only explain probe before it reports "unchanged" or "ready". A stuck stale entry is dropped only after four checks (stale status, same id, grace period, failing probe).

Before-and-after numbers for every change are in
[`verifications/EVAL-REPORT.md`](verifications/EVAL-REPORT.md) and
[`verifications/E2E-REPORT.md`](verifications/E2E-REPORT.md).

## 5. Limits of the evidence

- **Choices made on visible data.** Several fixes (fusion, tiering) were chosen while looking at
  results from the same golden queries. Mitigations:
  - tenant `brk_001` was used for development and `brk_002` held out;
  - acceptance criteria were fixed before measuring;
  - the live OpenAI run served as the out-of-sample check.
- **Built-in recall on the original cases.** The original descriptive cases are unique by
  construction, so recall@10 of 1.0 on them says little. The meaningful numbers are MRR, the
  shared_place slice, and how often the target ranks first.
- **Single live runs.** Live OpenAI numbers come from single runs. Parse timeouts add noise (a
  few rows degrade in each run).
- **A path tested only offline.** The guarded drop for a stuck Atlas index entry is covered only
  by offline tests. The stuck state couldn't be reproduced again on real Atlas.

## 6. Known open items

- **The fake is optimistic on queries.** The fake query parser uses the gazetteer, so offline
  query-side numbers are more optimistic than live OpenAI.
- **Parse timeouts are still possible.** The first request takes about 1.4–1.5 s against the
  1.5 s parse limit. Raising `HCS_PARSE_TIMEOUT_MS` is a product decision that hasn't been taken.
- **Minor bug:** stopping `hcs serve` with Ctrl-C prints a traceback when the database client closes.

## 7. Running it

```sh
make hooks                      # once per clone: enable the git pre-commit gate
docker compose up -d --wait     # local MongoDB Atlas (Search + Vector Search)
uv sync
make e2e                        # full verification sequence with the offline fake provider
```

A live run needs `OPENAI_API_KEY` in `.env` (see [`.env.example`](.env.example)), with
`HCS_MODEL_PROVIDER=openai` and `HCS_DB=hcs_openai`. All commands are listed in [`CLAUDE.md`](CLAUDE.md).
