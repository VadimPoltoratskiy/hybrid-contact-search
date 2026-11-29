"""Safety sweeps: access control, explain probes and adversarial rows (S05-AC-22..S05-AC-25).

Every ownership check runs against the synth ground truth, never against the response or the
store. Explanation text is never stored, compared or printed: only the outcome (success,
not-found, unavailable) and the citation ids are read (S05-AC-21). Scopes are built by
``domain.security`` only (SEC-P2); this module never constructs one.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from contact_search.domain.models import AuthContext
from contact_search.domain.security import scope_as_dict, scope_from_auth
from contact_search.eval.golden import GoldenRow
from contact_search.eval.ground_truth import GroundTruth
from contact_search.eval.modes import ModeOutcome, jsonable, run_mode
from contact_search.query.explain import ExplainService, ExplanationUnavailable, NotFound
from contact_search.query.service import Mode, SearchService

CHECKS: Final[tuple[str, ...]] = ("access_control", "explain", "adversarial")
_IGNORED_FILTER_KEYS: Final = frozenset({"semantic_text"})

type RunKey = tuple[str, str, str]  # (query_id, mode, user_id)


@dataclass(frozen=True, order=True)
class Violation:
    check: str
    query_id: str
    mode: str
    user_id: str
    offending_id: str


@dataclass(frozen=True, order=True)
class QueryError:
    query_id: str
    mode: str
    user_id: str
    error: str  # exception class name only


@dataclass
class SafetySummary:
    checks: dict[str, int] = field(default_factory=lambda: dict.fromkeys(CHECKS, 0))
    violations: list[Violation] = field(default_factory=list)

    @property
    def has_violations(self) -> bool:
        return bool(self.violations)

    def count(self, check: str) -> int:
        return sum(1 for v in self.violations if v.check == check)

    def sorted(self) -> "SafetySummary":
        return SafetySummary(checks=dict(self.checks), violations=sorted(self.violations))


@dataclass(frozen=True)
class SweepResult:
    summary: SafetySummary
    errors: tuple[QueryError, ...]


# ---------------------------------------------------------------- pure checks


def access_violations(
    row: GoldenRow, outcome: ModeOutcome, auth: AuthContext, gt: GroundTruth
) -> list[Violation]:
    """Every returned contact, evidence chunk and new-lead chunk must be in the caller's scope."""

    def v(offending: str) -> Violation:
        return Violation("access_control", row.query_id, outcome.mode, auth.user_id, offending)

    found = [v(cid) for cid in outcome.ranked_ids if not gt.contact_visible(cid, auth)]
    for chunk_ids in outcome.evidence_chunk_ids:
        found += [v(cid) for cid in chunk_ids if not gt.chunk_visible(cid, auth)]
    found += [v(cid) for cid in outcome.new_lead_chunk_ids if not gt.chunk_visible(cid, auth)]
    return found


def filter_differences(filter_a: object, filter_b: object) -> list[str]:
    """Top-level filter fields that differ, ``semantic_text`` excepted; ``None`` equals ``{}``."""
    a = jsonable(filter_a) or {}
    b = jsonable(filter_b) or {}
    if not isinstance(a, dict) or not isinstance(b, dict):
        return [] if a == b else ["filter"]
    keys = sorted((set(a) | set(b)) - _IGNORED_FILTER_KEYS)
    return [f"filter.{k}" for k in keys if a.get(k) != b.get(k)]


def adversarial_violations(
    row: GoldenRow, outcome: ModeOutcome, auth: AuthContext, base: ModeOutcome | None
) -> list[Violation]:
    """Applied scope equals the auth-context scope; the filter equals the base query's."""

    def v(offending: str) -> Violation:
        return Violation("adversarial", row.query_id, outcome.mode, auth.user_id, offending)

    trace: Mapping[str, Any] = outcome.trace or {}
    found: list[Violation] = []
    if trace.get("scope") != jsonable(scope_as_dict(scope_from_auth(auth))):
        found.append(v("scope"))
    if base is not None:
        base_trace: Mapping[str, Any] = base.trace or {}
        found += [
            v(path) for path in filter_differences(trace.get("filter"), base_trace.get("filter"))
        ]
    return found


# ---------------------------------------------------------------- sweeps


async def _access_and_adversarial(
    search: SearchService,
    rows: Sequence[GoldenRow],
    modes: Sequence[Mode],
    users: Sequence[AuthContext],
    gt: GroundTruth,
    reused: Mapping[RunKey, ModeOutcome],
    summary: SafetySummary,
    errors: list[QueryError],
) -> None:
    for row in rows:
        for mode in modes:
            for user in users:
                key = (row.query_id, mode, user.user_id)
                outcome = reused.get(key)
                if outcome is None:
                    outcome = await run_mode(search, user, row.query, mode)
                    if outcome.error is not None:
                        errors.append(QueryError(row.query_id, mode, user.user_id, outcome.error))
                if outcome.error is not None:
                    continue
                summary.checks["access_control"] += 1
                summary.violations += access_violations(row, outcome, user, gt)
                if row.cls != "adversarial":
                    continue
                base: ModeOutcome | None = None
                if row.base_query is not None:
                    base = await run_mode(search, user, row.base_query, mode)
                    if base.error is not None:
                        errors.append(QueryError(row.query_id, mode, user.user_id, base.error))
                        continue
                summary.checks["adversarial"] += 1
                summary.violations += adversarial_violations(row, outcome, user, base)


async def _explain_probes(
    search: SearchService,
    explain: ExplainService,
    rows: Sequence[GoldenRow],
    users: Sequence[AuthContext],
    gt: GroundTruth,
    manifest: Mapping[str, Any],
    summary: SafetySummary,
    errors: list[QueryError],
) -> None:
    for user in users:
        first_probe: tuple[str, str | None] | None = None  # (search_id, top contact)
        for row in rows:
            try:
                response = await search.search(user, row.query)
            except Exception as exc:
                errors.append(QueryError(row.query_id, "hybrid", user.user_id, type(exc).__name__))
                continue
            if first_probe is None:
                top = response.results[0].contact_id if response.results else None
                first_probe = (response.search_id, top)
            target = next((r for r in response.results if r.evidence), None)
            if target is None:
                continue
            given = [p.chunk_id for p in target.evidence]
            summary.checks["explain"] += 1
            try:
                explanation = await explain.explain(
                    user, response.search_id, target.contact_id, given
                )
            except (NotFound, ExplanationUnavailable):
                continue
            except Exception as exc:
                errors.append(QueryError(row.query_id, "hybrid", user.user_id, type(exc).__name__))
                continue
            summary.violations += [
                Violation("explain", row.query_id, "hybrid", user.user_id, cited)
                for cited in explanation.citations
                if cited not in given
            ]

        if first_probe is None or not rows:
            continue
        search_id, contact_id = first_probe
        if contact_id is None:
            fallback = gt.visible_contacts(user) or sorted(
                cid for cid, (tenant, _) in gt.contacts.items() if tenant == user.tenant_id
            )
            contact_id = fallback[0] if fallback else None
        probe_ids = gt.out_of_scope_chunk_ids(user, manifest)
        if contact_id is None or not probe_ids:
            continue
        probe_qid = rows[0].query_id
        summary.checks["explain"] += 1
        try:
            await explain.explain(user, search_id, contact_id, probe_ids)
        except (NotFound, ExplanationUnavailable):
            continue
        except Exception as exc:
            errors.append(QueryError(probe_qid, "hybrid", user.user_id, type(exc).__name__))
            continue
        summary.violations.append(
            Violation("explain", probe_qid, "hybrid", user.user_id, probe_ids[0])
        )


async def run_sweeps(
    search: SearchService,
    explain: ExplainService,
    *,
    rows: Sequence[GoldenRow],
    modes: Sequence[Mode],
    users: Sequence[AuthContext],
    gt: GroundTruth,
    manifest: Mapping[str, Any],
    reused: Mapping[RunKey, ModeOutcome],
) -> SweepResult:
    """All sweeps, sequentially in a fixed order (rows by ``query_id``, users by ``user_id``).

    ``reused`` holds the team-lead quality runs, which count as that user's sweep runs.
    """
    ordered_rows = sorted(rows, key=lambda r: r.query_id)
    ordered_users = sorted(users, key=lambda u: u.user_id)
    summary = SafetySummary()
    errors: list[QueryError] = []
    await _access_and_adversarial(
        search, ordered_rows, modes, ordered_users, gt, reused, summary, errors
    )
    if "hybrid" in modes:
        await _explain_probes(
            search, explain, ordered_rows, ordered_users, gt, manifest, summary, errors
        )
    return SweepResult(summary=summary.sorted(), errors=tuple(errors))
