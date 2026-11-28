"""In-repo geohash (ADR-002): encode, cell bounding box and neighbours. Stdlib only."""

from typing import Final

_BASE32: Final = "0123456789bcdefghjkmnpqrstuvwxyz"
_DECODE: Final = {c: i for i, c in enumerate(_BASE32)}

# Neighbour directions in the published order, as (lat step, lng step) in cell units.
_DIRECTIONS: Final = (
    (1, 0),  # n
    (1, 1),  # ne
    (0, 1),  # e
    (-1, 1),  # se
    (-1, 0),  # s
    (-1, -1),  # sw
    (0, -1),  # w
    (1, -1),  # nw
)


def encode(lat: float, lng: float, precision: int) -> str:
    """Geohash of a point. Bits alternate starting with longitude."""
    if not 1 <= precision <= 12:
        raise ValueError("precision must be between 1 and 12")
    if not -90.0 <= lat <= 90.0 or not -180.0 <= lng <= 180.0:
        raise ValueError("coordinates out of range")
    lat_lo, lat_hi = -90.0, 90.0
    lng_lo, lng_hi = -180.0, 180.0
    chars: list[str] = []
    bits = 0
    value = 0
    even = True
    while len(chars) < precision:
        if even:
            mid = (lng_lo + lng_hi) / 2
            if lng >= mid:
                value = (value << 1) | 1
                lng_lo = mid
            else:
                value <<= 1
                lng_hi = mid
        else:
            mid = (lat_lo + lat_hi) / 2
            if lat >= mid:
                value = (value << 1) | 1
                lat_lo = mid
            else:
                value <<= 1
                lat_hi = mid
        even = not even
        bits += 1
        if bits == 5:
            chars.append(_BASE32[value])
            bits = 0
            value = 0
    return "".join(chars)


def decode_bbox(cell: str) -> tuple[float, float, float, float]:
    """Return ``(lat_min, lat_max, lng_min, lng_max)`` of a geohash cell."""
    if not 1 <= len(cell) <= 12:
        raise ValueError("geohash length must be between 1 and 12")
    lat_lo, lat_hi = -90.0, 90.0
    lng_lo, lng_hi = -180.0, 180.0
    even = True
    for ch in cell:
        idx = _DECODE.get(ch)
        if idx is None:
            raise ValueError("invalid geohash character")
        for shift in range(4, -1, -1):
            bit = (idx >> shift) & 1
            if even:
                mid = (lng_lo + lng_hi) / 2
                if bit:
                    lng_lo = mid
                else:
                    lng_hi = mid
            else:
                mid = (lat_lo + lat_hi) / 2
                if bit:
                    lat_lo = mid
                else:
                    lat_hi = mid
            even = not even
    return lat_lo, lat_hi, lng_lo, lng_hi


def _wrap_lng(lng: float) -> float:
    return ((lng + 180.0) % 360.0) - 180.0


def neighbours(cell: str) -> list[str]:
    """The 8 neighbours in the order n, ne, e, se, s, sw, w, nw.

    Longitude wraps across the antimeridian. Cells beyond a pole are omitted.
    """
    lat_lo, lat_hi, lng_lo, lng_hi = decode_bbox(cell)
    height = lat_hi - lat_lo
    width = lng_hi - lng_lo
    lat_c = (lat_lo + lat_hi) / 2
    lng_c = (lng_lo + lng_hi) / 2
    out: list[str] = []
    for d_lat, d_lng in _DIRECTIONS:
        lat = lat_c + d_lat * height
        if lat > 90.0 or lat < -90.0:
            continue
        out.append(encode(lat, _wrap_lng(lng_c + d_lng * width), len(cell)))
    return out


def cell_and_neighbours(cell: str) -> tuple[str, ...]:
    """The cell followed by its neighbours, distinct, in order (9 cells away from the poles)."""
    seen: dict[str, None] = {cell: None}
    for n in neighbours(cell):
        seen.setdefault(n, None)
    return tuple(seen)
