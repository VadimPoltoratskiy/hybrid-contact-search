"""P02a-T3: deterministic rules (ADR-004 step 1, S02-AC-13 unit part)."""

from contact_search.domain import rules

SENTENCE = (
    "Call Dana.Whitlock@Example.com or (512) 555-0142 / +1 512-555-0143 / 512.555.0144 /"
    " 5125550145 / +15125550146. She wants a 3-bed, 2 baths townhouse with a pool and a"
    " swimming pool view and two garages in 40712, budget $450,000 or 425k, maybe $1.2m."
    " Viewing on 2026-04-18, not 2026-13-45. Looking to buy."
)


def test_s02_ac13_rules_extract_each_family() -> None:
    out = rules.extract(SENTENCE)
    assert out.emails == ("dana.whitlock@example.com",)
    assert out.phones == (
        "+15125550142",
        "+15125550143",
        "+15125550144",
        "+15125550145",
        "+15125550146",
    )
    assert out.zips == ("40712",)
    assert out.prices == (425_000, 450_000, 1_200_000)
    assert out.beds == (3,)
    assert out.baths == (2,)
    assert out.dates == ("2026-04-18",)
    assert out.features == ("garage", "pool")
    assert out.property_type == "townhouse"
    assert out.intent == "buyer"


def test_s02_ac13_phone_digits_never_yield_a_zip() -> None:
    out = rules.extract("Reach me at 5125550142 or 512-555-0142 or (512) 555-0142.")
    assert out.zips == ()
    assert out.phones == ("+15125550142",)


def test_s02_ac13_zip_excludes_prices_and_longer_numbers() -> None:
    out = rules.extract("Offer $45000 on parcel 1234567 ref 3.40712 or 1,40712 near 40713, ok.")
    assert out.zips == ("40713",)
    assert 45_000 in out.prices


def test_s02_ac13_beds_out_of_range_dropped() -> None:
    assert rules.extract("a 40 bedrooms castle").beds == ()
    assert rules.extract("4 bedrooms and 3 bed annex").beds == (3, 4)


def test_s02_ac13_unnormalisable_values_dropped() -> None:
    out = rules.extract("fax 555-0142 and mail to bad@@example")
    assert out.phones == ()
    assert out.emails == ()


def test_s02_ac13_outputs_sorted_and_deterministic() -> None:
    text = "pool garage pool 40713 40712 40713"
    assert rules.extract(text) == rules.extract(text)
    assert rules.extract(text).zips == ("40712", "40713")
    assert rules.extract(text).features == ("garage", "pool")


def test_s02_ac13_empty_text() -> None:
    assert rules.extract("") == rules.RuleSignals()
