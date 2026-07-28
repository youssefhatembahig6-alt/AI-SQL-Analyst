"""GET /health (User Story 3).

The endpoint reports on dependencies; it does not inherit their failure. Every test
here asserts HTTP 200 — a non-200 when a dependency is down is the bug this suite
exists to catch (FR-021, quickstart V2).
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.models.schemas import DependencyStatus


def _stub_health(
    monkeypatch: pytest.MonkeyPatch, *, mysql_ok: bool, llm_ok: bool
) -> None:
    async def _db() -> DependencyStatus:
        return DependencyStatus(
            name="mysql", healthy=mysql_ok, detail=None if mysql_ok else "refused"
        )

    async def _llm() -> DependencyStatus:
        return DependencyStatus(
            name="llm", healthy=llm_ok, detail=None if llm_ok else "unreachable"
        )

    class _Client:
        def check_health(self):  # type: ignore[no-untyped-def]
            return _llm()

    monkeypatch.setattr("app.main.connection.check_health", _db)
    monkeypatch.setattr("app.main.get_llm_client", lambda: _Client())


async def test_healthy_when_both_dependencies_are_up(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_health(monkeypatch, mysql_ok=True, llm_ok=True)

    response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert {d["name"] for d in body["dependencies"]} == {"mysql", "llm"}
    assert all(d["healthy"] for d in body["dependencies"])


async def test_degraded_but_still_200_when_the_tunnel_is_down(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quickstart V2 — the daily case, since Colab sessions expire."""
    _stub_health(monkeypatch, mysql_ok=True, llm_ok=False)

    response = await client.get("/health")

    assert response.status_code == 200, "health must not inherit a dependency's failure"
    body = response.json()
    assert body["status"] == "degraded"
    by_name = {d["name"]: d for d in body["dependencies"]}
    assert by_name["llm"]["healthy"] is False
    assert by_name["mysql"]["healthy"] is True, "the working dependency must still be reported"


async def test_degraded_when_the_database_is_down(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_health(monkeypatch, mysql_ok=False, llm_ok=True)

    response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert {d["name"]: d["healthy"] for d in body["dependencies"]}["mysql"] is False


async def test_degraded_when_both_are_down(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_health(monkeypatch, mysql_ok=False, llm_ok=False)

    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"


async def test_health_survives_a_broken_llm_client(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A misconfigured LLM client must degrade the report, not 500 it."""

    async def _db() -> DependencyStatus:
        return DependencyStatus(name="mysql", healthy=True)

    def _explode():  # type: ignore[no-untyped-def]
        raise RuntimeError("bad configuration")

    monkeypatch.setattr("app.main.connection.check_health", _db)
    monkeypatch.setattr("app.main.get_llm_client", _explode)

    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
