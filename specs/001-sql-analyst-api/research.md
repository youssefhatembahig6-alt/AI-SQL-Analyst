# Phase 0 Research: AI SQL Analyst API

**Feature**: `001-sql-analyst-api` | **Date**: 2026-07-27

Resolves every NEEDS CLARIFICATION in the plan's Technical Context. Each item records the decision,
why, and what was rejected.

---

## R1. MySQL driver and connection pooling

**Decision**: `aiomysql` with a module-level pool created on FastAPI startup
(`minsize=1, maxsize=5`), exposed through an async context manager in `app/db/connection.py`.

**Rationale**: Constitution Principle V forbids blocking the event loop, so a native asyncio driver
is required rather than `mysql-connector-python` or `PyMySQL` behind a thread pool. `aiomysql` is
mature, has built-in pooling, and returns plain tuples/dicts without an ORM layer we do not need —
we execute one model-generated string per request and never map objects.

**Alternatives considered**:
- `asyncmy` — faster (Cython), but thinner ecosystem and less battle-tested; performance is
  irrelevant at this feature's scale (single-user dev tool).
- SQLAlchemy Core with `aiomysql` — adds an abstraction whose main value is query building, which we
  explicitly do not do; the SQL arrives as text from the model.
- `mysql-connector-python` in a `run_in_executor` — works, but puts a thread pool between us and the
  query for no gain and complicates timeout cancellation.

---

## R2. Enforcing the 10-second query timeout

**Decision**: Defence in depth, both layers required:
1. **Server-side**: set the session variable `SET SESSION MAX_EXECUTION_TIME=10000` on every pooled
   connection at acquisition. MySQL then kills the statement itself.
2. **Client-side**: wrap the execute/fetch in `asyncio.wait_for(..., timeout=10)` as an outer guard.

**Rationale**: This is the single most important correctness detail in the feature. `asyncio.wait_for`
alone is **not sufficient** — cancelling the Python coroutine abandons the client-side wait but
leaves the query running on the MySQL server, burning CPU until it completes on its own. A few of
those and the database is saturated even though every request "timed out" correctly. The server-side
variable is what actually stops the work; the client-side guard is what protects against a connection
that hangs before the server ever sees the statement (network partition, exhausted pool).

**Caveat to encode in tests**: `MAX_EXECUTION_TIME` applies only to read-only `SELECT` statements,
which is exactly our case, and requires MySQL 5.7.8+. On older servers, or on MariaDB (which uses
`max_statement_time`, in **seconds** not milliseconds), the server-side half silently does nothing.
Startup MUST detect the server flavour/version and log a warning if the server-side limit could not
be applied, so the operator knows only the weaker guard is active.

**Alternatives considered**:
- Client-side `wait_for` only — rejected for the runaway-query reason above.
- A watchdog issuing `KILL QUERY` on a second connection — correct but far more machinery than
  setting a session variable, and needs a second connection precisely when the pool may be starved.

---

## R3. Enforcing the 200-row cap

**Decision**: Do **not** rewrite the SQL. Execute the model's query as validated, then
`cursor.fetchmany(201)`. If 201 rows come back, return the first 200 and set `truncated = True`.

**Rationale**: Appending or injecting `LIMIT 200` means mutating a string that just passed the safety
validator, which reopens the validation question (what if it already has a `LIMIT`? a `UNION`? a
trailing comment?). Fetching one extra row is the standard has-more probe and needs no rewriting.
Combined with R2's timeout, an enormous result set is bounded in time even though the server may
still materialise it.

**Truncation visibility (FR-009)**: `truncated` cannot be a top-level response field — Principle II
fixes the contract at five fields. It is surfaced by instructing the analysis step that results were
truncated, so the sentence the user reads says so. The flag lives in the graph state, not the
response.

**Alternatives considered**:
- Rewrite to add `LIMIT 200` — rejected above.
- `fetchall()` then slice — rejected: pulls the whole result set into memory first, defeating the point.

---

## R4. SQL safety validation

**Decision**: `sqlparse`-based, allowlist-first, in `app/db/query_tool.py`:

1. Strip markdown fences and surrounding prose (see R5).
2. `sqlparse.split()` → **reject if more than one non-empty statement**. This is the multi-statement
   check, and it is done structurally rather than by counting `;` characters.
3. Parse the single statement; **reject unless its first meaningful token is `SELECT` or `WITH`**
   (allowlist).
4. Re-serialise with `sqlparse.format(strip_comments=True)`, then scan **only identifier and keyword
   tokens** — never string literals — for the prohibited set: `INSERT`, `UPDATE`, `DELETE`, `DROP`,
   `ALTER`, `TRUNCATE`, `GRANT`. Match on whole tokens, not substrings.
5. Additionally reject `INTO OUTFILE` / `INTO DUMPFILE` (writes files via a `SELECT`) and `LOAD_FILE`.

**Rationale**: A naive `if "UPDATE" in sql.upper()` — the obvious reading of the constitution's
denylist — is wrong in both directions, and the spec's edge cases already name the failures:

- **False positives**: a column named `updated_at` contains `UPDATE`; `deleted_flag` contains
  `DELETE`; a filter `WHERE status = 'DELETED'` contains `DELETE`. Substring matching refuses
  perfectly safe analytics queries, and does it on exactly the columns an analyst most wants.
- **False negatives**: `;` counting misses `/*comment*/;`, and a denylist alone permits anything not
  on it. The allowlist in step 3 is what makes this sound — `SELECT`/`WITH` only means `CALL`,
  `HANDLER`, `SET`, `REPLACE`, and everything else invented later are refused by default.

Step 5 exists because `SELECT ... INTO OUTFILE` is a write that passes a `SELECT` allowlist. It is
blocked at the database level too (the read-only user has no `FILE` privilege), which is why
Principle I insists on both layers.

**Alternatives considered**:
- Regex-only denylist — rejected: cannot distinguish a keyword from a string literal or identifier.
- Full SQL grammar validation (`sqlglot`) — stronger, and worth revisiting, but heavier; `sqlparse`
  plus an allowlist covers the threat model here.
- Relying solely on the read-only grant — rejected: the constitution requires both, and the grant
  gives a MySQL error rather than a clear "unsafe request" message to the user.

---

## R5. Extracting SQL from model output

**Decision**: A dedicated extraction step before validation: strip ```` ```sql ```` / ```` ``` ````
fences, drop leading prose up to the first `SELECT`/`WITH`, trim trailing prose after the final `;`
or end of statement, and normalise whitespace. If nothing statement-shaped remains, fail with
`SQL_GENERATION_FAILED` rather than passing junk to the validator.

**Rationale**: A 7B instruct model reliably wraps SQL in fences and often prefixes "Here is the
query:". This is a formatting concern and must not be conflated with the safety validator — keeping
them separate means the validator only ever sees a candidate statement, and its test suite stays
about safety rather than about markdown.

---

## R6. Talking to Service B (the Colab LLM)

**Decision**: Service B MUST expose an **OpenAI-compatible `POST /v1/chat/completions`**, and Service
A calls it via `langchain_openai.ChatOpenAI(base_url=f"{LLM_ENDPOINT_URL}/v1", api_key="not-needed",
model="Qwen2.5-7B-Instruct")`, wrapped behind a local `LLMClient` Protocol in `app/llm/client.py`.

**This deviates from the `/generate` endpoint named in the plan input.** Constitution Principle III
requires the backend to "treat it strictly as a remote OpenAI-compatible HTTP endpoint … so that the
endpoint can be swapped for any other OpenAI-compatible provider without code changes." A bespoke
`/generate` contract fails that test: swapping in vLLM, Ollama, Together, or a hosted API would mean
rewriting the client. Since Service B is not yet built and is out of scope for `/speckit-implement`,
conforming it now costs nothing — an OpenAI-compatible shim over a `transformers` pipeline is a few
dozen lines, and `vllm.entrypoints.openai.api_server` provides it for free.

Using `ChatOpenAI` rather than a hand-rolled `httpx` client also satisfies Principle IV's "LangChain
is used only to wrap prompt construction and the LLM call" directly, instead of adding a parallel
HTTP layer beside LangChain.

The `LLMClient` Protocol still wraps it so the graph nodes depend on our interface, not LangChain's,
and so tests can inject a fake without HTTP.

**Alternatives considered**:
- Keep `/generate` and record a Complexity Tracking violation — available if you prefer, but it
  buys nothing: the constitution would be violated on day two of a stack that is not yet written.
- Keep `/generate` behind an adapter selected by an `LLM_API_STYLE` env var — supports both, but adds
  a config axis and a second code path to test for a service that has exactly one deployment.

---

## R7. Concurrency against a single-GPU Colab

**Decision**: An `asyncio.Semaphore(1)` around LLM calls in `app/llm/client.py`, plus an explicit
per-call HTTP timeout (60s, configurable) and a distinct `LLM_UNAVAILABLE` error on connect failure.

**Rationale**: One Colab T4 serving a 7B model handles one generation at a time; concurrent requests
queue in the notebook and blow past client timeouts, producing confusing partial failures. Serialising
at the client makes the queue explicit and bounded. Note each `/ask` makes **two** LLM round trips
(generation, then analysis), so end-to-end latency is at least two generations — this is what drives
the spec's 30s SC-005 budget.

---

## R8. Getting structured output from a 7B model

**Decision**: Two prompts with different strategies.
- **SQL generation**: ask for raw SQL only; extract per R5. Do not ask for JSON.
- **Analysis + chart**: ask for a JSON object `{"analysis": str, "chart_spec": {...}}`, parse
  leniently (fence-strip, first `{` to last `}`), and on parse failure **fall back to a deterministic
  chart heuristic** rather than failing the request.

**Chart heuristic fallback**: first non-numeric column → x-axis, first numeric column → y-axis;
`bar` for ≤25 rows, `line` if the x column is temporal, `table` for a single row or no numeric column.

**Rationale**: Qwen2.5-7B is not reliable at constrained JSON. FR-013 requires that every column named
in `chart_spec` exists in the result set — that check is deterministic and cheap, so it belongs in
code, not in the prompt. Once the code validates the model's suggestion anyway, generating a fallback
from the same rules costs nothing and converts a class of hard failures into a slightly less clever
chart. The analysis text has no such fallback: if the model cannot be reached, the request fails.

**Alternatives considered**:
- Grammar-constrained decoding (outlines/GBNF) — the correct long-term fix, but it must be
  implemented in Service B, which is out of scope here.
- Retry on parse failure — rejected; the spec's "fail fast, no repair loop" assumption applies, and a
  retry doubles worst-case latency against a single-GPU backend.

---

## R9. Schema introspection and prompt size

**Decision**: One `information_schema.COLUMNS` query at startup, cached in module state, refreshed
only on restart (per the spec's schema-freshness assumption). Rendered for the prompt as compact
`CREATE TABLE`-style DDL. If the rendered schema exceeds a configured character budget
(`MAX_SCHEMA_CHARS`, default 12000), truncate by table and log a warning.

**Rationale**: Introspecting per request adds a round trip to every question for data that changes on
the order of never. The character budget addresses the spec's large-schema edge case and FR-014's
sibling concern — a 7B model has a finite window, and silently overflowing it produces bad SQL rather
than an error.

---

## R10. Serialising MySQL values to JSON

**Decision**: A single coercion pass over result rows before they enter the response model:
`Decimal` → `float`, `date`/`datetime` → ISO-8601 string, `bytes` → `"<binary>"` placeholder,
`None` → `null`.

**Rationale**: The spec's edge case about unrepresentable values is real and hits immediately —
`SUM()` and `COUNT()` over MySQL return `Decimal`, which is not JSON-serialisable, so the very first
"best-selling products" query would 500 without this. Doing it in one place before validation means
`rows: list[dict]` is honestly typed. `Decimal → float` accepts precision loss, which is correct for
a charting/analysis tool and wrong for financial ledgers — noted as a limit, not a bug.

---

## R11. Testing approach

**Decision**: `pytest` + `pytest-asyncio` + `httpx.ASGITransport` for endpoint tests. The safety
validator is tested as a **pure function with no database at all** — a parametrised table of
adversarial strings — so the mandatory safety suite runs in CI without MySQL or a GPU. Integration
tests requiring a live MySQL are marked `@pytest.mark.integration` and skipped by default.

**Rationale**: Constitution's safety gate makes these tests mandatory; mandatory tests that need a
live database and an ngrok tunnel get skipped in practice, which defeats the gate. Keeping the
validator pure is what makes the gate enforceable. The 15 adversarial cases in SC-003 and the
false-positive cases from R4 (`updated_at`, `'DELETED'`) are the seed corpus.
