"""Shared test fixtures.

When no `.env` exists, dummy settings are injected so the unit suite runs on a
clean checkout with no configuration at all.

When a `.env` *does* exist, we stay out of the way and let `Settings` read it —
otherwise environment variables would take precedence and the integration tests
would try to reach a database called `test_db` instead of the real one.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"

if not _ENV_FILE.exists():
    # Must happen before any `app.*` import pulls in Settings.
    os.environ.setdefault("MYSQL_HOST", "127.0.0.1")
    os.environ.setdefault("MYSQL_PORT", "3306")
    os.environ.setdefault("MYSQL_USER", "test_ro")
    os.environ.setdefault("MYSQL_PASSWORD", "test_password")
    os.environ.setdefault("MYSQL_DATABASE", "test_db")
    os.environ.setdefault("LLM_ENDPOINT_URL", "http://llm.invalid")
    os.environ.setdefault("LLM_MODEL_NAME", "test-model")
    os.environ.setdefault("QUERY_TIMEOUT_SECONDS", "10")
    os.environ.setdefault("MAX_ROWS", "200")


class FakeLLM:
    """Scripted LLM standing in for Service B.

    Returns queued replies in order; records every prompt for assertions.
    """

    def __init__(self, replies: list[str] | None = None) -> None:
        self.replies: list[str] = list(replies or [])
        self.calls: list[tuple[str, str]] = []
        self.raises: Exception | None = None

    async def complete(
        self, system: str, user: str, *, temperature: float = 0.0
    ) -> str:
        self.calls.append((system, user))
        if self.raises is not None:
            raise self.raises
        if not self.replies:
            return "{}"
        return self.replies.pop(0)


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def sample_rows() -> list[dict[str, Any]]:
    return [
        {"product_name": "Widget A", "total_sales": 1420},
        {"product_name": "Widget B", "total_sales": 980},
        {"product_name": "Widget C", "total_sales": 310},
    ]
