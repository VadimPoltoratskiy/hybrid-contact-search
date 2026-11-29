"""On-demand, grounded explanation (DESIGN B6, D6, AC-8, S04-AC-30..S04-AC-33).

The explanation is generated only from passages re-fetched under the caller's scope, by id,
that were evidence for that contact in the caller's own search and are still linked to the
contact at or above the link-confidence minimum. The client sends ids only, never text. One
``NotFound`` covers every refusal, so there is no existence oracle (S04-AC-31). Model output
enters only through ``validate_explanation`` (SEC-P3).
"""

import asyncio
import logging
from collections.abc import Sequence

from contact_search.domain.filters import validate_explanation
from contact_search.domain.models import AuthContext, EvidencePassage, Explanation
from contact_search.domain.security import scope_from_auth, scope_is_empty
from contact_search.ports import ChatModel, SearchLog, SearchStore
from contact_search.query.semantic import log_event


class NotFound(Exception):
    """Unknown, foreign or out-of-scope: always the same answer."""


class ExplanationUnavailable(Exception):
    """The model failed, timed out or produced no valid cited line."""


class ExplainService:
    def __init__(
        self,
        store: SearchStore,
        log: SearchLog,
        chat: ChatModel,
        *,
        semantic_enabled: bool,
        search_timeout_ms: int,
        link_confidence_min: float,
    ) -> None:
        self._store = store
        self._log = log
        self._chat = chat
        self._semantic_enabled = semantic_enabled
        self._timeout_s = search_timeout_ms / 1000
        self._link_min = link_confidence_min

    async def explain(
        self, auth: AuthContext, search_id: str, contact_id: str, chunk_ids: Sequence[str]
    ) -> Explanation:
        if not self._semantic_enabled:  # S04-AC-33: no other call
            raise NotFound
        record = await self._log.get_search(search_id)
        if record is None or record.user_id != auth.user_id or record.tenant_id != auth.tenant_id:
            raise NotFound
        evidence: set[str] = set()
        for entry in record.results:
            if entry.contact_id == contact_id:
                evidence.update(entry.evidence_chunk_ids)
        requested = list(dict.fromkeys(chunk_ids))
        kept = [cid for cid in requested if cid in evidence]
        if not kept:
            raise NotFound

        scope = scope_from_auth(auth)
        if scope_is_empty(scope):
            raise NotFound
        hydrated = await self._store.hydrate_contacts(scope, [contact_id])
        if not any(ref.contact_id == contact_id for ref in hydrated):
            raise NotFound
        fetched = {c.chunk_id: c for c in await self._store.fetch_chunks(scope, kept)}
        passages: list[EvidencePassage] = []
        for cid in kept:
            chunk = fetched.get(cid)
            if chunk is None:
                continue
            linked = any(
                link.contact_id == contact_id and link.confidence >= self._link_min
                for link in chunk.links
            )
            if linked:
                passages.append(
                    EvidencePassage(
                        chunk_id=chunk.chunk_id,
                        text=chunk.text,
                        source=chunk.source,
                        event_date=chunk.event_date,
                    )
                )
        if not passages:
            raise NotFound

        try:
            async with asyncio.timeout(self._timeout_s):
                raw = await self._chat.explain(record.query_text or "", passages)
        except TimeoutError:
            log_event(logging.WARNING, "explain_unavailable", search_id=search_id, cause="timeout")
            raise ExplanationUnavailable from None
        except Exception:  # ModelError or any provider failure
            log_event(logging.WARNING, "explain_unavailable", search_id=search_id, cause="error")
            raise ExplanationUnavailable from None

        result = validate_explanation(raw, allowed_ids=[p.chunk_id for p in passages])
        for _ in result.dropped:
            log_event(
                logging.INFO,
                "explain_citation_dropped",
                search_id=search_id,
                field="citations",
                reason="not_allowed",
            )
        if result.explanation is None:
            raise ExplanationUnavailable
        return result.explanation
