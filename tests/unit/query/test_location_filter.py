"""P04a-T2: geocoded location to retriever filters (AC-5, S04-AC-19, S04-AC-20, ADR-002)."""

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain import geohash
from contact_search.domain.filters import location_filter
from contact_search.domain.models import GeoMatch, LocationFilter
from tests.fakes.search import scenario as scn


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
