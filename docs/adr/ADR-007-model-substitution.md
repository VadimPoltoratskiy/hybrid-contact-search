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

## Verified at P00 (2026-11-29)
- Pins (`pyproject.toml`, `uv.lock`): `langchain-core==1.8.0`, `langchain-openai==1.8.0`,
  `langchain-text-splitters==1.1.3`; transitive `openai` 3.60.0, `tiktoken` 0.14.0.
- Chat model default: `HCS_CHAT_MODEL=gpt-4.1-mini` (`config.py` `chat_model`, `.env.example`).
  Kept as planned but **not yet confirmed against the live API** (P00 is offline); confirm on
  the optional live run and amend this section. `temperature=0` is sent unless the model name
  starts with `o1`, `o3`, `o4` or `gpt-5` (`_supports_temperature` in
  `adapters/openai_models.py`).
- Embeddings default unchanged: `text-embedding-3-small`, `HCS_EMBED_DIMS=512`. Parse timeouts
  200 ms (fake) and 1500 ms (openai), as decided.
- `with_structured_output(dict, method="function_calling", include_raw=True)` returns
  `{"raw", "parsed", "parsing_error"}`. `parsed` is a plain dict that keeps extra keys, so
  domain validation must drop or reject them. With no tool call, `parsed` and `parsing_error`
  are both `None`. With malformed arguments, `parsed` is `None` and the raw string is in
  `raw.invalid_tool_calls[0]["args"]`. It binds exactly one tool with a forced `tool_choice` and
  `parallel_tool_calls=False`. Verified offline through a `ChatOpenAI` subclass.
- Errors: chat raises LangChain's `OpenAIConnectionError` (a subclass of
  `openai.APIConnectionError`), and embeddings raise `openai.APIConnectionError` directly.
  Catching `openai.APIError` in the adapter covers both.
- `import langchain_openai` loads the `tiktoken` module, but no BPE download happens while
  `check_embedding_ctx_length=False`. The fake container and the import of
  `contact_search.adapters.openai_models` load none of `langchain_openai`, `openai` or
  `tiktoken` (asserted by tests).

## Amendment 2026-11-29: honest fake extractor
User-approved (option 3 of the 2026-11-29 investigation). Spec: SPEC-02 S02-AC-40, decision
S02-Q16; companion to the ADR-004 amendment of the same date.

- **Problem.** `HeuristicChatModel.extract_signals` scanned the gazetteer and reported bare
  street names as `addresses`. No real model has the synthetic gazetteer, and `gpt-4.1-mini`
  reports only full postal addresses. The fake therefore had knowledge the real provider lacks,
  which hid the missing rule-side street detection offline (19 null-geo chunks and 8 eval misses
  under OpenAI; evidence in the ADR-004 amendment).
- **Decision.** The fake's extraction no longer consults the gazetteer. Its `addresses` come
  only from a generic postal-address pattern: a house number, capitalised street words and a
  street-type suffix (Street, Drive, Lane, Road, Avenue, Court, Way, Place, Boulevard and their
  abbreviations), as a real model reporting postal addresses would. Place detection from bare
  names now lives in the rules (ADR-004 amendment), the same for both providers.
  `HeuristicChatModel.parse_query` is unchanged: query-side place detection is out of scope.
- **Consequences.** Fake eval numbers may drop. That is the honest result and is not tuned away
  (P7). Fake and OpenAI results move closer for location-only and possible-new-lead cases. The
  existing `hcs_fake` database must be rebuilt from scratch for the change to show, because
  content hashes ignore pipeline logic (ADR-004 amendment). Open refinement (SPEC-02 S02-Q18):
  without the gazetteer, the fake's person-name heuristic may report a street name as a name.
