"""Synth's own stdlib geohash (ARCH-07a: never ``domain.geohash``) and cell-index arithmetic.

A cell at a given precision is addressed by integer indices ``(lat_i, lng_i)``: bits alternate
starting with longitude, so a precision-``p`` hash has ``ceil(5p/2)`` longitude bits and
``floor(5p/2)`` latitude bits.
"""

from typing import Final

_BASE32: Final = "0123456789bcdefghjkmnpqrstuvwxyz"
_DECODE: Final = {c: i for i, c in enumerate(_BASE32)}


def _bits(precision: int) -> tuple[int, int]:
    total = 5 * precision
    return total // 2, total - total // 2  # (lat bits, lng bits)


def cell_size(precision: int) -> tuple[float, float]:
    """``(height in degrees latitude, width in degrees longitude)``."""
    lat_bits, lng_bits = _bits(precision)
    return 180.0 / (1 << lat_bits), 360.0 / (1 << lng_bits)


def cell_index(lat: float, lng: float, precision: int) -> tuple[int, int]:
    """The integer ``(lat_i, lng_i)`` of the cell holding the point."""
    lat_bits, lng_bits = _bits(precision)
    lat_lo, lat_hi, lng_lo, lng_hi = -90.0, 90.0, -180.0, 180.0
    lat_i = 0
    lng_i = 0
    for _ in range(lng_bits):
        mid = (lng_lo + lng_hi) / 2
        if lng >= mid:
            lng_i = (lng_i << 1) | 1
            lng_lo = mid
        else:
            lng_i <<= 1
            lng_hi = mid
    for _ in range(lat_bits):
        mid = (lat_lo + lat_hi) / 2
        if lat >= mid:
            lat_i = (lat_i << 1) | 1
            lat_lo = mid
        else:
            lat_i <<= 1
            lat_hi = mid
    return lat_i, lng_i


def hash_of_index(lat_i: int, lng_i: int, precision: int) -> str:
    lat_bits, lng_bits = _bits(precision)
    value = 0
    lat_pos = lat_bits - 1
    lng_pos = lng_bits - 1
    for n in range(5 * precision):
        if n % 2 == 0:
            bit = (lng_i >> lng_pos) & 1
            lng_pos -= 1
        else:
            bit = (lat_i >> lat_pos) & 1
            lat_pos -= 1
        value = (value << 1) | bit
    chars = []
    for shift in range(precision - 1, -1, -1):
        chars.append(_BASE32[(value >> (5 * shift)) & 31])
    return "".join(chars)


def index_of_hash(cell: str) -> tuple[int, int]:
    lat_i = 0
    lng_i = 0
    n = 0
    for ch in cell:
        idx = _DECODE[ch]
        for shift in range(4, -1, -1):
            bit = (idx >> shift) & 1
            if n % 2 == 0:
                lng_i = (lng_i << 1) | bit
            else:
                lat_i = (lat_i << 1) | bit
            n += 1
    return lat_i, lng_i


def encode(lat: float, lng: float, precision: int) -> str:
    lat_i, lng_i = cell_index(lat, lng, precision)
    return hash_of_index(lat_i, lng_i, precision)


def centre_of_index(lat_i: int, lng_i: int, precision: int) -> tuple[float, float]:
    height, width = cell_size(precision)
    return -90.0 + (lat_i + 0.5) * height, -180.0 + (lng_i + 0.5) * width


def decode_centre(cell: str) -> tuple[float, float]:
    lat_i, lng_i = index_of_hash(cell)
    return centre_of_index(lat_i, lng_i, len(cell))


def neighbours(cell: str) -> list[str]:
    """The 8 neighbouring cells (no pole or antimeridian handling: the region avoids both)."""
    lat_i, lng_i = index_of_hash(cell)
    p = len(cell)
    out = []
    for d_lat, d_lng in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)):
        out.append(hash_of_index(lat_i + d_lat, lng_i + d_lng, p))
    return out


def ring9(lat: float, lng: float, precision: int = 6) -> frozenset[str]:
    cell = encode(lat, lng, precision)
    return frozenset([cell, *neighbours(cell)])
