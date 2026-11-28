"""Composition-root helpers shared by every ``bootstrap.<entry>`` (ARCH-06).

Settings, models and clients are built inside functions, never at import. The OpenAI adapters
are imported only inside the ``model_provider == "openai"`` branches, so the fake provider never
loads ``langchain_openai``, ``openai`` or ``tiktoken`` (S00-AC-10).

Logging convention for all phases::

    logger.info("<event>", extra={"event": "<event>", **fields})

Fields never carry prompt text, warehouse text, tokens or key values.
"""

import json
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

from pydantic import SecretStr, ValidationError
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer, GazetteerFileError
from contact_search.adapters.mongo.client import create_client
from contact_search.config import Settings
from contact_search.domain.models import AuthContext
from contact_search.ports import ChatModel, Embedder, Geocoder

_OPENAI_KEY_REQUIRED: Final = "OPENAI_API_KEY is required when HCS_MODEL_PROVIDER=openai"
_REGISTRY_FIELDS: Final = frozenset({"user_id", "tenant_id", "visible_agent_ids", "role"})
_ROLES: Final = frozenset({"team_lead", "agent"})


class ConfigError(Exception):
    """Invalid configuration. Names the setting or file, never its value."""


class TokenRegistryError(ConfigError):
    """The token registry cannot be loaded. Names the file and entry index, never a token."""


# ---------------------------------------------------------------- settings and clock


def _setting_name(loc: tuple[int | str, ...]) -> str:
    if not loc:
        return "settings"
    field = str(loc[0])
    if field.upper() == "OPENAI_API_KEY":
        return "OPENAI_API_KEY"
    return "HCS_" + field.upper()


def load_settings(*, env_file: str | None = ".env") -> Settings:
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        names = sorted({_setting_name(tuple(e["loc"])) for e in exc.errors()})
        raise ConfigError(f"invalid setting(s): {', '.join(names)}") from None


def resolve_today(settings: Settings) -> date:
    """``HCS_TODAY`` when set, else today's UTC date. Resolved once, injected as a value."""
    if settings.today is not None:
        return settings.today
    return datetime.now(UTC).date()


# ---------------------------------------------------------------- models


def _require_openai_key(settings: Settings) -> SecretStr:
    key = settings.openai_api_key
    if key is None or not key.get_secret_value():
        raise ConfigError(_OPENAI_KEY_REQUIRED)
    return key


def build_geocoder(settings: Settings) -> Gazetteer:
    path = settings.data_dir / "gazetteer.json"
    try:
        return Gazetteer.from_file(path)
    except GazetteerFileError as exc:
        raise ConfigError(f"cannot load gazetteer {path}: {exc.reason}") from None


def build_embedder(settings: Settings) -> Embedder:
    if settings.model_provider == "openai":
        from contact_search.adapters.openai_models import OpenAIEmbedder

        real: Embedder = OpenAIEmbedder(
            model=settings.embed_model,
            dims=settings.embed_dims,
            api_key=_require_openai_key(settings),
        )
        return real
    fake: Embedder = HashingEmbedder(settings.embed_dims)
    return fake


def build_chat_model(settings: Settings, *, gazetteer: Gazetteer) -> ChatModel:
    if settings.model_provider == "openai":
        from contact_search.adapters.openai_models import OpenAIChatModel

        real: ChatModel = OpenAIChatModel(
            model=settings.chat_model, api_key=_require_openai_key(settings)
        )
        return real
    fake: ChatModel = HeuristicChatModel(gazetteer)
    return fake


@dataclass(frozen=True)
class Models:
    chat: ChatModel
    embedder: Embedder
    geocoder: Geocoder


def build_models(settings: Settings) -> Models:
    gazetteer = build_geocoder(settings)
    return Models(
        chat=build_chat_model(settings, gazetteer=gazetteer),
        embedder=build_embedder(settings),
        geocoder=gazetteer,
    )


# ---------------------------------------------------------------- mongo


def mongo_client(settings: Settings) -> AsyncMongoClient[dict[str, Any]]:
    """A lazy client (``tz_aware=True``). The caller closes it."""
    return create_client(settings.mongodb_uri.get_secret_value())


def mongo_database(
    settings: Settings,
) -> AbstractAsyncContextManager[AsyncDatabase[dict[str, Any]]]:
    """Open a client, yield ``settings.db``, and close the client in the same loop."""

    @asynccontextmanager
    async def _open() -> AsyncIterator[AsyncDatabase[dict[str, Any]]]:
        client = mongo_client(settings)
        try:
            yield client[settings.db]
        finally:
            await client.close()

    return _open()


# ---------------------------------------------------------------- token registry


def _registry_entry(path: Path, index: int, token: object, value: object) -> AuthContext:
    def fail(reason: str) -> TokenRegistryError:
        return TokenRegistryError(f"token registry {path}: entry {index}: {reason}")

    if not isinstance(token, str) or not token:
        raise fail("token must be a non-empty string")
    if not isinstance(value, dict):
        raise fail("value must be an object")
    keys = set(value)
    if keys != _REGISTRY_FIELDS:
        extra, missing = sorted(keys - _REGISTRY_FIELDS), sorted(_REGISTRY_FIELDS - keys)
        parts = [f"unexpected field(s) {extra}"] if extra else []
        parts += [f"missing field(s) {missing}"] if missing else []
        raise fail("; ".join(parts))
    user_id, tenant_id = value["user_id"], value["tenant_id"]
    agents, role = value["visible_agent_ids"], value["role"]
    if not isinstance(user_id, str) or not user_id:
        raise fail("user_id must be a non-empty string")
    if not isinstance(tenant_id, str) or not tenant_id:
        raise fail("tenant_id must be a non-empty string")
    if not isinstance(agents, list) or not all(isinstance(a, str) and a for a in agents):
        raise fail("visible_agent_ids must be a list of non-empty strings")
    if role not in _ROLES:
        raise fail("role must be team_lead or agent")
    return AuthContext.model_validate(
        {
            "user_id": user_id,
            "tenant_id": tenant_id,
            "visible_agent_ids": tuple(agents),
            "role": role,
        }
    )


def load_token_registry(path: Path) -> dict[str, AuthContext]:
    """Parse ``users.json`` (token -> ``{user_id, tenant_id, visible_agent_ids[], role}``).

    The only parser of the token registry (S05-AC-11, S04-AC-43, A.4).
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise TokenRegistryError(f"token registry {path}: file not found") from None
    except OSError:
        raise TokenRegistryError(f"token registry {path}: file not readable") from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise TokenRegistryError(f"token registry {path}: malformed JSON") from None
    if not isinstance(data, dict):
        raise TokenRegistryError(f"token registry {path}: expected a JSON object")
    return {
        token: _registry_entry(path, i, token, value)
        for i, (token, value) in enumerate(data.items())
    }


# ---------------------------------------------------------------- logging

_STANDARD_RECORD_ATTRS: Final = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
) | {"message", "asctime", "taskName"}
_HANDLER_MARK: Final = "_hcs_json_handler"


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields = {
            k: v
            for k, v in record.__dict__.items()
            if k not in _STANDARD_RECORD_ATTRS and k != "event"
        }
        event = record.__dict__.get("event", record.getMessage())
        payload: dict[str, Any] = {
            "event": event,
            "level": record.levelname.lower(),
            "logger": record.name,
            **fields,
        }
        return json.dumps(payload, default=str, sort_keys=False)


class _StderrHandler(logging.Handler):
    """Writes to the current ``sys.stderr`` at emit time."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            sys.stderr.write(self.format(record) + "\n")
        except Exception:  # logging must never raise into the caller
            self.handleError(record)


def configure_logging(level: str = "INFO") -> None:
    """Install one stderr handler on the root logger that renders one JSON line per record."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            root.removeHandler(handler)
    handler = _StderrHandler()
    setattr(handler, _HANDLER_MARK, True)
    handler.setFormatter(_JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level.upper())
