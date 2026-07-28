"""Fixtures for endpoint tests.

These drive the real FastAPI app and the real graph over ASGI, with only the two
external boundaries faked: the LLM and the database. Everything in between — the
validator, the graph edges, the error handlers, the response contract — is the
production code path.
"""

from __future__ import annotations

from typing import AsyncIterator, Callable

import pytest
from httpx import ASGITransport, AsyncClient

from app.db.query_tool import QueryResult
from app.graph import nodes
from app.graph.build_graph import build_graph
from app.main import app
from tests.conftest import FakeLLM


@pytest.fixture
def stub_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    """Serve a fixed schema without touching MySQL."""

    async def _ddl() -> str:
        return (
            "CREATE TABLE products (\n  id int NOT NULL,\n  product_name varchar\n);"
        )

    monkeypatch.setattr("app.main.schema_tool.get_schema_ddl", _ddl)


@pytest.fixture
def stub_query(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Install a fake `run_query`, either returning rows or raising."""

    def _install(
        *,
        result: QueryResult | None = None,
        raises: Exception | None = None,
    ) -> None:
        async def _run(sql: str, *, validated: bool = False) -> QueryResult:
            if raises is not None:
                raise raises
            return result or QueryResult(
                columns=["product_name", "total_sales"],
                rows=[
                    {"product_name": "Widget A", "total_sales": 1420},
                    {"product_name": "Widget B", "total_sales": 980},
                ],
            )

        monkeypatch.setattr(nodes, "run_query", _run)

    _install()
    return _install


@pytest.fixture
def install_graph() -> Callable[[FakeLLM], None]:
    """Replace the app's compiled graph with one driven by a scripted LLM."""

    def _install(llm: FakeLLM) -> None:
        app.state.graph = build_graph(llm)

    return _install


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def analysis_reply(text: str = "Widget A leads with 1,420 units, ahead of Widget B at 980. The top two dominate.") -> str:
    return (
        '{"analysis": "' + text + '", '
        '"chart_spec": {"chart_type": "bar", "x": "product_name", "y": "total_sales"}}'
    )
