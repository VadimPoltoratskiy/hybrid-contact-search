# ARCH-REVIEW-00 (code-review)

**Scope:** BASE_SHA `f50ed35dafa692b25e0ed307fc6eec6a1f8fbc25`. `git diff --name-only` is empty, so the scope is the untracked files from `git ls-files --others --exclude-standard`. `verifications/ARCH-REVIEW-P00.md` and `verifications/VERIFICATION-P00.md` are orchestrator outputs, not P00 code, so they were left out. Every other untracked file falls inside the P00 owned paths in `plans/PLAN-00-foundation.md`:
- **Root files:** `pyproject.toml`, `uv.lock`, `.python-version`, `docker-compose.yml`, `Makefile`, `README.md`, `.env.example`.
- **Source:** `src/contact_search/{cli,config,ports}.py`, the domain modules `models`, `contracts`, `vocab`, `geohash` and `normalize`, the adapters `openai_models`, `fake_models`, `gazetteer` and `mongo/client`, `bootstrap/common.py`, and the empty package skeleton files.
- **Tests:** `tests/conftest.py`, the skeleton `__init__.py` files, `tests/unit/foundation/**` and `tests/integration/test_atlas_capabilities.py`.

No path falls outside the owned paths, and `src/contact_search/api/static/` does not exist.

## Step 1: contracts

`uv run lint-imports --no-cache` printed `Contracts: 10 kept, 0 broken.`
- ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08 are all KEPT.
- There are only two warnings, both on ARCH-03a. They are the expected unmatched ignores `ingestion.chunking -> langchain_text_splitters` and `ingestion.extract -> pyarrow`. Those modules belong to P02a, and `unmatched_ignore_imports_alerting = "warn"` covers this case.
- The contracts in `pyproject.toml` match python-architecture section 6.1. The one addition is `tiktoken` on ARCH-01 and ARCH-02, which tightens the rules. No extra `ignore_imports` were added.

## Step 2: grep recipes and reads

### SEC-P2 (scope)
- No `SecurityScope(` is constructed anywhere in `src`.
- No `scope` parameter is optional or has a default.
- In `ports.py:104-116`, all four `SearchStore` methods take `scope: SecurityScope` as the first argument, with no default.
- `SecurityScope` is `_Frozen`, which means `frozen=True, extra="forbid"`.

### SEC-P3 (LLM output)
- `ChatModel` methods return `object`.
- `with_structured_output(` appears only in `adapters/openai_models.py:196-204`. It is called with closed JSON-schema dicts and `method="function_calling"`.
- `_structured_result` returns the parsed dict, the raw argument string, or `None`, without changing it.
- The function schemas in `domain/contracts.py` have no tenant, agent, scope, contact or coordinate properties.
- The prompts are fixed system templates. User and warehouse text is passed through `json.dumps` inside tag delimiters.

### TEST-01 (hermetic tests)
- No `openai` or `langchain_openai` import exists in `tests/unit` or `tests/fakes`.
- `addopts` includes `--disable-socket --allow-unix-socket`.
- The conftest gives integration and eval items only `allow_hosts(["127.0.0.1", "::1"])`, never `enable_socket`.
- The conftest deletes `OPENAI_API_KEY` and the LangSmith/LangChain variables, and forces `HCS_MODEL_PROVIDER=fake`.
- No unit test uses `MongoClient`.
- The integration test sets `pytestmark = [pytest.mark.integration, ...]`. Its `asyncio.sleep` calls are inside bounded polling loops, not fixed waits for mongot.

### P1-LEX
Not applicable yet, because `query/service.py` belongs to P04a. In `bootstrap/common.py`, the OpenAI adapters are imported only inside the `model_provider == "openai"` branches.

### ARCH-01/02 imports (read by hand)
- The `domain/*` modules import only stdlib, `pydantic` and `contact_search.domain`.
- `ports.py` imports only stdlib and `domain.models`.
- `datetime.now(UTC)` appears only in `bootstrap/common.py:72` (`resolve_today`).
- The built-in `hash(` is not used. The fake embedder uses `hashlib.blake2b`.

### ARCH-06 (config and bootstrap)
- `Settings` uses `env_prefix="HCS_"` and `env_file=None`, and is built only inside `load_settings`.
- `cli.py` imports nothing from `contact_search`. It dispatches through `importlib` by module name.
- Every package `__init__.py` is 0 bytes.

### SEC-INJ (Mongo operator injection)
- None of `$where`, `$function`, `$accumulator` or `$expr` appears.
- The only pipelines are in `adapters/mongo/client.py::count_searchable`. They use fixed paths with a `tenant_id` value supplied by the server, and the limit is capped at 10000.
- The regexes built from input use `re.escape` or bounded quantifiers on capped text.

### SEC-SECRET
- No key patterns appear in `src` or `tests`. The test key is the synthetic `"sk-test" + "x" * 24`.
- `.env` is ignored (`.gitignore:2`).
- `.env.example` leaves `OPENAI_API_KEY=` empty.
- The Mongo URI and the API key are both `SecretStr`.

### SEC-LEAK (error messages)
- `AtlasUnavailable`, `ConfigError`, `TokenRegistryError` and `GazetteerFileError` include no URI, token or file content.
- The OpenAI adapters turn `openai.APIError` into a generic `ModelError` with `from None`.

### A02/A03 (configuration and dependencies)
- `docker-compose.yml` binds atlas-local to `127.0.0.1:27017` and pins `mongodb-atlas-local:8.0.38` by tag and digest.
- No `0.0.0.0` appears anywhere.
- All dependencies are exact `==` pins. Faker, tiktoken and langchain-mongodb are not declared.

### Collection
`uv run pytest --collect-only -q -p no:cacheprovider` collects 176 tests.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| (none) | | | | | | |

## Verdict
PASS: no violations.
- **Mode:** code-review.
- **Files:** the P00 owned paths, meaning all untracked files since f50ed35 except the orchestrator's `verifications/*` outputs.
- **Rule IDs covered:**
  - ARCH-01..08: lint-imports, 10 of 10 kept.
  - TEST-01, SEC-P2 and SEC-P3.
  - SEC-UI: no UI files exist yet.
  - P1-LEX: no query service exists yet.
  - SEC-INJ, SEC-SECRET, SEC-LEAK, and A02/A03 configuration and dependency pinning.
