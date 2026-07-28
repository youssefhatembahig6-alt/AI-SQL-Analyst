"""POST /ask — the primary path (User Story 1)."""

from __future__ import annotations

from typing import Callable

from httpx import AsyncClient

from app.db.query_tool import QueryResult
from tests.conftest import FakeLLM
from tests.integration.conftest import analysis_reply

GOOD_SQL = "SELECT product_name, SUM(qty) AS total_sales FROM order_items GROUP BY product_name"


async def test_happy_path_returns_the_five_field_contract(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    install_graph(FakeLLM([GOOD_SQL, analysis_reply()]))

    response = await client.post("/ask", json={"question": "Show the best-selling products"})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"sql", "columns", "rows", "analysis", "chart_spec"}
    assert body["sql"] == GOOD_SQL
    assert body["columns"] == ["product_name", "total_sales"]
    assert len(body["rows"]) == 2
    assert "1,420" in body["analysis"]
    assert body["chart_spec"]["chart_type"] == "bar"


async def test_chart_columns_exist_in_the_result(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """FR-013 holds even when the model suggests a nonexistent column."""
    bad_chart = (
        '{"analysis": "Two products returned, led by Widget A.", '
        '"chart_spec": {"chart_type": "bar", "x": "does_not_exist", "y": "total_sales"}}'
    )
    install_graph(FakeLLM([GOOD_SQL, bad_chart]))

    response = await client.post("/ask", json={"question": "best sellers"})

    assert response.status_code == 200
    body = response.json()
    referenced = {
        body["chart_spec"].get(k) for k in ("x", "y", "series")
    } - {None}
    assert referenced <= set(body["columns"]), (
        "the model's invalid chart should have been replaced by the fallback"
    )


async def test_empty_result_set_does_not_invent_findings(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """Quickstart V5."""
    stub_query(result=QueryResult(columns=["product_name"], rows=[]))
    empty_reply = (
        '{"analysis": "No matching data was found for that question.", '
        '"chart_spec": {"chart_type": "table"}}'
    )
    install_graph(FakeLLM(["SELECT product_name FROM products WHERE 1=0", empty_reply]))

    response = await client.post("/ask", json={"question": "orders placed in 1970"})

    assert response.status_code == 200
    body = response.json()
    assert body["rows"] == []
    assert body["chart_spec"]["chart_type"] == "table"


async def test_row_cap_is_honoured_and_truncation_reaches_the_prompt(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """FR-009 — 200 rows max, and the analysis step is told about the truncation."""
    rows = [{"product_name": f"p{i}", "total_sales": i} for i in range(200)]
    stub_query(
        result=QueryResult(
            columns=["product_name", "total_sales"], rows=rows, truncated=True
        )
    )
    llm = FakeLLM([GOOD_SQL, analysis_reply("Results were truncated at 200 rows.")])
    install_graph(llm)

    response = await client.post("/ask", json={"question": "list every order"})

    assert response.status_code == 200
    assert len(response.json()["rows"]) == 200

    # The analysis prompt must carry the truncation fact, or the model cannot
    # report it and FR-009's visibility requirement is unmet.
    analysis_prompt = llm.calls[1][1]
    assert "truncated" in analysis_prompt.lower()


async def test_model_prose_instead_of_json_still_produces_a_valid_response(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    """A 7B model often ignores the JSON instruction; that must not fail the request."""
    install_graph(FakeLLM([GOOD_SQL, "Widget A outsells Widget B by roughly 45%."]))

    response = await client.post("/ask", json={"question": "best sellers"})

    assert response.status_code == 200
    body = response.json()
    assert "Widget A" in body["analysis"]
    assert body["chart_spec"]["chart_type"] in {"bar", "line", "table", "pie", "scatter"}


async def test_sql_is_extracted_from_fenced_output(
    client: AsyncClient,
    stub_schema: None,
    stub_query: Callable[..., None],
    install_graph: Callable[[FakeLLM], None],
) -> None:
    install_graph(FakeLLM([f"```sql\n{GOOD_SQL}\n```", analysis_reply()]))

    response = await client.post("/ask", json={"question": "best sellers"})

    assert response.status_code == 200
    assert response.json()["sql"] == GOOD_SQL
