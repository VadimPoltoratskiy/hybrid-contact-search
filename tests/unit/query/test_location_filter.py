"""P04a-T2, P04f-T1: geocoded location to retriever filters and the fine-first mention rule.

AC-5, S04-AC-19, S04-AC-20 (ADR-002); S04-AC-54 (``first_place_mention``, shared with S02-AC-41).
"""

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain import geohash
from contact_search.domain.filters import first_place_mention, location_filter
from contact_search.domain.models import GeoMatch, LocationFilter
from tests.fakes.search import scenario as scn
from tests.unit.query.test_location_fallback import PLACES


def _match(name: str) -> GeoMatch:
    match = Gazetteer.from_entries(scn.gazetteer_entries()).lookup(name)
    assert match is not None
    return match


def test_s04_ac19_fine_gives_nine_geohash6_cells_and_point() -> None:
    street = _match("Lakeview Drive")
    plan = location_filter(street)
    assert plan is not None
    assert plan.is_fine
    expected6 = {geohash.encode(street.lat, street.lng, 6), *geohash.neighbours(street.geohash6)}
    assert plan.vector.field == "geohash6"
    assert len(plan.vector.values) == 9
    assert set(plan.vector.values) == expected6
    assert list(plan.vector.values) == sorted(plan.vector.values)
    assert plan.lexical_point == (street.lat, street.lng)
    assert plan.lexical_equality is None
    assert set(plan.geohash5_cells) == {street.geohash5, *geohash.neighbours(street.geohash5)}
    assert len(plan.geohash5_cells) == 9

    neighbourhood = location_filter(_match("Lakeview"))
    assert neighbourhood is not None
    assert neighbourhood.vector.field == "geohash6"


def test_s04_ac20_coarse_zip_and_city() -> None:
    zip_plan = location_filter(_match("78734"))
    assert zip_plan is not None
    assert not zip_plan.is_fine
    assert zip_plan.vector == LocationFilter(field="zip", values=("78734",))
    assert zip_plan.lexical_equality == zip_plan.vector
    assert zip_plan.lexical_point is None
    assert zip_plan.geohash5_cells == ()

    city_plan = location_filter(_match("austin"))
    assert city_plan is not None
    assert city_plan.vector == LocationFilter(field="city", values=("Austin",))
    assert city_plan.lexical_equality == city_plan.vector
    assert city_plan.lexical_point is None
    assert city_plan.geohash5_cells == ()


# ---------------------------------------------------------------- S04-AC-54 (P04f-T1)

_PLACES = Gazetteer.from_entries(PLACES)


def _place(name: str) -> GeoMatch:
    match = _PLACES.lookup(name)
    assert match is not None
    return match


def test_s04_ac54_first_place_mention_fine_beats_earlier_coarse() -> None:
    harrow_bay, hollowmere = _place("Harrow Bay"), _place("Hollowmere")
    assert harrow_bay.precision == "coarse"
    assert first_place_mention([harrow_bay, hollowmere]) is hollowmere


def test_s04_ac54_first_place_mention_two_fine_text_order() -> None:
    willow, hollowmere = _place("Willow Road"), _place("Hollowmere")
    assert first_place_mention([willow, hollowmere]) is willow
    assert first_place_mention([hollowmere, willow]) is hollowmere


def test_s04_ac54_first_place_mention_coarse_only_text_order() -> None:
    harrow_bay, zip_40714 = _place("Harrow Bay"), _place("40714")
    assert first_place_mention([harrow_bay, zip_40714]) is harrow_bay
    assert first_place_mention([zip_40714, harrow_bay]) is zip_40714


def test_s04_ac54_first_place_mention_empty_is_none() -> None:
    assert first_place_mention([]) is None
