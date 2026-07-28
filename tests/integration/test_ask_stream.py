"""POST /ask/stream — the endpoint the chat UI drives.

The streaming path must not become a second, laxer contract. These tests hold it
to the same five fields as `/ask` (Constitution Principle II) and check that a
failure arrives as a terminal error event rather than a broken stream.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

import pytest
from httpx import AsyncClient

from app.db.connection import DatabaseUnavailable
from app.llm.client import LLMUnavailableError
from app.main import PIPELINE_STEPS
from app.models.schemas import ErrorCategory
from tests.conftest import FakeLLM
from tests.integration.conftest import analysis_reply

GOOD_SQL = "SELECT product_name, total FROM v"


def parse_events(body: str) -> list[dict[str, Any]]:
    """Decode an SSE body into its JSON payloads."""
    events = []
    for frame in body.split("\n\n"):
        frame = frame.strip()
        if frame.startswith("data:"):
            events.append(json.loads(frame[5:].strip()))
    return events


async def _post(client: AsyncClient, question: str) -> list[dict[str, Any]]:
    response = await client.post("/ask/stream", json={"question": question})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_events(response.text)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


async def test_stream_emits_steps_then_result(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    install_graph(FakeLLM([GOOD_SQL, analysis_reply()]))

    events = await _post(client, "Show the best-selling products")

    assert events[0]["type"] == "steps"
    assert [s["id"] for s in events[0]["steps"]] == [n for n, _ in PIPELINE_STEPS]

    assert [e["type"] for e in events[1:-1]] == ["step_done"] * 4
    assert events[-1]["type"] == "result"


async def test_streamed_result_matches_the_five_field_contract(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """The streaming path must not widen or narrow the contract."""
    install_graph(FakeLLM([GOOD_SQL, analysis_reply()]))

    events = await _post(client, "best sellers")
    data = events[-1]["data"]

    assert set(data) == {"sql", "columns", "rows", "analysis", "chart_spec"}
    assert data["sql"] == GOOD_SQL
    assert data["chart_spec"]["chart_type"] == "bar"


async def test_stream_and_ask_agree(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """Both endpoints run the same graph and must produce the same payload.

    They share `_build_response` precisely so they cannot drift.
    """
    install_graph(FakeLLM([GOOD_SQL, analysis_reply()]))
    plain = (await client.post("/ask", json={"question": "q"})).json()

    install_graph(FakeLLM([GOOD_SQL, analysis_reply()]))
    streamed = (await _post(client, "q"))[-1]["data"]

    assert plain == streamed


async def test_steps_are_announced_before_any_work(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """The UI renders the stepper from the first event; it must arrive up front."""
    install_graph(FakeLLM([GOOD_SQL, analysis_reply()]))

    events = await _post(client, "q")

    assert events[0]["type"] == "steps"
    assert all(set(s) == {"id", "label"} for s in events[0]["steps"])


# ---------------------------------------------------------------------------
# Failures arrive inside the stream
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raises,expected",
    [
        (asyncio.TimeoutError(), ErrorCategory.QUERY_TIMEOUT),
        (DatabaseUnavailable("down"), ErrorCategory.DATABASE_UNAVAILABLE),
        (RuntimeError("Unknown column 'x'"), ErrorCategory.QUERY_EXECUTION_FAILED),
    ],
)
async def test_execution_failures_become_terminal_error_events(
    raises: Exception,
    expected: ErrorCategory,
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    stub_query(raises=raises)
    install_graph(FakeLLM([GOOD_SQL]))

    events = await _post(client, "best sellers")

    assert events[-1]["type"] == "error"
    assert events[-1]["error"] == expected.value
    assert events[-1]["message"]


async def test_unsafe_sql_is_reported_in_the_stream(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    install_graph(FakeLLM(["DROP TABLE orders"]))

    events = await _post(client, "drop the orders table")

    assert events[-1]["type"] == "error"
    assert events[-1]["error"] == ErrorCategory.UNSAFE_SQL.value
    # The rejection must not reflect attacker-controlled text back to the client.
    assert "DROP" not in json.dumps(events).upper().replace("DROPPED", "")


async def test_llm_outage_is_reported_in_the_stream(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    llm = FakeLLM()
    llm.raises = LLMUnavailableError("unreachable")
    install_graph(llm)

    events = await _post(client, "best sellers")

    assert events[-1]["error"] == ErrorCategory.LLM_UNAVAILABLE.value


async def test_exactly_one_terminal_event(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """The UI renders whatever terminal event it sees; two would double-render."""
    stub_query(raises=DatabaseUnavailable("down"))
    install_graph(FakeLLM([GOOD_SQL]))

    events = await _post(client, "q")
    terminal = [e for e in events if e["type"] in {"result", "error"}]

    assert len(terminal) == 1


async def test_blank_question_never_opens_a_stream(client: AsyncClient) -> None:
    """Request validation fires before the generator, so this is a plain 400.

    The UI relies on that: it reads `res.ok` and falls back to a JSON error body.
    """
    response = await client.post("/ask/stream", json={"question": "   "})

    assert response.status_code == 400
    assert response.json()["error"] == ErrorCategory.INVALID_QUESTION.value


async def test_stream_errors_do_not_leak_configuration(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    from app.config import get_settings

    settings = get_settings()
    stub_query(
        raises=RuntimeError(
            f"failed connecting to {settings.mysql_user}:{settings.mysql_password}"
            f"@{settings.mysql_host}"
        )
    )
    install_graph(FakeLLM([GOOD_SQL]))

    response = await client.post("/ask/stream", json={"question": "q"})

    for secret in (settings.mysql_password, settings.llm_endpoint_url):
        assert secret not in response.text


# ---------------------------------------------------------------------------
# UI assets
# ---------------------------------------------------------------------------


async def test_ui_is_served_at_root(client: AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    assert "AI SQL Analyst" in response.text


@pytest.mark.parametrize("asset", ["/static/app.js", "/static/charts.js", "/static/styles.css"])
async def test_static_assets_are_served(client: AsyncClient, asset: str) -> None:
    """Regression: the mount was previously conditional on the directory existing at
    import time, so the page loaded while every asset 404'd — with no error logged."""
    response = await client.get(asset)

    assert response.status_code == 200
    assert len(response.content) > 0


async def test_api_routes_are_not_shadowed_by_the_ui(client: AsyncClient) -> None:
    """The UI mount must not swallow the documented API surface."""
    assert (await client.get("/health")).status_code == 200
    assert (await client.get("/openapi.json")).status_code == 200
