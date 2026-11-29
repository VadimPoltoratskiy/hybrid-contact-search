"""System-side recomputation helpers for the synth tests (independent oracles, ARCH-07).

Tests compare generated data with the system's own definitions. Synth may not import these
modules; tests may.
"""

import re
from datetime import date
from typing import Final

from rapidfuzz.distance import JaroWinkler

from contact_search.domain import geohash, normalize, vocab

_WORD_RE: Final = re.compile(r"\w+")

# A literal copy of SPEC-02 Contracts 1 "Contracted columns" (Open question 4 of PLAN-SPEC-01).
SPEC02_CONTRACTED_COLUMNS: Final[dict[str, frozenset[str]]] = {
    "showing_notes": frozenset(
        {
            "note_id",
            "tenant_id",
            "agent_id",
            "contact_id",
            "listing_id",
            "note",
            "event_date",
            "updated_at",
        }
    ),
    "call_summaries": frozenset(
        {"call_id", "tenant_id", "agent_id", "phone", "summary", "event_date", "updated_at"}
    ),
    "email_log": frozenset(
        {
            "email_id",
            "tenant_id",
            "agent_id",
            "from",
            "to",
            "subject",
            "body_snippet",
            "event_date",
            "updated_at",
        }
    ),
    "open_house_signins": frozenset(
        {
            "signin_id",
            "tenant_id",
            "agent_id",
            "listing_id",
            "name",
            "email",
            "phone",
            "comment",
            "address_free",
            "signin_date",
            "updated_at",
        }
    ),
    "listing_descriptions": frozenset(
        {
            "listing_id",
            "tenant_id",
            "agent_id",
            "seller_contact_id",
            "street_address",
            "zip",
            "city",
            "property_type",
            "beds",
            "baths",
            "price",
            "features",
            "description",
            "event_date",
            "updated_at",
        }
    ),
    "crm_activity": frozenset(
        {
            "event_id",
            "tenant_id",
            "agent_id",
            "contact_id",
            "event_type",
            "payload",
            "event_date",
            "updated_at",
        }
    ),
}


def ring9(lat: float, lng: float) -> frozenset[str]:
    """The geohash6 cell of a point and its 8 neighbours, with the system's geohash."""
    return frozenset(geohash.cell_and_neighbours(geohash.encode(lat, lng, 6)))


def cell6(lat: float, lng: float) -> str:
    return geohash.encode(lat, lng, 6)


def canon_email(raw: str) -> str | None:
    return normalize.normalize_email(raw)


def canon_phone(raw: str) -> str | None:
    return normalize.normalize_phone(raw)


def canon_name(text: str) -> str:
    return normalize.normalize_name(text)


def vocab_terms() -> frozenset[str]:
    return vocab.ALL_TERMS


def vocab_features() -> frozenset[str]:
    return vocab.FEATURES


def jw(a: str, b: str) -> float:
    return float(JaroWinkler.normalized_similarity(a.lower(), b.lower()))


def _last_day(year: int, month: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def timeframe_window(phrase: str, today: date) -> tuple[date, date]:
    """Literal re-implementation of SPEC-01 Contracts "Timeframe phrases"."""
    if phrase == "last year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    if phrase == "last month":
        first_this_month = date(today.year, today.month, 1)
        last_prev = date.fromordinal(first_this_month.toordinal() - 1)
        return date(last_prev.year, last_prev.month, 1), last_prev
    months = {"last spring": (3, 5), "last summer": (6, 8)}[phrase]
    year = today.year
    while True:
        end = _last_day(year, months[1])
        if end < today:
            return date(year, months[0], 1), end
        year -= 1


def words(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def six_word_runs(text: str) -> set[tuple[str, ...]]:
    w = words(text)
    return {tuple(w[i : i + 6]) for i in range(len(w) - 5)}


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
