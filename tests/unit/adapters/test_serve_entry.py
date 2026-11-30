"""P04b-T3: composition root and ``hcs serve`` (S04-AC-42, S04-AC-43, AC-13). Hermetic.

P04g-T6: the served app warms the models up in its lifespan only with the flag on (S04-AC-59,
S04-AC-62).

No real ``AsyncMongoClient`` is ever built (its monitors open sockets): the P00 client builder
is stubbed. Settings are always built with ``_env_file=None``.
"""

import json
import sys
from collections.abc import Callable
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest
from fastapi.testclient import TestClient

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.api.app import create_app
from contact_search.bootstrap import api
from contact_search.bootstrap.common import TokenRegistryError
from contact_search.config import Settings
from contact_search.query.service import QuerySettings
from contact_search.query.warmup import WARMUP_EMBED_TEXT, WARMUP_QUERY
from tests.fakes.search import scenario as scn
from tests.fakes.search.geocoder import FakeGeocoder
from tests.fakes.search.models import FaultyEmbedder, RecordingChatModel

REGISTRY = {
    "tok-serve-0001": {
        "user_id": "usr_a_lead",
        "tenant_id": "brk_001",
        "visible_agent_ids": ["agt_101", "agt_102"],
        "role": "team_lead",
    }
}


class StubDb:
    def __init__(self) -> None:
        self.collections: list[str] = []

    def __getitem__(self, name: str) -> object:
        self.collections.append(name)
        return object()


class StubClient:
    def __init__(self) -> None:
        self.databases: list[str] = []
        self.closed = False

    def __getitem__(self, name: str) -> StubDb:
        self.databases.append(name)
        return StubDb()

    async def close(self) -> None:
        self.closed = True


class FakeServer:
    instances: ClassVar[list["FakeServer"]] = []

    def __init__(self, config: Any) -> None:
        self.config = config
        self.served = False
        FakeServer.instances.append(self)

    async def serve(self) -> None:
        self.served = True


def _settings_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "load_settings", lambda: Settings(_env_file=None))


def _no_client(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    called: list[object] = []

    def _fail(settings: Settings) -> StubClient:
        called.append(settings)
        raise AssertionError("the Mongo client must not be built")

    monkeypatch.setattr(api, "mongo_client", _fail)
    return called


def _write_data_dir(path: Path) -> None:
    (path / "users.json").write_text(json.dumps(REGISTRY), encoding="utf-8")
    (path / "gazetteer.json").write_text(
        json.dumps({"entries": scn.gazetteer_entries()}), encoding="utf-8"
    )


def _serve_stubs(monkeypatch: pytest.MonkeyPatch) -> list[StubClient]:
    clients: list[StubClient] = []

    def _client(settings: Settings) -> StubClient:
        client = StubClient()
        clients.append(client)
        return client

    FakeServer.instances.clear()
    monkeypatch.setattr(api, "mongo_client", _client)
    monkeypatch.setattr(api, "configure_logging", lambda *a, **k: None)
    monkeypatch.setattr(api.uvicorn, "Server", FakeServer)
    return clients


# ---------------------------------------------------------------- S04-AC-43


def test_s04_ac43_missing_registry_exits_nonzero_naming_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HCS_DATA_DIR", str(tmp_path))
    _settings_loader(monkeypatch)
    called = _no_client(monkeypatch)
    rc = api.main([])
    err = capsys.readouterr().err
    assert rc != 0
    assert f"error: token registry {tmp_path / 'users.json'} missing or malformed" in err
    assert called == []


def test_s04_ac43_malformed_registry_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "users.json").write_text('{"tok": {"user_id": ', encoding="utf-8")
    monkeypatch.setenv("HCS_DATA_DIR", str(tmp_path))
    _settings_loader(monkeypatch)
    called = _no_client(monkeypatch)
    rc = api.main([])
    err = capsys.readouterr().err
    assert rc != 0
    assert str(tmp_path / "users.json") in err
    assert "tok" not in err.replace("token registry", "")
    assert called == []


def test_s04_ac43_registry_error_is_token_registry_error(tmp_path: Path) -> None:
    with pytest.raises(api.RegistryLoadError) as info:
        api.load_registry(tmp_path / "users.json")
    assert isinstance(info.value, TokenRegistryError)
    assert info.value.path == tmp_path / "users.json"
    _write_data_dir(tmp_path)
    registry = api.load_registry(tmp_path / "users.json")
    assert registry["tok-serve-0001"].tenant_id == "brk_001"


def test_s04_ac43_rejects_flags(capsys: pytest.CaptureFixture[str]) -> None:
    assert api.main(["--port", "9000"]) == 2
    assert "no arguments" in capsys.readouterr().err


def test_s04_ac43_binds_loopback_8000(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_data_dir(tmp_path)
    monkeypatch.setenv("HCS_DATA_DIR", str(tmp_path))
    _settings_loader(monkeypatch)
    clients = _serve_stubs(monkeypatch)
    assert api.main([]) == 0
    [server] = FakeServer.instances
    assert server.config.host == "127.0.0.1"
    assert server.config.port == 8000
    assert server.served
    [client] = clients
    assert client.closed


def test_s04_ac43_uses_settings_provider_db_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_data_dir(tmp_path)
    monkeypatch.setenv("HCS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HCS_DB", "hcs_custom")
    monkeypatch.setenv("HCS_SEMANTIC_ENABLED", "false")
    _settings_loader(monkeypatch)
    clients = _serve_stubs(monkeypatch)

    mapped: list[QuerySettings] = []
    original_map = api.query_settings

    def _spy_map(settings: Settings) -> QuerySettings:
        out = original_map(settings)
        mapped.append(out)
        return out

    providers: list[str] = []
    original_chat = api.build_chat_model

    def _spy_chat(settings: Settings, *, gazetteer: Gazetteer) -> Any:
        providers.append(settings.model_provider)
        return original_chat(settings, gazetteer=gazetteer)

    monkeypatch.setattr(api, "query_settings", _spy_map)
    monkeypatch.setattr(api, "build_chat_model", _spy_chat)
    assert api.main([]) == 0
    assert [c.databases for c in clients] == [["hcs_custom"]]
    assert [m.semantic_enabled for m in mapped] == [False]
    assert providers == ["fake"]


# ---------------------------------------------------------------- S04-AC-42


def _fake_models() -> tuple[FakeGeocoder, HeuristicChatModel, HashingEmbedder]:
    return (
        FakeGeocoder(scn.gazetteer_entries()),
        HeuristicChatModel(Gazetteer.from_entries(scn.gazetteer_entries())),
        HashingEmbedder(512),
    )


def test_s04_ac42_serve_app_has_healthz_and_root(
    tmp_path: Path, make_settings: Callable[..., Settings]
) -> None:
    geocoder, chat, embedder = _fake_models()
    services = api.build_query_services(
        make_settings(data_dir=tmp_path),
        db=cast(Any, StubDb()),
        today=scn.TODAY,
        now=lambda: scn.NOW,
        geocoder=geocoder,
        chat=chat,
        embedder=embedder,
    )
    app = create_app(
        search=services.search,
        explain=services.explain,
        feedback=services.feedback,
        registry={},
        static_dir=tmp_path / "no-static",
    )
    client = TestClient(app)
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    root = client.get("/")
    assert root.status_code == 200
    assert root.headers["content-type"].startswith("text/html")
    assert chat.calls == []
    assert embedder.calls == []


def test_s04_ac42_passed_models_read_no_gazetteer_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    def _forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("no gazetteer or chat model may be built")

    monkeypatch.setattr(api, "build_geocoder", _forbidden)
    monkeypatch.setattr(api, "build_chat_model", _forbidden)
    monkeypatch.setattr(api, "build_embedder", _forbidden)
    geocoder, chat, embedder = _fake_models()
    services = api.build_query_services(
        make_settings(data_dir=tmp_path),
        db=cast(Any, StubDb()),
        today=scn.TODAY,
        now=lambda: scn.NOW,
        geocoder=geocoder,
        chat=chat,
        embedder=embedder,
    )
    assert services.search is not None
    assert list(tmp_path.iterdir()) == []


def test_s04_ac42_fake_geocoder_without_chat_builds_chat_from_gazetteer_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    _write_data_dir(tmp_path)
    seen: list[object] = []
    original_chat = api.build_chat_model

    def _spy_chat(settings: Settings, *, gazetteer: Gazetteer) -> Any:
        seen.append(gazetteer)
        return original_chat(settings, gazetteer=gazetteer)

    monkeypatch.setattr(api, "build_chat_model", _spy_chat)
    geocoder, _chat, embedder = _fake_models()
    api.build_query_services(
        make_settings(data_dir=tmp_path),
        db=cast(Any, StubDb()),
        today=scn.TODAY,
        now=lambda: scn.NOW,
        geocoder=geocoder,
        embedder=embedder,
    )
    assert len(seen) == 1
    assert isinstance(seen[0], Gazetteer)
    assert seen[0] is not geocoder


# ---------------------------------------------------------------- AC-13 and settings mapping


def test_ac13_semantic_enabled_false_maps_to_query_settings(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(
        semantic_enabled=False,
        parse_timeout_ms=0,
        search_timeout_ms=777,
        rrf_k=10,
        link_confidence_min=0.8,
        query_max_len=120,
        embed_dims=256,
    )
    mapped = api.query_settings(settings)
    assert mapped == QuerySettings(
        semantic_enabled=False,
        parse_timeout_ms=0,
        search_timeout_ms=777,
        rrf_k=10,
        link_confidence_min=0.8,
        query_max_len=120,
        embed_dims=256,
    )
    assert {f.name for f in fields(QuerySettings)} <= set(Settings.model_fields)


def test_s04_ac43_resolve_now_uses_pinned_today(make_settings: Callable[..., Settings]) -> None:
    pinned = api.resolve_now(make_settings(today=scn.TODAY))()
    assert pinned.date() == scn.TODAY
    assert pinned.utcoffset() is not None
    live = api.resolve_now(make_settings(today=None))()
    assert live.tzinfo is UTC
    assert abs((datetime.now(UTC) - live).total_seconds()) < 60


# ---------------------------------------------------------------- TEST-01 guard


def test_s04_ac43_fake_provider_never_imports_langchain_openai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    for name in [m for m in sys.modules if m.split(".")[0] in ("langchain_openai", "openai")]:
        monkeypatch.delitem(sys.modules, name)
    _write_data_dir(tmp_path)
    settings = make_settings(data_dir=tmp_path, model_provider="fake")
    services = api.build_query_services(
        settings, db=cast(Any, StubDb()), today=scn.TODAY, now=lambda: scn.NOW
    )
    assert services.search is not None
    assert "langchain_openai" not in sys.modules
    assert "openai" not in sys.modules


# ---------------------------------------------------------------- S04-AC-59 / S04-AC-62 (P04g-T6)


def _model_spies(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Wrap the served chat model and embedder in call-recording spies."""
    spies = SimpleNamespace(chats=[], embedders=[])
    original_chat = api.build_chat_model
    original_embedder = api.build_embedder

    def _chat(settings: Settings, *, gazetteer: Gazetteer) -> RecordingChatModel:
        inner = original_chat(settings, gazetteer=gazetteer)
        assert isinstance(inner, HeuristicChatModel)
        spies.chats.append(RecordingChatModel(inner))
        return spies.chats[-1]

    def _embedder(settings: Settings) -> FaultyEmbedder:
        inner = original_embedder(settings)
        assert isinstance(inner, HashingEmbedder)
        spies.embedders.append(FaultyEmbedder(inner))
        return spies.embedders[-1]

    monkeypatch.setattr(api, "build_chat_model", _chat)
    monkeypatch.setattr(api, "build_embedder", _embedder)
    return spies


def _serve_with_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str) -> SimpleNamespace:
    _write_data_dir(tmp_path)
    monkeypatch.setenv("HCS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HCS_SEMANTIC_ENABLED", flag)
    _settings_loader(monkeypatch)
    _serve_stubs(monkeypatch)
    spies = _model_spies(monkeypatch)
    assert api.main([]) == 0
    [chat] = spies.chats
    [embedder] = spies.embedders
    assert chat.calls == []  # nothing before the lifespan
    assert embedder.calls == []
    return SimpleNamespace(chat=chat, embedder=embedder, app=FakeServer.instances[0].config.app)


def test_s04_ac59_serve_warms_up_with_flag_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    served = _serve_with_flag(tmp_path, monkeypatch, "true")
    with TestClient(served.app) as client:
        # the injected today: HCS_TODAY from the hermetic conftest, never date.today()
        assert served.chat.parse_calls == [(WARMUP_QUERY, scn.TODAY)]
        assert served.embedder.calls == [("embed_query", WARMUP_EMBED_TEXT)]
        assert client.get("/healthz").status_code == 200


def test_s04_ac62_serve_no_warm_up_with_flag_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    served = _serve_with_flag(tmp_path, monkeypatch, "false")
    with TestClient(served.app) as client:
        assert client.get("/healthz").status_code == 200
    assert served.chat.calls == []
    assert served.embedder.calls == []


def test_s04_ac62_fake_provider_warm_up_no_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in [m for m in sys.modules if m.split(".")[0] in ("langchain_openai", "openai")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setenv("HCS_MODEL_PROVIDER", "fake")
    served = _serve_with_flag(tmp_path, monkeypatch, "true")
    with TestClient(served.app):
        assert len(served.chat.parse_calls) == 1
        assert len(served.embedder.calls) == 1
    assert "langchain_openai" not in sys.modules
    assert "openai" not in sys.modules
