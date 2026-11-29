"""P02a-T8: chunking and the embed header (A5, A9, D11)."""

import itertools
import random
import sys
from datetime import date

from contact_search.ingestion import chunking
from contact_search.ingestion.chunking import embed_header, embed_text, split

WORDS = ("garden", "pool", "quiet", "street", "garage", "viewing", "offer", "school", "lake")


def _sentence(rng: random.Random) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(rng.randint(8, 14))).capitalize() + "."


def _paragraph(rng: random.Random, target: int) -> str:
    out = ""
    while len(out) < target:
        out = (out + " " + _sentence(rng)).strip()
    return out


def _overlap(a: str, b: str) -> int:
    for k in range(min(len(a), len(b)), 0, -1):
        if a.endswith(b[:k]):
            return k
    return 0


def test_s02_ac12_chunk_size_ids_and_overlap_inside_paragraph() -> None:
    rng = random.Random(7)
    text = _paragraph(rng, 4000)
    assert "\n" not in text
    assert len(text) >= 4000
    chunks = split("showing_notes:1", text)
    assert len(chunks) >= 3
    assert [c[0] for c in chunks] == list(range(len(chunks)))
    assert [c[1] for c in chunks] == [f"showing_notes:1:{i}" for i in range(len(chunks))]
    for (_, _, a), (_, _, b) in itertools.pairwise(chunks):
        assert len(a) <= 1600
        assert 0 < _overlap(a, b) <= 200
    assert len(chunks[-1][2]) <= 1600


def test_s02_ac12_paragraph_boundary_preferred() -> None:
    rng = random.Random(11)
    paragraphs = [_paragraph(rng, 700) for _ in range(6)]
    text = "\n\n".join(paragraphs)
    assert 4000 <= len(text) <= 5000
    chunks = [c[2] for c in split("email_log:3", text)]
    assert all(len(c) <= 1600 for c in chunks)
    # Every chunk is a run of whole paragraphs: no split falls inside a paragraph.
    for chunk in chunks:
        for part in chunk.split("\n\n"):
            assert part in paragraphs
    assert "\n\n".join(chunks) == text


def test_s02_ac12_short_text_is_one_chunk() -> None:
    assert split("call_summaries:9", "Short call.") == [(0, "call_summaries:9:0", "Short call.")]


def test_s02_ac12_no_tiktoken() -> None:
    split("x:1", "some text " * 400)
    assert "tiktoken" not in sys.modules
    assert chunking.SPLITTER._chunk_size == 1600
    assert chunking.SPLITTER._chunk_overlap == 200


def test_s02_ac27_header_forms() -> None:
    d = date(2023, 4, 18)
    assert embed_header("call_summaries", d, None, None) == "[call summary | 2023-04]"
    assert (
        embed_header("showing_notes", d, "Lakeview", "Harrow Bay")
        == "[showing note | 2023-04 | Lakeview, Harrow Bay]"
    )
    assert embed_header("email_log", d, None, "Harrow Bay") == "[email | 2023-04 | Harrow Bay]"
    assert (
        embed_header("crm_activity", d, "Lakeview", None) == "[crm activity | 2023-04 | Lakeview]"
    )
    assert embed_header("open_house_signins", d, None, None) == "[open house sign-in | 2023-04]"
    assert embed_header("listing_descriptions", d, "", "") == "[listing | 2023-04]"
    header = embed_header("call_summaries", d, None, None)
    assert embed_text(header, "Chunk body.") == "[call summary | 2023-04] Chunk body."
