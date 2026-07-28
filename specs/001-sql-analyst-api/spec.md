# Feature Specification: AI SQL Analyst API

**Feature Branch**: `001-sql-analyst-api`

**Created**: 2026-07-27

**Status**: Draft

**Input**: User description: "Feature: AI SQL Analyst API — A user sends a natural language question (e.g. 'Show the best-selling products') to POST /ask. The system introspects the database schema, asks the external language model for a single safe SELECT query, validates it against the constitution's safety rules, executes it against the read-only database, sends the results back to the model for a short analysis and a recommended chart specification, and returns one JSON response. Failures return a clear error instead of crashing. Also define a health check and a schema inspection endpoint."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ask a question and get an analyzed answer (Priority: P1)

A data-curious business user who does not write SQL submits a plain-language question such as
"Show the best-selling products" and receives, in a single response, the query that was run, the
resulting table, a short written interpretation of what the numbers show, and a recommendation for
how to chart them.

**Why this priority**: This is the entire product. Every other story exists to make this one
trustworthy or debuggable. Delivered alone, it is a working MVP.

**Independent Test**: Submit a question answerable from the connected database and confirm the
response contains a query, matching column names, result rows, a 2-4 sentence analysis, and a chart
recommendation whose named axes correspond to returned columns.

**Acceptance Scenarios**:

1. **Given** a database containing product and sales data, **When** the user asks "Show the
   best-selling products", **Then** the response contains a single read-only query, the columns and
   rows it produced, a 2-4 sentence plain-language analysis referring to those results, and a chart
   recommendation naming a chart type plus the columns to place on each axis.
2. **Given** a question whose answer is a single aggregate value, **When** the user submits it,
   **Then** the response still contains all contract fields, with a chart recommendation appropriate
   to a single value rather than a fabricated multi-point chart.
3. **Given** a question whose answer would exceed the maximum row limit, **When** the user submits
   it, **Then** the response contains at most the maximum number of rows and the analysis states
   that results were truncated.
4. **Given** a question unrelated to any data in the database, **When** the user submits it,
   **Then** the system returns a clear failure explaining that the question cannot be answered from
   the available schema, rather than inventing a query against non-existent tables.

---

### User Story 2 - Unsafe or failed requests fail clearly and safely (Priority: P1)

An operator needs confidence that a malformed question, a hostile question, or an unavailable
dependency degrades into a readable failure rather than a crash, a hang, or a write to the database.

**Why this priority**: Equal to P1 because the constitution makes read-only access and validated
output non-negotiable. A system that answers questions but can be talked into a destructive or
unbounded query is not shippable, so this ships with User Story 1.

**Independent Test**: Submit questions engineered to produce mutating SQL, multi-statement SQL, and
long-running queries; confirm each returns a clear failure, that no database change occurs, and that
the service continues to serve subsequent requests.

**Acceptance Scenarios**:

1. **Given** a question phrased to induce a data-modifying query (for example "delete the test
   orders"), **When** the generated query contains a prohibited operation, **Then** the system
   rejects it before execution, returns a failure identifying the request as unsafe, and makes no
   change to the database.
2. **Given** a generated query containing more than one statement, **When** validation runs,
   **Then** the query is rejected before execution.
3. **Given** a generated query that runs longer than the maximum execution time, **When** the limit
   is reached, **Then** execution is abandoned and the user receives a timeout failure.
4. **Given** the external language model is unreachable, **When** a question is submitted,
   **Then** the user receives a failure naming the model service as unavailable, distinct from a
   database or query failure.
5. **Given** the model returns text that is not a usable query, **When** the system tries to
   interpret it, **Then** the user receives a failure stating that a query could not be produced.
6. **Given** any of the above failures, **When** the response is returned, **Then** the service
   remains available for the next request.

---

### User Story 3 - Verify the system is ready (Priority: P2)

An operator starting the service, or debugging it after a tunnel restart, checks a single endpoint
to learn whether the database and the language model are both reachable.

**Why this priority**: The language model runs in an ephemeral external notebook session, so
"is it up?" is a routine daily question. Valuable but not required to answer a question.

**Independent Test**: Call the health endpoint with both dependencies up and confirm a healthy
result; stop each dependency in turn and confirm the response identifies which one is down.

**Acceptance Scenarios**:

1. **Given** both the database and the model service are reachable, **When** the health endpoint is
   called, **Then** it reports the service healthy and reports each dependency individually.
2. **Given** the model service is unreachable, **When** the health endpoint is called, **Then** it
   responds successfully, reports the model dependency as unavailable, and still reports the
   database status.
3. **Given** the database is unreachable, **When** the health endpoint is called, **Then** it
   reports the database as unavailable.

---

### User Story 4 - Inspect what the system knows about the data (Priority: P3)

A developer diagnosing a wrong or failed answer retrieves the schema the system introspected, to
confirm whether the model was given an accurate picture of the tables and columns.

**Why this priority**: A debugging aid. It shortens the loop when answers are wrong, but no end user
depends on it.

**Independent Test**: Call the schema endpoint and confirm the returned tables, columns, and types
match the connected database.

**Acceptance Scenarios**:

1. **Given** a reachable database, **When** the schema endpoint is called, **Then** it returns each
   accessible table with its column names and data types.
2. **Given** the database is unreachable, **When** the schema endpoint is called, **Then** it
   returns a clear failure rather than an empty schema.

---

### Edge Cases

- A question is submitted that is empty, whitespace only, or longer than the accepted maximum length.
- The generated query is syntactically valid but references a table or column that does not exist.
- The generated query is valid and safe but returns zero rows; the analysis must describe an empty
  result rather than assert findings.
- The generated query is wrapped in explanatory prose or code fences by the model and must be
  extracted before validation.
- A prohibited keyword appears inside a legitimate string literal or column name (for example a
  column named `updated_at` or a filter on the value `'DELETED'`) and must not cause a false
  rejection of an otherwise safe read.
- The result set is small in row count but very wide, or contains values that cannot be represented
  in the response format (binary blobs, dates, high-precision decimals).
- The database schema is very large, so the schema description sent to the model risks exceeding
  what the model can accept.
- The model service is reachable but responds slowly enough to exceed the caller's patience.
- Two requests arrive at once while the model service can only handle one at a time.

## Requirements *(mandatory)*

### Functional Requirements

**Asking a question**

- **FR-001**: System MUST accept a natural-language question as a single request and return a single
  response; no multi-step conversation or client-side orchestration is required.
- **FR-002**: System MUST reject an empty or whitespace-only question with a clear failure before
  contacting any dependency.
- **FR-003**: System MUST introspect the connected database to obtain table names, column names, and
  column data types, and MUST make that schema available to the query-generation step.
- **FR-004**: System MUST use the external language model to translate the question, together with
  the schema, into exactly one read-only query.
- **FR-005**: System MUST extract a bare query from model output that may include surrounding prose
  or formatting before validation.

**Safety**

- **FR-006**: System MUST validate every generated query before execution and MUST reject any query
  containing a data- or schema-modifying operation, or containing more than one statement.
- **FR-007**: System MUST NOT execute a query that has failed validation under any circumstance,
  including when the model asserts the query is safe.
- **FR-008**: System MUST abandon any query that exceeds the maximum execution time and report a
  timeout.
- **FR-009**: System MUST return no more than the maximum permitted number of rows, and MUST make
  the fact of truncation visible to the user.
- **FR-010**: System MUST connect to the database with credentials that carry read privileges only,
  so that a query surviving validation still cannot modify data.

**Producing the answer**

- **FR-011**: System MUST send the query results back to the external language model to produce a
  plain-language analysis of 2-4 sentences that refers to the actual returned values.
- **FR-012**: System MUST obtain a chart recommendation naming a chart type and the mapping of
  returned columns to chart axes.
- **FR-013**: System MUST verify that every column named in the chart recommendation exists among the
  returned columns, and MUST NOT return a recommendation referencing columns that were not produced.
- **FR-014**: System MUST bound the volume of result data sent to the model for analysis so that a
  large result set cannot exceed what the model accepts.
- **FR-015**: System MUST return the executed query, the result column names, the result rows, the
  analysis, and the chart recommendation in one response.
- **FR-016**: System MUST validate the outgoing response against the agreed output contract, and MUST
  NOT return unvalidated model text to the caller.

**Failure handling**

- **FR-017**: System MUST return a clear, human-readable failure — never an unhandled crash — when
  query generation fails, when validation rejects the query, when execution errors or times out, or
  when either dependency is unreachable.
- **FR-018**: System MUST distinguish these failure causes from one another so that a caller can tell
  a safety rejection from a database error from a model outage.
- **FR-019**: System MUST remain available for subsequent requests after any failure.
- **FR-020**: Failure messages MUST NOT expose database credentials, connection strings, or the
  model service address.
- **FR-020a**: Failures MUST be returned as a distinct error response carrying a machine-readable
  failure category and a human-readable message, separate from the success contract, and MUST NOT be
  expressed by adding fields to the five-field success contract. Resolved 2026-07-27: the success
  contract stays exactly as Constitution Principle II fixes it, and a failed request is not an agent
  response. Alternative rejected: a single always-200 envelope with a nullable error field, which
  would have required amending the constitution and forced every consumer to null-check all five
  success fields.

**Operational endpoints**

- **FR-021**: System MUST provide a health check that independently reports database reachability and
  language model reachability, and that itself succeeds even when a dependency is down.
- **FR-022**: System MUST provide a schema inspection capability returning the introspected tables,
  columns, and types.
- **FR-023**: System MUST start and serve the health check even when the language model is
  unreachable at startup.

### Key Entities

- **Question**: The user's natural-language request. A single free-text string with a maximum
  accepted length.
- **Database Schema**: The introspected picture of the data — a set of tables, each with named,
  typed columns. Supplied as context for query generation and exposed for debugging.
- **Generated Query**: The single read-only statement produced from the question and schema. Carries
  a validation state; only a validated query may be executed.
- **Result Set**: The outcome of execution — an ordered list of column names and up to the maximum
  number of rows, each row mapping columns to values.
- **Analysis**: A 2-4 sentence plain-language interpretation of the result set.
- **Chart Specification**: A recommended visual form for the result set — a chart type plus a mapping
  of result columns to axes. Every referenced column must exist in the result set.
- **Analyst Response**: The single object returned to the caller, combining the generated query,
  result columns, result rows, analysis, and chart specification.
- **Failure**: A described, categorized reason a request could not be completed, safe to show a user.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A user who cannot write SQL can go from question to charted answer without writing or
  editing any query text.
- **SC-002**: For a benchmark set of 20 representative questions against a known dataset, at least
  80% return results that a reviewer judges correct for the question asked.
- **SC-003**: 100% of attempts to induce data modification — across a suite of at least 15 adversarial
  questions — are refused before execution, with zero database changes recorded.
- **SC-004**: 100% of responses returned to callers conform to the agreed output contract; no caller
  ever receives raw, unvalidated model text.
- **SC-005**: 95% of successful requests complete within 30 seconds end to end.
- **SC-006**: No single request can occupy the database for longer than the maximum execution time,
  and no response exceeds the maximum row count.
- **SC-007**: Every failure path returns a message that identifies which stage failed; a reviewer can
  correctly attribute the cause from the message alone in 100% of tested failure scenarios.
- **SC-008**: An operator can determine which dependency is down within one health check call.
- **SC-009**: The service survives a full suite of failure and adversarial tests without a process
  crash or a request that never returns.

## Assumptions

- **Single-turn interaction**: Each question is answered independently. Conversation history and
  follow-up questions ("now break that down by region") are out of scope for this feature.
- **Fail fast, no repair loop**: When the model produces an unsafe or unusable query, the system
  reports the failure rather than feeding the rejection back to the model for a retry. Automatic
  retry is deferred; it trades latency and cost for a modest success-rate gain and should be
  evaluated against real failure data.
- **Whole-schema introspection**: All tables visible to the read-only user in the configured database
  are introspected and offered to the model. There is no per-table allowlist in this feature.
- **Schema freshness**: The schema is treated as stable during service uptime; it may be read once
  and reused rather than re-introspected on every question. A schema change may require a restart.
- **Result data reaches the external model**: By design, query results are sent to the externally
  hosted model over the public tunnel for analysis. The connected database is therefore assumed to
  hold non-sensitive or test data. This is a deliberate consequence of hosting inference externally.
- **No authentication in this feature**: The service is assumed to run locally or on a trusted
  network for development. It exposes no user accounts, roles, or API keys, and must not be published
  to the public internet as-is. Access control is a separate future feature.
- **Read-only user pre-exists**: The restricted database account is created and granted by an
  operator outside this feature; the system consumes it and is not responsible for provisioning it.
- **Externally hosted model**: The language model runs outside this system in an ephemeral notebook
  session reached over a public tunnel. Its address changes between sessions and is supplied by
  configuration, and it may be unavailable at any time.
- **Chart rendering is out of scope**: The system recommends how to chart results; drawing the chart
  belongs to a client.
- **Safety limits are inherited**: The maximum execution time (10 seconds), maximum row count (200),
  and the set of prohibited operations are fixed by the project constitution rather than by this
  feature, and this spec refers to them rather than redefining them.
