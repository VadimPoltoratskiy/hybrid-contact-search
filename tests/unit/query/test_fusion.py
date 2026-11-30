"""P04a-T3, P04c-T1, P04d-T1: grouping, RRF, evidence, leads, lexical fusion modes, tiers.

D5, ADR-003 (and its 2026-11-29 amendment), ADR-013, AC-6, S04-AC-24..S04-AC-28,
S04-AC-47..S04-AC-49, S04-AC-50..S04-AC-52.
"""

import dataclasses
import inspect
import random
import typing
from datetime import date

import pytest

from contact_search.domain.fusion import (
    EVIDENCE_CAP,
    LEAD_CAP,
    RESULT_CAP,
    LexicalFusion,
    TieredHit,
    choose_lexical_fusion,
    content_match_count,
    fuse_degraded_chunks,
    fuse_degraded_place,
    group_chunks,
    group_place_chunks,
    has_content_beyond_place,
    is_place_only_lexical,
    lexical_ranking,
    order_place_chunks,
    place_contact_ranking,
    place_evidence,
    place_leads,
    possible_new_leads,
    rrf,
    semantic_ranking,
    tiered_union,
    top_evidence,
)
from contact_search.domain.models import (
    ContactLink,
    DateRange,
    GeoCircle,
    LexicalHit,
    LexicalQuery,
    LocationFilter,
    ParsedProperty,
    ParsedQuery,
    PlaceChunk,
    VectorHit,
)

LINK_MIN = 0.9


def _hit(chunk_id: str, score: float, *links: tuple[str, float], tier: int = 0) -> TieredHit:
    return TieredHit(tier=tier, hit=_vhit(chunk_id, score, *links))


def _vhit(chunk_id: str, score: float, *links: tuple[str, float]) -> VectorHit:
    return VectorHit(
        chunk_id=chunk_id,
        doc_id=chunk_id.rsplit(":", 1)[0],
        source="showing_notes",
        event_date=date(2026, 4, 1),
        text=f"text of {chunk_id}",
        links=tuple(
            ContactLink(contact_id=c, confidence=conf, method="email") for c, conf in links
        ),
        score=score,
    )


def _lex(contact_id: str, score: float) -> LexicalHit:
    return LexicalHit(contact_id=contact_id, first_name="F", last_name="L", score=score)


def test_ac06_rrf_crafted_lists() -> None:
    fused = rrf(["A", "B"], ["B", "C"], k=60)
    assert [e.contact_id for e in fused] == ["B", "A", "C"]
    assert fused[0].score == 1 / 62 + 1 / 61
    assert fused[1].score == 1 / 61
    assert fused[2].score == 1 / 62


def test_s04_ac24_ties_by_contact_id() -> None:
    fused = rrf(["Z", "Y"], ["Y", "Z"], k=60)
    assert [e.contact_id for e in fused] == ["Y", "Z"]
    assert fused[0].score == fused[1].score
    assert lexical_ranking([_lex("b", 1.0), _lex("a", 1.0), _lex("c", 2.0)]) == ["c", "a", "b"]
    grouping = group_chunks(
        [_hit("x:1", 0.5, ("b", 1.0)), _hit("x:2", 0.5, ("a", 1.0)), _hit("x:3", 0.7, ("c", 1.0))],
        link_min=LINK_MIN,
    )
    assert semantic_ranking(grouping, {"a", "b", "c"}) == ["c", "a", "b"]


def test_s04_ac24_k_changes_scores() -> None:
    fused = rrf(["A", "B"], ["B", "C"], k=10)
    assert [e.contact_id for e in fused] == ["B", "A", "C"]
    assert [e.score for e in fused] == [1 / 12 + 1 / 11, 1 / 11, 1 / 12]


def test_s04_ac24_ranks_only_for_present_lists() -> None:
    by_id = {e.contact_id: e for e in rrf(["A", "B"], ["B", "C"], k=60)}
    assert (by_id["A"].lexical_rank, by_id["A"].semantic_rank) == (1, None)
    assert (by_id["B"].lexical_rank, by_id["B"].semantic_rank) == (2, 1)
    assert (by_id["C"].lexical_rank, by_id["C"].semantic_rank) == (None, 2)


def test_s04_ac25_weak_link_not_counted() -> None:
    grouping = group_chunks([_hit("w:1", 0.9, ("weak", 0.85))], link_min=LINK_MIN)
    assert "weak" not in grouping.contacts
    assert semantic_ranking(grouping, {"weak"}) == []
    assert [h.chunk_id for h in grouping.lead_candidates] == ["w:1"]
    # A chunk with one qualifying and one weak link counts only for the qualifying contact.
    mixed = group_chunks([_hit("m:1", 0.9, ("strong", 0.95), ("weak", 0.5))], link_min=LINK_MIN)
    assert set(mixed.contacts) == {"strong"}
    assert mixed.lead_candidates == ()


def test_s04_ac26_unlinked_and_weak_only_are_leads() -> None:
    hits = [
        _hit("lead:b", 0.80),
        _hit("lead:a", 0.80, ("weak", 0.5)),
        _hit("lead:c", 0.95, ("weak", 0.85)),
        _hit("lead:d", 0.10),
        _hit("lead:e", 0.20),
        _hit("lead:f", 0.30),
        _hit("lead:g", 0.05),
        _hit("ok:1", 0.99, ("c1", 1.0)),
    ]
    grouping = group_chunks(hits, link_min=LINK_MIN)
    leads = possible_new_leads(grouping)
    assert [p.chunk_id for p in leads] == ["lead:c", "lead:a", "lead:b", "lead:f", "lead:e"]
    assert len(leads) == LEAD_CAP
    dumped = repr([p.model_dump() for p in leads])
    assert "weak" not in dumped
    assert "c1" not in dumped


def test_s04_ac27_top3_evidence() -> None:
    hits = [
        _hit(f"c:{i}", s, ("A", 0.95)) for i, s in enumerate([0.5, 0.9, 0.7, 0.9, 0.2, 0.6, 0.7])
    ]
    grouping = group_chunks(hits, link_min=LINK_MIN)
    evidence = top_evidence(grouping.contacts["A"].chunks)
    assert len(evidence) == EVIDENCE_CAP
    assert [p.chunk_id for p in evidence] == ["c:1", "c:3", "c:2"]
    assert grouping.contacts["A"].best_score == 0.9
    # The same chunk may be evidence for two contacts.
    shared = group_chunks([_hit("s:1", 0.8, ("A", 1.0), ("B", 0.95))], link_min=LINK_MIN)
    assert [p.chunk_id for p in top_evidence(shared.contacts["A"].chunks)] == ["s:1"]
    assert [p.chunk_id for p in top_evidence(shared.contacts["B"].chunks)] == ["s:1"]


def test_s04_ac28_result_and_lead_caps() -> None:
    lexical = [f"c{i:02d}" for i in range(60)]
    assert RESULT_CAP == 20
    assert len(rrf(lexical, [], k=60)) == RESULT_CAP
    grouping = group_chunks([_hit(f"lead:{i:02d}", 0.5) for i in range(30)], link_min=LINK_MIN)
    assert len(possible_new_leads(grouping)) == LEAD_CAP


def test_s04_ac6_unhydrated_contact_chunks_dropped() -> None:
    hits = [_hit("y:1", 0.9, ("Y", 1.0)), _hit("x:1", 0.8, ("X", 1.0)), _hit("u:1", 0.7)]
    grouping = group_chunks(hits, link_min=LINK_MIN)
    assert semantic_ranking(grouping, {"X"}) == ["X"]
    leads = [p.chunk_id for p in possible_new_leads(grouping)]
    assert "y:1" not in leads  # had a qualifying link, so it is never a lead
    assert leads == ["u:1"]


# ---------------------------------------------------------------- P04c: lexical fusion modes

LEX = ["A", "B", "C"]
SEM = ["C", "D"]
CIRCLE = GeoCircle(lat=30.27, lng=-97.74, radius_m=400)


def _scores(entries: list[typing.Any]) -> dict[str, float]:
    return {e.contact_id: e.score for e in entries}


def test_s04_ac47_ignored_lexical_worked_example() -> None:
    fused = rrf(LEX, SEM, k=60, lexical_fusion="ignored")
    assert [e.contact_id for e in fused] == ["C", "D"]
    assert [e.score for e in fused] == [0.0 + 1 / 61, 0.0 + 1 / 62]
    by_id = {e.contact_id: e for e in fused}
    assert (by_id["C"].lexical_rank, by_id["C"].semantic_rank) == (3, 1)
    assert (by_id["D"].lexical_rank, by_id["D"].semantic_rank) == (None, 2)
    assert "A" not in by_id
    assert "B" not in by_id


def test_s04_ac47_ignored_cap_fills_with_semantic() -> None:
    lexical = [f"lex{i:02d}" for i in range(25)]
    semantic = [f"sem{i:02d}" for i in range(25)]
    fused = rrf(lexical, semantic, k=60, lexical_fusion="ignored")
    assert len(fused) == RESULT_CAP
    assert all(e.semantic_rank is not None for e in fused)
    assert [e.contact_id for e in fused] == semantic[:RESULT_CAP]


def test_s04_ac48_set_lexical_worked_example() -> None:
    fused = rrf(LEX, SEM, k=60, lexical_fusion="set")
    assert [e.contact_id for e in fused] == ["C", "A", "B", "D"]
    assert [e.score for e in fused] == [1 / 61 + 1 / 61, 1 / 61, 1 / 61, 1 / 62]
    by_id = {e.contact_id: e for e in fused}
    assert [by_id[c].lexical_rank for c in ("A", "B", "C")] == [1, 2, 3]
    assert [by_id[c].semantic_rank for c in ("C", "D")] == [1, 2]
    assert by_id["A"].semantic_rank is None
    assert by_id["D"].lexical_rank is None


def test_s04_ac48_k_changes_scores() -> None:
    fused = rrf(LEX, SEM, k=10, lexical_fusion="set")
    assert [e.contact_id for e in fused] == ["C", "A", "B", "D"]
    assert [e.score for e in fused] == [1 / 11 + 1 / 11, 1 / 11, 1 / 11, 1 / 12]


@pytest.mark.parametrize("explicit", [False, True])
def test_s04_ac49_positional_default_unchanged(explicit: bool) -> None:
    fused = rrf(LEX, SEM, k=60, lexical_fusion="positional") if explicit else rrf(LEX, SEM, k=60)
    assert [e.contact_id for e in fused] == ["C", "A", "B", "D"]
    assert _scores(fused) == {"C": 1 / 63 + 1 / 61, "A": 1 / 61, "B": 1 / 62, "D": 1 / 62}
    by_id = {e.contact_id: e for e in fused}
    assert [by_id[c].lexical_rank for c in ("A", "B", "C")] == [1, 2, 3]
    assert (by_id["D"].lexical_rank, by_id["D"].semantic_rank) == (None, 2)


@pytest.mark.parametrize(
    ("parsed", "expected"),
    [
        (ParsedQuery(property=ParsedProperty(type="house")), True),
        (ParsedQuery(property=ParsedProperty(beds=0)), True),
        (ParsedQuery(property=ParsedProperty(features=("pool",))), True),
        (ParsedQuery(intent="seller"), True),
        (
            ParsedQuery(timeframe=DateRange(start=date(2026, 3, 1), end=date(2026, 5, 31))),
            True,
        ),
        (ParsedQuery(), False),
        (
            ParsedQuery(name_fragment="x", location_text="Lakeview Drive", semantic_text="y"),
            False,
        ),
    ],
)
def test_s04_ac49_content_predicate_fields(parsed: ParsedQuery, expected: bool) -> None:
    assert has_content_beyond_place(parsed) is expected


@pytest.mark.parametrize(
    ("lexical", "expected"),
    [
        (LexicalQuery(near=CIRCLE), True),
        (LexicalQuery(near=CIRCLE, coarse=LocationFilter(field="zip", values=("78734",))), True),
        (LexicalQuery(near=CIRCLE, name_text="dana"), False),
        (LexicalQuery(near=CIRCLE, email="dana@example.com"), False),
        (LexicalQuery(near=CIRCLE, phone="+15125550100"), False),
        (LexicalQuery(near=None, name_text="dana"), False),
        (None, False),
    ],
)
def test_s04_ac49_place_only_predicate(lexical: LexicalQuery | None, expected: bool) -> None:
    assert is_place_only_lexical(lexical) is expected


CONTENT = ParsedQuery(location_text="Lakeview Drive", property=ParsedProperty(features=("pool",)))
PLACE = ParsedQuery(location_text="Lakeview Drive")


@pytest.mark.parametrize(
    ("parsed", "lexical", "expected"),
    [
        (CONTENT, LexicalQuery(near=CIRCLE), "ignored"),
        (PLACE, LexicalQuery(near=CIRCLE), "set"),
        (CONTENT, LexicalQuery(near=CIRCLE, name_text="dana"), "positional"),
        (CONTENT, None, "positional"),
        (PLACE, None, "positional"),
    ],
)
def test_s04_ac49_choose_mode_matrix(
    parsed: ParsedQuery, lexical: LexicalQuery | None, expected: LexicalFusion
) -> None:
    assert choose_lexical_fusion(parsed, lexical) == expected


def test_s04_ac49_choice_reads_parse_and_clauses_only() -> None:
    assert list(inspect.signature(choose_lexical_fusion).parameters) == ["parsed", "lexical"]
    hints = typing.get_type_hints(choose_lexical_fusion)
    assert hints["parsed"] is ParsedQuery
    assert hints["lexical"] == LexicalQuery | None


# ---------------------------------------------------------------- P04d: tiered relaxation union


def _triples(hits: tuple[TieredHit, ...]) -> list[tuple[str, int, float]]:
    return [(h.chunk_id, h.tier, h.score) for h in hits]


def test_s04_ac50_first_tier_and_its_raw_score_kept() -> None:
    tagged = [
        _hit("a", 0.50, tier=0),
        _hit("a", 0.90, tier=1),
        _hit("b", 0.70, tier=1),
        _hit("b", 0.95, tier=2),
        _hit("c", 0.99, tier=2),
    ]
    union = tiered_union(tagged, limit=50)
    assert _triples(union) == [("a", 0, 0.50), ("b", 1, 0.70), ("c", 2, 0.99)]
    # The kept element is the tier's own hit: its raw score, no arithmetic.
    assert union[0].hit is tagged[0].hit
    assert union[1].hit is tagged[2].hit
    assert union[2].hit is tagged[4].hit
    assert [h.score for h in union] == [tagged[0].hit.score, tagged[2].hit.score, 0.99]


def test_s04_ac50_order_tier_score_chunk_id() -> None:
    tagged = [
        _hit("t1:hi", 0.99, tier=1),
        _hit("t0:z", 0.40, tier=0),
        _hit("t0:a", 0.40, tier=0),
        _hit("t0:hi", 0.60, tier=0),
        _hit("t1:lo", 0.10, tier=1),
    ]
    union = tiered_union(tagged, limit=50)
    assert [h.chunk_id for h in union] == ["t0:hi", "t0:a", "t0:z", "t1:hi", "t1:lo"]


def test_s04_ac50_tier0_chunk_absent_from_later_calls_stays() -> None:
    tagged = [_hit("only0", 0.30, tier=0), _hit("x", 0.90, tier=1), _hit("y", 0.95, tier=2)]
    union = tiered_union(tagged, limit=50)
    assert _triples(union)[0] == ("only0", 0, 0.30)
    assert {h.chunk_id for h in union} == {"only0", "x", "y"}


def test_s04_ac50_cap_keeps_stricter_tiers_first() -> None:
    tier0 = [_hit(f"t0:{i}", 0.1, tier=0) for i in range(9)]
    tier1 = [_hit(f"t1:{i:02d}", round(0.9 - i * 0.01, 2), tier=1) for i in range(50)]
    union = tiered_union(tier0 + tier1, limit=50)
    assert len(union) == 50
    assert [h.chunk_id for h in union[:9]] == [f"t0:{i}" for i in range(9)]
    assert all(h.tier == 0 for h in union[:9])
    assert [h.chunk_id for h in union[9:]] == [f"t1:{i:02d}" for i in range(41)]
    assert union[-1].score == 0.5


def test_s04_ac50_input_order_independent() -> None:
    tagged = [
        _hit("a", 0.5, tier=0),
        _hit("a", 0.9, tier=1),
        _hit("b", 0.7, tier=1),
        _hit("b", 0.8, tier=1),  # a duplicate inside one tier keeps the higher score
        _hit("b", 0.95, tier=2),
        _hit("c", 0.99, tier=2),
        _hit("d", 0.99, tier=2),
        _hit("e", 0.10, tier=0),
    ]
    expected = tiered_union(tagged, limit=50)
    shuffled = list(tagged)
    random.Random(7).shuffle(shuffled)
    assert tiered_union(list(reversed(tagged)), limit=50) == expected
    assert tiered_union(shuffled, limit=50) == expected
    assert ("b", 1, 0.8) in _triples(expected)


def _h007_tagged(*, tiered: bool) -> list[TieredHit]:
    strict = ("listing_descriptions:L-1104:0", 0.7635, "c_10018")
    rows = [
        (*strict, 0),
        (*strict, 1),
        (*strict, 2),
        ("listing_descriptions:L-1029:0", 0.7629, "c_10044", 1),
        ("showing_notes:84410:0", 0.7737, "c_10058", 2),
        ("showing_notes:84015:0", 0.7636, "c_10120", 2),
    ]
    return [
        _hit(chunk_id, score, (contact, 1.0), tier=tier if tiered else 0)
        for chunk_id, score, contact, tier in rows
    ]


def test_s04_ac51_h007_strict_tier_outranks_higher_scores() -> None:
    contacts = {"c_10018", "c_10044", "c_10058", "c_10120"}
    tiered = group_chunks(tiered_union(_h007_tagged(tiered=True), limit=50), link_min=LINK_MIN)
    assert semantic_ranking(tiered, contacts) == ["c_10018", "c_10044", "c_10058", "c_10120"]
    assert tiered.contacts["c_10018"].best_tier == 0
    untiered = group_chunks(tiered_union(_h007_tagged(tiered=False), limit=50), link_min=LINK_MIN)
    assert semantic_ranking(untiered, contacts) == ["c_10058", "c_10120", "c_10018", "c_10044"]


def test_s04_ac51_best_pair_is_lowest_tier_not_max_score() -> None:
    grouping = group_chunks(
        [
            _hit("x:0", 0.50, ("X", 1.0), tier=0),
            _hit("x:2", 0.99, ("X", 1.0), tier=2),
            _hit("y:0", 0.60, ("Y", 1.0), tier=0),
            _hit("z:1", 0.98, ("Z", 1.0), tier=1),
        ],
        link_min=LINK_MIN,
    )
    x = grouping.contacts["X"]
    assert (x.best_tier, x.best_score) == (0, 0.50)
    assert [h.chunk_id for h in x.chunks] == ["x:0", "x:2"]
    assert semantic_ranking(grouping, {"X", "Y", "Z"}) == ["Y", "X", "Z"]


def test_s04_ac51_same_tier_by_score_then_contact_id() -> None:
    grouping = group_chunks(
        [
            _hit("b:1", 0.7, ("B", 1.0), tier=1),
            _hit("a:1", 0.7, ("A", 1.0), tier=1),
            _hit("c:1", 0.8, ("C", 1.0), tier=1),
        ],
        link_min=LINK_MIN,
    )
    assert semantic_ranking(grouping, {"A", "B", "C"}) == ["C", "A", "B"]


def test_s04_ac51_weak_link_tier_never_counts() -> None:
    grouping = group_chunks(
        [
            _hit("w:0", 0.95, ("W", 0.85), tier=0),
            _hit("w:2", 0.60, ("W", 1.0), tier=2),
        ],
        link_min=LINK_MIN,
    )
    assert grouping.contacts["W"].best_tier == 2
    assert grouping.contacts["W"].best_score == 0.60
    assert [h.chunk_id for h in grouping.lead_candidates] == ["w:0"]


def test_s04_ac51_group_chunks_keeps_strictest_tier_without_union() -> None:
    grouping = group_chunks(
        [_hit("s:1", 0.9, ("A", 1.0), tier=2), _hit("s:1", 0.5, ("A", 1.0), tier=0)],
        link_min=LINK_MIN,
    )
    a = grouping.contacts["A"]
    assert (a.best_tier, a.best_score, len(a.chunks)) == (0, 0.5, 1)


def test_s04_ac52_evidence_tier_first() -> None:
    grouping = group_chunks(
        [
            _hit("p:t2c", 0.7, ("P", 1.0), tier=2),
            _hit("p:t2a", 0.9, ("P", 1.0), tier=2),
            _hit("p:t0", 0.5, ("P", 1.0), tier=0),
            _hit("p:t2b", 0.8, ("P", 1.0), tier=2),
        ],
        link_min=LINK_MIN,
    )
    evidence = top_evidence(grouping.contacts["P"].chunks)
    assert [p.chunk_id for p in evidence] == ["p:t0", "p:t2a", "p:t2b"]


def test_s04_ac52_leads_tier_first_and_capped() -> None:
    two = group_chunks(
        [_hit("u:1", 0.95, tier=1), _hit("w:0", 0.4, ("weak", 0.85), tier=0)],
        link_min=LINK_MIN,
    )
    assert [p.chunk_id for p in possible_new_leads(two)] == ["w:0", "u:1"]
    seven = group_chunks(
        [
            _hit("l2:a", 0.99, tier=2),
            _hit("l1:a", 0.50, tier=1),
            _hit("l0:a", 0.10, tier=0),
            _hit("l1:b", 0.90, tier=1),
            _hit("l0:b", 0.20, tier=0),
            _hit("l2:b", 0.98, tier=2),
            _hit("l1:c", 0.70, tier=1),
        ],
        link_min=LINK_MIN,
    )
    leads = possible_new_leads(seven)
    assert len(leads) == LEAD_CAP
    assert [p.chunk_id for p in leads] == ["l0:b", "l0:a", "l1:b", "l1:c", "l1:a"]


def test_s04_ac50_tiered_hit_is_domain_and_frozen() -> None:
    tiered = _hit("f:1", 0.5, tier=1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        tiered.tier = 0  # type: ignore[misc]
    assert TieredHit.__module__ == "contact_search.domain.fusion"
    assert (tiered.chunk_id, tiered.score) == ("f:1", 0.5)


# ---------------------------------------------------------------- P04g-T1: degraded place fusion


def test_s04_ac64_degraded_place_worked_example() -> None:
    fused = fuse_degraded_place(["A", "B"], {"B", "C", "D"}, k=60)
    assert [e.contact_id for e in fused] == ["B", "A", "C", "D"]
    assert [e.score for e in fused] == [1 / 62 + 1 / 61, 1 / 61, 1 / 61, 1 / 61]
    assert [e.lexical_rank for e in fused] == [1, 2, 3, 4]
    assert all(e.semantic_rank is None for e in fused)


def test_s04_ac64_place_is_a_set() -> None:
    as_set = fuse_degraded_place(["A", "B"], {"B", "C", "D"}, k=60)
    as_list = fuse_degraded_place(["A", "B"], ["D", "C", "B", "C"], k=60)
    assert as_list == as_set


def test_s04_ac64_caps_at_twenty() -> None:
    place = [f"c{i:02d}" for i in range(60)]
    fused = fuse_degraded_place([], reversed(place), k=60)
    assert len(fused) == RESULT_CAP == 20
    assert [e.contact_id for e in fused] == sorted(place)[:20]
    assert [e.lexical_rank for e in fused] == list(range(1, 21))


def test_s04_ac64_empty_place_equals_positional_baseline() -> None:
    fused = fuse_degraded_place(["A", "B", "C"], [], k=60)
    expected = rrf(["A", "B", "C"], [], k=60)
    assert [(e.contact_id, e.score, e.lexical_rank) for e in fused] == [
        (e.contact_id, e.score, e.lexical_rank) for e in expected
    ]
    assert all(e.semantic_rank is None for e in fused)


# ---------------------------------------------------------------- degraded place chunks (ADR-015)


def _pc(
    chunk_id: str,
    *links: tuple[str, float],
    day: date = date(2026, 4, 1),
    features: tuple[str, ...] = (),
    ptype: str | None = None,
    intent: str | None = None,
) -> PlaceChunk:
    return PlaceChunk.model_validate(
        {
            "chunk_id": chunk_id,
            "doc_id": chunk_id.rsplit(":", 1)[0],
            "source": "showing_notes",
            "event_date": day,
            "text": f"text of {chunk_id}",
            "links": [
                {"contact_id": c, "confidence": conf, "method": "email"} for c, conf in links
            ],
            "features": features,
            "property_type": ptype,
            "intent": intent,
        }
    )


CONTENT = ParsedQuery(
    property=ParsedProperty(type="townhouse", features=("pool", "solar")),
    intent="seller",
    timeframe=DateRange(start=date(2026, 3, 1), end=date(2026, 5, 31)),
)


def test_s04_ac73_count_order_and_cap() -> None:
    three = _pc("c:3:0", day=date(2025, 1, 1), features=("pool", "solar"), ptype="townhouse")
    one = _pc("c:1:0", day=date(2024, 1, 1), intent="seller")
    zero = _pc("c:0:0", day=date(2026, 6, 1))  # newest, just after the window
    assert [content_match_count(c, CONTENT) for c in (three, one, zero)] == [3, 1, 0]
    ordered = order_place_chunks([zero, one, three], CONTENT, limit=50)
    assert [c.chunk_id for c in ordered] == ["c:3:0", "c:1:0", "c:0:0"]

    # Equal counts: newest event_date first, then chunk_id.
    old = _pc("a:1:0", day=date(2025, 1, 1))
    new_b = _pc("b:1:0", day=date(2025, 6, 1))
    new_a = _pc("a:2:0", day=date(2025, 6, 1))
    assert [c.chunk_id for c in order_place_chunks([old, new_b, new_a], CONTENT, limit=50)] == [
        "a:2:0",
        "b:1:0",
        "a:1:0",
    ]

    # Each content member adds 1; dates on the window bounds count.
    outside = date(2025, 1, 1)
    singles = [
        _pc("s:1:0", day=outside, features=("pool",)),
        _pc("s:2:0", day=outside, ptype="townhouse"),
        _pc("s:3:0", day=outside, intent="seller"),
        _pc("s:4:0", day=date(2026, 3, 1)),
        _pc("s:5:0", day=date(2026, 5, 31)),
    ]
    assert [content_match_count(c, CONTENT) for c in singles] == [1, 1, 1, 1, 1]
    assert content_match_count(_pc("s:6:0", day=date(2026, 6, 1)), CONTENT) == 0
    # A derived feature counts once; other stored features and a null type/intent count 0.
    dup = ParsedQuery(property=ParsedProperty(features=("pool", "pool")))
    assert content_match_count(_pc("d:1:0", features=("pool", "garage")), dup) == 1
    assert content_match_count(_pc("d:2:0"), ParsedQuery()) == 0

    many = [_pc(f"m:{i:02d}:0", day=date(2026, 1, 1)) for i in range(60)]
    capped = order_place_chunks(many, CONTENT, limit=50)
    assert [c.chunk_id for c in capped] == [f"m:{i:02d}:0" for i in range(50)]

    duplicated = order_place_chunks([three, three, one], CONTENT, limit=50)
    assert [c.chunk_id for c in duplicated] == ["c:3:0", "c:1:0"]
    # The cut comes after ordering.
    assert order_place_chunks([zero, one, three], CONTENT, limit=1) == (three,)


def test_s04_ac74_grouping_evidence_and_leads() -> None:
    five = [_pc(f"a:{i}:0", ("A", 0.95)) for i in range(5)]
    weak = _pc("w:1:0", ("W", 0.85))
    unlinked = _pc("u:1:0")
    shared = _pc("s:1:0", ("B", 1.0), ("C", 0.9))
    extra_leads = [_pc(f"l:{i}:0") for i in range(5)]
    ordered = [shared, *five, weak, unlinked, *extra_leads]
    grouping = group_place_chunks(ordered, link_min=LINK_MIN)

    assert grouping.contacts["A"].first_position == 1
    assert [p.chunk_id for p in place_evidence(grouping.contacts["A"])] == [
        "a:0:0",
        "a:1:0",
        "a:2:0",
    ]
    assert len(place_evidence(grouping.contacts["A"])) == EVIDENCE_CAP
    assert [c.chunk_id for c in grouping.contacts["B"].chunks] == ["s:1:0"]
    assert [c.chunk_id for c in grouping.contacts["C"].chunks] == ["s:1:0"]
    assert "W" not in grouping.contacts
    assert [c.chunk_id for c in grouping.lead_candidates] == [
        "w:1:0",
        "u:1:0",
        *[f"l:{i}:0" for i in range(5)],
    ]
    leads = place_leads(grouping)
    assert len(leads) == LEAD_CAP
    assert [p.chunk_id for p in leads] == ["w:1:0", "u:1:0", "l:0:0", "l:1:0", "l:2:0"]
    assert all(
        set(type(p).model_fields) == {"chunk_id", "text", "source", "event_date"} for p in leads
    )

    # Ranking: hydrated only, by first qualifying chunk, ties by contact_id.
    assert place_contact_ranking(grouping, ["A", "B", "C"]) == ["B", "C", "A"]
    assert place_contact_ranking(grouping, ["C", "A"]) == ["C", "A"]
    assert place_contact_ranking(grouping, []) == []


def test_s04_ac75_degraded_chunk_fusion_worked_example() -> None:
    fused = fuse_degraded_chunks(["A", "B"], ["C", "B"], k=60)
    assert [e.contact_id for e in fused] == ["B", "A", "C"]
    assert [e.score for e in fused] == [1 / 62 + 1 / 62, 1 / 61, 1 / 61]
    assert [e.lexical_rank for e in fused] == [1, 2, 3]
    assert all(e.semantic_rank is None for e in fused)

    many = fuse_degraded_chunks([], [f"c{i:02d}" for i in range(30)], k=60)
    assert len(many) == RESULT_CAP
    assert [e.contact_id for e in many] == [f"c{i:02d}" for i in range(20)]

    baseline = ["Z", "A", "M"]
    only_base = fuse_degraded_chunks(baseline, [], k=60)
    reference = rrf(baseline, [], k=60)
    assert [(e.contact_id, e.score, e.lexical_rank) for e in only_base] == [
        (e.contact_id, e.score, e.lexical_rank) for e in reference
    ]
