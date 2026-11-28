# PLAN-SPEC-06: Search UI (single static page)
Spec: specs/SPEC-06-ui.md
Phases: P06
Execution mode: multi
Depends-on phases: P04a (P06)

## Goal
One static HTML/vanilla-JS page at `GET /` with a token sign-in and a single search box that shows
the fused contact list in server order, with lexical/semantic badges, score, evidence chips, a
"Why this contact" button, relaxation and degraded notices, possible new leads and the
initial, zero-result and error states (G-UI-1, G-UI-2). It is keyboard-operable with
programmatic labels (G-UI-3), and it renders every untrusted string as text only (SEC-UI). The
text-only rule is proved by hermetic static and HTTP-level checks in `tests/unit/api/test_static.py`,
and the behaviour by the manual walk-through W-1..W-15 (G-UI-4).

## Phase P06: Search UI (wave 2)
Owned paths:
- `src/contact_search/api/static/**`, which is exactly these three files:
  - `src/contact_search/api/static/index.html`
  - `src/contact_search/api/static/styles.css`
  - `src/contact_search/api/static/app.js`
- `tests/unit/api/test_static.py`. This is the only P06 file under `tests/unit/api/`; P04a owns
  the rest of `tests/unit/api/**`, including any `conftest.py` there.

Concurrent phases in this wave (do not touch):
- **P02b**: `src/contact_search/bootstrap/ingest.py`, `tests/integration/test_ingestion_idempotency.py`.
- **P04b**:
  - `src/contact_search/adapters/mongo/pipelines.py`
  - `src/contact_search/adapters/mongo/search_store.py`
  - `src/contact_search/adapters/mongo/search_log.py`
  - `src/contact_search/bootstrap/api.py`
  - `tests/unit/adapters/**`
  - `tests/integration/test_search_*.py`
  - `tests/integration/test_access_control*.py`

Consumed read-only (owned elsewhere; never edit them, and report gaps instead):
- **P04a** `src/contact_search/api/app.py` provides:
  - the `create_app(...)` factory;
  - the static mount, assumed to serve `src/contact_search/api/static/` at the URL prefix
    `/static` (OQ-1);
  - `GET /`, which serves `static/index.html` as `text/html`;
  - a middleware that sets the S06-AC-2 headers on `GET /` and on every static response
    (SPEC-04 Contracts "Other routes and runtime", Decision S06-Q2).
- **P04a** fakes in `tests/fakes/search/`, and the hermetic app fixture in
  `tests/unit/api/conftest.py` (OQ-2).
- **P04a** fixed error statuses (SPEC-04 S04-AC-41):
  - 401 for an unknown token;
  - 404 for an explain on an unknown or foreign search;
  - 422 for an invalid query or a query over 300 characters;
  - 503 for store or explain failures.
- **P00** dev dependencies `fastapi` and `httpx` (for `fastapi.testclient.TestClient`), the
  pytest socket policy (`--disable-socket --allow-unix-socket`) and the `tests` package.

Layer placement: `api/static/**` is static data served by the `api` layer, not Python. It
imports nothing, so ARCH-05 is unaffected. SEC-UI applies, along with the security skill section
"XSS in the static UI". `test_static.py` is a hermetic unit test (TEST-01). It reads the files as
text and fetches them through an in-process ASGI `TestClient` built with fakes, so it opens no
socket and imports no `openai`.

Element-ID contract. Tasks T1, T3, T4, T5 and T6 rely on these IDs; change them only in this
plan.

| ID | Element | Purpose |
|---|---|---|
| `signin-form` | `<form>` | Sign in. Enter in the token input submits it (S06-AC-26). |
| `token-input` | `<input type="password" autocomplete="off" spellcheck="false" aria-describedby="token-msg">` with no `name` attribute | Token entry (S06-AC-6). |
| `signin-button` | `<button type="submit">Sign in</button>` | S06-AC-1 |
| `signout-button` | `<button type="button">Sign out</button>` | S06-AC-7, S06-AC-24 |
| `signin-state` | `<p>` | Fixed text "Signed in" or "Signed out", never the token (S06-Q1). |
| `token-msg` | `<p aria-live="polite">` | Inline token message (S06-AC-9, S06-AC-22). |
| `search-form` | `<form role="search">` | Enter in the search input submits it (S06-AC-26). |
| `search-input` | `<input type="search" maxlength="300" autocomplete="off" aria-describedby="search-msg">` with no `name` attribute | S06-AC-9 |
| `search-button` | `<button type="submit">Search</button>` | S06-AC-1 |
| `search-msg` | `<p aria-live="polite">` | Inline search message (S06-AC-9). |
| `alert` | `<div role="alert">` | The single page-level alert region (S06-AC-27). |
| `status` | `<section role="status" aria-live="polite">` | The single polite region. It holds `summary` (count, `query_class` and query, or "Searching…"), `degraded-notice` and `relaxations` (S06-AC-27). |
| `summary` | `<p>` inside `section#status`, listed before `degraded-notice` | Header text written by T3 and T4: "Searching…", or the result count, `query_class` and query (S06-AC-10, S06-AC-27). |
| `degraded-notice` | `<p hidden>` | S06-AC-18 |
| `relaxations` | `<ul hidden>` | S06-AC-17 |
| `results` | `<section aria-label="Results">` | The results region. It holds `hint`, `no-results` and `result-list` (S06-AC-1, S06-AC-10). |
| `hint` | `<p>` holding "Search by name, email, phone, place or description." | S06-AC-20 |
| `no-results` | `<p hidden>` | S06-AC-21 |
| `result-list` | `<ol>` | One `<li>` card per rendered result. |
| `leads` | `<section aria-labelledby="leads-heading" hidden>` holding `<h2 id="leads-heading">Possible new leads</h2>` and `<ul id="lead-list">` | The possible-new-leads region (S06-AC-1, S06-AC-19). |

### P06-T1: Page structure (`index.html`) and test scaffolding
- Action:
  - Write `index.html`: an `<!doctype html>` document with `<html lang="en">`,
    `<meta charset="utf-8">`, a viewport meta and a `<title>`. It has exactly the elements in
    the Element-ID contract, in this document order: sign-in form, search form, alert, status,
    results, leads.
  - The `<head>` holds `<link rel="stylesheet" href="/static/styles.css">` and
    `<script src="/static/app.js" defer></script>`. These are path-absolute same-origin
    references (OQ-1). Use no other external or inline resource: no favicon link, no meta CSP,
    no `http-equiv`.
  - Every `<input>` has a `<label for>` with visible text. Every `<button>` has a `type` and
    non-empty text. There is no `tabindex` attribute and no `role="button"`, and the only
    interactive elements are native `input` and `button` elements inside the two `<form>`s.
  - The page has no inline script content, no `<style>` element, no `style=`, no `on*=` and no
    `javascript:`, and no `name=` on the inputs, so a script-less submit can never place the
    token in a URL.
  - The page itself holds these fixed texts: the initial hint, the "Possible new leads" heading,
    "Signed out", and the labels and button texts. Every other fixed text lives in `app.js`.
  - Create `tests/unit/api/test_static.py` with stdlib-only helpers:
    - `STATIC_DIR` comes from `Path(contact_search.api.__file__).parent / "static"`. Importing
      the empty package is allowed, because a test is not a layered module.
    - `_text(name)` reads a file as UTF-8. `_scripts()` returns every `*.js` under `STATIC_DIR`,
      and `_pages()` returns every `*.html`.
    - `_Page(html.parser.HTMLParser)` collects:
      - every start tag with its attributes;
      - the text inside each `<label>`, `<button>`, `<h2>` and `<p>`;
      - any data inside `<script>` and `<style>`;
      - the `src` and `href` values of scripts and stylesheets.
    - `_client` is a fixture that yields the P04a hermetic `TestClient` (OQ-2).
  - In the same file, add the structural tests listed under Acceptance.
- Owned paths: `src/contact_search/api/static/index.html`, `tests/unit/api/test_static.py`
- Depends-on: none inside the plan. The phase needs P04a merged: `create_app`, the static mount,
  the `GET /` route and the `tests/unit/api` fixture.
- Skills: security, python-architecture
- Acceptance:
  - **S06-AC-1 (structure)**: the parsed page has these elements, and each `<label for>` points
    to an existing input:
    - a `<label for="token-input">` with text and an `input#token-input`;
    - `button#signin-button` with text "Sign in";
    - a `<label for="search-input">` with text and an `input#search-input`;
    - `button#search-button` with text;
    - `section#results`;
    - `section#leads`.
  - **S06-AC-4 (page)**: across all of `_pages()`:
    - no `<script>` has non-whitespace data and there is no `<style>` element;
    - no attribute is named `style` or matches `on[a-z]+`;
    - no attribute value starts with `javascript:` (case-insensitive);
    - every script `src` and stylesheet `href` has no scheme (`^[A-Za-z][A-Za-z0-9+.-]*:`) and
      does not start with `//`;
    - the raw text matches neither `https?:` nor `["'(=]\s*//`.
  - **S06-AC-6 (page)**: `input#token-input` has `type="password"` and `autocomplete="off"`.
    There is no `name` attribute on any input.
  - **S06-AC-7, S06-AC-24 (structural)**: `button#signout-button` exists with text "Sign out".
  - **S06-AC-9 (page)**: `input#search-input` has `maxlength="300"`. `p#search-msg` and
    `p#token-msg` exist and are referenced by the `aria-describedby` of their inputs.
  - **S06-AC-19 (page)**: `section#leads` contains an `h2` whose text is exactly "Possible new
    leads", and `ul#lead-list`.
  - **S06-AC-20**: the page contains the exact text "Search by name, email, phone, place or
    description." inside `p#hint`, which lies inside `section#results`.
  - **S06-AC-26 (page)**:
    - every `input` has a matching `<label for>` with non-empty text;
    - every `button` has a `type` and non-empty text;
    - no `tabindex` attribute is greater than 0;
    - no element has `role="button"`;
    - there are no `<a>`, `<select>`, `<textarea>` or `contenteditable` elements;
    - `#signin-form` contains `#token-input` and `#signin-button`, and `#search-form` contains
      `#search-input` and `#search-button`, so Enter submits the form.
  - **S06-AC-27**: exactly one element has `role="status"` (with `aria-live="polite"`) and exactly
    one has `role="alert"`. `section#status` contains `p#summary`, `p#degraded-notice` and
    `ul#relaxations`, with `#summary` first in document order.
- Test command: `uv run pytest -q tests/unit/api/test_static.py -k "s06_ac1_ or s06_ac4_ or s06_ac6_ or s06_ac7_ or s06_ac9_ or s06_ac19_ or s06_ac20_ or s06_ac24_ or s06_ac26_ or s06_ac27_"`
- Known gotchas:
  - Name every test `test_s06_acK_<what>`. The `-k s06_acK_` selection relies on the trailing
    underscore, which keeps `s06_ac1_` from matching `s06_ac10_`..`s06_ac19_`.
  - At this point `app.js` and `styles.css` may not exist yet. Tests that read scripts or
    stylesheets live in later tasks, and the HTTP fetch of assets (S06-AC-1 asset part) lives in
    T6.
  - Fixed texts must appear literally and unsplit, so that plain substring tests find them. Use
    `…` (U+2026) where the spec writes it, and keep `<meta charset="utf-8">`.
  - `P04a and P06`: P04a's `GET /` already works while `api/static/` is empty. Do not edit
    `api/app.py` or `api/routes.py` to change how the page is served. Report any mismatch
    (OQ-1, OQ-3).
  - Do not add `__init__.py` under `api/static/`, because the static mount would serve it
    (R0-2).
  - The test file must pass `uv run ruff check` and `uv run ruff format --check`. Use type hints
    and stdlib only: no BeautifulSoup and no new dependency (A.8).

### P06-T2: Stylesheet (`styles.css`)
- Action:
  - Write `styles.css` with plain CSS: no `@import`, no `url(` and no external fonts.
  - Rules:
    - `[hidden] { display: none !important; }`.
    - A `.visually-hidden` utility. It is the only rule allowed to use `overflow: hidden`/`clip`.
    - `button:focus-visible, input:focus-visible` get a visible, at least 2px outline with an
      offset (S06-AC-28).
    - `.untrusted` sets `overflow-wrap: anywhere; unicode-bidi: isolate; white-space: pre-wrap`
      and applies to every element holding server or operator text. This covers the edge cases
      "bidirectional control characters" and "very long unbroken strings": no reordering and no
      horizontal page scroll.
    - Cards, chips, badges, notices and the "Cited" mark use borders or background together with
      their text, never colour alone (S06-AC-28).
  - There is no `text-overflow`, no `line-clamp`/`-webkit-line-clamp`, no `max-height` and no
    `overflow*: hidden|clip|scroll` outside `.visually-hidden`, so passages are shown in full
    (S06-AC-11, Decision S06-Q9).
- Owned paths: `src/contact_search/api/static/styles.css`, `tests/unit/api/test_static.py`
- Depends-on: P06-T1
- Skills: security
- Acceptance:
  - **S06-AC-28**: the stylesheet has a rule whose selector list contains `button:focus-visible`
    and `input:focus-visible`, with an `outline` declaration whose value is not `none`/`0`. No
    rule sets `outline: none`/`outline: 0` without a `:focus-visible` replacement.
  - **S06-AC-11 (stylesheet part)**: split the CSS into rules on `}`. No rule contains
    `text-overflow`, `line-clamp` or `max-height`. Every `overflow(-x|-y)?:\s*(hidden|clip|scroll)`
    sits in the `.visually-hidden` rule.
  - **S06-AC-4 (stylesheet part)**: the stylesheet text matches none of `https?:`, `//` after
    `(`/quote, `@import` or `url(`.
- Test command: `uv run pytest -q tests/unit/api/test_static.py -k "s06_ac4_ or s06_ac11_ or s06_ac28_"`
- Known gotchas:
  - Use the `hidden` attribute/property for show and hide, never inline styles. `app.js` must
    never touch `.style` (S06-AC-5), so all presentation is class-based.
  - `white-space: pre-wrap` keeps operator and warehouse newlines visible without markup.
  - CSS comments count in the text scans: never write a URL in a comment.

### P06-T3: Script core: session, requests, state, errors (`app.js`)
- Action:
  - Write `app.js` as one strict-mode IIFE (classic `defer` script), with no globals and no
    third-party code. The core consists of:
    - **Fixed text.** A frozen `MESSAGES` object holds every fixed text from the spec table
      "Fixed UI text", each as a literal, unsplit string.
    - **State.** Module-level `let authToken = ""` and `let generation = 0`.
    - **`resetView()`.** Clears `summary`, `degraded-notice`, `relaxations`, `alert`,
      `result-list`, `lead-list` and the inline messages. It hides `no-results`, `leads`,
      `degraded-notice` and `relaxations`, shows `hint`, and resets the explain state.
    - **`signIn(token)`.**
      1. Trim the token. If it is empty, show the inline token message and make no state change
         (OQ-4).
      2. Otherwise bump `generation` first, then call `resetView()`.
      3. Set `authToken`, then `sessionStorage.setItem("hcs_auth", …)` in `try/catch`.
      4. Clear the input value, then set `signin-state` to "Signed in" and show `signout-button`.
    - **`signOut()`.** Bumps `generation`, calls `resetView()`, clears `authToken` and the
      session storage entry, sets "Signed out" and hides `signout-button` (S06-AC-7).
    - **On load.** Restore the token from `sessionStorage` in `try/catch`. Show the initial hint
      and no results.
    - **`apiPost(path, body)`.** The single place that calls `fetch`. It uses
      `method: "POST"`, the headers `Authorization: "Bearer " + authToken` and
      `Content-Type: application/json`, the body, `credentials: "omit"`, `cache: "no-store"` and
      `redirect: "error"`. It returns `{status, data}` or a network-failure marker, and it never
      reads `res.text()`, `statusText`, `err.message` or `err.stack`. It calls `res.json()` in
      `try/catch` only for 2xx responses.
    - **Paths.** The only paths are the literal `"/search"` and `explainUrl(searchId)`, which
      returns `"/search/" + encodeURIComponent(searchId) + "/explain"`. `explainUrl` is only
      ever called with a `search_id` that passed `isUsableSearchId` (below), so a dot segment
      can never reach it.
    - **`isUsableSearchId(v)`.** Returns
      `typeof v === "string" && v !== "" && v !== "." && v !== ".."`. Encoding alone cannot keep
      `.` or `..` from altering the route: `encodeURIComponent` leaves `.` unencoded, and the
      WHATWG URL parser in `fetch` resolves `/search/../explain` to `/explain` and
      `/search/./explain` to `/search/explain` (it treats `%2e%2e` as a dot segment as well).
      Every other value, including one with `/`, `?`, `#` or an embedded `..` such as `a..b`, is
      percent-encoded as one segment (SPEC-06 Edge cases, S06-AC-13).
    - **Search submit handler.**
      1. If not signed in, show "Sign in with a user token first." in `token-msg` and send
         nothing.
      2. Else trim the query. If it is empty, show "Type something to search." in `search-msg`
         and send nothing (S06-AC-9).
      3. Else bump `generation` and capture `gen`. Show "Searching…" in `summary` and clear
         `alert`, then call
         `apiPost("/search", JSON.stringify({ query: q }))` (S06-AC-8).
      4. When the response arrives, discard it if `gen !== generation` (S06-AC-24).
    - **`handleUnauthorized()`.** Runs on any 401 that is still current. It calls `signOut()`,
      then shows "Token not recognised. Sign in again." in `alert` and `token-msg` (S06-AC-22).
    - **Search failure mapping (S06-AC-23).** 400/422 gives "The query was not accepted. Shorten
      or rephrase it.". Anything else gives "Search failed. Try again.". That includes:
      - other statuses;
      - a network failure;
      - a non-JSON body;
      - a body that is not an object;
      - `results` that is not an array;
      - `search_id` that fails `isUsableSearchId`: missing, not a non-empty string, or exactly
        `.` or `..` (OQ-5).
      The message goes to `alert`. Keep the token and the search input.
    - **Event wiring.** All wiring uses `addEventListener`: `submit` on both forms (with
      `preventDefault`) and `click` on `signoutButton`. Every click listener receiver is a
      variable whose name ends in `Button` (convention checked by the S06-AC-26 test).
  - Hand rendering off to `renderSearch(data, query, gen)` (T4). In this task it may be a stub
    that renders nothing.
- Owned paths: `src/contact_search/api/static/app.js`, `tests/unit/api/test_static.py`
- Depends-on: P06-T1
- Skills: security
- Acceptance:
  - **S06-AC-3**: across `_scripts()`:
    - no occurrence of `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`
      (including `writeln`), `eval(`, `new Function`, `createContextualFragment`, `DOMParser`
      or `srcdoc`, nor `innerText`/`outerText`, because SEC-UI allows `textContent` only;
    - no `set(Timeout|Interval)\(\s*["'`]`;
    - `textContent` occurs at least once.
  - **S06-AC-5**: no match in `_scripts()` for any of:
    - `\.(href|src|srcdoc|action|formAction|formaction)\s*=(?!=)`;
    - `\.style\b` or `cssText`;
    - `\.on[a-z]+\s*=(?!=)`;
    - `setAttribute(NS)?\(\s*["'](href|src|srcdoc|action|formaction|style|on[a-z]+)["']`.
  - **S06-AC-6**:
    - `_scripts()` contain none of `localStorage`, `document.cookie`, `indexedDB`, `caches.`,
      `\blocation\.`, `\bhistory\.`, `URLSearchParams`, `window.open` or `console.`;
    - `sessionStorage` is used;
    - `fetch(` occurs exactly once and `Authorization` occurs exactly once;
    - every `apiPost(` call site (excluding the `function apiPost(` definition) has
      `"/search"` or `explainUrl(` as its first argument;
    - no `textContent\s*=[^;]*authToken`.
  - **S06-AC-8**:
    - `JSON.stringify(` occurs at most twice, and each argument is an object literal whose key
      set is `{query}` or `{contact_id, chunk_ids}`. The `{query}` literal must be present. T5
      tightens this to "exactly twice, one of each".
    - no `\b(tenant_id|agent_ids|visible_agent\w*|user_id|role|scope)\b["']?\s*:` (a request
      member/object key) appears in `_scripts()`.
  - **S06-AC-9 (script)**: `_scripts()` contain "Type something to search." and "Sign in with a
    user token first.".
  - **S06-AC-22**: the scripts contain "Token not recognised. Sign in again." and `401`.
  - **S06-AC-23 (search part)**:
    - the scripts contain "The query was not accepted. Shorten or rephrase it." and "Search
      failed. Try again.";
    - no `\.text\(\)`, `statusText`, `\.message\b` or `\.stack\b`.
  - **S06-AC-4 (scripts part)**: the scripts match neither `https?:` nor `["'(`]\s*//`.
  - **S06-AC-24 (structural)**: the scripts contain a `generation` counter compared after
    `await`, matching `!==\s*generation`.
  - **S06-AC-13 (search_id guard, structural)**: `test_s06_ac13_search_id_dot_segment_guard`
    checks that:
    - the scripts define `function isUsableSearchId(`, and its body matches both
      `[!=]==\s*["']\.["']` and `[!=]==\s*["']\.\.["']`;
    - `isUsableSearchId(` occurs at least twice (the definition plus the response check);
    - `encodeURIComponent(` occurs exactly once, inside `explainUrl`.
  - **S06-AC-7 (script)**: `signOut` and `signIn` both call `resetView()` before any `apiPost`.
    The structural check is that both function bodies contain `resetView(`.
  - **S06-AC-26 (script)**: every `addEventListener\(\s*["']click["']` receiver identifier ends
    in `Button`. Every `createElement\(\s*["'](\w+)["']` argument is in the allow-list
    `{article, section, div, h3, p, span, ul, ol, li, button, strong}`, so there are no `a`,
    `img`, `iframe`, `script`, `style`, `link`, `form`, `input` or `object` elements.
- Test command: `uv run pytest -q tests/unit/api/test_static.py -k "s06_ac3_ or s06_ac4_ or s06_ac5_ or s06_ac6_ or s06_ac7_ or s06_ac8_ or s06_ac9_ or s06_ac13_ or s06_ac22_ or s06_ac23_ or s06_ac24_ or s06_ac26_"`
- Known gotchas:
  - The forbidden-token scans read the raw file, comments included:
    - never write `eval(` inside another word (no `retrieval(` function);
    - never write `role:`, `scope:` or `user_id:` keys;
    - never write a URL in a comment.
  - Every fixed text must be one literal: no concatenation, template literals or i18n
    indirection. Tests look for exact substrings.
  - A stale response (older `gen`) must change nothing on the page. That includes the error
    path, so never show "Search failed" for a superseded request (S06-AC-24).
  - `sessionStorage` can throw (private mode or disabled storage). Wrap every access and fall
    back to memory only.
  - Do not use AbortController: discarding by `generation` is enough, and aborts would add an
    error path that must stay silent.
  - Never render the token, the response body or an exception. Never call `console.*`
    (security skill A09).
  - The server is authoritative on length (S04-Q5: a query over 300 characters gets 422). The
    page trims and relies on `maxlength`. It never truncates in JS.
  - "UI and API errors": the page chooses messages by status only (S04-AC-41 bodies are never
    read).

### P06-T4: Script rendering of a search response (`app.js`)
- Action: implement `renderSearch(data, query, gen)` and its helpers with
  `document.createElement` plus `textContent` only. Every untrusted string goes in its own
  element with class `untrusted`.
  - **Normalisation (S06-AC-25).**
    - `results` must be an array (otherwise T3's malformed path applies).
    - A missing or non-array `relaxations` or `possible_new_leads` becomes `[]`.
    - `degraded` is `data.degraded === true`.
    - A result whose `contact_id` is not a non-empty string is skipped.
    - An evidence or lead item whose `chunk_id` or `text` is not a non-empty string is skipped.
  - **Header (S06-AC-10).** `summary` gets separate spans for:
    - the count of rendered results;
    - the `query_class` (only when it is a string);
    - the submitted query.
    The `hint` is hidden.
  - **Degraded notice (S06-AC-18).** When degraded is true, the fixed text "Semantic search is
    unavailable right now. Showing name, email and phone matches only." goes in
    `degraded-notice`, placed above `relaxations` and the results.
  - **Relaxation notices (S06-AC-17).** One `<li>` per element, in the order received.
    - Known codes use a `Map`:
      - `drop_timeframe` gives "Showing results outside the requested timeframe.";
      - `widen_geohash5` gives "Showing results from a wider area.";
      - `drop_features` gives "Showing results without all requested property features.".
    - Any other value gives "Filters relaxed: " followed by the value (via `String(v)`) in its
      own `untrusted` span.
  - **Zero results (S06-AC-21).** When there are no rendered results, `no-results` shows "No
    matching contacts.". Notices and leads still render.
  - **Result cards (S06-AC-10..12).** One `<li>` card per result, in server order, with no sort,
    filter or de-duplication.
    - The name, or "Unnamed contact" when the name is missing, non-string or empty.
    - The `contact_id` as secondary text.
    - The score via `toFixed(4)`, only when it passes `typeof === "number" && Number.isFinite`.
    - The badge text `lexical #n` / `semantic #n`, only when `Number.isInteger(n) && n > 0`.
    - Evidence: the first `MAX_CHIPS = 3` valid evidence items in order. Each chip shows the full
      `text`, the source label and the date.
      - The source label comes from a `Map` of the six SPEC-06 labels: `showing_notes` "Showing
        note", `call_summaries` "Call summary", `email_log` "Email", `open_house_signins`
        "Open-house sign-in", `listing_descriptions` "Listing" and `crm_activity` "CRM
        activity". Any other string is shown verbatim, and a missing value shows "Unknown
        source".
      - The date is `/^(\d{4}-\d{2}-\d{2})/` applied to a string `event_date`, else "Date
        unknown". There is no `Date` parsing and no time-zone conversion.
    - Only when at least one chip was rendered, a `<button type="button">` with visible text "Why
      this contact" plus a `.visually-hidden` span holding ": " and the displayed name. This
      makes the accessible name include the name (S06-AC-12). The button also gets
      `aria-expanded="false"`. Its click wiring is T5's.
  - **Possible new leads (S06-AC-19).** Only when at least one valid lead exists: unhide
    `leads`, with one `<li>` per lead showing the passage, source label and date, and no button.
    Otherwise keep `leads` hidden.
  - Keep per-render explain state in an array indexed by **result position**, not by
    `contact_id`. Each entry holds `{searchId, contactId, chunkIds, button, panel, chips,
    status}`.
- Owned paths: `src/contact_search/api/static/app.js`, `tests/unit/api/test_static.py`
- Depends-on: P06-T3
- Skills: security
- Acceptance:
  - **S06-AC-10**:
    - the scripts reference `results`, `score`, `lexical_rank`, `semantic_rank` and
      `query_class`;
    - they contain `toFixed(4)`, "Unnamed contact", `"lexical #"` and `"semantic #"`;
    - nothing re-orders the results: no `\.sort\(` or `\.reverse\(` anywhere in the scripts.
      Skipping malformed items (S06-AC-25) is the only filtering, and it is done in the render
      loop.
    - the page has `section#results` and the `status` region (already covered in T1).
  - **S06-AC-11 (script)**:
    - the scripts reference `evidence`, `source` and `event_date`;
    - they contain all six labels, "Unknown source" and "Date unknown";
    - they contain no `substring(`, `substr(` or `truncate`, and no `.slice(` other than
      `.slice(0, MAX_CHIPS)`.
  - **S06-AC-12**: the scripts contain "Why this contact" and `visually-hidden`.
  - **S06-AC-17**: the scripts contain the three fixed relaxation texts, the three codes and
    "Filters relaxed".
  - **S06-AC-18**: the scripts contain the exact degraded notice text and `degraded === true`.
  - **S06-AC-19 (script)**: the scripts reference `possible_new_leads` and `lead-list`.
  - **S06-AC-21**: the scripts contain "No matching contacts.".
  - **S06-AC-25**: the scripts reference `contact_id`, `chunk_id` and `text`, and contain
    `Array.isArray`.
- Test command: `uv run pytest -q tests/unit/api/test_static.py -k "s06_ac10_ or s06_ac11_ or s06_ac12_ or s06_ac17_ or s06_ac18_ or s06_ac19_ or s06_ac21_ or s06_ac25_"`
- Known gotchas:
  - Look labels up with `Map` or `Object.hasOwn`, never `obj[key]` on a plain object. For
    example, `source: "constructor"` or `"__proto__"` would otherwise render a function's text.
  - The "UI renders with `textContent` only" rule (SEC-UI) applies to names, passages,
    `source`, `query_class`, unknown relaxation values and `contact_id`. None of them may go into
    attributes, ids, classes or URLs. Element ids for `aria-controls` come from a local counter.
  - A degraded response (AC-9, S04-AC-34) has empty evidence and leads. It must render fully as
    lexical results with no "Why" buttons. Nothing may require a semantic field (P1).
  - The count shown is the number of rendered results after S06-AC-25 skips (OQ-6).
  - The `.slice(0, MAX_CHIPS)` exception is what the S06-AC-11 test allows. Write it exactly
    like that.

### P06-T5: Script on-demand explain (`app.js`)
- Action: wire each "Why this contact" button with `addEventListener("click", ...)` on a
  variable named `whyButton`. The handler depends on the entry's state.
  - **`done`.** Toggle the stored explanation panel and its cited marks with `hidden`, update
    `aria-expanded`, and send no request (S06-AC-16).
  - **`pending`.** Do nothing.
  - **Otherwise:**
    1. Set the state to `pending`, set `whyButton.disabled = true` and
       `setAttribute("aria-busy", "true")`, and capture `gen`.
    2. Call
       `apiPost(explainUrl(entry.searchId), JSON.stringify({ contact_id: entry.contactId, chunk_ids: entry.chunkIds }))`.
       `chunkIds` are the rendered chips' `chunk_id`s, in chip order, at most 3, and no passage
       text is sent (S06-AC-13, D6).
    3. When the response arrives, discard it if `gen !== generation` (S06-AC-24).
    4. A 401 calls `handleUnauthorized()`.
    5. On success, require `data` to be an object with a string `text` and an array
       `citations`; otherwise use the generic explain failure. Keep the `citations` entries that
       equal a rendered chip id, as positions.
       - **At least one match.** Render the `text` with `textContent` in the panel, followed by
         one reference per matching citation entry: "Source 1", "Source 2" or "Source 3" by
         chip position. Add a text mark "Cited" to each cited chip (S06-AC-14).
       - **No match.** Render only "No grounded explanation is available for this contact." and
         do not display the text (S06-AC-15).
    6. Set the state to `done`, `aria-expanded="true"`.
  - **Failure (S06-AC-23).** A 404 gives "Explanation unavailable for this result. Run the
    search again.". Any other failure (503, other status, network error or malformed body)
    gives "Explanation failed. Try again.".
    - The message is rendered inside that result's panel only, with
      `setAttribute("role", "alert")` on the panel (OQ-7).
    - Other results are left unchanged.
    - The state returns to `idle` so that a later press retries.
  - **Settle.** In every settled path, re-enable the button and remove `aria-busy`.
- Owned paths: `src/contact_search/api/static/app.js`, `tests/unit/api/test_static.py`
- Depends-on: P06-T4
- Skills: security
- Acceptance:
  - **S06-AC-13**:
    - the scripts contain `encodeURIComponent(` and `"/explain"`;
    - the S06-AC-8 key-set test now requires exactly two `JSON.stringify(` literals, one
      `{query}` and one `{contact_id, chunk_ids}`;
    - the explain `JSON.stringify` literal has exactly `contact_id` and `chunk_ids`, which the
      T3 key-set test already covers;
    - no `\btext\s*:` key appears in any `JSON.stringify(` argument.
  - **S06-AC-14**: the scripts reference `citations` and contain `"Source "` and "Cited".
  - **S06-AC-15**: the scripts contain "No grounded explanation is available for this
    contact.".
  - **S06-AC-16**: the scripts contain `aria-expanded`, `aria-busy` and `.disabled`, and the
    explain state values `pending` and `done`.
  - **S06-AC-23 (explain part)**: the scripts contain "Explanation unavailable for this result.
    Run the search again." and "Explanation failed. Try again.".
- Test command: `uv run pytest -q tests/unit/api/test_static.py -k "s06_ac8_ or s06_ac13_ or s06_ac14_ or s06_ac15_ or s06_ac16_ or s06_ac23_"`
- Known gotchas:
  - Explain is only ever called on a button press (P5, B6). There is no prefetch on render and
    no call on hover or focus.
  - "Re-hydration (D6)": the server re-fetches chunks under scope. The page must still send ids
    only and must intersect `citations` with its own chips (S06-Q4). It never trusts that the
    server's citations are a subset.
  - The explanation text may contain `[chunk_id]` brackets and injection text. Show it literally
    and never parse, linkify or highlight it (S06-AC-3).
  - Toggling must not resend: the stored panel is reused for the current search only. A new
    search rebuilds the state array, so its explanations are fresh.
  - Keep `role` out of object keys. `setAttribute("role", "alert")` is a string argument, not a
    request member, and is allowed by the narrowed S06-AC-8 regex (OQ-7).

### P06-T6: Served-page contract (HTTP) and phase gate
- Action:
  - Add the HTTP-level tests that use the P04a hermetic `TestClient` (OQ-2). Send no
    `Authorization` header.
    - `GET /`.
    - Parse its `script src`/`link rel=stylesheet href` values, resolve each against `/` with
      `urllib.parse.urljoin`, and `GET` each one.
  - Then run the full phase gate, including the SEC-UI grep from python-architecture section
    6.3.
- Owned paths: `tests/unit/api/test_static.py`
- Depends-on: P06-T2, P06-T5
- Skills: security, python-architecture
- Acceptance:
  - **S06-AC-1 (HTTP)**:
    - `GET /` returns 200 with `content-type` starting with `text/html`, and the body equals
      `index.html` on disk;
    - each referenced asset returns 200 without `Authorization`;
    - `app.js` is served with a JavaScript content type (`text/javascript` or
      `application/javascript`), and `styles.css` with `text/css`, which `nosniff` requires;
    - the asset list is exactly `{/static/app.js, /static/styles.css}`.
  - **S06-AC-2**: on `GET /` and on every referenced asset:
    - `content-security-policy` equals exactly
      `default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`;
    - `x-content-type-options` equals exactly `nosniff`.
  - The whole file passes: every `test_s06_acK_` for K = 1..28 is collected, and
    `uv run pytest --collect-only -q tests/unit/api/test_static.py -k s06_acK_` lists at least one
    test for each K.
- Test command: `uv run pytest -q tests/unit/api/test_static.py -k "s06_ac1_ or s06_ac2_"`, then `uv run pytest -q tests/unit/api/test_static.py`
- Known gotchas:
  - If S06-AC-2 fails because headers are missing on `/static/*`, `GET /` or both, the defect
    lies in P04a's `api/app.py` middleware. Report it to the owner as a change request (OQ-3)
    and do not edit `api/app.py`.
  - `TestClient` runs the ASGI app in-process through anyio, which uses a unix `socketpair`.
    That is fine under `--allow-unix-socket`, while TCP stays blocked (TEST-01).
  - Build the client with fakes only (`HCS_MODEL_PROVIDER=fake` is forced by conftest). The
    tests never call `bootstrap.api`, which P04b builds in this same wave.
  - The S06-AC-28 check covers styling only. The keyboard, focus and colour behaviour is proved
    by walk-through W-15 after the wave.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S06-AC-1 | P06-T1 (structure), P06-T6 (HTTP, assets) | `test_s06_ac1_*` | hermetic |
| S06-AC-2 | P06-T6 | `test_s06_ac2_*` | hermetic |
| S06-AC-3 | P06-T3 | `test_s06_ac3_*` | hermetic |
| S06-AC-4 | P06-T1 (page), P06-T2 (stylesheet), P06-T3 (scripts scanned by the same `https?:`/`//` test) | `test_s06_ac4_*` | hermetic |
| S06-AC-5 | P06-T3 | `test_s06_ac5_*` | hermetic |
| S06-AC-6 | P06-T1 (token input), P06-T3 (storage, fetch, header) | `test_s06_ac6_*` | hermetic |
| S06-AC-7 | P06-T1 (sign-out control), P06-T3 (`resetView` in sign-in/out) | `test_s06_ac7_*` | hermetic |
| S06-AC-8 | P06-T3 (body key sets, forbidden members), P06-T5 (explain body) | `test_s06_ac8_*` | hermetic |
| S06-AC-9 | P06-T1 (`maxlength`, message elements), P06-T3 (messages) | `test_s06_ac9_*` | hermetic |
| S06-AC-10 | P06-T4 | `test_s06_ac10_*` | hermetic |
| S06-AC-11 | P06-T2 (no clipping CSS), P06-T4 (labels, dates, no truncation) | `test_s06_ac11_*` | hermetic |
| S06-AC-12 | P06-T4 | `test_s06_ac12_*` | hermetic |
| S06-AC-13 | P06-T3 (`search_id` dot-segment guard), P06-T5 (explain request) | `test_s06_ac13_*` | hermetic |
| S06-AC-14 | P06-T5 | `test_s06_ac14_*` | hermetic |
| S06-AC-15 | P06-T5 | `test_s06_ac15_*` | hermetic |
| S06-AC-16 | P06-T5 | `test_s06_ac16_*` | hermetic |
| S06-AC-17 | P06-T4 | `test_s06_ac17_*` | hermetic |
| S06-AC-18 | P06-T4 | `test_s06_ac18_*` | hermetic |
| S06-AC-19 | P06-T1 (region, heading), P06-T4 (rendering) | `test_s06_ac19_*` | hermetic |
| S06-AC-20 | P06-T1 | `test_s06_ac20_*` | hermetic |
| S06-AC-21 | P06-T4 | `test_s06_ac21_*` | hermetic |
| S06-AC-22 | P06-T3 | `test_s06_ac22_*` | hermetic |
| S06-AC-23 | P06-T3 (search), P06-T5 (explain) | `test_s06_ac23_*` | hermetic |
| S06-AC-24 | P06-T1 (sign-out control), P06-T3 (`generation` discard), P06-T5 (explain discard) | `test_s06_ac24_*` | hermetic |
| S06-AC-25 | P06-T4 | `test_s06_ac25_*` | hermetic |
| S06-AC-26 | P06-T1 (labels, buttons, tabindex, forms), P06-T3 (click receivers, element allow-list) | `test_s06_ac26_*` | hermetic |
| S06-AC-27 | P06-T1 | `test_s06_ac27_*` | hermetic |
| S06-AC-28 | P06-T2 | `test_s06_ac28_*` | hermetic |

Design ACs (AC-1..AC-13) are owned by SPEC-04. P06 only makes their outcomes visible and adds no
`test_acNN_*` tests. The behavioural proof is the manual walk-through W-1..W-15 (SPEC-06
Verification), run after wave 2 (see Definition of done).

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| R0-1 | **Request to PLAN-00:** confirm that `httpx` is in the dev dependency group (A.8; required by `fastapi.testclient.TestClient`) and that pytest `addopts` includes `--disable-socket --allow-unix-socket`. | As in the python-architecture skill section 7; no change if already planned. | Without them, `test_static.py`'s HTTP tests (S06-AC-1, S06-AC-2) cannot run hermetically. |
| R0-2 | **Request to PLAN-00:** do not create any file under `src/contact_search/api/static/` (in particular no `__init__.py`; it is a data directory, not a package). Make sure the build backend ships the non-Python files under `src/contact_search/api/static/` in the wheel: hatchling includes them by default, while `setuptools`/`uv_build` need package data. | P00 skeleton stops at `api/__init__.py`; the backend includes the package data. | An `__init__.py` there would be served at `/static/__init__.py`. Missing package data would break `hcs serve` from a non-editable install. Editable `uv sync` is unaffected. |
| OQ-1 | **Cross-plan contract with PLAN-SPEC-04 (P04a):** the URL prefix of the static mount, and what `GET /` returns. | `StaticFiles(directory=<api package>/static, check_dir=False)` mounted at `/static`. `GET /` returns `static/index.html` as `text/html; charset=utf-8` once it exists. `index.html` references `/static/styles.css` and `/static/app.js`. These path-absolute same-origin references satisfy S06-AC-4: no scheme and no `//`. | If P04a picks another prefix, only the two references in `index.html` and the T6 asset-set assertion change. P06 never edits `api/app.py`. |
| OQ-2 | **Cross-plan contract with PLAN-SPEC-04 (P04a):** the hermetic app fixture used by `test_static.py`. | P04a's `tests/unit/api/conftest.py` provides a fixture (proposed name `api_client`) that yields a `fastapi.testclient.TestClient` over `create_app(...)` built with the `tests/fakes/search` fakes and a fake token map. `test_static.py` wraps it as `_client`. If P04a names it differently, use P04a's name. If none exists, build the client in `test_static.py` from P04a's `create_app` and `tests.fakes.search` exactly as P04a's own API tests do. | Blocks T6 (S06-AC-1 HTTP, S06-AC-2) until P04a is merged. T1-T5 read files only and are unaffected. |
| OQ-3 | **Cross-plan contract with PLAN-SPEC-04 (P04a):** S06-AC-2 headers must be set by P04a's app (S06-Q2), on `GET /` and on every `/static/*` response. | One HTTP middleware in `api/app.py` adds the exact CSP string and `X-Content-Type-Options: nosniff` to responses for `/` and `/static/*`; adding them to every response is also acceptable. The standard `mimetypes` types (`.js` to `text/javascript`, `.css` to `text/css`) are kept. | If P04a sets them only on `GET /`, `test_s06_ac2_*` fails and is routed back to P04a in the fix loop. |
| OQ-4 | The spec gives no fixed text for a sign-in with an empty or whitespace-only token (Edge cases: "Sign-in refused inline"). | Show "Sign in with a user token first." in `token-msg`; the state stays SignedOut. | Text only; no AC changes. |
| OQ-5 | A 200 search response whose `search_id` is missing, not a non-empty string, or exactly `.` or `..`. The spec table marks it "required (for explain)". The spec Edge cases require that a `..` id "never alters the route", which percent-encoding alone cannot guarantee for the dot segments `.` and `..`. | Treat it as malformed under S06-AC-23 (`isUsableSearchId` in T3), showing "Search failed. Try again." and rendering nothing. Keep only the dot-segment rejection, not a stricter character pattern, so ids with `/`, `?` or `#` are still percent-encoded as the spec states, and SPEC-04's id format stays the server's choice. | Stricter than rendering without "Why" buttons. SPEC-04 always sends a 128-bit random id, so real responses are unaffected. |
| OQ-6 | The "result count" in the header (S06-AC-10) when S06-AC-25 skips malformed items. | Count of rendered results. | Display only. |
| OQ-7 | S06-AC-27 asks for an alert region for errors, while S06-AC-23 requires explain errors to appear inside the result only. The S06-AC-8 test bans `role` as a request member. | Page-level errors go to the single static `#alert` region. An explain error is written into that result's panel, which gets `role="alert"` via `setAttribute`. The S06-AC-8 regex checks forbidden names only as object keys or request members (`name:`), matching the traceability wording "as request members", so `setAttribute("role", "alert")` is allowed. | No spec change. If the reviewer reads S06-AC-8 as banning the word `role` anywhere, switch the panel to `aria-live="assertive"` instead. |
| OQ-8 | Walk-through W-1..W-15 needs a browser, Docker Atlas, P04b's `bootstrap/api.py` (same wave) and synth data. The non-interactive implementer cannot run it. | Not a P06 implementer task. It runs after wave 2 passes its gate, by the user at the S6/S7 UI walk-through. The live header check (`curl -sI`) runs then too. Results are recorded in the S7 summary, and the manifest and golden set are never edited (P7). | S06-AC behaviour that is checked only structurally (S06-AC-7, S06-AC-16, S06-AC-24, S06-AC-25) relies on code review against the spec plus the walk-through, as the spec states. |
| OQ-9 | After an explain failure, should a later press retry? S06-AC-16 covers only explanations that have arrived. | Yes: the state returns to `idle` and the next press sends one new request. While a request is pending, the button is disabled. | P5: bounded, one request per press after a failure. |

The spec has no `[NEEDS CLARIFICATION]` items (all resolved in Decisions S06-Q1..Q10). The spec
`Phases: P06` header matches the BLUEPRINT DAG (wave 2, depends on P04a).

## Definition of done
- [ ] `uv run ruff check tests/unit/api/test_static.py` (ruff does not lint the HTML, JS or CSS files)
- [ ] `uv run ruff format --check tests/unit/api/test_static.py`
- [ ] `uv run lint-imports`
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval"`
- [ ] `uv run pytest -q tests/unit/api/test_static.py` is all green
- [ ] For each K in 1..28: `uv run pytest --collect-only -q tests/unit/api/test_static.py -k s06_acK_` lists at least one test, for example `for k in $(seq 1 28); do uv run pytest --collect-only -q tests/unit/api/test_static.py -k "s06_ac${k}_" | grep -q "test_s06_ac${k}_" || echo "missing s06_ac${k}"; done` prints nothing
- [ ] SEC-UI grep (python-architecture section 6.3) prints nothing: `grep -rnE 'innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function|setTimeout\(["'\'']' src/contact_search/api/static` and `grep -nE '\son[a-z]+\s*=|<script>|javascript:' src/contact_search/api/static/index.html`
- [ ] No integration or eval tests in this phase (all S06 checks are hermetic)
- [ ] No file changed outside the owned paths: `git diff --name-only "$BASE_SHA"; git ls-files --others --exclude-standard` lists only `src/contact_search/api/static/{index.html,styles.css,app.js}` and `tests/unit/api/test_static.py`
- [ ] After wave 2 (P04b `bootstrap/api.py` merged; manual, not gating the implementer, per OQ-8):
  - set up following SPEC-06 "Walk-through setup";
  - `curl -sI http://127.0.0.1:8000/` and `curl -sI http://127.0.0.1:8000/static/app.js` show both S06-AC-2 headers;
  - W-1..W-15 are recorded pass/fail;
  - the manifest and golden set are untouched (P7).
