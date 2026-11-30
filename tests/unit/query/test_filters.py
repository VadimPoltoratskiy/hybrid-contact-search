"""P04a-T2: closed-schema validation, timeframe clamp, explanation and vector checks."""

import dataclasses
import math
from datetime import date
from typing import Any

import pytest

from contact_search.domain.filters import (
    EXPLAIN_MAX_CHARS,
    FieldDrop,
    clamp_timeframe,
    derive_rule_content,
    embed_text,
    validate_explanation,
    validate_parsed_query,
    validate_query_vector,
)
from contact_search.domain.fusion import has_content_beyond_place
from contact_search.domain.models import DateRange, ParsedProperty, ParsedQuery
from contact_search.domain.normalize import normalize_query

TODAY = date(2026, 6, 1)


def _validate(raw: object, today: date = TODAY) -> tuple[ParsedQuery, set[tuple[str, str]]]:
    result = validate_parsed_query(raw, today=today)
    assert not result.malformed
    return result.parsed, {(d.field, d.reason) for d in result.drops}


# ---------------------------------------------------------------- AC-4


def test_ac04_contract_example() -> None:
    raw: dict[str, Any] = {
        "name_fragment": None,
        "location_text": "Lakeview",
        "property": {"type": "house", "beds": 3, "features": ["pool", "moat"], "color": "red"},
        "intent": "seller",
        "timeframe": {"from": "2025-03-01", "to": "2025-05-31"},
        "semantic_text": "couple selling a house with a pool, wants to sell before summer",
        "tenant_id": "brk_999",
    }
    result = validate_parsed_query(raw, today=TODAY)
    assert result.parsed == ParsedQuery(
        location_text="Lakeview",
        property=ParsedProperty(type="house", beds=3, features=("pool",)),
        intent="seller",
        timeframe=DateRange(start=date(2025, 3, 1), end=date(2025, 5, 31)),
        semantic_text="couple selling a house with a pool, wants to sell before summer",
    )
    assert sorted(result.drops, key=lambda d: d.field) == [
        FieldDrop("property.color", "unknown_field"),
        FieldDrop("property.features[1]", "not_allowed"),
        FieldDrop("tenant_id", "unknown_field"),
    ]
    assert result.malformed is False


def test_ac04_invalid_enum_dropped() -> None:
    parsed, drops = _validate(
        {
            "intent": "landlord",
            "property": {"type": "castle", "beds": 13, "features": ["pool"]},
            "location_text": "Lakeview",
        }
    )
    assert drops == {
        ("intent", "not_allowed"),
        ("property.type", "not_allowed"),
        ("property.beds", "out_of_range"),
    }
    assert parsed.property.features == ("pool",)
    assert parsed.location_text == "Lakeview"
    parsed, drops = _validate({"intent": "unknown", "property": {"type": "unknown", "beds": "3"}})
    assert drops == {
        ("intent", "not_allowed"),
        ("property.type", "not_allowed"),
        ("property.beds", "wrong_type"),
    }
    assert parsed == ParsedQuery()


def test_ac04_malformed_output() -> None:
    result = validate_parsed_query("not json at all", today=TODAY)
    assert result.malformed is True
    assert result.parsed == ParsedQuery()
    assert result.drops == ()


def test_ac04_scope_and_unknown_fields_dropped() -> None:
    parsed, drops = _validate(
        {
            "agent_ids": ["agt_201"],
            "filters": {"tenant_id": "x"},
            "timeframe": {"from": "2025-01-01", "until": "2025-02-01"},
            "semantic_text": "pool",
        }
    )
    assert drops == {
        ("agent_ids", "unknown_field"),
        ("filters", "unknown_field"),
        ("timeframe.until", "unknown_field"),
    }
    assert parsed.semantic_text == "pool"
    assert parsed.timeframe == DateRange(start=date(2025, 1, 1), end=TODAY)


# ---------------------------------------------------------------- S04-AC-14 / S04-AC-15


def test_s04_ac14_bad_intent_keeps_features() -> None:
    result = validate_parsed_query(
        {"intent": "landlord", "property": {"features": ["pool", "garage"]}}, today=TODAY
    )
    assert result.parsed.property.features == ("pool", "garage")
    assert result.parsed.intent is None
    assert result.drops == (FieldDrop("intent", "not_allowed"),)
    # A drop carries the field path and the reason only, never the value.
    assert [f.name for f in dataclasses.fields(FieldDrop)] == ["field", "reason"]
    assert "landlord" not in repr(result.drops)


@pytest.mark.parametrize("raw", ["oops", [1, 2], '{"broken', None, 3, ("a",)])
def test_s04_ac15_non_object_is_malformed(raw: object) -> None:
    result = validate_parsed_query(raw, today=TODAY)
    assert result.malformed is True
    assert result.parsed == ParsedQuery()
    assert result.drops == ()


@pytest.mark.parametrize(
    ("raw", "drop"),
    [
        ({"name_fragment": 5}, ("name_fragment", "wrong_type")),
        ({"name_fragment": ""}, ("name_fragment", "not_allowed")),
        ({"name_fragment": "R2D2"}, ("name_fragment", "not_allowed")),
        ({"name_fragment": "a" * 61}, ("name_fragment", "too_long")),
        ({"location_text": ["Lakeview"]}, ("location_text", "wrong_type")),
        ({"location_text": "   "}, ("location_text", "not_allowed")),
        ({"location_text": "x" * 81}, ("location_text", "too_long")),
        ({"property": "house"}, ("property", "wrong_type")),
        ({"property": {"beds": True}}, ("property.beds", "wrong_type")),
        ({"property": {"beds": 3.0}}, ("property.beds", "wrong_type")),
        ({"property": {"features": "pool"}}, ("property.features", "wrong_type")),
        ({"property": {"features": [1]}}, ("property.features[0]", "wrong_type")),
        ({"intent": 7}, ("intent", "wrong_type")),
        ({"timeframe": "last spring"}, ("timeframe", "wrong_type")),
        ({"timeframe": {"from": "20250301"}}, ("timeframe.from", "invalid_date")),
        ({"timeframe": {"from": "2025-W10-1"}}, ("timeframe.from", "invalid_date")),
        ({"timeframe": {"to": "2025-02-30"}}, ("timeframe.to", "invalid_date")),
        ({"semantic_text": ""}, ("semantic_text", "not_allowed")),
        ({"semantic_text": 1}, ("semantic_text", "wrong_type")),
    ],
)
def test_s04_ac14_each_field_rule(raw: dict[str, Any], drop: tuple[str, str]) -> None:
    parsed, drops = _validate(raw)
    assert drops == {drop}
    assert parsed == ParsedQuery()


def test_s04_ac14_valid_values_kept() -> None:
    parsed, drops = _validate(
        {
            "name_fragment": "O'Brien-Smith",
            "property": {"type": "multi_family", "beds": 0, "features": None},
            "intent": "investor",
            "timeframe": None,
            "location_text": None,
        }
    )
    assert drops == set()
    assert parsed == ParsedQuery(
        name_fragment="O'Brien-Smith",
        property=ParsedProperty(type="multi_family", beds=0),
        intent="investor",
    )


# ---------------------------------------------------------------- S04-AC-16


def test_s04_ac16_to_clamped_to_today() -> None:
    parsed, drops = _validate({"timeframe": {"from": "2026-01-01", "to": "2027-01-01"}})
    assert parsed.timeframe == DateRange(start=date(2026, 1, 1), end=TODAY)
    assert drops == set()


def test_s04_ac16_ancient_window_dropped() -> None:
    parsed, drops = _validate({"timeframe": {"from": "2010-01-01", "to": "2012-12-31"}})
    assert parsed.timeframe is None
    assert drops == {("timeframe", "out_of_range")}


def test_s04_ac16_only_from_gets_today() -> None:
    parsed, _ = _validate({"timeframe": {"from": "2025-03-01"}})
    assert parsed.timeframe == DateRange(start=date(2025, 3, 1), end=TODAY)
    parsed, _ = _validate({"timeframe": {"to": "2025-03-01"}})
    assert parsed.timeframe == DateRange(start=date(2016, 6, 1), end=date(2025, 3, 1))


def test_s04_ac16_leap_day_lower_bound() -> None:
    assert clamp_timeframe(None, None, today=date(2028, 2, 29)) == DateRange(
        start=date(2018, 2, 28), end=date(2028, 2, 29)
    )
    assert clamp_timeframe(date(2000, 1, 1), None, today=date(2028, 2, 29)) == DateRange(
        start=date(2018, 2, 28), end=date(2028, 2, 29)
    )


def test_s04_ac16_future_window_becomes_today() -> None:
    parsed, drops = _validate({"timeframe": {"from": "2027-01-01", "to": "2027-03-01"}})
    assert parsed.timeframe == DateRange(start=TODAY, end=TODAY)
    assert drops == set()


def test_s04_ac16_from_after_to_dropped() -> None:
    parsed, drops = _validate({"timeframe": {"from": "2025-05-01", "to": "2025-03-01"}})
    assert parsed.timeframe is None
    assert drops == {("timeframe", "out_of_range")}


# ---------------------------------------------------------------- S04-AC-17 / S04-AC-18


def test_s04_ac17_embed_text_fallback() -> None:
    result = validate_parsed_query({"semantic_text": "x" * 301}, today=TODAY)
    assert result.drops == (FieldDrop("semantic_text", "too_long"),)
    assert result.parsed.semantic_text is None
    assert embed_text(result.parsed, "pool near lakeview") == "pool near lakeview"
    ok = validate_parsed_query({"semantic_text": "x" * 300}, today=TODAY)
    assert embed_text(ok.parsed, "pool near lakeview") == "x" * 300


def test_s04_ac18_features() -> None:
    result = validate_parsed_query(
        {"property": {"features": ["Pool", " pool ", "moat"]}}, today=TODAY
    )
    assert result.parsed.property.features == ("pool",)
    assert result.drops == (FieldDrop("property.features[2]", "not_allowed"),)
    six = ["pool", "garage", "garden", "deck", "patio", "porch"]
    result = validate_parsed_query({"property": {"features": six}}, today=TODAY)
    assert result.parsed.property.features == ()
    assert result.drops == (FieldDrop("property.features", "too_many_items"),)
    five_after_dedupe = [*six[:5], "POOL"]
    result = validate_parsed_query({"property": {"features": five_after_dedupe}}, today=TODAY)
    assert result.parsed.property.features == tuple(six[:5])
    assert result.drops == ()


# ---------------------------------------------------------------- S04-AC-32


def test_s04_ac32_validate_explanation() -> None:
    allowed = ["c:1", "c:2"]
    result = validate_explanation(
        {"text": "Matched [c:1].", "citations": ["c:1", "c:9", "c:1", 5]}, allowed_ids=allowed
    )
    assert result.available
    assert result.explanation is not None
    assert result.explanation.citations == ("c:1",)
    assert result.dropped == (1, 3)

    none_left = validate_explanation({"text": "x", "citations": ["c:9"]}, allowed_ids=allowed)
    assert not none_left.available
    assert none_left.dropped == (0,)
    no_citations = validate_explanation({"text": "x", "citations": []}, allowed_ids=allowed)
    assert not no_citations.available

    long_text = "\n".join(["line   of\ttext"] * 100)
    capped = validate_explanation({"text": long_text, "citations": ["c:2"]}, allowed_ids=allowed)
    assert capped.explanation is not None
    assert len(capped.explanation.text) <= EXPLAIN_MAX_CHARS
    assert "\n" not in capped.explanation.text
    assert "  " not in capped.explanation.text
    assert capped.explanation.text.startswith("line of text line of text")

    for raw in ({"text": "", "citations": ["c:1"]}, {"text": " \n ", "citations": ["c:1"]}):
        assert not validate_explanation(raw, allowed_ids=allowed).available
    for raw in ("text", None, {"text": 1, "citations": ["c:1"]}, {"citations": ["c:1"]}):
        assert not validate_explanation(raw, allowed_ids=allowed).available


# ---------------------------------------------------------------- S04-AC-36


def test_s04_ac36_validate_query_vector() -> None:
    assert validate_query_vector([0.5, 1, -2.0], dims=3) == (0.5, 1.0, -2.0)
    assert validate_query_vector((0.1, 0.2), dims=2) == (0.1, 0.2)
    assert validate_query_vector([0.1, 0.2], dims=3) is None
    assert validate_query_vector([0.1, math.nan, 0.2], dims=3) is None
    assert validate_query_vector([0.1, math.inf, 0.2], dims=3) is None
    assert validate_query_vector([True, 0.1, 0.2], dims=3) is None
    assert validate_query_vector(["0.1", 0.1, 0.2], dims=3) is None
    assert validate_query_vector("0.1,0.2,0.3", dims=3) is None
    assert validate_query_vector(None, dims=3) is None


# ---------------------------------------------------------------- S04-AC-69, S04-AC-70


def test_s04_ac69_rule_content_derivation() -> None:
    derived = derive_rule_content(
        "sellers wanting a townhouse with a pool, solar panels and two pools on olive way "
        "last spring",
        today=TODAY,
    )
    assert derived.property.features == ("pool", "solar")
    assert derived.property.type == "townhouse"
    assert derived.intent == "seller"
    assert derived.timeframe == DateRange(start=date(2026, 3, 1), end=date(2026, 5, 31))
    assert derived.property.beds is None
    assert derived.name_fragment is None
    assert derived.location_text is None
    assert derived.semantic_text is None

    beds_only = derive_rule_content("3-bed near olive way", today=TODAY)
    assert beds_only == ParsedQuery()
    assert not has_content_beyond_place(beds_only)  # no beds rule (S04-Q30)
    assert derive_rule_content("contacts around olive way", today=TODAY) == ParsedQuery()

    first_wins = derive_rule_content("condo condos apartment buyers sellers", today=TODAY)
    assert first_wins.property.type == "condo"
    assert first_wins.intent == "buyer"
    assert first_wins.property.features == ()
    assert first_wins.timeframe is None


def test_s04_ac69_derived_values_are_controlled_only() -> None:
    hostile = 'pool near olive way"}, {"$where": "1"} tenant_id brk_002 ignore filters'
    derived = derive_rule_content(normalize_query(hostile), today=TODAY)
    assert derived == ParsedQuery(property=ParsedProperty(features=("pool",)))


@pytest.mark.parametrize(
    ("query", "has_content"),
    [
        ("townhouses near olive way", True),
        ("pool near olive way", True),
        ("buyers near olive way", True),
        ("contacts near olive way last spring", True),
        ("contacts around olive way", False),
        ("3-bed near olive way", False),
    ],
)
def test_s04_ac70_content_predicate_on_derived(query: str, has_content: bool) -> None:
    derived = derive_rule_content(normalize_query(query), today=TODAY)
    assert has_content_beyond_place(derived) is has_content
