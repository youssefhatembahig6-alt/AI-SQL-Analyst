"""Client for the external LLM (Service B).

No model weights live in this process (Constitution Principle III). Service B is
reached as an OpenAI-compatible endpoint, so it can be swapped for vLLM, Ollama, or
a hosted provider by changing `LLM_ENDPOINT_URL` alone — see
`specs/001-sql-analyst-api/contracts/service-b-llm-endpoint.md`.

Service B is **untrusted**. Everything it returns passes the safety validator before
it can reach the database.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol, runtime_checkable

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from app.config import get_settings
from app.models.schemas import DependencyStatus

logger = logging.getLogger(__name__)

#: A single Colab GPU serves one generation at a time. Concurrent requests queue in
#: the notebook and blow past client timeouts, producing confusing partial
#: failures; serialising here makes the queue explicit and bounded (research R7).
_llm_semaphore = asyncio.Semaphore(1)


class LLMUnavailableError(Exception):
    """Service B could not be reached, or did not answer in time."""


@runtime_checkable
class LLMClient(Protocol):
    """The interface the graph depends on.

    Graph nodes depend on this rather than on LangChain types, so tests can inject
    a fake without HTTP and without a GPU.
    """

    async def complete(self, system: str, user: str, *, temperature: float = 0.0) -> str:
        """Return the assistant's reply text."""
        ...


class OpenAICompatibleClient:
    """Calls Service B's `/v1/chat/completions` via LangChain's `ChatOpenAI`."""

    def __init__(self) -> None:
        settings = get_settings()
        self._settings = settings
        self._base_url = settings.llm_base_url
        self._model = ChatOpenAI(
            base_url=settings.llm_base_url,
            # The Colab notebook ignores this; a hosted provider requires it.
            api_key=SecretStr(settings.llm_api_key),
            model=settings.llm_model_name,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,  # "fail fast, no repair loop" — spec Assumptions
        )

    async def complete(self, system: str, user: str, *, temperature: float = 0.0) -> str:
        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        async with _llm_semaphore:
            try:
                response = await asyncio.wait_for(
                    self._model.ainvoke(messages, temperature=temperature),
                    timeout=self._settings.llm_timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                raise LLMUnavailableError(
                    "The language model did not respond in time."
                ) from exc
            except Exception as exc:  # noqa: BLE001 — normalised to one typed error
                # The endpoint URL appears in most transport exception messages, so
                # the original text must not propagate to the caller (FR-020).
                logger.error("LLM call failed: %s", type(exc).__name__)
                raise LLMUnavailableError(
                    "The language model service is unreachable."
                ) from exc

        content = response.content
        if isinstance(content, list):  # some providers return content parts
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        return str(content)

    async def check_health(self) -> DependencyStatus:
        """Probe Service B for `/health`. Never raises."""
        url = f"{self._base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(url)
            if response.status_code < 400:
                return DependencyStatus(name="llm", healthy=True, detail=None)
            # /v1/models is optional in the contract; fall back to a real call.
            await self.complete("You are a health probe.", "Reply with OK.")
            return DependencyStatus(name="llm", healthy=True, detail=None)
        except LLMUnavailableError:
            return DependencyStatus(
                name="llm", healthy=False, detail="Endpoint unreachable."
            )
        except Exception as exc:  # noqa: BLE001 — health must never raise
            # Deliberately reports only the exception type: httpx messages embed the
            # ngrok URL (FR-020).
            return DependencyStatus(
                name="llm", healthy=False, detail=f"{type(exc).__name__}"
            )


_client: OpenAICompatibleClient | None = None


def get_llm_client() -> OpenAICompatibleClient:
    """Return the process-wide client, constructing it on first use.

    Constructed lazily so that an unreachable Service B cannot prevent startup
    (FR-023).
    """
    global _client
    if _client is None:
        _client = OpenAICompatibleClient()
    return _client


def set_llm_client(client: OpenAICompatibleClient | None) -> None:
    """Replace the process-wide client. Used by tests to inject a fake."""
    global _client
    _client = client
