"""P04a-T3, P04c-T1: grouping, RRF, evidence, leads and lexical fusion modes.

D5, ADR-003 (and its 2026-11-29 amendment), AC-6, S04-AC-24..S04-AC-28, S04-AC-47..S04-AC-49.
"""

import inspect
import typing
from datetime import date

import pytest

from contact_search.domain.fusion import (
    EVIDENCE_CAP,
    LEAD_CAP,
    RESULT_CAP,
    LexicalFusion,
    choose_lexical_fusion,
    group_chunks,
    has_content_beyond_place,
    is_place_only_lexical,
    lexical_ranking,
    possible_new_leads,
    rrf,
    semantic_ranking,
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
    VectorHit,
)

LINK_MIN = 0.9


def _hit(chunk_id: str, score: float, *links: tuple[str, float]) -> VectorHit:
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
