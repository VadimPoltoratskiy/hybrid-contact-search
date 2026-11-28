"""Settings (A.3). Imported by ``bootstrap`` only (ARCH-06); never instantiated at import.

``env_file`` is ``None`` by default: bootstrap passes ``_env_file=".env"`` for real runs and
tests pass ``_env_file=None``. The URI and the API key are ``SecretStr`` and never printed.
"""

from datetime import date
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_MONGODB_URI: Final = "mongodb://localhost:27017/?directConnection=true"

# Provider-dependent defaults (D4, D14, S04-Q3). Explicit values always win.
_PROVIDER_DEFAULTS: Final[dict[str, dict[str, Any]]] = {
    "fake": {"db": "hcs_fake", "parse_timeout_ms": 200, "search_timeout_ms": 1000},
    "openai": {"db": "hcs_openai", "parse_timeout_ms": 1500, "search_timeout_ms": 3000},
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HCS_",
        extra="ignore",
        env_file=None,
        frozen=True,
    )

    model_provider: Literal["fake", "openai"] = "fake"
    chat_model: str = "gpt-4.1-mini"
    embed_model: str = "text-embedding-3-small"
    embed_dims: int = Field(default=512, ge=8, le=3072)
    mongodb_uri: SecretStr = SecretStr(DEFAULT_MONGODB_URI)
    db: str = Field(default="hcs_fake", pattern=r"^[A-Za-z0-9_-]{1,63}$")
    semantic_enabled: bool = True
    parse_timeout_ms: int = Field(default=200, ge=0)
    search_timeout_ms: int = Field(default=1000, ge=1)
    today: date | None = None
    data_dir: Path = Path("./data")
    rrf_k: int = Field(default=60, ge=1)
    link_confidence_min: float = Field(default=0.9, ge=0.0, le=1.0)
    query_max_len: int = Field(default=300, ge=1)
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")

    @model_validator(mode="before")
    @classmethod
    def _provider_defaults(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        provider = data.get("model_provider", "fake")
        defaults = _PROVIDER_DEFAULTS.get(provider) if isinstance(provider, str) else None
        if defaults is None:
            return data  # the Literal check reports the bad provider
        return {**defaults, **data}
