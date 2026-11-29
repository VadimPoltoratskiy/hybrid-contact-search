"""Standalone ingestion run for the cross-process determinism test (S02-AC-7). Not collected.

Usage: ``python tests/unit/ingestion/_determinism_run.py <empty temp dir>`` from the repo root,
with ``PYTHONPATH`` set to the repo root. It writes Parquet fixtures under the directory, runs
``run_ingest(["--all"])`` from empty in-memory stores with the deterministic fakes and
``today=2026-06-01``, then prints the canonical JSON of every stored chunk followed by the
digest line. Fakes only: no socket, no OpenAI (TEST-01).
"""

import asyncio
import functools
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.domain.hashing import canonical_json
from contact_search.ingestion.extract import read_window
from contact_search.ingestion.pipeline import IngestConfig, IngestDeps, run_ingest
from tests.fakes.ingest import (
    SAMPLE_CONTACTS,
    InMemoryContactDirectory,
    InMemoryIngestStore,
    StaticGeocoder,
    call_summary,
    crm_event,
    email,
    listing,
    sample_gazetteer,
    showing_note,
    signin,
    write_all_sources,
)

LONG = " ".join(
    f"Paragraph {i}: the couple liked the quiet street, the school and the big garden."
    for i in range(60)
)


def fixture_rows() -> dict[str, list[dict[str, Any]]]:
    return {
        "showing_notes": [
            showing_note(note_id=1, note=LONG),
            showing_note(note_id=2, note="Met Dana Whitlok at 14 Lakeview Drive about a pool."),
            showing_note(note_id=3, note="Walk-in asked about schools near 40712."),
            showing_note(note_id=4, agent_id=None),
        ],
        "call_summaries": [call_summary(), call_summary(call_id=2, summary="  ")],
        "email_log": [email(), email(email_id=2, event_date=None)],
        "open_house_signins": [signin(), signin(signin_id="S-0002", signin_date="2026-13-45")],
        "listing_descriptions": [listing(), listing(listing_id="L-0002", beds=-1)],
        "crm_activity": [crm_event(), crm_event(event_id=2, payload='{"note": "tru')],
    }


async def main(data_dir: Path) -> int:
    write_all_sources(data_dir, fixture_rows())
    store = InMemoryIngestStore()
    deps = IngestDeps(
        store=store,
        directory=InMemoryContactDirectory(SAMPLE_CONTACTS),
        geocoder=StaticGeocoder(),
        chat=HeuristicChatModel(sample_gazetteer()),
        embedder=HashingEmbedder(512),
        read_source=functools.partial(read_window, data_dir),
        clock=lambda: datetime(2026, 6, 1, tzinfo=UTC),
    )
    config = IngestConfig(today=date(2026, 6, 1), embed_dims=512, db_name="hcs_determinism")
    outcome = await run_ingest(["--all"], deps, config)
    out = sys.stdout.buffer
    async for chunk in store.iter_chunks():
        out.write(canonical_json(chunk.model_dump(mode="python")) + b"\n")
    digest = [line for line in outcome.stdout if line.startswith("digest=")]
    out.write(("\n".join(digest) + "\n").encode("utf-8"))
    out.write(f"exit={outcome.exit_code}\n".encode())
    out.flush()
    return outcome.exit_code


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]))))
