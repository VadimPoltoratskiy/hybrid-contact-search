"""Controlled vocabulary (lower-case) and relative-date windows. Pure, stdlib only.

No semantic synonyms: nothing here is tuned to the golden set (P7). ``today`` is always an
argument; the clock is never read here (A.10).
"""

import calendar
import re
from collections.abc import Mapping
from datetime import date
from types import MappingProxyType
from typing import Final

from contact_search.domain.contracts import Intent, PropertyType
from contact_search.domain.models import DateRange

FEATURES: Final[frozenset[str]] = frozenset(
    {
        "pool",
        "garage",
        "waterfront",
        "garden",
        "fireplace",
        "basement",
        "balcony",
        "patio",
        "deck",
        "porch",
        "solar",
        "elevator",
        "dock",
        "workshop",
        "sauna",
        "attic",
    }
)

_PLURALS: Final = {
    "pools": "pool",
    "garages": "garage",
    "gardens": "garden",
    "fireplaces": "fireplace",
    "basements": "basement",
    "balconies": "balcony",
    "patios": "patio",
    "decks": "deck",
    "porches": "porch",
    "elevators": "elevator",
    "docks": "dock",
    "workshops": "workshop",
    "saunas": "sauna",
    "attics": "attic",
}

FEATURE_ALIASES: Final[Mapping[str, str]] = MappingProxyType(
    {**_PLURALS, "swimming pool": "pool", "solar panels": "solar"}
)

PROPERTY_TYPES: Final[frozenset[str]] = frozenset(
    {"house", "condo", "townhouse", "land", "multi_family"}
)

PROPERTY_TYPE_WORDS: Final[Mapping[str, PropertyType]] = MappingProxyType(
    {
        "house": "house",
        "houses": "house",
        "condo": "condo",
        "condos": "condo",
        "condominium": "condo",
        "apartment": "condo",
        "townhouse": "townhouse",
        "townhouses": "townhouse",
        "townhome": "townhouse",
        "land": "land",
        "multi-family": "multi_family",
        "multifamily": "multi_family",
        "duplex": "multi_family",
    }
)

INTENTS: Final[frozenset[str]] = frozenset({"buyer", "seller", "renter", "investor"})

INTENT_WORDS: Final[Mapping[str, Intent]] = MappingProxyType(
    {
        "buy": "buyer",
        "buying": "buyer",
        "buyer": "buyer",
        "buyers": "buyer",
        "purchase": "buyer",
        "purchasing": "buyer",
        "sell": "seller",
        "selling": "seller",
        "seller": "seller",
        "sellers": "seller",
        "rent": "renter",
        "renting": "renter",
        "renter": "renter",
        "renters": "renter",
        "lease": "renter",
        "leasing": "renter",
        "invest": "investor",
        "investing": "investor",
        "investor": "investor",
        "investors": "investor",
        "investment": "investor",
    }
)

RELATIVE_DATE_PHRASES: Final[tuple[str, ...]] = (
    "last spring",
    "last summer",
    "last autumn",
    "last fall",
    "last winter",
    "last year",
    "this year",
    "last month",
    "this month",
)

RELATIVE_DATE_WORDS: Final[frozenset[str]] = frozenset(
    word for phrase in RELATIVE_DATE_PHRASES for word in phrase.split()
)

STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "they",
        "this",
        "to",
        "was",
        "were",
        "who",
        "with",
    }
)

_TOKEN_RE: Final = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _surface_tokens(term: str) -> set[str]:
    tokens = set(term.split())
    for tok in list(tokens):
        if "-" in tok:
            tokens.update(tok.split("-"))
    return tokens


ALL_TERMS: Final[frozenset[str]] = frozenset(
    tok
    for term in (
        *FEATURES,
        *FEATURE_ALIASES,
        *FEATURE_ALIASES.values(),
        *PROPERTY_TYPES,
        *PROPERTY_TYPE_WORDS,
        *INTENTS,
        *INTENT_WORDS,
        *RELATIVE_DATE_PHRASES,
    )
    for tok in _surface_tokens(term)
)

# Longest phrases first, so "swimming pool" wins over "pool".
_FEATURE_PHRASES: Final = tuple(
    sorted({*FEATURES, *FEATURE_ALIASES}, key=lambda p: (-len(p.split()), -len(p), p))
)
_PROPERTY_PHRASES: Final = tuple(sorted(PROPERTY_TYPE_WORDS, key=lambda p: (-len(p), p)))
_DATE_PHRASES_LONGEST_FIRST: Final = tuple(
    sorted(RELATIVE_DATE_PHRASES, key=lambda p: (-len(p), p))
)


def _lower_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _phrase_positions(tokens: list[str], phrase: str) -> list[int]:
    words = phrase.split()
    n = len(words)
    return [i for i in range(len(tokens) - n + 1) if tokens[i : i + n] == words]


def canonical_feature(term: str) -> str | None:
    """The controlled feature for a term or alias, or ``None``."""
    key = " ".join(term.lower().split())
    if key in FEATURES:
        return key
    return FEATURE_ALIASES.get(key)


def find_features(text: str) -> list[str]:
    """Controlled features in order of first appearance, de-duplicated."""
    tokens = _lower_tokens(text)
    taken: set[int] = set()
    hits: list[tuple[int, str]] = []
    for phrase in _FEATURE_PHRASES:
        size = len(phrase.split())
        for pos in _phrase_positions(tokens, phrase):
            span = set(range(pos, pos + size))
            if span & taken:
                continue
            taken |= span
            canonical = canonical_feature(phrase)
            if canonical is not None:
                hits.append((pos, canonical))
    out: list[str] = []
    for _, feature in sorted(hits):
        if feature not in out:
            out.append(feature)
    return out


def find_property_type(text: str) -> PropertyType | None:
    """The property type of the first property-type word in the text."""
    tokens = _lower_tokens(text)
    for tok in tokens:
        if tok in PROPERTY_TYPE_WORDS:
            return PROPERTY_TYPE_WORDS[tok]
    return None


def find_intent(text: str) -> Intent | None:
    """The intent of the first intent word in the text."""
    for tok in _lower_tokens(text):
        if tok in INTENT_WORDS:
            return INTENT_WORDS[tok]
    return None


def find_relative_date(text: str) -> str | None:
    """The first relative-date phrase in the text (longest phrase first)."""
    tokens = _lower_tokens(text)
    best: tuple[int, str] | None = None
    for phrase in _DATE_PHRASES_LONGEST_FIRST:
        positions = _phrase_positions(tokens, phrase)
        if positions and (best is None or positions[0] < best[0]):
            best = (positions[0], phrase)
    return None if best is None else best[1]


_SEASON_START_MONTH: Final = {"spring": 3, "summer": 6, "autumn": 9, "fall": 9, "winter": 12}


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _season_window(start_year: int, start_month: int) -> DateRange:
    end_month = (start_month + 2 - 1) % 12 + 1
    end_year = start_year + (1 if end_month < start_month else 0)
    return DateRange(start=date(start_year, start_month, 1), end=_month_end(end_year, end_month))


def resolve_relative_date(phrase: str, today: date) -> DateRange | None:
    """Resolve a relative-date phrase against ``today``, or ``None`` if unknown.

    A season is the most recent complete meteorological season ending before ``today``
    (spring Mar-May, summer Jun-Aug, autumn/fall Sep-Nov, winter Dec-Feb).
    """
    key = " ".join(phrase.lower().split())
    if key not in RELATIVE_DATE_PHRASES:
        return None
    if key == "last year":
        return DateRange(start=date(today.year - 1, 1, 1), end=date(today.year - 1, 12, 31))
    if key == "this year":
        return DateRange(start=date(today.year, 1, 1), end=today)
    if key == "last month":
        year, month = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
        return DateRange(start=date(year, month, 1), end=_month_end(year, month))
    if key == "this month":
        return DateRange(start=date(today.year, today.month, 1), end=today)
    start_month = _SEASON_START_MONTH[key.split()[1]]
    for start_year in (today.year, today.year - 1, today.year - 2):
        window = _season_window(start_year, start_month)
        if window.end < today:
            return window
    raise AssertionError("unreachable: a season always ends within two years")  # pragma: no cover
