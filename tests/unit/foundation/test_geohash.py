"""S00-AC-2: in-repo geohash (ADR-002)."""

import random

import pytest

from contact_search.domain.geohash import cell_and_neighbours, decode_bbox, encode, neighbours


def test_s00_ac2_reference_vector() -> None:
    assert encode(57.64911, 10.40744, 11) == "u4pruydqqvj"


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        (
            "u4pruy",
            ["u4pruz", "u4prvp", "u4prvn", "u4prvj", "u4pruv", "u4prut", "u4pruw", "u4prux"],
        ),
        ("u4pru", ["u4r2h", "u4r2j", "u4prv", "u4prt", "u4prs", "u4pre", "u4prg", "u4r25"]),
        ("dqcjq", ["dqcjw", "dqcjx", "dqcjr", "dqcjp", "dqcjn", "dqcjj", "dqcjm", "dqcjt"]),
        (
            "9v6kpm",
            ["9v6kpq", "9v6kpw", "9v6kpt", "9v6kps", "9v6kpk", "9v6kph", "9v6kpj", "9v6kpn"],
        ),
    ],
)
def test_s00_ac2_neighbour_vectors(cell: str, expected: list[str]) -> None:
    assert neighbours(cell) == expected


def test_s00_ac2_cell_and_neighbours() -> None:
    cells = cell_and_neighbours("9v6kpm")
    assert len(cells) == 9
    assert len(set(cells)) == 9
    assert cells[0] == "9v6kpm"
    assert list(cells[1:]) == neighbours("9v6kpm")


def test_s00_ac2_prefix_property_and_bbox_round_trip() -> None:
    rng = random.Random(20260601)
    for _ in range(200):
        lat, lng = rng.uniform(-89.9, 89.9), rng.uniform(-179.9, 179.9)
        g6 = encode(lat, lng, 6)
        assert encode(lat, lng, 5) == g6[:5]
        lat_lo, lat_hi, lng_lo, lng_hi = decode_bbox(g6)
        assert lat_lo <= lat <= lat_hi
        assert lng_lo <= lng <= lng_hi
        assert encode((lat_lo + lat_hi) / 2, (lng_lo + lng_hi) / 2, 6) == g6


def test_s00_ac2_antimeridian_wraps() -> None:
    cell = encode(0.0, 179.99, 6)
    ns = neighbours(cell)
    assert len(ns) == 8
    assert len(set(ns)) == 8
    assert cell not in ns
    assert any(decode_bbox(n)[3] <= 0 for n in ns)


def test_s00_ac2_poles_omit_cells_beyond() -> None:
    north = encode(89.999, 0.0, 4)
    assert len(neighbours(north)) == 5


def test_s00_ac2_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="precision"):
        encode(0.0, 0.0, 13)
    with pytest.raises(ValueError, match="range"):
        encode(91.0, 0.0, 5)
    with pytest.raises(ValueError, match="character"):
        decode_bbox("abc!")
