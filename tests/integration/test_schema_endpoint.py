"""GET /schema (User Story 4)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.db.connection import DatabaseUnavailable
from app.db.schema_tool import to_prompt_ddl
from app.models.schemas import ColumnInfo, DatabaseSchema, ErrorCategory, TableInfo

SCHEMA = DatabaseSchema(
    database="test_db",
    tables=[
        TableInfo(
            name="products",
            columns=[
                ColumnInfo(name="id", data_type="int", nullable=False),
                ColumnInfo(name="product_name", data_type="varchar", nullable=True),
            ],
        )
    ],
)


async def test_returns_the_introspected_schema(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _schema(*, refresh: bool = False) -> DatabaseSchema:
        return SCHEMA

    monkeypatch.setattr("app.main.schema_tool.get_schema", _schema)

    response = await client.get("/schema")

    assert response.status_code == 200
    body = response.json()
    assert body["database"] == "test_db"
    assert body["tables"][0]["name"] == "products"
    assert {c["name"] for c in body["tables"][0]["columns"]} == {"id", "product_name"}


async def test_unavailable_database_returns_503_not_an_empty_schema(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-022 — `tables: []` would read as "this database has no tables"."""

    async def _boom(*, refresh: bool = False) -> DatabaseSchema:
        raise DatabaseUnavailable("down")

    monkeypatch.setattr("app.main.schema_tool.get_schema", _boom)

    response = await client.get("/schema")

    assert response.status_code == 503
    assert response.json()["error"] == ErrorCategory.DATABASE_UNAVAILABLE.value


# ---------------------------------------------------------------------------
# Prompt rendering
# ---------------------------------------------------------------------------


def test_ddl_rendering_includes_tables_and_types() -> None:
    ddl = to_prompt_ddl(SCHEMA, max_chars=10_000)
    assert "CREATE TABLE products" in ddl
    assert "product_name varchar" in ddl
    assert "id int NOT NULL" in ddl


def test_ddl_truncation_drops_whole_tables_and_flags_it() -> None:
    """A half-rendered table would produce SQL against columns that don't exist."""
    big = DatabaseSchema(
        database="test_db",
        tables=[
            TableInfo(
                name=f"t{i}",
                columns=[ColumnInfo(name="c", data_type="int", nullable=True)],
            )
            for i in range(50)
        ],
    )

    ddl = to_prompt_ddl(big, max_chars=120)

    assert big.truncated is True
    assert ddl.count("CREATE TABLE") < 50
    # No partial table definitions.
    assert ddl.count("CREATE TABLE") == ddl.count(");")
