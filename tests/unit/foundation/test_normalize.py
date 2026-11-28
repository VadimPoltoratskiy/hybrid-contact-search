"""S00-AC-11: email, phone (E.164), name, place and query normalisation."""

import pytest

from contact_search.domain.normalize import (
    normalize_email,
    normalize_name,
    normalize_phone,
    normalize_place,
    normalize_query,
)


@pytest.mark.parametrize(
    "raw", ["+1 512-555-0142", "(512) 555-0142", "512.555.0142", "5125550142", "+15125550142"]
)
def test_s00_ac11_phone_to_e164(raw: str) -> None:
    assert normalize_phone(raw) == "+15125550142"


@pytest.mark.parametrize("raw", ["555-0142", "call 5125550142", "", "51+25550142", "+1234567"])
def test_s00_ac11_phone_rejects(raw: str) -> None:
    assert normalize_phone(raw) is None


def test_s00_ac11_phone_international_and_eleven_digits() -> None:
    assert normalize_phone("+44 20 7946 0958") == "+442079460958"
    assert normalize_phone("1 512 555 0142") == "+15125550142"
    assert normalize_phone("2 512 555 0142") is None


def test_s00_ac11_email() -> None:
    assert normalize_email('"Dana Whitlock" <Dana.Whitlock@Example.com>') == (
        "dana.whitlock@example.com"
    )
    assert normalize_email("  Dana@Example.COM ") == "dana@example.com"
    assert normalize_email("not-an-email") is None
    assert normalize_email("a@b") is None
    assert normalize_email("") is None


def test_s00_ac11_name_place_query() -> None:
    assert normalize_name("  José   O'Brien ") == "jose o'brien"
    assert normalize_place("Lakeview Dr.") == "lakeview dr"
    assert normalize_place("  Old-Mill  Road ") == "old mill road"
    assert normalize_query("\u0007 Pool​  near\tLakeview ") == "Pool near Lakeview"
    assert normalize_query("\uff50\uff4f\uff4f\uff4c") == "pool"
