"""Offline gazetteer geocoder (ADR-009). Read-only; the only source of coordinates (P3).

Reads the SPEC-01 ``gazetteer.json`` shape: ``{"version": 1, "entries": [...]}``, where each
entry has ``place_id``, ``kind``, ``name``, ``aliases``, ``lat``, ``lng``, ``zip``, ``city``,
``neighbourhood`` and ``precision``. Geohashes are computed from ``lat`` and ``lng``.

``find_places`` exposes ``scan`` through the ``Geocoder`` port for the ingestion rules step
(S02-AC-37): it returns matched entries only, never the matched text.
"""

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from contact_search.domain.geohash import encode
from contact_search.domain.models import GeoMatch
from contact_search.domain.normalize import normalize_place

_LOOKUP_MAX_CHARS: Final = 200
_SCAN_MAX_CHARS: Final = 4000
_HOUSE_NUMBER_RE: Final = re.compile(r"^\d+[a-z]?\s+")
_WORD_RE: Final = re.compile(r"\w+")


class GazetteerFileError(Exception):
    """The gazetteer file or entries cannot be loaded. Names the path, never file content."""

    def __init__(self, path: Path | None, reason: str) -> None:
        self.path = path
        self.reason = reason
        where = str(path) if path is not None else "<entries>"
        super().__init__(f"gazetteer {where}: {reason}")


def _entry_to_match(index: int, entry: Mapping[str, object], path: Path | None) -> GeoMatch:
    lat, lng = entry.get("lat"), entry.get("lng")
    if isinstance(lat, bool) or isinstance(lng, bool):
        raise GazetteerFileError(path, f"entry {index}: lat/lng must be numbers")
    if not isinstance(lat, int | float) or not isinstance(lng, int | float):
        raise GazetteerFileError(path, f"entry {index}: lat/lng must be numbers")
    if not -90.0 <= lat <= 90.0 or not -180.0 <= lng <= 180.0:
        raise GazetteerFileError(path, f"entry {index}: lat/lng out of range")
    g6 = encode(float(lat), float(lng), 6)
    try:
        return GeoMatch.model_validate(
            {
                "place_id": entry.get("place_id"),
                "kind": entry.get("kind"),
                "name": entry.get("name"),
                "precision": entry.get("precision"),
                "lat": float(lat),
                "lng": float(lng),
                "zip": entry.get("zip"),
                "city": entry.get("city"),
                "neighbourhood": entry.get("neighbourhood"),
                "geohash6": g6,
                "geohash5": g6[:5],
            }
        )
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        raise GazetteerFileError(path, f"entry {index}: invalid {', '.join(fields)}") from None


class Gazetteer:
    """Implements the ``Geocoder`` port from a fixed list of places."""

    def __init__(self, matches: Sequence[GeoMatch], index: Mapping[str, GeoMatch]) -> None:
        self._entries = tuple(matches)
        self._index = dict(index)
        self._max_tokens = max((len(k.split()) for k in self._index), default=0)

    # -------------------------------------------------------------- construction

    @classmethod
    def from_entries(
        cls, entries: Sequence[Mapping[str, object]], *, path: Path | None = None
    ) -> "Gazetteer":
        matches: list[GeoMatch] = []
        index: dict[str, GeoMatch] = {}
        for i, entry in enumerate(entries):
            if not isinstance(entry, Mapping):
                raise GazetteerFileError(path, f"entry {i}: not an object")
            match = _entry_to_match(i, entry, path)
            aliases = entry.get("aliases", [])
            if not isinstance(aliases, list) or not all(isinstance(a, str) for a in aliases):
                raise GazetteerFileError(path, f"entry {i}: aliases must be a list of strings")
            keys = {normalize_place(match.name), *(normalize_place(a) for a in aliases)}
            keys.discard("")
            for key in sorted(keys):
                if key in index:
                    raise GazetteerFileError(path, f"entry {i}: duplicate name or alias {key!r}")
                index[key] = match
            matches.append(match)
        return cls(matches, index)

    @classmethod
    def from_file(cls, path: Path) -> "Gazetteer":
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise GazetteerFileError(path, "file not found") from None
        except OSError:
            raise GazetteerFileError(path, "file not readable") from None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise GazetteerFileError(path, "malformed JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            raise GazetteerFileError(path, "expected an object with an 'entries' list")
        return cls.from_entries(data["entries"], path=path)

    # -------------------------------------------------------------- queries

    @property
    def entries(self) -> tuple[GeoMatch, ...]:
        return self._entries

    def lookup(self, text: str) -> GeoMatch | None:
        """Exact name or alias match; retried once without a leading house number."""
        key = normalize_place(text[:_LOOKUP_MAX_CHARS])
        if not key:
            return None
        hit = self._index.get(key)
        if hit is not None:
            return hit
        stripped = _HOUSE_NUMBER_RE.sub("", key, count=1)
        if stripped != key:
            return self._index.get(stripped)
        return None

    async def geocode(self, text: str) -> GeoMatch | None:
        return self.lookup(text)

    async def find_places(self, text: str) -> list[GeoMatch]:
        """The ``scan`` entries in text order, without spans (S02-AC-37)."""
        return [m for _, _, m in self.scan(text)]

    def scan(self, text: str) -> list[tuple[int, int, GeoMatch]]:
        """Longest non-overlapping token-span matches, left to right.

        Each item is ``(start, end, match)`` with character offsets into ``text``.
        """
        tokens: list[tuple[str, int, int]] = []
        for m in _WORD_RE.finditer(text[:_SCAN_MAX_CHARS]):
            for sub in normalize_place(m.group()).split():
                tokens.append((sub, m.start(), m.end()))
        out: list[tuple[int, int, GeoMatch]] = []
        i = 0
        while i < len(tokens):
            found = False
            for size in range(min(self._max_tokens, len(tokens) - i), 0, -1):
                key = " ".join(t[0] for t in tokens[i : i + size])
                hit = self._index.get(key)
                if hit is not None:
                    out.append((tokens[i][1], tokens[i + size - 1][2], hit))
                    i += size
                    found = True
                    break
            if not found:
                i += 1
        return out

    def place_tokens(self) -> frozenset[str]:
        return frozenset(tok for key in self._index for tok in key.split())

    def place_names(self) -> list[str]:
        return sorted(self._index)
