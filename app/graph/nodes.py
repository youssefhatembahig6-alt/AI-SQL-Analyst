"""LangGraph node implementations.

One function per node, each returning a partial state update. A node that sets
`error` causes the graph to route straight to END (see `build_graph`).

The nodes deliberately contain no control flow between themselves — the edges in
`build_graph.py` are the only thing that decides what runs next, which is what makes
the safety gate auditable (Constitution Principle IV).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, datetime
from typing import Any

from app.db.connection import DatabaseUnavailable
from app.db.query_tool import (
    QueryResult,
    extract_sql,
    run_query,
    validate_sql,
)
from app.graph.state import AgentState
from app.llm.client import LLMClient, LLMUnavailableError, get_llm_client
from app.llm.prompts import build_analysis_prompt, build_sql_prompt
from app.models.schemas import ChartSpec, ChartType, ErrorCategory

logger = logging.getLogger(__name__)

_CANNOT_ANSWER = "CANNOT_ANSWER"

_TEMPORAL_HINTS = ("date", "time", "day", "month", "year", "week", "quarter")


def _fail(category: ErrorCategory, message: str) -> AgentState:
    return {"error": category, "error_message": message}


# ---------------------------------------------------------------------------
# generate_sql
# ---------------------------------------------------------------------------


async def generate_sql(state: AgentState, client: LLMClient | None = None) -> AgentState:
    """Ask the model for a single read-only statement."""
    llm = client or get_llm_client()
    system, user = build_sql_prompt(state["schema_ddl"], state["question"])

    try:
        raw = await llm.complete(system, user, temperature=0.0)
    except LLMUnavailableError as exc:
        return _fail(ErrorCategory.LLM_UNAVAILABLE, str(exc))

    if _CANNOT_ANSWER in raw.upper():
        return _fail(
            ErrorCategory.SQL_GENERATION_FAILED,
            "That question cannot be answered from the available data.",
        )

    return {"raw_llm_sql": raw}


# ---------------------------------------------------------------------------
# validate_sql — the safety gate
# ---------------------------------------------------------------------------


async def validate_sql_node(state: AgentState) -> AgentState:
    """Extract a statement and check it against the safety rules.

    Nothing may reach `execute_sql` without passing through here.
    """
    raw = state.get("raw_llm_sql") or ""
    candidate = extract_sql(raw)
    if candidate is None:
        logger.info("No statement could be extracted from model output")
        return _fail(
            ErrorCategory.SQL_GENERATION_FAILED,
            "The language model did not produce a usable SQL query.",
        )

    result = validate_sql(candidate)
    if not result.is_safe:
        logger.warning("Rejected unsafe SQL: %s", result.reason)
        return _fail(
            ErrorCategory.UNSAFE_SQL,
            "The generated query was rejected because it is not a safe, "
            "read-only statement.",
        )

    return {"sql": result.sql, "validation_reason": None}


# ---------------------------------------------------------------------------
# execute_sql
# ---------------------------------------------------------------------------


async def execute_sql(state: AgentState) -> AgentState:
    """Run the validated statement."""
    sql = state.get("sql")
    if not sql:
        # Unreachable via the graph; a guard against future rewiring.
        return _fail(ErrorCategory.INTERNAL_ERROR, "No validated query to execute.")

    try:
        result = await run_query(sql, validated=True)
    except asyncio.TimeoutError:
        return _fail(
            ErrorCategory.QUERY_TIMEOUT,
            "The query took too long and was stopped.",
        )
    except DatabaseUnavailable:
        return _fail(
            ErrorCategory.DATABASE_UNAVAILABLE, "The database is unavailable."
        )
    except Exception as exc:  # noqa: BLE001 — driver errors are the expected case
        # Driver messages can embed connection details, so only the type is logged
        # and a generic message is returned (FR-020).
        logger.info("Query execution failed: %s", type(exc).__name__)
        return _fail(
            ErrorCategory.QUERY_EXECUTION_FAILED,
            "The generated query could not be executed against the database.",
        )

    return {"result": result}


# ---------------------------------------------------------------------------
# analyze_result
# ---------------------------------------------------------------------------


def _is_numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _looks_temporal(column: str, sample: Any) -> bool:
    if isinstance(sample, (date, datetime)):
        return True
    lowered = column.lower()
    if any(hint in lowered for hint in _TEMPORAL_HINTS):
        return True
    if isinstance(sample, str):
        return bool(re.match(r"^\d{4}-\d{2}(-\d{2})?", sample))
    return False


def build_chart_spec_fallback(result: QueryResult) -> ChartSpec:
    """Derive a chart from the result set alone (research.md R8).

    Used when the model's JSON is unparseable or names a column that does not
    exist. Since FR-013 forces us to validate the model's suggestion in code
    anyway, generating one from the same rules costs nothing and turns a hard
    failure into a slightly less clever chart.
    """
    if not result.rows or not result.columns:
        return ChartSpec(chart_type="table")

    first = result.rows[0]
    numeric = [c for c in result.columns if _is_numeric(first.get(c))]
    non_numeric = [c for c in result.columns if c not in numeric]

    if len(result.rows) == 1 or not numeric:
        return ChartSpec(chart_type="table")

    x = non_numeric[0] if non_numeric else result.columns[0]
    y = next((c for c in numeric if c != x), numeric[0])

    chart_type: ChartType
    if _looks_temporal(x, first.get(x)):
        chart_type = "line"
    elif len(result.rows) <= 25:
        chart_type = "bar"
    else:
        # A 200-bar chart is unreadable; past ~25 categories a line reads better.
        chart_type = "line"

    return ChartSpec(chart_type=chart_type, x=x, y=y)


def _parse_analysis_json(raw: str) -> dict[str, Any] | None:
    """Parse the model's JSON leniently: strip fences, take first { to last }."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.IGNORECASE | re.DOTALL)
    if fence:
        text = fence.group(1).strip()

    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _column_is_numeric(result: QueryResult, column: str) -> bool:
    """Whether a column holds plottable numbers in every non-null row."""
    seen = False
    for row in result.rows:
        value = row.get(column)
        if value is None:
            continue
        if not _is_numeric(value):
            return False
        seen = True
    return seen


def _coerce_chart_spec(payload: Any, result: QueryResult) -> ChartSpec | None:
    """Validate the model's chart suggestion against the real result set.

    Two checks, both needed:

    * every referenced column exists (FR-013), and
    * the y column actually holds numbers.

    The second matters because the first passes for nonsense like plotting a
    country name on the y-axis of a bar chart — a real column, but nothing to
    measure. That produced a chart the client could not draw at all.
    """
    if not isinstance(payload, dict):
        return None
    try:
        spec = ChartSpec.model_validate(payload)
    except Exception:  # noqa: BLE001 — any invalid shape falls back
        return None

    if spec.chart_type == "table":
        return spec

    known = set(result.columns)
    if any(column not in known for column in spec.referenced_columns()):
        logger.info("Model suggested a chart referencing unknown columns; using fallback")
        return None

    if not spec.y or not _column_is_numeric(result, spec.y):
        logger.info(
            "Model suggested %r as the y-axis but it is not numeric; using fallback",
            spec.y,
        )
        return None

    if spec.chart_type == "scatter" and (
        not spec.x or not _column_is_numeric(result, spec.x)
    ):
        return None

    return spec


async def analyze_result(state: AgentState, client: LLMClient | None = None) -> AgentState:
    """Summarise the results and recommend a chart."""
    result = state.get("result")
    if result is None:
        return _fail(ErrorCategory.INTERNAL_ERROR, "No results to analyse.")

    llm = client or get_llm_client()
    system, user = build_analysis_prompt(
        question=state["question"],
        sql=state.get("sql") or "",
        columns=result.columns,
        rows=result.rows,
        truncated=result.truncated,
    )

    try:
        raw = await llm.complete(system, user, temperature=0.2)
    except LLMUnavailableError as exc:
        # No fallback for the prose: an invented analysis is worse than an error.
        return _fail(ErrorCategory.LLM_UNAVAILABLE, str(exc))

    parsed = _parse_analysis_json(raw)

    analysis: str | None = None
    chart: ChartSpec | None = None
    if parsed is not None:
        candidate = parsed.get("analysis")
        if isinstance(candidate, str) and candidate.strip():
            analysis = candidate.strip()
        chart = _coerce_chart_spec(parsed.get("chart_spec"), result)

    if analysis is None:
        # The model returned prose instead of JSON — usable as the analysis itself,
        # provided it is not empty.
        stripped = raw.strip()
        analysis = stripped if stripped else "The query returned the results shown."

    if chart is None:
        chart = build_chart_spec_fallback(result)

    return {"analysis": analysis, "chart_spec": chart}
