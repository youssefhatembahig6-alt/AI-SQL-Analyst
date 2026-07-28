"""FastAPI application: POST /ask, GET /health, GET /schema.

Startup must succeed with the LLM unreachable (FR-023) and degrade rather than fail
when the database is down at boot — the Colab tunnel is ephemeral by design, so an
app that refuses to start without it would be unusable in practice.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import connection, schema_tool
from app.db.connection import DatabaseUnavailable
from app.graph.build_graph import assert_safety_invariant, build_graph
from app.graph.state import AgentState
from app.llm.client import get_llm_client
from app.models.schemas import (
    ERROR_STATUS,
    AnalystResponse,
    AskRequest,
    DatabaseSchema,
    DependencyStatus,
    ErrorCategory,
    ErrorResponse,
    HealthResponse,
)

logger = logging.getLogger(__name__)


class AnalystError(Exception):
    """A categorised failure to be rendered as an ErrorResponse."""

    def __init__(
        self, category: ErrorCategory, message: str, detail: str | None = None
    ) -> None:
        super().__init__(message)
        self.category = category
        self.message = message
        self.detail = detail


def _error_response(
    category: ErrorCategory, message: str, detail: str | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=ERROR_STATUS[category],
        content=ErrorResponse(
            error=category, message=message, detail=detail
        ).model_dump(mode="json"),
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    # Structural check before serving a single request.
    assert_safety_invariant()

    try:
        await connection.init_pool()
        await schema_tool.get_schema(refresh=True)
    except Exception as exc:  # noqa: BLE001 — startup must survive a cold database
        logger.warning(
            "Database not ready at startup (%s). /health will report it; the schema "
            "will be introspected lazily on first use.",
            type(exc).__name__,
        )

    # The LLM is deliberately NOT probed here: an unreachable tunnel must not
    # prevent startup (FR-023).
    app.state.graph = build_graph()

    try:
        yield
    finally:
        await connection.close_pool()


app = FastAPI(
    title="AI SQL Analyst API",
    version="1.0.0",
    description=(
        "Natural language questions answered from a read-only MySQL database. "
        "Successful responses conform to the five-field contract; failures return "
        "a separate ErrorResponse."
    ),
    lifespan=lifespan,
)

# Chat UI. Mounted at /static rather than "/" so it cannot shadow the API routes;
# "/" serves the page itself below.
#
# The directory is created rather than checked: a conditional mount fails silently
# when the directory appears after import (uvicorn --reload only watches .py files),
# leaving a page whose assets all 404 with no error anywhere.
STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    """Serve the chat UI.

    `no-cache` forces the browser to revalidate the HTML on every load. Without it
    a cached page can pair old markup with freshly-fetched scripts, which is worse
    than either being stale on its own: the script looks for elements that the old
    markup does not contain.
    """
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------


@app.exception_handler(AnalystError)
async def _handle_analyst_error(request: Request, exc: AnalystError) -> JSONResponse:
    return _error_response(exc.category, exc.message, exc.detail)


@app.exception_handler(RequestValidationError)
async def _handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # FastAPI's default is a 422 with a body shape that is not our contract.
    return _error_response(
        ErrorCategory.INVALID_QUESTION,
        "The question was empty, blank, or too long.",
    )


@app.exception_handler(Exception)
async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    # Catch-all so a failure is never an unhandled crash (FR-017). The exception is
    # logged server-side; the client gets a structured body, never a stack trace.
    logger.exception("Unhandled error serving %s", request.url.path)
    return _error_response(
        ErrorCategory.INTERNAL_ERROR, "An unexpected internal error occurred."
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@app.post(
    "/ask",
    response_model=AnalystResponse,
    responses={code: {"model": ErrorResponse} for code in sorted(set(ERROR_STATUS.values()))},
)
async def ask(request: AskRequest) -> AnalystResponse:
    """Answer a natural-language question."""
    # Cheap rejection before touching MySQL or the LLM (FR-002).
    if not request.question.strip():
        raise AnalystError(
            ErrorCategory.INVALID_QUESTION, "The question must not be blank."
        )

    try:
        schema_ddl = await schema_tool.get_schema_ddl()
    except DatabaseUnavailable:
        raise AnalystError(
            ErrorCategory.DATABASE_UNAVAILABLE, "The database is unavailable."
        ) from None

    question = request.question.strip()
    initial: AgentState = {"question": question, "schema_ddl": schema_ddl}

    started = time.perf_counter()
    final: dict[str, Any] = await app.state.graph.ainvoke(initial)
    elapsed_ms = (time.perf_counter() - started) * 1000

    result = final.get("result")
    # One structured line per request. No credentials, no endpoint URL — the
    # generated SQL is included because it is the single most useful field when
    # diagnosing a wrong answer.
    logger.info(
        "ask question=%r sql=%r outcome=%s rows=%d truncated=%s elapsed_ms=%.0f",
        question,
        final.get("sql"),
        final["error"].value if final.get("error") else "ok",
        result.row_count if result else 0,
        result.truncated if result else False,
        elapsed_ms,
    )

    if final.get("error") is not None:
        raise AnalystError(
            final["error"], final.get("error_message") or "The request failed."
        )

    # Final contract validation. If this raises, the catch-all handler turns it into
    # a 500 — an incoherent response must never reach a client (Principle II).
    return _build_response(final)


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Report dependency readiness. Always 200, even when degraded (FR-021)."""
    async def _llm_status() -> DependencyStatus:
        # Constructing the client can itself fail on a misconfigured endpoint.
        # That must degrade the report, not 500 it (FR-021).
        try:
            return await get_llm_client().check_health()
        except Exception as exc:  # noqa: BLE001 — health must never raise
            return DependencyStatus(
                name="llm", healthy=False, detail=type(exc).__name__
            )

    db_status, llm_result = await asyncio.gather(
        connection.check_health(), _llm_status()
    )

    dependencies = [db_status, llm_result]
    healthy = all(dep.healthy for dep in dependencies)
    return HealthResponse(
        status="healthy" if healthy else "degraded", dependencies=dependencies
    )


# ---------------------------------------------------------------------------
# Streaming variant — used by the chat UI
# ---------------------------------------------------------------------------

#: Human labels for the graph's nodes, in execution order. The UI renders these as
#: a stepper. A request takes 20-50s (two LLM round trips on a quantized 7B), so a
#: bare spinner reads as a hang; naming the current stage is what makes the wait
#: legible.
PIPELINE_STEPS: list[tuple[str, str]] = [
    ("generate_sql", "Generating SQL"),
    ("validate_sql", "Checking safety"),
    ("execute_sql", "Running query"),
    ("analyze_result", "Analyzing results"),
]


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _build_response(final: dict[str, Any]) -> AnalystResponse:
    """Assemble and validate the five-field contract from the final graph state.

    Shared by `/ask` and `/ask/stream` so the streaming path cannot drift from the
    contract Principle II fixes.
    """
    result = final.get("result")
    if result is None or final.get("chart_spec") is None:
        raise AnalystError(
            ErrorCategory.INTERNAL_ERROR, "The pipeline produced an incomplete result."
        )
    return AnalystResponse(
        sql=final.get("sql") or "",
        columns=result.columns,
        rows=result.rows,
        analysis=final.get("analysis") or "",
        chart_spec=final["chart_spec"],
    )


@app.post("/ask/stream")
async def ask_stream(request: AskRequest) -> StreamingResponse:
    """Same pipeline as `/ask`, reporting progress as server-sent events.

    Emits `steps` once, then `step_done` per completed node, then exactly one
    terminal `result` or `error`. Errors are delivered *inside* the stream with a
    200 status — once the response body has started, the status line is already
    sent and cannot be changed. `/ask` remains the status-code-bearing contract for
    API callers.
    """

    async def events() -> AsyncIterator[str]:
        started = time.perf_counter()
        question = request.question.strip()
        try:
            if not question:
                yield _sse(
                    {
                        "type": "error",
                        "error": ErrorCategory.INVALID_QUESTION.value,
                        "message": "The question must not be blank.",
                    }
                )
                return

            yield _sse(
                {
                    "type": "steps",
                    "steps": [{"id": n, "label": lbl} for n, lbl in PIPELINE_STEPS],
                }
            )

            try:
                schema_ddl = await schema_tool.get_schema_ddl()
            except DatabaseUnavailable:
                yield _sse(
                    {
                        "type": "error",
                        "error": ErrorCategory.DATABASE_UNAVAILABLE.value,
                        "message": "The database is unavailable.",
                    }
                )
                return

            state: AgentState = {"question": question, "schema_ddl": schema_ddl}
            final: dict[str, Any] = dict(state)

            async for update in app.state.graph.astream(state, stream_mode="updates"):
                for node, patch in update.items():
                    if isinstance(patch, dict):
                        final.update(patch)
                    yield _sse({"type": "step_done", "node": node})

            elapsed_ms = (time.perf_counter() - started) * 1000
            result = final.get("result")
            logger.info(
                "ask/stream question=%r sql=%r outcome=%s rows=%d elapsed_ms=%.0f",
                question,
                final.get("sql"),
                final["error"].value if final.get("error") else "ok",
                result.row_count if result else 0,
                elapsed_ms,
            )

            if final.get("error") is not None:
                yield _sse(
                    {
                        "type": "error",
                        "error": final["error"].value,
                        "message": final.get("error_message") or "The request failed.",
                    }
                )
                return

            response = _build_response(final)
            yield _sse(
                {
                    "type": "result",
                    "elapsed_ms": round(elapsed_ms),
                    "data": response.model_dump(mode="json"),
                }
            )
        except AnalystError as exc:
            yield _sse(
                {"type": "error", "error": exc.category.value, "message": exc.message}
            )
        except Exception:  # noqa: BLE001 — a stream must never end on a traceback
            logger.exception("Unhandled error in /ask/stream")
            yield _sse(
                {
                    "type": "error",
                    "error": ErrorCategory.INTERNAL_ERROR.value,
                    "message": "An unexpected internal error occurred.",
                }
            )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get(
    "/schema",
    response_model=DatabaseSchema,
    responses={503: {"model": ErrorResponse}},
)
async def get_schema() -> DatabaseSchema:
    """Return the introspected schema for debugging."""
    try:
        return await schema_tool.get_schema()
    except DatabaseUnavailable:
        # Never an empty schema — that would read as "the database has no tables"
        # rather than "the database could not be reached" (FR-022).
        raise AnalystError(
            ErrorCategory.DATABASE_UNAVAILABLE,
            "The database is unavailable, so the schema could not be read.",
        ) from None
