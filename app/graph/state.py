"""LangGraph state.

A `TypedDict` rather than a Pydantic model: LangGraph merges each node's partial
return into the state dict, and per-merge Pydantic validation fights that. The
Pydantic contract is applied once, at the response boundary, where it belongs.
"""

from __future__ import annotations

from typing import TypedDict

from app.db.query_tool import QueryResult
from app.models.schemas import ChartSpec, ErrorCategory


class AgentState(TypedDict, total=False):
    """Values carried through the graph. See data-model.md section 7."""

    # Inputs
    question: str
    schema_ddl: str

    # generate_sql
    raw_llm_sql: str | None

    # validate_sql
    sql: str | None
    validation_reason: str | None

    # execute_sql
    result: QueryResult | None

    # analyze_result
    analysis: str | None
    chart_spec: ChartSpec | None

    # Set by any node; presence routes the graph straight to END.
    error: ErrorCategory | None
    error_message: str | None
