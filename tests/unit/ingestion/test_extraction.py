"""P02a-T4: extraction validation, the leftover rule and merge (SEC-P3, D7, ADR-004)."""

import itertools

import pytest

from contact_search.domain import rules
from contact_search.domain.extraction import (
    Drop,
    MalformedOutput,
    ValidatedSignals,
    merge_signals,
    needs_model,
    validate_signals,
)
from contact_search.domain.models import ContactKeys, StructuredFields

DOC = "showing_notes:1"
SCOPE_KEYS = (
    "tenant_id",
    "agent_ids",
    "contact_ids",
    "links",
    "embedding_model",
    "lat",
    "lng",
    "coordinates",
)


def _valid() -> dict[str, object]:
    return {
        "person_names": ["Dana Whitlock"],
        "addresses": ["14 Lakeview Drive"],
        "property": {"type": "house", "beds": 3, "features": ["pool", "Garages"]},
        "intent": "seller",
        "timeframe": "before summer",
    }


def test_s02_ac16_valid_output_passes_without_drops() -> None:
    signals, drops = validate_signals(_valid(), doc_id=DOC)
    assert drops == []
    assert signals == ValidatedSignals(
        person_names=("Dana Whitlock",),
        addresses=("14 Lakeview Drive",),
        property_type="house",
        beds=3,
        features=("garage", "pool"),
        intent="seller",
    )


@pytest.mark.parametrize(
    ("patch", "field", "reason"),
    [
        ({"intent": "landlord"}, "intent", "not_allowed"),
        ({"property": {"type": "castle"}}, "property.type", "not_allowed"),
        ({"property": {"beds": 40}}, "property.beds", "out_of_range"),
        ({"property": {"beds": True}}, "property.beds", "wrong_type"),
        ({"property": {"beds": "3"}}, "property.beds", "wrong_type"),
        ({"property": {"features": ["pool", "helipad"]}}, "property.features", "not_allowed"),
        ({"property": {"colour": "red"}}, "property.<unknown_key>", "unknown_field"),
        ({"property": {"price": 1}}, "property.price", "unknown_field"),
        ({"property": "house"}, "property", "wrong_type"),
        ({"mood": "happy"}, "<unknown_key>", "unknown_field"),
        ({"zip": "40712"}, "zip", "unknown_field"),
        ({"person_names": "Dana"}, "person_names", "wrong_type"),
        ({"person_names": ["Dana Whitlock", "R2-D2"]}, "person_names", "not_allowed"),
        ({"person_names": ["Dana Whitlock", "A" * 61]}, "person_names", "too_long"),
        ({"addresses": ["14 Lakeview Drive", "x" * 90]}, "addresses", "too_long"),
        ({"addresses": ["14 Lakeview Drive", 7]}, "addresses", "wrong_type"),
    ],
)
def test_s02_ac16_each_violation_gives_one_drop(
    patch: dict[str, object], field: str, reason: str
) -> None:
    raw = {**_valid(), **patch}
    if "property" in patch and isinstance(patch["property"], dict):
        raw["property"] = {**_valid()["property"], **patch["property"]}
    _, drops = validate_signals(raw, doc_id=DOC)
    assert drops == [Drop(DOC, field, reason)]


def test_s02_ac16_caps_on_names_and_addresses() -> None:
    raw = {
        "person_names": [f"Person {c}" for c in "ABCDEF"],
        "addresses": [f"{n} Mill Road" for n in range(1, 5)],
    }
    signals, drops = validate_signals(raw, doc_id=DOC)
    assert signals.person_names == tuple(f"Person {c}" for c in "ABCDE")
    assert signals.addresses == ("1 Mill Road", "2 Mill Road", "3 Mill Road")
    assert drops == [
        Drop(DOC, "person_names", "too_many_items"),
        Drop(DOC, "addresses", "too_many_items"),
    ]


def test_s02_ac16_unknown_enums_are_absent_and_not_logged() -> None:
    raw = {"intent": "unknown", "property": {"type": "unknown", "beds": None}}
    signals, drops = validate_signals(raw, doc_id=DOC)
    assert drops == []
    assert signals.intent is None
    assert signals.property_type is None


def test_s02_ac16_drops_never_carry_values() -> None:
    raw = {
        "SYNTH-CANARY-1": "x",
        "dana@example.com": 1,
        "PurpleHeron": 2,
        "person_names": ["<img src=x>"],
    }
    _, drops = validate_signals(raw, doc_id=DOC)
    assert {d.field for d in drops} == {"<unknown_key>", "person_names"}
    for drop in drops:
        assert "CANARY" not in repr(drop)
        assert "example.com" not in repr(drop)
        assert "img" not in repr(drop)
        assert "PurpleHeron" not in repr(drop)


@pytest.mark.parametrize("raw", ["a string", ["a", "list"], 3, None, b"{}"])
def test_s02_ac17_non_object_is_malformed(raw: object) -> None:
    with pytest.raises(MalformedOutput):
        validate_signals(raw, doc_id=DOC)


def test_s02_ac18_validator_drops_scope_fields() -> None:
    raw = {**_valid(), **{key: "brk_002" for key in SCOPE_KEYS}}
    signals, drops = validate_signals(raw, doc_id=DOC)
    assert sorted(d.field for d in drops) == sorted(SCOPE_KEYS)
    assert {d.reason for d in drops} == {"unknown_field"}
    assert signals == validate_signals(_valid(), doc_id=DOC)[0]
    assert not set(vars(signals)) & set(SCOPE_KEYS)


def test_s02_ac16_rule_value_beats_model_and_model_fills_empty() -> None:
    found = rules.extract("Looking to buy a condo with a pool.")
    model = ValidatedSignals(
        person_names=("Dana Whitlock",),
        addresses=("14 Lakeview Drive",),
        property_type="house",
        beds=4,
        features=("garage",),
        intent="seller",
    )
    merged = merge_signals(found, StructuredFields(), model)
    assert merged.property_type == "condo"  # rule beats model
    assert merged.intent == "buyer"  # rule beats model
    assert merged.beds == 4  # model fills an empty field
    assert merged.features == ("pool",)  # rules gave features: the model does not add any
    assert merged.person_names == ("Dana Whitlock",)
    assert merged.addresses == ("14 Lakeview Drive",)


def test_s02_ac16_structured_beats_rules_and_unions() -> None:
    found = rules.extract("Lovely 2 bed house with a garden.")
    structured = StructuredFields(
        person_names=("Maria Lopez",),
        addresses=("22 Mill Road",),
        property_type="townhouse",
        beds=3,
        features=("garage",),
    )
    model = ValidatedSignals(
        person_names=("maria  LOPEZ", "Ravi Okafor"),
        addresses=("22 mill road", "14 Lakeview Drive"),
        features=("pool",),
    )
    merged = merge_signals(found, structured, model)
    assert merged.property_type == "townhouse"
    assert merged.beds == 3
    assert merged.features == ("garage", "garden")
    assert merged.person_names == ("Maria Lopez", "Ravi Okafor")
    assert merged.addresses == ("22 Mill Road", "14 Lakeview Drive")


def test_s02_ac16_model_features_fill_only_empty_union() -> None:
    model = ValidatedSignals(features=("pool", "garage"))
    merged = merge_signals(rules.extract("nothing here"), StructuredFields(), model)
    assert merged.features == ("garage", "pool")
    assert merge_signals(rules.extract("x"), StructuredFields(), None).features == ()


def test_s02_ac14_needs_model_when_identity_or_location_unresolved() -> None:
    nothing = ContactKeys()
    assert needs_model(
        has_free_text=True,
        contact_keys=nothing,
        structured_names=(),
        structured_addresses=("22 Mill Road",),
        zips=(),
        has_place_mention=False,
    )
    assert needs_model(
        has_free_text=True,
        contact_keys=ContactKeys(contact_id="c_1"),
        structured_names=(),
        structured_addresses=(),
        zips=(),
        has_place_mention=False,
    )
    assert needs_model(
        has_free_text=True,
        contact_keys=nothing,
        structured_names=(),
        structured_addresses=(),
        zips=(),
        has_place_mention=False,
    )


def test_s02_ac15_no_model_when_resolved_or_no_free_text() -> None:
    identities = [
        {"contact_keys": ContactKeys(contact_id="c_1"), "structured_names": ()},
        {"contact_keys": ContactKeys(emails=("a@b.example",)), "structured_names": ()},
        {"contact_keys": ContactKeys(phones=("+15125550142",)), "structured_names": ()},
        {"contact_keys": ContactKeys(), "structured_names": ("Maria Lopez",)},
    ]
    locations = [
        {"structured_addresses": ("22 Mill Road",), "zips": (), "has_place_mention": False},
        {"structured_addresses": (), "zips": ("40712",), "has_place_mention": False},
        {"structured_addresses": (), "zips": (), "has_place_mention": True},
    ]
    for identity, location in itertools.product(identities, locations):
        assert not needs_model(has_free_text=True, **identity, **location)
    # Without free text the model is never called, whatever is unresolved.
    assert not needs_model(
        has_free_text=False,
        contact_keys=ContactKeys(),
        structured_names=(),
        structured_addresses=(),
        zips=(),
        has_place_mention=False,
    )


def test_s02_ac39_needs_model_place_mention_resolves_location() -> None:
    common = {"structured_names": (), "structured_addresses": (), "zips": ()}
    keyed = ContactKeys(emails=("a@b.example",))
    assert not needs_model(has_free_text=True, contact_keys=keyed, has_place_mention=True, **common)
    # Identity is still unresolved without a key, so the model is called.
    assert needs_model(
        has_free_text=True, contact_keys=ContactKeys(), has_place_mention=True, **common
    )
    assert not needs_model(
        has_free_text=False, contact_keys=ContactKeys(), has_place_mention=True, **common
    )
