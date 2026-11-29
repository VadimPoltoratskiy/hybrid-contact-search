"""``FakeGeocoder``: an offline ``ports.Geocoder`` over SPEC-01 gazetteer entry dicts."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.models import GeocoderError, GeoMatch
from contact_search.domain.normalize import normalize_place


class FakeGeocoder:
    """Looks up normalised names and aliases. Texts in ``raise_for`` raise ``GeocoderError``."""

    def __init__(self, entries: Sequence[Mapping[str, Any]], raise_for: Iterable[str] = ()) -> None:
        self._gazetteer = Gazetteer.from_entries([dict(e) for e in entries])
        self.raise_for = {normalize_place(t) for t in raise_for}
        self.calls: list[str] = []
        self.place_calls: list[tuple[str, str]] = []

    async def geocode(self, text: str) -> GeoMatch | None:
        self.calls.append(text)
        if normalize_place(text) in self.raise_for:
            raise GeocoderError("geocoder failed")
        return self._gazetteer.lookup(text)

    async def find_places(self, text: str) -> list[GeoMatch]:
        """The gazetteer scan entries; ``calls`` stays ``geocode``-only."""
        self.place_calls.append(("find_places", text))
        if normalize_place(text) in self.raise_for:
            raise GeocoderError("geocoder failed")
        return [m for _, _, m in self._gazetteer.scan(text)]

    def place_names(self) -> list[str]:
        return self._gazetteer.place_names()
