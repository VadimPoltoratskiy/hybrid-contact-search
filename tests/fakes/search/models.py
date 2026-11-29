"""Model spies over the P00 fakes (no ``openai`` / ``langchain_openai`` import, TEST-01)."""

import asyncio
import math
from collections.abc import Sequence
from datetime import date
from typing import Literal

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.domain.models import EvidencePassage

type EmbedMode = Literal["ok", "raise", "wrong_length", "nan", "delay"]


class RecordingChatModel:
    """Wraps ``HeuristicChatModel`` and records every call's full arguments."""

    def __init__(self, inner: HeuristicChatModel) -> None:
        self.inner = inner
        self.model_id = inner.model_id
        self.parse_calls: list[tuple[str, date]] = []
        self.extract_calls: list[tuple[str, str]] = []
        self.explain_calls: list[tuple[str, tuple[EvidencePassage, ...]]] = []

    @property
    def calls(self) -> list[str]:
        """Method names of every call, in order (for "never called" assertions)."""
        return (
            ["parse_query"] * len(self.parse_calls)
            + ["extract_signals"] * len(self.extract_calls)
            + ["explain"] * len(self.explain_calls)
        )

    async def parse_query(self, query: str, *, today: date) -> object:
        self.parse_calls.append((query, today))
        return await self.inner.parse_query(query, today=today)

    async def extract_signals(self, text: str, *, source: str) -> object:
        self.extract_calls.append((text, source))
        return await self.inner.extract_signals(text, source=source)

    async def explain(self, query: str, passages: Sequence[EvidencePassage]) -> object:
        self.explain_calls.append((query, tuple(passages)))
        return await self.inner.explain(query, passages)


class FaultyEmbedder:
    """Wraps ``HashingEmbedder``. Modes: ``ok``, ``raise``, ``wrong_length``, ``nan``, ``delay``."""

    def __init__(
        self,
        inner: HashingEmbedder,
        mode: EmbedMode = "ok",
        *,
        delay_s: float = 0.0,
        error: BaseException | None = None,
    ) -> None:
        self.inner = inner
        self.mode: EmbedMode = mode
        self.delay_s = delay_s
        self.error = error if error is not None else RuntimeError("embedder failed")
        self.model_id = inner.model_id
        self.dims = inner.dims
        self.calls: list[tuple[str, str]] = []

    async def _apply(self, vector: list[float]) -> list[float]:
        if self.mode == "raise":
            raise self.error
        if self.mode == "wrong_length":
            return vector[:-1]
        if self.mode == "nan":
            return [math.nan, *vector[1:]]
        if self.mode == "delay":
            await asyncio.sleep(self.delay_s)
        return vector

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            self.calls.append(("embed_documents", text))
            out.append(await self._apply((await self.inner.embed_documents([text]))[0]))
        return out

    async def embed_query(self, text: str) -> list[float]:
        self.calls.append(("embed_query", text))
        return await self._apply(await self.inner.embed_query(text))
