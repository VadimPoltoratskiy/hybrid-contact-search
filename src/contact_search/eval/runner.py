"""``hcs eval`` orchestration (SPEC-05 flowchart): validate, freeze-check, run, sweep, report.

The golden set is fully validated before ``open_runtime`` is called, so an invalid golden set
never touches Atlas. Rows run sequentially in a fixed order (S05-AC-20). Nothing is printed
directly: every line goes through the injected ``echo``. Tokens never reach this module
(S05-AC-21): ``EvalContext.users`` holds auth contexts only.
"""

from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from contact_search.domain.metrics import METRICS_VERSION, QUALITY_CLASSES, evaluate_gate, mean
from contact_search.domain.models import AuthContext
from contact_search.eval.golden import (
    SLICE_CLASS,
    SLICES,
    Defect,
    GoldenMeta,
    GoldenRow,
    ManifestMissing,
    check_freeze,
    check_min_rows,
    derive_planted,
    file_sha256,
    load_hand,
    load_manifest,
    planted_fingerprint,
    slice_labels,
    validate_rows,
)
from contact_search.eval.ground_truth import GroundTruth, GroundTruthMissing, load_ground_truth
from contact_search.eval.modes import (
    ModeOutcome,
    RowScore,
    new_lead_hit,
    run_mode,
    score_row,
    team_lead_for,
    team_lead_tenants,
)
from contact_search.eval.options import ALLOWED_MODES, EvalOptions
from contact_search.eval.report import (
    Cell,
    GateOutcome,
    Problem,
    ReportHeader,
    SliceCell,
    build_report,
    render_json,
    render_stdout,
    resolve_exit,
)
from contact_search.eval.safety import QueryError, SafetySummary, run_sweeps
from contact_search.ports import ContactDirectory
from contact_search.query.explain import ExplainService
from contact_search.query.service import Mode, SearchService


@dataclass(frozen=True)
class PreconditionFailure:
    """A failed S05-AC-26 precondition: its name, a value-free detail and the fixing command."""

    name: str
    detail: str
    fix: str


type Preflight = Callable[[], Awaitable[PreconditionFailure | None]]


@dataclass(frozen=True)
class Runtime:
    search: SearchService
    explain: ExplainService
    directory: ContactDirectory
    preflight: Preflight


type OpenRuntime = Callable[[], Awaitable[Runtime | PreconditionFailure]]
type Echo = Callable[[str], None]


@dataclass(frozen=True)
class EvalContext:
    provider: str
    chat_model: str
    embedding_model: str
    embed_dims: int
    db: str
    evaluation_date: date
    data_dir: Path
    golden_path: Path
    out: Path
    query_max_len: int
    users: tuple[AuthContext, ...]
    registry_problem: str | None = None  # a fixed reason code when users.json did not load


@dataclass
class _Loaded:
    meta: GoldenMeta | None = None
    rows: tuple[GoldenRow, ...] = ()
    manifest: dict[str, Any] | None = None
    gt: GroundTruth | None = None
    hand_sha256: str | None = None
    planted_sha256: str | None = None


def _defect(d: Defect) -> Problem:
    if d.where.startswith(("H-", "P-")):
        return Problem("defect", d.where, None, f"{d.field}: {d.reason}")
    return Problem("defect", None, None, f"{d.where} {d.field}: {d.reason}")


def _precondition(f: PreconditionFailure, loaded: "_Loaded") -> Problem:
    """``<seed>`` in a fix is the dataset seed (manifest, else golden meta)."""
    fix = f.fix.replace("<seed>", _seed_hint(loaded))
    return Problem("precondition", None, None, f"{f.name}: {f.detail}; fix: {fix}")


def _seed_hint(loaded: _Loaded) -> str:
    if loaded.manifest is not None and isinstance(loaded.manifest.get("seed"), int):
        return str(loaded.manifest["seed"])
    if loaded.meta is not None:
        return str(loaded.meta.seed)
    return "<n>"


def _load(ctx: EvalContext, problems: list[Problem]) -> _Loaded:
    loaded = _Loaded()
    if ctx.golden_path.is_file():
        loaded.hand_sha256 = file_sha256(ctx.golden_path)
    meta, hand_rows, defects = load_hand(ctx.golden_path, query_max_len=ctx.query_max_len)
    loaded.meta = meta
    planted: list[GoldenRow] = []
    try:
        loaded.manifest = load_manifest(ctx.data_dir)
    except ManifestMissing as exc:
        defects.append(Defect("file", "manifest", exc.reason))
    if loaded.manifest is not None:
        try:
            planted = derive_planted(loaded.manifest)
        except (KeyError, TypeError, ValueError):
            defects.append(Defect("file", "manifest", "malformed"))
            loaded.manifest = None
        else:
            loaded.planted_sha256 = planted_fingerprint(planted)
    try:
        loaded.gt = load_ground_truth(ctx.data_dir)
    except GroundTruthMissing as exc:
        defects.append(Defect("file", exc.name, exc.reason))
    loaded.rows = tuple(sorted([*planted, *hand_rows], key=lambda r: r.query_id))
    if loaded.gt is not None:
        defects += validate_rows(loaded.rows, loaded.gt, team_lead_tenants(ctx.users))
    problems += [_defect(d) for d in defects]
    if ctx.registry_problem is not None:
        problems.append(
            Problem(
                "defect",
                None,
                None,
                f"users.json: {ctx.registry_problem}; fix: hcs synth --seed {_seed_hint(loaded)}",
            )
        )
    return loaded


def _freeze(ctx: EvalContext, loaded: _Loaded, problems: list[Problem]) -> None:
    if loaded.meta is None or loaded.manifest is None or loaded.planted_sha256 is None:
        return
    seed = loaded.manifest.get("seed")
    mismatches = check_freeze(
        loaded.meta,
        manifest_seed=seed if isinstance(seed, int) else -1,
        evaluation_date=ctx.evaluation_date,
        planted_sha256=loaded.planted_sha256,
    )
    problems += [
        Problem("mismatch", None, None, f"{m.item}: golden={m.golden} actual={m.actual}")
        for m in mismatches
    ]


async def _presence(
    directory: ContactDirectory, rows: Sequence[GoldenRow]
) -> PreconditionFailure | None:
    """Every relevant contact must exist in ``contacts`` in its row's tenant (S05-AC-26)."""
    wanted: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        wanted[row.tenant_id].update(row.relevant_contact_ids)
    for tenant in sorted(wanted):
        ids = sorted(wanted[tenant])
        if not ids:
            continue
        found = {ref.contact_id for ref in await directory.find_by_contact_ids(tenant, ids)}
        missing = [cid for cid in ids if cid not in found]
        if missing:
            return PreconditionFailure(
                "contacts_missing",
                f"tenant {tenant}: {len(missing)} relevant contact id(s) absent from contacts",
                "hcs seed contacts",
            )
    return None


async def _prepare(runtime: Runtime, rows: Sequence[GoldenRow]) -> PreconditionFailure | None:
    try:
        failure = await runtime.preflight()
    except Exception as exc:  # an unexpected adapter error is still a named precondition
        return PreconditionFailure(
            "preflight_error", type(exc).__name__, "docker compose up -d --wait"
        )
    if failure is not None:
        return failure
    try:
        return await _presence(runtime.directory, rows)
    except Exception as exc:
        return PreconditionFailure("contacts_unreadable", type(exc).__name__, "hcs seed contacts")


def _row_entry(score: RowScore) -> dict[str, Any]:
    return {
        "query_id": score.query_id,
        "class": score.cls,
        "mode": score.mode,
        "first_relevant_rank": score.first_relevant_rank,
        "recall_at_10": score.recall_at_10,
        "rr": score.rr,
        "ndcg_at_10": score.ndcg_at_10,
        "degraded": score.degraded,
        "router_class": score.router_class,
        "repeated_ids": score.repeated_ids,
        "error": score.error,
    }


@dataclass(frozen=True)
class _Aggregate:
    n: int
    recall_at_10: float | None
    mrr: float | None
    ndcg_at_10: float | None
    degraded: int
    errors: int
    repeated_ids: int
    measured: bool


def _aggregate(mine: Sequence[RowScore], ranked: set[str], *, measurable: bool) -> _Aggregate:
    """S05-AC-14 means over the ranked rows of ``mine``; one code path for cells and slices.

    ``measurable`` is the caller's precondition (mode requested, run valid, class not short).
    Degraded, error and repeated-id counts cover every row of ``mine``, ranked or not.
    """
    scored = [s for s in mine if s.query_id in ranked]
    values = {
        "recall_at_10": [s.recall_at_10 for s in scored if s.recall_at_10 is not None],
        "mrr": [s.rr for s in scored if s.rr is not None],
        "ndcg_at_10": [s.ndcg_at_10 for s in scored if s.ndcg_at_10 is not None],
    }
    measured = measurable and bool(scored) and all(len(v) == len(scored) for v in values.values())
    return _Aggregate(
        n=len(scored) if measured else 0,
        recall_at_10=mean(values["recall_at_10"]) if measured else None,
        mrr=mean(values["mrr"]) if measured else None,
        ndcg_at_10=mean(values["ndcg_at_10"]) if measured else None,
        degraded=sum(1 for s in mine if s.degraded),
        errors=sum(1 for s in mine if s.error is not None),
        repeated_ids=sum(s.repeated_ids for s in mine),
        measured=measured,
    )


def _cells(
    rows: Sequence[GoldenRow],
    scores: Sequence[RowScore],
    modes: Sequence[str],
    *,
    valid: bool,
    short_classes: set[str],
) -> list[Cell]:
    ranked = {r.query_id for r in rows if r.ranked}
    cells: list[Cell] = []
    for cls in QUALITY_CLASSES:
        for mode in ALLOWED_MODES:
            agg = _aggregate(
                [s for s in scores if s.cls == cls and s.mode == mode],
                ranked,
                measurable=mode in modes and valid and cls not in short_classes,
            )
            cells.append(
                Cell(
                    cls=cls,
                    mode=mode,
                    n=agg.n,
                    recall_at_10=agg.recall_at_10,
                    mrr=agg.mrr,
                    ndcg_at_10=agg.ndcg_at_10,
                    degraded=agg.degraded,
                    errors=agg.errors,
                    repeated_ids=agg.repeated_ids,
                    measured=agg.measured,
                )
            )
    return cells


def _slices(
    rows: Sequence[GoldenRow],
    scores: Sequence[RowScore],
    modes: Sequence[str],
    labels: Mapping[str, str],
    *,
    valid: bool,
    short_classes: set[str],
) -> list[SliceCell]:
    """The informational ``descriptive`` slices x modes (S05-AC-29), in the Contracts order.

    Same aggregation and preconditions as the ``descriptive`` cell, over the slice's rows only,
    so the slices' ``n``, degraded and error counts sum to the cell's. Never read by ``_gate``.
    """
    ranked = {r.query_id for r in rows if r.ranked}
    out: list[SliceCell] = []
    for label in SLICES:
        for mode in ALLOWED_MODES:
            agg = _aggregate(
                [
                    s
                    for s in scores
                    if s.cls == SLICE_CLASS and s.mode == mode and labels.get(s.query_id) == label
                ],
                ranked,
                measurable=mode in modes and valid and SLICE_CLASS not in short_classes,
            )
            out.append(
                SliceCell(
                    slice=label,
                    cls=SLICE_CLASS,
                    mode=mode,
                    n=agg.n,
                    recall_at_10=agg.recall_at_10,
                    mrr=agg.mrr,
                    ndcg_at_10=agg.ndcg_at_10,
                    degraded=agg.degraded,
                    errors=agg.errors,
                    measured=agg.measured,
                )
            )
    return out


def _gate(cells: Sequence[Cell], *, wanted: bool, invalid: bool, errors: bool) -> GateOutcome:
    if invalid:
        return GateOutcome(evaluated=False, passed=None, reason="invalid run")
    if errors:
        return GateOutcome(evaluated=False, passed=None, reason="query errors")
    if not wanted:
        return GateOutcome(evaluated=False, passed=None, reason="--gate not given")
    by_key = {(c.cls, c.mode): c for c in cells}

    def lookup(cls: str, mode: str, metric: str) -> float:
        value = getattr(by_key[(cls, mode)], metric)
        if value is None:
            raise ValueError(f"cell {cls}/{mode} not measured")
        return float(value)

    rules = tuple(evaluate_gate(lookup))
    return GateOutcome(evaluated=True, passed=all(r.passed for r in rules), rules=rules)


async def run_eval(
    opts: EvalOptions, ctx: EvalContext, open_runtime: OpenRuntime, echo: Echo
) -> int:
    problems: list[Problem] = []
    users = tuple(sorted(ctx.users, key=lambda u: u.user_id))
    loaded = _load(ctx, problems)
    _freeze(ctx, loaded, problems)
    short = check_min_rows(loaded.rows)
    if opts.gate:
        problems += [Problem("too_few_rows", None, None, f"{c.cls} {c.n}") for c in short]
    rows = loaded.rows

    scores: list[RowScore] = []
    new_leads: list[dict[str, Any]] = []
    query_errors: list[QueryError] = []
    safety = SafetySummary()
    ran = False
    if not problems:
        runtime = await open_runtime()
        failure = runtime if isinstance(runtime, PreconditionFailure) else None
        if isinstance(runtime, Runtime):
            failure = await _prepare(runtime, rows)
        if failure is not None:
            problems.append(_precondition(failure, loaded))
        elif isinstance(runtime, Runtime) and loaded.gt is not None and loaded.manifest is not None:
            ran = True
            modes: tuple[Mode, ...] = tuple(
                m for m in ("lexical", "semantic", "hybrid") if m in opts.modes
            )
            reused: dict[tuple[str, str, str], ModeOutcome] = {}
            for row in rows:
                lead = team_lead_for(row.tenant_id, users)
                for mode in modes:
                    outcome = await run_mode(runtime.search, lead, row.query, mode)
                    reused[(row.query_id, mode, lead.user_id)] = outcome
                    scores.append(score_row(row, outcome))
                    if outcome.error is not None:
                        query_errors.append(
                            QueryError(row.query_id, mode, lead.user_id, outcome.error)
                        )
                    if row.new_lead_doc_ids:
                        new_leads.append(
                            {
                                "query_id": row.query_id,
                                "mode": mode,
                                "hit": None if outcome.error else new_lead_hit(row, outcome),
                            }
                        )
            sweep = await run_sweeps(
                runtime.search,
                runtime.explain,
                rows=rows,
                modes=modes,
                users=users,
                gt=loaded.gt,
                manifest=loaded.manifest,
                reused=reused,
            )
            safety = sweep.summary
            query_errors += sweep.errors
    problems += [
        Problem("query_error", e.query_id, e.mode, f"{e.user_id} {e.error}") for e in query_errors
    ]

    invalid = any(p.kind != "query_error" for p in problems) or not ran
    cells = _cells(
        rows,
        scores,
        opts.modes,
        valid=not invalid and not query_errors,
        short_classes={c.cls for c in short},
    )
    slices = _slices(
        rows,
        scores,
        opts.modes,
        slice_labels(loaded.manifest or {}, rows),
        valid=not invalid and not query_errors,
        short_classes={c.cls for c in short},
    )
    gate = _gate(cells, wanted=opts.gate, invalid=invalid, errors=bool(query_errors))
    code = resolve_exit(
        usage=False,
        safety=safety.has_violations,
        invalid=invalid or bool(query_errors),
        gate_failed=gate.evaluated and gate.passed is False,
    )
    header = ReportHeader(
        provider=ctx.provider,
        chat_model=ctx.chat_model,
        embedding_model=ctx.embedding_model,
        embed_dims=ctx.embed_dims,
        db=ctx.db,
        dataset_seed=_dataset_seed(loaded),
        evaluation_date=ctx.evaluation_date.isoformat(),
        hand_sha256=loaded.hand_sha256,
        planted_sha256=loaded.planted_sha256,
        metrics_version=METRICS_VERSION,
        row_counts=Counter(r.cls for r in rows),
    )
    row_entries = [
        _row_entry(s) for s in sorted(scores, key=lambda s: (s.query_id, _mode_order(s.mode)))
    ]

    def report_for(exit_code: int, extra: Sequence[Problem] = ()) -> dict[str, Any]:
        return build_report(
            header=header,
            modes=opts.modes,
            cells=cells,
            slices=slices,
            rows=row_entries,
            new_lead_cases=sorted(new_leads, key=lambda c: (c["query_id"], _mode_order(c["mode"]))),
            gate=gate,
            safety=safety,
            exit_code=exit_code,
            problems=[*problems, *extra],
        )

    report = report_for(code)
    out_path: Path | None = ctx.out
    try:
        ctx.out.parent.mkdir(parents=True, exist_ok=True)
        ctx.out.write_text(render_json(report), encoding="utf-8")
    except OSError as exc:
        code = resolve_exit(
            usage=False, safety=safety.has_violations, invalid=True, gate_failed=False
        )
        report = report_for(
            code, [Problem("report", None, None, f"not written: {type(exc).__name__}")]
        )
        out_path = None
    for line in render_stdout(report, out_path):
        echo(line)
    return code


def _dataset_seed(loaded: _Loaded) -> int | None:
    seed = loaded.manifest.get("seed") if loaded.manifest is not None else None
    return seed if isinstance(seed, int) and not isinstance(seed, bool) else None


def _mode_order(mode: str) -> int:
    return ALLOWED_MODES.index(mode)
