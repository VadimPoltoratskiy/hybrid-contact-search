"""P06: static and HTTP-level checks of the search UI (SPEC-06 S06-AC-1..28, SEC-UI).

The page, script and stylesheet are read as text and parsed with the stdlib only. The HTTP
tests fetch them through the P04a in-process ``TestClient`` (no TCP socket, fakes only).
Behaviour that needs a browser is proved by the walk-through W-1..W-15 (SPEC-06).
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import pytest
from fastapi.testclient import TestClient

import contact_search.api

STATIC_DIR = Path(contact_search.api.__file__).parent / "static"

CSP = (
    "default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'"
)
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)
ALLOWED_CREATED = frozenset(
    {"article", "section", "div", "h3", "p", "span", "ul", "ol", "li", "button", "strong"}
)


# ---- helpers -------------------------------------------------------------------------------


def _text(name: str) -> str:
    return (STATIC_DIR / name).read_text(encoding="utf-8")


def _scripts() -> list[Path]:
    return sorted(STATIC_DIR.rglob("*.js"))


def _pages() -> list[Path]:
    return sorted(STATIC_DIR.rglob("*.html"))


def _js() -> str:
    scripts = _scripts()
    assert scripts, "no script under api/static"
    return "\n".join(p.read_text(encoding="utf-8") for p in scripts)


def _css() -> str:
    return _text("styles.css")


@dataclass(eq=False)
class _Node:
    tag: str
    attrs: dict[str, str | None]
    parent: "_Node | None"
    children: list["_Node"] = field(default_factory=list)
    text: str = ""

    def attr(self, name: str) -> str | None:
        return self.attrs.get(name)

    def within(self, ancestor: "_Node") -> bool:
        node = self.parent
        while node is not None:
            if node is ancestor:
                return True
            node = node.parent
        return False


class _Page(HTMLParser):
    """Collects start tags with attributes, element text, script/style data and asset refs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.nodes: list[_Node] = []
        self.stack: list[_Node] = []
        self.script_data: list[str] = []
        self.style_data: list[str] = []
        self.script_srcs: list[str] = []
        self.stylesheet_hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        parent = self.stack[-1] if self.stack else None
        node = _Node(tag=tag, attrs=dict(attrs), parent=parent)
        if parent is not None:
            parent.children.append(node)
        self.nodes.append(node)
        if tag == "script" and node.attr("src") is not None:
            self.script_srcs.append(node.attr("src") or "")
        if tag == "link" and (node.attr("rel") or "").lower() == "stylesheet":
            self.stylesheet_hrefs.append(node.attr("href") or "")
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self.stack and self.stack[-1].tag == "script":
            self.script_data.append(data)
        if self.stack and self.stack[-1].tag == "style":
            self.style_data.append(data)
        for node in self.stack:
            node.text += data

    def by_id(self, element_id: str) -> _Node:
        found = [n for n in self.nodes if n.attr("id") == element_id]
        assert len(found) == 1, f"expected exactly one #{element_id}, found {len(found)}"
        return found[0]

    def tags(self, tag: str) -> list[_Node]:
        return [n for n in self.nodes if n.tag == tag]


def _parse(source: str) -> _Page:
    page = _Page()
    page.feed(source)
    page.close()
    return page


def _index() -> _Page:
    return _parse(_text("index.html"))


def _label_for(page: _Page, input_id: str) -> _Node:
    labels = [n for n in page.tags("label") if n.attr("for") == input_id]
    assert len(labels) == 1, f"expected one <label for={input_id!r}>"
    return labels[0]


def _balanced(source: str, start: int, opener: str, closer: str) -> str:
    """Text between the bracket at ``start`` and its matching closer (exclusive)."""
    assert source[start] == opener
    depth = 0
    for index in range(start, len(source)):
        if source[index] == opener:
            depth += 1
        elif source[index] == closer:
            depth -= 1
            if depth == 0:
                return source[start + 1 : index]
    raise AssertionError(f"unbalanced {opener}{closer} at {start}")


def _function_body(source: str, name: str) -> str:
    match = re.search(r"function\s+" + re.escape(name) + r"\s*\(", source)
    assert match is not None, f"function {name} not found"
    return _balanced(source, source.index("{", match.end()), "{", "}")


def _call_args(source: str, callee: str) -> list[str]:
    args = []
    for match in re.finditer(re.escape(callee) + r"\(", source):
        args.append(_balanced(source, match.end() - 1, "(", ")"))
    return args


def _object_keys(literal: str) -> set[str]:
    literal = literal.strip()
    assert literal.startswith("{"), literal
    assert literal.endswith("}"), literal
    inner = literal[1:-1]
    parts, depth, current = [], 0, ""
    for char in inner:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    keys = set()
    for part in parts:
        if part.strip() == "":
            continue
        keys.add(part.split(":", 1)[0].strip().strip("\"'"))
    return keys


def _css_rules(css: str) -> list[tuple[str, str]]:
    """(selector, body) per rule, splitting on ``}``; a nested ``@media`` keeps its inner rule."""
    rules = []
    for chunk in css.split("}"):
        if "{" not in chunk:
            continue
        head, body = chunk.rsplit("{", 1)
        selector = head.rsplit("{", 1)[-1]
        selector = re.sub(r"/\*.*?\*/", "", selector, flags=re.DOTALL).strip()
        rules.append((selector, body))
    return rules


@pytest.fixture(name="client")
def _client(api_client: TestClient) -> TestClient:
    """The P04a hermetic app client (OQ-2): fakes only, in-process ASGI, no TCP."""
    return api_client


# ---- P06-T1: page structure ----------------------------------------------------------------


def test_s06_ac1_page_has_labelled_controls_and_regions() -> None:
    page = _index()
    for input_id in ("token-input", "search-input"):
        node = page.by_id(input_id)
        assert node.tag == "input"
        assert _label_for(page, input_id).text.strip() != ""
    signin = page.by_id("signin-button")
    assert signin.tag == "button"
    assert signin.text.strip() == "Sign in"
    search = page.by_id("search-button")
    assert search.tag == "button"
    assert search.text.strip() != ""
    assert page.by_id("results").tag == "section"
    assert page.by_id("leads").tag == "section"
    ids = {n.attr("id") for n in page.nodes}
    for label in page.tags("label"):
        assert label.attr("for") in ids


def test_s06_ac1_page_document_order() -> None:
    page = _index()
    order = ["signin-form", "search-form", "alert", "status", "results", "leads"]
    positions = [page.nodes.index(page.by_id(i)) for i in order]
    assert positions == sorted(positions)
    head = page.tags("head")[0]
    assert any(m.attr("charset") == "utf-8" and m.within(head) for m in page.tags("meta"))
    assert page.tags("html")[0].attr("lang") == "en"
    assert page.tags("title")[0].text.strip() != ""
    assert _text("index.html").lstrip().lower().startswith("<!doctype html>")
    assert not (STATIC_DIR / "__init__.py").exists()


def test_s06_ac4_page_has_no_inline_code_or_foreign_urls() -> None:
    pages = _pages()
    assert pages
    for path in pages:
        raw = path.read_text(encoding="utf-8")
        page = _parse(raw)
        assert all(d.strip() == "" for d in page.script_data)
        assert page.tags("style") == []
        for node in page.nodes:
            for name, value in node.attrs.items():
                assert name != "style", node.tag
                assert not re.fullmatch(r"on[a-z]+", name), (node.tag, name)
                assert not (value or "").strip().lower().startswith("javascript:")
        assert page.script_srcs
        assert page.stylesheet_hrefs
        for ref in page.script_srcs + page.stylesheet_hrefs:
            assert not SCHEME.match(ref), ref
            assert not ref.startswith("//"), ref
        assert not re.search(r"https?:", raw)
        assert not re.search(r"[\"'(=]\s*//", raw)
        assert "http-equiv" not in raw.lower()


def test_s06_ac6_token_input_is_masked_and_inputs_unnamed() -> None:
    page = _index()
    token = page.by_id("token-input")
    assert token.attr("type") == "password"
    assert token.attr("autocomplete") == "off"
    for node in page.tags("input"):
        assert "name" not in node.attrs


def test_s06_ac7_signout_control_exists() -> None:
    button = _index().by_id("signout-button")
    assert button.tag == "button"
    assert button.attr("type") == "button"
    assert button.text.strip() == "Sign out"


def test_s06_ac24_signout_control_exists() -> None:
    page = _index()
    assert page.by_id("signout-button").text.strip() == "Sign out"
    assert page.by_id("signin-state").text.strip() == "Signed out"


def test_s06_ac9_search_input_capped_and_messages_described() -> None:
    page = _index()
    search = page.by_id("search-input")
    assert search.attr("maxlength") == "300"
    assert search.attr("aria-describedby") == "search-msg"
    assert page.by_id("search-msg").tag == "p"
    assert page.by_id("token-input").attr("aria-describedby") == "token-msg"
    assert page.by_id("token-msg").tag == "p"


def test_s06_ac19_leads_region_heading() -> None:
    page = _index()
    leads = page.by_id("leads")
    headings = [h for h in page.tags("h2") if h.within(leads)]
    assert [h.text for h in headings] == ["Possible new leads"]
    lead_list = page.by_id("lead-list")
    assert lead_list.tag == "ul"
    assert lead_list.within(leads)
    assert "hidden" in leads.attrs


def test_s06_ac20_initial_hint_in_results() -> None:
    page = _index()
    hint = page.by_id("hint")
    assert hint.tag == "p"
    assert hint.text == "Search by name, email, phone, place or description."
    assert hint.within(page.by_id("results"))


def test_s06_ac26_controls_labelled_native_and_in_forms() -> None:
    page = _index()
    for node in page.tags("input"):
        assert _label_for(page, node.attr("id") or "").text.strip() != ""
    forms = page.tags("form")
    for node in page.tags("button"):
        assert node.attr("type") in {"submit", "button"}
        assert node.text.strip() != ""
    for node in page.tags("input") + page.tags("button"):
        assert any(node.within(form) for form in forms), node.attr("id")
    for node in page.nodes:
        tabindex = node.attr("tabindex")
        assert tabindex is None or int(tabindex) <= 0
        assert node.attr("role") != "button"
        assert "contenteditable" not in node.attrs
        assert node.tag not in {"a", "select", "textarea"}
    signin_form, search_form = page.by_id("signin-form"), page.by_id("search-form")
    assert page.by_id("token-input").within(signin_form)
    assert page.by_id("signin-button").within(signin_form)
    assert page.by_id("search-input").within(search_form)
    assert page.by_id("search-button").within(search_form)
    assert search_form.attr("role") == "search"


def test_s06_ac27_single_status_and_alert_regions() -> None:
    page = _index()
    status = [n for n in page.nodes if n.attr("role") == "status"]
    alert = [n for n in page.nodes if n.attr("role") == "alert"]
    assert len(status) == 1
    assert status[0].attr("aria-live") == "polite"
    assert status[0].attr("id") == "status"
    assert len(alert) == 1
    assert alert[0].attr("id") == "alert"
    region = page.by_id("status")
    members = [page.by_id(i) for i in ("summary", "degraded-notice", "relaxations")]
    assert [m.tag for m in members] == ["p", "p", "ul"]
    assert all(m.within(region) for m in members)
    assert page.nodes.index(members[0]) < page.nodes.index(members[1])
    assert page.nodes.index(members[0]) < page.nodes.index(members[2])
    assert "hidden" in members[1].attrs
    assert "hidden" in members[2].attrs


# ---- P06-T2: stylesheet --------------------------------------------------------------------


def test_s06_ac28_focus_visible_outline() -> None:
    rules = _css_rules(_css())
    focus = [
        body
        for selector, body in rules
        if "button:focus-visible" in selector and "input:focus-visible" in selector
    ]
    assert focus, "no button:focus-visible, input:focus-visible rule"
    outlines = [
        m.group(1).strip()
        for body in focus
        for m in re.finditer(r"(?<![-\w])outline\s*:\s*([^;]+)", body)
    ]
    assert outlines
    assert all(o not in {"none", "0"} and not o.startswith("0 ") for o in outlines)
    assert any(re.search(r"\b([2-9]|\d{2,})px\b", o) for o in outlines)
    assert any(re.search(r"outline-offset\s*:", body) for body in focus)
    for selector, body in rules:
        if re.search(r"(?<![-\w])outline\s*:\s*(none|0)\b", body):
            assert ":focus:not(:focus-visible)" in selector, selector


def test_s06_ac11_stylesheet_never_clips_text() -> None:
    css = _css()
    for selector, body in _css_rules(css):
        for banned in ("text-overflow", "line-clamp", "max-height"):
            assert banned not in body, (selector, banned)
        if re.search(r"overflow(-x|-y)?\s*:\s*(hidden|clip|scroll)", body):
            assert selector == ".visually-hidden", selector
    untrusted = [body for selector, body in _css_rules(css) if selector == ".untrusted"]
    assert len(untrusted) == 1
    assert re.search(r"overflow-wrap\s*:\s*anywhere", untrusted[0])
    assert re.search(r"unicode-bidi\s*:\s*isolate", untrusted[0])
    assert re.search(r"white-space\s*:\s*pre-wrap", untrusted[0])
    assert re.search(r"\[hidden\]\s*\{\s*display\s*:\s*none\s*!important", css)


def test_s06_ac4_stylesheet_has_no_foreign_urls() -> None:
    css = _css()
    assert not re.search(r"https?:", css)
    assert not re.search(r"[\"'(]\s*//", css)
    assert "@import" not in css
    assert "url(" not in css


# ---- P06-T3: script core -------------------------------------------------------------------


def test_s06_ac3_scripts_have_no_html_sinks() -> None:
    js = _js()
    for banned in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
        "createContextualFragment",
        "DOMParser",
        "srcdoc",
        "innerText",
        "outerText",
    ):
        assert banned not in js, banned
    assert not re.search(r"set(Timeout|Interval)\(\s*[\"'`]", js)
    assert "textContent" in js


def test_s06_ac4_scripts_have_no_foreign_urls() -> None:
    js = _js()
    assert not re.search(r"https?:", js)
    assert not re.search(r"[\"'(`]\s*//", js)


def test_s06_ac5_scripts_never_assign_url_style_or_handler_attributes() -> None:
    js = _js()
    for pattern in (
        r"\.(href|src|srcdoc|action|formAction|formaction)\s*=(?!=)",
        r"\.style\b",
        r"cssText",
        r"\.on[a-z]+\s*=(?!=)",
        r"setAttribute(NS)?\(\s*[\"'](href|src|srcdoc|action|formaction|style|on[a-z]+)[\"']",
    ):
        assert not re.search(pattern, js), pattern


def test_s06_ac6_token_only_in_header_and_session_storage() -> None:
    js = _js()
    for banned in (
        "localStorage",
        "document.cookie",
        "indexedDB",
        "caches.",
        "URLSearchParams",
        "window.open",
        "console.",
    ):
        assert banned not in js, banned
    assert not re.search(r"\blocation\.", js)
    assert not re.search(r"\bhistory\.", js)
    assert "sessionStorage" in js
    assert js.count("fetch(") == 1
    assert js.count("Authorization") == 1
    assert re.search(r"Authorization:\s*\"Bearer \"\s*\+\s*authToken", js)
    sites = [
        m
        for m in re.finditer(r"\bapiPost\(\s*", js)
        if not js[: m.start()].rstrip().endswith("function")
    ]
    assert len(sites) == 2
    for site in sites:
        rest = js[site.end() :]
        assert rest.startswith('"/search"') or rest.startswith("explainUrl("), rest[:40]
    assert not re.search(r"textContent\s*=[^;]*authToken", js)
    for option in ('credentials: "omit"', 'cache: "no-store"', 'redirect: "error"'):
        assert option in js


def test_s06_ac7_sign_in_and_out_reset_view() -> None:
    js = _js()
    for name in ("signIn", "signOut"):
        body = _function_body(js, name)
        assert "resetView(" in body, name
        assert "apiPost(" not in body, name
    reset = _function_body(js, "resetView")
    for region in ("resultList", "leadList", "relaxationList", "degradedNotice", "alertRegion"):
        assert region in reset, region
    assert "explainEntries = []" in reset


def test_s06_ac8_request_bodies_carry_only_query_or_ids() -> None:
    js = _js()
    args = _call_args(js, "JSON.stringify")
    assert len(args) == 2
    key_sets = sorted((frozenset(_object_keys(a)) for a in args), key=sorted)
    assert key_sets == sorted(
        [frozenset({"query"}), frozenset({"contact_id", "chunk_ids"})], key=sorted
    )
    assert re.search(r"apiPost\(\s*\"/search\",\s*JSON\.stringify\(\{\s*query:\s*q\s*\}\)\)", js)


def test_s06_ac8_no_scope_members() -> None:
    js = _js()
    pattern = r"\b(tenant_id|agent_ids|visible_agent\w*|user_id|role|scope)\b[\"']?\s*:"
    assert not re.search(pattern, js)


def test_s06_ac9_inline_messages_in_scripts() -> None:
    js = _js()
    assert '"Type something to search."' in js
    assert '"Sign in with a user token first."' in js
    assert '"Searching…"' in js


def test_s06_ac13_search_id_dot_segment_guard() -> None:
    js = _js()
    body = _function_body(js, "isUsableSearchId")
    assert re.search(r"[!=]==\s*[\"']\.[\"']", body)
    assert re.search(r"[!=]==\s*[\"']\.\.[\"']", body)
    assert js.count("isUsableSearchId(") >= 2
    assert js.count("encodeURIComponent(") == 1
    assert "encodeURIComponent(" in _function_body(js, "explainUrl")


def test_s06_ac22_unauthorized_message() -> None:
    js = _js()
    assert '"Token not recognised. Sign in again."' in js
    assert "401" in js
    body = _function_body(js, "handleUnauthorized")
    assert "signOut(" in body


def test_s06_ac23_search_failure_messages_and_no_body_reads() -> None:
    js = _js()
    assert '"The query was not accepted. Shorten or rephrase it."' in js
    assert '"Search failed. Try again."' in js
    for pattern in (r"\.text\(\)", r"statusText", r"\.message\b", r"\.stack\b"):
        assert not re.search(pattern, js), pattern


def test_s06_ac24_superseded_responses_discarded() -> None:
    js = _js()
    assert re.search(r"let generation = 0", js)
    assert len(re.findall(r"!==\s*generation", js)) >= 2
    assert "AbortController" not in js


def test_s06_ac26_click_receivers_are_buttons_and_elements_allowed() -> None:
    js = _js()
    receivers = re.findall(r"(\w+)\s*\.\s*addEventListener\(\s*[\"']click[\"']", js)
    assert receivers
    assert all(r.endswith("Button") for r in receivers), receivers
    calls = list(re.finditer(r"createElement\(", js))
    assert calls
    for call in calls:
        literal = re.match(r"\s*[\"'](\w+)[\"']\s*\)", js[call.end() :])
        assert literal is not None, js[call.end() : call.end() + 30]
        assert literal.group(1) in ALLOWED_CREATED, literal.group(1)


# ---- P06-T4: rendering ---------------------------------------------------------------------


def test_s06_ac10_results_rendered_in_server_order() -> None:
    js = _js()
    for member in ("results", "score", "lexical_rank", "semantic_rank", "query_class"):
        assert member in js, member
    for literal in ("toFixed(4)", '"Unnamed contact"', '"lexical #"', '"semantic #"'):
        assert literal in js, literal
    assert not re.search(r"\.sort\(", js)
    assert not re.search(r"\.reverse\(", js)
    assert "Number.isFinite" in js
    assert "Number.isInteger" in js


def test_s06_ac11_evidence_chips_full_text_labels_dates() -> None:
    js = _js()
    for member in ("evidence", "source", "event_date"):
        assert member in js, member
    for label in (
        '"Showing note"',
        '"Call summary"',
        '"Email"',
        '"Open-house sign-in"',
        '"Listing"',
        '"CRM activity"',
        '"Unknown source"',
        '"Date unknown"',
    ):
        assert label in js, label
    for banned in ("substring(", "substr(", "truncate"):
        assert banned not in js, banned
    slices = re.findall(r"\.slice\([^)]*\)", js)
    assert slices == [".slice(0, MAX_CHIPS)"]
    assert "MAX_CHIPS = 3" in js
    assert "new Date" not in js


def test_s06_ac12_why_button_named_after_contact() -> None:
    js = _js()
    assert '"Why this contact"' in js
    assert "visually-hidden" in js
    assert re.search(r"\"visually-hidden\",\s*\": \"\s*\+\s*name", js)


def test_s06_ac17_relaxation_notices() -> None:
    js = _js()
    for literal in (
        '"Showing results outside the requested timeframe."',
        '"Showing results from a wider area."',
        '"Showing results without all requested property features."',
        '"drop_timeframe"',
        '"widen_geohash5"',
        '"drop_features"',
        "Filters relaxed",
    ):
        assert literal in js, literal
    assert "new Map(" in js


def test_s06_ac18_degraded_notice() -> None:
    js = _js()
    notice = (
        '"Semantic search is unavailable right now. Showing name, email and phone matches only."'
    )
    assert notice in js
    assert "degraded === true" in js


def test_s06_ac19_leads_rendered_from_response() -> None:
    js = _js()
    assert "possible_new_leads" in js
    assert '"lead-list"' in js


def test_s06_ac21_zero_results_message() -> None:
    assert '"No matching contacts."' in _js()


def test_s06_ac25_malformed_items_skipped() -> None:
    js = _js()
    for member in ("contact_id", "chunk_id", "text"):
        assert member in js, member
    assert "Array.isArray" in js
    assert re.search(r"Array\.isArray\(data\.relaxations\)", js)


# ---- P06-T5: on-demand explain -------------------------------------------------------------


def test_s06_ac13_explain_request_ids_only() -> None:
    js = _js()
    assert "encodeURIComponent(" in js
    assert '"/explain"' in js
    for arg in _call_args(js, "JSON.stringify"):
        assert not re.search(r"\btext\s*:", arg), arg
    assert re.search(
        r"apiPost\(\s*explainUrl\(entry\.searchId\),\s*JSON\.stringify\(\{\s*"
        r"contact_id:\s*entry\.contactId,\s*chunk_ids:\s*entry\.chunkIds\s*\}\)",
        js,
    )


def test_s06_ac14_citations_intersected_with_chips() -> None:
    js = _js()
    assert "citations" in js
    assert '"Source "' in js
    assert '"Cited"' in js
    assert "entry.chunkIds.indexOf(" in js


def test_s06_ac15_uncited_notice() -> None:
    assert '"No grounded explanation is available for this contact."' in _js()


def test_s06_ac16_explain_toggle_and_busy_state() -> None:
    js = _js()
    for literal in ("aria-expanded", "aria-busy", ".disabled", '"pending"', '"done"'):
        assert literal in js, literal
    body = _function_body(js, "onWhy")
    assert body.index('"done"') < body.index("apiPost(")
    assert body.index('"pending"') < body.index("apiPost(")
    assert "!== generation" in body


def test_s06_ac23_explain_failure_messages() -> None:
    js = _js()
    assert '"Explanation unavailable for this result. Run the search again."' in js
    assert '"Explanation failed. Try again."' in js
    assert 'setAttribute("role", "alert")' in _function_body(js, "explainFailure")


# ---- P06-T6: served page (HTTP) ------------------------------------------------------------


def _assets(body: str) -> list[str]:
    page = _parse(body)
    return [urljoin("/", ref) for ref in page.script_srcs + page.stylesheet_hrefs]


def test_s06_ac1_served_page_and_assets(client: TestClient) -> None:
    root = client.get("/")
    assert root.status_code == 200
    assert root.headers["content-type"].startswith("text/html")
    assert root.text == _text("index.html")
    assert "authorization" not in {k.lower() for k in root.request.headers}
    assets = _assets(root.text)
    assert set(assets) == {"/static/app.js", "/static/styles.css"}
    for path in assets:
        response = client.get(path)
        assert response.status_code == 200, path
        assert "authorization" not in {k.lower() for k in response.request.headers}
        content_type = response.headers["content-type"]
        if path.endswith(".js"):
            assert content_type.startswith(("text/javascript", "application/javascript"))
            assert response.text == _text("app.js")
        else:
            assert content_type.startswith("text/css")
            assert response.text == _text("styles.css")


def test_s06_ac2_security_headers_on_page_and_assets(client: TestClient) -> None:
    root = client.get("/")
    for response in [root, *(client.get(path) for path in _assets(root.text))]:
        assert response.headers["content-security-policy"] == CSP
        assert response.headers["x-content-type-options"] == "nosniff"
