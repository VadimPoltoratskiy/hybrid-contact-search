# ARCH-REVIEW-SPEC-05 (code-review, phase P05)

**Scope.** BASE_SHA `247c10844277dbf03d7eac96d4d3dc8395ac7f4d`. `git diff --name-only` against BASE_SHA is empty. Every in-scope file is untracked and new:
- `eval/golden_hand.jsonl`
- `src/contact_search/domain/metrics.py`
- `src/contact_search/eval/{options,golden,ground_truth,modes,safety,report,runner}.py`
- `src/contact_search/bootstrap/eval.py`
- `tests/unit/eval/**`
- `tests/eval/{conftest,test_eval_e2e}.py`

All of these sit inside the P05 owned paths in `plans/PLAN-SPEC-05.md`. `src/contact_search/eval/__init__.py` was not touched. No P00-only file (`pyproject.toml`, `uv.lock`, `cli.py`, `tests/conftest.py`) changed. The file `eval/golden_hand.jsonl` was not in BASE_SHA (`git cat-file -e` fails), so it is created here for the first time. That means no frozen golden file was modified (P7).

## Step 1: contracts

`uv run lint-imports --no-cache` reports **10 kept, 0 broken**: ARCH-01, 02, 03a, 03b, 04, 05, 06, 07a, 07b and 08 are all KEPT.

## Step 2: invariant checks

- **ARCH-01.** `domain/metrics.py` imports only `math`, `collections.abc`, `dataclasses` and `typing`. It does no I/O and reads no clock.
- **ARCH-06 / ARCH-08.**
  - `bootstrap/eval.py` is the only P05 module that imports `config`, `pymongo` and `adapters.*`.
  - The `eval/*` modules import only `domain`, `ports`, `query.service`, `query.explain`, `eval.*`, stdlib and `pyarrow` (in `ground_truth.py`).
- **ARCH-07b.**
  - `eval/ground_truth.py` reads synth output files (`contacts.jsonl` and the warehouse Parquet files). It does not import `synth`.
  - It reads only the key, `tenant_id` and `agent_id` columns.
- **SEC-P2.**
  - No `SecurityScope(` construction appears outside `domain/security.py`.
  - `eval/safety.py` gets the expected scope only through `scope_from_auth(auth)` and `scope_as_dict`.
  - No optional or `None` scope parameters were introduced.
  - Every query goes through `SearchService.run` or `search`, or through `ExplainService.explain`. These build the scope from `AuthContext` internally.
  - The presence check uses the existing tenant-keyed `ContactDirectory.find_by_contact_ids` port.
- **SEC-P3.** P05 consumes no raw LLM output.
  - Explanation text is never read. Only `explanation.citations` is compared against the passages that were supplied.
  - The adversarial check compares the trace `scope` and `filter`, both produced by the validated query path.
- **SEC-SECRET.**
  - No key literals in `src/contact_search/eval`, `bootstrap/eval.py`, `tests/unit/eval` or `tests/eval`.
  - The Mongo URI is unwrapped (`get_secret_value()`) only to pass it to `create_client`.
  - The report header carries only provider, models, dims, db, seed, date and fingerprints.
  - `del registry` drops the tokens before the harness runs.
- **SEC-LEAK.**
  - Query and explain exceptions are recorded as `type(exc).__name__` only (`modes.error_outcome`, `safety._explain_probes`, `runner._prepare`).
  - `ConfigError` messages are value-free by contract (`bootstrap/common.py:41`).
  - Golden-file defects carry ids, field names and fixed codes, never query text.
- **TEST-01.**
  - No `openai` or `langchain_openai` imports in `tests/unit/eval`, and no `MongoClient` construction.
  - `test_bootstrap_eval.py` monkeypatches `create_client`, `MongoSearchStore`, `MongoSearchLog` and the index helpers.
  - `tests/eval/test_eval_e2e.py` carries `pytestmark = pytest.mark.eval`.
  - `tests/conftest.py` grants only loopback `allow_hosts` to `eval` items, and the Docker-backed `tests/eval/conftest.py` is used only by those items.
- **P7.**
  - The metric formulas, `CUTOFF`, `MIN_ROWS_PER_CLASS` and `GATE_RULES` are frozen in `domain/metrics.py` behind `METRICS_VERSION`.
  - `check_freeze` compares seed, today, `planted_sha256` and `metrics_version` against the meta row.
  - No synonym map or golden-set tuning was added.
- **AC coverage.** All 28 spec-local criteria, S05-AC-1 through S05-AC-28, map to at least one collected `test_s05_acK_*` test. 187 tests were collected across `tests/unit/eval` and `tests/eval`.
- **Not applicable to P05:** SEC-UI, SEC-INJ and P1-LEX. P05 has no static UI, no API schema and no pipeline builders, and it leaves `query/service.py` unchanged.

## Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|

None.

## Verdict
PASS: no violations. Checked: code-review of the P05 files above against the import-linter contracts ARCH-01..08 and against TEST-01, SEC-P2, SEC-P3, SEC-SECRET, SEC-LEAK, owned-path discipline, P7 freezing and S05-AC test coverage. SEC-UI, SEC-INJ and P1-LEX do not apply to P05 code.
