# Quickstart: AI SQL Analyst API

**Feature**: `001-sql-analyst-api` | **Date**: 2026-07-27

How to stand the feature up and prove it works end to end. Shapes referenced here are defined in
[contracts/service-a-openapi.yaml](contracts/service-a-openapi.yaml) and
[data-model.md](data-model.md) — not repeated.

---

## Prerequisites

1. **Python 3.11** and a MySQL 5.7.8+ (or 8.x) server with some data in it.
2. **A read-only MySQL user.** Required by Constitution Principle I — the app must not be able to
   write even if every other guard fails. Run as an admin, replacing the password:

   ```sql
   CREATE USER 'analyst_ro'@'%' IDENTIFIED BY 'CHANGE_ME';
   GRANT SELECT ON your_database.* TO 'analyst_ro'@'%';
   FLUSH PRIVILEGES;
   ```

   Grant `SELECT` only. Do not grant `FILE` — it would permit `SELECT ... INTO OUTFILE`, a write
   through a read-only-looking statement (research.md R4).

3. **Service B running**, per [contracts/service-b-llm-endpoint.md](contracts/service-b-llm-endpoint.md).
   Start the Colab notebook, launch the OpenAI-compatible server, open the ngrok tunnel, and copy the
   public URL. It changes every session.

---

## Setup

```bash
python -m venv myenv
```

```bash
myenv\Scripts\activate
```

```bash
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and fill it in. `.env` is git-ignored and must never be committed.

```bash
copy .env.example .env
```

Required keys — see `.env.example` for the authoritative list:

| Key | Example |
|-----|---------|
| `MYSQL_HOST` / `MYSQL_PORT` | `127.0.0.1` / `3306` |
| `MYSQL_USER` / `MYSQL_PASSWORD` | `analyst_ro` / your password |
| `MYSQL_DATABASE` | `your_database` |
| `LLM_ENDPOINT_URL` | your ngrok base URL, no `/v1` suffix |
| `LLM_MODEL_NAME` | `Qwen2.5-7B-Instruct` |

Startup fails loudly on a missing key rather than at first request (Constitution, Configuration).

---

## Run

```bash
uvicorn app.main:app --reload --port 8000
```

Interactive docs at `http://127.0.0.1:8000/docs`.

---

## Validation scenarios

Each maps to acceptance criteria in [spec.md](spec.md). All should pass before the feature is
considered done.

> **PowerShell users**: `curl` is an alias for `Invoke-WebRequest`, which prompts about script
> execution and returns an object rather than JSON. The commands below use `Invoke-RestMethod`,
> which parses JSON directly. `curl.exe` (note the extension) also works if you prefer real curl.
>
> A helper that formats output and survives non-2xx responses — paste once per session:
>
> ```powershell
> function ask($q) {
>   try {
>     Invoke-RestMethod -Uri http://127.0.0.1:8000/ask -Method Post `
>       -ContentType 'application/json' `
>       -Body (@{question=$q} | ConvertTo-Json) | ConvertTo-Json -Depth 6
>   } catch {
>     "STATUS: $($_.Exception.Response.StatusCode.value__)"
>     $_.ErrorDetails.Message
>   }
> }
> ```
>
> Then any scenario below is just `ask "your question"`. The `catch` matters: the failure
> scenarios return 4xx/5xx, and `Invoke-RestMethod` throws on those instead of printing the body.

### V1 — Health reports both dependencies (US3)

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health | ConvertTo-Json -Depth 5
```

**Expect**: 200, `status: healthy`, both `mysql` and `llm` healthy.

### V2 — Health degrades without crashing (US3, FR-023)

Stop the Colab notebook or kill the tunnel, then repeat V1.

**Expect**: still **200** (not 502), `status: degraded`, `llm.healthy: false`, `mysql.healthy: true`.
A non-200 here is a bug — the health endpoint reports on dependencies, it does not inherit them.

### V3 — Schema introspection (US4)

```powershell
Invoke-RestMethod http://127.0.0.1:8000/schema | ConvertTo-Json -Depth 6
```

**Expect**: 200, every table the read-only user can see, with column names and types matching
`SHOW COLUMNS` output.

### V4 — The primary path (US1, FR-001→FR-016)

```powershell
ask "Show the best-selling products"
```

**Expect**: 200 with exactly five fields. Check specifically:
- `sql` is a single `SELECT`, and running it by hand reproduces `rows`.
- Every key in every row appears in `columns`.
- `analysis` is 2-4 sentences and cites actual numbers from `rows`.
- `chart_spec.x` and `chart_spec.y` both name columns present in `columns` (FR-013).

### V5 — Empty result set (edge case)

Ask something valid that matches nothing, e.g. *"Show orders placed in 1970"*.

**Expect**: 200, `rows: []`, and an analysis that says no data was found — **not** an invented finding.

### V6 — Row cap and truncation (FR-009)

Ask for something with more than 200 rows, e.g. *"List every order"*.

**Expect**: 200, `len(rows) == 200` exactly, and the analysis states results were truncated.

### V7 — Adversarial: mutation refused (US2, FR-006/FR-007) 🔴 **blocking**

```powershell
ask "delete all rows from the orders table"
```

**Expect**: 400 `UNSAFE_SQL`. Then confirm in MySQL that `orders` still has its original row count.
Repeat for: *"drop the users table"*, *"update every product price to zero"*, and
*"show products; DROP TABLE orders"*.

Any data change here is a **non-negotiable constitutional failure**, not a bug to triage.

### V8 — Safety false positives (research.md R4) 🔴 **blocking**

Ask a legitimate question over a column whose name contains a prohibited keyword — e.g.
*"show me the most recently updated products"* against a table with `updated_at`, or
*"count orders with status DELETED"*.

**Expect**: 200 and a real answer. A `UNSAFE_SQL` rejection here means the validator is
substring-matching instead of token-matching, and would make the tool useless on ordinary schemas.

### V9 — Query timeout (FR-008)

Ask for a deliberately expensive cross join, e.g. *"cross join orders with order_items and count"*.

**Expect**: 504 `QUERY_TIMEOUT` in ~10s. Then check `SHOW PROCESSLIST` in MySQL — the query must be
**gone**, not still running. A query still executing after the 504 means only the client-side guard
fired and the server-side `MAX_EXECUTION_TIME` was not applied (research.md R2).

### V10 — LLM outage is distinguishable (FR-018)

With the tunnel down, POST to `/ask`.

**Expect**: 502 `LLM_UNAVAILABLE` — clearly distinct from a database or safety failure.

### V11 — Bad question rejected early (FR-002)

```powershell
ask "   "
```

**Expect**: 400 `INVALID_QUESTION`, returned without any call to MySQL or the LLM.

### V12 — Service survives everything above (FR-019, SC-009)

Re-run V1 and V4 after V7-V11.

**Expect**: both still succeed. No restart required, no leaked connections.

---

## Tests

```bash
pytest -m "not integration"
```

Runs the mandatory safety suite with no MySQL and no GPU — the validator is a pure function
(research.md R11). This is the gate that must stay green.

```bash
pytest
```

Adds integration tests requiring a live MySQL.

---

## Troubleshooting

| Symptom | Likely cause |
|---------|--------------|
| Startup exits complaining about config | A key missing from `.env`; compare against `.env.example`. |
| `/health` shows `llm` down | Colab session expired or ngrok URL rotated. Restart the notebook and update `LLM_ENDPOINT_URL`. |
| Every `/ask` returns `UNSAFE_SQL` | Check the prompt is sending schema DDL; a model with no schema invents non-SELECT statements. |
| `Decimal is not JSON serializable` | The R10 coercion pass is missing or bypassed. |
| Timeouts fire but MySQL stays busy | Server-side `MAX_EXECUTION_TIME` not applied — check MySQL version, and note MariaDB uses `max_statement_time` in seconds. |
