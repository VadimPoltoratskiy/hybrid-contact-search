"""Chunking and the embedded-text header (DESIGN A5, A9; D11; SPEC-02 Contracts 8).

The character splitter is the only splitter (no tiktoken, D11). It is sync, pure and built once
as a module constant. The header goes only into the embedder input; the stored chunk ``text``
never carries it (S02-AC-27).
"""

from collections.abc import Mapping
from datetime import date
from types import MappingProxyType
from typing import Final

from langchain_text_splitters import RecursiveCharacterTextSplitter

from contact_search.domain.contracts import CHUNK_OVERLAP, CHUNK_SIZE

SPLITTER: Final = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    separators=["\n\n", "\n", ". ", " ", ""],
    length_function=len,
)

SOURCE_LABELS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "showing_notes": "showing note",
        "call_summaries": "call summary",
        "email_log": "email",
        "open_house_signins": "open house sign-in",
        "listing_descriptions": "listing",
        "crm_activity": "crm activity",
    }
)


def split(doc_id: str, text: str) -> list[tuple[int, str, str]]:
    """``(ordinal, chunk_id, text)`` in text order, with ``chunk_id = f"{doc_id}:{ordinal}"``."""
    parts = [p for p in SPLITTER.split_text(text) if p]
    return [(i, f"{doc_id}:{i}", part) for i, part in enumerate(parts)]


def embed_header(source: str, event_date: date, neighbourhood: str | None, city: str | None) -> str:
    """``[<label> | <yyyy-mm> | <neighbourhood>, <city>]``; missing place parts are omitted."""
    parts = [SOURCE_LABELS[source], event_date.strftime("%Y-%m")]
    place = ", ".join(p for p in (neighbourhood, city) if p)
    if place:
        parts.append(place)
    return "[" + " | ".join(parts) + "]"


def embed_text(header: str, chunk_text: str) -> str:
    return header + " " + chunk_text
