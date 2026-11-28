# ADR-007: Model substitution (OpenAI via LangChain, deterministic fakes by default)

- Status: Accepted
- Date: 2026-11-28
- Related: DESIGN.md §5 "Model substitution", BLUEPRINT D4, D14, A.1-A.3; P5, P7, TEST-01

## Context
`gpt-35-turbo` and `text-embedding-ada-002` (DESIGN baseline) are retired or superseded. Newer
embedding models are cheaper and support reduced dimensions. Tests must be offline and stable.

## Decision
- Providers sit behind async `ChatModel` and `Embedder` ports. `HCS_MODEL_PROVIDER=fake|openai`,
  default `fake`.
- **openai**: LangChain `ChatOpenAI(model=HCS_CHAT_MODEL)`, a current small function-calling
  model confirmed at P00; `with_structured_output(<json-schema dict>, method="function_calling")`
  returns a raw dict (validation is the domain's job, AC-4). `temperature=0` only if accepted.
  `OpenAIEmbeddings(model="text-embedding-3-small", dimensions=HCS_EMBED_DIMS)`, default 512;
  batches of 16, exponential backoff on 429.
- **fake**: `HashingEmbedder` (blake2b signed feature hashing of word unigrams + char 3-grams,
  L2-normalised, no synonym map tuned to the golden set) and `HeuristicChatModel` (gazetteer,
  vocab and a fixed relative-date table against injected `today`; scriptable per input for
  adversarial tests). Used in all tests and as the default provider.
- Parse timeout `HCS_PARSE_TIMEOUT_MS`: 200 ms for fake, about 1500 ms for openai (D4).
- One database per provider, `hcs_fake` and `hcs_openai` (D14). Ingest refuses to run when the
  vector index `numDimensions` differs from `HCS_EMBED_DIMS`.
- `embedding_model` (model and dimensions) is stored on every chunk.

## Consequences
- Hermetic tests never import openai; `conftest.py` forces `fake` and removes `OPENAI_API_KEY`.
- Eval reports name provider and model; fake results are not claimed as OpenAI quality (P7).
- Vectors from different providers never mix in one index.
- A model change follows DESIGN §7.5: new vector field and index, re-embed, switch reads.
