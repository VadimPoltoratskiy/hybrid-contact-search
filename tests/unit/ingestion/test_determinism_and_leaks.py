"""P02a-T11: cross-process determinism (S02-AC-7) and leak checks (S02-AC-1, S02-AC-32)."""

import functools
import json
import logging
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from contact_search.adapters.fake_models import HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.models import SourceWindow
from contact_search.ingestion.extract import SOURCES, read_window
from contact_search.ingestion.normalise import NormalisedRow, normalise
from tests.fakes.ingest import (
    InMemoryIngestStore,
    RecordingChat,
    RecordingEmbedder,
    SourceReaderSpy,
    call_summary,
    crm_event,
    email,
    showing_note,
    signin,
    write_all_sources,
)
from tests.unit.ingestion.conftest import RunFn

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = Path(__file__).with_name("_determinism_run.py")

UPPER = datetime(2026, 6, 1, 23, 59, 59, tzinfo=UTC)
SENTINEL = "SYNTH-CANARY-7731"
PHRASE = "Purpleheron lagoon whisper"
EMAIL = "dana.whitlock@example.com"
PHONE_RAW = "(512) 555-0142"
PHONE_E164 = "+15125550142"
KEYS = (EMAIL, PHONE_RAW, PHONE_E164, "5125550142", "555-0142")


def _run_script(data_dir: Path, seed: str) -> bytes:
    env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
    env.update({"PYTHONHASHSEED": seed, "PYTHONPATH": str(REPO_ROOT), "HCS_MODEL_PROVIDER": "fake"})
    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(data_dir)],
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr.decode()[-2000:]
    return done.stdout


def test_s02_ac7_byte_identical_across_processes(tmp_path: Path) -> None:
    first = _run_script(tmp_path / "a", "1")
    second = _run_script(tmp_path / "b", "2")
    assert first == second
    lines = first.decode().splitlines()
    assert lines[-1] == "exit=0"
    assert lines[-2].startswith("digest=sha256:")
    assert len(lines) > 8  # chunks were written, not an empty store


def _planted_rows() -> dict[str, list[dict[str, Any]]]:
    payload = json.dumps(
        {
            "note": f"{PHRASE} on the phone.",
            "channel": "phone",
            "preferences": {"memo": SENTINEL},
            "internal": {"memo": SENTINEL},
        }
    )
    return {
        "showing_notes": [
            showing_note(note_id=1, note=f"{PHRASE} at the open house.", internal_memo=SENTINEL),
            showing_note(note_id=2, note=f"{PHRASE} missing agent.", agent_id=None),
            showing_note(note_id=3, note=f"{PHRASE} extract fails."),
            showing_note(note_id=4, note=f"{PHRASE} extract drops."),
        ],
        "call_summaries": [
            call_summary(phone=PHONE_RAW, summary=f"{PHRASE} call."),
            call_summary(call_id=2, phone=PHONE_RAW, summary="   "),
        ],
        "email_log": [
            email(**{"from": EMAIL}, to="x@brokerage.example", body_snippet=f"{PHRASE} mail.")
        ],
        "open_house_signins": [
            signin(email=EMAIL, phone=PHONE_RAW, comment=PHRASE),
            signin(signin_id="S-2", email=EMAIL, phone=PHONE_RAW, signin_date="2026-13-45"),
        ],
        "crm_activity": [
            crm_event(event_id=1, payload=payload),
            crm_event(event_id=2, payload='{"note": "' + PHRASE + " " + SENTINEL),
        ],
    }


def _scripted_chat(gazetteer: Gazetteer) -> RecordingChat:
    drops = {
        "person_names": [EMAIL, PHONE_RAW, PHRASE + "!"],
        "addresses": ["x" * 90 + PHRASE],
        "tenant_id": EMAIL,
        "Purpleheron": SENTINEL,
        PHONE_E164: PHRASE,
        "property": {"type": PHRASE, "beds": PHONE_RAW, "features": [EMAIL], "lagoon": 1},
        "intent": SENTINEL,
    }
    script: dict[str, Any] = {
        f"{PHRASE} extract fails.": RuntimeError(f"{PHRASE} {EMAIL} {SENTINEL}"),
        f"{PHRASE} extract drops.": drops,
    }
    return RecordingChat(HeuristicChatModel(gazetteer, extract_script=script))


async def _planted_run(
    run: RunFn,
    tmp_path: Path,
    mini_gazetteer: Gazetteer,
    caplog: pytest.LogCaptureFixture,
) -> tuple[Any, InMemoryIngestStore, RecordingChat, RecordingEmbedder]:
    caplog.set_level(logging.DEBUG, logger="contact_search")
    write_all_sources(tmp_path, _planted_rows())
    store = InMemoryIngestStore()
    chat = _scripted_chat(mini_gazetteer)
    embedder = RecordingEmbedder()
    reader = SourceReaderSpy(functools.partial(read_window, tmp_path))
    out = await run(store=store, chat=chat, embedder=embedder, reader=reader)
    return out, store, chat, embedder


async def test_s02_ac32_no_text_or_keys_in_logs_dlq_output(
    run: RunFn,
    tmp_path: Path,
    mini_gazetteer: Gazetteer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    out, store, chat, embedder = await _planted_run(run, tmp_path, mini_gazetteer, caplog)
    assert out.exit_code == 0
    reasons = {(stage, reason) for stage, _, reason in store.dlq()}
    assert ("normalise", "missing_agent_id") in reasons
    assert ("extract", "llm_error") in reasons
    assert ("normalise", "malformed_payload") in reasons
    assert "reason=unknown_field" in caplog.text  # the drop case ran and was logged
    assert "field=tenant_id" in caplog.text
    assert "field=<unknown_key>" in caplog.text  # model-chosen key names are masked
    assert "field=property.<unknown_key>" in caplog.text
    assert "error=RuntimeError" in caplog.text  # the extract error was logged by type only
    assert (
        "showing_notes",
        f"{PHRASE} extract drops.",
    ) in chat.extract_inputs

    surfaces = {
        "logs": caplog.text,
        "dlq": "\n".join(repr(r) for r in store.dead_letters),
        "stdout": "\n".join(out.stdout),
        "stderr": "\n".join(out.stderr),
    }
    for name, text in surfaces.items():
        for planted in (SENTINEL, PHRASE, "Purpleheron", "lagoon", *KEYS):
            assert planted not in text, (name, planted)

    model_and_embed = {
        "chat": "\n".join(t for _, t in chat.extract_inputs),
        "embedder": "\n".join(embedder.inputs),
    }
    assert PHRASE in model_and_embed["chat"]  # text is expected in model inputs
    for name, text in model_and_embed.items():
        for planted in (SENTINEL, *KEYS):  # keys appear in no planted text, so never here
            assert planted not in text, (name, planted)


async def test_s02_ac1_sentinel_absent_everywhere(
    run: RunFn,
    tmp_path: Path,
    mini_gazetteer: Gazetteer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    out, store, chat, embedder = await _planted_run(run, tmp_path, mini_gazetteer, caplog)

    documents: list[str] = []
    for source in SOURCES:
        for row in read_window(tmp_path, source, SourceWindow(from_=None, to=UPPER)):
            result = normalise(source, row)
            if isinstance(result, NormalisedRow):
                documents.append(result.doc.model_dump_json())
    assert documents
    surfaces = {
        "documents": "\n".join(documents),
        "chunks": "\n".join(c.model_dump_json() for c in store.sorted_chunks()),
        "doc_states": "\n".join(repr(s) for s in store.doc_states.values()),
        "chat": "\n".join(t for _, t in chat.extract_inputs),
        "embedder": "\n".join(embedder.inputs),
        "dlq": "\n".join(repr(r) for r in store.dead_letters),
        "logs": caplog.text,
        "stdout": "\n".join(out.stdout),
        "stderr": "\n".join(out.stderr),
    }
    for name, text in surfaces.items():
        assert SENTINEL not in text, name
        assert "preferences" not in text, name
