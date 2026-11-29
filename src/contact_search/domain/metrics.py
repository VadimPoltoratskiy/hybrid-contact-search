"""Frozen metric definitions and gate rules for the offline evaluation (SPEC-05, P7).

Pure stdlib (ARCH-01): no I/O and no clock. The golden meta row names ``METRICS_VERSION``;
changing a formula, the cutoff, the aggregation, the list rules or a gate rule requires a
version bump, which makes every evaluation an invalid run until the user approves a matching
golden-file change (S05-AC-3).

List rules (S05-AC-12): a position counts as relevant only for the first occurrence of a
relevant id. Repeated ids keep their position, get relevance 0, and are counted. The list is
never compacted.
"""

import math
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Final, Literal

METRICS_VERSION: Final = "1"
CUTOFF: Final = 10
QUALITY_CLASSES: Final[tuple[str, ...]] = ("name", "typo", "location_only", "descriptive")
MIN_ROWS_PER_CLASS: Final = 5
GATE_METRICS: Final[tuple[str, ...]] = ("recall_at_10", "mrr", "ndcg_at_10")

type GateOp = Literal[">=", ">"]

# One rule per quality class (S05-AC-15): ">=" on name and typo, ">" on location_only and
# descriptive, applied to each of the three metrics (S05-Q3).
GATE_RULES: Final[tuple[tuple[str, GateOp], ...]] = (
    ("name", ">="),
    ("typo", ">="),
    ("location_only", ">"),
    ("descriptive", ">"),
)


def relevance_vector(ranked_ids: Sequence[str], relevant: Collection[str]) -> tuple[list[int], int]:
    """Binary relevance per position, and the number of repeated positions.

    Position i has rel 1 when its id is relevant and appears for the first time; every
    repeated position (of any id) has rel 0 and keeps its place in the list.
    """
    seen: set[str] = set()
    rels: list[int] = []
    repeats = 0
    for contact_id in ranked_ids:
        if contact_id in seen:
            repeats += 1
            rels.append(0)
            continue
        seen.add(contact_id)
        rels.append(1 if contact_id in relevant else 0)
    return rels, repeats


def _require_relevant(relevant: Collection[str]) -> None:
    if not relevant:
        raise ValueError("metrics are defined only for a non-empty relevant set")


def recall_at_k(ranked_ids: Sequence[str], relevant: Collection[str], k: int = CUTOFF) -> float:
    """|R ∩ L[1..k]| / |R| (S05-AC-13)."""
    _require_relevant(relevant)
    rels, _ = relevance_vector(ranked_ids, relevant)
    return sum(rels[:k]) / len(set(relevant))


def first_relevant_rank(ranked_ids: Sequence[str], relevant: Collection[str]) -> int | None:
    """The 1-based rank of the first relevant id over the full list, or ``None``."""
    rels, _ = relevance_vector(ranked_ids, relevant)
    for position, rel in enumerate(rels, start=1):
        if rel:
            return position
    return None


def reciprocal_rank(ranked_ids: Sequence[str], relevant: Collection[str]) -> float:
    """1 / rank of the first relevant id over the full list, else 0 (S05-Q4)."""
    _require_relevant(relevant)
    rank = first_relevant_rank(ranked_ids, relevant)
    return 0.0 if rank is None else 1.0 / rank


def ndcg_at_k(ranked_ids: Sequence[str], relevant: Collection[str], k: int = CUTOFF) -> float:
    """DCG@k / IDCG@k with binary relevance and ``log2(i + 1)`` discounts (S05-AC-13)."""
    _require_relevant(relevant)
    rels, _ = relevance_vector(ranked_ids, relevant)
    dcg = 0.0
    for i, rel in enumerate(rels[:k], start=1):
        dcg += rel / math.log2(i + 1)
    idcg = 0.0
    for i in range(1, min(k, len(set(relevant))) + 1):
        idcg += 1.0 / math.log2(i + 1)
    return dcg / idcg


def mean(values: Sequence[float]) -> float:
    """Arithmetic mean, summed in input order so the result is reproducible (S05-AC-14)."""
    if not values:
        raise ValueError("mean of an empty sequence")
    total = 0.0
    for value in values:
        total += value
    return total / len(values)


@dataclass(frozen=True)
class GateRuleResult:
    cls: str
    metric: str
    rule: str
    hybrid: float
    lexical: float
    passed: bool


type CellLookup = Callable[[str, str, str], float]
"""``(class, mode, metric) -> unrounded cell value``; only lexical and hybrid are asked."""


def evaluate_gate(cell_lookup: CellLookup) -> list[GateRuleResult]:
    """The 12 gate rules in fixed order (class, then metric), on unrounded values (S05-AC-15).

    No tolerance is applied and semantic mode is never consulted.
    """
    results: list[GateRuleResult] = []
    for cls, op in GATE_RULES:
        for metric in GATE_METRICS:
            hybrid = cell_lookup(cls, "hybrid", metric)
            lexical = cell_lookup(cls, "lexical", metric)
            passed = hybrid >= lexical if op == ">=" else hybrid > lexical
            results.append(
                GateRuleResult(
                    cls=cls,
                    metric=metric,
                    rule=f"hybrid {op} lexical",
                    hybrid=hybrid,
                    lexical=lexical,
                    passed=passed,
                )
            )
    return results
