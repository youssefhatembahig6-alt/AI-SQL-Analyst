# Phase 1 Data Model: AI SQL Analyst API

**Feature**: `001-sql-analyst-api` | **Date**: 2026-07-27

All models are Pydantic v2 in `app/models/schemas.py` unless noted. LangGraph state is a `TypedDict`
in `app/graph/state.py` — deliberately not a Pydantic model, because LangGraph merges partial node
returns into the state dict and Pydantic validation on every merge fights that.

---

## 1. Request models

### `AskRequest`

| Field | Type | Validation | Notes |
|-------|------|-----------|-------|
| `question` | `str` | `min_length=1`, `max_length=1000`, must not be whitespace-only | FR-002 |

Whitespace-only rejection uses a `field_validator` that strips and re-checks — `min_length=1` alone
accepts `"   "`.

---

## 2. Response models (success)

### `AnalystResponse` — the contract fixed by Constitution Principle II

**Exactly five fields. Adding a sixth requires a constitutional amendment.**

| Field | Type | Validation |
|-------|------|-----------|
| `sql` | `str` | non-empty; the validated statement actually executed |
| `columns` | `list[str]` | may be empty only when `rows` is empty |
| `rows` | `list[dict[str, Any]]` | `max_length=200` (FR-009); every dict's keys must equal `columns` |
| `analysis` | `str` | non-empty |
| `chart_spec` | `ChartSpec` | see below |

Cross-field model validator: every key in every row appears in `columns`, and every column named in
`chart_spec` appears in `columns` (FR-013). A violation is an internal error, not a user error — it
means the pipeline produced something incoherent, and it must fail rather than ship.

### `ChartSpec`

| Field | Type | Validation |
|-------|------|-----------|
| `chart_type` | `Literal["bar","line","pie","scatter","table"]` | |
| `x` | `str \| None` | must be in `columns`, or `None` for `table` |
| `y` | `str \| None` | must be in `columns`, or `None` for `table` |
| `series` | `str \| None` | optional grouping column; must be in `columns` if set |

Serialised as a plain `dict` in the response, satisfying the constitution's "`chart_spec` (dict with
chart_type and axis mapping)" while keeping validation typed internally.

---

## 3. Response models (failure)

### `ErrorResponse` — per FR-020a

| Field | Type | Notes |
|-------|------|-------|
| `error` | `ErrorCategory` | machine-readable |
| `message` | `str` | human-readable, safe to display |
| `detail` | `str \| None` | optional extra context, never credentials or endpoint URLs (FR-020) |

### `ErrorCategory` (enum) — FR-018

| Value | HTTP | Meaning |
|-------|------|---------|
| `INVALID_QUESTION` | 400 | empty/too long question |
| `UNSAFE_SQL` | 400 | validator rejected the generated statement |
| `SQL_GENERATION_FAILED` | 422 | model output contained no usable statement |
| `QUERY_EXECUTION_FAILED` | 400 | MySQL error — bad column, syntax, missing table |
| `QUERY_TIMEOUT` | 504 | exceeded the 10s limit |
| `LLM_UNAVAILABLE` | 502 | tunnel unreachable or LLM call timed out |
| `DATABASE_UNAVAILABLE` | 503 | pool exhausted or connection refused |
| `INTERNAL_ERROR` | 500 | anything else; still a structured body, never a stack trace |

---

## 4. Schema introspection models

### `ColumnInfo`
| Field | Type |
|-------|------|
| `name` | `str` |
| `data_type` | `str` |
| `nullable` | `bool` |

### `TableInfo`
| Field | Type |
|-------|------|
| `name` | `str` |
| `columns` | `list[ColumnInfo]` |

### `DatabaseSchema`
| Field | Type | Notes |
|-------|------|-------|
| `database` | `str` | schema name |
| `tables` | `list[TableInfo]` | |
| `truncated` | `bool` | true when trimmed to `MAX_SCHEMA_CHARS` (R9) |

Method `to_prompt_ddl() -> str` renders compact `CREATE TABLE`-style text for the generation prompt.

---

## 5. Health models

### `DependencyStatus`
| Field | Type |
|-------|------|
| `name` | `Literal["mysql","llm"]` |
| `healthy` | `bool` |
| `detail` | `str \| None` |

### `HealthResponse`
| Field | Type | Notes |
|-------|------|-------|
| `status` | `Literal["healthy","degraded"]` | `degraded` if any dependency is down |
| `dependencies` | `list[DependencyStatus]` | FR-021 |

Always returns HTTP 200, including when degraded — the health endpoint reports on dependencies, it
does not inherit their failure (FR-021, FR-023).

---

## 6. Internal models (not serialised to clients)

### `QueryResult` (`app/db/query_tool.py`)
| Field | Type | Notes |
|-------|------|-------|
| `columns` | `list[str]` | |
| `rows` | `list[dict[str, Any]]` | ≤200, values already JSON-coerced per R10 |
| `truncated` | `bool` | true when a 201st row existed (R3) |
| `row_count` | `int` | rows returned, post-cap |

### `ValidationResult` (`app/db/query_tool.py`)
| Field | Type | Notes |
|-------|------|-------|
| `is_safe` | `bool` | |
| `sql` | `str` | normalised statement, set only when safe |
| `reason` | `str \| None` | rejection reason when unsafe |

---

## 7. LangGraph state

### `AgentState` (`TypedDict`, `app/graph/state.py`)

| Key | Type | Written by |
|-----|------|-----------|
| `question` | `str` | entry |
| `schema_ddl` | `str` | entry (from cache) |
| `raw_llm_sql` | `str \| None` | `generate_sql` |
| `sql` | `str \| None` | `validate_sql` (normalised) |
| `validation_reason` | `str \| None` | `validate_sql` |
| `result` | `QueryResult \| None` | `execute_sql` |
| `analysis` | `str \| None` | `analyze_result` |
| `chart_spec` | `ChartSpec \| None` | `analyze_result` |
| `error` | `ErrorCategory \| None` | any node |
| `error_message` | `str \| None` | any node |

Any node setting `error` routes straight to `END` via a conditional edge. This is what makes the
safety gate unbypassable (Principle IV): `execute_sql` is reachable *only* from `validate_sql`'s
success branch, so there is no graph path from generation to execution that skips validation.

---

## 8. Entity mapping to spec

| Spec entity | Model |
|-------------|-------|
| Question | `AskRequest.question` |
| Database Schema | `DatabaseSchema` |
| Generated Query | `AgentState.raw_llm_sql` → `ValidationResult` → `AgentState.sql` |
| Result Set | `QueryResult` |
| Analysis | `AnalystResponse.analysis` |
| Chart Specification | `ChartSpec` |
| Analyst Response | `AnalystResponse` |
| Failure | `ErrorResponse` + `ErrorCategory` |
