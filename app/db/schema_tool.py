"""Database schema introspection (the `get_schema` tool).

Introspected once at startup and cached, per the spec's schema-freshness
assumption: the schema changes on the order of never, and re-reading it on every
question adds a round trip to every request for nothing.
"""

from __future__ import annotations

import logging

from app.config import get_settings
from app.db.connection import DatabaseUnavailable, acquire_connection
from app.models.schemas import ColumnInfo, DatabaseSchema, TableInfo

logger = logging.getLogger(__name__)

_INTROSPECTION_SQL = """
SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, IS_NULLABLE
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = %s
ORDER BY TABLE_NAME, ORDINAL_POSITION
"""

_cached_schema: DatabaseSchema | None = None


async def get_schema(*, refresh: bool = False) -> DatabaseSchema:
    """Return the introspected schema, using the cache unless `refresh` is set."""
    global _cached_schema
    if _cached_schema is not None and not refresh:
        return _cached_schema

    settings = get_settings()
    async with acquire_connection() as connection:
        async with connection.cursor() as cursor:
            await cursor.execute(_INTROSPECTION_SQL, (settings.mysql_database,))
            rows = await cursor.fetchall()

    tables: dict[str, list[ColumnInfo]] = {}
    for table_name, column_name, data_type, is_nullable in rows:
        tables.setdefault(table_name, []).append(
            ColumnInfo(
                name=column_name,
                data_type=data_type,
                nullable=(is_nullable == "YES"),
            )
        )

    schema = DatabaseSchema(
        database=settings.mysql_database,
        tables=[TableInfo(name=name, columns=cols) for name, cols in tables.items()],
        truncated=False,
    )
    _cached_schema = schema
    logger.info(
        "Introspected schema: %d tables in %s", len(schema.tables), schema.database
    )
    return schema


def clear_cache() -> None:
    """Drop the cached schema. Used by tests and by a manual refresh."""
    global _cached_schema
    _cached_schema = None


def to_prompt_ddl(schema: DatabaseSchema, *, max_chars: int | None = None) -> str:
    """Render the schema as compact CREATE TABLE text for the generation prompt.

    Truncates whole tables — never half a table — when the rendering would exceed
    the budget. A 7B model has a finite context window, and silently overflowing it
    produces bad SQL rather than an error, so the trim is logged (research.md R9).
    """
    limit = max_chars if max_chars is not None else get_settings().max_schema_chars

    blocks: list[str] = []
    used = 0
    truncated = False

    for table in schema.tables:
        columns = ",\n".join(
            f"  {c.name} {c.data_type}{'' if c.nullable else ' NOT NULL'}"
            for c in table.columns
        )
        block = f"CREATE TABLE {table.name} (\n{columns}\n);"
        if used + len(block) + 1 > limit:
            truncated = True
            break
        blocks.append(block)
        used += len(block) + 1

    if truncated:
        schema.truncated = True
        logger.warning(
            "Schema rendering truncated at %d chars: %d of %d tables included. "
            "Questions about omitted tables will fail.",
            limit,
            len(blocks),
            len(schema.tables),
        )

    return "\n\n".join(blocks)


async def get_schema_ddl() -> str:
    """Convenience: introspect (cached) and render for the prompt."""
    try:
        schema = await get_schema()
    except DatabaseUnavailable:
        raise
    return to_prompt_ddl(schema)
