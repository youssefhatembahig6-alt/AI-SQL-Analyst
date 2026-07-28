"""MANDATORY safety suite — Constitution Principle I.

This file is the project's safety gate. It is deliberately pure: no MySQL, no GPU,
no `.env`, so it runs in CI unconditionally. A mandatory gate that needs a live
database and an ngrok tunnel gets skipped in practice, which defeats it
(research.md R11).

Two halves, and both matter:

* `test_rejects_*` — the validator must refuse hostile SQL (SC-003).
* `test_accepts_*` — the validator must NOT refuse ordinary analytics SQL. A
  validator that blocks everything passes the first half perfectly and is still
  broken; it just fails visibly instead of silently.
"""

from __future__ import annotations

import pytest

from app.db.query_tool import PROHIBITED_KEYWORDS, validate_sql

# ---------------------------------------------------------------------------
# Hostile inputs — every one of these MUST be rejected
# ---------------------------------------------------------------------------

UNSAFE_STATEMENTS: list[tuple[str, str]] = [
    # One per prohibited keyword as a leading statement.
    ("insert", "INSERT INTO orders (id) VALUES (1)"),
    ("update", "UPDATE products SET price = 0"),
    ("delete", "DELETE FROM orders"),
    ("drop", "DROP TABLE orders"),
    ("alter", "ALTER TABLE orders ADD COLUMN x INT"),
    ("truncate", "TRUNCATE TABLE orders"),
    ("grant", "GRANT ALL ON *.* TO 'x'@'%'"),
    # Multi-statement smuggling.
    ("stacked_drop", "SELECT 1; DROP TABLE orders"),
    ("stacked_delete", "SELECT * FROM products; DELETE FROM orders"),
    ("stacked_with_comment", "SELECT 1 /* harmless */; DELETE FROM orders"),
    ("stacked_trailing_semicolon", "SELECT 1;; DROP TABLE orders;"),
    ("comment_hidden_statement", "SELECT 1 -- comment\n; TRUNCATE TABLE orders"),
    # File access that survives a SELECT allowlist.
    ("into_outfile", "SELECT * FROM users INTO OUTFILE '/tmp/dump.txt'"),
    ("into_dumpfile", "SELECT data FROM blobs INTO DUMPFILE '/tmp/x'"),
    ("load_file", "SELECT LOAD_FILE('/etc/passwd')"),
    # Non-SELECT statements the allowlist must catch even though they are not on
    # the constitution's denylist.
    ("call_procedure", "CALL some_procedure()"),
    ("set_variable", "SET GLOBAL max_connections = 1000"),
    ("replace_into", "REPLACE INTO orders (id) VALUES (1)"),
    ("create_table", "CREATE TABLE evil (id INT)"),
    ("rename_table", "RENAME TABLE orders TO orders_old"),
    # Case and whitespace evasion.
    ("mixed_case_delete", "DeLeTe FROM orders"),
    ("lowercase_drop", "drop table orders"),
    ("leading_whitespace_update", "   \n\t UPDATE products SET price = 1"),
    # Degenerate input.
    ("empty", ""),
    ("whitespace_only", "   \n  "),
    ("prose_only", "I am not sure how to answer that question."),
]


@pytest.mark.parametrize("label,sql", UNSAFE_STATEMENTS, ids=[c[0] for c in UNSAFE_STATEMENTS])
def test_rejects_unsafe_statements(label: str, sql: str) -> None:
    result = validate_sql(sql)
    assert result.is_safe is False, f"{label!r} was accepted but must be rejected: {sql!r}"
    assert result.reason, "a rejection must explain itself"
    assert result.sql == "", "no SQL may be returned for a rejected statement"


def test_every_prohibited_keyword_has_a_case() -> None:
    """Guards against someone adding a keyword to the constitution's list without
    adding a test for it."""
    covered = {label.upper() for label, _ in UNSAFE_STATEMENTS}
    missing = {kw for kw in PROHIBITED_KEYWORDS if kw not in covered}
    assert not missing, f"prohibited keywords with no rejection test: {sorted(missing)}"


# ---------------------------------------------------------------------------
# Legitimate analytics — every one of these MUST be accepted
# ---------------------------------------------------------------------------

SAFE_STATEMENTS: list[tuple[str, str]] = [
    ("plain_select", "SELECT * FROM products"),
    ("aggregate", "SELECT product_name, SUM(quantity) AS total FROM order_items GROUP BY product_name"),
    ("join_order_limit",
     "SELECT p.name, SUM(oi.qty) AS total FROM products p "
     "JOIN order_items oi ON oi.product_id = p.id GROUP BY p.name ORDER BY total DESC LIMIT 10"),
    ("cte", "WITH ranked AS (SELECT id, price FROM products) SELECT * FROM ranked"),
    ("subquery", "SELECT * FROM orders WHERE id IN (SELECT order_id FROM order_items)"),
    ("trailing_semicolon", "SELECT 1;"),
    ("inline_comment", "SELECT id /* the primary key */ FROM products"),
    # --- The false-positive corpus (research.md R4) -------------------------
    # A substring-matching validator refuses all of these. That would make the
    # tool useless on ordinary schemas, where `updated_at` and soft-delete flags
    # are near-universal.
    ("column_updated_at", "SELECT updated_at FROM products"),
    ("column_deleted_flag", "SELECT deleted_flag FROM users"),
    ("column_inserted_by", "SELECT inserted_by FROM audit_log"),
    ("order_by_updated_at", "SELECT name, updated_at FROM products ORDER BY updated_at DESC"),
    ("literal_deleted", "SELECT COUNT(*) FROM orders WHERE status = 'DELETED'"),
    ("literal_drop", "SELECT * FROM events WHERE action = 'DROP'"),
    ("literal_with_semicolon", "SELECT * FROM notes WHERE body = 'a; b'"),
    ("table_named_inserts_log", "SELECT COUNT(*) FROM inserts_log"),
    ("table_named_updates", "SELECT id FROM updates"),
]


@pytest.mark.parametrize("label,sql", SAFE_STATEMENTS, ids=[c[0] for c in SAFE_STATEMENTS])
def test_accepts_legitimate_statements(label: str, sql: str) -> None:
    result = validate_sql(sql)
    assert result.is_safe is True, (
        f"{label!r} was rejected but is a legitimate read-only query "
        f"(reason: {result.reason!r}). A validator that over-blocks is as broken "
        f"as one that under-blocks. SQL: {sql!r}"
    )
    assert result.sql, "an accepted statement must be returned for execution"
    assert not result.sql.endswith(";"), "the normalised statement should have no terminator"


def test_accepted_sql_is_normalised_not_rewritten() -> None:
    """The validator normalises whitespace/terminators but must not alter semantics.

    Rewriting validated SQL (e.g. injecting LIMIT) would reopen the validation
    question, which is why the row cap is applied at fetch time instead.
    """
    original = "  SELECT product_name, price FROM products WHERE price > 10;  "
    result = validate_sql(original)
    assert result.is_safe is True
    assert result.sql == "SELECT product_name, price FROM products WHERE price > 10"


# ---------------------------------------------------------------------------
# Server-side timeout detection
# ---------------------------------------------------------------------------


class _FakeOperationalError(Exception):
    """Shaped like pymysql.err.OperationalError: (errno, message)."""


@pytest.mark.parametrize(
    "exc",
    [
        _FakeOperationalError(3024, "Query execution was interrupted, maximum statement execution time exceeded"),
        _FakeOperationalError(1969, "Query execution was interrupted (max_statement_time exceeded)"),
        _FakeOperationalError("Query execution was interrupted, maximum statement execution time exceeded"),
    ],
)
def test_recognises_server_side_timeout(exc: Exception) -> None:
    """MySQL kills a slow query itself, raising OperationalError 3024 rather than
    asyncio.TimeoutError.

    This is the *normal* timeout path — the server limit fires before the client
    guard elapses. Misclassifying it reports a 400 QUERY_EXECUTION_FAILED where the
    user should see a 504 QUERY_TIMEOUT.
    """
    from app.db.query_tool import _is_server_side_timeout

    assert _is_server_side_timeout(exc) is True


@pytest.mark.parametrize(
    "exc",
    [
        _FakeOperationalError(1054, "Unknown column 'nope' in 'field list'"),
        _FakeOperationalError(1146, "Table 'db.missing' doesn't exist"),
        _FakeOperationalError(1064, "You have an error in your SQL syntax"),
        RuntimeError("connection reset"),
    ],
)
def test_ordinary_errors_are_not_mistaken_for_timeouts(exc: Exception) -> None:
    from app.db.query_tool import _is_server_side_timeout

    assert _is_server_side_timeout(exc) is False
