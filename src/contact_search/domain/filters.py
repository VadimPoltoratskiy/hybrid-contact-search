"""Closed-schema validation of untrusted model output (DESIGN 3.5, D7, AC-4, SEC-P3).

Every function is pure and takes ``today`` as an argument. Validators accept ``object`` (the raw
model output), never a model built from it. Each field is validated on its own, so a drop leaves
every other valid field in place. A ``FieldDrop`` carries the field path and a reason from the
closed vocabulary, never the dropped value. Scope fields in the raw output are only ever unknown
fields: the schema below has none (S04-AC-7).
"""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final, cast

from contact_search.domain.contracts import (
    FEATURES_MAX,
    LOCATION_TEXT_MAX_LEN,
    NAME_FRAGMENT_MAX_LEN,
    SEMANTIC_TEXT_MAX_LEN,
    TIMEFRAME_MAX_YEARS,
    DropReason,
    Intent,
    PropertyType,
)
from contact_search.domain.geohash import cell_and_neighbours
from contact_search.domain.models import (
    DateRange,
    Explanation,
    GeoMatch,
    LocationFilter,
    ParsedProperty,
    ParsedQuery,
)
from contact_search.domain.vocab import (
    FEATURES,
    INTENTS,
    PROPERTY_TYPES,
    find_features,
    find_intent,
    find_property_type,
    find_relative_date,
    resolve_relative_date,
)

TIMEFRAME_WINDOW_YEARS: Final = TIMEFRAME_MAX_YEARS
EXPLAIN_MAX_CHARS: Final = 300
GEO_RADIUS_M: Final = 2000
MAX_FEATURES: Final = FEATURES_MAX

BEDS_MIN: Final = 0
BEDS_MAX: Final = 12

_ISO_DATE_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TOP_LEVEL: Final = frozenset(
    {"name_fragment", "location_text", "property", "intent", "timeframe", "semantic_text"}
)
_PROPERTY_KEYS: Final = frozenset({"type", "beds", "features"})
_TIMEFRAME_KEYS: Final = frozenset({"from", "to"})
_FIELD_NAME_MAX: Final = 64


@dataclass(frozen=True)
class FieldDrop:
    """One dropped field: its path and why. Never the value (S04-AC-14)."""

    field: str
    reason: DropReason


@dataclass(frozen=True)
class ValidationResult:
    parsed: ParsedQuery
    drops: tuple[FieldDrop, ...]
    malformed: bool


def _key_name(prefix: str, key: object) -> str:
    name = key if isinstance(key, str) else type(key).__name__
    return prefix + name[:_FIELD_NAME_MAX]


def _check_text(value: object, *, max_len: int) -> tuple[str | None, DropReason | None]:
    if not isinstance(value, str):
        return None, "wrong_type"
    if not value.strip():
        return None, "not_allowed"
    if len(value) > max_len:
        return None, "too_long"
    return value, None


def _is_name_fragment(value: str) -> bool:
    return any(ch.isalpha() for ch in value) and all(ch.isalpha() or ch in " '-" for ch in value)


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February in a non-leap target year
        return day.replace(year=day.year - years, day=28)


def clamp_timeframe(start: date | None, end: date | None, *, today: date) -> DateRange | None:
    """Clamp to [``today`` - 10 years, ``today``]; ``None`` when empty (S04-AC-16, S04-Q6).

    A missing bound is the window edge. A ``from`` in the future becomes ``today``, so a window
    entirely in the future becomes the one-day window ``today``.
    """
    lower = _years_before(today, TIMEFRAME_WINDOW_YEARS)
    lo = lower if start is None else min(max(start, lower), today)
    hi = today if end is None else min(end, today)
    if lo > hi:
        return None
    return DateRange(start=lo, end=hi)


def _parse_iso(value: object) -> tuple[date | None, DropReason | None]:
    if not isinstance(value, str):
        return None, "wrong_type"
    if not _ISO_DATE_RE.match(value):
        return None, "invalid_date"
    try:
        return date.fromisoformat(value), None
    except ValueError:
        return None, "invalid_date"


def _validate_property(raw: object, drops: list[FieldDrop]) -> ParsedProperty:
    if not isinstance(raw, Mapping):
        drops.append(FieldDrop("property", "wrong_type"))
        return ParsedProperty()
    ptype: PropertyType | None = None
    beds: int | None = None
    features: tuple[str, ...] = ()
    for key in raw:
        if key not in _PROPERTY_KEYS:
            drops.append(FieldDrop(_key_name("property.", key), "unknown_field"))
    value = raw.get("type")
    if value is not None:
        if not isinstance(value, str):
            drops.append(FieldDrop("property.type", "wrong_type"))
        elif value in PROPERTY_TYPES:
            ptype = cast(PropertyType, value)
        else:
            drops.append(FieldDrop("property.type", "not_allowed"))
    value = raw.get("beds")
    if value is not None:
        if type(value) is not int:
            drops.append(FieldDrop("property.beds", "wrong_type"))
        elif not BEDS_MIN <= value <= BEDS_MAX:
            drops.append(FieldDrop("property.beds", "out_of_range"))
        else:
            beds = value
    value = raw.get("features")
    if value is not None:
        features = _validate_features(value, drops)
    return ParsedProperty(type=ptype, beds=beds, features=features)


def _validate_features(value: object, drops: list[FieldDrop]) -> tuple[str, ...]:
    if not isinstance(value, list):
        drops.append(FieldDrop("property.features", "wrong_type"))
        return ()
    kept: list[str] = []
    for i, item in enumerate(value):
        path = f"property.features[{i}]"
        if not isinstance(item, str):
            drops.append(FieldDrop(path, "wrong_type"))
            continue
        feature = item.strip().lower()
        if feature not in FEATURES:
            drops.append(FieldDrop(path, "not_allowed"))
            continue
        if feature not in kept:
            kept.append(feature)
    if len(kept) > MAX_FEATURES:
        drops.append(FieldDrop("property.features", "too_many_items"))
        return ()
    return tuple(kept)


def _validate_timeframe(raw: object, drops: list[FieldDrop], today: date) -> DateRange | None:
    if not isinstance(raw, Mapping):
        drops.append(FieldDrop("timeframe", "wrong_type"))
        return None
    for key in raw:
        if key not in _TIMEFRAME_KEYS:
            drops.append(FieldDrop(_key_name("timeframe.", key), "unknown_field"))
    bounds: dict[str, date | None] = {}
    for key in ("from", "to"):
        value = raw.get(key)
        bounds[key] = None
        if value is None:
            continue
        parsed, reason = _parse_iso(value)
        if reason is not None:
            drops.append(FieldDrop(f"timeframe.{key}", reason))
        bounds[key] = parsed
    if bounds["from"] is None and bounds["to"] is None:
        return None
    window = clamp_timeframe(bounds["from"], bounds["to"], today=today)
    if window is None:
        drops.append(FieldDrop("timeframe", "out_of_range"))
    return window


def validate_parsed_query(raw: object, *, today: date) -> ValidationResult:
    """Validate the raw parse output field by field (AC-4, S04-AC-14..S04-AC-18).

    A non-object is malformed: no filters and no per-field drops (S04-AC-15). Missing or
    ``null`` fields are absent and not logged.
    """
    if not isinstance(raw, dict):
        return ValidationResult(parsed=ParsedQuery(), drops=(), malformed=True)
    drops: list[FieldDrop] = []
    for key in raw:
        if key not in _TOP_LEVEL:
            drops.append(FieldDrop(_key_name("", key), "unknown_field"))

    name_fragment: str | None = None
    value = raw.get("name_fragment")
    if value is not None:
        text, reason = _check_text(value, max_len=NAME_FRAGMENT_MAX_LEN)
        if reason is None and text is not None and not _is_name_fragment(text):
            text, reason = None, "not_allowed"
        if reason is not None:
            drops.append(FieldDrop("name_fragment", reason))
        name_fragment = text

    location_text: str | None = None
    value = raw.get("location_text")
    if value is not None:
        location_text, reason = _check_text(value, max_len=LOCATION_TEXT_MAX_LEN)
        if reason is not None:
            drops.append(FieldDrop("location_text", reason))

    prop = ParsedProperty()
    value = raw.get("property")
    if value is not None:
        prop = _validate_property(value, drops)

    intent: Intent | None = None
    value = raw.get("intent")
    if value is not None:
        if not isinstance(value, str):
            drops.append(FieldDrop("intent", "wrong_type"))
        elif value in INTENTS:
            intent = cast(Intent, value)
        else:
            drops.append(FieldDrop("intent", "not_allowed"))

    timeframe: DateRange | None = None
    value = raw.get("timeframe")
    if value is not None:
        timeframe = _validate_timeframe(value, drops, today)

    semantic_text: str | None = None
    value = raw.get("semantic_text")
    if value is not None:
        semantic_text, reason = _check_text(value, max_len=SEMANTIC_TEXT_MAX_LEN)
        if reason is not None:
            drops.append(FieldDrop("semantic_text", reason))

    parsed = ParsedQuery(
        name_fragment=name_fragment,
        location_text=location_text,
        property=prop,
        intent=intent,
        timeframe=timeframe,
        semantic_text=semantic_text,
    )
    return ValidationResult(parsed=parsed, drops=tuple(drops), malformed=False)


def derive_rule_content(normalized: str, *, today: date) -> ParsedQuery:
    """Content constraints from the normalised query by the P00 vocabulary rules only
    (S04-AC-69, ADR-015): every controlled feature (first-occurrence order, de-duplicated), the
    first property-type word, the first intent word and the first relative-date phrase resolved
    against ``today``.

    Beds are never derived (S04-Q30), and ``name_fragment``, ``location_text`` and
    ``semantic_text`` stay ``None``. The text only selects controlled values: nothing from it is
    copied into the result, which never passes through ``validate_parsed_query`` (SEC-P3).
    """
    phrase = find_relative_date(normalized)
    return ParsedQuery(
        property=ParsedProperty(
            type=find_property_type(normalized),
            features=tuple(find_features(normalized)),
        ),
        intent=find_intent(normalized),
        timeframe=resolve_relative_date(phrase, today) if phrase is not None else None,
    )


def embed_text(parsed: ParsedQuery, normalized_query: str) -> str:
    """``semantic_text`` when present, else the normalised query (S04-AC-17)."""
    return parsed.semantic_text if parsed.semantic_text is not None else normalized_query


# ---------------------------------------------------------------- location (ADR-002, AC-5)


@dataclass(frozen=True)
class LocationPlan:
    """Where a geocoded location restricts each retriever (S04-AC-19, S04-AC-20).

    Fine: ``vector`` is the 9 geohash6 cells, ``lexical_point`` is ``(lat, lng)`` and
    ``geohash5_cells`` holds the 9 geohash5 cells for the widening step. Coarse: ``vector`` and
    ``lexical_equality`` are the same zip or city equality, with no geohash.
    """

    vector: LocationFilter
    lexical_point: tuple[float, float] | None
    lexical_equality: LocationFilter | None
    geohash5_cells: tuple[str, ...]

    @property
    def is_fine(self) -> bool:
        return self.lexical_point is not None


def location_filter(match: GeoMatch) -> LocationPlan | None:
    """The location plan of a gazetteer match, or ``None`` if it carries no usable value."""
    if match.precision == "fine":
        cells6 = tuple(sorted(set(cell_and_neighbours(match.geohash6))))
        cells5 = tuple(sorted(set(cell_and_neighbours(match.geohash5))))
        return LocationPlan(
            vector=LocationFilter(field="geohash6", values=cells6),
            lexical_point=(match.lat, match.lng),
            lexical_equality=None,
            geohash5_cells=cells5,
        )
    equality: LocationFilter | None = None
    if match.kind == "zip" and match.zip:
        equality = LocationFilter(field="zip", values=(match.zip,))
    elif match.kind == "city" and match.city:
        equality = LocationFilter(field="city", values=(match.city,))
    if equality is None:
        return None
    return LocationPlan(
        vector=equality, lexical_point=None, lexical_equality=equality, geohash5_cells=()
    )


def first_place_mention(mentions: Sequence[GeoMatch]) -> GeoMatch | None:
    """The place mention to use: fine first, then coarse (Contracts 5, S02-AC-41, S04-AC-54).

    ``mentions`` is the scan result in text order. The first mention whose gazetteer precision is
    ``"fine"`` (street or neighbourhood) wins; with none, the first coarse mention (city or zip)
    wins; with no mentions, ``None``. Precision is read only from the ``GeoMatch`` the gazetteer
    gave, never re-derived from ``kind`` or from text, and no mention is geocoded again (S02-Q17).
    One rule for the ingest geo step (A7) and the query-side gazetteer fallback (S04-AC-54).
    """
    for mention in mentions:
        if mention.precision == "fine":
            return mention
    return mentions[0] if mentions else None


# ---------------------------------------------------------------- explanation (S04-AC-32)


@dataclass(frozen=True)
class ExplanationResult:
    """``explanation`` is ``None`` when unavailable. ``dropped`` holds the indexes of dropped
    citations, never their values."""

    explanation: Explanation | None
    dropped: tuple[int, ...]

    @property
    def available(self) -> bool:
        return self.explanation is not None


def validate_explanation(raw: object, *, allowed_ids: Sequence[str]) -> ExplanationResult:
    if not isinstance(raw, dict):
        return ExplanationResult(explanation=None, dropped=())
    allowed = set(allowed_ids)
    kept: list[str] = []
    dropped: list[int] = []
    citations = raw.get("citations")
    if isinstance(citations, list):
        for i, item in enumerate(citations):
            if isinstance(item, str) and item in allowed:
                if item not in kept:
                    kept.append(item)
            else:
                dropped.append(i)
    text = raw.get("text")
    line = " ".join(text.split())[:EXPLAIN_MAX_CHARS].strip() if isinstance(text, str) else ""
    if not line or not kept:
        return ExplanationResult(explanation=None, dropped=tuple(dropped))
    return ExplanationResult(
        explanation=Explanation(text=line, citations=tuple(kept)), dropped=tuple(dropped)
    )


# ---------------------------------------------------------------- query vector (S04-AC-36)


def validate_query_vector(vec: object, *, dims: int) -> tuple[float, ...] | None:
    """The vector as floats, or ``None`` unless it has ``dims`` finite numbers (not bools)."""
    if not isinstance(vec, list | tuple) or len(vec) != dims:
        return None
    out: list[float] = []
    for x in vec:
        if isinstance(x, bool) or not isinstance(x, int | float):
            return None
        value = float(x)
        if not math.isfinite(value):
            return None
        out.append(value)
    return tuple(out)
