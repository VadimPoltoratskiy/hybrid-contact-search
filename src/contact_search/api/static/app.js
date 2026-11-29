// Contact search page (SPEC-06). Vanilla JS, one strict-mode IIFE, no globals.
// Every string from the operator or the server is written with textContent only (SEC-UI).
(function () {
  "use strict";

  const MESSAGES = Object.freeze({
    hint: "Search by name, email, phone, place or description.",
    emptyQuery: "Type something to search.",
    signInFirst: "Sign in with a user token first.",
    searching: "Searching…",
    noResults: "No matching contacts.",
    degraded: "Semantic search is unavailable right now. Showing name, email and phone matches only.",
    relaxedPrefix: "Filters relaxed: ",
    uncited: "No grounded explanation is available for this contact.",
    unauthorized: "Token not recognised. Sign in again.",
    queryRejected: "The query was not accepted. Shorten or rephrase it.",
    explainGone: "Explanation unavailable for this result. Run the search again.",
    searchFailed: "Search failed. Try again.",
    explainFailed: "Explanation failed. Try again.",
    unnamed: "Unnamed contact",
    unknownSource: "Unknown source",
    unknownDate: "Date unknown",
    signedIn: "Signed in",
    signedOut: "Signed out",
    why: "Why this contact",
    cited: "Cited",
    resultOne: " result",
    resultMany: " results",
    forQuery: " for ",
    queryType: " · type ",
    contactIdLabel: "Contact ID ",
    scoreLabel: "Score ",
    sourcesLabel: "Sources: ",
  });

  const RELAXATION_TEXT = new Map([
    ["drop_timeframe", "Showing results outside the requested timeframe."],
    ["widen_geohash5", "Showing results from a wider area."],
    ["drop_features", "Showing results without all requested property features."],
  ]);

  const SOURCE_LABELS = new Map([
    ["showing_notes", "Showing note"],
    ["call_summaries", "Call summary"],
    ["email_log", "Email"],
    ["open_house_signins", "Open-house sign-in"],
    ["listing_descriptions", "Listing"],
    ["crm_activity", "CRM activity"],
  ]);

  const MAX_CHIPS = 3;
  const STORAGE_KEY = "hcs_auth";
  const DATE_PREFIX = /^(\d{4}-\d{2}-\d{2})/;
  const NETWORK_FAILURE = Object.freeze({ status: 0, data: undefined });

  let authToken = "";
  let generation = 0;
  let explainEntries = [];
  let panelCounter = 0;

  const signinForm = document.getElementById("signin-form");
  const tokenInput = document.getElementById("token-input");
  const signoutButton = document.getElementById("signout-button");
  const signinState = document.getElementById("signin-state");
  const tokenMsg = document.getElementById("token-msg");
  const searchForm = document.getElementById("search-form");
  const searchInput = document.getElementById("search-input");
  const searchMsg = document.getElementById("search-msg");
  const alertRegion = document.getElementById("alert");
  const summary = document.getElementById("summary");
  const degradedNotice = document.getElementById("degraded-notice");
  const relaxationList = document.getElementById("relaxations");
  const hint = document.getElementById("hint");
  const noResults = document.getElementById("no-results");
  const resultList = document.getElementById("result-list");
  const leadsSection = document.getElementById("leads");
  const leadList = document.getElementById("lead-list");

  // ---- small helpers -------------------------------------------------------

  function withText(node, className, text) {
    if (className !== "") {
      node.className = className;
    }
    node.textContent = text;
    return node;
  }

  function untrustedSpan(text) {
    return withText(document.createElement("span"), "untrusted", text);
  }

  function isObject(v) {
    return typeof v === "object" && v !== null && !Array.isArray(v);
  }

  function isNonEmptyString(v) {
    return typeof v === "string" && v !== "";
  }

  function isOk(reply) {
    return reply.status >= 200 && reply.status <= 299;
  }

  function sourceLabel(source) {
    if (!isNonEmptyString(source)) {
      return MESSAGES.unknownSource;
    }
    return SOURCE_LABELS.has(source) ? SOURCE_LABELS.get(source) : source;
  }

  function displayDate(eventDate) {
    if (typeof eventDate !== "string") {
      return MESSAGES.unknownDate;
    }
    const match = DATE_PREFIX.exec(eventDate);
    return match === null ? MESSAGES.unknownDate : match[1];
  }

  // ---- session storage (may throw: private mode, disabled storage) ---------

  function storageRead() {
    try {
      const value = window.sessionStorage.getItem(STORAGE_KEY);
      return typeof value === "string" ? value : "";
    } catch (_err) {
      return "";
    }
  }

  function storageWrite(value) {
    try {
      window.sessionStorage.setItem(STORAGE_KEY, value);
    } catch (_err) {
      // Memory only.
    }
  }

  function storageClear() {
    try {
      window.sessionStorage.removeItem(STORAGE_KEY);
    } catch (_err) {
      // Memory only.
    }
  }

  // ---- view state ----------------------------------------------------------

  function resetView() {
    summary.textContent = "";
    degradedNotice.textContent = "";
    degradedNotice.hidden = true;
    relaxationList.textContent = "";
    relaxationList.hidden = true;
    alertRegion.textContent = "";
    resultList.textContent = "";
    leadList.textContent = "";
    leadsSection.hidden = true;
    noResults.textContent = "";
    noResults.hidden = true;
    tokenMsg.textContent = "";
    searchMsg.textContent = "";
    hint.textContent = MESSAGES.hint;
    hint.hidden = false;
    explainEntries = [];
  }

  function showSignedIn() {
    signinState.textContent = MESSAGES.signedIn;
    signoutButton.hidden = false;
  }

  function showSignedOut() {
    signinState.textContent = MESSAGES.signedOut;
    signoutButton.hidden = true;
  }

  function signIn(token) {
    const trimmed = token.trim();
    if (trimmed === "") {
      tokenMsg.textContent = MESSAGES.signInFirst;
      return;
    }
    generation += 1;
    resetView();
    authToken = trimmed;
    storageWrite(trimmed);
    tokenInput.value = "";
    showSignedIn();
  }

  function signOut() {
    generation += 1;
    resetView();
    authToken = "";
    storageClear();
    showSignedOut();
  }

  function handleUnauthorized() {
    signOut();
    alertRegion.textContent = MESSAGES.unauthorized;
    tokenMsg.textContent = MESSAGES.unauthorized;
  }

  // ---- requests ------------------------------------------------------------

  function isUsableSearchId(v) {
    return typeof v === "string" && v !== "" && v !== "." && v !== "..";
  }

  function explainUrl(searchId) {
    return "/search/" + encodeURIComponent(searchId) + "/explain";
  }

  // The single network call. Error bodies, status text and exceptions are never read.
  async function apiPost(path, body) {
    let res;
    try {
      res = await fetch(path, {
        method: "POST",
        headers: {
          Authorization: "Bearer " + authToken,
          "Content-Type": "application/json",
        },
        body: body,
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
      });
    } catch (_err) {
      return NETWORK_FAILURE;
    }
    if (res.status < 200 || res.status > 299) {
      return { status: res.status, data: undefined };
    }
    try {
      return { status: res.status, data: await res.json() };
    } catch (_err) {
      return { status: res.status, data: undefined };
    }
  }

  // ---- search --------------------------------------------------------------

  function showSearchFailure(text) {
    resetView();
    alertRegion.textContent = text;
  }

  async function onSearchSubmit(event) {
    event.preventDefault();
    tokenMsg.textContent = "";
    searchMsg.textContent = "";
    if (authToken === "") {
      tokenMsg.textContent = MESSAGES.signInFirst;
      return;
    }
    const q = searchInput.value.trim();
    if (q === "") {
      searchMsg.textContent = MESSAGES.emptyQuery;
      return;
    }
    generation += 1;
    const gen = generation;
    alertRegion.textContent = "";
    summary.textContent = MESSAGES.searching;
    const reply = await apiPost("/search", JSON.stringify({ query: q }));
    if (gen !== generation) {
      return;
    }
    if (reply.status === 401) {
      handleUnauthorized();
      return;
    }
    if (reply.status === 400 || reply.status === 422) {
      showSearchFailure(MESSAGES.queryRejected);
      return;
    }
    const data = reply.data;
    if (
      !isOk(reply) ||
      !isObject(data) ||
      !Array.isArray(data.results) ||
      !isUsableSearchId(data.search_id)
    ) {
      showSearchFailure(MESSAGES.searchFailed);
      return;
    }
    renderSearch(data, q, gen);
  }

  // ---- rendering -----------------------------------------------------------

  function validPassages(items) {
    const kept = [];
    if (!Array.isArray(items)) {
      return kept;
    }
    for (const item of items) {
      if (isObject(item) && isNonEmptyString(item.chunk_id) && isNonEmptyString(item.text)) {
        kept.push(item);
      }
    }
    return kept;
  }

  function renderSummary(count, queryClass, query) {
    summary.textContent = "";
    const countText = String(count) + (count === 1 ? MESSAGES.resultOne : MESSAGES.resultMany);
    summary.appendChild(withText(document.createElement("span"), "count", countText));
    summary.appendChild(withText(document.createElement("span"), "", MESSAGES.forQuery));
    summary.appendChild(untrustedSpan(query));
    if (typeof queryClass === "string") {
      summary.appendChild(withText(document.createElement("span"), "", MESSAGES.queryType));
      summary.appendChild(untrustedSpan(queryClass));
    }
  }

  function renderRelaxations(relaxations) {
    for (const value of relaxations) {
      const item = document.createElement("li");
      if (typeof value === "string" && RELAXATION_TEXT.has(value)) {
        item.textContent = RELAXATION_TEXT.get(value);
      } else {
        item.appendChild(withText(document.createElement("span"), "", MESSAGES.relaxedPrefix));
        item.appendChild(untrustedSpan(String(value)));
      }
      relaxationList.appendChild(item);
    }
    relaxationList.hidden = relaxations.length === 0;
  }

  function passageMeta(item) {
    const meta = withText(document.createElement("p"), "chip-meta", "");
    meta.appendChild(untrustedSpan(sourceLabel(item.source)));
    meta.appendChild(withText(document.createElement("span"), "", " · "));
    meta.appendChild(withText(document.createElement("span"), "", displayDate(item.event_date)));
    return meta;
  }

  function renderChip(item) {
    const chip = withText(document.createElement("li"), "chip", "");
    chip.appendChild(withText(document.createElement("p"), "chip-text untrusted", item.text));
    const meta = passageMeta(item);
    const mark = withText(document.createElement("strong"), "cited-mark", MESSAGES.cited);
    mark.hidden = true;
    meta.appendChild(mark);
    chip.appendChild(meta);
    return { node: chip, mark: mark };
  }

  function renderBadges(result, card) {
    const meta = withText(document.createElement("p"), "meta", "");
    const score = result.score;
    if (typeof score === "number" && Number.isFinite(score)) {
      const text = MESSAGES.scoreLabel + score.toFixed(4);
      meta.appendChild(withText(document.createElement("span"), "score", text));
    }
    const lexical = result.lexical_rank;
    if (Number.isInteger(lexical) && lexical > 0) {
      const text = "lexical #" + String(lexical);
      meta.appendChild(withText(document.createElement("span"), "badge", text));
    }
    const semantic = result.semantic_rank;
    if (Number.isInteger(semantic) && semantic > 0) {
      const text = "semantic #" + String(semantic);
      meta.appendChild(withText(document.createElement("span"), "badge", text));
    }
    if (meta.childNodes.length > 0) {
      card.appendChild(meta);
    }
  }

  function renderCard(result, searchId) {
    const card = withText(document.createElement("li"), "card", "");
    const name = isNonEmptyString(result.name) ? result.name : MESSAGES.unnamed;
    card.appendChild(withText(document.createElement("h3"), "untrusted", name));
    const idLine = withText(document.createElement("p"), "contact-id", MESSAGES.contactIdLabel);
    idLine.appendChild(untrustedSpan(result.contact_id));
    card.appendChild(idLine);
    renderBadges(result, card);

    const evidence = validPassages(result.evidence).slice(0, MAX_CHIPS);
    if (evidence.length === 0) {
      return card;
    }
    const chipList = withText(document.createElement("ul"), "chips", "");
    const chips = [];
    const chipIds = [];
    for (const item of evidence) {
      const chip = renderChip(item);
      chipList.appendChild(chip.node);
      chips.push(chip);
      chipIds.push(item.chunk_id);
    }
    card.appendChild(chipList);

    panelCounter += 1;
    const panelId = "explain-panel-" + String(panelCounter);
    const whyButton = withText(document.createElement("button"), "why", MESSAGES.why);
    whyButton.type = "button";
    whyButton.appendChild(withText(document.createElement("span"), "visually-hidden", ": " + name));
    whyButton.setAttribute("aria-expanded", "false");
    whyButton.setAttribute("aria-controls", panelId);
    const panel = withText(document.createElement("div"), "panel", "");
    panel.id = panelId;
    panel.hidden = true;
    card.appendChild(whyButton);
    card.appendChild(panel);

    const entry = {
      searchId: searchId,
      contactId: result.contact_id,
      chunkIds: chipIds,
      button: whyButton,
      panel: panel,
      chips: chips,
      citedMarks: [],
      status: "idle",
    };
    explainEntries.push(entry);
    whyButton.addEventListener("click", function () {
      onWhy(entry);
    });
    return card;
  }

  function renderLeads(leads) {
    for (const lead of leads) {
      const item = withText(document.createElement("li"), "lead", "");
      item.appendChild(withText(document.createElement("p"), "chip-text untrusted", lead.text));
      item.appendChild(passageMeta(lead));
      leadList.appendChild(item);
    }
    leadsSection.hidden = leads.length === 0;
  }

  function renderSearch(data, query, gen) {
    if (gen !== generation) {
      return;
    }
    resetView();
    hint.hidden = true;
    const degraded = data.degraded === true;
    const relaxations = Array.isArray(data.relaxations) ? data.relaxations : [];
    const leads = validPassages(data.possible_new_leads);

    let rendered = 0;
    for (const result of data.results) {
      if (!isObject(result) || !isNonEmptyString(result.contact_id)) {
        continue;
      }
      resultList.appendChild(renderCard(result, data.search_id));
      rendered += 1;
    }

    renderSummary(rendered, data.query_class, query);
    if (degraded) {
      degradedNotice.textContent = MESSAGES.degraded;
      degradedNotice.hidden = false;
    }
    renderRelaxations(relaxations);
    if (rendered === 0) {
      noResults.textContent = MESSAGES.noResults;
      noResults.hidden = false;
    }
    renderLeads(leads);
  }

  // ---- on-demand explain -----------------------------------------------------

  function setExplanationVisible(entry, visible) {
    entry.panel.hidden = !visible;
    for (const mark of entry.citedMarks) {
      mark.hidden = !visible;
    }
    entry.button.setAttribute("aria-expanded", visible ? "true" : "false");
  }

  function settleButton(entry) {
    entry.button.disabled = false;
    entry.button.removeAttribute("aria-busy");
  }

  function explainFailure(entry, text) {
    entry.panel.textContent = "";
    entry.panel.setAttribute("role", "alert");
    entry.panel.appendChild(withText(document.createElement("p"), "panel-error", text));
    entry.citedMarks = [];
    entry.status = "idle";
    setExplanationVisible(entry, true);
  }

  function renderExplanation(entry, data) {
    const positions = [];
    for (const citation of data.citations) {
      const position = typeof citation === "string" ? entry.chunkIds.indexOf(citation) : -1;
      if (position >= 0) {
        positions.push(position);
      }
    }
    entry.panel.textContent = "";
    entry.panel.removeAttribute("role");
    entry.citedMarks = [];
    if (positions.length === 0) {
      entry.panel.appendChild(withText(document.createElement("p"), "", MESSAGES.uncited));
      return;
    }
    entry.panel.appendChild(withText(document.createElement("p"), "untrusted", data.text));
    const refs = withText(document.createElement("p"), "", MESSAGES.sourcesLabel);
    for (const position of positions) {
      const label = "Source " + String(position + 1);
      refs.appendChild(withText(document.createElement("span"), "source-ref", label));
      const mark = entry.chips[position].mark;
      if (!entry.citedMarks.includes(mark)) {
        entry.citedMarks.push(mark);
      }
    }
    entry.panel.appendChild(refs);
  }

  async function onWhy(entry) {
    if (entry.status === "done") {
      setExplanationVisible(entry, entry.panel.hidden);
      return;
    }
    if (entry.status === "pending") {
      return;
    }
    entry.status = "pending";
    entry.button.disabled = true;
    entry.button.setAttribute("aria-busy", "true");
    const gen = generation;
    const reply = await apiPost(
      explainUrl(entry.searchId),
      JSON.stringify({ contact_id: entry.contactId, chunk_ids: entry.chunkIds })
    );
    if (gen !== generation) {
      return;
    }
    settleButton(entry);
    if (reply.status === 401) {
      handleUnauthorized();
      return;
    }
    if (reply.status === 404) {
      explainFailure(entry, MESSAGES.explainGone);
      return;
    }
    const data = reply.data;
    if (
      !isOk(reply) ||
      !isObject(data) ||
      typeof data.text !== "string" ||
      !Array.isArray(data.citations)
    ) {
      explainFailure(entry, MESSAGES.explainFailed);
      return;
    }
    renderExplanation(entry, data);
    entry.status = "done";
    setExplanationVisible(entry, true);
  }

  // ---- wiring ----------------------------------------------------------------

  signinForm.addEventListener("submit", function (event) {
    event.preventDefault();
    signIn(tokenInput.value);
  });
  searchForm.addEventListener("submit", onSearchSubmit);
  signoutButton.addEventListener("click", function () {
    signOut();
  });

  resetView();
  const restored = storageRead().trim();
  if (restored !== "") {
    authToken = restored;
    showSignedIn();
  } else {
    showSignedOut();
  }
})();
