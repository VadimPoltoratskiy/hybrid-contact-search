"""P05-T1: frozen metric definitions and gate rules (S05-AC-12..S05-AC-15)."""

import inspect
import math

import pytest

from contact_search.domain import metrics as m


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-12)


# ---------------------------------------------------------------- S05-AC-13


def test_s05_ac13_hand_computed_vector() -> None:
    relevant, ranked = {"a", "b"}, ["x", "a", "y", "b"]
    assert m.recall_at_k(ranked, relevant) == 1.0
    assert m.reciprocal_rank(ranked, relevant) == 0.5
    expected = (1 / math.log2(3) + 1 / math.log2(5)) / (1 + 1 / math.log2(3))
    assert _close(m.ndcg_at_k(ranked, relevant), expected)
    assert m.first_relevant_rank(ranked, relevant) == 2


def test_s05_ac13_empty_list_scores_zero() -> None:
    assert m.recall_at_k([], {"a"}) == 0.0
    assert m.reciprocal_rank([], {"a"}) == 0.0
    assert m.ndcg_at_k([], {"a"}) == 0.0
    assert m.first_relevant_rank([], {"a"}) is None


def test_s05_ac13_position_eleven_counts_only_for_rr() -> None:
    ranked = [f"x{i}" for i in range(10)] + ["a"]
    assert m.reciprocal_rank(ranked, {"a"}) == 1 / 11
    assert m.recall_at_k(ranked, {"a"}) == 0.0
    assert m.ndcg_at_k(ranked, {"a"}) == 0.0


def test_s05_ac13_idcg_capped_at_ten_terms() -> None:
    relevant = {f"r{i}" for i in range(12)}
    ranked = sorted(relevant)
    assert _close(m.ndcg_at_k(ranked, relevant), 1.0)
    assert _close(m.recall_at_k(ranked, relevant), 10 / 12)
    # Only ten positions are discounted, so twelve relevant ids still reach 1.0.
    idcg10 = sum(1 / math.log2(i + 1) for i in range(1, 11))
    dcg_first_five = sum(1 / math.log2(i + 1) for i in range(1, 6))
    assert _close(m.ndcg_at_k(ranked[:5], relevant), dcg_first_five / idcg10)


def test_s05_ac13_empty_relevant_set_is_rejected() -> None:
    for fn in (m.recall_at_k, m.reciprocal_rank, m.ndcg_at_k):
        with pytest.raises(ValueError, match="non-empty"):
            fn(["a"], set())


# ---------------------------------------------------------------- S05-AC-12


def test_s05_ac12_repeated_id_keeps_position() -> None:
    ranked, relevant = ["a", "a", "b"], {"a", "b"}
    rels, repeats = m.relevance_vector(ranked, relevant)
    assert rels == [1, 0, 1]
    assert repeats == 1
    assert m.first_relevant_rank(["x", "x", "b"], {"b"}) == 3
    expected = (1 / math.log2(2) + 1 / math.log2(4)) / (1 / math.log2(2) + 1 / math.log2(3))
    assert _close(m.ndcg_at_k(ranked, relevant), expected)
    assert m.recall_at_k(ranked, relevant) == 1.0


def test_s05_ac12_repeats_of_non_relevant_ids_are_counted() -> None:
    _, repeats = m.relevance_vector(["x", "x", "x", "a"], {"a"})
    assert repeats == 2


# ---------------------------------------------------------------- S05-AC-14


def test_s05_ac14_mean_is_input_order_sum() -> None:
    values = [0.1, 0.2, 0.3, 1 / 3]
    total = 0.0
    for v in values:
        total += v
    assert m.mean(values) == total / 4
    with pytest.raises(ValueError, match="empty"):
        m.mean([])


def _lookup(cells: dict[tuple[str, str, str], float]) -> m.CellLookup:
    def lookup(cls: str, mode: str, metric: str) -> float:
        assert mode != "semantic"
        return cells.get((cls, mode, metric), 0.5)

    return lookup


def test_s05_ac14_gate_uses_unrounded_values() -> None:
    cells = {("descriptive", "hybrid", metric): 0.50004 for metric in m.GATE_METRICS}
    cells |= {("descriptive", "lexical", metric): 0.50001 for metric in m.GATE_METRICS}
    rules = [r for r in m.evaluate_gate(_lookup(cells)) if r.cls == "descriptive"]
    assert [f"{r.hybrid:.4f}" for r in rules] == ["0.5000"] * 3
    assert [f"{r.lexical:.4f}" for r in rules] == ["0.5000"] * 3
    assert all(r.passed for r in rules)
    equal = {(c, mode, metric): 0.5 for (c, mode, metric) in cells}
    assert not any(r.passed for r in m.evaluate_gate(_lookup(equal)) if r.cls == "descriptive")


# ---------------------------------------------------------------- S05-AC-15


def test_s05_ac15_equal_values_fail_strict_and_pass_weak_rules() -> None:
    rules = m.evaluate_gate(_lookup({}))  # every cell 0.5
    by_class = {(r.cls, r.metric): r.passed for r in rules}
    assert all(by_class[("name", metric)] for metric in m.GATE_METRICS)
    assert all(by_class[("typo", metric)] for metric in m.GATE_METRICS)
    assert not any(by_class[("descriptive", metric)] for metric in m.GATE_METRICS)
    assert not any(by_class[("location_only", metric)] for metric in m.GATE_METRICS)


def test_s05_ac15_one_lower_metric_fails_exactly_one_rule() -> None:
    cells = {(c, "hybrid", metric): 0.9 for c in m.QUALITY_CLASSES for metric in m.GATE_METRICS}
    cells |= {(c, "lexical", metric): 0.4 for c in m.QUALITY_CLASSES for metric in m.GATE_METRICS}
    cells[("typo", "hybrid", "mrr")] = 0.3
    failed = [(r.cls, r.metric) for r in m.evaluate_gate(_lookup(cells)) if not r.passed]
    assert failed == [("typo", "mrr")]


def test_s05_ac15_no_semantic_input_and_fixed_order() -> None:
    assert list(inspect.signature(m.evaluate_gate).parameters) == ["cell_lookup"]
    asked: list[str] = []

    def lookup(cls: str, mode: str, metric: str) -> float:
        asked.append(mode)
        return 1.0

    rules = m.evaluate_gate(lookup)
    assert set(asked) == {"lexical", "hybrid"}
    assert len(rules) == 12
    assert [(r.cls, r.metric) for r in rules] == [
        (c, metric) for c in m.QUALITY_CLASSES for metric in m.GATE_METRICS
    ]
    assert [r.rule for r in rules[:6]] == ["hybrid >= lexical"] * 6
    assert [r.rule for r in rules[6:]] == ["hybrid > lexical"] * 6


def test_s05_ac15_frozen_constants() -> None:
    assert m.METRICS_VERSION == "1"
    assert m.CUTOFF == 10
    assert m.MIN_ROWS_PER_CLASS == 5
    assert m.GATE_METRICS == ("recall_at_10", "mrr", "ndcg_at_10")
    assert m.GATE_RULES == (
        ("name", ">="),
        ("typo", ">="),
        ("location_only", ">"),
        ("descriptive", ">"),
    )
