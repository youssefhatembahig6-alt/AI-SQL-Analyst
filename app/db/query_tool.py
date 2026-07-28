"""SQL extraction, safety validation, and execution.

This module is the enforcement point for Constitution Principle I. The validator
below is the most safety-critical function in the codebase; read research.md R4
before changing it.

Layering note: `validate_sql` and `extract_sql` are pure — no database, no I/O, no
settings lookup — so the mandatory safety suite runs with no MySQL and no GPU.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final

import sqlparse
from sqlparse.sql import Token
from sqlparse.tokens import Comment, Keyword, Name, String

from app.config import get_settings

logger = logging.getLogger(__name__)

#: Operations that modify data or schema. Fixed by the constitution.
PROHIBITED_KEYWORDS: Final[frozenset[str]] = frozenset(
    {"INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "GRANT"}
)

#: A statement may only begin with one of these (allowlist).
#:
#: The allowlist is what makes this sound. A denylist alone permits anything not
#: on it — CALL, HANDLER, SET, REPLACE, and whatever MySQL adds next.
ALLOWED_STARTERS: Final[frozenset[str]] = frozenset({"SELECT", "WITH"})

#: Constructs that write to the filesystem from inside a SELECT, so they survive
#: the allowlist above. Also blocked at the DB level by withholding FILE privilege.
FILE_ACCESS_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bINTO\s+OUTFILE\b", re.IGNORECASE),
    re.compile(r"\bINTO\s+DUMPFILE\b", re.IGNORECASE),
    re.compile(r"\bLOAD_FILE\s*\(", re.IGNORECASE),
)

_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"```(?:sql)?\s*(?P<body>.*?)```", re.IGNORECASE | re.DOTALL
)
#: Keywords that can begin a SQL statement — deliberately broader than the
#: allowlist. Extraction's job is "did the model emit SQL at all?"; deciding
#: whether that SQL is *permitted* belongs to `validate_sql`.
#:
#: If extraction only recognised SELECT/WITH, a model emitting `DELETE FROM orders`
#: would be reported as SQL_GENERATION_FAILED rather than UNSAFE_SQL. Both refuse
#: to execute, but they are different events: the second is what you alert on to
#: detect prompt-injection attempts, and FR-018 requires telling them apart.
#: The keyword must begin a line. Real SQL starts a line ("Here is the query:\n
#: SELECT ..."); English prose mentions these words mid-sentence ("I cannot help
#: WITH that", "Please UPDATE your records"). Anchoring the match is what keeps
#: chatty model output from being forwarded as a statement.
_STATEMENT_START_RE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*(SELECT|WITH|INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE"
    r"|CREATE|REPLACE|RENAME|CALL|SET|HANDLER|LOAD|EXECUTE|PREPARE)\b",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of the safety check. `sql` is set only when `is_safe` is True."""

    is_safe: bool
    sql: str = ""
    reason: str | None = None


@dataclass
class QueryResult:
    """Rows returned by a validated query, already capped and JSON-coercible."""

    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False

    @property
    def row_count(self) -> int:
        return len(self.rows)


class QueryExecutionError(Exception):
    """The database rejected or failed the query (bad column, syntax, missing table)."""


class DatabaseUnavailableError(Exception):
    """The database could not be reached at all."""


# ---------------------------------------------------------------------------
# Extraction (research.md R5)
# ---------------------------------------------------------------------------


def extract_sql(raw: str) -> str | None:
    """Pull a bare statement out of model output.

    A 7B instruct model reliably wraps SQL in code fences and often prefixes
    "Here is the query:". That is a formatting concern, deliberately kept out of
    `validate_sql` so the safety suite stays about safety rather than markdown.

    This function makes no safety judgement: it will happily return
    ``DELETE FROM orders`` so that `validate_sql` can reject it *as unsafe SQL*
    rather than as unparseable output. Returns None only when the model produced no
    SQL at all.
    """
    if not raw or not raw.strip():
        return None

    text = raw.strip()

    fenced = _FENCE_RE.search(text)
    if fenced:
        text = fenced.group("body").strip()

    # Drop any prose before the first SELECT/WITH.
    start = _STATEMENT_START_RE.search(text)
    if start is None:
        return None
    text = text[start.start() :]

    # Keep only the first statement's worth of text; trailing prose after a
    # terminating semicolon is commentary, not SQL.
    statements = [s for s in sqlparse.split(text) if s.strip()]
    if not statements:
        return None

    # Reject prose that merely contains a SQL-ish word. "I cannot help with that"
    # matches the WITH branch of the regex above, and without this check it would
    # be forwarded as a statement — passing the SELECT/WITH allowlist and reaching
    # MySQL as garbage. sqlparse reports real statements as SELECT/DELETE/etc. and
    # anything unrecognisable as UNKNOWN.
    #
    # Exception: sqlparse also types some genuine statements (GRANT, CALL) as
    # UNKNOWN. Those must still reach the validator so they are reported as
    # UNSAFE_SQL rather than "the model produced no SQL" — the categorisation
    # FR-018 depends on. Detected by the opening keyword rather than the parse.
    first_word = text.split(None, 1)[0].upper() if text.split() else ""
    starts_hostile = first_word in PROHIBITED_KEYWORDS or first_word in {
        "CALL",
        "REVOKE",
        "HANDLER",
        "PREPARE",
        "EXECUTE",
    }
    if not starts_hostile and sqlparse.parse(statements[0])[0].get_type() == "UNKNOWN":
        return None

    # NB: only the first statement is taken here for *formatting* reasons. The
    # multi-statement safety check happens in validate_sql against the full text,
    # so this cannot be used to smuggle a second statement past validation.
    if len(statements) > 1:
        return text.strip().rstrip(";").strip() or None

    candidate = statements[0].strip().rstrip(";").strip()
    return candidate or None


# ---------------------------------------------------------------------------
# Validation (research.md R4) — Constitution Principle I
# ---------------------------------------------------------------------------


def _meaningful_tokens(statement: sqlparse.sql.Statement) -> list[Token]:
    """Flattened tokens minus whitespace and comments."""
    return [
        token
        for token in statement.flatten()
        if not token.is_whitespace and token.ttype not in Comment
    ]


def validate_sql(sql: str) -> ValidationResult:
    """Decide whether a statement is safe to execute.

    Order matters:

    1. Reject more than one statement (structurally, via the parser — not by
       counting semicolons, which misses ``/*c*/;``).
    2. Reject unless the first meaningful token is SELECT or WITH (allowlist).
    3. Reject prohibited keywords found among keyword/identifier tokens only —
       never inside string literals, and matched whole rather than as substrings.
    4. Reject file-access constructs that a SELECT allowlist would otherwise pass.

    Step 3's token-level matching is not fussiness. A substring check refuses
    ``SELECT updated_at FROM products`` (contains "UPDATE") and
    ``WHERE status = 'DELETED'`` (contains "DELETE") — i.e. it breaks ordinary
    analytics on ordinary schemas while providing no extra safety.
    """
    if not sql or not sql.strip():
        return ValidationResult(is_safe=False, reason="Empty statement.")

    raw = sql.strip()

    # 1. Exactly one statement.
    statements = [s for s in sqlparse.split(raw) if s.strip()]
    if len(statements) == 0:
        return ValidationResult(is_safe=False, reason="No statement found.")
    if len(statements) > 1:
        return ValidationResult(
            is_safe=False,
            reason=f"Expected a single statement, found {len(statements)}.",
        )

    single = statements[0].strip().rstrip(";").strip()

    parsed = sqlparse.parse(single)
    if not parsed:
        return ValidationResult(is_safe=False, reason="Statement could not be parsed.")

    tokens = _meaningful_tokens(parsed[0])
    if not tokens:
        return ValidationResult(is_safe=False, reason="Statement is empty after parsing.")

    # 2. Allowlist on the opening keyword.
    first = tokens[0]
    first_value = first.value.upper()
    if first.ttype not in Keyword and first.ttype not in Keyword.DML:
        return ValidationResult(
            is_safe=False,
            reason="Statement does not begin with a SQL keyword.",
        )
    if first_value not in ALLOWED_STARTERS:
        return ValidationResult(
            is_safe=False,
            reason=(
                f"Only read-only statements are permitted; this one begins with "
                f"{first_value}."
            ),
        )

    # 3. Prohibited keywords, ignoring string literals entirely.
    for token in tokens:
        if token.ttype in String:
            continue
        # Identifiers are checked too: a bare `DELETE` mis-lexed as a Name should
        # not slip through, while `updated_at` is a single token that never equals
        # a prohibited keyword.
        if token.ttype in Keyword or token.ttype in Keyword.DML or token.ttype in Name:
            if token.value.upper() in PROHIBITED_KEYWORDS:
                return ValidationResult(
                    is_safe=False,
                    reason=f"Prohibited operation: {token.value.upper()}.",
                )

    # 4. File access via SELECT.
    stripped = sqlparse.format(single, strip_comments=True)
    for pattern in FILE_ACCESS_PATTERNS:
        if pattern.search(stripped):
            return ValidationResult(
                is_safe=False,
                reason="File access is not permitted.",
            )

    return ValidationResult(is_safe=True, sql=single)


# ---------------------------------------------------------------------------
# Value coercion (research.md R10)
# ---------------------------------------------------------------------------


def coerce_value(value: Any) -> Any:
    """Make a MySQL value JSON-serialisable.

    Without this the very first ``SUM()``/``COUNT()`` query fails serialisation,
    because MySQL returns Decimal. Decimal becomes float, which accepts precision
    loss — correct for charting and analysis, wrong for a financial ledger.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        # MySQL returns SUM()/COUNT() over integer columns as Decimal. Rendering
        # those as floats puts a spurious ".0" on every quantity and headcount, so
        # integral values stay integers. int() is exact here — no rounding.
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return "<binary>"
    return str(value)


def coerce_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: coerce_value(value) for key, value in row.items()}


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


#: MySQL error numbers meaning "the server stopped this statement on a time limit".
#:   3024 ER_QUERY_TIMEOUT      — MAX_EXECUTION_TIME exceeded (MySQL 5.7.8+)
#:   1969 ER_STATEMENT_TIMEOUT  — max_statement_time exceeded (MariaDB)
_SERVER_TIMEOUT_ERRNOS: Final[frozenset[int]] = frozenset({3024, 1969})


def _is_server_side_timeout(exc: BaseException) -> bool:
    """Whether a driver exception is the server enforcing the execution limit."""
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int) and args[0] in _SERVER_TIMEOUT_ERRNOS:
        return True
    return "maximum statement execution time exceeded" in str(exc).lower()


async def _execute(sql: str, max_rows: int) -> QueryResult:
    """Run a validated statement and collect at most `max_rows` rows."""
    import aiomysql  # imported lazily so pure-validator tests need no driver

    from app.db.connection import acquire_connection

    async with acquire_connection() as connection:
        async with connection.cursor(aiomysql.DictCursor) as cursor:
            await cursor.execute(sql)

            # Fetch one extra row as the has-more probe. Rewriting the SQL to add
            # LIMIT would mutate a string that just passed validation (research R3).
            fetched = await cursor.fetchmany(max_rows + 1)
            description = cursor.description or ()

    columns = [column[0] for column in description]
    truncated = len(fetched) > max_rows
    rows = [coerce_row(dict(row)) for row in fetched[:max_rows]]
    return QueryResult(columns=columns, rows=rows, truncated=truncated)


async def run_query(sql: str, *, validated: bool = False) -> QueryResult:
    """Execute a **validated** statement under the configured timeout.

    `validated` must be True. It is a guard against a future caller wiring a path
    from generation straight to execution — the graph makes that structurally
    impossible, and this makes it impossible by accident too.

    The `asyncio.wait_for` here is only half the timeout story. Cancelling the
    coroutine abandons the client-side wait but leaves MySQL running the query;
    the server-side `MAX_EXECUTION_TIME` set in `connection.py` is what actually
    stops the work (research.md R2).
    """
    if not validated:
        raise ValueError(
            "run_query received an unvalidated statement; call validate_sql first "
            "(Constitution Principle I)"
        )

    settings = get_settings()
    try:
        return await asyncio.wait_for(
            _execute(sql, settings.max_rows),
            timeout=settings.query_timeout_seconds,
        )
    except asyncio.TimeoutError:
        logger.warning(
            "Query exceeded %ss client-side and was abandoned",
            settings.query_timeout_seconds,
        )
        raise
    except Exception as exc:  # noqa: BLE001 — inspected and re-raised below
        # When the server-side limit fires first — which is the normal case, since
        # MySQL kills the statement before the client guard elapses — the driver
        # raises OperationalError 3024, not TimeoutError. Without this, a timeout
        # is reported as QUERY_EXECUTION_FAILED (400) instead of QUERY_TIMEOUT
        # (504), i.e. the common path gets the wrong category.
        if _is_server_side_timeout(exc):
            logger.warning(
                "Query exceeded %ss and was killed by the server",
                settings.query_timeout_seconds,
            )
            raise asyncio.TimeoutError(str(exc)) from exc
        raise
