"""The security scope, built from the auth context only (SEC-P2, AC-3).

This is the only module in ``src/`` that constructs a ``SecurityScope``. The scope is never built
from a request body, a path segment or parsed model output: only ``tenant_id`` and
``visible_agent_ids`` of the server-side ``AuthContext`` form it, and ``role`` never changes it.
"""

from contact_search.domain.models import AuthContext, SecurityScope


def scope_from_auth(ctx: AuthContext) -> SecurityScope:
    return SecurityScope(tenant_id=ctx.tenant_id, visible_agent_ids=tuple(ctx.visible_agent_ids))


def scope_is_empty(scope: SecurityScope) -> bool:
    """True when the caller sees no agent, so every store operation must return nothing."""
    return len(scope.visible_agent_ids) == 0


def scope_as_dict(scope: SecurityScope) -> dict[str, object]:
    """A JSON-able view of the scope for the in-process eval trace (S04-AC-46)."""
    return {"tenant_id": scope.tenant_id, "visible_agent_ids": list(scope.visible_agent_ids)}
