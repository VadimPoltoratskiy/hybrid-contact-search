"""Deterministic extraction rules (ADR-004 step 1, SPEC-02 S02-AC-13). Pure, stdlib only.

Every pattern is a module constant: no regex is ever built from row text. Outputs are
de-duplicated and sorted, so the same text always gives the same signals. Emails and phones
go through ``domain.normalize``; a value that cannot be normalised is dropped.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Final

from contact_search.domain.contracts import BEDS_MAX, BEDS_MIN, Intent, PropertyType
from contact_search.domain.normalize import normalize_email, normalize_phone
from contact_search.domain.vocab import find_features, find_intent, find_property_type

_MAX_SCAN: Final = 100_000

_EMAIL_RE: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE_RE: Final = re.compile(
    r"(?<![\w+])(?:\+1[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-]?)\d{3}[ .-]?\d{4}(?!\w)"
)
_DOLLAR_PRICE_RE: Final = re.compile(r"\$ ?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?: ?([kKmM])\b)?")
_K_PRICE_RE: Final = re.compile(r"(?<![\w$.,])(\d{1,4}(?:\.\d+)?) ?([kK])\b")
_ZIP_RE: Final = re.compile(r"(?<![\w$])(?<!\d[.,])\d{5}(?!\w|[.,]\d)")
_BEDS_RE: Final = re.compile(
    r"(?<![\w.])(\d{1,2}) ?-? ?(?:bed|beds|bedroom|bedrooms|br|bd)\b", re.IGNORECASE
)
_BATHS_RE: Final = re.compile(
    r"(?<![\w.])(\d{1,2}) ?-? ?(?:bath|baths|bathroom|bathrooms|ba)\b", re.IGNORECASE
)
_DATE_RE: Final = re.compile(r"(?<![\w-])\d{4}-\d{2}-\d{2}(?![\w-])")

_MULTIPLIER: Final = {"k": 1_000, "m": 1_000_000}


@dataclass(frozen=True)
class RuleSignals:
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()  # E.164
    zips: tuple[str, ...] = ()
    prices: tuple[int, ...] = ()
    beds: tuple[int, ...] = ()
    baths: tuple[int, ...] = ()
    dates: tuple[str, ...] = ()  # ISO dates; extracted but persisted nowhere
    features: tuple[str, ...] = ()
    property_type: PropertyType | None = None
    intent: Intent | None = None


def _overlaps(span: tuple[int, int], taken: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and start < span[1] for start, end in taken)


def _price(number: str, fraction: str | None, suffix: str | None) -> int | None:
    try:
        value = Decimal(number.replace(",", "") + ("." + fraction if fraction else ""))
    except InvalidOperation:
        return None
    if suffix:
        value *= _MULTIPLIER[suffix.lower()]
    return int(value)


def extract(text: str) -> RuleSignals:
    """Run every rule family over ``text`` (emails, phones, zips, prices, beds, baths, dates,
    controlled features, property type and intent)."""
    text = text[:_MAX_SCAN]

    emails = {e for m in _EMAIL_RE.finditer(text) if (e := normalize_email(m.group()))}

    taken: list[tuple[int, int]] = []
    phones: set[str] = set()
    for m in _PHONE_RE.finditer(text):
        taken.append(m.span())
        phone = normalize_phone(m.group())
        if phone is not None:
            phones.add(phone)

    prices: set[int] = set()
    for m in _DOLLAR_PRICE_RE.finditer(text):
        taken.append(m.span())
        price = _price(m.group(1), m.group(2), m.group(3))
        if price is not None:
            prices.add(price)
    for m in _K_PRICE_RE.finditer(text):
        if _overlaps(m.span(), taken):
            continue
        taken.append(m.span())
        price = _price(m.group(1), None, m.group(2))
        if price is not None:
            prices.add(price)

    dates: set[str] = set()
    for m in _DATE_RE.finditer(text):
        try:
            dates.add(date.fromisoformat(m.group()).isoformat())
        except ValueError:
            continue
        taken.append(m.span())

    zips = {m.group() for m in _ZIP_RE.finditer(text) if not _overlaps(m.span(), taken)}

    beds = {n for m in _BEDS_RE.finditer(text) if BEDS_MIN <= (n := int(m.group(1))) <= BEDS_MAX}
    baths = {int(m.group(1)) for m in _BATHS_RE.finditer(text)}

    return RuleSignals(
        emails=tuple(sorted(emails)),
        phones=tuple(sorted(phones)),
        zips=tuple(sorted(zips)),
        prices=tuple(sorted(prices)),
        beds=tuple(sorted(beds)),
        baths=tuple(sorted(baths)),
        dates=tuple(sorted(dates)),
        features=tuple(sorted(find_features(text))),
        property_type=find_property_type(text),
        intent=find_intent(text),
    )
