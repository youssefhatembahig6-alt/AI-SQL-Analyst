# Implementation Plan: AI SQL Analyst API

**Branch**: `001-sql-analyst-api` | **Date**: 2026-07-27 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-sql-analyst-api/spec.md`

## Summary

A FastAPI service (Service A) turns a natural-language question into a validated read-only MySQL
query, executes it, and returns the query, its results, a short analysis, and a chart recommendation
in one five-field response. Inference runs entirely outside this repo in a Colab-hosted
Qwen2.5-7B-Instruct behind an ngrok tunnel (Service B), reached as an OpenAI-compatible endpoint.

The pipeline is a LangGraph graph — `generate_sql → validate_sql → execute_sql → analyze_result` —
where `execute_sql` is reachable only from `validate_sql`'s success branch, so no graph path lets
model output reach the database unvalidated. Safety is enforced three ways independently: a
`SELECT`/`WITH` allowlist plus token-level denylist over parsed SQL, a MySQL user with `SELECT`-only
grants, and a server-side plus client-side 10-second execution limit with a 200-row cap.

## Technical Context

**Language/Version**: Python 3.11, in a project-local venv (`myenv`)

**Primary Dependencies**: FastAPI, Uvicorn, LangGraph, LangChain + `langchain-openai`, `aiomysql`,
`sqlparse`, Pydantic v2, `pydantic-settings`

**Storage**: MySQL 5.7.8+ / 8.x, accessed via a `SELECT`-only user (no schema owned by this service)

**Testing**: `pytest`, `pytest-asyncio`, `httpx` ASGI transport; safety suite runs with no MySQL and
no GPU

**Target Platform**: Windows 11 localhost for development; Linux-portable

**Project Type**: Web service (single backend) plus one external HTTP dependency

**Performance Goals**: 95% of successful requests under 30s end to end (SC-005). Two LLM round trips
per request dominate; MySQL time is capped at 10s.

**Constraints**: No write path to the database under any condition; ≤200 rows per response; every
response validates against the five-field contract; all credentials and the LLM URL from `.env`;
single-GPU Service B handles one generation at a time.

**Scale/Scope**: Single-user development tool. Low concurrency (LLM calls serialised), MySQL pool
capped at 5. ~12 source modules.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

Derived from `.specify/memory/constitution.md` v1.0.0.

| Gate | Initial | Post-design | Justification |
|------|---------|-------------|---------------|
| **I. Read-Only Data Access** (NON-NEGOTIABLE) | PASS | **PASS** | Three independent layers: `SELECT`-only grant (quickstart prerequisite), allowlist+denylist validator over `sqlparse` output (R4), and dual server/client 10s timeout (R2) with a 200-row `fetchmany(201)` cap (R3). `INTO OUTFILE` explicitly blocked. |
| **II. Validated Structured Output** (NON-NEGOTIABLE) | PASS | **PASS** | `AnalystResponse` has exactly the five constitutional fields, `additionalProperties: false`. Failures use a separate `ErrorResponse` (FR-020a), so the contract is not widened. Truncation is surfaced in the analysis text, not a sixth field (R3). |
| **III. Externalized LLM Inference** | PASS | **PASS** | No weights in this repo. Service B is called as OpenAI-compatible `/v1/chat/completions` via `ChatOpenAI(base_url=...)`, swappable for vLLM/Ollama/hosted with no code change. Explicit 60s timeout; unreachable → distinct `LLM_UNAVAILABLE`. **Required normalizing the plan input's `/generate` to `/v1/chat/completions` — see Deviations.** |
| **IV. Explicit Graph Orchestration** | PASS | **PASS** | Four named LangGraph nodes with explicit edges; `validate_sql` sits between generation and execution on every path (data-model.md §7). LangChain used only for prompt wrapping and the LLM call. |
| **V. Typed Async Python** | PASS | **PASS** | Type hints throughout, Pydantic v2, async endpoints. `aiomysql` chosen specifically so no DB call blocks the event loop (R1). |
| **Configuration** | PASS | **PASS** | `pydantic-settings` reads `.env`; nothing hardcoded; `.env.example` committed and enumerated in quickstart; missing keys fail at startup, not first request. |

**Result: no violations. Complexity Tracking is empty.**

### Deviations from plan input (not constitution violations)

1. **Service B endpoint `/generate` → `/v1/chat/completions`.** Principle III requires provider
   swappability without code changes, which a bespoke endpoint defeats. Service B is not yet built
   and is out of scope for `/speckit-implement`, so conforming it costs nothing now and avoids an
   amendment. Full reasoning and rejected alternatives in [research.md](research.md) R6.
2. **Project root.** The input's `ai-sql-analyst/` wrapper directory maps to the existing repo root
   `sql_ai/` rather than nesting a differently-named folder inside it. `app/`, `tests/`,
   `.env.example`, and `requirements.txt` sit at the repo root exactly as laid out.
3. **`app/llm/client.py` wraps `ChatOpenAI`** rather than being a raw `httpx` client, which satisfies
   Principle IV's "LangChain wraps the LLM call" directly instead of adding a second HTTP layer
   alongside LangChain. A local `LLMClient` Protocol keeps graph nodes independent of LangChain types
   and lets tests inject a fake without HTTP.

## Project Structure

### Documentation (this feature)

```text
specs/001-sql-analyst-api/
├── plan.md                          # This file
├── spec.md                          # Feature specification
├── research.md                      # Phase 0 output — 11 resolved decisions
├── data-model.md                    # Phase 1 output — Pydantic + graph state
├── quickstart.md                    # Phase 1 output — setup + 12 validation scenarios
├── contracts/
│   ├── service-a-openapi.yaml       # This service's HTTP contract
│   └── service-b-llm-endpoint.md    # External LLM contract (not built here)
├── checklists/
│   └── requirements.md              # Spec quality checklist — all passing
└── tasks.md                         # Phase 2 output (/speckit-tasks — NOT created here)
```

### Source Code (repository root)

```text
app/
├── __init__.py
├── main.py                  # FastAPI app, lifespan, /ask /health /schema, error handlers
├── config.py                # pydantic-settings Settings, loads .env, fails fast
├── db/
│   ├── connection.py        # aiomysql pool, MAX_EXECUTION_TIME per connection
│   ├── schema_tool.py       # get_schema tool — information_schema, cached, to_prompt_ddl()
│   └── query_tool.py        # run_query tool + safety validator + JSON value coercion
├── llm/
│   ├── client.py            # LLMClient Protocol over ChatOpenAI, semaphore, timeout
│   └── prompts.py           # SQL-generation and analysis prompt templates
├── graph/
│   ├── state.py             # AgentState TypedDict
│   ├── nodes.py             # generate_sql, validate_sql, execute_sql, analyze_result
│   └── build_graph.py       # wires nodes + conditional error edges
└── models/
    └── schemas.py           # AskRequest, AnalystResponse, ChartSpec, ErrorResponse, health/schema models

tests/
├── unit/
│   ├── test_sql_validator.py    # MANDATORY safety suite — pure, no DB, no GPU
│   ├── test_sql_extraction.py   # fence/prose stripping
│   ├── test_chart_fallback.py   # deterministic heuristic
│   └── test_schemas.py          # contract validation incl. FR-013 cross-checks
└── integration/
    ├── test_ask_endpoint.py     # fake LLM + live MySQL
    ├── test_health.py           # degraded-dependency behaviour
    └── test_timeout_and_cap.py  # 10s limit, 200-row cap

.env.example
.gitignore
requirements.txt
```

**Structure Decision**: Single-project layout at the repo root, matching the plan input's tree with
`ai-sql-analyst/` resolved to the existing `sql_ai/` root. The `app/db`, `app/llm`, `app/graph`,
`app/models` split mirrors the constitution's principle boundaries — safety lives in
`db/query_tool.py`, the external-inference boundary in `llm/client.py`, orchestration in `graph/` —
so a reviewer checking a principle knows which directory to read. Tests split unit/integration so the
mandatory safety suite runs without MySQL or a GPU (research.md R11); a mandatory gate that needs a
live tunnel gets skipped in practice, which defeats it.

## Complexity Tracking

No Constitution Check violations. Table intentionally empty.
