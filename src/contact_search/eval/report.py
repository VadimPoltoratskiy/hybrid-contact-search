"""The JSON report, the standard-output lines and the exit code (S05-AC-14, S05-AC-17..S05-AC-21).

Deterministic: no wall clock, no elapsed time, no search ids, keys in the Contracts insertion
order (never sorted), floats unrounded in JSON and rounded to 4 decimals only on stdout. Never
carries tokens, the API key, query text, passage text or explanation text.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from contact_search.domain.metrics import GATE_RULES, QUALITY_CLASSES, GateRuleResult
from contact_search.eval.options import ALLOWED_MODES
from contact_search.eval.safety import CHECKS, SafetySummary

REPORT_VERSION: Final = "1"
EXIT: Final[dict[int, str]] = {
    0: "success",
    1: "gate failed",
    2: "usage error",
    3: "invalid run",
    4: "safety violation",
}
FAKE_NOTICE: Final = (
    "provider fake: these numbers measure the deterministic fakes, not OpenAI quality"
)
_ROW_CLASSES: Final[tuple[str, ...]] = (*QUALITY_CLASSES, "adversarial")
_TABLE_HEADER: Final = (
    "| class         | mode     | n   | recall@10 | MRR    | nDCG@10 | degraded | errors |",
    "|---------------|----------|-----|-----------|--------|---------|----------|--------|",
)
_SLICE_HEADER: Final = (  # the label column is 24 characters wide
    "| slice                    | mode     | n   | recall@10 | MRR    "
    "| nDCG@10 | degraded | errors |",
    "|--------------------------|----------|-----|-----------|--------"
    "|---------|----------|--------|",
)
_OPS: Final = dict(GATE_RULES)


def resolve_exit(*, usage: bool, safety: bool, invalid: bool, gate_failed: bool) -> int:
    """Precedence 2 > 4 > 3 > 1 > 0 (S05-AC-17, S05-Q6)."""
    if usage:
        return 2
    if safety:
        return 4
    if invalid:
        return 3
    if gate_failed:
        return 1
    return 0


def exit_line(code: int) -> str:
    return f"exit {code} ({EXIT[code]})"


@dataclass(frozen=True)
class Cell:
    cls: str
    mode: str
    n: int
    recall_at_10: float | None
    mrr: float | None
    ndcg_at_10: float | None
    degraded: int
    errors: int
    repeated_ids: int
    measured: bool


@dataclass(frozen=True)
class SliceCell:
    """One informational slice x mode entry (S05-AC-29); never read by the gate."""

    slice: str
    cls: str
    mode: str
    n: int
    recall_at_10: float | None
    mrr: float | None
    ndcg_at_10: float | None
    degraded: int
    errors: int
    measured: bool


@dataclass(frozen=True)
class Problem:
    kind: str  # defect | mismatch | too_few_rows | precondition | query_error | report
    query_id: str | None
    mode: str | None
    detail: str  # ids, field names and fixed codes only


@dataclass(frozen=True)
class GateOutcome:
    evaluated: bool
    passed: bool | None
    rules: tuple[GateRuleResult, ...] = ()
    reason: str | None = None


@dataclass(frozen=True)
class ReportHeader:
    provider: str
    chat_model: str
    embedding_model: str
    embed_dims: int
    db: str
    dataset_seed: int | None
    evaluation_date: str
    hand_sha256: str | None
    planted_sha256: str | None
    metrics_version: str
    row_counts: Mapping[str, int]


def _rule(r: GateRuleResult) -> dict[str, Any]:
    return {
        "class": r.cls,
        "metric": r.metric,
        "rule": r.rule,
        "hybrid": r.hybrid,
        "lexical": r.lexical,
        "passed": r.passed,
    }


def _gate(gate: GateOutcome) -> dict[str, Any]:
    if not gate.evaluated:
        return {"evaluated": False, "passed": None, "reason": gate.reason}
    return {"evaluated": True, "passed": gate.passed, "rules": [_rule(r) for r in gate.rules]}


def _safety(summary: SafetySummary) -> dict[str, Any]:
    out: dict[str, Any] = {
        check: {"checks": summary.checks.get(check, 0), "violations": summary.count(check)}
        for check in CHECKS
    }
    out["violations"] = [
        {
            "check": v.check,
            "query_id": v.query_id,
            "mode": v.mode,
            "user_id": v.user_id,
            "offending_id": v.offending_id,
        }
        for v in summary.violations
    ]
    return out


def build_report(
    *,
    header: ReportHeader,
    modes: Sequence[str],
    cells: Sequence[Cell],
    slices: Sequence[SliceCell],
    rows: Sequence[Mapping[str, Any]],
    new_lead_cases: Sequence[Mapping[str, Any]],
    gate: GateOutcome,
    safety: SafetySummary,
    exit_code: int,
    problems: Sequence[Problem],
) -> dict[str, Any]:
    """The Contracts shape, in its key order, plus the additive ``problems`` list."""
    return {
        "report_version": REPORT_VERSION,
        "provider": header.provider,
        "chat_model": header.chat_model,
        "embedding_model": header.embedding_model,
        "embed_dims": header.embed_dims,
        "db": header.db,
        "dataset_seed": header.dataset_seed,
        "evaluation_date": header.evaluation_date,
        "golden": {
            "hand_sha256": header.hand_sha256,
            "planted_sha256": header.planted_sha256,
            "metrics_version": header.metrics_version,
            "rows": {cls: header.row_counts.get(cls, 0) for cls in _ROW_CLASSES},
        },
        "modes": list(modes),
        "cells": [
            {
                "class": c.cls,
                "mode": c.mode,
                "n": c.n,
                "recall_at_10": c.recall_at_10,
                "mrr": c.mrr,
                "ndcg_at_10": c.ndcg_at_10,
                "degraded": c.degraded,
                "errors": c.errors,
                "repeated_ids": c.repeated_ids,
                "measured": c.measured,
            }
            for c in cells
        ],
        "slices": [
            {
                "slice": s.slice,
                "class": s.cls,
                "mode": s.mode,
                "n": s.n,
                "recall_at_10": s.recall_at_10,
                "mrr": s.mrr,
                "ndcg_at_10": s.ndcg_at_10,
                "degraded": s.degraded,
                "errors": s.errors,
                "measured": s.measured,
            }
            for s in slices
        ],
        "rows": [dict(r) for r in rows],
        "new_lead_cases": [dict(c) for c in new_lead_cases],
        "gate": _gate(gate),
        "safety": _safety(safety),
        "notice": FAKE_NOTICE if header.provider == "fake" else None,
        "exit_code": exit_code,
        "problems": [
            {"kind": p.kind, "query_id": p.query_id, "mode": p.mode, "detail": p.detail}
            for p in problems
        ],
    }


def render_json(report: Mapping[str, Any]) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False) + "\n"


def _fmt(value: float | None) -> str:
    return "not measured" if value is None else f"{value:.4f}"


def _problem_line(p: Mapping[str, Any]) -> str:
    parts = ["error" if p["kind"] == "query_error" else "invalid", str(p["kind"])]
    parts += [str(x) for x in (p["query_id"], p["mode"]) if x is not None]
    return "  ".join([*parts, str(p["detail"])])


def render_stdout(report: Mapping[str, Any], out_path: Path | None) -> list[str]:
    """Header, golden line, notice, problems, class table, slice table, gate, safety, report path,
    exit line. The slice table (S05-AC-29) is informational; the gate line reads only ``gate``.
    """
    golden = report["golden"]
    counts = " ".join(f"{cls}={n}" for cls, n in golden["rows"].items())
    seed = report["dataset_seed"]
    lines = [
        f"hcs eval  provider={report['provider']}  chat={report['chat_model']}  "
        f"embed={report['embedding_model']}  db={report['db']}  "
        f"seed={'unknown' if seed is None else seed}  date={report['evaluation_date']}",
        f"golden  hand={golden['hand_sha256'] or 'missing'}  "
        f"planted={golden['planted_sha256'] or 'missing'}  metrics=v{golden['metrics_version']}  "
        f"rows {counts}",
    ]
    if report["notice"] is not None:
        lines.append(f"NOTICE  {report['notice']}")
    lines += [_problem_line(p) for p in report["problems"]]
    lines.append("")
    lines += list(_TABLE_HEADER)
    modes = [m for m in ALLOWED_MODES if m in report["modes"]]
    for cell in report["cells"]:
        if cell["mode"] not in modes:
            continue
        lines.append(
            f"| {cell['class']:<13} | {cell['mode']:<8} | {cell['n']:<3} | "
            f"{_fmt(cell['recall_at_10']):<9} | {_fmt(cell['mrr']):<6} | "
            f"{_fmt(cell['ndcg_at_10']):<7} | {cell['degraded']:<8} | {cell['errors']:<6} |"
        )
    lines.append("")
    lines += list(_SLICE_HEADER)
    for entry in report["slices"]:
        if entry["mode"] not in modes:
            continue
        lines.append(
            f"| {entry['slice']:<24} | {entry['mode']:<8} | {entry['n']:<3} | "
            f"{_fmt(entry['recall_at_10']):<9} | {_fmt(entry['mrr']):<6} | "
            f"{_fmt(entry['ndcg_at_10']):<7} | {entry['degraded']:<8} | {entry['errors']:<6} |"
        )
    lines.append("")
    gate = report["gate"]
    if not gate["evaluated"]:
        lines.append(f"gate    NOT MEASURED  {gate['reason']}")
    else:
        failed = [r for r in gate["rules"] if not r["passed"]]
        if not failed:
            lines.append(f"gate    PASS  ({len(gate['rules'])} rules)")
        for r in failed:
            op = _OPS[r["class"]]
            lines.append(
                f"gate    FAIL  {r['class']} {r['metric']}: hybrid {r['hybrid']:.4f} {op} "
                f"lexical {r['lexical']:.4f} is false"
            )
    safety = report["safety"]
    lines.append(
        "safety  "
        + "  ".join(
            f"{check} {safety[check]['violations']}/{safety[check]['checks']}" for check in CHECKS
        )
    )
    lines += [
        "violation  "
        + "  ".join(str(v[k]) for k in ("check", "query_id", "mode", "user_id", "offending_id"))
        for v in safety["violations"]
    ]
    lines.append(f"report  {out_path}" if out_path is not None else "report  not written")
    lines.append(exit_line(report["exit_code"]))
    return lines
