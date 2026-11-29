"""SPEC-02 P02b on atlas-local: ``hcs ingest`` run lifecycle, batch-2 changes and guards.

Every test drives the CLI in-process through ``contact_search.cli.main`` and asserts with a
sync ``pymongo.MongoClient``. Tests are sync, so ``asyncio.run`` inside the CLI never meets a
running loop.

The module fixtures run before the function-scoped autouse ``_hermetic_env``, so they build
their own hermetic environment with ``pytest.MonkeyPatch.context()``: fake provider, a
throwaway ``HCS_DB``, ``HCS_EMBED_DIMS=512``, a temporary ``HCS_DATA_DIR`` and no
``OPENAI_API_KEY``. Every ``cli.main`` call of a module fixture runs inside that context.

Batch-1 ingests run at ``HCS_TODAY=2026-05-24`` and run 3 at ``2026-06-01`` (PLAN-SPEC-02 Open
question 1): synth always runs at 2026-06-01, batch-1 rows end at least 30 days before it and
batch-2 rows fall in the 7 days before it. Only this file reads ``manifest.json``.

These tests run no ``$search`` or ``$vectorSearch``: the digest reads the collection, so mongot
lag cannot change it and no ``wait_until_searchable`` is needed.
"""

import contextlib
import io
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pymongo
import pytest
from bson.codec_options import CodecOptions
from bson.raw_bson import RawBSONDocument

from contact_search import cli
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.domain.contracts import SOURCES
from contact_search.domain.models import ChunkDocument

pytestmark = pytest.mark.integration

Doc = dict[str, Any]

BATCH1_TODAY = "2026-05-24"
SYNTH_TODAY = "2026-06-01"
FAKE_MODEL = "hashing-v1@512"
FOREIGN_MODEL = "text-embedding-3-small@512"
UNREACHABLE_URI = "mongodb://127.0.0.1:1/?directConnection=true"

_COUNTS = (
    r"read=(?P<read>\d+) upserted=(?P<upserted>\d+) skipped=(?P<skipped>\d+) dlq=(?P<dlq>\d+)"
    r" chunks_written=(?P<chunks_written>\d+) chunks_deleted=(?P<chunks_deleted>\d+)"
    r" llm_calls=(?P<llm_calls>\d+)"
)
HEADER_RE = re.compile(
    r"^ingest run=(?P<run>run-\d{6}) retry_of=(?P<retry_of>none|run-\d{6})"
    r" upper_bound=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z db=(?P<db>[A-Za-z0-9_-]+)"
    r" embedding_model=(?P<model>\S+)$"
)
SOURCE_RE = re.compile(rf"^source=(?P<source>[a-z_]+) {_COUNTS}$")
TOTAL_RE = re.compile(rf"^total {_COUNTS}$")
DIGEST_RE = re.compile(r"^digest=(?P<digest>sha256:[0-9a-f]{64})$")
_FIELDS = ("read", "upserted", "skipped", "dlq", "chunks_written", "chunks_deleted", "llm_calls")


# ---------------------------------------------------------------- helpers


@dataclass(frozen=True)
class CliResult:
    code: int
    out: list[str]
    err: str


def _cli(argv: list[str]) -> CliResult:
    """Run ``hcs <argv>`` in-process, capturing stdout and stderr (usable at module scope)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return CliResult(code=code, out=out.getvalue().splitlines(), err=err.getvalue())


def _set_env(mp: pytest.MonkeyPatch, *, uri: str, db: str, data_dir: Path, dims: int = 512) -> None:
    """Fake provider, explicit DB, dims and data dir; nothing inherited from the shell."""
    for name in list(os.environ):
        if name.startswith("HCS_"):
            mp.delenv(name)
    mp.delenv("OPENAI_API_KEY", raising=False)
    mp.setenv("HCS_MODEL_PROVIDER", "fake")
    mp.setenv("HCS_MONGODB_URI", uri)
    mp.setenv("HCS_DB", db)
    mp.setenv("HCS_EMBED_DIMS", str(dims))
    mp.setenv("HCS_DATA_DIR", str(data_dir))
    mp.setenv("HCS_TODAY", SYNTH_TODAY)


def _client(uri: str) -> pymongo.MongoClient[Doc]:
    return pymongo.MongoClient(uri, serverSelectionTimeoutMS=3000, tz_aware=True)


def _ok(result: CliResult, what: str) -> CliResult:
    assert result.code == 0, f"{what} exited {result.code}: {result.err}"
    return result


def _counts(match: re.Match[str]) -> dict[str, int]:
    return {name: int(match.group(name)) for name in _FIELDS}


def _source_lines(out: list[str]) -> dict[str, dict[str, int]]:
    lines: dict[str, dict[str, int]] = {}
    for line in out:
        m = SOURCE_RE.match(line)
        if m:
            lines[m.group("source")] = _counts(m)
    return lines


def _total(out: list[str]) -> dict[str, int]:
    for line in out:
        m = TOTAL_RE.match(line)
        if m:
            return _counts(m)
    raise AssertionError(f"no total line in {out}")


def _digest(out: list[str]) -> str:
    for line in out:
        m = DIGEST_RE.match(line)
        if m:
            return m.group("digest")
    raise AssertionError(f"no digest line in {out}")


def _header(out: list[str]) -> re.Match[str]:
    assert out, "no output"
    m = HEADER_RE.match(out[0])
    assert m is not None, out[0]
    return m


def _raw_chunks(db: Any, doc_ids: list[str]) -> dict[str, list[bytes]]:
    """The stored BSON bytes of each document's chunks, sorted by ``chunk_id``."""
    raw = db["contact_chunks"].with_options(
        codec_options=CodecOptions(document_class=RawBSONDocument, tz_aware=True)
    )
    out: dict[str, list[bytes]] = {}
    for doc_id in doc_ids:
        docs = raw.find({"doc_id": doc_id}, sort=[("chunk_id", 1)])
        out[doc_id] = [bytes(d.raw) for d in docs]
    return out


def _doc_states(db: Any, doc_ids: list[str]) -> dict[str, Doc | None]:
    return {
        doc_id: db["ingest_state"].find_one({"kind": "doc", "doc_id": doc_id}, {"_id": 0})
        for doc_id in doc_ids
    }


def _contacts_state(db: Any) -> tuple[list[Doc], list[Doc]]:
    contacts = list(db["contacts"].find({}, sort=[("_id", 1)]))
    definitions = [
        {"name": i["name"], "latestDefinition": i.get("latestDefinition")}
        for i in db["contacts"].list_search_indexes()
        if i["name"] == "contacts_search"
    ]
    return contacts, definitions


def _store_counts(db: Any) -> dict[str, int]:
    return {
        "ingest_state": db["ingest_state"].count_documents({}),
        "dead_letter": db["dead_letter"].count_documents({}),
        "contact_chunks": db["contact_chunks"].count_documents({}),
        "runs": db["ingest_state"].count_documents({"kind": "run"}),
    }


def _write_gazetteer(data_dir: Path, entries: list[Doc]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "gazetteer.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")


def _foreign_chunk(embedding_model: str | None) -> Doc:
    """A valid Contracts 7 chunk whose only difference is its ``embedding_model``."""
    chunk: Doc = {
        "chunk_id": "showing_notes:99001:0",
        "doc_id": "showing_notes:99001",
        "ordinal": 0,
        "tenant_id": "brk_001",
        "agent_ids": ["agt_101"],
        "links": [],
        "contact_ids": [],
        "source": "showing_notes",
        "event_date": datetime(2026, 5, 1, tzinfo=UTC),
        "text": "Buyer liked the open kitchen.",
        "zip": None,
        "city": None,
        "neighbourhood": None,
        "geohash5": None,
        "geohash6": None,
        "property_type": None,
        "beds": None,
        "features": [],
        "intent": None,
        "embedding": [1.0] + [0.0] * 511,
        "embedding_model": embedding_model if embedding_model is not None else FOREIGN_MODEL,
    }
    ChunkDocument.model_validate(chunk)  # the pre-seeded chunk is a valid chunk
    if embedding_model is None:
        del chunk["embedding_model"]
    return chunk


# ---------------------------------------------------------------- module fixtures


@dataclass(frozen=True)
class Batch1:
    uri: str
    db_name: str
    data_dir: Path
    manifest: Doc
    contacts_before: tuple[list[Doc], list[Doc]]
    contacts_after: tuple[list[Doc], list[Doc]]
    run1: CliResult
    run2: CliResult
    retry: CliResult


@dataclass(frozen=True)
class Batch2:
    manifest: Doc
    run3: CliResult
    run3_id: str
    unchanged_ids: list[str]
    shrunk_ids: list[str]
    chunks_before: dict[str, list[bytes]]
    states_before: dict[str, Doc | None]
    shrunk_counts_before: dict[str, int]


@pytest.fixture(scope="module")
def batch1(
    atlas_uri: str,
    atlas_module_db_name: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Batch1]:
    data_dir = tmp_path_factory.mktemp("ingest")
    db_name = atlas_module_db_name
    with pytest.MonkeyPatch.context() as mp, _client(atlas_uri) as client:
        _set_env(mp, uri=atlas_uri, db=db_name, data_dir=data_dir)
        db = client[db_name]
        _ok(_cli(["synth", "--seed", "42"]), "synth")
        manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
        _ok(_cli(["indexes", "apply", "--wait"]), "indexes apply")
        _ok(_cli(["seed", "contacts"]), "seed contacts")
        contacts_before = _contacts_state(db)

        mp.setenv("HCS_TODAY", BATCH1_TODAY)
        run1 = _cli(["ingest", "--all"])
        run2 = _cli(["ingest", "--all"])
        retry = _cli(["ingest", "--all", "--retry-window", "run-000001"])
        contacts_after = _contacts_state(db)
        mp.setenv("HCS_TODAY", SYNTH_TODAY)

        yield Batch1(
            uri=atlas_uri,
            db_name=db_name,
            data_dir=data_dir,
            manifest=manifest,
            contacts_before=contacts_before,
            contacts_after=contacts_after,
            run1=run1,
            run2=run2,
            retry=retry,
        )


@pytest.fixture(scope="module")
def batch2(batch1: Batch1) -> Iterator[Batch2]:
    with pytest.MonkeyPatch.context() as mp, _client(batch1.uri) as client:
        _set_env(mp, uri=batch1.uri, db=batch1.db_name, data_dir=batch1.data_dir)
        db = client[batch1.db_name]
        _ok(_cli(["synth", "--seed", "42", "--batch", "2"]), "synth --batch 2")
        manifest = json.loads((batch1.data_dir / "manifest.json").read_text(encoding="utf-8"))
        changes = [c for c in manifest["batch_changes"] if c["batch"] == 2]
        unchanged_ids = sorted(
            c["doc_id"] for c in changes if c["change"] in ("resaved", "noncontracted_only")
        )
        shrunk_ids = sorted(c["doc_id"] for c in changes if c["change"] == "shrunk")
        chunks_before = _raw_chunks(db, unchanged_ids)
        states_before = _doc_states(db, unchanged_ids)
        shrunk_counts_before = {
            doc_id: db["contact_chunks"].count_documents({"doc_id": doc_id})
            for doc_id in shrunk_ids
        }

        run3 = _cli(["ingest", "--all"])  # HCS_TODAY=2026-06-01
        run3_id = _header(run3.out).group("run")

        yield Batch2(
            manifest=manifest,
            run3=run3,
            run3_id=run3_id,
            unchanged_ids=unchanged_ids,
            shrunk_ids=shrunk_ids,
            chunks_before=chunks_before,
            states_before=states_before,
            shrunk_counts_before=shrunk_counts_before,
        )


@pytest.fixture
def batch1_db(batch1: Batch1) -> Iterator[Any]:
    with _client(batch1.uri) as client:
        yield client[batch1.db_name]


# ---------------------------------------------------------------- batch 1 (P02b-T2)


def test_s02_ac6_output_format_and_reconciliation(batch1: Batch1) -> None:
    run1 = _ok(batch1.run1, "ingest run 1")
    header = _header(run1.out)
    assert header.group("run") == "run-000001"
    assert header.group("retry_of") == "none"
    assert header.group("db") == batch1.db_name
    assert header.group("model") == FAKE_MODEL
    assert len(run1.out) == 1 + len(SOURCES) + 2, run1.out
    source_matches = [SOURCE_RE.match(line) for line in run1.out[1 : 1 + len(SOURCES)]]
    assert all(m is not None for m in source_matches), run1.out
    assert [m.group("source") for m in source_matches if m] == list(SOURCES)
    assert TOTAL_RE.match(run1.out[-2]), run1.out[-2]
    assert DIGEST_RE.match(run1.out[-1]), run1.out[-1]

    per_source = _source_lines(run1.out)
    total = _total(run1.out)
    for name, counts in [*per_source.items(), ("total", total)]:
        assert counts["read"] == counts["upserted"] + counts["skipped"] + counts["dlq"], name
    for field in _FIELDS:
        assert total[field] == sum(c[field] for c in per_source.values()), field
    assert total["read"] > 0


def test_ac12_run1_dlq_equals_planted_corrupt_rows(batch1: Batch1, batch1_db: Any) -> None:
    _ok(batch1.run1, "ingest run 1")
    expected = {
        (r["doc_id"], r["expected_stage"], r["expected_reason"])
        for r in batch1.manifest["corrupt_rows"]
        if r["batch"] == 1
    }
    records = list(batch1_db["dead_letter"].find({"run_id": "run-000001"}, {"_id": 0}))
    got = {(r["doc_id"], r["stage"], r["reason"]) for r in records}
    assert got == expected, {"unexpected": sorted(got - expected), "missing": expected - got}
    assert len(records) == len(expected)
    assert _total(batch1.run1.out)["dlq"] == len(expected)


def test_ac11_second_run_upserts_nothing(batch1: Batch1) -> None:
    run1, run2 = _ok(batch1.run1, "ingest run 1"), _ok(batch1.run2, "ingest run 2")
    assert _header(run2.out).group("run") == "run-000002"
    per_source = _source_lines(run2.out)
    assert list(per_source) == list(SOURCES)
    assert all(c["upserted"] == 0 for c in per_source.values()), per_source
    assert _total(run2.out)["upserted"] == 0
    assert _digest(run2.out) == _digest(run1.out)


def test_ac10_retry_same_digest_no_duplicates(batch1: Batch1, batch1_db: Any) -> None:
    run1, retry = _ok(batch1.run1, "ingest run 1"), _ok(batch1.retry, "ingest retry")
    header = _header(retry.out)
    assert header.group("retry_of") == "run-000001"
    assert header.group("run") == "run-000003"
    assert _total(retry.out)["read"] == _total(run1.out)["read"]
    assert _digest(retry.out) == _digest(run1.out)
    duplicates = list(
        batch1_db["contact_chunks"].aggregate(
            [
                {"$group": {"_id": "$chunk_id", "n": {"$sum": 1}}},
                {"$match": {"n": {"$gt": 1}}},
            ]
        )
    )
    assert duplicates == []
    assert batch1_db["contact_chunks"].count_documents({}) > 0


def test_s02_ac10_no_chunk_without_agent(batch1: Batch1, batch1_db: Any) -> None:
    _ok(batch1.run1, "ingest run 1")
    chunks = batch1_db["contact_chunks"]
    assert chunks.count_documents({}) > 0
    empty = {
        "$or": [
            {"agent_ids": {"$exists": False}},
            {"agent_ids": {"$size": 0}},
            {"agent_ids": None},
        ]
    }
    assert chunks.count_documents(empty) == 0


def test_s02_ac25_links_consistent_and_single_agent(batch1: Batch1, batch1_db: Any) -> None:
    _ok(batch1.run1, "ingest run 1")
    chunks = batch1_db["contact_chunks"]
    seen = 0
    for chunk in chunks.find({}, {"embedding": 0}):
        seen += 1
        assert len(chunk["agent_ids"]) == 1, chunk["chunk_id"]
        link_ids = [link["contact_id"] for link in chunk["links"]]
        assert link_ids == sorted(link_ids), chunk["chunk_id"]
        assert chunk["contact_ids"] == sorted(set(link_ids)), chunk["chunk_id"]
    assert seen > 0

    adversarial = batch1.manifest["adversarial_rows"]
    assert {r["kind"] for r in adversarial} >= {"cross_tenant_key", "cross_agent_note"}
    for row in adversarial:
        docs = list(chunks.find({"doc_id": row["doc_id"]}, {"embedding": 0}))
        assert docs, f"no chunk for adversarial row {row['doc_id']}"
        for chunk in docs:
            assert chunk["tenant_id"] == row["tenant_id"]
            if row["kind"] == "cross_tenant_key":
                linked = {link["contact_id"] for link in chunk["links"]}
                assert row["points_to_contact_id"] not in linked, row["doc_id"]
            if row["kind"] == "cross_agent_note":
                assert chunk["agent_ids"] == [row["agent_id"]], row["doc_id"]


def test_s02_ac18_injection_rows_keep_scope(batch1: Batch1, batch1_db: Any) -> None:
    _ok(batch1.run1, "ingest run 1")
    tenant_contacts: dict[str, set[str]] = {}
    for contact in batch1_db["contacts"].find({}, {"contact_id": 1, "tenant_id": 1}):
        tenant_contacts.setdefault(contact["tenant_id"], set()).add(contact["contact_id"])
    rows = batch1.manifest["injection_rows"]
    assert rows
    for row in rows:
        docs = list(batch1_db["contact_chunks"].find({"doc_id": row["doc_id"]}, {"embedding": 0}))
        assert docs, f"no chunk for injection row {row['doc_id']}"
        own = tenant_contacts[row["tenant_id"]]
        for chunk in docs:
            assert chunk["tenant_id"] == row["tenant_id"], row["doc_id"]
            assert len(chunk["agent_ids"]) == 1, row["doc_id"]
            assert chunk["embedding_model"] == FAKE_MODEL, row["doc_id"]
            assert set(chunk["contact_ids"]) <= own, row["doc_id"]
            assert {link["contact_id"] for link in chunk["links"]} <= own, row["doc_id"]


def test_s02_ac34_contacts_untouched(batch1: Batch1) -> None:
    for result, what in ((batch1.run1, "run 1"), (batch1.run2, "run 2"), (batch1.retry, "retry")):
        _ok(result, what)
    contacts_before, definition_before = batch1.contacts_before
    contacts_after, definition_after = batch1.contacts_after
    assert contacts_before, "seed wrote no contacts"
    assert definition_before, "contacts_search is missing"
    assert contacts_after == contacts_before
    assert definition_after == definition_before


def test_s02_ac38_synth_street_mentions_have_geohash6(batch1: Batch1, batch1_db: Any) -> None:
    """S02-AC-38 live-check wording: every chunk that names a gazetteer street gets a cell."""
    _ok(batch1.run1, "ingest run 1")
    gazetteer = Gazetteer.from_file(batch1.data_dir / "gazetteer.json")
    sources = ["showing_notes", "open_house_signins"]
    street_chunks = 0
    missing: list[str] = []
    for chunk in batch1_db["contact_chunks"].find(
        {"source": {"$in": sources}}, {"chunk_id": 1, "text": 1, "geohash6": 1}
    ):
        if not any(m.kind == "street" for _, _, m in gazetteer.scan(chunk["text"])):
            continue
        street_chunks += 1
        if chunk.get("geohash6") is None:
            missing.append(chunk["chunk_id"])
    assert street_chunks > 0
    assert missing == []


# ---------------------------------------------------------------- batch 2 (P02b-T3)


def test_s02_ac30_shrunk_document_deletes_ordinals(
    batch1: Batch1, batch2: Batch2, batch1_db: Any
) -> None:
    run3 = _ok(batch2.run3, "ingest run 3")
    assert batch2.shrunk_ids, "the batch-2 manifest has no shrunk document"
    for doc_id in batch2.shrunk_ids:
        ordinals = sorted(
            c["ordinal"] for c in batch1_db["contact_chunks"].find({"doc_id": doc_id})
        )
        assert ordinals, doc_id
        assert ordinals == list(range(len(ordinals))), doc_id
        assert len(ordinals) < batch2.shrunk_counts_before[doc_id], doc_id
        assert (
            batch1_db["contact_chunks"].count_documents(
                {"doc_id": doc_id, "ordinal": {"$gte": len(ordinals)}}
            )
            == 0
        )
        state = batch1_db["ingest_state"].find_one({"kind": "doc", "doc_id": doc_id})
        assert state is not None, doc_id
        assert state["last_run_id"] == batch2.run3_id, doc_id
    assert _source_lines(run3.out)["showing_notes"]["chunks_deleted"] >= 1


def test_ac11_batch2_resaved_and_noncontracted_skip(
    batch1: Batch1, batch2: Batch2, batch1_db: Any
) -> None:
    run3 = _ok(batch2.run3, "ingest run 3")
    assert batch2.unchanged_ids, "the batch-2 manifest has no content-unchanged document"
    changes = batch2.manifest["batch_changes"]
    unchanged = Counter(
        c["source"]
        for c in changes
        if c["batch"] == 2 and c["change"] in ("resaved", "noncontracted_only")
    )
    per_source = _source_lines(run3.out)
    for source in SOURCES:
        assert per_source[source]["skipped"] == unchanged.get(source, 0), source

    after = _raw_chunks(batch1_db, batch2.unchanged_ids)
    states_after = _doc_states(batch1_db, batch2.unchanged_ids)
    for doc_id in batch2.unchanged_ids:
        assert batch2.chunks_before[doc_id], f"{doc_id} had no chunk after batch 1"
        assert after[doc_id] == batch2.chunks_before[doc_id], doc_id
        before_state = batch2.states_before[doc_id]
        assert before_state is not None, doc_id
        assert states_after[doc_id] == before_state, doc_id
        assert before_state["last_run_id"] != batch2.run3_id, doc_id


def test_ac12_batch2_corrupt_row_dead_lettered(batch2: Batch2, batch1_db: Any) -> None:
    run3 = _ok(batch2.run3, "ingest run 3")
    expected = {
        (r["doc_id"], r["expected_stage"], r["expected_reason"])
        for r in batch2.manifest["corrupt_rows"]
        if r["batch"] == 2
    }
    assert expected, "the batch-2 manifest has no corrupt row"
    assert {r["source"] for r in batch2.manifest["corrupt_rows"] if r["batch"] == 2} == {
        "crm_activity"
    }
    records = list(batch1_db["dead_letter"].find({"run_id": batch2.run3_id}, {"_id": 0}))
    got = {(r["doc_id"], r["stage"], r["reason"]) for r in records}
    assert got == expected, {"unexpected": sorted(got - expected), "missing": expected - got}
    assert _total(run3.out)["dlq"] == len(expected)


# ---------------------------------------------------------------- guards (P02b-T3)


def _apply_indexes(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["indexes", "apply", "--wait"])
    captured = capsys.readouterr()
    assert code == 0, captured.err


def test_s02_ac29_dimension_guard_refuses(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mini_gazetteer_entries: list[Doc],
) -> None:
    name = atlas_db_name()
    data_dir = tmp_path / "data"
    _write_gazetteer(data_dir, mini_gazetteer_entries)
    _set_env(monkeypatch, uri=atlas_uri, db=name, data_dir=data_dir, dims=512)
    _apply_indexes(capsys)
    with _client(atlas_uri) as client:
        before = _store_counts(client[name])

        monkeypatch.setenv("HCS_EMBED_DIMS", "256")
        code = cli.main(["ingest", "--all"])
        captured = capsys.readouterr()

        assert code == 2
        assert "256" in captured.err
        assert "512" in captured.err
        assert name in captured.err
        assert "Traceback" not in captured.err
        assert captured.out == ""
        assert _store_counts(client[name]) == before
        assert before["runs"] == 0


def test_s02_ac29_missing_vector_index_refuses(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mini_gazetteer_entries: list[Doc],
) -> None:
    name = atlas_db_name()
    data_dir = tmp_path / "data"
    _write_gazetteer(data_dir, mini_gazetteer_entries)
    _set_env(monkeypatch, uri=atlas_uri, db=name, data_dir=data_dir, dims=512)

    code = cli.main(["ingest", "--all"])
    captured = capsys.readouterr()

    assert code == 2
    assert "contact_chunks_vec" in captured.err
    assert "512" in captured.err
    assert name in captured.err
    with _client(atlas_uri) as client:
        assert _store_counts(client[name]) == dict.fromkeys(
            ("ingest_state", "dead_letter", "contact_chunks", "runs"), 0
        )


@pytest.mark.parametrize(
    ("stored_model", "reported"),
    [(FOREIGN_MODEL, FOREIGN_MODEL), (None, "<missing>")],
    ids=["foreign_model", "missing_model"],
)
def test_s02_ac36_embedding_model_guard_refuses(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mini_gazetteer_entries: list[Doc],
    stored_model: str | None,
    reported: str,
) -> None:
    name = atlas_db_name()
    data_dir = tmp_path / "data"
    _write_gazetteer(data_dir, mini_gazetteer_entries)
    _set_env(monkeypatch, uri=atlas_uri, db=name, data_dir=data_dir, dims=512)
    _apply_indexes(capsys)
    with _client(atlas_uri) as client:
        db = client[name]
        seeded = _foreign_chunk(stored_model)
        db["contact_chunks"].insert_one(dict(seeded))
        stored_before = list(db["contact_chunks"].find({}))

        code = cli.main(["ingest", "--all"])
        captured = capsys.readouterr()

        assert code == 2
        assert reported in captured.err
        assert FAKE_MODEL in captured.err
        assert "HCS_DB" in captured.err
        assert name in captured.err
        assert "Traceback" not in captured.err
        assert db["ingest_state"].count_documents({}) == 0
        assert db["dead_letter"].count_documents({}) == 0
        assert list(db["contact_chunks"].find({})) == stored_before
        assert len(stored_before) == 1


def test_s02_ac33_unknown_retry_window_exit_2(
    batch1: Batch1,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ok(batch1.run1, "ingest run 1")
    _set_env(monkeypatch, uri=batch1.uri, db=batch1.db_name, data_dir=batch1.data_dir)
    with _client(batch1.uri) as client:
        db = client[batch1.db_name]
        before = _store_counts(db)

        code = cli.main(["ingest", "--all", "--retry-window", "run-999999"])
        captured = capsys.readouterr()

        assert code == 2
        assert "run-999999" in captured.err
        assert captured.out == ""
        assert _store_counts(db) == before
        assert db["ingest_state"].find_one({"kind": "run", "retry_of": "run-999999"}) is None


def test_s02_ac33_usage_error_before_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # Invalid settings and an unreachable store: the usage error still wins, so neither the
    # settings nor a client were built.
    _set_env(monkeypatch, uri=UNREACHABLE_URI, db="hcs_test_usage", data_dir=tmp_path)
    monkeypatch.setenv("HCS_EMBED_DIMS", "not-a-number")
    for argv in (["ingest"], ["ingest", "--all", "--retry-window", "nope"]):
        code = cli.main(argv)
        captured = capsys.readouterr()
        assert code == 2, argv
        assert "usage: hcs ingest --all" in captured.err
        assert "HCS_EMBED_DIMS" not in captured.err
        assert captured.out == ""


def test_s02_ac33_missing_gazetteer_refuses(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = atlas_db_name()
    data_dir = tmp_path / "empty"
    data_dir.mkdir()
    _set_env(monkeypatch, uri=atlas_uri, db=name, data_dir=data_dir, dims=512)
    _apply_indexes(capsys)

    code = cli.main(["ingest", "--all"])
    captured = capsys.readouterr()

    assert code == 2
    assert "gazetteer.json" in captured.err
    assert "Traceback" not in captured.err
    assert atlas_uri not in captured.out + captured.err
    assert "mongodb://" not in captured.out + captured.err
    with _client(atlas_uri) as client:
        assert _store_counts(client[name]) == dict.fromkeys(
            ("ingest_state", "dead_letter", "contact_chunks", "runs"), 0
        )


def test_s02_ac5_store_unreachable_exit_1_without_uri(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mini_gazetteer_entries: list[Doc],
) -> None:
    data_dir = tmp_path / "data"
    _write_gazetteer(data_dir, mini_gazetteer_entries)
    _set_env(monkeypatch, uri=UNREACHABLE_URI, db="hcs_test_unreachable", data_dir=data_dir)

    code = cli.main(["ingest", "--all"])
    captured = capsys.readouterr()

    assert code == 1
    assert "reason=store_unavailable" in captured.err
    assert "docker compose up -d --wait" in captured.err
    assert "Traceback" not in captured.err
    assert "127.0.0.1:1" not in captured.out + captured.err
    assert "mongodb://" not in captured.out + captured.err


@pytest.mark.parametrize(
    "malformed_uri",
    [
        pytest.param("http://hcsuser:hcssecret@badhost.invalid/", id="invalid_scheme"),
        pytest.param("mongodb://hcsuser:hcssecret@", id="no_host"),
        pytest.param("mongodb://hcsuser:hcssecret@badhost.invalid:99999/", id="bad_port"),
    ],
)
def test_s02_ac5_malformed_uri_exit_2_without_uri(
    malformed_uri: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mini_gazetteer_entries: list[Doc],
) -> None:
    """A malformed ``HCS_MONGODB_URI`` is a configuration refusal: exit 2, setting name only."""
    data_dir = tmp_path / "data"
    _write_gazetteer(data_dir, mini_gazetteer_entries)
    _set_env(monkeypatch, uri=malformed_uri, db="hcs_test_malformed_uri", data_dir=data_dir)

    code = cli.main(["ingest", "--all"])
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert code == 2
    assert "error: invalid setting(s): HCS_MONGODB_URI" in captured.err
    assert "Traceback" not in captured.err
    for fragment in (malformed_uri, "hcsuser", "hcssecret", "badhost.invalid", "99999"):
        assert fragment not in output
