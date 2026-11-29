"""Query router (DESIGN B1, ADR-011, S04-AC-8). Pure: no models, no I/O (P1-LEX, ARCH-01).

The router decides from the normalised text alone, in this order: ``email``, ``phone``,
``name``, otherwise ``descriptive``. A name-like query is excluded from ``name`` when any token,
or any contiguous run of 2-3 tokens, is in the exclusion vocabulary: the controlled feature,
property-type, intent and relative-date words plus the gazetteer place names (S04-Q10, OQ-1).
"""

from collections.abc import Iterable
from typing import Final

from contact_search.domain.contracts import QueryClass
from contact_search.domain.normalize import normalize_email, normalize_phone, normalize_query
from contact_search.domain.vocab import ALL_TERMS

__all__ = ["build_exclusion_terms", "classify", "normalize_query"]

_NAME_MAX_TOKENS: Final = 3
_NAME_PUNCT: Final = frozenset("'-")


def _term_key(term: str) -> str:
    return " ".join(term.lower().split())


def build_exclusion_terms(place_names: Iterable[str]) -> frozenset[str]:
    """``vocab.ALL_TERMS`` plus the gazetteer names and aliases, lower-cased, single-spaced."""
    terms = {_term_key(t) for t in ALL_TERMS}
    terms.update(_term_key(name) for name in place_names)
    terms.discard("")
    return frozenset(terms)


def _is_name_token(token: str) -> bool:
    return any(ch.isalpha() for ch in token) and all(
        ch.isalpha() or ch in _NAME_PUNCT for ch in token
    )


def _hits_exclusion(tokens: list[str], exclusion_terms: frozenset[str]) -> bool:
    lowered = [t.lower() for t in tokens]
    for size in range(1, min(_NAME_MAX_TOKENS, len(lowered)) + 1):
        for start in range(len(lowered) - size + 1):
            if " ".join(lowered[start : start + size]) in exclusion_terms:
                return True
    return False


def classify(normalized: str, exclusion_terms: frozenset[str]) -> QueryClass:
    """The single ``query_class`` of an already normalised query (S04-AC-8)."""
    tokens = normalized.split()
    if len(tokens) == 1 and normalize_email(tokens[0]) is not None:
        return "email"
    if normalize_phone(normalized) is not None:
        return "phone"
    if (
        1 <= len(tokens) <= _NAME_MAX_TOKENS
        and all(_is_name_token(t) for t in tokens)
        and not _hits_exclusion(tokens, exclusion_terms)
    ):
        return "name"
    return "descriptive"
