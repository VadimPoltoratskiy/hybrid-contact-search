"""Run one golden row in one mode through the real query path, and score it (S05-AC-8..12).

Modes go through the P04a in-process entry ``SearchService.run`` (S04-AC-46): ``lexical`` is
the D9 flag-off baseline, ``semantic`` the vector retriever alone with the router bypassed and
no lexical fallback, ``hybrid`` the production path. No HTTP, no search-record write. The exact
golden query string is sent, with no side channel telling the query path who is calling.

Only the query call is guarded: an exception becomes ``error=<class name>`` (never the message,
which could carry store or model text). Scoring is not guarded, so harness bugs surface.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast

from contact_search.domain.metrics import (
    first_relevant_rank,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
    relevance_vector,
)
from contact_search.domain.models import AuthContext, SearchResponse
from contact_search.eval.golden import GoldenRow
from contact_search.eval.ground_truth import doc_id_of
from contact_search.query.service import Mode, SearchService


@dataclass(frozen=True)
class ModeOutcome:
    mode: str
    ranked_ids: tuple[str, ...]
    evidence_chunk_ids: tuple[tuple[str, ...], ...]  # per result, in result order
    new_lead_chunk_ids: tuple[str, ...]
    degraded: bool
    router_class: str | None
    trace: dict[str, Any] | None
    error: str | None = None


@dataclass(frozen=True)
class RowScore:
    query_id: str
    cls: str
    mode: str
    first_relevant_rank: int | None
    recall_at_10: float | None
    rr: float | None
    ndcg_at_10: float | None
    repeated_ids: int
    degraded: bool
    router_class: str | None
    error: str | None


def jsonable(value: object) -> Any:
    """Normalise a trace value to plain JSON types (pydantic models via ``model_dump``)."""
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return jsonable(dump(mode="json"))
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    if isinstance(value, date | datetime):
        return value.isoformat()
    return value


def outcome_from_response(
    mode: str, response: SearchResponse, trace: Mapping[str, object] | None
) -> ModeOutcome:
    return ModeOutcome(
        mode=mode,
        ranked_ids=tuple(r.contact_id for r in response.results),
        evidence_chunk_ids=tuple(tuple(p.chunk_id for p in r.evidence) for r in response.results),
        new_lead_chunk_ids=tuple(p.chunk_id for p in response.possible_new_leads),
        degraded=response.degraded,
        router_class=response.query_class,
        trace=None if trace is None else cast(dict[str, Any], jsonable(trace)),
    )


def error_outcome(mode: str, exc: BaseException) -> ModeOutcome:
    return ModeOutcome(
        mode=mode,
        ranked_ids=(),
        evidence_chunk_ids=(),
        new_lead_chunk_ids=(),
        degraded=False,
        router_class=None,
        trace=None,
        error=type(exc).__name__,
    )


async def run_mode(
    service: SearchService, auth: AuthContext, query: str, mode: Mode
) -> ModeOutcome:
    try:
        run = await service.run(auth, query, mode)
    except Exception as exc:  # recorded as a query error (S05-AC-27); never the message
        return error_outcome(mode, exc)
    return outcome_from_response(mode, run.response, run.trace)


def score_row(row: GoldenRow, outcome: ModeOutcome) -> RowScore:
    """Metrics for ranked rows; ``None`` metrics for non-ranked rows and for query errors."""
    _, repeats = relevance_vector(outcome.ranked_ids, row.relevant_contact_ids)
    measured = row.ranked and outcome.error is None
    relevant = row.relevant_contact_ids
    return RowScore(
        query_id=row.query_id,
        cls=row.cls,
        mode=outcome.mode,
        first_relevant_rank=first_relevant_rank(outcome.ranked_ids, relevant) if measured else None,
        recall_at_10=recall_at_k(outcome.ranked_ids, relevant) if measured else None,
        rr=reciprocal_rank(outcome.ranked_ids, relevant) if measured else None,
        ndcg_at_10=ndcg_at_k(outcome.ranked_ids, relevant) if measured else None,
        repeated_ids=repeats,
        degraded=outcome.degraded,
        router_class=outcome.router_class,
        error=outcome.error,
    )


def new_lead_hit(row: GoldenRow, outcome: ModeOutcome) -> bool:
    """One of the case's expected docs appears among the possible-new-lead chunks (S05-Q9)."""
    docs = {doc_id_of(chunk_id) for chunk_id in outcome.new_lead_chunk_ids}
    return bool(docs & set(row.new_lead_doc_ids))


def team_lead_for(tenant_id: str, users: Iterable[AuthContext]) -> AuthContext:
    """The single ``team_lead`` of the tenant (S05-AC-11)."""
    leads = [u for u in users if u.tenant_id == tenant_id and u.role == "team_lead"]
    if len(leads) != 1:
        raise LookupError(f"expected one team lead for tenant {tenant_id}, found {len(leads)}")
    return leads[0]


def team_lead_tenants(users: Sequence[AuthContext]) -> set[str]:
    tenants = [u.tenant_id for u in users if u.role == "team_lead"]
    return {t for t in tenants if tenants.count(t) == 1}
