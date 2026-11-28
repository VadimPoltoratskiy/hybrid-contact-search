"""S00-AC-14: shared domain models are frozen, closed and validated."""

from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from contact_search.domain import models as m
from contact_search.domain.geohash import encode

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
MIDNIGHT = datetime(2026, 4, 18, tzinfo=UTC)


def _chunk(**overrides: Any) -> m.ChunkDocument:
    base: dict[str, Any] = {
        "chunk_id": "showing_notes:1:0",
        "doc_id": "showing_notes:1",
        "ordinal": 0,
        "tenant_id": "brk_001",
        "agent_ids": ["agt_101"],
        "links": [{"contact_id": "c_1", "confidence": 1.0, "method": "contact_id"}],
        "contact_ids": ["c_1"],
        "source": "showing_notes",
        "event_date": MIDNIGHT,
        "text": "pool",
        "embedding": [1.0, 0.0],
        "embedding_model": "hashing-v1@2",
    }
    base.update(overrides)
    return m.ChunkDocument.model_validate(base)


def _samples() -> list[BaseModel]:
    g6 = encode(30.31, -97.81, 6)
    return [
        m.AuthContext(user_id="u", tenant_id="t", visible_agent_ids=("a",), role="agent"),
        m.SecurityScope.model_validate({"tenant_id": "t", "visible_agent_ids": ["a"]}),
        m.DateRange(start=date(2026, 1, 1), end=date(2026, 1, 2)),
        m.GeoMatch(
            place_id="p",
            kind="street",
            name="X",
            precision="fine",
            lat=30.31,
            lng=-97.81,
            zip=None,
            city=None,
            neighbourhood=None,
            geohash6=g6,
            geohash5=g6[:5],
        ),
        m.ContactLink(contact_id="c", confidence=0.5, method="email"),
        _chunk(),
        m.ContactRef(contact_id="c", first_name="A", last_name="B"),
        m.DocState(doc_id="d", tenant_id="t", content_hash="h", last_run_id="run-000001"),
        m.SourceWindow.model_validate({"from": None, "to": NOW}),
        m.DeadLetterRecord(run_id="r", stage="normalise", doc_id=None, reason="missing_id", at=NOW),
        m.ParsedQuery(),
        m.LexicalQuery(name_text="x"),
        m.VectorQuery(vector=(1.0,)),
        m.SearchEvent(type="click", contact_id="c", at=NOW),
    ]


def test_s00_ac14_models_reject_extra_fields_and_mutation() -> None:
    for sample in _samples():
        cls = type(sample)
        data = sample.model_dump(by_alias=True)
        with pytest.raises(ValidationError):
            cls.model_validate({**data, "unexpected": 1})
        first_field = next(iter(cls.model_fields))
        with pytest.raises(ValidationError):
            setattr(sample, first_field, getattr(sample, first_field))


def test_s00_ac14_chunk_requires_agent_and_aware_utc_midnight() -> None:
    with pytest.raises(ValidationError):
        _chunk(agent_ids=[])
    with pytest.raises(ValidationError):
        _chunk(event_date=MIDNIGHT.replace(tzinfo=None))
    with pytest.raises(ValidationError):
        _chunk(event_date=datetime(2026, 4, 18, 6, tzinfo=UTC))
    with pytest.raises(ValidationError):
        _chunk(event_date=datetime(2026, 4, 18, tzinfo=timezone(timedelta(hours=2))))
    with pytest.raises(ValidationError):
        _chunk(ordinal=-1)
    chunk = _chunk()
    assert isinstance(chunk.agent_ids, tuple)
    assert isinstance(chunk.event_date, datetime)


def test_s00_ac14_naive_datetimes_rejected() -> None:
    naive = NOW.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        m.SearchEvent(type="open", contact_id="c", at=naive)
    with pytest.raises(ValidationError):
        m.SourceWindow.model_validate({"from": naive, "to": NOW})


def test_s00_ac14_source_window_alias() -> None:
    window = m.SourceWindow.model_validate({"from": None, "to": NOW})
    dumped = window.model_dump(by_alias=True)
    assert "from" in dumped
    assert "from_" not in dumped
    by_name = m.SourceWindow(from_=NOW, to=NOW)
    assert by_name.from_ == NOW


def test_s00_ac14_link_confidence_and_method() -> None:
    with pytest.raises(ValidationError):
        m.ContactLink.model_validate({"contact_id": "c", "confidence": 0.9, "method": "fuzzy"})
    with pytest.raises(ValidationError):
        m.ContactLink(contact_id="c", confidence=1.01, method="email")
    with pytest.raises(ValidationError):
        m.ContactLink(contact_id="c", confidence=-0.1, method="email")


def test_s00_ac14_query_bounds() -> None:
    with pytest.raises(ValidationError):
        m.VectorQuery(vector=(1.0,), num_candidates=10, limit=50)
    with pytest.raises(ValidationError):
        m.VectorQuery(vector=(1.0,), num_candidates=10001, limit=50)
    assert m.VectorQuery(vector=(1.0,), num_candidates=50, limit=50).limit == 50
    with pytest.raises(ValidationError):
        m.DateRange(start=date(2026, 2, 1), end=date(2026, 1, 1))
    with pytest.raises(ValidationError):
        m.LocationFilter(field="zip", values=())
    with pytest.raises(ValidationError):
        m.LocationFilter(field="geohash6", values=tuple(f"c{i}" for i in range(10)))
    geo = m.LocationFilter(field="geohash6", values=("9v6kpm",))
    with pytest.raises(ValidationError):
        m.LexicalQuery(coarse=geo)
    assert m.LexicalQuery(coarse=m.LocationFilter(field="zip", values=("40712",))).limit == 50
    with pytest.raises(ValidationError):
        m.LexicalQuery(limit=51)


def test_s00_ac14_geomatch_geohash_from_point() -> None:
    with pytest.raises(ValidationError):
        m.GeoMatch(
            place_id="p",
            kind="zip",
            name="40712",
            precision="coarse",
            lat=30.31,
            lng=-97.81,
            zip="40712",
            city=None,
            neighbourhood=None,
            geohash6="u4pruy",
            geohash5="u4pru",
        )


def test_s00_ac14_security_scope_hashable_and_frozen() -> None:
    a = m.SecurityScope.model_validate({"tenant_id": "t", "visible_agent_ids": ["a", "b"]})
    b = m.SecurityScope.model_validate({"tenant_id": "t", "visible_agent_ids": ("a", "b")})
    assert hash(a) == hash(b)
    assert {a, b} == {a}
    field = "tenant_id"
    with pytest.raises(ValidationError):
        setattr(a, field, "other")


def test_s00_ac14_only_allowed_models_carry_tenant_or_agent_fields() -> None:
    allowed = {
        "DocAttrs",  # the source row's agent id, nested in CanonicalDocument
        "AuthContext",
        "SecurityScope",
        "CanonicalDocument",
        "ChunkDocument",
        "DocState",
        "DocumentChunks",
        "SearchRecord",
    }
    scope_fields = {"tenant_id", "agent_ids", "agent_id", "visible_agent_ids"}
    for name in dir(m):
        obj = getattr(m, name)
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj.__module__ == m.__name__:
            if name.startswith("_") or name in allowed:
                continue
            assert not scope_fields & set(obj.model_fields), name


def test_s00_ac14_exceptions_hierarchy() -> None:
    assert issubclass(m.StoreUnavailable, m.StoreError)
    for exc in (m.ModelError, m.StoreError, m.GeocoderError):
        assert issubclass(exc, Exception)
