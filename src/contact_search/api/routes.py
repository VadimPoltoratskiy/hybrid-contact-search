"""HTTP routes (A.5). No business logic: parse, delegate, serialise.

Auth resolves before the body is read: no route declares a pydantic body parameter, because
FastAPI reads and JSON-decodes a declared body before it runs dependencies, which would answer
422 instead of 401 to a malformed body without a token. ``_read_body`` validates the raw body
only after the auth dependency has succeeded.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from contact_search.api.schemas import (
    EventRequest,
    ExplainRequest,
    SearchRequest,
    explanation_json,
    search_response_json,
)
from contact_search.domain.models import AuthContext
from contact_search.query.explain import ExplainService
from contact_search.query.feedback import FeedbackService
from contact_search.query.service import SearchService


async def _read_body[M: BaseModel](request: Request, model: type[M]) -> M:
    raw = await request.body()
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_input=False)) from None


def build_router(
    *,
    search: SearchService,
    explain: ExplainService,
    feedback: FeedbackService,
    auth_dep: Callable[[Request], Awaitable[AuthContext]],
) -> APIRouter:
    router = APIRouter()

    @router.post("/search", response_model=None)
    async def post_search(
        request: Request, auth: Annotated[AuthContext, Depends(auth_dep)]
    ) -> Response:
        body = await _read_body(request, SearchRequest)
        response = await search.search(auth, body.query)
        return JSONResponse(search_response_json(response))

    @router.post("/search/{search_id}/explain", response_model=None)
    async def post_explain(
        request: Request, search_id: str, auth: Annotated[AuthContext, Depends(auth_dep)]
    ) -> Response:
        body = await _read_body(request, ExplainRequest)
        explanation = await explain.explain(auth, search_id, body.contact_id, body.chunk_ids)
        return JSONResponse(explanation_json(explanation))

    @router.post("/search/{search_id}/events", response_model=None)
    async def post_event(
        request: Request, search_id: str, auth: Annotated[AuthContext, Depends(auth_dep)]
    ) -> Response:
        body = await _read_body(request, EventRequest)
        await feedback.record_event(auth, search_id, body.type, body.contact_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router
