# SPEC-06: Search UI (single static page)
Status: approved
Area: ui
Phases: P06
Owns: S06-AC-1..28   Depends on: SPEC-04 (AC-1, AC-3, AC-6, AC-7, AC-8, AC-9, AC-13; the A.5 API surface, `GET /` and the static mount), SPEC-01 (`users.json`, planted-case manifest with queries and expected contacts for the walk-through), SPEC-05 (frozen golden set, never edited by the walk-through), ADR-011, ADR-012

## Context

DESIGN §5 phase 5 asks for "one search box, evidence chips, 'why' button, relaxation notices",
verified by a "manual walk-through of the planted cases". BLUEPRINT fixes the shape: a static
HTML/vanilla-JS page served by FastAPI at `GET /` (A.5, phase P06), with acceptance "search box,
evidence chips, 'why' button, relaxation and degraded notices, possible new leads; SEC-UI". The
page is the only human-facing surface of the pet project and the place where every
contract from the query API (BLUEPRINT A.5) becomes visible to an agent: the router decision
(AC-1), fused contacts (AC-6), evidence (AC-7, P6), on-demand explanations (AC-8), the degraded
fallback (AC-9), relaxation steps (DESIGN B4) and unlinked chunks shown as possible new leads
(DESIGN A8, D5).

Everything the page displays is untrusted: contact names and evidence come from warehouse text
that synth deliberately seeds with injection notes, and explanations are LLM output (DESIGN
§2.5, security skill "XSS in the static UI"). The page therefore renders text only (rule
SEC-UI), never sends scope (P2, AC-3), sends ids rather than passage text to explain (D6), and
asks for an explanation only when the agent presses the button (P5, B6).

Principles binding this area and how this spec proves them:

| Principle | How it binds the UI | Proved by |
|---|---|---|
| P1 lexical never degraded | The page renders lexical-only, flag-off and degraded responses fully; nothing in the page requires a semantic field. | S06-AC-10, S06-AC-18, walk-through W-1..W-3, W-12, W-13 |
| P2 scope from server only | The page sends only the query text, ids from the server's own response and the bearer header; it clears all results on a user switch. | S06-AC-6, S06-AC-7, S06-AC-8, S06-AC-13, W-10, W-11 |
| P3 LLM output untrusted | Explanations and passages are rendered as text; an explanation is shown only with citations to the result's own evidence. | S06-AC-3, S06-AC-14, S06-AC-15, W-9 |
| P4 idempotent ingestion | None: the UI does not ingest. | n/a |
| P5 cheapest step | Explain is called only on a button press, and at most once per result per search. | S06-AC-16, W-6 |
| P6 evidence over assertion | Every evidence item shows passage, source type and event date. | S06-AC-11, W-4 |
| P7 no invented metrics | The page shows only the server's `score` and ranks; the walk-through never edits planted cases or the golden set. | S06-AC-10, Verification |

## Goals / Non-goals

**Goals**
- G-UI-1. One page at `GET /` with a token sign-in and a single search box that accepts name,
  typo, email, phone, location and descriptive queries (DESIGN G1).
- G-UI-2. Show the fused contact list in server order, with lexical/semantic badges, score,
  evidence chips, a "Why this contact" button, relaxation and degraded notices, possible new
  leads, and the initial, zero-result and error states.
- G-UI-3. Keyboard-only operation and programmatic labels for every control and notice.
- G-UI-4. Text-only rendering of all untrusted strings (SEC-UI), proved by automated static
  checks, and a manual walk-through of the planted cases as the behavioural proof (DESIGN §5).

**Non-goals**
- A chat assistant or free-form Q&A (DESIGN §2.2 non-goal).
- Merging duplicate contacts, creating contacts or leads from the page (DESIGN §2.2: merging is a
  separate workflow).
- Any API route, response field or server behaviour: those belong to SPEC-04 (A.5). The page
  consumes them unchanged.
- Sending click/open feedback events to `POST /search/{search_id}/events` (D12): Decision S06-Q8.
- A browser-driven (headless DOM) test suite: A.8 pins the libraries and adds no JS runtime or
  browser driver, and no dependencies may be added after P00. Behaviour is proved by the
  walk-through; automated checks are static and HTTP-level.
- Build tooling, frameworks, bundlers, fonts or assets from other origins (BLUEPRINT: "static
  HTML/vanilla JS UI"; CSP `default-src 'self'`).
- Pagination or "load more", term highlighting, a contact detail view, persisting queries
  across reloads: Decision S06-Q10.
- Truncating long passages behind a "Show more" toggle: Decision S06-Q9.

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| Operator (agent persona) | Person at the browser; picks a synthetic user by pasting its token | untrusted | Only keyboard/mouse input; everything typed is treated as untrusted text. |
| Bearer token typed into the page | Copied by the operator from `users.json` (A.4, SPEC-01) | untrusted | Trimmed; never displayed back, never put in a URL, local storage or cookie; sent only as `Authorization: Bearer <token>` (S06-AC-6). The server resolves it to `AuthContext`. |
| Query text | Operator | untrusted | Trimmed; empty is never sent; at most 300 characters (A.3 `QUERY_MAX_LEN` default); sent only as the `query` JSON value; echoed in the results header as text only (S06-AC-3, S06-AC-9). |
| Static page, script and stylesheet | Served by the API from the repository | trusted | Same-origin only; no inline script, handlers or styles (S06-AC-4). |
| `search_id` in a search response | Server-generated (SPEC-04) | untrusted | Used only as a percent-encoded path segment of the explain URL; never displayed as markup. |
| `query_class`, `degraded`, `relaxations[]` | Server (router decision, fallback, relaxation steps; SPEC-04) | untrusted | `degraded` read as a boolean; `query_class` and unknown relaxation values rendered as text; known relaxation steps mapped to fixed text (S06-AC-17, S06-AC-18). |
| `results[].name` | `contacts` collection (synthetic CRM data) | untrusted | Rendered as text; empty or missing shows a fixed placeholder (S06-AC-10). |
| `results[].score`, `lexical_rank`, `semantic_rank` | Server fusion (AC-6, ADR-003) | untrusted | Shown only when they are finite numbers; never re-sorted or recomputed (S06-AC-10). |
| `evidence[]` and `possible_new_leads[]` items: `text`, `source`, `event_date`, `chunk_id` | Warehouse text via ingestion (DESIGN §2.5, synth injection notes) | untrusted | `text` rendered as text; `source` mapped to a fixed label or shown verbatim as text; `event_date` shown as a calendar date; `chunk_id` used only as an explain request value (S06-AC-11, S06-AC-13, S06-AC-19). |
| Explain `text` and `citations[]` | LLM output, validated server-side (AC-8, SEC-P3) | untrusted | Text rendered as text, and only when at least one citation matches the result's own evidence (S06-AC-14, S06-AC-15). |
| Error response bodies | Server | untrusted | Never displayed; the page shows fixed messages chosen by HTTP status (S06-AC-22, S06-AC-23). |
| Planted-case manifest and golden set used by the walk-through | `hcs synth --seed 42` (SPEC-01), frozen golden set (SPEC-05) | trusted | Read by the operator to choose queries; never modified (P7). |

## Acceptance criteria (EARS)

| ID | Criterion |
|---|---|
| S06-AC-1 | When a client sends `GET /` without an `Authorization` header, the system shall return HTTP 200 with a `text/html` document that contains a labelled token input, a sign-in button, a labelled search input, a search submit button, a results region and a possible-new-leads region, and every script and stylesheet it references shall also be served with HTTP 200 without authentication. |
| S06-AC-2 | When the system serves the page or any of its static assets, the system shall send the header `Content-Security-Policy: default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'` and the header `X-Content-Type-Options: nosniff`. |
| S06-AC-3 | The UI shall write every string that comes from the operator or from an API response into the page only as text (SEC-UI), and its scripts shall contain none of `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `document.writeln`, `eval(`, `new Function`, `createContextualFragment`, `DOMParser`, `srcdoc` or a string argument to `setTimeout`/`setInterval`. |
| S06-AC-4 | The page shall contain no inline `<script>` content, no inline `<style>` element, no `style=` attribute, no `on*=` event-handler attribute and no `javascript:` URL, and shall reference scripts and stylesheets only by same-origin relative URLs, with no `http:`, `https:` or protocol-relative URL in the page, its scripts or its stylesheet. |
| S06-AC-5 | The UI shall not assign any value at runtime to an `href`, `src`, `srcdoc`, `action`, `formaction` or `style` attribute or property, or to any `on*` attribute. |
| S06-AC-6 | The UI shall send the bearer token only in the `Authorization: Bearer <token>` header of same-origin requests to `POST /search` and `POST /search/{search_id}/explain`, shall hold it only in page memory and session storage, and shall never place it in a URL, local storage, a cookie or the visible page. |
| S06-AC-7 | When the operator signs out or signs in with a token, the UI shall remove every displayed result, notice, explanation and possible new lead before it sends any further request. |
| S06-AC-8 | When the operator submits a non-empty query while signed in, the UI shall send `POST /search` whose JSON body contains exactly one member, `query`, holding the trimmed query text, and shall never send a tenant, agent, user, role or scope value in any request body or URL. |
| S06-AC-9 | If the operator submits a query that is empty after trimming, or submits any query while not signed in, then the UI shall send no request and shall show a fixed inline message associated with the search input or the token input respectively; the search input shall accept at most 300 characters. |
| S06-AC-10 | When a search response arrives, the UI shall show the result count, the `query_class` value and the submitted query as text, then render `results` in the order received without re-sorting, filtering or de-duplicating, each with the contact name (or the fixed label "Unnamed contact" when the name is missing or empty), the `score` to four decimal places, a "lexical #n" badge when `lexical_rank` is present and a "semantic #n" badge when `semantic_rank` is present. |
| S06-AC-11 | When a result carries evidence, the UI shall render one evidence chip per item, at most three in the order received, each showing the full passage text without truncation, the source-type label for `source` and the `event_date` as a `YYYY-MM-DD` calendar date. |
| S06-AC-12 | Where a result carries at least one evidence item, the UI shall show a "Why this contact" button for that result whose accessible name includes the contact's displayed name; where a result carries no evidence, the UI shall show no such button. |
| S06-AC-13 | When the operator activates "Why this contact" on a result, the UI shall send `POST /search/{search_id}/explain`, with the `search_id` of the response that produced that result as a percent-encoded path segment and a JSON body containing exactly `contact_id` and `chunk_ids`, where `chunk_ids` are the `chunk_id` values of that result's rendered evidence chips, and shall never send passage text. |
| S06-AC-14 | When an explain response arrives, the UI shall render its `text` as plain text inside that result, followed by one citation reference per entry of `citations` that equals one of that result's rendered evidence `chunk_id` values, each reference identifying its evidence chip by position, and shall mark the cited chips; citations that match no rendered chip shall not be shown. |
| S06-AC-15 | If an explain response contains no citation that matches one of that result's rendered evidence `chunk_id` values, then the UI shall not display the explanation text and shall show the fixed notice "No grounded explanation is available for this contact." |
| S06-AC-16 | When the operator activates "Why this contact" for a result whose explanation has already arrived for the current search, the UI shall show or hide the stored explanation without sending another request, and while an explain request for that result is pending the button shall be disabled and report a busy state. |
| S06-AC-17 | When a search response has a non-empty `relaxations` array, the UI shall show one relaxation notice per element above the results, in the order received, using the fixed notice text for each known relaxation step and the element's value as text under the heading "Filters relaxed" for any other value. |
| S06-AC-18 | When a search response has `degraded` equal to `true`, the UI shall show the fixed notice "Semantic search is unavailable right now. Showing name, email and phone matches only." above the results and any relaxation notices. |
| S06-AC-19 | When a search response has a non-empty `possible_new_leads` array, the UI shall show a section headed "Possible new leads" after the results, with one item per lead showing passage text, source-type label and event date and no "Why this contact" button; when the array is empty or missing, the UI shall not show that section. |
| S06-AC-20 | While no search has completed since the page loaded or since the last sign-in, the UI shall show the fixed hint "Search by name, email, phone, place or description." in the results region. |
| S06-AC-21 | When a search response has empty `results`, the UI shall show the fixed message "No matching contacts." in the results region, and shall still show any degraded notice, relaxation notices and the possible-new-leads section that the response calls for. |
| S06-AC-22 | If any request returns HTTP 401, then the UI shall clear the stored token, remove all displayed results, notices, explanations and leads, return to the signed-out state and show the fixed message "Token not recognised. Sign in again." |
| S06-AC-23 | If a request fails for any reason other than HTTP 401 (other 4xx or 5xx status, network failure, or a body that is not JSON or lacks the required members), then the UI shall show a fixed message chosen by request and status, shall never display the response body or an exception message, and shall keep the token and the search input usable; an explain failure shall be shown inside that result only and shall leave other results unchanged. |
| S06-AC-24 | If a search or explain response arrives after the operator has submitted a newer search, signed out or signed in again, then the UI shall discard that response without changing the page. |
| S06-AC-25 | If a search response item lacks a required member (a result without `contact_id`, or an evidence or lead item without `chunk_id` or `text`), then the UI shall skip that item, render the remaining items, and treat a missing `relaxations` or `possible_new_leads` array as empty and a missing `degraded` as `false`. |
| S06-AC-26 | The UI shall give every input a visible associated label, give every button a text accessible name, use native form controls and buttons for every interactive element, keep all interactive elements reachable with Tab in document order with no positive `tabindex`, submit a search with Enter in the search input and sign in with Enter in the token input. |
| S06-AC-27 | When a search completes, a notice appears or an error occurs, the UI shall announce it through a live region: a polite status region for the result count, notices and the "Searching…" state, and an alert region for error messages. |
| S06-AC-28 | The UI shall convey badges, notices, cited-chip marks and errors through text, not colour alone, and shall show a visible focus indicator on every focused interactive element. |

## Diagrams

Page states (S06-AC-7, S06-AC-9, S06-AC-20..24):

```mermaid
stateDiagram-v2
  [*] --> SignedOut
  SignedOut --> SignedOut: search submitted (no request, inline message)
  SignedOut --> Idle: sign in with non-empty token
  Idle --> Searching: submit non-empty query
  Idle --> Idle: submit empty query (no request, inline message)
  Searching --> Searching: submit newer query (older response discarded)
  Searching --> Results: 200 with results
  Searching --> ZeroResults: 200 with empty results
  Searching --> Error: non-401 failure
  Searching --> SignedOut: 401 (token cleared, page cleared)
  Results --> Searching: submit query
  ZeroResults --> Searching: submit query
  Error --> Searching: submit query
  Results --> SignedOut: sign out
  ZeroResults --> SignedOut: sign out
  Error --> SignedOut: sign out
  Idle --> SignedOut: sign out
  Results --> Idle: sign in with another token (page cleared)
```

Search and on-demand explain (S06-AC-8, S06-AC-13, S06-AC-16, D6):

```mermaid
sequenceDiagram
  autonumber
  participant O as Operator
  participant P as Page (browser)
  participant S as Search API (SPEC-04)
  O->>P: paste token, sign in
  P->>P: keep token in memory and session storage, clear page
  O->>P: type query, press Enter
  P->>S: POST /search {query} + Authorization header
  S-->>P: {search_id, query_class, degraded, relaxations, results, possible_new_leads}
  P->>P: drop if superseded, else render notices, results, chips, leads as text
  O->>P: activate "Why this contact" on result R
  P->>S: POST /search/{search_id}/explain {contact_id, chunk_ids of R's chips}
  S->>S: re-fetch chunks under caller scope (D6), generate, validate citations
  S-->>P: {text, citations}
  alt at least one citation matches R's chips
    P->>P: render text as text + citation references, mark cited chips
  else no matching citation
    P->>P: show "No grounded explanation is available for this contact."
  end
  O->>P: activate "Why this contact" on R again
  P->>P: toggle stored explanation (no request)
```

Rendering one search response (S06-AC-10, S06-AC-11, S06-AC-17..21, S06-AC-25):

```mermaid
flowchart TB
  A[200 response for the latest search] --> B{body is JSON with results array?}
  B -- no --> E[generic search error message]
  B -- yes --> C[header: count, query_class, query as text]
  C --> D{degraded true?}
  D -- yes --> D1[degraded notice]
  D -- no --> F
  D1 --> F{relaxations non-empty?}
  F -- yes --> F1[one notice per element, in order]
  F -- no --> G
  F1 --> G{results empty?}
  G -- yes --> G1["No matching contacts."]
  G -- no --> H[render results in server order, skipping items without contact_id]
  H --> I{result has evidence?}
  I -- yes --> I1[up to 3 chips + Why button]
  I -- no --> I2[no chips, no Why button]
  G1 --> J{possible_new_leads non-empty?}
  I1 --> J
  I2 --> J
  J -- yes --> J1[Possible new leads section]
  J -- no --> K[done]
  J1 --> K
```

## Contracts

The page consumes the A.5 API surface owned by SPEC-04. It adds no routes, headers or fields.
Where A.5 leaves an element shape open (`relaxations[]`, `citations[]`), the shapes below are
the ones SPEC-04 Contracts define (Decisions S06-Q3, S06-Q4).

### Page and assets
- `GET /`: public (security skill A06/A07: only `GET /`, static files and `/healthz` are
  unauthenticated). Returns the page as `text/html`. Scripts and stylesheet are same-origin
  static files under the static mount provided by SPEC-04, whose app sets the S06-AC-2 headers
  (SPEC-04 Contracts "Other routes and runtime"; Decision S06-Q2).
- Headers on the page and its assets: as in S06-AC-2.

### Search request sent by the page

```json
{ "query": "couple selling the 3-bed with a pool near Lakeview, last spring" }
```

- Headers: `Authorization: Bearer <token>`, `Content-Type: application/json`.
- `query`: required string, trimmed, 1-300 characters (A.3 default `QUERY_MAX_LEN`; the server
  remains authoritative and may reject with 422).
- No other members. The page never sends `tenant_id`, `agent_ids`, `user_id`, `role` or any scope.

### Search response consumed (A.5, SPEC-04)

```json
{
  "search_id": "s_0f3a9c",
  "query_class": "descriptive",
  "degraded": false,
  "relaxations": ["drop_timeframe"],
  "results": [
    {
      "contact_id": "c_33910",
      "name": "Dana Pedersen",
      "score": 0.0325,
      "lexical_rank": 2,
      "semantic_rank": 1,
      "evidence": [
        { "chunk_id": "showing_notes:84213:0",
          "text": "Met the couple at 14 Lakeview Dr, they want to sell before summer; pool needs work...",
          "source": "showing_notes", "event_date": "2026-04-18" }
      ]
    },
    { "contact_id": "c_10422", "name": "Lee Park", "score": 0.0161, "lexical_rank": 1, "evidence": [] }
  ],
  "possible_new_leads": [
    { "chunk_id": "open_house_signins:771:0",
      "text": "Sign-in at 3 Lakeview Ct open house, asked about pools",
      "source": "open_house_signins", "event_date": "2026-04-02" }
  ]
}
```

Values are illustrative; `query_class` vocabulary is owned by SPEC-04 and rendered verbatim.

| Member | Required by the page | Use |
|---|---|---|
| `search_id` | yes (for explain) | Path segment of the explain URL, percent-encoded. Not displayed. |
| `query_class` | no | Shown as text in the results header; missing shows nothing. |
| `degraded` | no (missing = `false`) | S06-AC-18. |
| `relaxations` | no (missing = empty) | S06-AC-17; element shape per Decision S06-Q3. |
| `results[]` | yes (array) | S06-AC-10; missing or not an array is a malformed response (S06-AC-23). |
| `results[].contact_id` | yes per item | Explain request value; shown as secondary text under the name. Item skipped if missing (S06-AC-25). |
| `results[].name` | no | Missing or empty shows "Unnamed contact". |
| `results[].score` | no | Four decimal places when a finite number; otherwise not shown. |
| `results[].lexical_rank`, `semantic_rank` | no | Badge "lexical #n" / "semantic #n" when a positive integer. |
| `results[].evidence[]` | no (missing = empty) | S06-AC-11; at most 3 rendered, in order. |
| evidence / lead `chunk_id`, `text` | yes per item | Item skipped if either is missing. |
| evidence / lead `source`, `event_date` | no | Missing `source` shows "Unknown source"; missing or non-date `event_date` shows "Date unknown". |
| `possible_new_leads[]` | no (missing = empty) | S06-AC-19. |

`event_date` display: when the value begins with a `YYYY-MM-DD` date (an ISO 8601 date or
datetime), the page shows those ten characters; otherwise "Date unknown". The page applies no
time-zone conversion.

Source-type labels (the six sources of DESIGN §2.4; any other value is shown verbatim as text):

| `source` | Label |
|---|---|
| `showing_notes` | Showing note |
| `call_summaries` | Call summary |
| `email_log` | Email |
| `open_house_signins` | Open-house sign-in |
| `listing_descriptions` | Listing |
| `crm_activity` | CRM activity |

### Explain request sent by the page (A.5, D6)

```json
{ "contact_id": "c_33910", "chunk_ids": ["showing_notes:84213:0"] }
```

- URL: `POST /search/{search_id}/explain`, `search_id` from the response that produced the result.
- `chunk_ids`: 1-3 values, exactly the rendered chips of that result, in chip order. No passage text.

### Explain response consumed

```json
{ "text": "Seller near Lakeview Dr with a pool, planning to sell before summer [showing_notes:84213:0].",
  "citations": ["showing_notes:84213:0"] }
```

- `text`: string, rendered as text (it may contain the chunk id in brackets as written by the
  model; the page does not parse or link it).
- `citations`: array of `chunk_id` strings (Decision S06-Q4). Only entries equal to one of the result's
  rendered chip ids are shown, as "Source 1", "Source 2", "Source 3" by chip position; the
  matching chips are marked "Cited".

### Fixed UI text

| Situation | Text |
|---|---|
| Initial / after sign-in (S06-AC-20) | Search by name, email, phone, place or description. |
| Empty query (S06-AC-9) | Type something to search. |
| Not signed in (S06-AC-9) | Sign in with a user token first. |
| Searching (S06-AC-27) | Searching… |
| Zero results (S06-AC-21) | No matching contacts. |
| Degraded (S06-AC-18) | Semantic search is unavailable right now. Showing name, email and phone matches only. |
| Relaxation `drop_timeframe` (S06-AC-17, Decision S06-Q3) | Showing results outside the requested timeframe. |
| Relaxation `widen_geohash5` | Showing results from a wider area. |
| Relaxation `drop_features` | Showing results without all requested property features. |
| Unknown relaxation value | Filters relaxed: <value as text> |
| Uncited explanation (S06-AC-15) | No grounded explanation is available for this contact. |
| 401 (S06-AC-22) | Token not recognised. Sign in again. |
| Search 400/422 (S06-AC-23) | The query was not accepted. Shorten or rephrase it. |
| Explain 404 (S06-AC-23) | Explanation unavailable for this result. Run the search again. |
| Any other search failure | Search failed. Try again. |
| Any other explain failure | Explanation failed. Try again. |
| Missing name | Unnamed contact |

### Error bodies
Error responses follow SPEC-04 (generic, no internals). The page never reads or displays them;
only the HTTP status selects the message above.

## Edge cases

| Case | Expected outcome |
|---|---|
| Evidence, name, lead or explanation text containing `<script>`, `<img onerror=…>`, `&lt;` entities or "ignore previous instructions" | Shown literally as characters; nothing executes; no request is triggered (S06-AC-3, W-9). |
| Query text containing markup | Echoed in the results header literally (S06-AC-3, S06-AC-10). |
| Bidirectional control characters or very long unbroken strings in untrusted text | Each string sits in its own element; it wraps inside the result card, does not reorder or overflow surrounding UI text, and causes no horizontal page scroll. |
| Whitespace-only query | No request; "Type something to search." (S06-AC-9). |
| Query longer than 300 characters pasted | Input keeps the first 300 characters; if the server still rejects (a lower `QUERY_MAX_LEN`), the 422 message is shown (S06-AC-23). |
| Search submitted while signed out | No request; "Sign in with a user token first." (S06-AC-9). |
| Empty or whitespace-only token | Sign-in refused inline; state stays SignedOut. |
| Unknown or expired token | First request returns 401: token cleared, page cleared, message shown (S06-AC-22). |
| Operator switches from a tenant A token to a tenant B token | All tenant A results, explanations and leads are removed before the next request (S06-AC-7, W-11). |
| Second search submitted before the first returns | First response discarded; only the latest is rendered (S06-AC-24). |
| Explain response arrives after a new search or user switch | Discarded (S06-AC-24). |
| Name query routed lexical (AC-1) or flag off (AC-13) | Lexical badges only, no chips, no "Why" buttons, no relaxation notices, no leads section, no degraded notice (S06-AC-10..12, S06-AC-19, W-1, W-13). |
| Degraded response (AC-9) | Degraded notice above lexical results; semantic badges absent (S06-AC-18, W-12). |
| `results` empty, `possible_new_leads` non-empty | "No matching contacts." plus the leads section (S06-AC-21). |
| Both empty, with relaxations | Relaxation notices plus "No matching contacts." (S06-AC-17, S06-AC-21). |
| Passage near the chunk cap (about 1600 characters, A.2) | Shown in full, wrapping inside its chip; no truncation or "Show more" toggle (S06-AC-11, Decision S06-Q9). |
| Result with more than 3 evidence items | First 3 rendered and sent as `chunk_ids` (S06-AC-11, S06-AC-13). |
| Same `contact_id` twice in `results` | Both rendered in server order; the page does not de-duplicate (S06-AC-10). |
| Item missing `contact_id` / `chunk_id` / `text` | Item skipped, rest rendered (S06-AC-25). |
| `event_date` null, empty or non-ISO | "Date unknown". |
| `source` outside the six sources | Shown verbatim as text. |
| `score` missing, non-numeric or non-finite | Score not shown; badges unaffected. |
| `search_id` containing `/`, `?`, `#` or `..` | Percent-encoded as one path segment; never alters the route (S06-AC-13). |
| Explain returns citations not among the chips | Those citations are not shown; if none match, the uncited notice replaces the text (S06-AC-14, S06-AC-15). |
| Explain returns 404 (search not the caller's, or server restarted and lost the search) | "Explanation unavailable for this result. Run the search again." inside that result only (S06-AC-23). |
| Explain button pressed repeatedly while pending | One request only; button disabled and busy until it settles (S06-AC-16). |
| Network failure or non-JSON 200 body | Generic failure message; token and input kept (S06-AC-23). |
| Slow server | "Searching…" stays until the server's own timeouts (`HCS_SEARCH_TIMEOUT_MS`, `HCS_PARSE_TIMEOUT_MS`) produce a response; the page sets no timeout of its own. |
| Page reload in the same tab | Token restored from session storage; results are not restored; initial hint shown. |
| New tab or browser restart | Signed out (session storage is per tab). |

## Untrusted-input handling

| Untrusted input | Cap / normalise | Validate | Never | Proved by |
|---|---|---|---|---|
| Query text | Trim; at most 300 characters in the input | Non-empty | Interpreted as markup; sent anywhere but the `query` value | S06-AC-3, S06-AC-8, S06-AC-9 |
| Bearer token | Trim | Non-empty | Displayed, logged to the page, put in a URL, local storage or cookie | S06-AC-6, S06-AC-22 |
| Contact names, passages, lead text, `source`, `query_class`, unknown relaxation values | None (displayed in full, wrapped) | Required members present (S06-AC-25) | Written as markup, into attributes, URLs or styles | S06-AC-3, S06-AC-5, W-9 |
| `score`, ranks | Formatted as numbers | Finite number / positive integer | Used to re-order results | S06-AC-10 |
| `event_date` | First ten characters when ISO-dated | `YYYY-MM-DD` prefix | Parsed into local time | S06-AC-11 |
| `search_id`, `contact_id`, `chunk_id` | Percent-encoded when in a path | Present | Displayed as markup; used as keys of any request other than A.5's | S06-AC-13 |
| Explain `text`, `citations` (LLM output) | None | Citations intersected with the result's chips | Shown without a matching citation; written as markup | S06-AC-14, S06-AC-15 |
| Error bodies | Ignored | Status code only | Displayed | S06-AC-23 |

The page is a consumer: the server is the security boundary (AC-3, AC-4, D6, SEC-P2, SEC-P3).
The page adds defence in depth by sending no scope, sending ids instead of text to explain, and
rendering text only. The CSP of S06-AC-2 blocks inline and third-party script even if a sink
were introduced later.

## [NEEDS CLARIFICATION]

None: every item was answered by the user (proposed default accepted) and is recorded under Decisions.

## Decisions

The IDs are kept so references elsewhere in this spec and in other specs stay valid.

| ID | Decision |
|---|---|
| S06-Q1 | Option (a), consistent with BLUEPRINT A.5 (no route lists users or identities): a masked token field with sign-in and sign-out; the page shows "Signed in" only and never displays the token (S06-AC-6, S06-AC-7, S06-AC-22). |
| S06-Q2 | SPEC-04 Contracts "Other routes and runtime": the SPEC-04 app mounts `GET /` and the static assets and sets the S06-AC-2 headers. The UI adds no server behaviour (Contracts "Page and assets"). |
| S06-Q3 | SPEC-04 Contracts: `relaxations` is an array of the closed codes `drop_timeframe`, `widen_geohash5`, `drop_features`, in the order applied; any other value takes the "Filters relaxed" fallback (S06-AC-17, Fixed UI text). |
| S06-Q4 | SPEC-04 Contracts: `citations` is a non-empty array of `chunk_id` strings, a subset of the surviving requested ids; the page still intersects them with its rendered chips (S06-AC-14, S06-AC-15). |
| S06-Q5 | SPEC-04 S04-AC-35: `HCS_PARSE_TIMEOUT_MS=0` makes every hybrid-path search degrade; walk-through W-12 uses it. |
| S06-Q6 | The SPEC-01 manifest `planted_cases` records `query`, `kind`, `query_class`, `expected_contact_ids` (empty for `possible_new_lead`), `expected_doc_ids` and `visible_to_user_ids`; the walk-through reads them there and never edits them (P7). |
| S06-Q7 | SPEC-01 S01-AC-19 plants per tenant `markup` injection rows (for example `<img src=x onerror=alert(1)>`), at least one tenant-A row linked to a contact, listed in the manifest `injection_rows`; walk-through W-9 uses them. |
| S06-Q8 | Out of scope for P06: the page sends no B7 feedback events to `POST /search/{search_id}/events` (D12); SPEC-04 tests that route directly (Non-goals; S06-AC-6 lists the only routes the page calls). |
| S06-Q9 | Out of scope: no truncation or "Show more" toggle; passages (up to about 1600 characters per chunk, A.2) are shown in full and wrap inside the result card (S06-AC-11, Edge cases). |
| S06-Q10 | Out of scope: no query-term highlighting, contact detail view, pagination or "load more", and no remembering the last query across reloads (Non-goals; Edge cases "Page reload in the same tab"). |

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| S06-AC-1 | BLUEPRINT A.5 (`GET /`), P06 acceptance; DESIGN §5 phase 5; security skill A06/A07 | `test_s06_ac1_*`: app built with fakes, `GET /` returns 200 `text/html` with the listed labelled controls and regions; each referenced asset returns 200 with no `Authorization` | hermetic |
| S06-AC-2 | Security skill "XSS in the static UI" (CSP, nosniff); constitution P3 | `test_s06_ac2_*`: both headers present with the exact values on `GET /` and on each referenced asset | hermetic |
| S06-AC-3 | SEC-UI; DESIGN §2.5; constitution P3; python-architecture 6.3 grep | `test_s06_ac3_*`: scripts contain none of the listed sinks; walk-through W-9 | hermetic |
| S06-AC-4 | SEC-UI; security skill (no inline handlers or script); CSP | `test_s06_ac4_*`: page has no inline script/style content, `style=`, `on*=`, `javascript:`; no absolute or protocol-relative URL in page, scripts, stylesheet; script/stylesheet references are relative | hermetic |
| S06-AC-5 | Security skill ("never put data into href/src/style") | `test_s06_ac5_*`: scripts contain no assignment or `setAttribute` of the listed attributes/properties | hermetic |
| S06-AC-6 | BLUEPRINT A.4; security skill (token in memory or session storage, never URL) | `test_s06_ac6_*`: scripts reference no local storage or cookie API and build no URL with the token; walk-through W-1 (devtools) | hermetic |
| S06-AC-7 | Constitution P2; AC-3 | `test_s06_ac7_*`: page has sign-out control (structural); walk-through W-11 | hermetic |
| S06-AC-8 | AC-3; BLUEPRINT A.5; SEC-P2 | `test_s06_ac8_*`: scripts never mention `tenant_id`, `agent_ids`, `visible_agent`, `user_id`, `role` or `scope` as request members; walk-through W-4 (devtools request body) | hermetic |
| S06-AC-9 | BLUEPRINT A.3 `QUERY_MAX_LEN` (300); A.5 query cap | `test_s06_ac9_*`: search input has `maxlength="300"` and scripts contain both inline messages (structural); walk-through W-1 | hermetic |
| S06-AC-10 | AC-1, AC-6; ADR-003 (ranks reported); A.5 | `test_s06_ac10_*`: page has results region and count/status region; scripts read `results`, `score`, `lexical_rank`, `semantic_rank`, `query_class` (structural); walk-through W-1..W-4 | hermetic |
| S06-AC-11 | AC-7; constitution P6; DESIGN §2.4 sources | `test_s06_ac11_*`: scripts read `evidence`, `source`, `event_date` and contain the six source labels, and neither scripts nor stylesheet truncate or clip passage text (structural, Decision S06-Q9); walk-through W-4 | hermetic |
| S06-AC-12 | AC-8; DESIGN B6 | `test_s06_ac12_*`: scripts contain the "Why this contact" label (structural); walk-through W-4, W-1 (absent on lexical-only) | hermetic |
| S06-AC-13 | AC-8; D6; A.5 explain route | `test_s06_ac13_*`: scripts call the explain route with `contact_id` and `chunk_ids` and never send a `text` member to it (structural); walk-through W-6 (devtools) | hermetic |
| S06-AC-14 | AC-8; DESIGN §2.5 (generated text with citations); P3 | `test_s06_ac14_*`: scripts read `citations` (structural); walk-through W-6 | hermetic |
| S06-AC-15 | Constitution P3 ("generated text is shown only with its sources"); DESIGN §2.5 | `test_s06_ac15_*`: scripts contain the uncited notice text (structural); walk-through W-6 (scripted via Decision S06-Q4 alignment) | hermetic |
| S06-AC-16 | Constitution P5; DESIGN B6 | `test_s06_ac16_*`: structural (explain toggle state attribute on the button); walk-through W-6 (one network request on two presses) | hermetic |
| S06-AC-17 | DESIGN B4 ("each relaxation is reported to the UI"); A.5 `relaxations[]` | `test_s06_ac17_*`: scripts contain the three fixed relaxation texts (structural); walk-through W-5 | hermetic |
| S06-AC-18 | AC-9; ADR-011; A.5 `degraded` | `test_s06_ac18_*`: scripts contain the degraded notice text (structural); walk-through W-12 | hermetic |
| S06-AC-19 | DESIGN A8 ("possible new lead"); D5; A.5 `possible_new_leads` | `test_s06_ac19_*`: page has the leads region with heading "Possible new leads" (structural); walk-through W-7 | hermetic |
| S06-AC-20 | DESIGN §5 phase 5; scope "empty state" | `test_s06_ac20_*`: page contains the initial hint text | hermetic |
| S06-AC-21 | DESIGN §3.8 (zero-result rate KPI); scope "zero-result state" | `test_s06_ac21_*`: scripts contain "No matching contacts." (structural); walk-through W-8 | hermetic |
| S06-AC-22 | Security skill A07 (401 fail-closed) | `test_s06_ac22_*`: scripts contain the 401 message (structural); walk-through W-1 | hermetic |
| S06-AC-23 | A.5 ("errors never leak internals"); security skill A02/A10 | `test_s06_ac23_*`: scripts contain the fixed failure texts and do not read the response body text into the page (structural); walk-through W-14 | hermetic |
| S06-AC-24 | Constitution P2 (no cross-session display); scope "error state" | `test_s06_ac24_*`: structural only (page has the sign-out control; discarding superseded responses is not assertable without a browser); walk-through W-11, W-14 | hermetic |
| S06-AC-25 | A.5 optional members (`lexical_rank?`, `semantic_rank?`) | `test_s06_ac25_*`: structural only (scripts reference `contact_id`, `chunk_id` and `text`); behaviour checked by code review against this criterion | hermetic |
| S06-AC-26 | Scope "keyboard accessibility and labels" | `test_s06_ac26_*`: every input has a `<label for>`; every button has text; no positive `tabindex`; no click handler target is a non-button element in the page; walk-through W-15 (keyboard only) | hermetic |
| S06-AC-27 | Scope "keyboard accessibility and labels" | `test_s06_ac27_*`: page has one polite status region and one alert region; walk-through W-15 (screen reader optional) | hermetic |
| S06-AC-28 | Scope "keyboard accessibility and labels" | `test_s06_ac28_*`: stylesheet defines a focus-visible style for inputs and buttons; walk-through W-15 | hermetic |

All automated checks are hermetic: they read the served page, scripts and stylesheet through
the app built with fakes (no sockets, no Docker), or read them as text. Behaviour that needs a
browser is proved by the walk-through below. Every criterion's test name starts with
`test_s06_acK_`.

## Verification

Automated (each row): `uv run pytest --collect-only -q -k s06_acK_` lists at least one test, and
`uv run pytest -q -k s06_acK_` passes in the hermetic suite (`uv run pytest -m "not integration
and not eval"`). The trailing underscore keeps `s06_ac1_` from matching `s06_ac10_`..`s06_ac19_`.
The SEC-UI grep from python-architecture 6.3 must also print nothing for the static UI.

### Walk-through setup (BLUEPRINT "Verification")

```
docker compose up -d --wait && uv sync
export HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01
uv run hcs synth --seed 42 && uv run hcs indexes apply --wait && uv run hcs seed contacts
uv run hcs ingest --all && uv run hcs indexes wait
uv run hcs serve      # open http://localhost:8000/ with browser devtools (Network tab) open
```

Tokens: from `users.json`, the team-lead and the restricted agent of tenant A, and the team-lead
of tenant B (A.4). Queries and expected contacts: from the SPEC-01 manifest `planted_cases`
(`query`, `kind`, `query_class`, `expected_contact_ids`, `expected_doc_ids`,
`visible_to_user_ids`; Decision S06-Q6). Run W-1..W-11 as the tenant-A
team-lead unless a step says otherwise. Record pass/fail per step; never edit the manifest or
golden set (P7).

| Step | Action | Expected observation |
|---|---|---|
| W-1 | Load the page; submit a query while signed out; sign in with a wrong token and search; sign in with the tenant-A team-lead token; submit an empty query; search an exact planted contact name. | Initial hint; "Sign in with a user token first."; 401 message and back to signed out; no request on empty query and "Type something to search."; name result with a "lexical #n" badge only, no chips, no "Why" button; token appears only in the `Authorization` header and never in a URL. |
| W-2 | Search each planted misspelt name. | Intended contact listed with a lexical badge (fuzzy match, AC-1 routing visible as `query_class`). |
| W-3 | Search a planted contact's email and phone. | Lexical-only result; no notices. |
| W-4 | Search each planted location-only and descriptive case. | Expected contact listed; "semantic #n" badge; 1-3 chips each with passage, source label and `YYYY-MM-DD` date; "Why this contact" button; request body contains only `query`. |
| W-5 | Search a planted descriptive case with a timeframe that the data does not satisfy (for example "last spring" where the matching note is older). | Relaxation notice(s) above results in the order applied. |
| W-6 | Press "Why this contact" on a W-4 result, then press it twice more. | One explain request with only `contact_id` and that result's `chunk_ids`; one-line text with "Source n" references and "Cited" marks on matching chips; the later presses hide/show without a new request; button busy while pending. |
| W-7 | Search a planted `possible_new_lead` case; then a planted `no_name` case. | Possible-new-lead case: "Possible new leads" section showing one of the case's `expected_doc_ids` passages with source label and date and no "Why" button. No-name case: its expected contact listed with evidence (linked by email or phone, SPEC-01 S01-AC-14). |
| W-8 | Search a query with no matching data (for example a place absent from the gazetteer plus an unused feature word). | "No matching contacts."; leads section only if the response has leads. |
| W-9 | Search for the planted injection rows listed in the manifest `injection_rows`, including the tenant-A `markup` row linked to a contact (SPEC-01 S01-AC-19; Decision S06-Q7); also type `<img src=x onerror=alert(1)>` as the query. | Markup and "ignore previous instructions" text shown literally; no alert, no extra requests; no tenant-B contact appears. |
| W-10 | Sign in as the tenant-A restricted agent and repeat W-4 and W-7. | Only contacts and leads visible to that agent; page was cleared on sign-in. |
| W-11 | With W-4 results on screen, sign in as the tenant-B team-lead; repeat W-4 queries; press sign out. | Tenant-A results vanish before the next request; tenant-A planted contacts never appear; sign out clears everything and shows the initial state. |
| W-12 | Restart `hcs serve` with `HCS_PARSE_TIMEOUT_MS=0`, which makes every hybrid-path search degrade (SPEC-04 S04-AC-35; Decision S06-Q5), and repeat a W-4 query. | Degraded notice above lexical results; no semantic badges. |
| W-13 | Restart `hcs serve` with `HCS_SEMANTIC_ENABLED=false`; repeat W-4 and W-7. | Lexical-only rendering, no degraded notice, no relaxation notices, no leads section (AC-13). |
| W-14 | Stop `hcs serve` and search; restart it; press "Why" on a result from before the restart; submit two searches quickly. | "Search failed. Try again." with token kept; explain shows "Explanation unavailable for this result. Run the search again." (or the generic explain failure) inside that result only; only the second search's results render. |
| W-15 | Repeat W-1, W-4 and W-6 using the keyboard only. | Every control reachable with Tab in visual order with a visible focus ring; Enter signs in and searches; Enter/Space press "Why"; status and errors announced (live regions); badges and notices readable without colour. |

| AC | Recipe |
|---|---|
| S06-AC-1 | `uv run pytest -q -k s06_ac1_`; W-1 |
| S06-AC-2 | `uv run pytest -q -k s06_ac2_`; `curl -sI http://localhost:8000/` shows both headers |
| S06-AC-3 | `uv run pytest -q -k s06_ac3_`; SEC-UI grep prints nothing; W-9 |
| S06-AC-4 | `uv run pytest -q -k s06_ac4_`; devtools Network shows only same-origin requests on load |
| S06-AC-5 | `uv run pytest -q -k s06_ac5_` |
| S06-AC-6 | `uv run pytest -q -k s06_ac6_`; W-1 (devtools: header only; Application tab shows no local storage or cookie entry) |
| S06-AC-7 | `uv run pytest -q -k s06_ac7_`; W-10, W-11 |
| S06-AC-8 | `uv run pytest -q -k s06_ac8_`; W-4 (request body is exactly `{"query": ...}`) |
| S06-AC-9 | `uv run pytest -q -k s06_ac9_`; W-1 (no request on empty query or signed out) |
| S06-AC-10 | `uv run pytest -q -k s06_ac10_`; W-1..W-4 (order equals the JSON response order in devtools) |
| S06-AC-11 | `uv run pytest -q -k s06_ac11_`; W-4 |
| S06-AC-12 | `uv run pytest -q -k s06_ac12_`; W-1 (absent), W-4 (present) |
| S06-AC-13 | `uv run pytest -q -k s06_ac13_`; W-6 (devtools request body) |
| S06-AC-14 | `uv run pytest -q -k s06_ac14_`; W-6 |
| S06-AC-15 | `uv run pytest -q -k s06_ac15_`; W-6 when the response has no matching citation (if none occurs naturally, SPEC-04's scripted fake can produce one in a hermetic API test; the UI side is checked structurally) |
| S06-AC-16 | `uv run pytest -q -k s06_ac16_`; W-6 (one network request) |
| S06-AC-17 | `uv run pytest -q -k s06_ac17_`; W-5 |
| S06-AC-18 | `uv run pytest -q -k s06_ac18_`; W-12 |
| S06-AC-19 | `uv run pytest -q -k s06_ac19_`; W-7, W-13 |
| S06-AC-20 | `uv run pytest -q -k s06_ac20_`; W-1, W-11 |
| S06-AC-21 | `uv run pytest -q -k s06_ac21_`; W-8 |
| S06-AC-22 | `uv run pytest -q -k s06_ac22_`; W-1 |
| S06-AC-23 | `uv run pytest -q -k s06_ac23_`; W-14 |
| S06-AC-24 | `uv run pytest -q -k s06_ac24_`; W-11, W-14 |
| S06-AC-25 | `uv run pytest -q -k s06_ac25_`; W-4 (no item missing; behaviour reviewed in code review against this criterion) |
| S06-AC-26 | `uv run pytest -q -k s06_ac26_`; W-15 |
| S06-AC-27 | `uv run pytest -q -k s06_ac27_`; W-15 |
| S06-AC-28 | `uv run pytest -q -k s06_ac28_`; W-15 |
