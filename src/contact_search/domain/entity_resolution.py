"""Entity resolution decisions (DESIGN A8, D10, SPEC-02 Contracts 6). Pure, no lookups.

The pipeline fetches candidates through the tenant-scoped ``ContactDirectory``; this module only
decides which candidates link and how. Deterministic keys give confidence 1.0. The fuzzy step
compares document person names of two or more tokens with the contact's full name
("first last") by Jaro-Winkler similarity, and links at 0.9 or above (decisions S02-Q4, S02-Q5).
"""

from collections.abc import Sequence
from typing import Final

from rapidfuzz.distance import JaroWinkler

from contact_search.domain.contracts import LinkMethod
from contact_search.domain.models import ContactLink, ContactRef
from contact_search.domain.normalize import normalize_name

FUZZY_THRESHOLD: Final = 0.9
CONFIDENCE_DECIMALS: Final = 4


def normalise_name(text: str) -> str:
    """NFKD with combining marks stripped, casefolded, whitespace collapsed."""
    return normalize_name(text)


def deterministic_links(
    by_contact_id: Sequence[ContactRef],
    by_email: Sequence[ContactRef],
    by_phone: Sequence[ContactRef],
) -> list[ContactLink]:
    """Confidence-1.0 links; the strongest method wins when several keys hit one contact."""
    methods: dict[str, LinkMethod] = {}
    groups: tuple[tuple[LinkMethod, Sequence[ContactRef]], ...] = (
        ("contact_id", by_contact_id),
        ("email", by_email),
        ("phone", by_phone),
    )
    for method, refs in groups:
        for ref in refs:
            methods.setdefault(ref.contact_id, method)
    return [
        ContactLink(contact_id=cid, confidence=1.0, method=methods[cid]) for cid in sorted(methods)
    ]


def fuzzy_links(person_names: Sequence[str], candidates: Sequence[ContactRef]) -> list[ContactLink]:
    """``name_geohash6`` links for candidates scoring at least 0.9 on some multi-token name.

    The raw score is compared with the threshold before rounding, so 0.89996 never links.
    """
    names = [n for n in (normalise_name(p) for p in person_names) if len(n.split()) >= 2]
    if not names:
        return []
    best: dict[str, float] = {}
    for ref in candidates:
        full = normalise_name(f"{ref.first_name} {ref.last_name}")
        score = max(JaroWinkler.similarity(name, full) for name in names)
        if score >= FUZZY_THRESHOLD and score > best.get(ref.contact_id, -1.0):
            best[ref.contact_id] = score
    return [
        ContactLink(
            contact_id=cid,
            confidence=round(best[cid], CONFIDENCE_DECIMALS),
            method="name_geohash6",
        )
        for cid in sorted(best)
    ]


def finalise(links: Sequence[ContactLink]) -> tuple[tuple[ContactLink, ...], tuple[str, ...]]:
    """Links sorted by ``contact_id`` (first per contact kept) and the sorted distinct ids."""
    by_id: dict[str, ContactLink] = {}
    for link in links:
        by_id.setdefault(link.contact_id, link)
    ordered = tuple(by_id[cid] for cid in sorted(by_id))
    return ordered, tuple(sorted(by_id))
