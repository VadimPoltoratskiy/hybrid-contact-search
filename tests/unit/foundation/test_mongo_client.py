"""S00-AC-9 (helper part): Mongo client helpers, without connecting."""

import pytest

from contact_search.adapters.mongo.client import (
    DEFAULT_URI,
    AtlasUnavailable,
    SearchNotVisible,
    create_client,
    probe_vector,
)


def test_s00_ac9_probe_vector() -> None:
    assert probe_vector(4) == [1.0, 0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="dims"):
        probe_vector(0)


async def test_s00_ac9_create_client_is_lazy_and_tz_aware() -> None:
    client = create_client(DEFAULT_URI, server_selection_timeout_ms=100)
    try:
        assert client.codec_options.tz_aware is True
        assert client.options.direct_connection is True
        assert client.options.pool_options.metadata["application"]["name"] == "hcs"
    finally:
        await client.close()


def test_s00_ac9_search_not_visible_message() -> None:
    exc = SearchNotVisible("contact_chunks_vec", "brk_001", 12, 11)
    assert isinstance(exc, TimeoutError)
    text = str(exc)
    for part in ("contact_chunks_vec", "brk_001", "12", "11"):
        assert part in text
    assert (exc.expected, exc.observed) == (12, 11)


def test_s00_ac9_atlas_unavailable_message_has_remedy_not_uri() -> None:
    text = str(AtlasUnavailable())
    assert "docker compose up -d --wait" in text
    assert "mongodb://" not in text
    assert "27017" not in text
