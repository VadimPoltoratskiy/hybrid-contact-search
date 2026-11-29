"""P04a-T3: relaxation plan and steps (S04-AC-22, S04-AC-23)."""

from datetime import date

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.filters import LocationPlan, location_filter
from contact_search.domain.models import DateRange, VectorQuery
from contact_search.domain.relaxation import (
    DROP_FEATURES,
    DROP_TIMEFRAME,
    RELAXATION_THRESHOLD,
    WIDEN_GEOHASH5,
    apply_step,
    plan_steps,
)
from tests.fakes.search import scenario as scn

VECTOR = (0.6, 0.8)
WINDOW = DateRange(start=date(2026, 3, 1), end=date(2026, 5, 31))


def _plan(name: str) -> LocationPlan:
    match = Gazetteer.from_entries(scn.gazetteer_entries()).lookup(name)
    assert match is not None
    plan = location_filter(match)
    assert plan is not None
    return plan


def _spec(
    location: LocationPlan | None, *, features: tuple[str, ...], timeframe: bool
) -> VectorQuery:
    return VectorQuery(
        vector=VECTOR,
        location=location.vector if location is not None else None,
        features=features,
        timeframe=WINDOW if timeframe else None,
        num_candidates=200,
        limit=50,
    )


def test_s04_ac22_plan_order() -> None:
    assert RELAXATION_THRESHOLD == 10
    fine = _plan("Lakeview Drive")
    all_three = _spec(fine, features=("pool",), timeframe=True)
    assert plan_steps(all_three, fine) == [DROP_TIMEFRAME, WIDEN_GEOHASH5, DROP_FEATURES]
    assert [DROP_TIMEFRAME, WIDEN_GEOHASH5, DROP_FEATURES] == [
        "drop_timeframe",
        "widen_geohash5",
        "drop_features",
    ]
    features_only = _spec(None, features=("pool",), timeframe=False)
    assert plan_steps(features_only, None) == ["drop_features"]
    coarse = _plan("78734")
    assert plan_steps(_spec(coarse, features=(), timeframe=True), coarse) == ["drop_timeframe"]
    assert plan_steps(_spec(None, features=(), timeframe=False), None) == []
    assert plan_steps(_spec(fine, features=(), timeframe=False), fine) == ["widen_geohash5"]


def test_s04_ac23_apply_step_keeps_zip_and_vector() -> None:
    coarse = _plan("78734")
    spec = _spec(coarse, features=("pool",), timeframe=True)
    for step in plan_steps(spec, coarse):
        relaxed = apply_step(spec, step, coarse)
        assert relaxed.location == spec.location  # zip is never relaxed
        assert relaxed.vector == spec.vector
        assert relaxed.num_candidates == spec.num_candidates == 200
        assert relaxed.limit == spec.limit == 50
        spec = relaxed
    assert spec.timeframe is None
    assert spec.features == ()

    city = _plan("Austin")
    city_spec = _spec(city, features=(), timeframe=True)
    assert apply_step(city_spec, DROP_TIMEFRAME, city).location == city_spec.location


def test_s04_ac22_widen_uses_geohash5_cells() -> None:
    fine = _plan("Lakeview Drive")
    spec = _spec(fine, features=("pool",), timeframe=True)
    widened = apply_step(spec, WIDEN_GEOHASH5, fine)
    assert widened.location is not None
    assert widened.location.field == "geohash5"
    assert widened.location.values == fine.geohash5_cells
    assert widened.timeframe == spec.timeframe
    assert widened.features == spec.features
    assert widened.vector == spec.vector
    assert plan_steps(widened, fine) == [DROP_TIMEFRAME, DROP_FEATURES]
