"""S00-AC-6: Settings fields, provider defaults and secret handling."""

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from contact_search.config import Settings

A3_FIELDS = {
    "model_provider",
    "chat_model",
    "embed_model",
    "embed_dims",
    "mongodb_uri",
    "db",
    "semantic_enabled",
    "parse_timeout_ms",
    "search_timeout_ms",
    "today",
    "data_dir",
    "rrf_k",
    "link_confidence_min",
    "query_max_len",
}
FAKE_KEY = "sk-test" + "x" * 24


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("HCS_MODEL_PROVIDER", "HCS_TODAY", "HCS_DB"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_s00_ac6_defaults(clean_env: pytest.MonkeyPatch) -> None:
    s = Settings(_env_file=None)
    assert s.model_provider == "fake"
    assert s.db == "hcs_fake"
    assert s.parse_timeout_ms == 200
    assert s.search_timeout_ms == 1000
    assert s.embed_dims == 512
    assert s.rrf_k == 60
    assert s.link_confidence_min == 0.9
    assert s.query_max_len == 300
    assert s.semantic_enabled is True
    assert s.today is None
    assert s.data_dir == Path("./data")
    assert s.chat_model == "gpt-4.1-mini"
    assert s.embed_model == "text-embedding-3-small"
    assert s.openai_api_key is None
    assert s.mongodb_uri.get_secret_value() == "mongodb://localhost:27017/?directConnection=true"


def test_s00_ac6_openai_provider_defaults(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("HCS_MODEL_PROVIDER", "openai")
    s = Settings(_env_file=None)
    assert (s.db, s.parse_timeout_ms, s.search_timeout_ms) == ("hcs_openai", 1500, 3000)


def test_s00_ac6_explicit_values_win(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("HCS_MODEL_PROVIDER", "openai")
    clean_env.setenv("HCS_PARSE_TIMEOUT_MS", "0")
    clean_env.setenv("HCS_DB", "x")
    s = Settings(_env_file=None)
    assert s.parse_timeout_ms == 0
    assert s.db == "x"
    assert s.search_timeout_ms == 3000
    assert Settings(_env_file=None, db="y").db == "y"


def test_s00_ac6_invalid_values_raise(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("HCS_TODAY", "2026-13-45")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    clean_env.setenv("HCS_TODAY", "2026-06-01")
    assert Settings(_env_file=None).today == date(2026, 6, 1)
    clean_env.setenv("HCS_DB", "a b")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    clean_env.delenv("HCS_DB")
    clean_env.setenv("HCS_MODEL_PROVIDER", "azure")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_s00_ac6_secrets_hidden(clean_env: pytest.MonkeyPatch) -> None:
    uri = "mongodb://user:pw@example.invalid:27017/?directConnection=true"
    clean_env.setenv("OPENAI_API_KEY", FAKE_KEY)
    clean_env.setenv("HCS_MONGODB_URI", uri)
    s = Settings(_env_file=None)
    assert s.openai_api_key is not None
    assert s.openai_api_key.get_secret_value() == FAKE_KEY
    for text in (repr(s), str(s)):
        assert FAKE_KEY not in text
        assert uri not in text
        assert "pw@" not in text


def test_s00_ac6_api_key_read_without_prefix(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("HCS_OPENAI_API_KEY", FAKE_KEY)
    assert Settings(_env_file=None).openai_api_key is None


def test_s00_ac6_field_set_is_a3_plus_key() -> None:
    assert set(Settings.model_fields) == A3_FIELDS | {"openai_api_key"}


def test_s00_ac6_settings_frozen(clean_env: pytest.MonkeyPatch) -> None:
    s = Settings(_env_file=None)
    field = "db"
    with pytest.raises(ValidationError):
        setattr(s, field, "other")


def test_s00_ac6_config_import_is_light() -> None:
    code = (
        "import json, sys; import contact_search.config; "
        "print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] in "
        "('pymongo', 'bson', 'openai') or m.startswith('langchain'))))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert json.loads(out) == []


def test_s00_ac6_env_file_relative_to_cwd(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    clean_env.delenv("HCS_DATA_DIR", raising=False)
    (tmp_path / ".env").write_text("HCS_DATA_DIR=./x\n")
    clean_env.chdir(tmp_path)
    assert Settings(_env_file=".env").data_dir == Path("./x")
    child = tmp_path / "child"
    child.mkdir()
    clean_env.chdir(child)
    assert Settings(_env_file=".env").data_dir == Path("./data")
