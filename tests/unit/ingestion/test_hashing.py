"""P02a-T2: content hash (Contracts 3) and chunk-set digest (Contracts 10)."""

import hashlib
import re
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from contact_search.domain.hashing import canonical_json, chunk_set_digest, content_hash
from contact_search.domain.models import (
    CanonicalDocument,
    ChunkDocument,
    ContactKeys,
    ContactLink,
    DocAttrs,
)


def _doc(**over: object) -> CanonicalDocument:
    base: dict[str, object] = {
        "doc_id": "showing_notes:1",
        "tenant_id": "brk_001",
        "source": "showing_notes",
        "text": "Met the couple at 14 Lakeview Drive.",
        "attrs": DocAttrs(agent_id="agt_101"),
        "contact_keys": ContactKeys(contact_id="c_10042"),
        "event_date": date(2026, 4, 18),
        "updated_at": datetime(2026, 4, 18, 16, 2, 11, tzinfo=UTC),
    }
    base.update(over)
    return CanonicalDocument.model_validate(base)


def _chunk(chunk_id: str, ordinal: int = 0, **over: object) -> ChunkDocument:
    base: dict[str, object] = {
        "chunk_id": chunk_id,
        "doc_id": chunk_id.rsplit(":", 1)[0],
        "ordinal": ordinal,
        "tenant_id": "brk_001",
        "agent_ids": ("agt_101",),
        "links": (ContactLink(contact_id="c_10042", confidence=0.9412, method="name_geohash6"),),
        "contact_ids": ("c_10042",),
        "source": "showing_notes",
        "event_date": datetime(2026, 4, 18, tzinfo=UTC),
        "text": "chunk text",
        "embedding": (0.1, -0.25, 1 / 3),
        "embedding_model": "hashing-v1@512",
    }
    base.update(over)
    return ChunkDocument.model_validate(base)


def test_canonical_json_is_compact_sorted_utf8() -> None:
    out = canonical_json(
        {
            "b": 1,
            "a": "ü",
            "d": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC).replace(tzinfo=None),
            "e": date(2026, 1, 2),
        }
    )
    assert out == '{"a":"ü","b":1,"d":"2026-01-02T03:04:05Z","e":"2026-01-02"}'.encode()
    with pytest.raises(ValueError, match="JSON compliant"):
        canonical_json({"x": float("nan")})


def test_s02_ac11_updated_at_excluded_from_hash() -> None:
    base = _doc()
    resaved = _doc(updated_at=datetime(2026, 5, 30, 9, 0, tzinfo=UTC))
    assert content_hash(base) == content_hash(resaved)
    assert re.fullmatch(r"[0-9a-f]{64}", content_hash(base))
    changed = [
        _doc(text="Met the couple at 16 Lakeview Drive."),
        _doc(tenant_id="brk_002"),
        _doc(attrs=DocAttrs(agent_id="agt_102")),
        _doc(contact_keys=ContactKeys(contact_id="c_10043")),
        _doc(contact_keys=ContactKeys(contact_id="c_10042", emails=("a@b.example",))),
    ]
    for doc in changed:
        assert content_hash(doc) != content_hash(base)


def test_s02_ac11_hash_is_sha256_of_canonical_json() -> None:
    doc = _doc()
    payload = doc.model_dump(mode="json", exclude={"updated_at"})
    assert content_hash(doc) == hashlib.sha256(canonical_json(payload)).hexdigest()


def test_s02_ac7_digest_order_and_id_independent() -> None:
    a, b, c = _chunk("showing_notes:1:0"), _chunk("showing_notes:1:1", 1), _chunk("email_log:9:0")
    forward = chunk_set_digest([a, b, c])
    assert forward == chunk_set_digest([c, a, b])
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", forward)

    # A typed chunk and its python dump give the same digest; _id is ignored.
    dumps = [x.model_dump(mode="python") for x in (a, b, c)]
    assert chunk_set_digest(dumps) == forward
    with_ids = [{**d, "_id": f"oid{i}"} for i, d in enumerate(dumps)]
    assert chunk_set_digest(with_ids) == forward

    # Mongo returns naive UTC datetimes and lists, not tuples.
    naive = [
        {
            **d,
            "event_date": d["event_date"].replace(tzinfo=None),
            "agent_ids": list(d["agent_ids"]),
            "embedding": list(d["embedding"]),
        }
        for d in dumps
    ]
    assert chunk_set_digest(naive) == forward

    # A non-UTC aware datetime for the same instant serialises the same way.
    shifted = [
        {**d, "event_date": d["event_date"].astimezone(timezone(timedelta(hours=2)))} for d in dumps
    ]
    assert chunk_set_digest(shifted) == forward

    # Content changes change the digest.
    assert chunk_set_digest([a, b]) != forward
    assert chunk_set_digest([a, b, _chunk("email_log:9:0", text="other")]) != forward


def test_s02_ac7_digest_line_format() -> None:
    a = _chunk("showing_notes:1:0")
    expected = hashlib.sha256(canonical_json(a.model_dump(mode="python")) + b"\n").hexdigest()
    assert chunk_set_digest([a]) == "sha256:" + expected
    assert chunk_set_digest([]) == "sha256:" + hashlib.sha256(b"").hexdigest()
