"""P05-T7: exit codes, report shape and stdout rendering (S05-AC-14, S05-AC-17, S05-AC-18).

P05b-T3: the informational ``slices`` member and the stdout slice table (S05-AC-29).
"""

import itertools
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from contact_search.domain.metrics import GateRuleResult
from contact_search.eval.report import (
    EXIT,
    FAKE_NOTICE,
    Cell,
    GateOutcome,
    Problem,
    ReportHeader,
    SliceCell,
    build_report,
    exit_line,
    render_json,
    render_stdout,
    resolve_exit,
)
from contact_search.eval.safety import SafetySummary, Violation

TOP_KEYS = [
    "report_version",
    "provider",
    "chat_model",
    "embedding_model",
    "embed_dims",
    "db",
    "dataset_seed",
    "evaluation_date",
    "golden",
    "modes",
    "cells",
    "slices",
    "rows",
    "new_lead_cases",
    "gate",
    "safety",
    "notice",
    "exit_code",
    "problems",
]


def _header(provider: str = "fake") -> ReportHeader:
    return ReportHeader(
        provider=provider,
        chat_model="heuristic-v1",
        embedding_model="hashing-v1@512",
        embed_dims=512,
        db="hcs_fake",
        dataset_seed=42,
        evaluation_date="2026-06-01",
        hand_sha256="a" * 64,
        planted_sha256="b" * 64,
        metrics_version="1",
        row_counts={"name": 6, "typo": 5},
    )


def _cell(cls: str, mode: str, value: float | None) -> Cell:
    return Cell(
        cls=cls,
        mode=mode,
        n=0 if value is None else 5,
        recall_at_10=value,
        mrr=value,
        ndcg_at_10=value,
        degraded=0,
        errors=0,
        repeated_ids=0,
        measured=value is not None,
    )


def _slice(label: str, mode: str, value: float | None) -> SliceCell:
    return SliceCell(
        slice=label,
        cls="descriptive",
        mode=mode,
        n=0 if value is None else 2,
        recall_at_10=value,
        mrr=value,
        ndcg_at_10=value,
        degraded=1,
        errors=0,
        measured=value is not None,
    )


def _report(
    gate: GateOutcome,
    provider: str = "fake",
    code: int = 0,
    slices: Sequence[SliceCell] = (),
) -> dict[str, Any]:
    cells = [_cell("descriptive", "hybrid", 0.123456789), _cell("descriptive", "semantic", None)]
    safety = SafetySummary()
    safety.checks["access_control"] = 7
    safety.violations.append(Violation("access_control", "H-001", "hybrid", "u1", "c_9"))
    return build_report(
        header=_header(provider),
        modes=["lexical", "hybrid"],
        cells=cells,
        slices=slices,
        rows=[],
        new_lead_cases=[],
        gate=gate,
        safety=safety,
        exit_code=code,
        problems=[Problem("precondition", None, None, "unreachable: x; fix: y")],
    )


# ---------------------------------------------------------------- S05-AC-17


@pytest.mark.parametrize(
    ("safety", "invalid", "gate_fail", "gate_given"),
    list(itertools.product([False, True], repeat=4)),
)
def test_s05_ac17_precedence(
    safety: bool, invalid: bool, gate_fail: bool, gate_given: bool
) -> None:
    code = resolve_exit(
        usage=False, safety=safety, invalid=invalid, gate_failed=gate_fail and gate_given
    )
    expected = 4 if safety else 3 if invalid else 1 if gate_fail and gate_given else 0
    assert code == expected
    assert resolve_exit(usage=True, safety=safety, invalid=invalid, gate_failed=gate_fail) == 2


def test_s05_ac17_exit_lines() -> None:
    assert EXIT == {
        0: "success",
        1: "gate failed",
        2: "usage error",
        3: "invalid run",
        4: "safety violation",
    }
    assert exit_line(2) == "exit 2 (usage error)"
    lines = render_stdout(_report(GateOutcome(False, None, reason="--gate not given")), None)
    assert lines[-1] == "exit 0 (success)"


# ---------------------------------------------------------------- S05-AC-18 / S05-AC-14


def test_s05_ac18_report_keys_in_contract_order() -> None:
    report = _report(GateOutcome(False, None, reason="--gate not given"))
    assert list(report) == TOP_KEYS
    assert list(report["golden"]) == ["hand_sha256", "planted_sha256", "metrics_version", "rows"]
    assert list(report["golden"]["rows"]) == [
        "name",
        "typo",
        "location_only",
        "descriptive",
        "adversarial",
    ]
    cell = report["cells"][0]
    assert list(cell) == [
        "class",
        "mode",
        "n",
        "recall_at_10",
        "mrr",
        "ndcg_at_10",
        "degraded",
        "errors",
        "repeated_ids",
        "measured",
    ]
    assert list(report["safety"]) == ["access_control", "explain", "adversarial", "violations"]
    assert report["notice"] == FAKE_NOTICE
    assert _report(GateOutcome(False, None, reason="r"), provider="openai")["notice"] is None


def test_s05_ac14_json_unrounded_stdout_four_decimals(tmp_path: Path) -> None:
    rule = GateRuleResult("descriptive", "mrr", "hybrid > lexical", 0.50004, 0.50001, True)
    report = _report(GateOutcome(True, True, rules=(rule,)))
    text = render_json(report)
    assert text.endswith("}\n")
    assert json.loads(text)["cells"][0]["mrr"] == 0.123456789
    lines = render_stdout(report, tmp_path / "r.json")
    table = [line for line in lines if line.startswith("| descriptive")]
    assert table == [
        "| descriptive   | hybrid   | 5   | 0.1235    | 0.1235 | 0.1235  | 0        | 0      |"
    ]  # semantic not requested, so not shown
    assert "gate    PASS  (1 rules)" in lines
    assert lines[-2] == f"report  {tmp_path / 'r.json'}"


def test_s05_ac18_stdout_order_and_header() -> None:
    rule = GateRuleResult("descriptive", "mrr", "hybrid > lexical", 0.5, 0.5, False)
    lines = render_stdout(_report(GateOutcome(True, False, rules=(rule,)), code=4), Path("o.json"))
    assert lines[0] == (
        "hcs eval  provider=fake  chat=heuristic-v1  embed=hashing-v1@512  db=hcs_fake  "
        "seed=42  date=2026-06-01"
    )
    assert lines[1].startswith(f"golden  hand={'a' * 64}  planted={'b' * 64}  metrics=v1  rows ")
    assert lines[2] == f"NOTICE  {FAKE_NOTICE}"
    assert lines[3] == "invalid  precondition  unreachable: x; fix: y"
    assert lines[4] == ""
    assert "gate    FAIL  descriptive mrr: hybrid 0.5000 > lexical 0.5000 is false" in lines
    safety = [line for line in lines if line.startswith("safety  ")]
    assert safety == ["safety  access_control 1/7  explain 0/0  adversarial 0/0"]
    assert "violation  access_control  H-001  hybrid  u1  c_9" in lines
    assert lines[-1] == "exit 4 (safety violation)"
    not_measured = render_stdout(_report(GateOutcome(False, None, reason="invalid run")), None)
    assert "gate    NOT MEASURED  invalid run" in not_measured


# ---------------------------------------------------------------- S05-AC-29


_SLICES = [
    _slice(label, mode, value)
    for label, value in (("descriptive/shared_place", 0.25), ("descriptive/other", None))
    for mode in ("lexical", "semantic", "hybrid")
]
_SLICE_HEADER = [
    "| slice                    | mode     | n   | recall@10 | MRR    "
    "| nDCG@10 | degraded | errors |",
    "|--------------------------|----------|-----|-----------|--------"
    "|---------|----------|--------|",
]
_NM = "not measured"


def test_s05_ac29_slice_keys_and_order() -> None:
    report = _report(GateOutcome(False, None, reason="r"), slices=_SLICES)
    assert list(report).index("slices") == list(report).index("cells") + 1
    assert [(s["slice"], s["mode"]) for s in report["slices"]] == [
        (label, mode)
        for label in ("descriptive/shared_place", "descriptive/other")
        for mode in ("lexical", "semantic", "hybrid")
    ]
    for entry in report["slices"]:
        assert list(entry) == [
            "slice",
            "class",
            "mode",
            "n",
            "recall_at_10",
            "mrr",
            "ndcg_at_10",
            "degraded",
            "errors",
            "measured",
        ]
        assert entry["class"] == "descriptive"
    other = report["slices"][3]
    assert other["measured"] is False
    assert other["n"] == 0
    assert other["mrr"] is None
    assert report["report_version"] == "1"  # additive member (S05-Q16)
    assert json.loads(render_json(report))["slices"] == report["slices"]


def test_s05_ac29_stdout_slice_table_after_class_table() -> None:
    rule = GateRuleResult("descriptive", "mrr", "hybrid > lexical", 0.5, 0.25, True)
    lines = render_stdout(
        _report(GateOutcome(True, True, rules=(rule,)), slices=_SLICES), Path("o.json")
    )
    class_header = lines.index(
        "| class         | mode     | n   | recall@10 | MRR    | nDCG@10 | degraded | errors |"
    )
    start = lines.index(_SLICE_HEADER[0])
    gate = next(i for i, line in enumerate(lines) if line.startswith("gate    "))
    assert class_header < start < gate
    assert lines[start - 1] == ""
    assert lines[start + 1] == _SLICE_HEADER[1]
    # requested modes only (lexical, hybrid), then a blank line, then the gate line
    assert lines[start + 2 : gate] == [
        "| descriptive/shared_place | lexical  | 2   | 0.2500    | 0.2500 | 0.2500  "
        "| 1        | 0      |",
        "| descriptive/shared_place | hybrid   | 2   | 0.2500    | 0.2500 | 0.2500  "
        "| 1        | 0      |",
        f"| descriptive/other        | lexical  | 0   | {_NM} | {_NM} | {_NM} "
        "| 1        | 0      |",
        f"| descriptive/other        | hybrid   | 0   | {_NM} | {_NM} | {_NM} "
        "| 1        | 0      |",
        "",
    ]
    assert lines[gate] == "gate    PASS  (1 rules)"
    assert all(len(line) == len(_SLICE_HEADER[0]) for line in lines[start : start + 4])
