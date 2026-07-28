# Contract: Service B — External LLM Endpoint

**Feature**: `001-sql-analyst-api` | **Date**: 2026-07-27

Service B runs **outside this repository**, in a Google Colab notebook, and is **not built by
`/speckit-implement`**. This document is the contract Service A depends on. Anything satisfying it —
the Colab notebook, a local vLLM, Ollama, or a hosted provider — is a valid Service B.

---

## Required interface

**`POST {LLM_ENDPOINT_URL}/v1/chat/completions`** — OpenAI-compatible chat completions.

> **This differs from the `/generate` endpoint named in the plan input.** Constitution Principle III
> requires the endpoint be swappable for any OpenAI-compatible provider without code changes, which a
> bespoke `/generate` contract cannot satisfy. See [research.md](../research.md) R6 for the full
> reasoning and the rejected alternatives. Service B is not yet written, so conforming it now is free.

### Request (sent by Service A)

```json
{
  "model": "Qwen2.5-7B-Instruct",
  "messages": [
    { "role": "system", "content": "..." },
    { "role": "user", "content": "..." }
  ],
  "temperature": 0.0,
  "max_tokens": 512
}
```

`temperature: 0.0` for SQL generation — determinism matters more than variety when the output is
executed. The analysis call may use a higher temperature.

### Response (expected from Service B)

```json
{
  "id": "chatcmpl-...",
  "object": "chat.completion",
  "created": 1753600000,
  "model": "Qwen2.5-7B-Instruct",
  "choices": [
    {
      "index": 0,
      "message": { "role": "assistant", "content": "SELECT ..." },
      "finish_reason": "stop"
    }
  ]
}
```

Service A reads only `choices[0].message.content`. Every other field may be present and is ignored;
`usage` is not required.

### Authentication

None. Service A sends `Authorization: Bearer not-needed` because the OpenAI client requires a value.
Service B MUST NOT reject on it.

**The tunnel is unauthenticated and publicly reachable.** Anyone with the ngrok URL can send prompts
to it and consume the Colab GPU. Rotate the URL between sessions and do not post it anywhere.

---

## Behaviour Service A depends on

| Requirement | Detail |
|-------------|--------|
| Concurrency | One request at a time is sufficient. Service A serialises calls with a semaphore (R7). |
| Latency | Should return within 60s. Service A's per-call timeout is `LLM_TIMEOUT_SECONDS`, default 60. |
| Unreachability | Connection refused / DNS failure / timeout → Service A returns `LLM_UNAVAILABLE` (502). |
| Health probing | Service A probes `GET {LLM_ENDPOINT_URL}/v1/models` for `/health`. Service B SHOULD implement it; if absent, Service A falls back to a minimal completion call. |

---

## What Service A does *not* rely on

- **Streaming** — not used; responses are read whole.
- **Function/tool calling** — not used. SQL is extracted from free text (R5).
- **Constrained/JSON mode** — not required. The analysis call requests JSON in the prompt and parses
  leniently with a deterministic fallback (R8). If Service B later adds grammar-constrained decoding,
  Service A benefits without changes.
- **Any guarantee of output validity.** Service B is **untrusted**. Every statement it produces passes
  the safety validator before execution (Constitution Principle I). A compromised or prompt-injected
  Service B must not be able to modify data.

---

## Configuration in Service A

| Variable | Example | Notes |
|----------|---------|-------|
| `LLM_ENDPOINT_URL` | `https://a1b2-34-56-78-90.ngrok-free.app` | Base URL, **no** `/v1` suffix — Service A appends it. Changes every Colab session. |
| `LLM_MODEL_NAME` | `Qwen2.5-7B-Instruct` | Passed through as `model`. |
| `LLM_TIMEOUT_SECONDS` | `60` | Per-call HTTP timeout. |

---

## Minimal reference implementation (for the Colab notebook)

Not part of this repo's implementation. The lowest-effort conforming option is vLLM's built-in
OpenAI server, which needs no custom FastAPI app at all:

```bash
python -m vllm.entrypoints.openai.api_server --model Qwen/Qwen2.5-7B-Instruct --port 8000
```

then expose port 8000 via ngrok. If you prefer a hand-written FastAPI app around a `transformers`
pipeline, it needs one route — `POST /v1/chat/completions` — accepting and returning the shapes above.
