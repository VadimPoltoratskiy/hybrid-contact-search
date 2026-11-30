"""SPEC-03 T6 against atlas-local: ``hcs indexes apply|wait`` and ``hcs seed contacts``."""

import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pymongo
import pytest

from contact_search.adapters.fake_models import hashing_embed
from contact_search.adapters.mongo import indexes
from contact_search.bootstrap.indexes import amain, main
from contact_search.config import Settings

pytestmark = pytest.mark.integration

UNREACHABLE = "mongodb://127.0.0.1:1/?directConnection=true"
READY_RE = re.compile(
    r"^(contacts\.contacts_search|contact_chunks\.contact_chunks_vec): "
    r"queryable \(READY\) after \d+(\.\d+)?s$"
)
TOTAL_RE = re.compile(r"^seed contacts: read=\d+ upserted=\d+ rejected=\d+ deleted=\d+$")


def _settings(uri: str, db: str, data_dir: Path, **overrides: Any) -> Settings:
    return Settings(_env_file=None, mongodb_uri=uri, db=db, data_dir=data_dir, **overrides)


def _sync_client(uri: str) -> pymongo.MongoClient[dict[str, Any]]:
    return pymongo.MongoClient(uri, serverSelectionTimeoutMS=3000, tz_aware=True)


def _contacts_file(data_dir: Path, rows: list[dict[str, Any] | str]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r) for r in rows]
    (data_dir / "contacts.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _row(contact_id: str, tenant: str, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "contact_id": contact_id,
        "tenant_id": tenant,
        "agent_ids": ["agt_101"],
        "first_name": "Dana",
        "last_name": f"Pedersen{contact_id}",
        "email": f"{contact_id}@Example.test",
        "address": {"location": {"type": "Point", "coordinates": [-97.81234, 30.31456]}},
    }
    row.update(extra)
    return row


def _out_lines(capsys: pytest.CaptureFixture[str]) -> tuple[list[str], str]:
    captured = capsys.readouterr()
    return captured.out.splitlines(), captured.err


# ---------------------------------------------------------------- S03-AC-3 / S03-AC-4


async def test_s03_ac3_cli_apply_prints_created_in_order(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = atlas_db_name()
    with _sync_client(atlas_uri) as client:
        client.drop_database(name)
    code = await amain(["indexes", "apply"], settings=_settings(atlas_uri, name, tmp_path))
    out, err = _out_lines(capsys)
    assert code == 0, err
    assert out[:2] == [
        "contacts.contacts_search: created",
        "contact_chunks.contact_chunks_vec: created",
    ]


async def test_s03_ac4_cli_second_apply_unchanged(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = _settings(atlas_uri, atlas_db_name(), tmp_path)
    assert await amain(["indexes", "apply"], settings=settings) == 0
    capsys.readouterr()
    assert await amain(["apply"], settings=settings) == 0  # argv without the command word
    out, _err = _out_lines(capsys)
    assert out == [
        "contacts.contacts_search: unchanged",
        "contact_chunks.contact_chunks_vec: unchanged",
    ]


# ---------------------------------------------------------------- S03-AC-26


async def test_s03_ac26_cli_apply_creates_place_indexes(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = atlas_db_name()
    settings = _settings(atlas_uri, name, tmp_path)
    code = await amain(["indexes", "apply"], settings=settings)
    out, err = _out_lines(capsys)
    assert code == 0, err
    assert out[:2] == [
        "contacts.contacts_search: created",
        "contact_chunks.contact_chunks_vec: created",
    ]
    expected = {
        "tenant_geohash6": [("tenant_id", 1), ("geohash6", 1)],
        "tenant_geohash5": [("tenant_id", 1), ("geohash5", 1)],
        "tenant_zip": [("tenant_id", 1), ("zip", 1)],
        "tenant_city": [("tenant_id", 1), ("city", 1)],
    }
    with _sync_client(atlas_uri) as client:
        info = client[name]["contact_chunks"].index_information()
    for index_name, key in expected.items():
        assert info[index_name]["key"] == key, index_name
    assert await amain(["indexes", "apply"], settings=settings) == 0
    out, _err = _out_lines(capsys)
    assert out == [
        "contacts.contacts_search: unchanged",
        "contact_chunks.contact_chunks_vec: unchanged",
    ]
    with _sync_client(atlas_uri) as client:
        assert client[name]["contact_chunks"].index_information() == info


# ---------------------------------------------------------------- S03-AC-6


async def test_s03_ac6_cli_dimension_mismatch_exit_nonzero(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = atlas_db_name()
    assert await amain(["indexes", "apply"], settings=_settings(atlas_uri, name, tmp_path)) == 0
    capsys.readouterr()
    code = await amain(
        ["indexes", "apply"], settings=_settings(atlas_uri, name, tmp_path, embed_dims=256)
    )
    captured = capsys.readouterr()
    assert code != 0
    assert "512" in captured.err
    assert "256" in captured.err
    assert f"HCS_DB={name}" in captured.err
    assert "mongodb://" not in captured.out + captured.err


# ---------------------------------------------------------------- S03-AC-7 / S03-AC-8


async def test_s03_ac7_cli_apply_wait_prints_ready_elapsed(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = await amain(
        ["indexes", "apply", "--wait"], settings=_settings(atlas_uri, atlas_db_name(), tmp_path)
    )
    out, err = _out_lines(capsys)
    assert code == 0, err
    ready = [line for line in out if READY_RE.match(line)]
    assert len(ready) == 2
    assert ready[0].startswith("contacts.contacts_search")
    assert ready[1].startswith("contact_chunks.contact_chunks_vec")


async def test_s03_ac8_cli_not_ready_message(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def not_ready(*args: Any, **kwargs: Any) -> float:
        raise indexes.IndexNotReady("contacts_search", "BUILDING", "msg")

    monkeypatch.setattr(indexes, "wait_ready", not_ready)
    code = await amain(
        ["indexes", "wait"], settings=_settings(atlas_uri, atlas_db_name(), tmp_path)
    )
    captured = capsys.readouterr()
    assert code != 0
    for part in ("contacts_search", "BUILDING", "msg"):
        assert part in captured.err
    assert captured.err.startswith("error: ")


# ---------------------------------------------------------------- S03-AC-9


async def test_s03_ac9_cli_unreachable_hint_without_uri(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    start = time.monotonic()
    code = await amain(
        ["indexes", "apply"], settings=_settings(UNREACHABLE, "hcs_test_unreachable", tmp_path)
    )
    elapsed = time.monotonic() - start
    captured = capsys.readouterr()
    assert code != 0
    assert elapsed < 45
    assert "docker compose up -d --wait" in captured.err
    assert "127.0.0.1:1" not in captured.out + captured.err


async def test_s03_ac9_cli_index_conflict_not_reported_as_unavailable(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = atlas_db_name()
    with _sync_client(atlas_uri) as client:
        client[name]["contacts"].create_index([("email", 1)], name="tenant_email")
    start = time.monotonic()
    code = await amain(["indexes", "apply"], settings=_settings(atlas_uri, name, tmp_path))
    elapsed = time.monotonic() - start
    captured = capsys.readouterr()
    assert code == 1
    assert elapsed < 10
    assert "conflict" in captured.err
    assert "contacts" in captured.err
    assert "docker compose up -d --wait" not in captured.err
    with _sync_client(atlas_uri) as client:
        info = client[name]["contacts"].index_information()
    assert info["tenant_email"]["key"] == [("email", 1)]


async def test_s03_ac9_cli_wait_creates_nothing(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = atlas_db_name()
    monkeypatch.setattr(indexes, "APPLY_WAIT_S", 1)
    code = await amain(["indexes", "wait"], settings=_settings(atlas_uri, name, tmp_path))
    captured = capsys.readouterr()
    assert code == 1
    assert "MISSING" in captured.err
    with _sync_client(atlas_uri) as client:
        assert client[name].list_collection_names() == []


# ---------------------------------------------------------------- S03-AC-10


async def test_s03_ac10_cli_wait_prints_per_tenant_lines(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = atlas_db_name()
    settings = _settings(atlas_uri, name, tmp_path)
    _contacts_file(tmp_path, [_row("c1", "brk_001"), _row("c2", "brk_001"), _row("c3", "brk_002")])
    assert await amain(["indexes", "apply", "--wait"], settings=settings) == 0
    assert await amain(["seed", "contacts"], settings=settings) == 0
    day = datetime(2026, 4, 1, tzinfo=UTC)
    with _sync_client(atlas_uri) as client:
        client[name]["contact_chunks"].insert_many(
            [
                {
                    "chunk_id": f"d{i}:0",
                    "doc_id": f"d{i}",
                    "ordinal": 0,
                    "tenant_id": "brk_001",
                    "agent_ids": ["agt_101"],
                    "event_date": day,
                    "text": f"chunk {i}",
                    "embedding": hashing_embed(f"chunk {i}", 512),
                    "embedding_model": "hashing-v1@512",
                }
                for i in range(3)
            ]
        )
    capsys.readouterr()
    code = await amain(["indexes", "wait"], settings=settings)
    out, err = _out_lines(capsys)
    assert code == 0, err
    assert len([line for line in out if READY_RE.match(line)]) == 2
    searchable = [line for line in out if "searchable" in line]
    assert searchable == [
        "contacts.contacts_search: tenant=brk_001 searchable 2/2",
        "contacts.contacts_search: tenant=brk_002 searchable 1/1",
        "contact_chunks.contact_chunks_vec: tenant=brk_001 searchable 3/3",
        "contact_chunks.contact_chunks_vec: tenant=brk_002 searchable 0/0",
    ]


# ---------------------------------------------------------------- S03-AC-13 / S03-AC-16


async def test_s03_ac13_cli_seed_output_and_missing_source(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = atlas_db_name()
    data = tmp_path / "data"
    _contacts_file(
        data,
        [
            _row("c1", "brk_002"),
            _row("c2", "brk_001"),
            _row("c3", "brk_001", agent_ids=[]),
            _row("c4", "brk_002", address={"location": {"type": "Point", "coordinates": [0, 91]}}),
        ],
    )
    code = await amain(["seed", "contacts"], settings=_settings(atlas_uri, name, data))
    out, err = _out_lines(capsys)
    assert code == 0, err
    assert TOTAL_RE.match(out[0])
    assert out[0] == "seed contacts: read=4 upserted=2 rejected=2 deleted=0"
    assert out[1:3] == [
        "  tenant=brk_001 read=2 upserted=1 rejected=1 deleted=0",
        "  tenant=brk_002 read=2 upserted=1 rejected=1 deleted=0",
    ]
    assert out[3] == "  rejected: missing agent_id=1 bad coordinates=1"
    assert "Pedersen" not in "\n".join(out) + err

    empty = tmp_path / "empty"
    empty.mkdir()
    code = await amain(["contacts"], settings=_settings(atlas_uri, name, empty))
    captured = capsys.readouterr()
    assert code != 0
    assert captured.err.startswith("error: ")


async def test_s03_ac16_cli_seed_exit_zero_with_rejects(
    atlas_uri: str,
    atlas_db_name: Callable[[], str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _contacts_file(tmp_path, [_row("c1", "brk_001"), _row("c2", "brk_001", first_name=5)])
    code = await amain(
        ["seed", "contacts"], settings=_settings(atlas_uri, atlas_db_name(), tmp_path)
    )
    out, _err = _out_lines(capsys)
    assert code == 0
    assert out[-1] == "  rejected: wrong type=1"


# ---------------------------------------------------------------- argv and the sync wrapper


def test_s03_ac3_cli_main_wrapper_usage_errors(capsys: pytest.CaptureFixture[str]) -> None:
    """``main`` runs ``amain`` through ``asyncio.run``; usage errors exit 2 before any I/O."""
    assert main(["indexes", "bogus"]) == 2
    assert main(["seed", "apply"]) == 2
    assert main(["indexes", "apply", "--bogus"]) == 2
    assert main(["indexes", "--help"]) == 0
    captured = capsys.readouterr()
    assert "usage" in captured.out + captured.err
