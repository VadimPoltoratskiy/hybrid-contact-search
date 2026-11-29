"""Relaxation plan for filtered vector retrieval (DESIGN B4, S04-AC-22, S04-AC-23). Pure.

Steps run in a fixed order and only when their filter is present: drop the timeframe, widen a
fine location from geohash6 to geohash5 cells, drop the features. A zip or city location is
never relaxed. The scope is not part of ``VectorQuery``, so no step can change it, and the
vector, ``num_candidates`` and ``limit`` are kept.
"""

from typing import Final

from contact_search.domain.contracts import RelaxationStep
from contact_search.domain.filters import LocationPlan
from contact_search.domain.models import LocationFilter, VectorQuery

DROP_TIMEFRAME: Final[RelaxationStep] = "drop_timeframe"
WIDEN_GEOHASH5: Final[RelaxationStep] = "widen_geohash5"
DROP_FEATURES: Final[RelaxationStep] = "drop_features"
RELAXATION_THRESHOLD: Final = 10


def _can_widen(spec: VectorQuery, location: LocationPlan | None) -> bool:
    return (
        location is not None
        and location.is_fine
        and bool(location.geohash5_cells)
        and spec.location is not None
        and spec.location.field == "geohash6"
    )


def plan_steps(spec: VectorQuery, location: LocationPlan | None) -> list[RelaxationStep]:
    steps: list[RelaxationStep] = []
    if spec.timeframe is not None:
        steps.append(DROP_TIMEFRAME)
    if _can_widen(spec, location):
        steps.append(WIDEN_GEOHASH5)
    if spec.features:
        steps.append(DROP_FEATURES)
    return steps


def apply_step(
    spec: VectorQuery, step: RelaxationStep, location: LocationPlan | None
) -> VectorQuery:
    timeframe = spec.timeframe
    loc = spec.location
    features = spec.features
    if step == DROP_TIMEFRAME:
        timeframe = None
    elif step == WIDEN_GEOHASH5:
        if location is None or not _can_widen(spec, location):
            raise ValueError("widen_geohash5 applies only to a fine geohash6 location")
        loc = LocationFilter(field="geohash5", values=location.geohash5_cells)
    else:
        features = ()
    return VectorQuery(
        vector=spec.vector,
        location=loc,
        features=features,
        timeframe=timeframe,
        num_candidates=spec.num_candidates,
        limit=spec.limit,
    )
