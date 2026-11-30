"""FastAPI application factory (A.5, ADR-011, S04-AC-41, S04-AC-42, S06-AC-2).

``create_app`` takes the services and the validated token registry; ``bootstrap.api`` builds
them. Every error body is a fixed ``{"detail": "<message>"}`` per status, logged server-side
by type only, so no stack trace, driver or model text, setting value or token reaches a client.
There is no CORS middleware and no docs UI.

An optional ``startup`` hook (an opaque callable chosen by bootstrap, S04-AC-59) runs in the
FastAPI lifespan before the first request; any ``Exception`` from it is logged as
``startup_hook_failed`` with its type only and startup continues (S04-AC-60). Without a hook no
lifespan is installed.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from http import HTTPStatus
from pathlib import Path
from typing import Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from contact_search.api.auth import make_auth_dependency
from contact_search.api.routes import build_router
from contact_search.domain.models import AuthContext, StoreError
from contact_search.query.explain import ExplainService, ExplanationUnavailable, NotFound
from contact_search.query.feedback import FeedbackService
from contact_search.query.service import InvalidQuery, SearchService

logger = logging.getLogger("contact_search.api")

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'"
)
DEFAULT_STATIC_DIR: Final = Path(__file__).parent / "static"

_FIXED_DETAIL: Final[Mapping[int, str]] = {
    401: "unauthorized",
    404: "not found",
    422: "invalid request",
    500: "internal error",
    503: "service unavailable",
}
_OPERATION_MAX: Final = 64
_PLACEHOLDER_HTML: Final = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    "<title>Contact search</title></head><body><p>Contact search API is running.</p>"
    "</body></html>"
)


def _detail(status_code: int) -> str:
    fixed = _FIXED_DETAIL.get(status_code)
    if fixed is not None:
        return fixed
    try:
        return HTTPStatus(status_code).phrase.lower()
    except ValueError:
        return "error"


def _error(status_code: int, detail: str | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail or _detail(status_code)}, status_code=status_code)


def _log_internal_error(path: str, exc: BaseException) -> None:
    logger.error(
        "internal_error",
        extra={"event": "internal_error", "path": path, "error_type": type(exc).__name__},
    )


class SecurityHeadersMiddleware:
    """Adds the CSP and ``nosniff`` headers to every HTTP response (S06-AC-2, S06-Q2).

    Starlette runs the ``Exception`` handler in ``ServerErrorMiddleware``, outside every user
    middleware, so its 500 would carry no security headers. An unhandled exception is therefore
    answered here with the same fixed 500 body, which passes through the header hook.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:
            if started:  # too late for a fixed body; the server closes the response
                raise
            _log_internal_error(scope.get("path", ""), exc)
            await _error(500)(scope, receive, send_with_headers)


def _install_error_handlers(app: FastAPI) -> None:
    async def on_validation(request: Request, exc: Exception) -> Response:
        return _error(422)

    async def on_http(request: Request, exc: Exception) -> Response:
        code = exc.status_code if isinstance(exc, StarletteHTTPException) else 500
        return _error(code)

    async def on_invalid_query(request: Request, exc: Exception) -> Response:
        return _error(422)

    async def on_not_found(request: Request, exc: Exception) -> Response:
        return _error(404)

    async def on_unavailable(request: Request, exc: Exception) -> Response:
        return _error(503, "explanation unavailable")

    async def on_store_error(request: Request, exc: Exception) -> Response:
        operation = exc.args[0] if exc.args and isinstance(exc.args[0], str) else "unknown"
        logger.error(
            "store_error",
            extra={
                "event": "store_error",
                "search_id": request.path_params.get("search_id"),
                "operation": operation[:_OPERATION_MAX],
                "error_type": type(exc).__name__,
            },
        )
        return _error(503)

    async def on_unhandled(request: Request, exc: Exception) -> Response:
        # Backstop only: SecurityHeadersMiddleware answers unhandled exceptions first.
        _log_internal_error(request.url.path, exc)
        return _error(500)

    app.add_exception_handler(RequestValidationError, on_validation)
    app.add_exception_handler(StarletteHTTPException, on_http)
    app.add_exception_handler(InvalidQuery, on_invalid_query)
    app.add_exception_handler(NotFound, on_not_found)
    app.add_exception_handler(ExplanationUnavailable, on_unavailable)
    app.add_exception_handler(StoreError, on_store_error)
    app.add_exception_handler(Exception, on_unhandled)


type StartupHook = Callable[[], Awaitable[None]]


def _startup_lifespan(
    startup: StartupHook,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            await startup()
        except Exception as exc:  # never fatal (S04-AC-60); the type only, never its text
            logger.warning(
                "startup_hook_failed",
                extra={"event": "startup_hook_failed", "error_type": type(exc).__name__},
            )
        yield

    return lifespan


def create_app(
    *,
    search: SearchService,
    explain: ExplainService,
    feedback: FeedbackService,
    registry: Mapping[str, AuthContext],
    static_dir: Path | None = None,
    startup: StartupHook | None = None,
) -> FastAPI:
    lifespan = _startup_lifespan(startup) if startup is not None else None
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(SecurityHeadersMiddleware)
    _install_error_handlers(app)

    static = static_dir if static_dir is not None else DEFAULT_STATIC_DIR
    index = static / "index.html"

    @app.get("/healthz", response_model=None)
    async def healthz() -> Response:
        return JSONResponse({"status": "ok"})

    @app.get("/", response_model=None)
    async def root() -> Response:
        if index.is_file():
            return FileResponse(index, media_type="text/html")
        return HTMLResponse(_PLACEHOLDER_HTML)

    app.include_router(
        build_router(
            search=search,
            explain=explain,
            feedback=feedback,
            auth_dep=make_auth_dependency(registry),
        )
    )
    if static.is_dir():
        app.mount("/static", StaticFiles(directory=static, check_dir=False), name="static")
    return app
