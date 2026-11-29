"""P04a-T1: query normalisation and the router table (S04-AC-8, S04-Q10, OQ-1)."""

import pytest

from contact_search.domain import normalize
from contact_search.domain.router import build_exclusion_terms, classify, normalize_query
from tests.fakes.search import scenario as scn
from tests.fakes.search.geocoder import FakeGeocoder


@pytest.fixture(scope="module")
def exclusion() -> frozenset[str]:
    return build_exclusion_terms(FakeGeocoder(scn.gazetteer_entries()).place_names())


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("JOHN.SMITH@EXAMPLE.TEST", "email"),
        ("dana.pedersen@example.test", "email"),
        ("(512) 555-0143", "phone"),
        ("+1 512 555 0143", "phone"),
        ("O'Brien-Smith", "name"),
        ("Pedersn", "name"),
        ("Dana Pedersen", "name"),
        ("last spring", "descriptive"),
        ("pool", "descriptive"),
        ("Lakeview", "descriptive"),
        ("condo", "descriptive"),
        ("Dana Pedersen Austin", "descriptive"),
        ("Lakeview Drive", "descriptive"),
        ("Anna Maria Lee Park", "descriptive"),
        ("house with a pool near Lakeview Drive", "descriptive"),
        ("john.smith@example.test pool", "descriptive"),
        ("R2D2", "descriptive"),
        ("'-", "descriptive"),
    ],
)
def test_s04_ac8_router_table(query: str, expected: str, exclusion: frozenset[str]) -> None:
    normalized = normalize_query(query)
    if expected == "phone":
        assert normalize.normalize_phone(normalized) is not None
    assert classify(normalized, exclusion) == expected


def test_s04_ac8_normalisation() -> None:
    assert normalize_query is normalize.normalize_query  # re-exported, not redefined
    assert normalize_query("\uff24\uff41\uff4e\uff41") == "Dana"  # NFKC fullwidth letters
    assert normalize_query("Da\u0000na\u200b Ped\u0007ersen") == "Dana Pedersen"  # Cc and Cf
    assert normalize_query("  Dana \t\n  Pedersen  ") == "Dana Pedersen"
    assert normalize_query("\u0000\u200b \t") == ""


def test_s04_ac8_exclusion_terms_are_lowercase_single_spaced(exclusion: frozenset[str]) -> None:
    assert {"lakeview", "lakeview drive", "austin", "78734", "pool", "spring"} <= exclusion
    assert all(t == " ".join(t.lower().split()) for t in exclusion)
    assert "Lakeview" not in build_exclusion_terms(["  Lakeview   Drive "])
    assert "lakeview drive" in build_exclusion_terms(["  Lakeview   Drive "])
