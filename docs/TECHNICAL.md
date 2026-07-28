# AI SQL Analyst

Ask a question in plain English, get back the SQL that answered it, the results, a
short written analysis, and a chart — in a chat interface, or as one JSON response.

```
POST /ask  {"question": "Show the best-selling products"}
   -> {"sql": ..., "columns": [...], "rows": [...], "analysis": "...", "chart_spec": {...}}
```

Open **http://127.0.0.1:8000/** for the chat UI, or call the API directly.

Inference is **not** hosted here. The backend calls an externally-hosted
Qwen2.5-7B-Instruct over HTTP as an OpenAI-compatible endpoint.

---

## Architecture

Two services:

| | Service A (this repo) | Service B (external) |
|---|---|---|
| What | FastAPI + LangGraph agent, MySQL tools | Qwen2.5-7B-Instruct |
| Where | localhost | Google Colab, exposed via ngrok |
| Built by | this repo | you, separately — see [contracts/service-b-llm-endpoint.md](specs/001-sql-analyst-api/contracts/service-b-llm-endpoint.md) |

Request flow — a LangGraph graph with four named nodes:

```
question -> generate_sql -> validate_sql -> execute_sql -> analyze_result -> response
                               |  (unsafe)      |  (error)      |  (error)
                               +----------------+---------------+--> error response
```

`execute_sql` has exactly one inbound edge, from `validate_sql`. There is no path
from model output to the database that skips validation, and
`assert_safety_invariant()` checks that at startup rather than trusting the diagram.

---

## Safety

The model is treated as untrusted input. Three independent layers, any one of which
would stop a destructive query on its own:

1. **A read-only database user.** `GRANT SELECT` only, no `FILE` privilege. This is
   the primary control — a prompt injection that defeats everything else still meets
   an account that cannot write.
2. **A validator on every generated statement.** Allowlist first (must begin
   `SELECT` or `WITH`), then a token-level denylist for `INSERT`, `UPDATE`,
   `DELETE`, `DROP`, `ALTER`, `TRUNCATE`, `GRANT`, plus `INTO OUTFILE`/`LOAD_FILE`.
   Multi-statement input is rejected structurally, via the parser, not by counting
   semicolons.
3. **Bounded execution.** A 10-second limit applied both server-side
   (`MAX_EXECUTION_TIME`) and client-side, and a hard 200-row cap.

Matching is done on parsed tokens, never substrings, so `SELECT updated_at FROM
products` and `WHERE status = 'DELETED'` work normally. A validator that blocks
those is as broken as one that blocks nothing.

These limits come from [the project constitution](.specify/memory/constitution.md).
Changing them is an amendment, not a config tweak.

> **Data leaves your machine.** Query *results* are sent to the Colab-hosted model
> for analysis, over a public, unauthenticated ngrok tunnel. Point this at
> non-sensitive or test data, and do not expose the service to the internet — it has
> no authentication.

---

## Setup

Requires Python 3.11 and MySQL 5.7.8+.

**1. Create the read-only user** (as a MySQL admin):

```sql
CREATE USER 'analyst_ro'@'%' IDENTIFIED BY 'CHANGE_ME';
GRANT SELECT ON your_database.* TO 'analyst_ro'@'%';
FLUSH PRIVILEGES;
```

Do not grant `FILE` — it permits `SELECT ... INTO OUTFILE`, a write dressed as a read.

**2. Install:**

```bash
python -m venv myenv
```

```bash
myenv\Scripts\activate
```

```bash
pip install -r requirements.txt
```

**3. Configure.** Copy `.env.example` to `.env` and fill it in. `.env` is
git-ignored and must never be committed; every key is documented in the example
file, and startup fails immediately if one is missing.

```bash
copy .env.example .env
```

**4. Start Service B** in Colab and copy the ngrok URL into `LLM_ENDPOINT_URL`
(base URL only, no `/v1`). It changes every session. The simplest conforming server:

```bash
python -m vllm.entrypoints.openai.api_server --model Qwen/Qwen2.5-7B-Instruct --port 8000
```

**5. Run:**

```bash
myenv\Scripts\python.exe -m uvicorn app.main:app --reload --reload-include .env --port 8000
```

`--reload-include .env` matters: settings are read once at startup, so without it a new
ngrok URL in `.env` is ignored until you restart by hand. The tunnel URL changes every
Colab session, so this comes up constantly.

Then open **http://127.0.0.1:8000/** — that is the chat UI. API docs are at `/docs`.

---

## The chat interface

A single self-contained page (`app/static/`) — no build step, no npm, no CDN. It is
served by the same FastAPI process, so there is no second server and no CORS setup.

- **Progress, not a spinner.** A question takes 20–50s (two LLM round trips on a
  quantized 7B). The UI streams the pipeline stages — generating SQL → checking
  safety → running query → analyzing results — with a live elapsed timer, so a long
  wait reads as work rather than a hang.
- **Chart, Table, SQL** tabs on every answer. The table is always present, so no
  value is ever reachable only through a chart, and the SQL is always inspectable.
- **Charts are hand-rolled SVG** on a colourblind-validated palette, with light and
  dark variants selected for their own surface rather than flipped. Bar, line, pie,
  scatter, and table forms follow `chart_spec`.
- **Errors explain themselves.** Each failure category carries a specific next step
  — a dead tunnel tells you to check Colab and `LLM_ENDPOINT_URL`; a safety
  rejection says plainly that nothing was changed.
- **Live health pill** in the header, polled every 30s. Useful given the tunnel
  expires on its own.

---

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /` | The chat UI. |
| `POST /ask` | Answer a question. Returns the five-field contract, or an `ErrorResponse` with a non-2xx status. |
| `POST /ask/stream` | Same pipeline as `/ask`, as server-sent events reporting each stage. Drives the UI. |
| `GET /health` | Reports MySQL and LLM reachability. **Always 200**, `degraded` when a dependency is down. |
| `GET /schema` | The introspected schema, for debugging wrong answers. |

Failures return `{"error": CATEGORY, "message": ..., "detail": ...}` with a status
matching the category: `UNSAFE_SQL` 400, `SQL_GENERATION_FAILED` 422,
`QUERY_TIMEOUT` 504, `LLM_UNAVAILABLE` 502, `DATABASE_UNAVAILABLE` 503. Success
responses are never widened with an error field — see
[spec.md](specs/001-sql-analyst-api/spec.md) FR-020a.

---

## Tests

```bash
pytest -m "not integration"
```

Runs everything including the full safety suite, with **no MySQL and no GPU
required**. The validator is a pure function and the graph is driven by a fake LLM
precisely so this gate is always runnable — a mandatory check that needs a live
ngrok tunnel is a check that gets skipped.

```bash
pytest
```

Adds tests requiring a live MySQL.

---

## Daily startup

The backend and the notebook are independent machines. Restarting one does not
affect the other.

```bash
myenv\Scripts\python.exe scripts/check_llm.py
```

| It says | Do this |
|---|---|
| `OK — Model is loaded and generating` | Nothing. Start uvicorn and use it. |
| `HTTP 500` — tunnel up, model not loaded | Run **CELL 2** in the notebook. |
| `ERR_NGROK_3200` — tunnel offline | Colab disconnected. Re-run **CELLS 1→4**, put the new URL in `.env`. |

Restarting uvicorn, MySQL, or your PC never requires touching the notebook. Only a
Colab disconnect does — and free-tier Colab disconnects after ~90 minutes idle and
caps sessions near 12 hours.

Two optional changes make the reconnect much cheaper, both in
[`colab/service_b_qwen_ngrok.py`](colab/service_b_qwen_ngrok.py):

- **CELL 1B** caches the model weights on Google Drive, so a fresh session stops
  re-downloading 15GB. Costs ~15GB of Drive quota.
- **`NGROK_DOMAIN`** uses ngrok's free static domain, so the URL stops changing and
  you stop editing `.env` after every reconnect.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| UI header says **"Model offline"**, `/health` shows `llm` unhealthy | Almost always a dead tunnel — see the next row. |
| Opening the tunnel URL shows **`ERR_NGROK_3200`** | *"The endpoint is offline."* The Colab runtime disconnected, so nothing is listening behind the URL. Free-tier sessions idle out after ~30–90 min. Re-run the notebook, copy the **new** URL into `.env`. |
| New URL in `.env`, still offline | Settings are read **once at startup**. Restart uvicorn, or run it with `--reload-include .env` so the change is picked up. |
| Startup exits complaining about config | A key is missing from `.env`; compare against `.env.example`. |
| Every `/ask` returns `UNSAFE_SQL` | The prompt is probably not getting the schema. Check `GET /schema` returns your tables. |
| `cryptography package is required` on connect | MySQL 8's default auth needs it: `pip install -r requirements.txt`. |
| Timeouts fire but MySQL stays busy | Server-side `MAX_EXECUTION_TIME` not applied — check MySQL version; MariaDB uses `max_statement_time` in seconds. |
| `Decimal is not JSON serializable` | The value-coercion pass was bypassed. |

| Tunnel URL returns **500** | The notebook's web server is up but the model is not loaded — CELL 2 did not run in this session. Run CELL 2; no restart needed. |

**Diagnosing the LLM endpoint in one command:**

```bash
myenv\Scripts\python.exe scripts/check_llm.py
```

It distinguishes the three states that look alike from the UI: tunnel dead
(`ERR_NGROK_3200`), tunnel alive but model not loaded (500), and healthy.

---

## Known limitations

- **Single-turn.** No conversation history; follow-ups like "now break that down by
  region" are not supported.
- **No retry on bad SQL.** A rejected or unusable query fails the request rather
  than being fed back to the model. Deliberate: retrying doubles worst-case latency
  against a single-GPU backend.
- **`Decimal` becomes `float`** in results, accepting precision loss. Fine for
  charting, wrong for a financial ledger.
- **Schema is read once at startup.** A schema change needs a restart.
- **MariaDB users**: `MAX_EXECUTION_TIME` is MySQL-specific. On MariaDB only the
  client-side timeout applies, and a timed-out query keeps running server-side. The
  app logs a warning at startup when it detects this.

---

## Project docs

| | |
|---|---|
| [constitution.md](.specify/memory/constitution.md) | Non-negotiable principles |
| [spec.md](specs/001-sql-analyst-api/spec.md) | What it does and why |
| [plan.md](specs/001-sql-analyst-api/plan.md) | Architecture and stack |
| [research.md](specs/001-sql-analyst-api/research.md) | Design decisions with rejected alternatives |
| [quickstart.md](specs/001-sql-analyst-api/quickstart.md) | 12 manual validation scenarios |
