"""S00-AC-12: offline gazetteer lookup, precision, scan, place tokens and file errors."""

import json
from pathlib import Path
from typing import Any

import pytest

from contact_search.adapters.gazetteer import Gazetteer, GazetteerFileError
from contact_search.domain.geohash import encode


def test_s00_ac12_street_lookup_with_house_number(mini_gazetteer: Gazetteer) -> None:
    hit = mini_gazetteer.lookup("14 Lakeview Dr.")
    assert hit is not None
    assert (hit.kind, hit.name, hit.precision) == ("street", "Lakeview Drive", "fine")
    assert hit.geohash6 == encode(hit.lat, hit.lng, 6)
    assert hit.geohash5 == hit.geohash6[:5]
    assert mini_gazetteer.lookup("14b birchwood ln") is not None


def test_s00_ac12_neighbourhood_zip_and_miss(mini_gazetteer: Gazetteer) -> None:
    nb = mini_gazetteer.lookup("LAKEVIEW")
    assert nb is not None
    assert nb.kind == "neighbourhood"
    zp = mini_gazetteer.lookup("40712")
    assert zp is not None
    assert (zp.kind, zp.precision) == ("zip", "coarse")
    city = mini_gazetteer.lookup("harrow  bay")
    assert city is not None
    assert city.precision == "coarse"
    assert mini_gazetteer.lookup("Atlantis") is None
    assert mini_gazetteer.lookup("") is None


async def test_s00_ac12_geocode_equals_lookup(mini_gazetteer: Gazetteer) -> None:
    for text in ("14 Lakeview Dr.", "LAKEVIEW", "40712", "Atlantis"):
        assert await mini_gazetteer.geocode(text) == mini_gazetteer.lookup(text)


def test_s00_ac12_scan_longest_non_overlapping(mini_gazetteer: Gazetteer) -> None:
    text = "pool near Lakeview Drive in Harrow Bay"
    hits = mini_gazetteer.scan(text)
    assert [m.name for _, _, m in hits] == ["Lakeview Drive", "Harrow Bay"]
    assert [text[s:e] for s, e, _ in hits] == ["Lakeview Drive", "Harrow Bay"]


def test_s00_ac12_place_tokens_and_names(mini_gazetteer: Gazetteer) -> None:
    tokens = mini_gazetteer.place_tokens()
    assert {"lakeview", "drive", "dr", "harrow", "40712"} <= tokens
    names = mini_gazetteer.place_names()
    assert {"harrow bay", "lakeview dr"} <= set(names)
    assert names == sorted(names)
    assert len(mini_gazetteer.entries) == 9


def test_s00_ac12_from_file(tmp_path: Path, mini_gazetteer_entries: list[dict[str, Any]]) -> None:
    path = tmp_path / "gazetteer.json"
    path.write_text(json.dumps({"version": 1, "entries": mini_gazetteer_entries}))
    gaz = Gazetteer.from_file(path)
    assert gaz.lookup("quarry st") is not None


def test_s00_ac12_file_errors_name_the_path(
    tmp_path: Path, mini_gazetteer_entries: list[dict[str, Any]]
) -> None:
    missing = tmp_path / "missing.json"
    with pytest.raises(GazetteerFileError, match=str(missing)):
        Gazetteer.from_file(missing)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(GazetteerFileError, match=str(bad)):
        Gazetteer.from_file(bad)
    dup = tmp_path / "dup.json"
    entries = [*mini_gazetteer_entries, dict(mini_gazetteer_entries[3], place_id="st_9999")]
    entries[-1]["name"] = "Other Street"
    entries[-1]["aliases"] = ["lakeview dr"]
    dup.write_text(json.dumps({"version": 1, "entries": entries}))
    with pytest.raises(GazetteerFileError, match="duplicate") as info:
        Gazetteer.from_file(dup)
    assert str(dup) in str(info.value)
    shape = tmp_path / "shape.json"
    shape.write_text("[]")
    with pytest.raises(GazetteerFileError, match=str(shape)):
        Gazetteer.from_file(shape)


def test_s00_ac12_invalid_entry_rejected(mini_gazetteer_entries: list[dict[str, Any]]) -> None:
    broken = dict(mini_gazetteer_entries[0], precision="exact")
    with pytest.raises(GazetteerFileError, match="precision"):
        Gazetteer.from_entries([broken])
    with pytest.raises(GazetteerFileError, match="lat/lng"):
        Gazetteer.from_entries([dict(mini_gazetteer_entries[0], lat="30.1")])


def test_s00_ac12_large_input_is_bounded(mini_gazetteer: Gazetteer) -> None:
    assert mini_gazetteer.lookup("x" * 10_000) is None
    assert mini_gazetteer.lookup("lakeview " * 1200) is None


# ---------------------------------------------------------------- S02-AC-37 find_places


async def test_s02_ac37_find_places_text_order_longest_match(mini_gazetteer: Gazetteer) -> None:
    found = await mini_gazetteer.find_places("Lakeview Drive near Old Mill in Harrow Bay")
    assert [m.name for m in found] == ["Lakeview Drive", "Old Mill", "Harrow Bay"]


async def test_s02_ac37_find_places_aliases_and_case(mini_gazetteer: Gazetteer) -> None:
    for text in ("liked lakeview dr", "LAKEVIEW DRIVE"):
        assert [m.name for m in await mini_gazetteer.find_places(text)] == ["Lakeview Drive"]


async def test_s02_ac37_find_places_bounded_to_scan_cap(mini_gazetteer: Gazetteer) -> None:
    pad = "x" * 3989
    before = pad + " Mill Road"  # the mention ends at character 3999
    assert len(before) < 4000
    assert [m.name for m in await mini_gazetteer.find_places(before)] == ["Mill Road"]
    after = "x" * 4001 + " Mill Road"  # the mention starts after character 4000
    assert await mini_gazetteer.find_places(after) == []


async def test_s02_ac37_find_places_equals_scan(mini_gazetteer: Gazetteer) -> None:
    texts = (
        "pool near Lakeview Drive in Harrow Bay",
        "Quarry St, then birchwood ln, zip 40713",
        "Old Mill and Lakeview",
        "14 Lakeview Dr.",
    )
    for text in texts:
        assert await mini_gazetteer.find_places(text) == [
            m for _, _, m in mini_gazetteer.scan(text)
        ]
    assert await mini_gazetteer.find_places("a quiet street with a big garden") == []
    assert await mini_gazetteer.find_places("") == []
