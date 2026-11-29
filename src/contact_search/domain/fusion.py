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
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from contact_search.domain.models import (
    EvidencePassage,
    LexicalHit,
    LexicalQuery,
    ParsedQuery,
    VectorHit,
)

type LexicalFusion = Literal["positional", "set", "ignored"]

RESULT_CAP: Final = 20
LEAD_CAP: Final = 5
EVIDENCE_CAP: Final = 3


@dataclass(frozen=True)
class ContactGroup:
    contact_id: str
    best_score: float
    chunks: tuple[VectorHit, ...]  # qualifying chunks only


@dataclass(frozen=True)
class Grouping:
    contacts: Mapping[str, ContactGroup]
    lead_candidates: tuple[VectorHit, ...]


@dataclass(frozen=True)
class FusedEntry:
    contact_id: str
    score: float
    lexical_rank: int | None
    semantic_rank: int | None


def _by_score_then_chunk(hit: VectorHit) -> tuple[float, str]:
    return (-hit.score, hit.chunk_id)


def group_chunks(hits: Sequence[VectorHit], *, link_min: float) -> Grouping:
    seen: set[str] = set()
    per_contact: dict[str, list[VectorHit]] = {}
    leads: list[VectorHit] = []
    for hit in hits:
        if hit.chunk_id in seen:
            continue
        seen.add(hit.chunk_id)
        qualifying = sorted({link.contact_id for link in hit.links if link.confidence >= link_min})
        if not qualifying:
            leads.append(hit)
            continue
        for contact_id in qualifying:
            per_contact.setdefault(contact_id, []).append(hit)
    contacts = {
        cid: ContactGroup(
            contact_id=cid,
            best_score=max(h.score for h in chunks),
            chunks=tuple(sorted(chunks, key=_by_score_then_chunk)),
        )
        for cid, chunks in sorted(per_contact.items())
    }
    return Grouping(
        contacts=contacts, lead_candidates=tuple(sorted(leads, key=_by_score_then_chunk))
    )


def semantic_ranking(grouping: Grouping, hydrated_ids: Iterable[str]) -> list[str]:
    """Hydrated contacts only (S04-AC-6), by best score desc, then ``contact_id`` asc."""
    hydrated = set(hydrated_ids)
    groups = [g for cid, g in grouping.contacts.items() if cid in hydrated]
    return [g.contact_id for g in sorted(groups, key=lambda g: (-g.best_score, g.contact_id))]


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


def _passage(hit: VectorHit) -> EvidencePassage:
    return EvidencePassage(
        chunk_id=hit.chunk_id, text=hit.text, source=hit.source, event_date=hit.event_date
    )


def top_evidence(chunks: Sequence[VectorHit]) -> tuple[EvidencePassage, ...]:
    """At most 3, by score desc, then ``chunk_id`` asc (S04-AC-27)."""
    return tuple(_passage(h) for h in sorted(chunks, key=_by_score_then_chunk)[:EVIDENCE_CAP])


def possible_new_leads(grouping: Grouping) -> tuple[EvidencePassage, ...]:
    """Chunks with no qualifying link, by score desc, then ``chunk_id`` asc, at most 5.

    The chunks of a contact that did not hydrate had a qualifying link, so they are never here
    (S04-AC-6), and a lead names no contact (S04-Q8).
    """
    ordered = sorted(grouping.lead_candidates, key=_by_score_then_chunk)
    return tuple(_passage(h) for h in ordered[:LEAD_CAP])
