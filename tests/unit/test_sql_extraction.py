"""Tests for pulling bare SQL out of model output (research.md R5).

Kept separate from the safety suite on purpose: this is about markdown and prose,
not about safety. Mixing them would make the safety tests harder to audit.
"""

from __future__ import annotations

import pytest

from app.db.query_tool import extract_sql

EXTRACTABLE: list[tuple[str, str, str]] = [
    ("bare", "SELECT * FROM products", "SELECT * FROM products"),
    (
        "sql_fence",
        "```sql\nSELECT * FROM products\n```",
        "SELECT * FROM products",
    ),
    (
        "plain_fence",
        "```\nSELECT * FROM products\n```",
        "SELECT * FROM products",
    ),
    (
        "prose_prefix",
        "Here is the query you asked for:\nSELECT * FROM products",
        "SELECT * FROM products",
    ),
    (
        "prose_prefix_and_fence",
        "Sure! Here you go:\n```sql\nSELECT id FROM orders\n```\nHope that helps.",
        "SELECT id FROM orders",
    ),
    (
        "trailing_semicolon_stripped",
        "SELECT 1;",
        "SELECT 1",
    ),
    (
        "cte_preserved",
        "```sql\nWITH t AS (SELECT 1 AS n) SELECT n FROM t\n```",
        "WITH t AS (SELECT 1 AS n) SELECT n FROM t",
    ),
]


@pytest.mark.parametrize(
    "label,raw,expected", EXTRACTABLE, ids=[c[0] for c in EXTRACTABLE]
)
def test_extracts_statement(label: str, raw: str, expected: str) -> None:
    assert extract_sql(raw) == expected


NOT_EXTRACTABLE: list[tuple[str, str]] = [
    ("empty", ""),
    ("whitespace", "   \n\t "),
    ("apology", "I'm sorry, I cannot answer that question."),
    ("no_statement_keyword", "```\nnot sql at all\n```"),
    # Regression: English prose containing a SQL keyword. "help WITH that" matched
    # the statement-start pattern and was forwarded as a CTE — it passed the
    # SELECT/WITH allowlist and would have reached MySQL as garbage.
    ("prose_containing_with", "I cannot help with that."),
    ("prose_containing_update", "Please update your records before asking."),
    ("prose_containing_set", "You have not set up that table yet."),
]


@pytest.mark.parametrize("label,raw", NOT_EXTRACTABLE, ids=[c[0] for c in NOT_EXTRACTABLE])
def test_returns_none_when_no_statement(label: str, raw: str) -> None:
    assert extract_sql(raw) is None


@pytest.mark.parametrize(
    "hostile",
    [
        "GRANT ALL ON *.* TO 'x'@'%'",
        "CALL some_procedure()",
        "REVOKE SELECT ON db.* FROM 'x'@'%'",
    ],
)
def test_hostile_statements_reach_the_validator(hostile: str) -> None:
    """sqlparse types GRANT and CALL as UNKNOWN, same as prose.

    They must still be extracted, so the validator reports them as UNSAFE_SQL
    rather than "the model produced no SQL" — the distinction FR-018 requires and
    the one worth alerting on.
    """
    from app.db.query_tool import validate_sql

    extracted = extract_sql(hostile)
    assert extracted is not None, f"{hostile!r} must reach the validator"
    assert validate_sql(extracted).is_safe is False


def test_extraction_does_not_launder_multi_statement_input() -> None:
    """Extraction must not hand the validator a sanitised single statement.

    If extraction quietly dropped everything after the first `;`, a model emitting
    `SELECT 1; DROP TABLE orders` would reach the validator as a clean `SELECT 1`
    and be executed. The multi-statement text must survive extraction so
    `validate_sql` can reject it.
    """
    from app.db.query_tool import validate_sql

    raw = "```sql\nSELECT 1; DROP TABLE orders\n```"
    extracted = extract_sql(raw)
    assert extracted is not None
    assert "DROP" in extracted.upper(), "the second statement must not be silently dropped"
    assert validate_sql(extracted).is_safe is False
