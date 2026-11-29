"""P01-T1: synth primitives agree with the system's definitions (S01-AC-12, 13, 22)."""

import random
from datetime import date

import pytest

from contact_search.domain import geohash as sys_geohash
from contact_search.synth import dates, geo, lists
from contact_search.synth.model import sub_rng
from tests.unit.synth import oracle


def _points() -> list[tuple[float, float]]:
    rng = random.Random(20260601)
    pts = [(rng.uniform(30.20, 30.45), rng.uniform(-98.40, -97.30)) for _ in range(500)]
    return [*pts, (57.64911, 10.40744)]


def test_s01_ac12_synth_geohash_agrees_with_system() -> None:
    assert geo.encode(57.64911, 10.40744, 11) == "u4pruydqqvj"
    assert sys_geohash.encode(57.64911, 10.40744, 11) == "u4pruydqqvj"
    for lat, lng in _points():
        for precision in (5, 6):
            mine = geo.encode(lat, lng, precision)
            assert mine == sys_geohash.encode(lat, lng, precision)
            assert set(geo.neighbours(mine)) == set(sys_geohash.neighbours(mine))
        cell = geo.encode(lat, lng, 6)
        c_lat, c_lng = geo.decode_centre(cell)
        assert geo.encode(round(c_lat, 5), round(c_lng, 5), 6) == cell
        assert geo.ring9(lat, lng) == oracle.ring9(lat, lng)


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (
            date(2026, 6, 1),
            {
                "last spring": (date(2026, 3, 1), date(2026, 5, 31)),
                "last summer": (date(2025, 6, 1), date(2025, 8, 31)),
                "last year": (date(2025, 1, 1), date(2025, 12, 31)),
                "last month": (date(2026, 5, 1), date(2026, 5, 31)),
            },
        ),
        (
            date(2026, 1, 10),
            {
                "last spring": (date(2025, 3, 1), date(2025, 5, 31)),
                "last summer": (date(2025, 6, 1), date(2025, 8, 31)),
                "last year": (date(2025, 1, 1), date(2025, 12, 31)),
                "last month": (date(2025, 12, 1), date(2025, 12, 31)),
            },
        ),
        (
            date(2026, 3, 15),
            {
                "last spring": (date(2025, 3, 1), date(2025, 5, 31)),
                "last summer": (date(2025, 6, 1), date(2025, 8, 31)),
                "last year": (date(2025, 1, 1), date(2025, 12, 31)),
                "last month": (date(2026, 2, 1), date(2026, 2, 28)),
            },
        ),
    ],
)
def test_s01_ac13_timeframe_windows_match_contract(
    today: date, expected: dict[str, tuple[date, date]]
) -> None:
    for phrase, window in expected.items():
        assert dates.timeframe_window(phrase, today) == window
        assert oracle.timeframe_window(phrase, today) == window
    for offset in range(0, 800, 7):
        day = date.fromordinal(date(2025, 1, 1).toordinal() + offset)
        for phrase in dates.TIMEFRAME_PHRASES:
            assert dates.timeframe_window(phrase, day) == oracle.timeframe_window(phrase, day)


def test_s01_ac13_feasible_phrases_fit_batch1() -> None:
    today = date(2026, 6, 1)
    phrases = dates.feasible_phrases(today)
    assert phrases[:2] == ("last spring", "last year")
    for phrase in phrases:
        start, _ = dates.timeframe_window(phrase, today)
        assert start <= dates.latest_batch1_event_date(today)
    # 1 March: February starts after the batch-1 bound (29 January), so it is dropped.
    assert "last month" not in dates.feasible_phrases(date(2026, 3, 1))
    assert "last year" in dates.feasible_phrases(date(2026, 1, 1))


def _place_tokens() -> set[str]:
    tokens: set[str] = set()
    for base in lists.STREET_BASES:
        tokens.update(base.lower().split())
    for suffix, abbr in lists.STREET_SUFFIXES:
        tokens.update({suffix.lower(), abbr})
    for name in (*lists.NEIGHBOURHOODS, *lists.CITIES):
        tokens.update(name.lower().split())
    return tokens


def test_s01_ac22_name_lists_disjoint_from_vocab_and_place_lists() -> None:
    assert len(lists.FIRST_NAMES) >= 60
    assert len(lists.LAST_NAMES) >= 60
    vocab = oracle.vocab_terms()
    places = _place_tokens()
    names = [*lists.FIRST_NAMES, *lists.LAST_NAMES, *lists.LEAD_FIRST_NAMES, *lists.LEAD_LAST_NAMES]
    for name in names:
        low = name.lower()
        assert low not in vocab, name
        assert low not in places, name
    for token in places:
        assert token not in vocab, token


def test_s01_ac22_feature_list_within_system_vocab() -> None:
    assert set(lists.FEATURES) <= oracle.vocab_features()
    assert len(lists.FEATURES) >= 8


def test_sub_rng_is_stable_and_independent() -> None:
    a = [sub_rng(42, "crm").random() for _ in range(3)]
    b = [sub_rng(42, "crm").random() for _ in range(3)]
    assert a == b
    assert sub_rng(42, "crm").random() != sub_rng(42, "users").random()
    assert sub_rng(42, "crm").random() != sub_rng(43, "crm").random()
