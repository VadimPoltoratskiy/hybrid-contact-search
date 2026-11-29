# ARCH-REVIEW P02a (code-review)

**Scope:** BASE_SHA `1ca2c78e4c6cd0587a0be317351404ba254ddab4`. There are no changes to tracked files (`git diff --name-only` is empty). Every change is an untracked file. Of those, the ones inside P02a's owned paths (`plans/PLAN-SPEC-02.md`, lines 41-53) are:

- `src/contact_search/domain/{hashing,rules,extraction,entity_resolution}.py`
- `src/contact_search/ingestion/{extract,normalise,chunking,pipeline}.py` (P00's `__init__.py` is unchanged and empty)
- `tests/fakes/ingest.py`
- `tests/unit/ingestion/**`: `conftest.py`, `_determinism_run.py` and 11 `test_*.py` modules

Files owned by P01, P03 and P04a were not reviewed.

## Step 1: contracts

`uv run lint-imports --no-cache` reported **10 kept, 0 broken**. `ARCH-03a` was kept with its 2 ignored imports, and both are the allowed exceptions.

## Step 2: checks

| Rule | Check | Result |
|---|---|---|
| ARCH-01 | Imports in the four domain modules | Only stdlib, `contact_search.domain.*` and `rapidfuzz.distance.JaroWinkler` (`entity_resolution.py:12`). Clean. |
| ARCH-03 | Imports in the ingestion modules | Only stdlib, `domain`, `ports` and sibling `ingestion` modules. The one `pyarrow` import is in `extract.py:15-16` and the one `langchain_text_splitters` import is in `chunking.py:13`, both allowed. Clean. |
| Clock/env discipline | grep for `date.today()`, `datetime.now()`, `os.environ`, `os.getenv` in the P02a source files | No hits. |
| Determinism | grep for `hash(` | No hits. |
| SEC-P3 | The single `extract_signals` call site (`pipeline.py:418`) | Its result goes straight into `extraction.validate_signals(raw, doc_id=...)` (`pipeline.py:425`). A non-dict output raises `MalformedOutput`, which is dead-lettered as `llm_malformed_output`. Unknown keys are recorded through `_field_name`, which replaces any unknown LLM key with a placeholder name, so LLM text never reaches the logs. Enums use allowlists and beds are range-checked. |
| SEC-P2 / scope origin | Where scope fields come from | `tenant_id` and `agent_id` are read only from contracted row columns (`normalise.py:298-303`, `extract.py` column lists). Chunks get `agent_ids=(doc.attrs.agent_id,)`. Every `ContactDirectory` lookup takes `doc.tenant_id` (`pipeline.py:449-466`). A tenant conflict is checked before any model call (`pipeline.py:372-373`). |
| SEC-LEAK | Log lines in the pipeline | They log only `type(exc).__name__`, doc ids and reason codes, never exception messages or document text. |
| TEST-01 | grep for `openai` / `langchain_openai` imports in `tests/unit/ingestion` and `tests/fakes/ingest.py` | No hits. The determinism subprocess (`test_determinism_and_leaks.py:46-58`) removes `OPENAI_API_KEY`, forces `HCS_MODEL_PROVIDER=fake` and uses in-memory fakes only. The `InMemoryContactDirectory` fake filters by `tenant_id`. |
| SEC-SECRET | grep for key patterns | No hits. |
| Test collection | `uv run pytest --collect-only -q -p no:cacheprovider tests/unit/ingestion` | 177 tests collected. `_determinism_run.py` is not collected. |

## Findings

None.

## Verdict
PASS: no violations. Checked: code-review of P02a's owned files (the domain hashing, rules, extraction and entity_resolution modules; the ingestion extract, normalise, chunking and pipeline modules; `tests/fakes/ingest.py`; `tests/unit/ingestion/**`) against ARCH-01..08 (lint-imports), ARCH-03 exceptions, TEST-01, SEC-P2 (scope-field origin, tenant-scoped lookups), SEC-P3, SEC-SECRET, SEC-LEAK, and the clock and `hash()` determinism rules.
