# ADR-012: Direct pymongo aggregation; LangChain only for models and splitter

- Status: Accepted
- Date: 2026-11-28
- Related: BLUEPRINT D3, D5, D6, D11; P2, SEC-P2; AC-3, AC-6, AC-7; ADR-003

## Context
LangChain's MongoDB vector store wraps `$vectorSearch` and hides how filters are built. P2
requires the security filter on every retriever, visible in code. DESIGN B4 groups chunks with
`$unwind/$group`, which drops unlinked chunks and cannot apply the link-confidence rule.

## Decision
- Build `$search` and `$vectorSearch` pipelines in `adapters/mongo/pipelines.py` and run them
  with pymongo's `AsyncMongoClient` (pymongo >= 4.13). No `langchain-mongodb`.
- `SecurityScope` is a required argument on every `SearchStore` method (SEC-P2). In `$search`
  it goes into `compound.filter` as `equals`/`in` on token fields, never as `$match` after the
  stage; in `$vectorSearch` it is AND-ed into `filter`.
- LangChain is used only for `ChatOpenAI`, `OpenAIEmbeddings` and the text splitter
  (character-based, 1600 chars ~ 400 tokens, 200 overlap; no tiktoken, D11).
- Grouping chunks into contacts and RRF run in pure Python in `domain/fusion.py` (D5): top-3
  evidence per contact, unlinked chunks returned as possible new leads, and a link below
  `HCS_LINK_CONFIDENCE_MIN` never the only reason a contact appears.
- Semantic contact IDs are re-hydrated through `contacts` with the security filter (D6).

## Consequences
- More code owned, but pipelines are plain dicts that unit tests can inspect.
- Fusion and grouping are tested hermetically; `$rankFusion` can replace RRF later.
- No `EnsembleRetriever`; the same RRF formula is implemented directly.
