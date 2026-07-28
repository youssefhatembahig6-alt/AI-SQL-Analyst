"""Prompt templates for the two LLM round trips.

These prompts ask for safe output but never *rely* on it. Everything the model
returns is validated in code: SQL by the safety validator, chart columns against
the actual result set. A prompt is guidance, not a security control.
"""

from __future__ import annotations

import json
from typing import Any

SQL_SYSTEM_PROMPT = """\
You are a MySQL expert. You translate a business question into exactly one \
read-only SQL SELECT statement.

Rules:
- Output ONLY the SQL. No prose, no explanation, no markdown fences.
- Produce exactly ONE statement. Never use a semicolon to chain statements.
- The statement MUST begin with SELECT or WITH.
- NEVER use INSERT, UPDATE, DELETE, DROP, ALTER, TRUNCATE, or GRANT. The database \
user is read-only and such a statement will be rejected before it runs.
- Use only tables and columns that appear in the schema below. If the question \
cannot be answered from this schema, reply with exactly: CANNOT_ANSWER
- Prefer explicit column lists over SELECT *.
- Add an ORDER BY when the question implies ranking ("best", "top", "worst").
- Keep the result small: aggregate where the question implies aggregation.

Query shape:
- Do NOT wrap the query in a WITH clause unless it is genuinely necessary. Select
  from the tables directly. A CTE that just re-lists columns is wrong.
- EVERY SELECT must have a FROM clause naming a real table from the schema.
- Only add LIMIT when the question asks for a specific number ("top 5"). A plural
  question ("products", "customers") wants several rows, not one.

Correct:
  SELECT product_name, updated_at FROM products ORDER BY updated_at DESC

Wrong (the CTE has no FROM, so it selects from nothing):
  WITH products AS (SELECT id, product_name, updated_at)
  SELECT * FROM products ORDER BY updated_at DESC
"""

SQL_USER_TEMPLATE = """\
Database schema:

{schema_ddl}

Question: {question}

SQL:"""


ANALYSIS_SYSTEM_PROMPT = """\
You are a data analyst. You are given the results of a SQL query and must \
summarise them.

Reply with ONLY a JSON object, no markdown fences and no prose, in this shape:

{
  "analysis": "<2 to 4 sentences>",
  "chart_spec": {
    "chart_type": "bar" | "line" | "pie" | "scatter" | "table",
    "x": "<column name or null>",
    "y": "<column name or null>",
    "series": "<column name or null>"
  }
}

Rules for "analysis":
- Between 2 and 4 sentences. Refer to the actual numbers in the results.
- If the result set is empty, say plainly that no matching data was found. Do NOT \
invent findings.
- If the results were truncated, say so.

Rules for "chart_spec":
- Use ONLY column names that appear in the provided columns list.
- Use "table" when there is a single row, or no numeric column to plot.
- Use "line" when the x column is a date or time.
- Use "bar" for a categorical comparison.
"""

ANALYSIS_USER_TEMPLATE = """\
Question: {question}

SQL executed: {sql}

Columns: {columns}

Rows ({row_count} returned{truncation_note}):
{rows_json}

JSON:"""


def build_sql_prompt(schema_ddl: str, question: str) -> tuple[str, str]:
    """Return (system, user) for the SQL generation call."""
    return SQL_SYSTEM_PROMPT, SQL_USER_TEMPLATE.format(
        schema_ddl=schema_ddl, question=question
    )


def build_analysis_prompt(
    question: str,
    sql: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    *,
    truncated: bool,
    max_rows_in_prompt: int = 50,
) -> tuple[str, str]:
    """Return (system, user) for the analysis call.

    Only the first `max_rows_in_prompt` rows are sent. FR-014 requires bounding
    this: 200 wide rows can exceed what a 7B model accepts, and the analysis only
    needs a representative sample plus the true row count.
    """
    sample = rows[:max_rows_in_prompt]
    note = ", truncated at the 200-row limit" if truncated else ""
    if len(rows) > max_rows_in_prompt:
        note += f", showing the first {max_rows_in_prompt}"

    user = ANALYSIS_USER_TEMPLATE.format(
        question=question,
        sql=sql,
        columns=", ".join(columns) if columns else "(none)",
        row_count=len(rows),
        truncation_note=note,
        rows_json=json.dumps(sample, indent=2, default=str),
    )
    return ANALYSIS_SYSTEM_PROMPT, user
