"""Failure handling (User Story 2).

Every failure must be categorised, safe to show, and non-fatal to the service.
"""

from __future__ import annotations

import asyncio
from typing import Callable

import pytest
from httpx import AsyncClient

from app.config import get_settings
from app.db.connection import DatabaseUnavailable
from app.llm.client import LLMUnavailableError
from app.models.schemas import ERROR_STATUS, ErrorCategory
from tests.conftest import FakeLLM
from tests.integration.conftest import analysis_reply

GOOD_SQL = "SELECT product_name FROM products"


# ---------------------------------------------------------------------------
# One test per ErrorCategory reachable through /ask
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
async def test_blank_question_is_rejected_without_calling_dependencies(
    blank: str,
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """FR-002, quickstart V11 — no MySQL and no LLM call for a blank question."""
    llm = FakeLLM([GOOD_SQL, analysis_reply()])
    install_graph(llm)

    response = await client.post("/ask", json={"question": blank})

    assert response.status_code == ERROR_STATUS[ErrorCategory.INVALID_QUESTION]
    assert response.json()["error"] == ErrorCategory.INVALID_QUESTION.value
    assert llm.calls == [], "a blank question must not reach the language model"


async def test_overlong_question_is_rejected(client: AsyncClient) -> None:
    response = await client.post("/ask", json={"question": "x" * 1001})
    assert response.status_code == 400
    assert response.json()["error"] == ErrorCategory.INVALID_QUESTION.value


async def test_unsafe_sql_returns_a_safety_rejection(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    install_graph(FakeLLM(["DELETE FROM orders"]))

    response = await client.post("/ask", json={"question": "delete the test orders"})

    assert response.status_code == ERROR_STATUS[ErrorCategory.UNSAFE_SQL]
    assert response.json()["error"] == ErrorCategory.UNSAFE_SQL.value


async def test_unusable_model_output_returns_generation_failure(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    install_graph(FakeLLM(["I'm sorry, I don't know how to answer that."]))

    response = await client.post("/ask", json={"question": "how tall is the sky"})

    assert response.status_code == ERROR_STATUS[ErrorCategory.SQL_GENERATION_FAILED]
    assert response.json()["error"] == ErrorCategory.SQL_GENERATION_FAILED.value


async def test_database_error_returns_execution_failure(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    stub_query(raises=RuntimeError("Unknown column 'nope' in 'field list'"))
    install_graph(FakeLLM([GOOD_SQL]))

    response = await client.post("/ask", json={"question": "best sellers"})

    assert response.status_code == ERROR_STATUS[ErrorCategory.QUERY_EXECUTION_FAILED]
    assert response.json()["error"] == ErrorCategory.QUERY_EXECUTION_FAILED.value


async def test_timeout_returns_query_timeout(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    stub_query(raises=asyncio.TimeoutError())
    install_graph(FakeLLM([GOOD_SQL]))

    response = await client.post("/ask", json={"question": "cross join everything"})

    assert response.status_code == ERROR_STATUS[ErrorCategory.QUERY_TIMEOUT]
    assert response.json()["error"] == ErrorCategory.QUERY_TIMEOUT.value


async def test_unreachable_database_is_distinct_from_a_query_error(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    stub_query(raises=DatabaseUnavailable("down"))
    install_graph(FakeLLM([GOOD_SQL]))

    response = await client.post("/ask", json={"question": "best sellers"})

    assert response.status_code == ERROR_STATUS[ErrorCategory.DATABASE_UNAVAILABLE]
    assert response.json()["error"] == ErrorCategory.DATABASE_UNAVAILABLE.value


async def test_unreachable_llm_is_distinct_from_a_database_failure(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """Quickstart V10, FR-018."""
    llm = FakeLLM()
    llm.raises = LLMUnavailableError("The language model service is unreachable.")
    install_graph(llm)

    response = await client.post("/ask", json={"question": "best sellers"})

    assert response.status_code == ERROR_STATUS[ErrorCategory.LLM_UNAVAILABLE]
    assert response.json()["error"] == ErrorCategory.LLM_UNAVAILABLE.value


async def test_llm_failure_during_analysis_is_also_reported(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """The tunnel can die between the two round trips.

    There is no fallback for the prose: an invented analysis is worse than an error.
    """

    class DiesOnSecondCall(FakeLLM):
        async def complete(self, system: str, user: str, *, temperature: float = 0.0) -> str:
            self.calls.append((system, user))
            if len(self.calls) == 1:
                return GOOD_SQL
            raise LLMUnavailableError("gone")

    install_graph(DiesOnSecondCall())

    response = await client.post("/ask", json={"question": "best sellers"})

    assert response.status_code == ERROR_STATUS[ErrorCategory.LLM_UNAVAILABLE]


# ---------------------------------------------------------------------------
# Message hygiene (FR-020)
# ---------------------------------------------------------------------------


def _secret_fragments() -> list[str]:
    """Whatever the *current* configuration treats as sensitive.

    Read from settings rather than hardcoded, so this keeps testing the real
    credentials once a developer has a `.env` — hardcoded dummy values would make
    the assertion vacuously true exactly when it matters most.
    """
    settings = get_settings()
    return [
        settings.mysql_password,
        settings.mysql_user,
        settings.mysql_host,
        settings.llm_endpoint_url,
    ]


async def test_error_messages_never_leak_credentials_or_endpoints(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """Raw driver and transport exception text embeds the DSN and the ngrok URL."""
    settings = get_settings()
    stub_query(
        raises=RuntimeError(
            f"connection to {settings.mysql_user}:{settings.mysql_password}"
            f"@{settings.mysql_host}/{settings.mysql_database} failed"
        )
    )
    install_graph(FakeLLM([GOOD_SQL]))

    response = await client.post("/ask", json={"question": "best sellers"})
    body = response.text

    for fragment in _secret_fragments():
        assert fragment not in body, f"error body leaked {fragment!r}: {body}"


async def test_unsafe_rejection_does_not_echo_the_generated_sql(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    install_graph(FakeLLM(["DROP TABLE orders"]))

    response = await client.post("/ask", json={"question": "drop the orders table"})

    assert "DROP" not in response.text.upper()


# ---------------------------------------------------------------------------
# Resilience (FR-019, SC-009)
# ---------------------------------------------------------------------------


async def test_service_survives_every_failure_mode_in_sequence(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """Quickstart V12 — run the whole failure gauntlet, then a good request."""
    failures = [
        (FakeLLM(["DELETE FROM orders"]), None),
        (FakeLLM(["DROP TABLE orders"]), None),
        (FakeLLM(["not sql at all"]), None),
        (FakeLLM([GOOD_SQL]), asyncio.TimeoutError()),
        (FakeLLM([GOOD_SQL]), DatabaseUnavailable("down")),
        (FakeLLM([GOOD_SQL]), RuntimeError("bad column")),
    ]

    for llm, raises in failures:
        stub_query(raises=raises)
        install_graph(llm)
        response = await client.post("/ask", json={"question": "something"})
        assert response.status_code >= 400
        assert "error" in response.json()

    # And the service still works.
    stub_query()
    install_graph(FakeLLM([GOOD_SQL, analysis_reply()]))
    ok = await client.post("/ask", json={"question": "Show the best-selling products"})

    assert ok.status_code == 200, "the service did not recover after the failure sequence"
    assert set(ok.json()) == {"sql", "columns", "rows", "analysis", "chart_spec"}
