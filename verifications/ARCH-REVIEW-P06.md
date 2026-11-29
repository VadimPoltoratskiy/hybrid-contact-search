# ARCH-REVIEW-SPEC-06 (code-review, phase P06)

**Base:** `10ddf2225df67a4e20ccf3ab3716ba25c82e9534`

## Scope

I took the changed and untracked files since BASE_SHA and kept the ones that fall inside P06's owned paths (`PLAN-SPEC-06.md`):

- `src/contact_search/api/static/index.html` (new)
- `src/contact_search/api/static/styles.css` (new)
- `src/contact_search/api/static/app.js` (new)
- `tests/unit/api/test_static.py` (new)

The other changed files belong to the concurrent wave-2 phases and are not part of this review:
- P04b: `adapters/mongo/{pipelines,search_store,search_log}.py`, `bootstrap/api.py` and `tests/unit/adapters/**`.
- P02b: `bootstrap/ingest.py` and `tests/integration/test_ingestion_idempotency.py`.

`api/static/` holds no `__init__.py` (R0-2).

## Step 1: contracts

`uv run lint-imports --no-cache`: **10 kept, 0 broken.** The kept contracts are ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08. The static files import nothing, so ARCH-05 is unaffected.

## Step 2: checks

**SEC-UI**
- The python-architecture 6.3 grep (`innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function|setTimeout\(["']`) on `api/static` prints nothing.
- The `index.html` grep for `\son[a-z]+\s*=|<script>|javascript:` prints nothing.
- In `app.js`, every server or operator string is written with `textContent` through `withText` or `untrustedSpan`. This covers names, passages, `source`, `query_class`, unknown relaxation values, `contact_id` and the explain `text`.
- `className` is only ever set to constant literals. Element ids for `aria-controls` come from a local counter (`"explain-panel-" + String(panelCounter)`).
- No data reaches `href`, `src` or `style`, and there is no `.style` access.
- Labels are looked up through `Map` (`SOURCE_LABELS`, `RELAXATION_TEXT`), so `__proto__` or `constructor` keys cannot cause trouble.

**Token handling (security skill, SEC-UI section)**
- The token is kept in memory and in `sessionStorage` only, with every access wrapped in `try/catch`.
- It is sent only in the `Authorization` header, and there is exactly one `fetch(` call, inside `apiPost`.
- Inputs have no `name=` attribute, so a submit without the script cannot put the token in a URL.
- There is no `console.*`, and nothing reads `res.text()`, `statusText`, `err.message` or `err.stack`.

**SEC-P2 / request scope**
- The two request bodies are exactly `{query: q}` and `{contact_id, chunk_ids}`.
- The page sends no `tenant_id`, `agent_ids`, `user_id`, `role` or `scope` member.
- The explain request sends ids only, never passage text (D6).
- Returned citations are intersected with the page's own chip ids (`entry.chunkIds.indexOf`).

**Path injection**
- `isUsableSearchId` rejects `""`, `"."` and `".."`.
- `explainUrl` is the only use of `encodeURIComponent`, and it only ever receives a `search_id` that passed that guard.

**P5 / P1**
- Explain runs only on a button click: no prefetch on render, hover or focus.
- A degraded response renders the lexical results without needing any semantic field.

**TEST-01**
- `test_static.py` has no `openai` or `langchain_openai` import.
- The HTTP tests use P04a's `api_client` fixture (`tests/unit/api/conftest.py:18`), which is an in-process `TestClient`, so no TCP is used.
- The other tests use the stdlib parsers only.

**SEC-SECRET**
- No key, token or credential pattern appears in the four in-scope files.

**AC test presence**
- `uv run pytest --collect-only` collects 42 tests in `test_static.py`.
- The per-K loop finds at least one `test_s06_acK_` test for every K from 1 to 28 (nothing missing).

**Not applicable to this phase:** SEC-INJ and SEC-LEAK (this phase changes no API schemas or handlers), SEC-P3 (no LLM validation path) and P1-LEX (no `query/service.py` change).

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| none | | | | | | |

## Verdict
PASS: no violations. Checked: code-review of P06 (`api/static/index.html`, `api/static/styles.css`, `api/static/app.js`, `tests/unit/api/test_static.py`) against ARCH-01..08 (lint-imports), SEC-UI, SEC-P2 (request members), TEST-01, SEC-SECRET, path-injection on `explainUrl`, P1/P5, and S06-AC-1..28 test presence.
