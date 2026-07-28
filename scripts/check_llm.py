"""Diagnose the external LLM endpoint (Service B).

Three failure states look identical from the UI — it just says "Model offline".
This tells them apart and says what to do about each.

    myenv\\Scripts\\python.exe scripts/check_llm.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

ENV = Path(__file__).resolve().parents[1] / ".env"


def main() -> int:
    if not ENV.is_file():
        print("FAIL  No .env file. Copy .env.example to .env and fill it in.")
        return 2

    base = (dotenv_values(ENV).get("LLM_ENDPOINT_URL") or "").strip().rstrip("/")
    if not base:
        print("FAIL  LLM_ENDPOINT_URL is not set in .env.")
        return 2

    print(f"Endpoint: {base}")

    try:
        response = httpx.get(f"{base}/v1/models", timeout=15)
    except Exception as exc:
        print(f"FAIL  Cannot reach the endpoint at all ({type(exc).__name__}).")
        print("      The URL is wrong, or you have no internet connection.")
        return 1

    ngrok_codes = set(re.findall(r"ERR_NGROK_\d+", response.text))

    if "ERR_NGROK_3200" in ngrok_codes:
        print("FAIL  Tunnel is offline (ERR_NGROK_3200).")
        print("      The Colab runtime disconnected. Reconnect it, re-run the")
        print("      notebook cells, and put the NEW url in .env.")
        return 1

    if ngrok_codes:
        print(f"FAIL  ngrok error: {', '.join(sorted(ngrok_codes))}")
        return 1

    if response.status_code == 500:
        print("FAIL  Tunnel is up, but the model is not loaded (HTTP 500).")
        print("      CELL 2 has not run in this Colab session. Run it — the routes")
        print("      read the model at call time, so no restart is needed.")
        return 1

    if response.status_code >= 400:
        print(f"FAIL  Unexpected status {response.status_code} from /v1/models.")
        print(f"      {response.text[:200]}")
        return 1

    # Reachable and serving — confirm it can actually generate.
    try:
        chat = httpx.post(
            f"{base}/v1/chat/completions",
            timeout=90,
            json={
                "messages": [{"role": "user", "content": "Reply with the word OK."}],
                "max_tokens": 8,
                "temperature": 0.0,
            },
        )
    except Exception as exc:
        print(f"WARN  /v1/models is healthy but generation failed ({type(exc).__name__}).")
        return 1

    if chat.status_code != 200:
        print(f"FAIL  Generation returned {chat.status_code}: {chat.text[:200]}")
        return 1

    content = chat.json()["choices"][0]["message"]["content"]
    print(f"OK    Model is loaded and generating. Replied: {content.strip()[:60]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
