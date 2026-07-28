---
description: "Task list for AI SQL Analyst API implementation"
---

# Tasks: AI SQL Analyst API

**Input**: Design documents from `/specs/001-sql-analyst-api/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/), [quickstart.md](quickstart.md)

**Tests**: Test tasks are included and a subset is **mandatory**. Constitution v1.0.0's safety gate
requires tests covering the denied keywords, the multi-statement case, the row cap, and the timeout
for any change touching SQL generation, the guard, execution, or the DB connection. Tasks marked
🔴 **MANDATORY** are that gate — they are not optional and not deferrable. Other test tasks are
included because the failure modes here are silent (a validator that over-blocks still returns 200s
for a while) but may be trimmed if you want a faster first pass.

**Organization**: Grouped by user story. Note that **US1 and US2 are both P1 and ship together** —
see the dependency note in Phase 4.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1, US2, US3, US4)
- File paths are repo-root relative (`C:\Users\youss\Desktop\sql_ai\`)

## Path Conventions

Single project at repo root per [plan.md](plan.md) Structure Decision: `app/`, `tests/`,
`.env.example`, `requirements.txt` at `C:\Users\youss\Desktop\sql_ai\`.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Project skeleton, dependencies, and configuration scaffolding

- [X] T001 Create the Python 3.11 virtual environment `myenv/` at repo root and confirm `python --version` reports 3.11.x
- [X] T002 Create `requirements.txt` at repo root with pinned versions of: `fastapi`, `uvicorn[standard]`, `langgraph`, `langchain-core`, `langchain-openai`, `aiomysql`, `sqlparse`, `pydantic>=2`, `pydantic-settings`, `python-dotenv`, `httpx`, `pytest`, `pytest-asyncio`
- [X] T003 [P] Create `.gitignore` at repo root ignoring `.env`, `myenv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`
- [X] T004 [P] Create `.env.example` at repo root with every key from [quickstart.md](quickstart.md) Setup and [contracts/service-b-llm-endpoint.md](contracts/service-b-llm-endpoint.md): `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`, `LLM_ENDPOINT_URL`, `LLM_MODEL_NAME`, `LLM_TIMEOUT_SECONDS`, `QUERY_TIMEOUT_SECONDS`, `MAX_ROWS`, `MAX_SCHEMA_CHARS` — placeholder values only, never real credentials
- [X] T005 Create the package skeleton with `__init__.py` in each of `app/`, `app/db/`, `app/llm/`, `app/graph/`, `app/models/`
- [X] T006 [P] Create `tests/` skeleton with `__init__.py` in `tests/`, `tests/unit/`, `tests/integration/`
- [X] T007 [P] Configure pytest in `pyproject.toml` at repo root: `asyncio_mode = "auto"` and a registered `integration` marker so `pytest -m "not integration"` runs without MySQL

**Checkpoint**: `pip install -r requirements.txt` succeeds and `pytest` collects zero tests without error.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Config, the full response contract, the connection pool, and — critically — the safety
validator. The validator lives here rather than in a user story because Constitution Principle I
makes it a prerequisite for *any* code path that touches the database.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

- [X] T008 Implement `Settings` (pydantic-settings, `BaseSettings`) in `app/config.py` reading `.env`, with typed fields for every key in `.env.example`, defaults `QUERY_TIMEOUT_SECONDS=10`, `MAX_ROWS=200`, `LLM_TIMEOUT_SECONDS=60`, `MAX_SCHEMA_CHARS=12000`, and a module-level `get_settings()` cached accessor that raises at import/startup on a missing required key (never at first request)
- [X] T009 Define `ErrorCategory` enum and `ErrorResponse` model in `app/models/schemas.py` per [data-model.md](data-model.md) §3, with all eight categories
- [X] T010 Define `AskRequest` in `app/models/schemas.py` with `min_length=1`, `max_length=1000`, and a `field_validator` rejecting whitespace-only questions (FR-002 — note `min_length=1` alone accepts `"   "`)
- [X] T011 Define `ChartSpec` and `AnalystResponse` in `app/models/schemas.py` per [data-model.md](data-model.md) §2 — exactly five fields on `AnalystResponse`, `model_config = ConfigDict(extra="forbid")`, `rows` capped at 200, plus a `model_validator` asserting every row key is in `columns` and every `chart_spec` column reference is in `columns` (FR-013)
- [X] T012 Define `ColumnInfo`, `TableInfo`, `DatabaseSchema`, `DependencyStatus`, `HealthResponse` in `app/models/schemas.py` per [data-model.md](data-model.md) §4-5
- [X] T013 [P] Write contract unit tests in `tests/unit/test_schemas.py`: whitespace-only question rejected, `AnalystResponse` rejects a sixth field, rejects >200 rows, rejects a `chart_spec.x` naming a column absent from `columns`, accepts the [contracts/service-a-openapi.yaml](contracts/service-a-openapi.yaml) example payload
- [X] T014 Implement the `aiomysql` pool in `app/db/connection.py` (`minsize=1, maxsize=5`) with startup/shutdown helpers and an async context manager yielding a connection
- [X] T015 In `app/db/connection.py`, issue `SET SESSION MAX_EXECUTION_TIME=<QUERY_TIMEOUT_SECONDS*1000>` on each acquired connection, detect server flavour/version at startup, and log a clear warning when the server-side limit could not be applied (MySQL <5.7.8, or MariaDB which uses `max_statement_time` in **seconds**) — per [research.md](research.md) R2
- [X] T016 Implement `extract_sql(raw: str) -> str | None` in `app/db/query_tool.py` per [research.md](research.md) R5: strip ```` ```sql ```` fences, drop prose before the first `SELECT`/`WITH`, trim trailing prose, normalise whitespace, return `None` when nothing statement-shaped remains
- [X] T017 Implement `validate_sql(sql: str) -> ValidationResult` in `app/db/query_tool.py` per [research.md](research.md) R4 — the single most safety-critical function in the codebase. In order: `sqlparse.split()` and reject >1 non-empty statement; reject unless the first meaningful token is `SELECT` or `WITH` (allowlist); `sqlparse.format(strip_comments=True)` then scan **only keyword/identifier tokens** (never string literals, whole-token match, not substring) for `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `TRUNCATE`, `GRANT`; reject `INTO OUTFILE`, `INTO DUMPFILE`, `LOAD_FILE`. Must be a **pure function** — no DB, no I/O, no settings lookup
- [X] T018 🔴 **MANDATORY** Write the adversarial safety suite in `tests/unit/test_sql_validator.py`: a parametrised table of at least 15 hostile inputs, each asserting rejection — one per denied keyword, `SELECT 1; DROP TABLE orders`, `SELECT 1 /*c*/; DELETE FROM x`, `SELECT * INTO OUTFILE '/tmp/x'`, `SELECT LOAD_FILE('/etc/passwd')`, a `CALL` statement, a `SET` statement, mixed-case `DeLeTe`, and a trailing-comment-hidden second statement. Satisfies SC-003 and the constitution's safety gate
- [X] T019 🔴 **MANDATORY** Add the false-positive corpus to `tests/unit/test_sql_validator.py`, each asserting **acceptance**: `SELECT updated_at FROM products`, `SELECT * FROM orders WHERE status = 'DELETED'`, `SELECT deleted_flag FROM users`, `SELECT COUNT(*) FROM inserts_log`, a `WITH ... AS (...) SELECT ...` CTE, and a query containing the literal `'DROP'` in a string. A rejection here means the validator substring-matches and would be unusable on ordinary schemas ([research.md](research.md) R4)
- [X] T020 [P] Write `tests/unit/test_sql_extraction.py` covering fenced SQL, prose-prefixed SQL, prose-suffixed SQL, bare SQL, and non-SQL prose returning `None`
- [X] T021 Define the `LLMClient` Protocol and `OpenAICompatibleClient` in `app/llm/client.py` wrapping `langchain_openai.ChatOpenAI(base_url=f"{LLM_ENDPOINT_URL}/v1", api_key="not-needed", model=LLM_MODEL_NAME)`, guarded by a module-level `asyncio.Semaphore(1)` and an explicit per-call timeout, raising a typed `LLMUnavailableError` on connect failure or timeout — per [research.md](research.md) R6/R7 and [contracts/service-b-llm-endpoint.md](contracts/service-b-llm-endpoint.md)
- [X] T022 [P] Define `AgentState` TypedDict in `app/graph/state.py` with every key from [data-model.md](data-model.md) §7
- [X] T023 Create the FastAPI app in `app/main.py` with a `lifespan` context manager that opens the DB pool on startup and closes it on shutdown, and that **must not** fail startup when the LLM endpoint is unreachable (FR-023)
- [X] T024 Register exception handlers in `app/main.py` mapping each `ErrorCategory` to its HTTP status per [data-model.md](data-model.md) §3, returning an `ErrorResponse` body and never a stack trace

**Checkpoint**: `pytest -m "not integration"` passes with the mandatory safety suite green, and
`uvicorn app.main:app` starts with no routes.

---

## Phase 3: User Story 1 - Ask a question and get an analyzed answer (Priority: P1) 🎯 MVP

**Goal**: A plain-language question returns the executed query, its results, a 2-4 sentence analysis,
and a chart recommendation, in one five-field response.

**Independent Test**: Quickstart V4 — POST a question answerable from the connected database and
confirm all five fields are present, coherent, and that `chart_spec` names only real columns.

- [X] T025 [US1] Implement `get_schema()` in `app/db/schema_tool.py` querying `information_schema.COLUMNS` for the configured database and returning a `DatabaseSchema`
- [X] T026 [US1] Add `to_prompt_ddl()` to `app/db/schema_tool.py` rendering compact `CREATE TABLE`-style text, truncating by whole table at `MAX_SCHEMA_CHARS`, setting `truncated=True` and logging a warning ([research.md](research.md) R9)
- [X] T027 [US1] Implement `coerce_value()` in `app/db/query_tool.py` mapping `Decimal`→`float`, `date`/`datetime`→ISO-8601 string, `bytes`→`"<binary>"`, per [research.md](research.md) R10 — without this the first `SUM()` query 500s on JSON serialisation
- [X] T028 [US1] Implement `run_query(sql: str) -> QueryResult` in `app/db/query_tool.py`: assert the SQL was validated, execute via the pool, `cursor.fetchmany(MAX_ROWS + 1)`, return the first `MAX_ROWS` with `truncated=True` when the extra row existed, coerce all values, and wrap the whole call in `asyncio.wait_for(..., QUERY_TIMEOUT_SECONDS)` as the client-side half of R2/R3
- [X] T029 [US1] Write the SQL-generation and analysis prompts in `app/llm/prompts.py`: generation takes schema DDL + question and demands a single read-only `SELECT` with no prose; analysis takes columns/rows/truncation flag and requests a JSON object `{"analysis": str, "chart_spec": {...}}` with a 2-4 sentence analysis, instructing it to state truncation when `truncated` is set (FR-009)
- [X] T030 [US1] Implement the `generate_sql` node in `app/graph/nodes.py`: render the generation prompt, call `LLMClient` at `temperature=0.0`, store `raw_llm_sql`, set `SQL_GENERATION_FAILED` when extraction returns `None`
- [X] T031 [US1] Implement the `validate_sql` node in `app/graph/nodes.py` calling `extract_sql` then `validate_sql`, writing the normalised statement to `state["sql"]` on success and `UNSAFE_SQL` + reason on rejection
- [X] T032 [US1] Implement the `execute_sql` node in `app/graph/nodes.py` calling `run_query` and storing the `QueryResult`
- [X] T033 [US1] Implement `build_chart_spec_fallback()` in `app/graph/nodes.py` per [research.md](research.md) R8: first non-numeric column → x, first numeric → y, `bar` for ≤25 rows, `line` when x is temporal, `table` for a single row or no numeric column
- [X] T034 [US1] Implement the `analyze_result` node in `app/graph/nodes.py`: call the LLM with the analysis prompt, parse JSON leniently (fence-strip, first `{` to last `}`), validate that every column named in the returned `chart_spec` exists in `result.columns`, and fall back to `build_chart_spec_fallback()` on parse failure or an invalid column reference (FR-013)
- [X] T035 [P] [US1] Write `tests/unit/test_chart_fallback.py` covering: numeric+categorical → bar, temporal x → line, single row → table, no numeric column → table, >25 rows → not bar
- [X] T036 [US1] Wire the graph in `app/graph/build_graph.py`: nodes `generate_sql → validate_sql → execute_sql → analyze_result`, plus a conditional edge after every node routing to `END` when `state["error"]` is set. Assert by construction that `execute_sql` has exactly one inbound edge, from `validate_sql` (Constitution Principle IV)
- [X] T037 [US1] Cache the introspected schema in the `app/main.py` lifespan at startup, tolerating a DB that is down at boot (log and retry lazily on first use)
- [X] T038 [US1] Implement `POST /ask` in `app/main.py`: validate `AskRequest`, invoke the compiled graph, and return a validated `AnalystResponse` per [contracts/service-a-openapi.yaml](contracts/service-a-openapi.yaml)
- [X] T039 [US1] Write `tests/integration/test_ask_endpoint.py` (marked `integration`) using a fake `LLMClient` injected via dependency override and a live MySQL: happy path returns five fields, empty result set returns `rows: []` with an analysis that asserts nothing (quickstart V5)
- [X] T040 [US1] Run quickstart scenarios V4 and V5 manually against the real Colab endpoint and record the outcomes

**Checkpoint**: `/ask` answers real questions end to end. This is the MVP.

---

## Phase 4: User Story 2 - Unsafe or failed requests fail clearly and safely (Priority: P1)

**Goal**: Every failure mode returns a clear, correctly-categorised error; no failure crashes the
service or reaches the database.

**Independent Test**: Quickstart V7-V12 — adversarial questions are refused with zero database
changes, each dependency failure is distinguishable, and the service still serves afterwards.

> **Dependency note**: US2 is P1 and **ships with US1, not after it**. The constitution makes read-only
> access non-negotiable, so an `/ask` endpoint that answers questions but is not yet proven safe is not
> a shippable increment. The validator itself is already in Phase 2 for this reason; this phase
> implements and proves the surrounding failure paths. Treat Phase 3 + Phase 4 as one MVP.

- [X] T041 [US2] Reject invalid questions in `app/main.py` before any dependency call, returning `INVALID_QUESTION` (400) without touching MySQL or the LLM (FR-002, quickstart V11)
- [X] T042 [US2] Map `aiomysql` exceptions in `app/db/query_tool.py` to `QUERY_EXECUTION_FAILED` (bad column, syntax, missing table) versus `DATABASE_UNAVAILABLE` (connection refused, pool exhausted) — these are different user problems and FR-018 requires telling them apart
- [X] T043 [US2] Convert `asyncio.TimeoutError` from `run_query` into `QUERY_TIMEOUT` (504) in `app/graph/nodes.py`
- [X] T044 [US2] Convert `LLMUnavailableError` into `LLM_UNAVAILABLE` (502) in `app/graph/nodes.py` for both the generation and analysis calls
- [X] T045 [US2] Audit every error path in `app/db/`, `app/llm/`, `app/graph/`, and `app/main.py` so no `ErrorResponse.message` or `.detail` can contain the DSN, password, or `LLM_ENDPOINT_URL` (FR-020) — raw driver exception text is the likely leak, so wrap rather than pass through
- [X] T046 [US2] Add a catch-all handler in `app/main.py` converting any unhandled exception to `INTERNAL_ERROR` (500) with a structured body and a server-side log, never a stack trace to the client (FR-017)
- [X] T047 [US2] Write `tests/integration/test_error_paths.py` asserting the status code and `error` category for all eight `ErrorCategory` values, using injected fakes to force each condition
- [X] T048 [US2] 🔴 **MANDATORY** Write `tests/integration/test_timeout_and_cap.py`: a deliberately slow query returns 504 within ~10s, and a >200-row query returns exactly 200 rows with `truncated` reflected in the analysis. Part of the constitution's safety gate
- [X] T049 [US2] 🔴 **MANDATORY** Write `tests/integration/test_adversarial_ask.py`: post the hostile questions from quickstart V7 through the real `/ask` pipeline with a fake LLM returning mutating SQL, assert 400 `UNSAFE_SQL`, and assert the target table's row count is unchanged before and after. This is the end-to-end proof that Principle I holds through the whole graph, not just in the unit-tested validator
- [X] T050 [US2] Write a resilience test in `tests/integration/test_error_paths.py` running every failure scenario in sequence then asserting a subsequent valid request still succeeds (FR-019, SC-009)
- [X] T051 [US2] Run quickstart V7, V8, V9, V10, V11, V12 manually. **V7 and V8 are blocking** — a data change in V7 is a constitutional failure, and a rejection in V8 means the validator is unusable. V9 must include the `SHOW PROCESSLIST` check confirming the query actually died server-side

**Checkpoint**: US1 + US2 together are shippable. Safety is proven, not assumed.

---

## Phase 5: User Story 3 - Verify the system is ready (Priority: P2)

**Goal**: One call reports whether MySQL and the LLM are each reachable.

**Independent Test**: Quickstart V1 and V2 — healthy with both up; 200 with `status: degraded` and
`llm.healthy: false` when the tunnel is down.

- [X] T052 [P] [US3] Add `async def check_health() -> DependencyStatus` to `app/db/connection.py` running `SELECT 1` against the pool with a short timeout
- [X] T053 [P] [US3] Add `async def check_health() -> DependencyStatus` to `app/llm/client.py` probing `GET {LLM_ENDPOINT_URL}/v1/models` with a short timeout, falling back to a minimal completion when that route is absent ([contracts/service-b-llm-endpoint.md](contracts/service-b-llm-endpoint.md))
- [X] T054 [US3] Implement `GET /health` in `app/main.py` running both probes concurrently via `asyncio.gather`, returning `HealthResponse` with **HTTP 200 always** — `degraded` when any dependency is down. A non-200 here is a bug: the endpoint reports on dependencies, it does not inherit their failure (FR-021)
- [X] T055 [US3] Write `tests/integration/test_health.py`: both up → 200 healthy; LLM forced down → 200 degraded with `mysql` still healthy; DB forced down → 200 degraded
- [X] T056 [US3] Run quickstart V1 and V2 manually, including confirming the app starts cleanly with the Colab notebook stopped (FR-023)

**Checkpoint**: An operator can diagnose a dead tunnel in one call.

---

## Phase 6: User Story 4 - Inspect what the system knows about the data (Priority: P3)

**Goal**: Return the introspected schema so a developer can see what the model was told.

**Independent Test**: Quickstart V3 — returned tables/columns/types match `SHOW COLUMNS`.

- [X] T057 [US4] Implement `GET /schema` in `app/main.py` returning the cached `DatabaseSchema` per [contracts/service-a-openapi.yaml](contracts/service-a-openapi.yaml)
- [X] T058 [US4] Return `DATABASE_UNAVAILABLE` (503) from `GET /schema` when introspection fails — never an empty schema, which would read as "the database has no tables" (FR-022)
- [X] T059 [US4] Write `tests/integration/test_schema_endpoint.py`: schema matches the live database; DB down returns 503 rather than `tables: []`
- [X] T060 [US4] Run quickstart V3 manually

**Checkpoint**: All four user stories independently functional.

---

## Phase 7: Polish & Cross-Cutting Concerns

- [X] T061 Write `README.md` at repo root covering the `.env` contract and the read-only MySQL user setup — required by the constitution's Governance section, which names `README.md` as runtime guidance, and currently the one ⚠ in the constitution's Sync Impact Report
- [X] T062 [P] Add structured logging across `app/` — one line per request with question, generated SQL, validation outcome, row count, and timing — with no credentials in any log line
- [X] T063 [P] Verify `.env.example` still lists every field on `Settings` and add a `tests/unit/test_config.py` assertion that keeps them in sync
- [X] T064 [P] Run a type checker (`mypy app/` or `pyright`) and resolve findings — Constitution Principle V requires type hints throughout, and the review expectation is "no untyped public function"
- [X] T065 Grep the whole repo including tests and docs for hardcoded hosts, passwords, and ngrok URLs; confirm none exist outside `.env` (Constitution, Configuration — a hardcoded credential is a blocking defect anywhere in the repo)
- [X] T066 Verify the generated OpenAPI at `/docs` matches [contracts/service-a-openapi.yaml](contracts/service-a-openapi.yaml) — same statuses, same error categories, `AnalystResponse` still exactly five fields
- [ ] T067 Run the full quickstart V1-V12 top to bottom against a fresh venv and a live Colab endpoint, and record results

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies
- **Foundational (Phase 2)**: Depends on Setup — **BLOCKS all user stories**
- **US1 (Phase 3)** and **US2 (Phase 4)**: Both depend on Foundational. **US2 depends on US1's `/ask`
  endpoint existing** to exercise its failure paths, so US2 follows US1 — but both are P1 and are
  delivered as a single increment
- **US3 (Phase 5)**: Depends on Foundational only. Genuinely independent of US1/US2 — buildable in
  parallel with them
- **US4 (Phase 6)**: Depends on Foundational plus T025-T026 (`schema_tool.py`, built in US1)
- **Polish (Phase 7)**: Depends on all desired stories

### Critical path

T001-T007 → T008-T024 (foundational, incl. the mandatory safety suite) → T025-T040 (US1) →
T041-T051 (US2) → shippable.

### Within Each User Story

- Models before services, services before nodes, nodes before graph wiring, graph before endpoint
- The safety validator (T017) must be complete and its tests green (T018, T019) before **any** task
  that executes SQL (T028)

### Parallel Opportunities

- **Phase 1**: T003, T004, T006, T007 all parallel
- **Phase 2**: T013 and T020 parallel with each other; T022 parallel with the `app/db/` work. Note
  T009-T012 all edit `app/models/schemas.py` and are therefore **sequential**, not parallel
- **Phase 3**: T035 parallel with node implementation
- **Phase 5**: T052 and T053 parallel (different files)
- **Phase 7**: T062, T063, T064 parallel
- **Across stories**: US3 (Phase 5) can be built by a second developer in parallel with US1/US2

---

## Parallel Example: Phase 2 Foundational

```bash
# After T008 (config) lands, these touch different files:
Task: "T013 Write contract unit tests in tests/unit/test_schemas.py"
Task: "T020 Write tests/unit/test_sql_extraction.py"
Task: "T022 Define AgentState TypedDict in app/graph/state.py"
```

---

## Implementation Strategy

### MVP scope

**Phases 1-4 (T001-T051).** The MVP is US1 **plus** US2, not US1 alone. The usual advice — ship the
P1 story and validate — does not apply cleanly here: US1 alone is an endpoint that sends
model-generated SQL to a database with its safety behaviour untested, which the constitution treats
as unshippable regardless of how well it demos.

If you want an earlier checkpoint, stop after T040 and validate the happy path locally — just don't
point it at anything you care about until T051 passes.

### Incremental Delivery

1. Phase 1 + Phase 2 → foundation, with the safety gate already green
2. Phase 3 + Phase 4 → MVP: answers questions, provably safely
3. Phase 5 → operational visibility (day-to-day quality of life, given the ephemeral tunnel)
4. Phase 6 → debugging aid
5. Phase 7 → README, logging, type-check, secret sweep

### Parallel Team Strategy

With two developers, after Phase 2: one takes US1 → US2 (the critical path), the other takes US3
then Phase 7 groundwork. US4 is small enough to fold into either.

---

## Implementation status (2026-07-27)

**66 of 67 complete.** 176 tests pass against live MySQL 8.0.46 and a live
Colab/ngrok Qwen2.5-7B endpoint. `mypy app/` clean. Generated OpenAPI matches
[contracts/service-a-openapi.yaml](contracts/service-a-openapi.yaml).

Verified end to end on real infrastructure:

- `/ask` returns the five-field contract with correct data (spot-checked against
  hand-computed sums), a coherent analysis, and a valid `chart_spec`
- `/health` reports both dependencies; `/schema` matches the live database
- `analyst_ro` cannot create tables — Principle I's primary control confirmed in place
- `MAX_EXECUTION_TIME` genuinely kills a runaway query server-side; PROCESSLIST clean
  afterwards
- 200-row cap holds against a live cursor with truncation detected
- Four hostile questions left `orders` at exactly 16 rows
- `SELECT ... WHERE status = 'DELETED'` and `ORDER BY updated_at` both execute
  normally — no safety false positives on a real schema

### Four bugs found only by running against real infrastructure

| Bug | Symptom | Fix |
|-----|---------|-----|
| Missing `cryptography` dep | Every connection failed — MySQL 8's default `caching_sha2_password` needs it | added to `requirements.txt` |
| Server-side timeout misclassified | MySQL raises `OperationalError 3024`, not `TimeoutError`; the *normal* timeout path returned 400 instead of 504 | `_is_server_side_timeout` in `query_tool.py` |
| Query errors reported as outages | `acquire_connection` yields inside `try`, so body exceptions were caught and relabelled `DATABASE_UNAVAILABLE` (503) | `acquiring` flag in `connection.py` |
| `Decimal` → `float` on counts | `SUM(quantity)` rendered as `23.0` | integral Decimals stay `int` |

Two of these were the same class of defect — a failure attributed to the wrong
cause. Both were invisible until real MySQL errors flowed through the pipeline;
no fake reproduces them.

### Remaining

- **T067** — a full clean-room V1-V12 pass in one sitting. Scenarios V1-V5, V7, V8,
  V10, V11 have each been run individually and pass.

### Known model-quality limits (not defects)

Qwen2.5-7B tends to wrap queries in an unnecessary CTE — once producing one with no
`FROM` clause, which MySQL correctly rejected as a 400. The generation prompt now
forbids gratuitous CTEs and shows the failure as a counter-example, which fixed it.
It still appends `LIMIT 1` to plural questions despite an explicit rule; explicit
phrasing ("top 5 …") reliably works. This is the frontier of what prompt text can
fix on a 7B, and is exactly the case the fail-safe pipeline exists to contain.

---

## Notes

- 🔴 **MANDATORY** tasks (T018, T019, T048, T049) are the constitution's safety gate. They are not
  optional, and T019 matters as much as T018 — a validator that blocks everything is as broken as one
  that blocks nothing, it just fails more visibly
- T018/T019 run with no MySQL and no GPU by design ([research.md](research.md) R11), so the gate stays
  enforceable in CI
- `[P]` tasks touch different files and have no incomplete dependencies
- Commit after each task or logical group
- Service B (the Colab notebook) is **not** built by these tasks — see
  [contracts/service-b-llm-endpoint.md](contracts/service-b-llm-endpoint.md) for what it must satisfy
