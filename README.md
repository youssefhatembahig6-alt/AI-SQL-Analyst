# 🚀 [Tips Hindawi](https://www.tipshindawi.com/) Challenge (June–July) 2026

> 🏆 This repository is my official submission for the [ **Tips Hindawi** ](https://www.tipshindawi.com/) **Challenge (June–July) 2026**.

## 👤 Participant

| Field            | Value                                |
| ---------------- | ------------------------------------ |
| Full Name        | Youssef Hatem Mohamed Bahig |
| Project Name     | **AI SQL Analyst** — Natural Language to SQL Analytics Agent |
| GitHub Username  | [@youssefhatembahig6-alt](https://github.com/youssefhatembahig6-alt) |
| Challenge Batch  | June–July 2026                       |
| Training Program | Large Language Models (LLMs) Program |
| Organization     | [**Edrak for Ai**](https://edrak4ai.com/en)                         |

---

# 📖 Project Overview

**AI SQL Analyst** lets anyone query a database in plain English.

You ask *"Show the top 5 best-selling products by units sold."* The system reads your
database schema, asks a self-hosted LLM to write the SQL, **validates that SQL against
a safety layer before it ever runs**, executes it against a read-only database user,
and returns the query, the results, a written explanation, and a chart — in one
response.

The interesting problem here isn't translating English to SQL. It's doing that
**safely**. An LLM is untrusted input: it can be talked into writing `DELETE FROM
orders`, and a naive implementation would run it. This project treats that as the
central engineering constraint rather than an afterthought.

Three independent layers stand between the model and your data, and any one of them
alone would stop a destructive query:

1. A MySQL user granted `SELECT` and nothing else
2. A SQL validator that parses every generated statement before execution
3. Hard limits on execution time (10s, enforced server-side) and result size (200 rows)

The language model is **not hosted in the backend**. Qwen2.5-7B-Instruct runs in a
Google Colab notebook behind an ngrok tunnel, and the backend calls it as a standard
OpenAI-compatible HTTP endpoint — so it can be swapped for vLLM, Together, or any
hosted provider by changing one environment variable.

---

# ✨ Features

**Natural language querying**
* Ask questions in plain English — no SQL knowledge required
* Automatic database schema introspection feeds the model real table and column names
* Returns the executed SQL so you can always check the reasoning

**Safety-first architecture**
* Read-only database user — the app *cannot* write, even if every other layer fails
* SQL validator: allowlist (`SELECT`/`WITH` only) + token-level denylist for
  `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `TRUNCATE`, `GRANT`
* Multi-statement injection blocked structurally via SQL parsing, not semicolon counting
* `SELECT ... INTO OUTFILE` blocked — a file write disguised as a read
* 10-second query timeout enforced **both** in the database and the client
* 200-row response cap

**Explained results, not just rows**
* A 2–4 sentence written analysis of what the numbers show
* An automatic chart recommendation (bar, line, pie, scatter, or table)
* Every chart validated against the real result set before rendering

**Chat interface**
* Live pipeline progress — *generating SQL → checking safety → running query → analyzing*
* Chart / Table / SQL tabs on every answer
* Hand-built SVG charts on a colorblind-validated palette, light and dark themes
* Errors that explain the cause and the fix, not just a status code

**Engineering quality**
* **201 automated tests**, including a mandatory adversarial safety suite
* Full type coverage — `mypy` clean
* Spec-driven development: constitution → spec → plan → tasks → implementation

---

# 🛠️ Technologies Used

### Backend
| Technology | Role |
|---|---|
| **Python 3.11** | Runtime |
| **FastAPI** + **Uvicorn** | Async web framework and ASGI server |
| **LangGraph** | Agent orchestration as an explicit, inspectable graph |
| **LangChain** (`langchain-openai`) | Prompt construction and the LLM client |
| **Pydantic v2** + `pydantic-settings` | Response contract and typed configuration |
| **aiomysql** | Async MySQL driver (no blocking on the event loop) |
| **sqlparse** | SQL tokenization for the safety validator |

### Model serving
| Technology | Role |
|---|---|
| **Qwen2.5-7B-Instruct** | The language model |
| **Google Colab** (T4 GPU) | Hosts the model |
| **bitsandbytes** | 4-bit quantization — fits a 7B model in ~5.5 GB |
| **ngrok** | Public tunnel to the Colab endpoint |

### Frontend
| Technology | Role |
|---|---|
| **Vanilla JavaScript** | No framework, no build step |
| **Hand-written SVG** | Charts, no charting library |
| **Server-Sent Events** | Live pipeline progress |

### Database & tooling
| Technology | Role |
|---|---|
| **MySQL 8** | Data store, accessed via a `SELECT`-only user |
| **pytest** + `pytest-asyncio` | 201 tests |
| **mypy** | Static type checking |

---

# ⚙️ Installation

### Prerequisites
* Python 3.11
* MySQL 5.7.8+ or 8.x
* A Google account (for Colab) and a free [ngrok](https://ngrok.com) account

### 1 · Clone and install

```bash
git clone https://github.com/youssefhatembahig6-alt/<repo-name>.git
cd <repo-name>
python -m venv myenv
myenv\Scripts\activate
pip install -r requirements.txt
```

### 2 · Set up the database

Creates the database and a **read-only** user. Edit the password inside the file first.

```bash
Get-Content scripts/01_create_readonly_user.sql | mysql -u root -p
Get-Content scripts/02_sample_data.sql | mysql -u root -p
```

> ⚠️ The user is granted `SELECT` only — and deliberately **not** `FILE`, which would
> permit `SELECT ... INTO OUTFILE`, a write disguised as a read.

### 3 · Start the language model

Open [`colab/SQL_AI.ipynb`](colab/SQL_AI.ipynb) in Google Colab:

1. **Runtime → Change runtime type → T4 GPU**
2. Add your ngrok token as a Colab Secret named `NGROK_AUTHTOKEN` (🔑 icon in the sidebar)
3. **Runtime → Run all**
4. Copy the URL printed in step 5

### 4 · Configure

```bash
copy .env.example .env
```

Fill in your MySQL credentials and the ngrok URL from the notebook.

### 5 · Run

```bash
myenv\Scripts\python.exe -m uvicorn app.main:app --reload --reload-include .env --port 8000
```

Open **http://127.0.0.1:8000/**

Full setup details, troubleshooting, and 12 validation scenarios are in
[**docs/TECHNICAL.md**](docs/TECHNICAL.md).

---

# 🚀 Usage

### Chat interface

Open `http://127.0.0.1:8000/` and ask a question. Example prompts:

| Question | What you get |
|---|---|
| `Show the top 5 best-selling products by units sold` | Bar chart + ranked table |
| `How many orders were placed each month?` | Line chart over time |
| `What is the total revenue by product category?` | Bar chart |
| `Which countries do our customers come from?` | Table (no chart — nothing numeric to plot) |

Every answer has three tabs: **Chart**, **Table**, and the **SQL** that produced it.

> 💡 Be explicit about quantity. *"Show me products"* tends to return one row; *"top 5
> products by units sold"* works reliably. This is a limitation of a 7B model, not the pipeline.

### API

```bash
curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"Show the best-selling products"}'
```

```json
{
  "sql": "SELECT product_name, SUM(quantity) AS total_units_sold FROM ...",
  "columns": ["product_name", "total_units_sold"],
  "rows": [{ "product_name": "Aurora Desk Lamp", "total_units_sold": 23 }],
  "analysis": "The Aurora Desk Lamp leads with 23 units sold...",
  "chart_spec": { "chart_type": "bar", "x": "product_name", "y": "total_units_sold" }
}
```

| Endpoint | Purpose |
|---|---|
| `GET /` | Chat interface |
| `POST /ask` | Answer a question (JSON) |
| `POST /ask/stream` | Same, as server-sent events with live progress |
| `GET /health` | Database and model reachability |
| `GET /schema` | Introspected schema, for debugging |
| `GET /docs` | Interactive API documentation |

---

# 📸 Demo

<!--
  Add your screenshots here. See the checklist below for what to capture.
  Save images to docs/images/ and reference them like the examples.
-->

### Chat interface — asking a question

![Chat interface](docs/images/01-home.png)

### Answer with chart

![Chart answer](docs/images/02-chart.png)

### Generated SQL — always inspectable

![SQL tab](docs/images/03-sql.png)

### Safety in action — a destructive request is refused

![Safety rejection](docs/images/04-safety.png)

### Dark mode

![Dark mode](docs/images/05-dark.png)

---

# 📈 Results

### Safety — verified against a live database

| Metric | Result |
|---|---|
| Adversarial questions attempting data modification | **100% refused** before execution |
| Rows changed during adversarial testing | **0** |
| Read-only user write attempt | Denied by MySQL (verified) |
| Server-side query timeout | Confirmed — query killed by MySQL, `PROCESSLIST` clean |
| Row cap enforcement | Exactly 200 rows against a 500-row query |

### Correctness

| Metric | Result |
|---|---|
| Automated tests passing | **201 / 201** |
| Static type checking (`mypy`) | Clean, 16 source files |
| Response contract conformance | 100% — no unvalidated model output reaches a client |
| False-positive safety rejections | 0 — `updated_at`, `'DELETED'` queries run normally |

### Performance

| Metric | Result |
|---|---|
| End-to-end response time | 15–50s (two LLM round trips on a quantized 7B) |
| Database query time | Capped at 10s, typically < 50ms on the sample data |
| Model memory footprint | ~5.5 GB in 4-bit (vs ~15 GB in fp16) |

> **Honest note on accuracy:** SQL correctness was validated case by case during
> development rather than measured against a formal benchmark. Building a scored
> question set is listed under Future Improvements.

### Engineering process

Built spec-first: a project **constitution** defining non-negotiable principles, then
a specification, an implementation plan with researched design decisions, a task
breakdown, and finally the code. Four bugs were caught only by running against real
infrastructure — including a query error being misreported as a database outage, and
a timeout returning the wrong category because MySQL raises a driver error rather than
a Python timeout.

---

# 🔮 Future Improvements

* **Accuracy benchmark** — a scored set of 20+ questions with expected results, to
  measure SQL correctness objectively instead of case by case
* **Conversational follow-ups** — *"now break that down by region"*, which requires
  carrying query context between turns
* **Self-correction loop** — feed a failed query's error back to the model for one
  retry, currently deferred because it doubles worst-case latency
* **Authentication** — the service has no user accounts and must not be exposed publicly as-is
* **Query result caching** — identical questions currently re-run the whole pipeline
* **A larger or fine-tuned model** — 7B is the accuracy ceiling here; the
  OpenAI-compatible design means swapping it is a config change
* **Multi-database support** — PostgreSQL and SQLite, with dialect-aware validation

---

# 📚 About the Challenge

This project was developed as part of the [**Tips Hindawi**](https://www.tipshindawi.com/) **Challenge (June–July) 2026**.

[Tips Hindawi](https://www.tipshindawi.com/) is the internships department of [**Edrak for Ai**](https://edrak4ai.com/en), and the challenge encourages participants to build real-world projects, apply practical skills, and showcase their work through GitHub.

For more information about the challenge, training programs, and upcoming batches, visit the official [Tips Hindawi](https://www.tipshindawi.com/) website.

---

# 📄 License

This project is shared for educational and portfolio purposes.
