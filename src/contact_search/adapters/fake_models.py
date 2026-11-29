"""Deterministic fakes: the default model provider (A.1, ADR-007).

``HashingEmbedder`` hashes features with ``hashlib.blake2b`` (never the salted built-in), so the
same text gives the same vector in every process. In ``HeuristicChatModel``, query parsing uses
the gazetteer and the controlled vocabulary; extraction uses only generic patterns and the
vocabulary, never the gazetteer (ADR-007 amendment 2026-11-29, S02-AC-40), so the fake has no
place knowledge a real model lacks; person names exclude capitalised runs ending in a
street-type word (S02-AC-42, decision S02-Q18). Both are scriptable per input text for
adversarial and timeout tests, and both record every call. There is no synonym map and no
golden-set tuning (P7).
"""

import asyncio
import hashlib
import math
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.models import EvidencePassage, GeoMatch
from contact_search.domain.vocab import (
    ALL_TERMS,
    STOPWORDS,
    find_features,
    find_intent,
    find_property_type,
    find_relative_date,
    resolve_relative_date,
)


@dataclass(frozen=True)
class Delay:
    """Sleep with ``asyncio.sleep`` (cancellable), then apply ``then`` or fall through."""

    seconds: float
    then: "Scripted" = None


type Scripted = (
    Mapping[str, object] | Sequence[object] | str | int | float | BaseException | Delay | None
)


async def _play(value: Scripted, fallback: Callable[[], Awaitable[object]]) -> object:
    while isinstance(value, Delay):
        await asyncio.sleep(value.seconds)
        if value.then is None:
            return await fallback()
        value = value.then
    if isinstance(value, BaseException):
        raise value
    return value


# ---------------------------------------------------------------- embedder

_EMBED_TOKEN_RE: Final = re.compile(r"[a-z0-9]+")


def _features(text: str) -> list[str]:
    toks = [t for t in _EMBED_TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]
    feats = [f"w:{t}" for t in toks]
    for t in toks:
        padded = f"#{t}#"
        feats += [f"c:{padded[i : i + 3]}" for i in range(len(padded) - 2)]
    return feats or ["__empty__"]


def hashing_embed(text: str, dims: int) -> list[float]:
    """Signed feature hashing, L2-normalised; never the zero vector."""
    v = [0.0] * dims
    for f in _features(text):
        h = hashlib.blake2b(f.encode(), digest_size=8).digest()
        v[int.from_bytes(h[:4], "little") % dims] += 1.0 if h[4] & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v))
    if n == 0.0:  # every feature cancelled out: use the reserved empty feature instead
        return hashing_embed("", dims)
    return [x / n for x in v]


class HashingEmbedder:
    """Implements ``Embedder``. ``model_id = "hashing-v1@<dims>"``."""

    def __init__(self, dims: int = 512, *, script: Mapping[str, Scripted] | None = None) -> None:
        if dims < 1:
            raise ValueError("dims must be positive")
        self.dims = dims
        self.model_id = f"hashing-v1@{dims}"
        self.calls: list[tuple[str, str]] = []
        self._script: Mapping[str, Scripted] = script or {}

    async def _one(self, text: str) -> list[float]:
        async def heuristic() -> list[float]:
            return hashing_embed(text, self.dims)

        if text not in self._script:
            return await heuristic()
        out = await _play(self._script[text], heuristic)
        if not isinstance(out, Sequence) or isinstance(out, str):
            raise TypeError("scripted embedding must be a sequence of numbers")
        vector: list[float] = []
        for x in out:
            if isinstance(x, bool) or not isinstance(x, int | float):
                raise TypeError("scripted embedding must be a sequence of numbers")
            vector.append(float(x))
        return vector

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            self.calls.append(("embed_documents", text))
            vectors.append(await self._one(text))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        self.calls.append(("embed_query", text))
        return await self._one(text)


# ---------------------------------------------------------------- chat model

_NUMBER_WORDS: Final = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_BEDS_RE: Final = re.compile(
    r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r"\s*-?\s*(bed|beds|bedroom|bedrooms|br|bd)\b",
    re.IGNORECASE,
)
_CAP_TOKEN_RE: Final = re.compile(r"^[A-Z][a-zA-Z'-]*$")
_WORD_SPAN_RE: Final = re.compile(r"\S+")
_EDGE_PUNCT: Final = "\"'()[]{}<>,.;:!?"
# The S02-AC-40 street-type words, in pattern order. They build ``_ADDRESS_RE`` and, as
# ``_STREET_TYPES``, mark capitalised runs that are street names, not person names (S02-AC-42).
_STREET_TYPE_WORDS: Final = (
    "Street",
    "St",
    "Drive",
    "Dr",
    "Lane",
    "Ln",
    "Road",
    "Rd",
    "Avenue",
    "Ave",
    "Court",
    "Ct",
    "Way",
    "Place",
    "Pl",
    "Boulevard",
    "Blvd",
)
_STREET_TYPES: Final = frozenset(_STREET_TYPE_WORDS)
_ADDRESS_RE: Final = re.compile(
    r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}(?:" + "|".join(_STREET_TYPE_WORDS) + r")\b"
)
_SENTENCE_END: Final = (".", "!", "?")


@dataclass(frozen=True)
class _Tok:
    text: str
    start: int
    end: int
    sentence_start: bool


def _tokens(text: str) -> list[_Tok]:
    out: list[_Tok] = []
    prev_raw = ""
    for m in _WORD_SPAN_RE.finditer(text):
        raw = m.group()
        lead = len(raw) - len(raw.lstrip(_EDGE_PUNCT))
        core = raw.strip(_EDGE_PUNCT)
        sentence_start = not out or prev_raw.endswith(_SENTENCE_END)
        prev_raw = raw
        if not core:
            continue
        start = m.start() + lead
        out.append(_Tok(core, start, start + len(core), sentence_start))
    return out


def _parse_beds(text: str) -> int | None:
    m = _BEDS_RE.search(text)
    if m is None:
        return None
    word = m.group(1).lower()
    return _NUMBER_WORDS[word] if word in _NUMBER_WORDS else int(word)


def _overlaps(tok: _Tok, spans: Sequence[tuple[int, int]]) -> bool:
    return any(tok.start < end and start < tok.end for start, end in spans)


class HeuristicChatModel:
    """Implements ``ChatModel``. Outputs are plain dicts holding every schema key."""

    def __init__(
        self,
        gazetteer: Gazetteer,
        *,
        parse_script: Mapping[str, Scripted] | None = None,
        extract_script: Mapping[str, Scripted] | None = None,
        explain_script: Mapping[str, Scripted] | None = None,
        label: str = "heuristic-v1",
    ) -> None:
        self._gazetteer = gazetteer
        self._parse_script: Mapping[str, Scripted] = parse_script or {}
        self._extract_script: Mapping[str, Scripted] = extract_script or {}
        self._explain_script: Mapping[str, Scripted] = explain_script or {}
        self.model_id = label
        self.calls: list[tuple[str, str]] = []

    # -------------------------------------------------------------- helpers

    def _excluded(
        self, tok: _Tok, spans: Sequence[tuple[int, int]], *, use_gazetteer: bool = True
    ) -> bool:
        low = tok.text.lower()
        return (
            _overlaps(tok, spans)
            or low in ALL_TERMS
            or low in STOPWORDS
            or (use_gazetteer and low in self._gazetteer.place_tokens())
        )

    def _capitalised_runs(
        self, text: str, spans: Sequence[tuple[int, int]], *, use_gazetteer: bool = True
    ) -> list[list[_Tok]]:
        runs: list[list[_Tok]] = []
        current: list[_Tok] = []
        for tok in _tokens(text):
            if _CAP_TOKEN_RE.match(tok.text) and not self._excluded(
                tok, spans, use_gazetteer=use_gazetteer
            ):
                if current and tok.sentence_start:
                    runs.append(current)
                    current = []
                current.append(tok)
            elif current:
                runs.append(current)
                current = []
        if current:
            runs.append(current)
        return runs

    @staticmethod
    def _longest_first(matches: list[tuple[int, int, GeoMatch]]) -> tuple[int, int, GeoMatch]:
        best = matches[0]
        for m in matches[1:]:
            if m[1] - m[0] > best[1] - best[0]:
                best = m
        return best

    # -------------------------------------------------------------- parse_query

    def _heuristic_parse(self, query: str, today: date) -> dict[str, object]:
        matches = self._gazetteer.scan(query)
        location_text: str | None = None
        spans: list[tuple[int, int]] = []
        if matches:
            start, end, match = self._longest_first(matches)
            location_text = match.name
            spans.append((start, end))

        name_fragment: str | None = None
        all_tokens = _tokens(query)
        first_start = all_tokens[0].start if all_tokens else -1
        for run in self._capitalised_runs(query, spans):
            if len(run) == 1 and run[0].start == first_start:
                continue
            name_fragment = " ".join(t.text for t in run[:3])
            break

        phrase = find_relative_date(query)
        window = resolve_relative_date(phrase, today) if phrase is not None else None
        timeframe = (
            {"from": window.start.isoformat(), "to": window.end.isoformat()}
            if window is not None
            else None
        )

        rest = query
        if phrase is not None:
            pattern = r"\b" + r"\s+".join(re.escape(w) for w in phrase.split()) + r"\b"
            rest = re.sub(pattern, " ", rest, count=1, flags=re.IGNORECASE)
        if name_fragment is not None:
            rest = rest.replace(name_fragment, " ", 1)
        rest = " ".join(rest.split()).strip(" " + _EDGE_PUNCT + "-")
        return {
            "name_fragment": name_fragment,
            "location_text": location_text,
            "property": {
                "type": find_property_type(query),
                "beds": _parse_beds(query),
                "features": find_features(query),
            },
            "intent": find_intent(query),
            "timeframe": timeframe,
            "semantic_text": rest or None,
        }

    async def parse_query(self, query: str, *, today: date) -> object:
        self.calls.append(("parse_query", query))

        async def heuristic() -> dict[str, object]:
            return self._heuristic_parse(query, today)

        if query in self._parse_script:
            return await _play(self._parse_script[query], heuristic)
        return await heuristic()

    # -------------------------------------------------------------- extract_signals

    def _heuristic_extract(self, text: str) -> dict[str, object]:
        """Generic patterns and the vocabulary only; never the gazetteer (S02-AC-40).

        Person names exclude capitalised runs ending in a street-type word (S02-AC-42, decision
        S02-Q18): the whole run is skipped when its last token is exactly one of
        ``_STREET_TYPE_WORDS``. City and neighbourhood names may still be reported.
        """
        addresses: list[str] = []
        address_spans: list[tuple[int, int]] = []
        for m in _ADDRESS_RE.finditer(text[:4000]):
            address_spans.append((m.start(), m.end()))
            if m.group() not in addresses:
                addresses.append(m.group())

        person_names: list[str] = []
        for run in self._capitalised_runs(text, address_spans, use_gazetteer=False):
            if run[-1].text in _STREET_TYPES:
                continue
            toks = run[1:] if len(run) >= 3 and run[0].sentence_start else run
            for i in range(0, len(toks) - 1, 2):
                name = f"{toks[i].text} {toks[i + 1].text}"
                if name not in person_names:
                    person_names.append(name)

        return {
            "person_names": person_names,
            "addresses": addresses,
            "property": {
                "type": find_property_type(text),
                "beds": _parse_beds(text),
                "features": find_features(text),
            },
            "intent": find_intent(text),
            "timeframe": find_relative_date(text),
        }

    async def extract_signals(self, text: str, *, source: str) -> object:
        self.calls.append(("extract_signals", text))

        async def heuristic() -> dict[str, object]:
            return self._heuristic_extract(text)

        if text in self._extract_script:
            return await _play(self._extract_script[text], heuristic)
        return await heuristic()

    # -------------------------------------------------------------- explain

    async def explain(self, query: str, passages: Sequence[EvidencePassage]) -> object:
        self.calls.append(("explain", query))

        async def heuristic() -> dict[str, object]:
            cited = "; ".join(
                f"{p.source} {p.event_date.isoformat()} [{p.chunk_id}]" for p in passages
            )
            return {
                "text": f"Matched on {len(passages)} passage(s): {cited}",
                "citations": [p.chunk_id for p in passages],
            }

        if query in self._explain_script:
            return await _play(self._explain_script[query], heuristic)
        return await heuristic()
