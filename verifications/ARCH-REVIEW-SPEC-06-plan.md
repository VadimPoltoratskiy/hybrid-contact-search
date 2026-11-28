## Architecture plan review: PLAN-SPEC-06 (P06), plan-review mode

Inputs read:
- Role and project rules: `.claude/agents/architecture-reviewer.md`, `CLAUDE.md`, `docs/constitution.md`.
- `docs/design/BLUEPRINT.md`: layer table, phase DAG and Appendix A.
- `specs/SPEC-06-ui.md`: ACs, Contracts, Edge cases and Traceability. I also read the relaxations and `search_id` contract in SPEC-04.
- Skills: `python-architecture` sections 6.3 and 7, and the `security` section "XSS in the static UI".
- Other plans, for overlap: PLAN-SPEC-04 (P04a-T8 contract, P04b owned paths) and PLAN-SPEC-02/03 (do-not-touch lists).
- `plans/PLAN-00-foundation.md` does not exist in `plans/`.

### Checks

1. **Layer placement.**
   - The plan creates three static files under `api/static/` and one hermetic test, `tests/unit/api/test_static.py`.
   - The static files are not Python, so ARCH-05 is unaffected.
   - The test imports only `contact_search.api`, to locate `STATIC_DIR`, plus the P04a `api_client` fixture. It touches no adapters or bootstrap, and it does not call `bootstrap.api`, which P04b is building in the same wave.

2. **Owned paths.**
   - They match the BLUEPRINT DAG row: `P06 UI | 2 | api/static/**, tests/unit/api/test_static.py | P04a`.
   - Wave 2 is P02b, P04b and P06. P02b owns `bootstrap/ingest.py` and the ingestion integration test. P04b owns `mongo/{pipelines,search_store,search_log}`, `bootstrap/api.py`, `tests/unit/adapters/**` and `test_search_*` / `test_access_control*`. P06's paths do not overlap either of them.
   - PLAN-SPEC-04 line 46 carves out `tests/unit/api/test_static.py` from P04a's `tests/unit/api/**`. PLAN-SPEC-02 and PLAN-SPEC-03 list P06's paths as do-not-touch.
   - P06 does not touch `pyproject.toml`, `uv.lock`, `cli.py` or `tests/conftest.py`.

3. **AC coverage.**
   - `grep` on the spec gives S06-AC-1..28. The other IDs that appear in the spec (AC-1/3/4/6/7/8/9/13, S01-AC-14/19, S04-AC-35) are references owned by SPEC-04 and SPEC-01.
   - The plan has a named `test_s06_acK_` test for every K from 1 to 28, each with a concrete assertion in a task, plus a per-K collect-only loop in the Definition of done.
   - The DAG assigns no design AC to P06, and the plan correctly adds no `test_acNN_*` tests.

4. **Test commands.**
   - Every command is `uv run pytest -q tests/unit/api/test_static.py -k "s06_acK_ or ..."`, which is inside the owned paths and uses no marker (hermetic).
   - The trailing underscore in each `-k` term keeps `s06_ac1_` from matching `s06_ac10_`..`s06_ac19_`.
   - The HTTP tests use P04a's in-process `TestClient` (`api_client`, confirmed in PLAN-SPEC-04 P04a-T8 and X-1). This works under `--allow-unix-socket`, so it satisfies TEST-01.
   - There are no integration or eval tests.

5. **Constitution.**
   - **P1:** degraded and lexical-only responses render fully, and nothing requires a semantic field.
   - **P2:** request bodies are only `{query}` and `{contact_id, chunk_ids}`. The plan has a regex ban on scope keys, and the page is reset on sign-in, sign-out and 401.
   - **P3:** untrusted text is written with `textContent` only. An explanation is shown only when a citation intersects the result's own rendered chips.
   - **P5:** explain runs only on a button press, sends one request, toggles the stored result without resending, and disables the button while pending.
   - **P6:** each chip shows the passage, source label and date.
   - **P7:** the walk-through never edits the manifest or golden set.
   - P4 does not apply.

6. **Security.**
   - **SEC-UI:** the S06-AC-3/4/5 scans are stricter than the python-architecture 6.3 grep, and the DoD runs that grep too.
   - **CSP and nosniff:** the headers are asserted exactly on `/` and on each asset. They are supplied by P04a's middleware, which sets them on every response.
   - **Token handling:** the token is kept in sessionStorage only and sent in a single `Authorization` header, with exactly one `fetch`. There is no URL, cookie or `localStorage` use.
   - **Explain URL:** the `search_id` dot-segment guard plus `encodeURIComponent` meets the spec edge case that a `..` id must never alter the route.
   - **Errors:** error bodies are never read; the message is chosen by status only.

7. **Dependencies and scope.**
   - The tests use stdlib `html.parser` only, with no BeautifulSoup. `fastapi` and `httpx` come from A.8/P00.
   - Every addition traces to a spec AC or edge case: the `.untrusted` CSS for bidi text and long strings, OQ-5, and OQ-9. None is speculative.

8. **Wave order.** P06 (wave 2) depends only on P04a (wave 1). It consumes `create_app`, the `/static` mount, `GET /` and the `api_client` fixture read-only.

### Findings

| # | Severity | Rule ID | File:line | Evidence | Recommendation | Confidence |
|---|---|---|---|---|---|---|
| 1 | SUGGESTION | P2 / S06-Q1 state model | `plans/PLAN-SPEC-06.md:227` | "On load. Restore the token from `sessionStorage` in `try/catch`. Show the initial hint and no results." The plan never says to set "Signed in" or show `signout-button`, and line 68 does not mark `signout-button` as `hidden`. | After a restore, go to Idle: show "Signed in" and the sign-out button. Otherwise mark the button `hidden` in index.html. | MEDIUM |
| 2 | SUGGESTION | Owned-path discipline (P00 requests) | `plans/PLAN-SPEC-06.md:576-577` | R0-1 (httpx, `--allow-unix-socket`) and R0-2 (no file in `api/static/`, wheel package data) are addressed to `plans/PLAN-00-foundation.md`, which is absent from `plans/`. | Carry them into PLAN-00 and verify them in its plan review. | HIGH |
| 3 | SUGGESTION | S06-AC-11 / S06-AC-25 | `plans/PLAN-SPEC-06.md:377,431` | "the first `MAX_CHIPS = 3` valid evidence items" sits next to "Write it exactly like that" for `.slice(0, MAX_CHIPS)`. Slicing before skipping malformed items can render fewer than three chips. | Say that the slice applies after malformed items are skipped. | MEDIUM |

## Verdict
PASS: no CRITICAL or WARNING violations, 3 SUGGESTION.
- **Checked:** plan-review of `plans/PLAN-SPEC-06.md` (P06).
- **Rules covered:** ARCH-05, TEST-01, SEC-UI, SEC-P2 (request members), P1-P7, wave-2 owned-path disjointness (P02b, P04b, P06), and coverage of S06-AC-1..28.
- **Commands:** `-k` naming and markers checked.
- **Dependencies and scope:** no new dependencies, no speculative scope.