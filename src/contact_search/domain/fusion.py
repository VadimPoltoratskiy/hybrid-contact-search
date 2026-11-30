"""Chunk grouping, contact-level RRF and evidence (DESIGN B5, B6, D5, ADR-003). Pure.

Chunks are grouped into contacts here, in the application, never with ``$unwind/$group`` in
the store (D5). A link counts only at or above the link-confidence minimum, so a weak link is
never the sole reason a contact appears (S04-AC-25). Chunks with no qualifying link are lead
candidates (S04-AC-26). Every ordering breaks ties by id, never by the salted builtin hash.

A lexical list built from the fine-location ``geoWithin`` clause alone gives every hit the same
constant score, so it is a set, not a ranking (ADR-003 amendment, 2026-11-29). On the hybrid
path ``choose_lexical_fusion`` decides how it is fused from the validated parse and the built
lexical clauses only (S04-AC-49): ignored when the parse carries content beyond the place
(S04-AC-47), every member at rank 1 otherwise (S04-AC-48). Everything else is positional
(S04-AC-24).

Every vector call of the relaxation loop is a tier: tier 0 is the unrelaxed call, tier i the
call after the i-th applied step (S04-Q24, ADR-013). ``tiered_union`` keeps, per chunk, the
strictest tier that returned it with that tier's raw score (S04-AC-50). Chunks, contacts,
evidence and leads are ordered by ``(tier asc, score desc, id asc)`` (S04-AC-51, S04-AC-52).
The tier and the score are never combined into one number, and scores stay raw.

A degraded hybrid search with a gazetteer place (S04-AC-64, ADR-014) fuses the positional
baseline with the place query's list, which is a set (every member at rank 1, as S04-AC-48),
with no semantic list. ``fuse_degraded_place`` reports ``lexical_rank`` as each result's 1-based
position in the fused order (S04-Q28) and never a ``semantic_rank``.

When that degraded query carries rule-derived content, the place chunk lookup replaces the place
query (S04-AC-73..S04-AC-75, ADR-015). Its chunks are ordered by the number of derived content
members they match (desc), then ``event_date`` (desc), then ``chunk_id``, and cut to 50; there
is no tier. They are grouped with the D5 link rule, contacts ranked by their first qualifying
chunk, and ``fuse_degraded_chunks`` fuses the positional baseline with that positional
chunk-contact list (``lexical_rank`` = fused position, no ``semantic_rank``).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from contact_search.domain.models import (
    ChunkView,
    EvidencePassage,
    LexicalHit,
    LexicalQuery,
    ParsedQuery,
    PlaceChunk,
    VectorHit,
)

type LexicalFusion = Literal["positional", "set", "ignored"]

RESULT_CAP: Final = 20
LEAD_CAP: Final = 5
EVIDENCE_CAP: Final = 3


@dataclass(frozen=True)
class TieredHit:
    """A vector hit tagged with the tier of the call that returned it (S04-AC-50).

    ``score`` is the raw vector score of that call; it is never adjusted by the tier.
    """

    tier: int
    hit: VectorHit

    @property
    def chunk_id(self) -> str:
        return self.hit.chunk_id

    @property
    def score(self) -> float:
        return self.hit.score


@dataclass(frozen=True)
class ContactGroup:
    contact_id: str
    best_tier: int
    best_score: float
    chunks: tuple[TieredHit, ...]  # qualifying chunks only, in tier order


@dataclass(frozen=True)
class Grouping:
    contacts: Mapping[str, ContactGroup]
    lead_candidates: tuple[TieredHit, ...]


@dataclass(frozen=True)
class FusedEntry:
    contact_id: str
    score: float
    lexical_rank: int | None
    semantic_rank: int | None


def _tier_order(h: TieredHit) -> tuple[int, float, str]:
    """``(tier asc, score desc, chunk_id asc)``: the one ordering of tiered chunks (S04-Q24)."""
    return (h.tier, -h.score, h.chunk_id)


def tiered_union(tagged: Sequence[TieredHit], *, limit: int) -> tuple[TieredHit, ...]:
    """The union of every relaxation call, capped at ``limit`` (S04-AC-50, ADR-013).

    Each ``chunk_id`` keeps its first element in ``_tier_order``: the lowest tier that returned
    it, with that tier's raw score (a duplicate within one tier keeps the higher score). The kept
    elements are sorted by ``_tier_order`` and cut to ``limit`` after ordering, so stricter tiers
    survive the cap first. The result does not depend on the input order.
    """
    kept: dict[str, TieredHit] = {}
    for h in sorted(tagged, key=_tier_order):
        kept.setdefault(h.chunk_id, h)
    return tuple(sorted(kept.values(), key=_tier_order)[:limit])


def group_chunks(hits: Sequence[TieredHit], *, link_min: float) -> Grouping:
    """Group tiered chunks into contacts (D5, S04-AC-25, S04-AC-26, S04-AC-51).

    The input is sorted by ``_tier_order`` and deduplicated by ``chunk_id`` first, so the
    strictest tier wins even without ``tiered_union``. Only links at or above ``link_min`` count;
    a chunk with none is a lead candidate. A contact's ``(best_tier, best_score)`` is the pair of
    its first qualifying chunk in ``_tier_order``, not its maximum score.
    """
    seen: set[str] = set()
    per_contact: dict[str, list[TieredHit]] = {}
    leads: list[TieredHit] = []
    for hit in sorted(hits, key=_tier_order):
        if hit.chunk_id in seen:
            continue
        seen.add(hit.chunk_id)
        qualifying = sorted(
            {link.contact_id for link in hit.hit.links if link.confidence >= link_min}
        )
        if not qualifying:
            leads.append(hit)
            continue
        for contact_id in qualifying:
            per_contact.setdefault(contact_id, []).append(hit)
    contacts = {
        cid: ContactGroup(
            contact_id=cid,
            best_tier=chunks[0].tier,
            best_score=chunks[0].score,
            chunks=tuple(chunks),
        )
        for cid, chunks in sorted(per_contact.items())
    }
    return Grouping(contacts=contacts, lead_candidates=tuple(leads))


def semantic_ranking(grouping: Grouping, hydrated_ids: Iterable[str]) -> list[str]:
    """Hydrated contacts only (S04-AC-6), by best ``(tier, score)`` pair (S04-AC-51, ADR-013).

    The key is ``(best_tier asc, best_score desc, contact_id asc)``.
    """
    hydrated = set(hydrated_ids)
    groups = [g for cid, g in grouping.contacts.items() if cid in hydrated]
    ordered = sorted(groups, key=lambda g: (g.best_tier, -g.best_score, g.contact_id))
    return [g.contact_id for g in ordered]


def lexical_ranking(hits: Sequence[LexicalHit]) -> list[str]:
    """By score desc, then ``contact_id`` asc. A repeated contact keeps its best score."""
    best: dict[str, float] = {}
    for hit in hits:
        if hit.contact_id not in best or hit.score > best[hit.contact_id]:
            best[hit.contact_id] = hit.score
    return [cid for cid, _ in sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))]


def has_content_beyond_place(parsed: ParsedQuery) -> bool:
    """Type, non-null beds (0 counts), features, intent or timeframe (S04-AC-47).

    ``name_fragment``, ``location_text`` and ``semantic_text`` never count.
    """
    prop = parsed.property
    return (
        prop.type is not None
        or prop.beds is not None
        or bool(prop.features)
        or parsed.intent is not None
        or parsed.timeframe is not None
    )


def is_place_only_lexical(lexical: LexicalQuery | None) -> bool:
    """The fine-location circle is the only ``should`` clause (S04-AC-47, S04-AC-48).

    ``coarse`` is a ``compound.filter``, not a ``should`` clause, so it does not change the
    constant score and is ignored here.
    """
    return (
        lexical is not None
        and lexical.near is not None
        and lexical.name_text is None
        and lexical.email is None
        and lexical.phone is None
    )


def choose_lexical_fusion(parsed: ParsedQuery, lexical: LexicalQuery | None) -> LexicalFusion:
    """How the hybrid lexical list is fused (S04-AC-49, ADR-003 amendment).

    Reads the validated parse and the built lexical clauses only: never a query class, a
    golden row or hit scores (the constant score is a property of the clause shape).
    """
    if not is_place_only_lexical(lexical):
        return "positional"
    return "ignored" if has_content_beyond_place(parsed) else "set"


def rrf(
    lexical: Sequence[str],
    semantic: Sequence[str],
    *,
    k: int,
    limit: int = RESULT_CAP,
    lexical_fusion: LexicalFusion = "positional",
) -> list[FusedEntry]:
    """Reciprocal Rank Fusion with 1-based ranks. Raw floats, never rounded.

    - ``"positional"``: lexical term ``1 / (k + lexical rank)`` (S04-AC-24).
    - ``"set"``: lexical term ``1 / (k + 1)`` for every lexical member (S04-AC-48).
    - ``"ignored"``: only semantic contacts are candidates, scored ``1 / (k + semantic rank)``
      (S04-AC-47).

    In every mode the reported ``lexical_rank`` is the positional rank in ``lexical`` (S04-AC-49).
    Sorting by ``(-score, contact_id)`` and the ``limit`` cut come after the mode is applied.
    """
    lex_rank = {cid: i for i, cid in enumerate(lexical, start=1)}
    sem_rank = {cid: i for i, cid in enumerate(semantic, start=1)}
    candidates = set(sem_rank) if lexical_fusion == "ignored" else set(lex_rank) | set(sem_rank)
    entries: list[FusedEntry] = []
    for cid in sorted(candidates):
        score = 0.0
        lr = lex_rank.get(cid)
        sr = sem_rank.get(cid)
        if lr is not None and lexical_fusion != "ignored":
            score += 1 / (k + (1 if lexical_fusion == "set" else lr))
        if sr is not None:
            score += 1 / (k + sr)
        entries.append(FusedEntry(contact_id=cid, score=score, lexical_rank=lr, semantic_rank=sr))
    entries.sort(key=lambda e: (-e.score, e.contact_id))
    return entries[:limit]


def fuse_degraded_place(
    baseline: Sequence[str],
    place: Iterable[str],
    *,
    k: int,
    limit: int = RESULT_CAP,
) -> list[FusedEntry]:
    """The degraded response with a place list (S04-AC-64, S04-Q28, ADR-014). Raw floats.

    Score: ``1 / (k + baseline rank)`` for a baseline member plus ``1 / (k + 1)`` for a member
    of the place set (input order and duplicates are irrelevant). Candidates are the union,
    sorted by ``(-score, contact_id)`` and cut to ``limit``; ``lexical_rank`` is the 1-based
    position in that cut order and ``semantic_rank`` is always ``None``.
    """
    base_rank = {cid: i for i, cid in enumerate(baseline, start=1)}
    place_set = set(place)
    scored: list[tuple[float, str]] = []
    for cid in sorted(set(base_rank) | place_set):
        score = 0.0
        br = base_rank.get(cid)
        if br is not None:
            score += 1 / (k + br)
        if cid in place_set:
            score += 1 / (k + 1)
        scored.append((score, cid))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [
        FusedEntry(contact_id=cid, score=score, lexical_rank=pos, semantic_rank=None)
        for pos, (score, cid) in enumerate(scored[:limit], start=1)
    ]


def _passage_of(chunk: ChunkView) -> EvidencePassage:
    return EvidencePassage(
        chunk_id=chunk.chunk_id, text=chunk.text, source=chunk.source, event_date=chunk.event_date
    )


def _passage(tiered: TieredHit) -> EvidencePassage:
    return _passage_of(tiered.hit)


def top_evidence(chunks: Sequence[TieredHit]) -> tuple[EvidencePassage, ...]:
    """At most 3, in ``_tier_order`` (S04-AC-27, S04-AC-52, ADR-013)."""
    return tuple(_passage(h) for h in sorted(chunks, key=_tier_order)[:EVIDENCE_CAP])


def possible_new_leads(grouping: Grouping) -> tuple[EvidencePassage, ...]:
    """Chunks with no qualifying link, in ``_tier_order``, at most 5 (S04-AC-26, S04-AC-52).

    The chunks of a contact that did not hydrate had a qualifying link, so they are never here
    (S04-AC-6), and a lead names no contact (S04-Q8).
    """
    ordered = sorted(grouping.lead_candidates, key=_tier_order)
    return tuple(_passage(h) for h in ordered[:LEAD_CAP])


# ---------------------------------------------------------------- degraded place chunks (ADR-015)


@dataclass(frozen=True)
class PlaceContactGroup:
    contact_id: str
    first_position: int  # index of the contact's first qualifying chunk in the ordered input
    chunks: tuple[PlaceChunk, ...]  # qualifying chunks, in input order


@dataclass(frozen=True)
class PlaceGrouping:
    contacts: Mapping[str, PlaceContactGroup]
    lead_candidates: tuple[PlaceChunk, ...]


def content_match_count(chunk: PlaceChunk, content: ParsedQuery) -> int:
    """How many derived content members the chunk matches (S04-AC-73).

    One per derived feature in ``chunk.features`` (each derived feature counted once), one for
    an equal non-null type, one for an equal non-null intent, and one when the timeframe is set
    and ``start <= event_date <= end``.
    """
    stored = set(chunk.features)
    count = sum(1 for feature in dict.fromkeys(content.property.features) if feature in stored)
    if content.property.type is not None and chunk.property_type == content.property.type:
        count += 1
    if content.intent is not None and chunk.intent == content.intent:
        count += 1
    window = content.timeframe
    if window is not None and window.start <= chunk.event_date <= window.end:
        count += 1
    return count


def order_place_chunks(
    chunks: Sequence[PlaceChunk], content: ParsedQuery, *, limit: int
) -> tuple[PlaceChunk, ...]:
    """De-duplicate by ``chunk_id`` (first wins), order by ``(match count desc, event_date desc,
    chunk_id asc)`` and cut to ``limit`` after ordering (S04-AC-73). No tier (ADR-015)."""
    unique: dict[str, PlaceChunk] = {}
    for chunk in chunks:
        unique.setdefault(chunk.chunk_id, chunk)
    ordered = sorted(
        unique.values(),
        key=lambda c: (-content_match_count(c, content), -c.event_date.toordinal(), c.chunk_id),
    )
    return tuple(ordered[:limit])


def group_place_chunks(ordered: Sequence[PlaceChunk], *, link_min: float) -> PlaceGrouping:
    """Group ordered place chunks into contacts with the D5 link rule (S04-AC-74).

    Walks ``ordered`` in input order. A chunk's qualifying contacts are its links at or above
    ``link_min``; a chunk with none is a lead candidate. A contact's ``first_position`` is the
    index of its first qualifying chunk, and its chunks keep input order.
    """
    first: dict[str, int] = {}
    per_contact: dict[str, list[PlaceChunk]] = {}
    leads: list[PlaceChunk] = []
    for position, chunk in enumerate(ordered):
        qualifying = sorted(
            {link.contact_id for link in chunk.links if link.confidence >= link_min}
        )
        if not qualifying:
            leads.append(chunk)
            continue
        for contact_id in qualifying:
            first.setdefault(contact_id, position)
            per_contact.setdefault(contact_id, []).append(chunk)
    contacts = {
        cid: PlaceContactGroup(contact_id=cid, first_position=first[cid], chunks=tuple(chunks))
        for cid, chunks in sorted(per_contact.items())
    }
    return PlaceGrouping(contacts=contacts, lead_candidates=tuple(leads))


def place_contact_ranking(grouping: PlaceGrouping, hydrated_ids: Iterable[str]) -> list[str]:
    """Hydrated contacts only (S04-AC-6), by ``(first_position, contact_id)`` (S04-AC-74)."""
    hydrated = set(hydrated_ids)
    groups = [g for cid, g in grouping.contacts.items() if cid in hydrated]
    return [g.contact_id for g in sorted(groups, key=lambda g: (g.first_position, g.contact_id))]


def place_evidence(group: PlaceContactGroup) -> tuple[EvidencePassage, ...]:
    """The contact's first 3 qualifying chunks in S04-AC-73 order (S04-AC-74)."""
    return tuple(_passage_of(c) for c in group.chunks[:EVIDENCE_CAP])


def place_leads(grouping: PlaceGrouping) -> tuple[EvidencePassage, ...]:
    """The first 5 lead candidates in S04-AC-73 order; a lead names no contact (S04-AC-74)."""
    return tuple(_passage_of(c) for c in grouping.lead_candidates[:LEAD_CAP])


def fuse_degraded_chunks(
    baseline: Sequence[str],
    chunk_contacts: Sequence[str],
    *,
    k: int,
    limit: int = RESULT_CAP,
) -> list[FusedEntry]:
    """The degraded response with a chunk-contact list (S04-AC-75, ADR-015). Raw floats.

    Score: ``1 / (k + baseline rank)`` plus ``1 / (k + chunk rank)`` for the lists a contact is
    in (both positional, 1-based). Candidates are the union, sorted by ``(-score, contact_id)``
    and cut to ``limit``; ``lexical_rank`` is the 1-based fused position and ``semantic_rank``
    is always ``None``.
    """
    base_rank = {cid: i for i, cid in enumerate(baseline, start=1)}
    chunk_rank: dict[str, int] = {}
    for i, cid in enumerate(chunk_contacts, start=1):
        chunk_rank.setdefault(cid, i)
    scored: list[tuple[float, str]] = []
    for cid in sorted(set(base_rank) | set(chunk_rank)):
        score = 0.0
        br = base_rank.get(cid)
        if br is not None:
            score += 1 / (k + br)
        cr = chunk_rank.get(cid)
        if cr is not None:
            score += 1 / (k + cr)
        scored.append((score, cid))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [
        FusedEntry(contact_id=cid, score=score, lexical_rank=pos, semantic_rank=None)
        for pos, (score, cid) in enumerate(scored[:limit], start=1)
    ]
