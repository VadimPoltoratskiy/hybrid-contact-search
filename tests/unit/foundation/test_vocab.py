"""S00-AC-14 (vocabulary part): controlled terms and relative-date windows."""

from datetime import date

import pytest

from contact_search.domain import vocab


def test_s00_ac14_features_are_the_sixteen_terms() -> None:
    assert (
        frozenset(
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
        == vocab.FEATURES
    )
    assert all(t == t.lower() for t in vocab.ALL_TERMS)


def test_s00_ac14_canonical_feature_and_find_features() -> None:
    assert vocab.canonical_feature("Swimming Pool") == "pool"
    assert vocab.canonical_feature("solar panels") == "solar"
    assert vocab.canonical_feature("garages") == "garage"
    assert vocab.canonical_feature("jacuzzi") is None
    assert vocab.find_features("a POOL and two garages, pool") == ["pool", "garage"]
    assert vocab.find_features("swimming pool and solar panels") == ["pool", "solar"]


def test_s00_ac14_property_type_and_intent() -> None:
    assert vocab.find_property_type("a lovely condominium downtown") == "condo"
    assert vocab.find_property_type("duplex or house") == "multi_family"
    assert vocab.find_property_type("multi-family lot") == "multi_family"
    assert vocab.find_property_type("nothing here") is None
    assert vocab.find_intent("they are selling soon, then buying") == "seller"
    assert vocab.find_intent("looking to lease") == "renter"
    assert vocab.find_intent("hello") is None
    assert {"house", "condo", "townhouse", "land", "multi_family"} == vocab.PROPERTY_TYPES
    assert {"buyer", "seller", "renter", "investor"} == vocab.INTENTS


@pytest.mark.parametrize(
    ("phrase", "start", "end"),
    [
        ("last spring", date(2026, 3, 1), date(2026, 5, 31)),
        ("last summer", date(2025, 6, 1), date(2025, 8, 31)),
        ("last year", date(2025, 1, 1), date(2025, 12, 31)),
        ("last month", date(2026, 5, 1), date(2026, 5, 31)),
        ("this year", date(2026, 1, 1), date(2026, 6, 1)),
        ("this month", date(2026, 6, 1), date(2026, 6, 1)),
        ("last autumn", date(2025, 9, 1), date(2025, 11, 30)),
        ("last fall", date(2025, 9, 1), date(2025, 11, 30)),
        ("last winter", date(2025, 12, 1), date(2026, 2, 28)),
    ],
)
def test_s00_ac14_relative_dates_on_2026_06_01(phrase: str, start: date, end: date) -> None:
    window = vocab.resolve_relative_date(phrase, date(2026, 6, 1))
    assert window is not None
    assert (window.start, window.end) == (start, end)


def test_s00_ac14_relative_date_edges() -> None:
    spring = vocab.resolve_relative_date("last spring", date(2026, 5, 31))
    assert spring is not None
    assert (spring.start, spring.end) == (date(2025, 3, 1), date(2025, 5, 31))
    winter = vocab.resolve_relative_date("last winter", date(2026, 1, 15))
    assert winter is not None
    assert (winter.start, winter.end) == (date(2024, 12, 1), date(2025, 2, 28))
    january = vocab.resolve_relative_date("last month", date(2026, 1, 10))
    assert january is not None
    assert (january.start, january.end) == (date(2025, 12, 1), date(2025, 12, 31))
    assert vocab.resolve_relative_date("next spring", date(2026, 6, 1)) is None


def test_s00_ac14_find_relative_date() -> None:
    assert vocab.find_relative_date("pool near the lake, Last Spring") == "last spring"
    assert vocab.find_relative_date("nothing") is None
    assert vocab.find_relative_date("this year or last month") == "this year"


def test_s00_ac14_all_terms_and_date_words() -> None:
    assert {"selling", "spring", "condo"} <= vocab.ALL_TERMS
    assert "the" not in vocab.ALL_TERMS
    assert {
        "last",
        "this",
        "spring",
        "summer",
        "autumn",
        "fall",
        "winter",
        "year",
        "month",
    } == vocab.RELATIVE_DATE_WORDS
    assert "the" in vocab.STOPWORDS
