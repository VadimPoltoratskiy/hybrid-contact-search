"""P02a-T5: entity resolution decisions (DESIGN A8, D10, Contracts 6)."""

import pytest
from rapidfuzz.distance import JaroWinkler

from contact_search.domain import entity_resolution
from contact_search.domain.entity_resolution import (
    deterministic_links,
    finalise,
    fuzzy_links,
    normalise_name,
)
from contact_search.domain.models import ContactLink, ContactRef

DANA = ContactRef(contact_id="c_10042", first_name="Dana", last_name="Whitlock")
MARIA = ContactRef(contact_id="c_10043", first_name="María", last_name="López")
OTHER = ContactRef(contact_id="c_10001", first_name="Ravi", last_name="Okafor")


def test_normalise_name_folds_accents_case_and_spaces() -> None:
    assert normalise_name("  María   LÓPEZ ") == "maria lopez"


def test_s02_ac22_each_key_type_links_with_confidence_1() -> None:
    assert deterministic_links([DANA], [], []) == [
        ContactLink(contact_id="c_10042", confidence=1.0, method="contact_id")
    ]
    assert deterministic_links([], [DANA], []) == [
        ContactLink(contact_id="c_10042", confidence=1.0, method="email")
    ]
    assert deterministic_links([], [], [DANA]) == [
        ContactLink(contact_id="c_10042", confidence=1.0, method="phone")
    ]


def test_s02_ac22_multi_key_hit_takes_strongest_method() -> None:
    assert deterministic_links([], [DANA], [DANA]) == [
        ContactLink(contact_id="c_10042", confidence=1.0, method="email")
    ]
    links = deterministic_links([DANA], [DANA, MARIA], [MARIA, DANA])
    assert links == [
        ContactLink(contact_id="c_10042", confidence=1.0, method="contact_id"),
        ContactLink(contact_id="c_10043", confidence=1.0, method="email"),
    ]


def test_s02_ac23_threshold_on_computed_scores() -> None:
    near, far = "Dana Whitlok", "Wana Whitlock"
    near_score = JaroWinkler.similarity(normalise_name(near), "dana whitlock")
    far_score = JaroWinkler.similarity(normalise_name(far), "dana whitlock")
    assert near_score >= 0.9 > far_score >= 0.89
    assert fuzzy_links([near], [DANA]) == [
        ContactLink(contact_id="c_10042", confidence=round(near_score, 4), method="name_geohash6")
    ]
    assert fuzzy_links([far], [DANA]) == []


def test_s02_ac23_accent_folded_full_name_matches() -> None:
    assert fuzzy_links(["Maria Lopez"], [MARIA, OTHER]) == [
        ContactLink(contact_id="c_10043", confidence=1.0, method="name_geohash6")
    ]


def test_s02_ac23_single_token_and_last_first_never_link() -> None:
    assert fuzzy_links(["Dana"], [DANA]) == []
    assert fuzzy_links(["Whitlock"], [DANA]) == []
    assert fuzzy_links(["Whitlock Dana"], [DANA]) == []


@pytest.mark.parametrize(("score", "links"), [(0.89996, False), (0.9, True), (0.95, True)])
def test_s02_ac23_raw_score_compared_before_rounding(
    monkeypatch: pytest.MonkeyPatch, score: float, links: bool
) -> None:
    class _Stub:
        @staticmethod
        def similarity(a: str, b: str) -> float:
            return score

    monkeypatch.setattr(entity_resolution, "JaroWinkler", _Stub)
    out = fuzzy_links(["Dana Whitlock"], [DANA])
    if links:
        assert out == [ContactLink(contact_id="c_10042", confidence=score, method="name_geohash6")]
    else:
        assert out == []


def test_s02_ac23_two_candidates_both_link_with_own_score() -> None:
    twin = ContactRef(contact_id="c_10050", first_name="Dana", last_name="Whitlocke")
    out = fuzzy_links(["Dana Whitlock"], [twin, DANA])
    assert [link.contact_id for link in out] == ["c_10042", "c_10050"]
    assert out[0].confidence == 1.0
    assert out[1].confidence == round(JaroWinkler.similarity("dana whitlock", "dana whitlocke"), 4)


def test_s02_ac25_links_sorted_and_contact_ids_distinct() -> None:
    links = [
        ContactLink(contact_id="c_3", confidence=1.0, method="phone"),
        ContactLink(contact_id="c_1", confidence=1.0, method="email"),
        ContactLink(contact_id="c_3", confidence=0.95, method="name_geohash6"),
        ContactLink(contact_id="c_2", confidence=0.91, method="name_geohash6"),
    ]
    ordered, contact_ids = finalise(links)
    assert [link.contact_id for link in ordered] == ["c_1", "c_2", "c_3"]
    assert ordered[2].method == "phone"
    assert contact_ids == ("c_1", "c_2", "c_3")
    assert finalise([]) == ((), ())
