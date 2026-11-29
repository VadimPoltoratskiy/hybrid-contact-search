"""Minimal click/open feedback (DESIGN B7, D12, S04-AC-39).

An event is recorded only for a search the caller owns (same ``user_id`` and ``tenant_id``) and
a contact among that search's results. Otherwise ``NotFound``, with no existence oracle.
Repeated identical events are each recorded.
"""

from collections.abc import Callable
from datetime import datetime

from contact_search.domain.contracts import EventType
from contact_search.domain.models import AuthContext, SearchEvent
from contact_search.ports import SearchLog
from contact_search.query.explain import NotFound


class FeedbackService:
    def __init__(self, log: SearchLog, *, now: Callable[[], datetime]) -> None:
        self._log = log
        self._now = now

    async def record_event(
        self, auth: AuthContext, search_id: str, type: EventType, contact_id: str
    ) -> None:
        record = await self._log.get_search(search_id)
        if record is None or record.user_id != auth.user_id or record.tenant_id != auth.tenant_id:
            raise NotFound
        if not any(r.contact_id == contact_id for r in record.results):
            raise NotFound
        event = SearchEvent(type=type, contact_id=contact_id, at=self._now())
        await self._log.append_event(search_id, event)
