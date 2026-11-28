"""S00-AC-3 (HashingEmbedder) and S00-AC-4 (HeuristicChatModel)."""

import math
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

from contact_search.adapters.fake_models import Delay, HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.models import EvidencePassage

SRC = Path(__file__).resolve().parents[3] / "src/contact_search"
TODAY = date(2026, 6, 1)


# ---------------------------------------------------------------- S00-AC-3


async def test_s00_ac3_vectors_normalised_and_deterministic() -> None:
    emb = HashingEmbedder(512)
    assert emb.model_id == "hashing-v1@512"
    assert emb.dims == 512
    v1 = await emb.embed_query("pool near the lake")
    v2 = await emb.embed_query("pool near the lake")
    assert len(v1) == 512
    assert abs(math.sqrt(sum(x * x for x in v1)) - 1.0) < 1e-9
    assert v1 == v2
    assert await emb.embed_query("pool") != await emb.embed_query("garage")


async def test_s00_ac3_query_equals_document_and_empty_is_nonzero() -> None:
    emb = HashingEmbedder(64)
    text = "waterfront condo with a dock"
    assert await emb.embed_query(text) == (await emb.embed_documents([text]))[0]
    for empty in ("", "the and of"):
        vec = await emb.embed_query(empty)
        assert any(x != 0.0 for x in vec)
        assert abs(math.sqrt(sum(x * x for x in vec)) - 1.0) < 1e-9


async def test_s00_ac3_calls_recorded_per_text() -> None:
    emb = HashingEmbedder(16)
    await emb.embed_documents(["a pool", "a garage"])
    await emb.embed_query("q")
    assert emb.calls == [
        ("embed_documents", "a pool"),
        ("embed_documents", "a garage"),
        ("embed_query", "q"),
    ]


def test_s00_ac3_deterministic_across_processes() -> None:
    code = (
        "import asyncio\n"
        "from contact_search.adapters.fake_models import HashingEmbedder\n"
        "v = asyncio.run(HashingEmbedder(512).embed_query('pool near Lakeview Drive'))\n"
        "print(repr(v[:8]))\n"
    )
    outputs = [
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            check=True,
            env={"PYTHONHASHSEED": seed, "PATH": "/usr/bin:/bin"},
        ).stdout
        for seed in ("1", "2")
    ]
    assert outputs[0] == outputs[1]
    assert outputs[0].strip()


async def test_s00_ac3_scripted_vector_exception_and_delay() -> None:
    emb = HashingEmbedder(
        4,
        script={
            "vec": [0.0, 1.0, 0.0, 0.0],
            "boom": RuntimeError("scripted"),
            "slow": Delay(0.01),
            "slow-vec": Delay(0.01, then=[1.0, 0.0, 0.0, 0.0]),
        },
    )
    assert await emb.embed_query("vec") == [0.0, 1.0, 0.0, 0.0]
    with pytest.raises(RuntimeError, match="scripted"):
        await emb.embed_query("boom")
    start = time.monotonic()
    assert await emb.embed_query("slow") == await HashingEmbedder(4).embed_query("slow")
    assert time.monotonic() - start >= 0.01
    assert await emb.embed_query("slow-vec") == [1.0, 0.0, 0.0, 0.0]
    assert [c[1] for c in emb.calls] == ["vec", "boom", "slow", "slow-vec"]


def test_s00_ac3_no_builtin_hash_in_src() -> None:
    pattern = re.compile(r"(^|[^_.a-zA-Z])hash\(")
    hits = [
        f"{path}:{i}"
        for path in SRC.rglob("*.py")
        for i, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []


# ---------------------------------------------------------------- S00-AC-4


async def test_s00_ac4_parse_descriptive_query(fake_chat: HeuristicChatModel) -> None:
    out = await fake_chat.parse_query(
        "couple selling the 3-bed house with a pool near Lakeview Drive, last spring",
        today=TODAY,
    )
    assert isinstance(out, dict)
    assert set(out) == {
        "name_fragment",
        "location_text",
        "property",
        "intent",
        "timeframe",
        "semantic_text",
    }
    assert out["location_text"] == "Lakeview Drive"
    assert out["property"] == {"type": "house", "beds": 3, "features": ["pool"]}
    assert out["intent"] == "seller"
    assert out["timeframe"] == {"from": "2026-03-01", "to": "2026-05-31"}
    assert out["name_fragment"] is None
    assert isinstance(out["semantic_text"], str)
    assert "pool" in out["semantic_text"]
    assert "last spring" not in out["semantic_text"].lower()


async def test_s00_ac4_parse_name_and_place(fake_chat: HeuristicChatModel) -> None:
    out = await fake_chat.parse_query("Dana Pedersen near Harrow Bay", today=TODAY)
    assert isinstance(out, dict)
    assert out["name_fragment"] == "Dana Pedersen"
    assert out["location_text"] == "Harrow Bay"
    assert out["timeframe"] is None
    first = await fake_chat.parse_query("Pool near Old Mill", today=TODAY)
    assert isinstance(first, dict)
    assert first["name_fragment"] is None
    assert first["location_text"] == "Old Mill"


async def test_s00_ac4_parse_beds_words(fake_chat: HeuristicChatModel) -> None:
    out = await fake_chat.parse_query("two bedroom condo to rent", today=TODAY)
    assert isinstance(out, dict)
    assert out["property"] == {"type": "condo", "beds": 2, "features": []}
    assert out["intent"] == "renter"


async def test_s00_ac4_extract_signals(fake_chat: HeuristicChatModel) -> None:
    out = await fake_chat.extract_signals(
        "Met Dana Pedersen at 14 Lakeview Dr about the garage", source="showing_notes"
    )
    assert isinstance(out, dict)
    assert set(out) == {"person_names", "addresses", "property", "intent", "timeframe"}
    assert out["person_names"] == ["Dana Pedersen"]
    assert "14 Lakeview Dr" in out["addresses"]
    assert out["property"] == {"type": None, "beds": None, "features": ["garage"]}
    assert out["timeframe"] is None
    regex_only = await fake_chat.extract_signals("Showing at 221 Baker Street", source="x")
    assert isinstance(regex_only, dict)
    assert regex_only["addresses"] == ["221 Baker Street"]


async def test_s00_ac4_explain_cites_given_chunks(fake_chat: HeuristicChatModel) -> None:
    passages = [
        EvidencePassage(chunk_id="d:0", text="t", source="showing_notes", event_date=TODAY),
        EvidencePassage(chunk_id="e:1", text="u", source="email_log", event_date=TODAY),
    ]
    out = await fake_chat.explain("q", passages)
    assert isinstance(out, dict)
    assert out["citations"] == ["d:0", "e:1"]
    assert out["text"] == (
        "Matched on 2 passage(s): showing_notes 2026-06-01 [d:0]; email_log 2026-06-01 [e:1]"
    )


async def test_s00_ac4_scripts_and_call_recording(mini_gazetteer: Gazetteer) -> None:
    error = RuntimeError()
    chat = HeuristicChatModel(
        mini_gazetteer,
        parse_script={
            "inject": {"tenant_id": "brk_999"},
            "text": "oops",
            "list": [1, 2],
            "boom": error,
            "slow": Delay(0.05),
        },
        extract_script={"note": "not json"},
        explain_script={"q": {"text": "x", "citations": ["zzz"]}},
    )
    assert chat.model_id == "heuristic-v1"
    assert await chat.parse_query("inject", today=TODAY) == {"tenant_id": "brk_999"}
    assert await chat.parse_query("text", today=TODAY) == "oops"
    assert await chat.parse_query("list", today=TODAY) == [1, 2]
    with pytest.raises(RuntimeError):
        await chat.parse_query("boom", today=TODAY)
    start = time.monotonic()
    slow = await chat.parse_query("slow", today=TODAY)
    assert time.monotonic() - start >= 0.05
    assert isinstance(slow, dict)
    assert "semantic_text" in slow
    assert await chat.extract_signals("note", source="crm_activity") == "not json"
    assert await chat.explain("q", []) == {"text": "x", "citations": ["zzz"]}
    assert chat.calls == [
        ("parse_query", "inject"),
        ("parse_query", "text"),
        ("parse_query", "list"),
        ("parse_query", "boom"),
        ("parse_query", "slow"),
        ("extract_signals", "note"),
        ("explain", "q"),
    ]
    assert HeuristicChatModel(mini_gazetteer, label="other").model_id == "other"
