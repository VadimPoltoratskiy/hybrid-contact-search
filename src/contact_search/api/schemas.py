"""Strict request models and exact A.5 response serialisers (S04-AC-3, S04-AC-29, OWASP A08).

Request models forbid extra members and use strict types, so a scope field, passage text or a
``{"$ne": null}`` value is a 422, never data. Responses are built member by member, so no store
document, link, confidence, contact key or scope field can leak.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, StringConstraints

from contact_search.domain.models import EvidencePassage, Explanation, SearchResponse

type NonEmptyStr = Annotated[StrictStr, StringConstraints(min_length=1)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class SearchRequest(_Request):
    query: StrictStr


class ExplainRequest(_Request):
    contact_id: NonEmptyStr
    chunk_ids: Annotated[list[NonEmptyStr], Field(min_length=1, max_length=3)]


class EventRequest(_Request):
    type: Literal["click", "open"]
    contact_id: NonEmptyStr


def passage_json(p: EvidencePassage) -> dict[str, object]:
    return {
        "chunk_id": p.chunk_id,
        "text": p.text,
        "source": p.source,
        "event_date": p.event_date.isoformat(),
    }


def search_response_json(resp: SearchResponse) -> dict[str, object]:
    results: list[dict[str, object]] = []
    for r in resp.results:
        item: dict[str, object] = {"contact_id": r.contact_id, "name": r.name, "score": r.score}
        if r.lexical_rank is not None:
            item["lexical_rank"] = r.lexical_rank
        if r.semantic_rank is not None:
            item["semantic_rank"] = r.semantic_rank
        item["evidence"] = [passage_json(p) for p in r.evidence]
        results.append(item)
    return {
        "search_id": resp.search_id,
        "query_class": resp.query_class,
        "degraded": resp.degraded,
        "relaxations": list(resp.relaxations),
        "results": results,
        "possible_new_leads": [passage_json(p) for p in resp.possible_new_leads],
    }


def explanation_json(exp: Explanation) -> dict[str, object]:
    return {"text": exp.text, "citations": list(exp.citations)}
