"""Stage orchestration (spec diagram order). Pure except ``run``, which hands off to the writer.

Batch-1 stages: gazetteer, CRM, warehouse, name cases, semantic cases, adversarial rows, coarse
evidence, then the ``shared_place`` descriptive variant (Decision S01-Q14), last, with its own
random stream and only free background rows, so the stages before it are unchanged.
"""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from contact_search.synth import (
    adversarial,
    batches,
    crm,
    gazetteer,
    invariants,
    plant_names,
    plant_semantic,
    plant_shared_place,
    render,
    warehouse,
    writer,
)
from contact_search.synth.model import SOURCES, Builder, Dataset, Params, sub_rng


class SynthInvariantError(Exception):
    """The generated dataset broke an invariant; nothing was written (S01-AC-30)."""

    def __init__(self, violations: list[invariants.Violation]) -> None:
        self.violations = tuple(violations)
        self.codes = tuple(sorted({v.code for v in violations}, key=_code_order))
        super().__init__(
            f"invariant violated: {', '.join(self.codes)} ({len(self.violations)} violations)"
        )


def _code_order(code: str) -> tuple[int, str]:
    tail = code.rsplit("-", 1)[-1]
    return (int(tail) if tail.isdigit() else 0, code)


@dataclass(frozen=True)
class SourceSummary:
    source: str
    rows: int
    corrupt: int
    injection: int


@dataclass(frozen=True)
class RunSummary:
    """What ``hcs synth`` prints. It never carries a token or row text."""

    seed: int
    today: str
    batch: int
    data_dir: str
    tenants: int
    agents: int
    contacts: int
    users: int
    sources: tuple[SourceSummary, ...]
    planted_cases: int
    planted_digest: str


def generate(params: Params) -> Dataset:
    """The dataset of ``params.batch``: batch 1, or batch 1 with the batch-2 changes applied."""
    ds = generate_batch1(params)
    if params.batch == 2:
        return batches.apply_batch2(ds, params)
    return ds


def generate_batch1(params: Params) -> Dataset:
    """Every batch-1 stage. Nothing here reads ``params.batch`` (S01-AC-26).

    Raises ``SynthInvariantError`` (S01-AC-38) when the ``shared_place`` variant is infeasible.
    """
    b = Builder(params=params)
    geography = gazetteer.build(sub_rng(params.seed, "gazetteer"))
    b.gazetteer = list(geography.entries)
    crm.build(b, geography)
    warehouse.build(b, geography)
    ctx = warehouse.Ctx(b, geography)
    plant_names.build(b, ctx)
    plant_semantic.build(b, geography, ctx)
    adversarial.build(b, ctx)
    plant_semantic.plant_coarse_evidence(b, geography, ctx)
    targets = batches.change_targets(b.freeze(), params)
    try:
        plant_shared_place.build(b, geography, ctx, batch2_targets=targets)
    except plant_shared_place.SharedPlaceInfeasible as exc:
        raise SynthInvariantError(
            [invariants.Violation("S01-AC-38", f"{exc.code} {exc.detail}")]
        ) from None
    return b.freeze()


def summarise(ds: Dataset, data_dir: Path) -> RunSummary:
    corrupt = Counter(r.source for r in ds.corrupt_rows)
    injection = Counter(r.source for r in ds.injection_rows)
    return RunSummary(
        seed=ds.params.seed,
        today=ds.params.today.isoformat(),
        batch=ds.params.batch,
        data_dir=str(data_dir),
        tenants=len(ds.tenants),
        agents=sum(len(t.agent_ids) for t in ds.tenants),
        contacts=len(ds.contacts),
        users=len(ds.users),
        sources=tuple(SourceSummary(s, len(ds.rows[s]), corrupt[s], injection[s]) for s in SOURCES),
        planted_cases=len(ds.planted_cases),
        planted_digest=render.planted_digest(ds),
    )


def run(params: Params, data_dir: Path) -> RunSummary:
    """Generate, self-check, render fully in memory, then replace the artifact set atomically.

    Raises ``SynthInvariantError`` before any file-system write, or ``writer.SynthWriteError``.
    """
    batch1 = generate_batch1(params)
    ds = batches.apply_batch2(batch1, params) if params.batch == 2 else batch1
    baseline = batch1 if params.batch == 2 else None
    violations = invariants.check(ds, params, baseline=baseline)
    if violations:
        raise SynthInvariantError(violations)
    artifacts = render.render(ds)
    writer.write_atomically(data_dir, artifacts)
    return summarise(ds, data_dir)
