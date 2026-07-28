"""Configuration tests.

Keeps `.env.example` honest. The constitution requires that a missing key fails at
startup rather than on the first request, and that `.env.example` stays in sync with
the settings object — a drifted example file is how an operator ends up with a
service that starts and then 500s on its first question.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE = REPO_ROOT / ".env.example"

#: Keys that are optional in Settings but should still be documented.
_OPTIONAL_BUT_DOCUMENTED = {
    "mysql_port",
    "llm_model_name",
    "llm_timeout_seconds",
    "query_timeout_seconds",
    "max_rows",
    "max_schema_chars",
    "log_level",
}


def _example_keys() -> set[str]:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    return {
        m.group(1).lower()
        for m in re.finditer(r"^([A-Z0-9_]+)=", text, re.MULTILINE)
    }


def test_env_example_exists() -> None:
    assert ENV_EXAMPLE.is_file(), ".env.example must be committed"


def test_every_setting_is_documented_in_env_example() -> None:
    documented = _example_keys()
    missing = set(Settings.model_fields) - documented
    assert not missing, (
        f"settings absent from .env.example: {sorted(missing)}. An operator "
        f"copying the example would get a service that fails at runtime."
    )


def test_env_example_has_no_stale_keys() -> None:
    documented = _example_keys()
    stale = documented - set(Settings.model_fields)
    assert not stale, f".env.example documents keys that no longer exist: {sorted(stale)}"


def _settings(**overrides: object) -> Settings:
    """Build Settings from explicit values only.

    `_env_file=None` plus explicit fields keeps these tests independent of both the
    ambient environment and any `.env` a developer happens to have.
    """
    values: dict[str, object] = {
        "mysql_host": "127.0.0.1",
        "mysql_user": "u",
        "mysql_password": "p",
        "mysql_database": "d",
        "llm_endpoint_url": "http://llm.invalid",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_missing_required_key_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Startup must fail, not the first request."""
    for key in ("MYSQL_HOST", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_safety_limits_match_the_constitution() -> None:
    """These defaults are constitutional values, not tuning knobs."""
    settings = _settings()
    assert settings.query_timeout_seconds == 10.0
    assert settings.max_rows == 200


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://x.ngrok-free.app", "https://x.ngrok-free.app/v1"),
        ("https://x.ngrok-free.app/", "https://x.ngrok-free.app/v1"),
        ("https://x.ngrok-free.app/v1", "https://x.ngrok-free.app/v1"),
        ("  https://x.ngrok-free.app/v1/  ", "https://x.ngrok-free.app/v1"),
    ],
)
def test_llm_url_normalisation(raw: str, expected: str) -> None:
    """Tolerates the ways an operator actually pastes an ngrok URL."""
    assert _settings(llm_endpoint_url=raw).llm_base_url == expected


def test_timeout_converts_to_milliseconds_for_mysql() -> None:
    """MAX_EXECUTION_TIME is milliseconds; passing seconds would give a 10ms limit."""
    assert _settings().query_timeout_ms == 10_000
