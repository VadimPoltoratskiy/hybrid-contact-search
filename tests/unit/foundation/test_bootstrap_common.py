"""S00-AC-10 (fake container is offline) and S00-AC-6 (bootstrap wiring)."""

import json
import logging
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from contact_search.bootstrap import common
from contact_search.config import Settings

FAKE_TOKEN = "hcs_" + "A" * 43


def _write_gazetteer(directory: Path, entries: list[dict[str, Any]]) -> None:
    (directory / "gazetteer.json").write_text(json.dumps({"version": 1, "entries": entries}))


def test_s00_ac10_fake_container_imports_no_openai(
    tmp_path: Path, mini_gazetteer_entries: list[dict[str, Any]]
) -> None:
    _write_gazetteer(tmp_path, mini_gazetteer_entries)
    code = (
        "import json, sys\n"
        "from contact_search.bootstrap.common import build_models, load_settings\n"
        "models = build_models(load_settings(env_file=None))\n"
        "print(json.dumps({'loaded': [m for m in ('langchain_openai', 'openai', 'tiktoken') "
        "if m in sys.modules], 'chat': models.chat.model_id, "
        "'embedder': models.embedder.model_id}))\n"
    )
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HCS_MODEL_PROVIDER": "fake",
        "HCS_DATA_DIR": str(tmp_path),
    }
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env
    ).stdout
    result = json.loads(out)
    assert result == {"loaded": [], "chat": "heuristic-v1", "embedder": "hashing-v1@512"}


def test_s00_ac6_resolve_today_uses_hcs_today() -> None:
    settings = common.load_settings(env_file=None)
    assert common.resolve_today(settings) == date(2026, 6, 1)


def test_s00_ac6_resolve_today_falls_back_to_utc_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HCS_TODAY")

    class FrozenClock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> "FrozenClock":
            assert tz is UTC
            return cls(2030, 1, 2, 23, 30, tzinfo=UTC)

    monkeypatch.setattr(common, "datetime", FrozenClock)
    assert common.resolve_today(common.load_settings(env_file=None)) == date(2030, 1, 2)


def test_s00_ac6_build_geocoder(
    tmp_path: Path, make_settings: Any, mini_gazetteer_entries: list[dict[str, Any]]
) -> None:
    settings = make_settings(data_dir=tmp_path)
    with pytest.raises(common.ConfigError, match=str(tmp_path / "gazetteer.json")):
        common.build_geocoder(settings)
    _write_gazetteer(tmp_path, mini_gazetteer_entries)
    assert common.build_geocoder(settings).lookup("lakeview dr") is not None


def test_s00_ac6_build_models_fake(
    tmp_path: Path, make_settings: Any, mini_gazetteer_entries: list[dict[str, Any]]
) -> None:
    _write_gazetteer(tmp_path, mini_gazetteer_entries)
    models = common.build_models(make_settings(data_dir=tmp_path, embed_dims=64))
    assert models.embedder.model_id == "hashing-v1@64"
    assert models.embedder.dims == 64
    assert models.chat.model_id == "heuristic-v1"


def test_s00_ac6_openai_without_key_raises(mini_gazetteer: Any, make_settings: Any) -> None:
    settings: Settings = make_settings(model_provider="openai")
    with pytest.raises(common.ConfigError) as info:
        common.build_chat_model(settings, gazetteer=mini_gazetteer)
    assert str(info.value) == "OPENAI_API_KEY is required when HCS_MODEL_PROVIDER=openai"
    with pytest.raises(common.ConfigError):
        common.build_embedder(settings)


def test_s00_ac6_load_settings_names_bad_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HCS_TODAY", "bad")
    with pytest.raises(common.ConfigError) as info:
        common.load_settings(env_file=None)
    assert "HCS_TODAY" in str(info.value)
    assert "bad" not in str(info.value).replace("HCS_TODAY", "")


def test_s00_ac6_configure_logging_json_line(capsys: pytest.CaptureFixture[str]) -> None:
    root = logging.getLogger()
    before = list(root.handlers)
    level = root.level
    try:
        common.configure_logging("INFO")
        common.configure_logging("INFO")  # idempotent: one handler
        logging.getLogger("hcs.test").info("x", extra={"event": "x", "field": "f"})
        lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
        assert len(lines) == 1
        payload = json.loads(lines[0])
        assert payload["event"] == "x"
        assert payload["field"] == "f"
    finally:
        root.handlers[:] = before
        root.setLevel(level)


def _registry(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data))
    return path


def test_s00_ac6_load_token_registry(tmp_path: Path) -> None:
    path = _registry(
        tmp_path / "users.json",
        {
            FAKE_TOKEN: {
                "user_id": "usr_001_lead",
                "tenant_id": "brk_001",
                "visible_agent_ids": ["agt_101", "agt_102"],
                "role": "team_lead",
            },
            "hcs_" + "B" * 43: {
                "user_id": "usr_001_agent",
                "tenant_id": "brk_001",
                "visible_agent_ids": ["agt_101"],
                "role": "agent",
            },
        },
    )
    registry = common.load_token_registry(path)
    lead = registry[FAKE_TOKEN]
    assert lead.visible_agent_ids == ("agt_101", "agt_102")
    assert lead.role == "team_lead"
    assert registry["hcs_" + "B" * 43].role == "agent"


@pytest.mark.parametrize(
    "case",
    ["missing", "invalid_json", "extra_scope", "admin_role", "missing_field", "bad_agents"],
)
def test_s00_ac6_token_registry_errors(tmp_path: Path, case: str) -> None:
    path = tmp_path / "users.json"
    good = {
        "user_id": "u",
        "tenant_id": "t",
        "visible_agent_ids": ["a"],
        "role": "agent",
    }
    if case == "invalid_json":
        path.write_text("{not json")
    elif case == "extra_scope":
        _registry(path, {FAKE_TOKEN: {**good, "scope": "all"}})
    elif case == "admin_role":
        _registry(path, {FAKE_TOKEN: {**good, "role": "admin"}})
    elif case == "missing_field":
        _registry(path, {FAKE_TOKEN: {k: v for k, v in good.items() if k != "role"}})
    elif case == "bad_agents":
        _registry(path, {FAKE_TOKEN: {**good, "visible_agent_ids": "a"}})
    with pytest.raises(common.TokenRegistryError) as info:
        common.load_token_registry(path)
    message = str(info.value)
    assert str(path) in message
    assert FAKE_TOKEN not in message
    assert isinstance(info.value, common.ConfigError)
    if case not in ("missing", "invalid_json"):
        assert "entry 0" in message


async def test_s00_ac6_mongo_client_is_lazy_and_tz_aware(make_settings: Any) -> None:
    client = common.mongo_client(make_settings())
    try:
        assert client.codec_options.tz_aware is True
    finally:
        await client.close()
    async with common.mongo_database(make_settings(db="hcs_unit")) as db:
        assert db.name == "hcs_unit"
