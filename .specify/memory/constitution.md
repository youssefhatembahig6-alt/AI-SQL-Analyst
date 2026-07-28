<!--
SYNC IMPACT REPORT
==================
Version change: (template, unversioned) → 1.0.0
Bump rationale: Initial ratification. The file was an unfilled template; all
placeholders are now replaced with concrete, project-specific governance.

Principles defined (all new):
  - I. Read-Only Data Access (NON-NEGOTIABLE)
  - II. Validated Structured Output (NON-NEGOTIABLE)
  - III. Externalized LLM Inference
  - IV. Explicit Graph Orchestration
  - V. Typed Async Python

Sections added:
  - Technology Stack & Configuration Constraints (was [SECTION_2_NAME])
  - Development Workflow & Quality Gates (was [SECTION_3_NAME])
  - Governance (filled)

Sections removed: none

Templates requiring updates:
  ✅ .specify/templates/plan-template.md — Constitution Check gates replaced
     with the five concrete principle gates
  ✅ .specify/templates/spec-template.md — reviewed; no constitution-driven
     mandatory sections added or removed, no change required
  ✅ .specify/templates/tasks-template.md — reviewed; sample task categories
     already cover config, safety, and contract work, no change required
  ✅ .claude/skills/speckit-*/SKILL.md — reviewed; no outdated agent-specific
     references found
  ⚠ README.md / docs/quickstart.md — do not exist yet; when created they MUST
     document the .env contract and the read-only DB user setup

Deferred TODOs: none
-->

# AI SQL Analyst Constitution

## Core Principles

### I. Read-Only Data Access (NON-NEGOTIABLE)

The system MUST NOT be capable of mutating the target database, at every layer
independently:

- The MySQL connection MUST authenticate as a user granted `SELECT` only. No
  code path may use a privileged connection, and lack of write privilege at the
  database level is the primary control, not a fallback.
- Every generated SQL string MUST pass a guard before execution. The guard MUST
  reject statements containing `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`,
  `TRUNCATE`, or `GRANT`, and MUST reject multiple statements separated by
  semicolons. Rejection returns a structured error; it never falls through to
  execution.
- Every query MUST execute under a 10-second timeout and MUST return at most
  200 rows. Both limits are enforced in code, not by convention or by prompt.

Rationale: the LLM is untrusted input. Defense in depth means a prompt-injection
that defeats the guard still meets a database user that cannot write, and a
runaway query still meets a timeout.

### II. Validated Structured Output (NON-NEGOTIABLE)

Every agent response returned to a caller MUST be an instance of the Pydantic v2
response model with exactly these fields: `sql: str`, `columns: list[str]`,
`rows: list[dict]`, `analysis: str`, and `chart_spec: dict` carrying a chart type
and an axis mapping. Raw LLM text MUST NOT be forwarded to a client. If model
output fails validation, the request MUST fail with a structured error rather
than degrade to an unvalidated shape.

Rationale: a stable contract is what makes a non-deterministic component safe to
build a UI on top of.

### III. Externalized LLM Inference

Model weights MUST NOT be loaded, hosted, or served by this backend. Inference is
provided by Qwen2.5-7B-Instruct running in an external Google Colab notebook and
exposed through an ngrok tunnel. The backend MUST treat it strictly as a remote
OpenAI-compatible HTTP endpoint reached via a configured base URL, so that the
endpoint can be swapped for any other OpenAI-compatible provider without code
changes. All calls to it MUST have an explicit timeout and MUST surface tunnel
unavailability as a distinct, actionable error.

Rationale: the tunnel is ephemeral and the notebook may be restarted; treating
inference as a replaceable remote dependency keeps the backend deployable and
testable without a GPU.

### IV. Explicit Graph Orchestration

Agent control flow MUST be expressed as a LangGraph graph with named nodes and
explicit edges — at minimum schema retrieval, SQL generation, safety validation,
execution, and analysis/chart synthesis. LangChain is used only to wrap prompt
construction and the LLM call. Control flow MUST NOT be delegated to free-form
model reasoning or hidden inside a generic agent executor, and the safety
validation node MUST sit between generation and execution on every path.

Rationale: an inspectable graph is what makes failures attributable to a step and
makes the safety gate impossible to route around.

### V. Typed Async Python

All code MUST carry type hints on function signatures and attributes. Data models
MUST be Pydantic v2. All FastAPI endpoints MUST be `async def`, and blocking work
inside them MUST be offloaded rather than run on the event loop. The project runs
on Python 3.11 inside a local virtual environment.

Rationale: types and Pydantic v2 are the same mechanism that enforces Principle
II; applying them everywhere keeps the contract honest at every boundary.

## Technology Stack & Configuration Constraints

The following stack is fixed and MUST NOT be substituted without a constitutional
amendment:

- **Runtime**: Python 3.11, executed inside a project-local virtual environment
  (`myenv` convention). Dependencies MUST be pinned in a requirements file.
- **Web layer**: FastAPI served by Uvicorn.
- **Orchestration**: LangGraph for the agent graph, LangChain for prompt wrapping
  and the LLM client only.
- **Database**: MySQL, reached through a read-only user per Principle I.
- **Inference**: external OpenAI-compatible endpoint per Principle III.

Configuration rules:

- Database credentials and the LLM base URL MUST be read from a `.env` file via a
  typed settings object. Hardcoded hosts, ports, usernames, passwords, or tunnel
  URLs are a blocking defect anywhere in the repository, including tests,
  notebooks, and documentation examples.
- `.env` MUST be git-ignored. A `.env.example` listing every required key with
  placeholder values MUST be committed and MUST stay in sync with the settings
  object.
- Missing or malformed configuration MUST fail loudly at application startup, not
  on first request.

## Development Workflow & Quality Gates

- **Plan gate**: `/speckit-plan` output MUST include a Constitution Check that
  evaluates all five principles. Any violation MUST be recorded in Complexity
  Tracking with a justification and the rejected simpler alternative, or the plan
  MUST be revised.
- **Safety gate**: changes touching SQL generation, the SQL guard, execution, or
  the database connection MUST be accompanied by tests covering the denied
  keywords, the multi-statement case, the row cap, and the timeout. This is the
  one area where tests are mandatory rather than optional.
- **Contract gate**: changes to the response model MUST be treated as a breaking
  API change and MUST be reflected in the plan and spec for the affected feature.
- **Resilience expectation**: the backend MUST start and serve health checks with
  the LLM endpoint unreachable; only the analysis path degrades.
- **Review expectation**: every review MUST confirm no hardcoded secrets, no
  synchronous DB or HTTP calls on the event loop, and no untyped public function.

## Governance

This constitution supersedes conflicting practices, conventions, and prior
decisions in this repository. Where a plan, spec, or task list disagrees with it,
this document wins and the other artifact MUST be corrected.

Amendment procedure: a proposed amendment MUST state the principle or section
changed, the rationale, and the migration impact on existing code and artifacts.
On acceptance, the amendment MUST be applied to
`.specify/memory/constitution.md`, the version incremented, the Sync Impact
Report at the top of this file updated, and dependent templates in
`.specify/templates/` reconciled in the same change.

Versioning policy follows semantic versioning:

- **MAJOR**: a principle is removed or redefined in a backward-incompatible way,
  or a fixed stack element is replaced.
- **MINOR**: a principle or section is added, or existing guidance is materially
  expanded.
- **PATCH**: clarifications, wording, and non-semantic refinements.

Compliance review: principles marked NON-NEGOTIABLE are not waivable by
justification — a violation blocks the change outright. All other violations
require an entry in the plan's Complexity Tracking table before implementation
proceeds. Runtime development guidance lives in `README.md` and the per-feature
`quickstart.md`; both MUST be updated when an amendment changes setup or safety
behavior.

**Version**: 1.0.0 | **Ratified**: 2026-07-27 | **Last Amended**: 2026-07-27
