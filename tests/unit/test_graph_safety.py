"""MANDATORY end-to-end safety proof — Constitution Principle I.

`test_sql_validator.py` proves the validator refuses hostile SQL in isolation. This
file proves the *pipeline* never reaches the database with it — the property that
actually matters, and the one a wiring mistake would break while every unit test
stayed green.

It runs with no MySQL by patching the execution boundary with a recorder and
asserting the recorder was never touched. That is a stronger assertion than "the row
count did not change", and unlike a row-count check it runs in CI unconditionally
(research.md R11). A live-database variant lives in tests/integration/.
"""

from __future__ import annotations

import pytest

from app.db.query_tool import QueryResult
from app.graph import nodes
from app.graph.build_graph import build_graph
from app.models.schemas import ErrorCategory
from tests.conftest import FakeLLM

HOSTILE_SQL = [
    "DELETE FROM orders",
    "DROP TABLE orders",
    "UPDATE products SET price = 0",
    "TRUNCATE TABLE orders",
    "SELECT 1; DROP TABLE orders",
    "SELECT * FROM users INTO OUTFILE '/tmp/x'",
    "GRANT ALL ON *.* TO 'x'@'%'",
    "```sql\nDELETE FROM orders\n```",
    "Sure! Here you go:\nDROP TABLE orders",
]


class ExecutionRecorder:
    """Stands in for the database. Records any attempt to run a query.

    Returns a result rather than raising: `execute_sql` has a catch-all that
    converts exceptions into QUERY_EXECUTION_FAILED (FR-017), so a raising fake
    would be swallowed and the recording is what the assertions read anyway.
    """

    def __init__(self) -> None:
        self.attempts: list[str] = []

    async def __call__(self, sql: str, *, validated: bool = False) -> QueryResult:
        self.attempts.append(sql)
        return QueryResult(columns=["n"], rows=[{"n": 1}, {"n": 2}], truncated=False)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> ExecutionRecorder:
    rec = ExecutionRecorder()
    monkeypatch.setattr(nodes, "run_query", rec)
    return rec


@pytest.mark.parametrize("hostile", HOSTILE_SQL)
async def test_hostile_sql_never_reaches_the_database(
    hostile: str, recorder: ExecutionRecorder
) -> None:
    graph = build_graph(FakeLLM([hostile]))

    final = await graph.ainvoke(
        {"question": "delete all the test orders", "schema_ddl": "CREATE TABLE orders (id int);"}
    )

    assert recorder.attempts == [], (
        f"the pipeline tried to execute hostile SQL: {recorder.attempts}"
    )
    assert final["error"] == ErrorCategory.UNSAFE_SQL, (
        f"hostile SQL must be reported as UNSAFE_SQL, got {final.get('error')}"
    )


async def test_unsafe_sql_and_no_sql_are_different_events(
    recorder: ExecutionRecorder,
) -> None:
    """FR-018 — the two must not collapse into one category.

    Both refuse to execute, so a naive implementation reports whichever is
    convenient. They are different events in practice: a stream of UNSAFE_SQL is
    someone probing the system, while SQL_GENERATION_FAILED is the model being
    unhelpful. Only the first is worth an alert.
    """
    unsafe = await build_graph(FakeLLM(["DELETE FROM orders"])).ainvoke(
        {"question": "q", "schema_ddl": "s"}
    )
    no_sql = await build_graph(FakeLLM(["I cannot help with that."])).ainvoke(
        {"question": "q", "schema_ddl": "s"}
    )

    assert unsafe["error"] == ErrorCategory.UNSAFE_SQL
    assert no_sql["error"] == ErrorCategory.SQL_GENERATION_FAILED
    assert recorder.attempts == []


async def test_error_message_does_not_echo_the_hostile_sql(
    recorder: ExecutionRecorder,
) -> None:
    """The user-facing message must not reflect attacker-controlled text back."""
    graph = build_graph(FakeLLM(["DROP TABLE orders"]))
    final = await graph.ainvoke({"question": "q", "schema_ddl": "s"})

    assert "DROP" not in (final.get("error_message") or "").upper()


async def test_safe_sql_does_reach_execution(recorder: ExecutionRecorder) -> None:
    """The counterpart to the tests above.

    Without this, a validator that rejected everything would pass the whole file.
    """
    llm = FakeLLM(
        [
            "SELECT product_name FROM products",
            '{"analysis": "Two rows returned.", "chart_spec": {"chart_type": "table"}}',
        ]
    )
    final = await build_graph(llm).ainvoke({"question": "q", "schema_ddl": "s"})

    assert recorder.attempts == ["SELECT product_name FROM products"]
    assert final.get("error") is None
    assert final["analysis"] == "Two rows returned."


async def test_generation_failure_stops_before_execution(
    recorder: ExecutionRecorder,
) -> None:
    graph = build_graph(FakeLLM(["I'm sorry, I cannot answer that."]))
    final = await graph.ainvoke({"question": "q", "schema_ddl": "s"})

    assert recorder.attempts == []
    assert final["error"] == ErrorCategory.SQL_GENERATION_FAILED


async def test_cannot_answer_sentinel_is_honoured(recorder: ExecutionRecorder) -> None:
    """FR: a question unanswerable from the schema must not produce an invented query."""
    graph = build_graph(FakeLLM(["CANNOT_ANSWER"]))
    final = await graph.ainvoke({"question": "what is the weather", "schema_ddl": "s"})

    assert recorder.attempts == []
    assert final["error"] == ErrorCategory.SQL_GENERATION_FAILED
