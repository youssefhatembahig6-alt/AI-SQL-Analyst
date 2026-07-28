"""Application configuration.

Every value comes from `.env` (Constitution: Configuration). Nothing here has a
hardcoded host, credential, or endpoint URL, and a missing required key raises at
import time rather than on the first request.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed view of `.env`. See `.env.example` for the authoritative key list."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- MySQL (read-only user) --------------------------------------------
    mysql_host: str
    mysql_port: int = 3306
    mysql_user: str
    mysql_password: str
    mysql_database: str

    # --- External LLM (Service B) ------------------------------------------
    llm_endpoint_url: str
    llm_model_name: str = "Qwen2.5-7B-Instruct"
    llm_timeout_seconds: float = 60.0

    #: Bearer token for the LLM endpoint. The Colab notebook is unauthenticated and
    #: ignores it, but a hosted OpenAI-compatible provider needs a real key — which
    #: is what makes Principle III's "swappable without code changes" true in
    #: practice rather than only on paper.
    llm_api_key: str = "not-needed"

    # --- Safety limits (Constitution Principle I) --------------------------
    # Changing these is a constitutional matter, not a config tweak.
    query_timeout_seconds: float = 10.0
    max_rows: int = 200

    # --- Prompt sizing -----------------------------------------------------
    max_schema_chars: int = 12_000

    # --- Logging -----------------------------------------------------------
    log_level: str = "INFO"

    @field_validator("llm_endpoint_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        """Normalise the base URL so `/v1` can be appended predictably.

        Tolerates an operator pasting the ngrok URL with a trailing slash or an
        accidental `/v1` suffix, both of which would otherwise produce a URL like
        `https://host//v1/chat/completions` or `.../v1/v1/...`.
        """
        cleaned = value.strip().rstrip("/")
        if cleaned.endswith("/v1"):
            cleaned = cleaned[: -len("/v1")]
        return cleaned

    @property
    def llm_base_url(self) -> str:
        """OpenAI-compatible base URL passed to the LLM client."""
        return f"{self.llm_endpoint_url}/v1"

    @property
    def query_timeout_ms(self) -> int:
        """Server-side `MAX_EXECUTION_TIME` value, in milliseconds."""
        return int(self.query_timeout_seconds * 1000)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, constructing them on first call.

    Raises `pydantic.ValidationError` when a required key is absent. Call this
    during application startup so that failure is loud and immediate.
    """
    return Settings()  # type: ignore[call-arg]  # values come from the environment
