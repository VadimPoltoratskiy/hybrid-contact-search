"""Startup model warm-up (S04-AC-59..S04-AC-62, S04-Q27, ADR-014). Ports and stdlib only.

One parse call and one embedding call on fixed built-in texts, run concurrently, each bounded by
``WARMUP_TIMEOUT_S`` through ``call_until`` (a slow call is abandoned, never awaited). Never
fatal: a timeout or an error logs one ``model_warmup_failed`` record with the call, the cause
and the error type only (never a text, model output, key, token or setting value). Outputs are
discarded unvalidated: no ``validate_*``, no parse cache, no search log, no search budget.
"""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import date
from typing import Any, Final, Literal

from contact_search.ports import ChatModel, Embedder
from contact_search.query.semantic import call_until, log_event

WARMUP_TIMEOUT_S: Final = 10.0
# Generic texts: no place, person, contact, tenant or warehouse data; no golden or planted query.
WARMUP_QUERY: Final = "two bedroom house with a garden"
WARMUP_EMBED_TEXT: Final = "quiet street with a shaded garden"

type WarmupCall = Literal["parse", "embed"]
type WarmupStatus = Literal["ok", "timeout", "error"]


async def _bounded(
    call: WarmupCall, start: Callable[[], Coroutine[Any, Any, object]], *, timeout_s: float
) -> WarmupStatus:
    deadline = asyncio.get_running_loop().time() + timeout_s
    try:
        await call_until(start(), deadline=deadline)  # the output is discarded
    except TimeoutError as exc:
        _failed(call, "timeout", exc)
        return "timeout"
    except Exception as exc:  # any provider failure; cancellation (BaseException) propagates
        _failed(call, "error", exc)
        return "error"
    return "ok"


def _failed(call: WarmupCall, cause: Literal["timeout", "error"], exc: Exception) -> None:
    log_event(
        logging.WARNING,
        "model_warmup_failed",
        call=call,
        cause=cause,
        error_type=type(exc).__name__,
    )


async def warm_up_models(
    chat: ChatModel,
    embedder: Embedder,
    *,
    today: date,
    timeout_s: float = WARMUP_TIMEOUT_S,
) -> dict[WarmupCall, WarmupStatus]:
    """One bounded parse call and one bounded embedding call, concurrently (S04-AC-59)."""
    parse, embed = await asyncio.gather(
        _bounded("parse", lambda: chat.parse_query(WARMUP_QUERY, today=today), timeout_s=timeout_s),
        _bounded("embed", lambda: embedder.embed_query(WARMUP_EMBED_TEXT), timeout_s=timeout_s),
    )
    return {"parse": parse, "embed": embed}
