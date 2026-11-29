"""Bearer-token authentication (A.4, S04-AC-2, OWASP A07). Fail-closed.

The registry arrives already validated as ``Mapping[str, AuthContext]``; it is parsed only by
``bootstrap.common.load_token_registry``. The token comes only from the ``Authorization``
header and is matched exactly. It is never logged or echoed.
"""

from collections.abc import Awaitable, Callable, Mapping

from fastapi import HTTPException, Request, status

from contact_search.domain.models import AuthContext

_SCHEME = "bearer"


def make_auth_dependency(
    registry: Mapping[str, AuthContext],
) -> Callable[[Request], Awaitable[AuthContext]]:
    known = dict(registry)

    async def authenticate(request: Request) -> AuthContext:
        header = request.headers.get("authorization")
        if header is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        scheme, _, credential = header.partition(" ")
        if scheme.lower() != _SCHEME or not credential:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        ctx = known.get(credential)
        if ctx is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        return ctx

    return authenticate
