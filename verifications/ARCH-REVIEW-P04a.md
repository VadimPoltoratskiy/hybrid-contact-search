# ARCH-REVIEW SPEC-04 (phase P04a, code-review)

**Mode:** code-review, read-only. **BASE_SHA:** `1ca2c78e4c6cd0587a0be317351404ba254ddab4`.

**Scope:** I took the files changed since BASE_SHA plus the untracked files, and kept the 45 that fall inside the P04a owned paths in `plans/PLAN-SPEC-04.md`:

- **Domain:** `src/contact_search/domain/{filters,router,security,fusion,relaxation}.py`
- **Query:** `src/contact_search/query/{parse_cache,semantic,service,explain,feedback}.py`
- **API:** `src/contact_search/api/{app,auth,schemas,routes}.py`
- **Test fakes:** `tests/fakes/search/{__init__,app,geocoder,models,scenario,stores}.py`
- **Unit tests:** `tests/unit/api/*` (conftest plus 6 test files) and `tests/unit/query/*` (18 test files)

## Step 1: contracts

`uv run lint-imports --no-cache` reported: `Contracts: 10 kept, 0 broken.` That covers ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08.

## Step 2: invariants checked

- **SEC-P2: the scope comes from auth only and is required everywhere.**
  - Nothing outside `domain/security.py` calls `SecurityScope(...)`. `scope_from_auth` builds the scope from `ctx.tenant_id` and `ctx.visible_agent_ids` only.
  - No scope parameter is optional or defaults to `None`.
  - No `tenant_id` or `agent_ids` value is read from parsed or LLM output.
  - Every store call in `query/service.py`, `query/semantic.py` and `query/explain.py` passes the scope built from the `AuthContext`.
  - An empty scope fails closed before any store or model call (`service.py:193`, `explain.py:65`).
  - Explain follows D6. It checks that the search record belongs to the caller (`user_id` and `tenant_id`, `explain.py:53`), keeps only chunk ids that were evidence for that contact in that search, hydrates the contact under the scope, re-fetches the chunks by id under the scope, and keeps only chunks still linked at or above `link_confidence_min`.
  - Semantic contacts are hydrated under the scope (`semantic.py:241`), and `semantic_ranking` ranks only hydrated contacts.
- **SEC-P3: LLM and embedder output is validated before use.**
  - `parse_query` output goes straight into `validate_parsed_query` (`semantic.py:138-143`).
  - `explain` output goes through `validate_explanation` (`explain.py:102`).
  - The embedder vector goes through `validate_query_vector` (`semantic.py:209`).
  - Validators take `object` and rebuild closed domain models field by field. Unknown keys, including any scope keys, become drops.
- **P1-LEX: lexical routes make no model call.**
  - The name, email and phone classes, flag-off mode and eval `lexical` mode all branch to `_baseline` (`service.py:206-213`). `_baseline` awaits only `store.lexical_search`.
  - The spy tests `test_ac01_name_email_phone_typo_no_model_no_vector[...]` and `test_ac13_flag_off_equals_baseline[...]` are collected.
- **SEC-INJ: no operator injection from request JSON.**
  - Request models use `extra="forbid", strict=True` with `StrictStr` fields. `chunk_ids` holds 1 to 3 items, and the event `type` is a `Literal`.
  - The grep found no `dict[str, Any]` in request models and no `$where`, `$function`, `$accumulator` or `$expr` in the P04a files.
  - The body is validated with `model_validate_json` only after authentication.
- **SEC-LEAK: no error detail reaches the client.**
  - Every error response is a fixed `{"detail": ...}` for its status, including 422, which uses `errors(include_input=False)` and never echoes the input.
  - Store errors and unhandled errors are logged by type only.
  - There are no `str(e)`, traceback or `format_exc` calls in `api/`, and the docs and OpenAPI endpoints are disabled.
  - The query length is checked against `query_max_len` before normalisation and before any work.
- **SEC-SECRET:** no API keys or `OPENAI_API_KEY` literals in `src` or `tests`.
- **TEST-01: unit tests stay offline.**
  - No top-level `openai` or `langchain_openai` import in `tests/unit` or `tests/fakes`.
  - `test_prompts.py` replaces both modules with stubs through `monkeypatch.setitem(sys.modules, ...)`, and the adapter imports them lazily.
  - The httpx tests use `ASGITransport`, which opens no socket.
  - No `MongoClient` appears in unit tests.
  - `InMemorySearchStore` applies tenant equality and agent intersection on every method.

## Findings

None.

## Verdict
PASS: no violations. Checked: code-review mode on the 45 P04a in-scope files listed above, against rules ARCH-01..08, SEC-P2, SEC-P3, P1-LEX, TEST-01, SEC-INJ, SEC-SECRET and SEC-LEAK. SEC-UI was not checked because no static UI files are in P04a's scope.
