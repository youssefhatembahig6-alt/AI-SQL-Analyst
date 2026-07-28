"""MySQL connection pool.

The pool is opened during application startup and closed on shutdown. Every
connection handed out has the server-side execution limit applied — see
`_apply_execution_limit` for why that matters more than the client-side timeout.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import aiomysql

from app.config import get_settings
from app.models.schemas import DependencyStatus

logger = logging.getLogger(__name__)

_pool: aiomysql.Pool | None = None

#: True once we have confirmed the server accepts MAX_EXECUTION_TIME. When False,
#: only the weaker client-side timeout is protecting the database.
_server_side_limit_active: bool = False


class DatabaseUnavailable(Exception):
    """The database could not be reached."""


async def init_pool() -> None:
    """Create the connection pool. Safe to call once, at startup."""
    global _pool
    if _pool is not None:
        return

    settings = get_settings()
    try:
        _pool = await aiomysql.create_pool(
            host=settings.mysql_host,
            port=settings.mysql_port,
            user=settings.mysql_user,
            password=settings.mysql_password,
            db=settings.mysql_database,
            minsize=1,
            maxsize=5,
            autocommit=True,
            charset="utf8mb4",
        )
    except Exception as exc:  # noqa: BLE001 — surfaced as a typed error below
        # Never let the driver's message escape: it embeds host, user, and
        # sometimes the password (FR-020).
        logger.error("Failed to create MySQL pool: %s", type(exc).__name__)
        raise DatabaseUnavailable("Could not connect to the database.") from exc

    await _detect_server_side_limit()


async def close_pool() -> None:
    """Close the pool on shutdown."""
    global _pool
    if _pool is None:
        return
    _pool.close()
    await _pool.wait_closed()
    _pool = None


async def _detect_server_side_limit() -> None:
    """Check whether the server honours MAX_EXECUTION_TIME, and warn loudly if not.

    MySQL 5.7.8+ supports `MAX_EXECUTION_TIME` (milliseconds, SELECT only).
    MariaDB instead uses `max_statement_time`, in **seconds** — setting the MySQL
    name there silently does nothing. Older MySQL has neither.

    An operator needs to know when only the client-side guard is active, because
    in that configuration a "timed out" request leaves the query running on the
    server until it finishes on its own (research.md R2).
    """
    global _server_side_limit_active
    settings = get_settings()

    assert _pool is not None
    try:
        async with _pool.acquire() as connection:
            async with connection.cursor() as cursor:
                await cursor.execute(
                    "SET SESSION MAX_EXECUTION_TIME=%s", (settings.query_timeout_ms,)
                )
        _server_side_limit_active = True
        logger.info(
            "Server-side query limit active: MAX_EXECUTION_TIME=%sms",
            settings.query_timeout_ms,
        )
    except Exception:  # noqa: BLE001 — any failure means the limit is not applied
        _server_side_limit_active = False
        logger.warning(
            "MAX_EXECUTION_TIME is NOT supported by this server (MySQL <5.7.8, or "
            "MariaDB which uses max_statement_time in seconds). Only the "
            "client-side %ss timeout is active: a timed-out query will keep "
            "running on the server until it completes.",
            settings.query_timeout_seconds,
        )


def server_side_limit_active() -> bool:
    """Whether the database is enforcing the execution limit itself."""
    return _server_side_limit_active


@asynccontextmanager
async def acquire_connection() -> AsyncIterator[aiomysql.Connection]:
    """Yield a pooled connection with the execution limit applied.

    The limit is re-applied on every acquisition rather than once at pool creation
    because it is a *session* variable and pooled connections are reused across
    requests.

    Only failures *acquiring* the connection become `DatabaseUnavailable`. Errors
    raised by the caller's body propagate untouched — they travel back through the
    `yield`, so a blanket `except aiomysql.OperationalError` here would relabel an
    ordinary query error (unknown column, bad syntax) as "the database is
    unavailable", telling the user to check their server when the real problem is
    the generated SQL. FR-018 requires those two stay distinguishable.
    """
    if _pool is None:
        raise DatabaseUnavailable("The database connection pool is not initialised.")

    settings = get_settings()
    acquiring = True
    try:
        async with _pool.acquire() as connection:
            if _server_side_limit_active:
                async with connection.cursor() as cursor:
                    await cursor.execute(
                        "SET SESSION MAX_EXECUTION_TIME=%s", (settings.query_timeout_ms,)
                    )
            acquiring = False
            yield connection
    except DatabaseUnavailable:
        raise
    except (aiomysql.OperationalError, aiomysql.InternalError, OSError) as exc:
        if not acquiring:
            raise
        logger.error("Database connection failure: %s", type(exc).__name__)
        raise DatabaseUnavailable("The database is unavailable.") from exc


async def check_health() -> DependencyStatus:
    """Probe the database for `/health`. Never raises."""
    if _pool is None:
        return DependencyStatus(
            name="mysql", healthy=False, detail="Connection pool not initialised."
        )
    try:
        async with asyncio.timeout(5):
            async with acquire_connection() as connection:
                async with connection.cursor() as cursor:
                    await cursor.execute("SELECT 1")
                    await cursor.fetchone()
    except asyncio.TimeoutError:
        return DependencyStatus(name="mysql", healthy=False, detail="Probe timed out.")
    except Exception as exc:  # noqa: BLE001 — health must never raise
        return DependencyStatus(
            name="mysql", healthy=False, detail=f"{type(exc).__name__}"
        )
    return DependencyStatus(name="mysql", healthy=True, detail=None)


def get_pool() -> Any:
    """Expose the pool for tests that need to assert on its state."""
    return _pool
