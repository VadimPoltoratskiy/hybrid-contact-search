"""The offline gazetteer: 3 cities x 4 neighbourhoods x 8 streets, one zip per neighbourhood.

Geometry rule: every street point is a geohash6 cell centre on a grid with a 3-cell pitch, so
any two street cells are at least 3 cells apart on an axis and a 9-cell ring holds at most one
street. A neighbourhood point sits one cell north of its first street: a cell with no street
that is adjacent to exactly one street cell (the ``neighbour_cell`` variant). Zip and city
points are the centroids of their streets.
"""

import random
from dataclasses import dataclass
from typing import Final

from contact_search.synth import geo, lists
from contact_search.synth.model import GazetteerEntry

PRECISION: Final = 6
PITCH: Final = 3
_ORIGIN_LAT: Final = 30.26
_ORIGIN_LNG: Final = -97.98
STREETS_PER_NB: Final = 8
NBS_PER_CITY: Final = 4


@dataclass(frozen=True)
class Street:
    place_id: str
    name: str
    base: str
    abbr: str
    lat_i: int
    lng_i: int
    lat: float
    lng: float
    nb_index: int
    neighbourhood: str
    zip: str
    city: str


@dataclass(frozen=True)
class Neighbourhood:
    index: int
    place_id: str
    name: str
    zip: str
    city: str
    lat: float
    lng: float
    adjacent_street_id: str
    street_ids: tuple[str, ...]


@dataclass(frozen=True)
class Geography:
    entries: tuple[GazetteerEntry, ...]
    streets: tuple[Street, ...]
    neighbourhoods: tuple[Neighbourhood, ...]

    def street(self, place_id: str) -> Street:
        for s in self.streets:
            if s.place_id == place_id:
                return s
        raise KeyError(place_id)

    def entry(self, place_id: str) -> GazetteerEntry:
        for e in self.entries:
            if e.place_id == place_id:
                return e
        raise KeyError(place_id)


def _point(lat_i: int, lng_i: int) -> tuple[float, float]:
    lat, lng = geo.centre_of_index(lat_i, lng_i, PRECISION)
    r_lat, r_lng = round(lat, 5), round(lng, 5)
    if geo.cell_index(r_lat, r_lng, PRECISION) != (lat_i, lng_i):
        raise AssertionError("rounding moved a gazetteer point out of its cell")
    return r_lat, r_lng


def _centroid(points: list[tuple[float, float]]) -> tuple[float, float]:
    return (
        round(sum(p[0] for p in points) / len(points), 5),
        round(sum(p[1] for p in points) / len(points), 5),
    )


def build(rng: random.Random) -> Geography:
    lat0, lng0 = geo.cell_index(_ORIGIN_LAT, _ORIGIN_LNG, PRECISION)
    bases = list(lists.STREET_BASES)
    rng.shuffle(bases)
    n_nbs = len(lists.NEIGHBOURHOODS)
    streets: list[Street] = []
    nbs: list[Neighbourhood] = []
    for nb_index in range(n_nbs):
        city_index, nb_in_city = divmod(nb_index, NBS_PER_CITY)
        city = lists.CITIES[city_index]
        nb_name = lists.NEIGHBOURHOODS[nb_index]
        zip_code = lists.ZIPS[nb_index]
        nb_x = city_index * 2 + nb_in_city % 2
        nb_y = nb_in_city // 2
        ids: list[str] = []
        for slot in range(STREETS_PER_NB):
            k = nb_index * STREETS_PER_NB + slot
            sx = nb_x * 4 + slot % 4
            sy = nb_y * 2 + slot // 4
            lat_i, lng_i = lat0 + PITCH * sy, lng0 + PITCH * sx
            lat, lng = _point(lat_i, lng_i)
            suffix, abbr = lists.STREET_SUFFIXES[rng.randrange(len(lists.STREET_SUFFIXES))]
            base = bases[k]
            place_id = f"st_{k + 1:04d}"
            ids.append(place_id)
            streets.append(
                Street(
                    place_id=place_id,
                    name=f"{base} {suffix}",
                    base=base,
                    abbr=abbr,
                    lat_i=lat_i,
                    lng_i=lng_i,
                    lat=lat,
                    lng=lng,
                    nb_index=nb_index,
                    neighbourhood=nb_name,
                    zip=zip_code,
                    city=city,
                )
            )
        first = streets[nb_index * STREETS_PER_NB]
        nb_lat, nb_lng = _point(first.lat_i + 1, first.lng_i)
        nbs.append(
            Neighbourhood(
                index=nb_index,
                place_id=f"nb_{nb_index + 1:04d}",
                name=nb_name,
                zip=zip_code,
                city=city,
                lat=nb_lat,
                lng=nb_lng,
                adjacent_street_id=first.place_id,
                street_ids=tuple(ids),
            )
        )
    entries: list[GazetteerEntry] = []
    for s in streets:
        entries.append(
            GazetteerEntry(
                place_id=s.place_id,
                kind="street",
                name=s.name,
                aliases=(s.name.lower(), f"{s.base.lower()} {s.abbr}"),
                lat=s.lat,
                lng=s.lng,
                zip=s.zip,
                city=s.city,
                neighbourhood=s.neighbourhood,
                precision="fine",
            )
        )
    for nb in nbs:
        entries.append(
            GazetteerEntry(
                place_id=nb.place_id,
                kind="neighbourhood",
                name=nb.name,
                aliases=(nb.name.lower(),),
                lat=nb.lat,
                lng=nb.lng,
                zip=nb.zip,
                city=nb.city,
                neighbourhood=nb.name,
                precision="fine",
            )
        )
        z_lat, z_lng = _centroid([(s.lat, s.lng) for s in streets if s.nb_index == nb.index])
        entries.append(
            GazetteerEntry(
                place_id=f"zp_{nb.zip}",
                kind="zip",
                name=nb.zip,
                aliases=(nb.zip,),
                lat=z_lat,
                lng=z_lng,
                zip=nb.zip,
                city=nb.city,
                neighbourhood=None,
                precision="coarse",
            )
        )
    for c_index, city in enumerate(lists.CITIES):
        c_lat, c_lng = _centroid([(s.lat, s.lng) for s in streets if s.city == city])
        entries.append(
            GazetteerEntry(
                place_id=f"ct_{c_index + 1:04d}",
                kind="city",
                name=city,
                aliases=(city.lower(),),
                lat=c_lat,
                lng=c_lng,
                zip=None,
                city=city,
                neighbourhood=None,
                precision="coarse",
            )
        )
    entries.sort(key=lambda e: e.place_id)
    return Geography(entries=tuple(entries), streets=tuple(streets), neighbourhoods=tuple(nbs))


def to_document(entries: tuple[GazetteerEntry, ...] | list[GazetteerEntry]) -> dict[str, object]:
    """The Contracts "Gazetteer" shape, entries ordered by ``place_id``."""
    ordered = sorted(entries, key=lambda e: e.place_id)
    return {"version": 1, "entries": [e.to_dict() for e in ordered]}


def geography_from_entries(entries: tuple[GazetteerEntry, ...]) -> Geography:
    """Rebuild street and neighbourhood views from stored entries (used by later stages)."""
    streets: list[Street] = []
    nb_names = list(lists.NEIGHBOURHOODS)
    for e in entries:
        if e.kind != "street":
            continue
        lat_i, lng_i = geo.cell_index(e.lat, e.lng, PRECISION)
        abbr = e.aliases[1].rsplit(" ", 1)[1]
        if e.neighbourhood is None or e.zip is None or e.city is None:
            raise ValueError(f"street entry {e.place_id} lacks its area fields")
        streets.append(
            Street(
                place_id=e.place_id,
                name=e.name,
                base=e.name.rsplit(" ", 1)[0],
                abbr=abbr,
                lat_i=lat_i,
                lng_i=lng_i,
                lat=e.lat,
                lng=e.lng,
                nb_index=nb_names.index(e.neighbourhood),
                neighbourhood=e.neighbourhood,
                zip=e.zip,
                city=e.city,
            )
        )
    nbs: list[Neighbourhood] = []
    for e in entries:
        if e.kind != "neighbourhood":
            continue
        idx = nb_names.index(e.name)
        own = [s for s in streets if s.nb_index == idx]
        lat_i, lng_i = geo.cell_index(e.lat, e.lng, PRECISION)
        adjacent = [s for s in own if abs(s.lat_i - lat_i) <= 1 and abs(s.lng_i - lng_i) <= 1]
        if e.zip is None or e.city is None:
            raise ValueError(f"neighbourhood entry {e.place_id} lacks its area fields")
        nbs.append(
            Neighbourhood(
                index=idx,
                place_id=e.place_id,
                name=e.name,
                zip=e.zip,
                city=e.city,
                lat=e.lat,
                lng=e.lng,
                adjacent_street_id=adjacent[0].place_id,
                street_ids=tuple(s.place_id for s in own),
            )
        )
    return Geography(entries=entries, streets=tuple(streets), neighbourhoods=tuple(nbs))
