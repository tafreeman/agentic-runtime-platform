"""LLMClientWrapper.complete_chat caches responses on a best-effort basis.

A backend may attach a provider object that JSON cannot encode (the Claude
subscription backend returns the SDK's ``ResultMessage`` dataclass under
``_raw_claude_sdk``). Writing such a response to the cache must not turn a
successful, already billed call into a failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from agentic_v2.models.backends_base import LLMBackend
from agentic_v2.models.client import LLMClientWrapper
from agentic_v2.models.router import FallbackChain, ModelTier
from agentic_v2.models.smart_router import SmartModelRouter

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

_TIER = ModelTier.TIER_2
_MODEL = "openai:gpt-4o-mini"
_MESSAGES = [{"role": "user", "content": "hi"}]


@dataclass
class _ProviderResult:
    """Stands in for an SDK result object that JSON cannot encode."""

    subtype: str = "success"


class _CountingChatBackend(LLMBackend):
    """Backend returning a scripted chat response and counting calls."""

    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response
        self.calls = 0

    async def complete(
        self,
        model: str,
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        **kwargs: Any,
    ) -> str:
        return str(self._response.get("content", ""))

    async def complete_chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls += 1
        return dict(self._response)


def _client(backend: LLMBackend) -> LLMClientWrapper:
    router = SmartModelRouter()
    for tier in ModelTier:
        if tier == ModelTier.TIER_0:
            continue
        router.register_chain(tier, FallbackChain((_MODEL,), name="t"))
    return LLMClientWrapper(backend=backend, router=router, enable_cache=True)


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    from agentic_v2.settings import get_settings

    get_settings.cache_clear()


async def test_unserialisable_response_is_returned_not_failed() -> None:
    backend = _CountingChatBackend(
        {
            "content": "hello",
            "tool_calls": None,
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            "_raw_sdk": _ProviderResult(),
        }
    )
    client = _client(backend)

    response, model, _tokens = await client.complete_chat(
        tier=_TIER, messages=_MESSAGES
    )

    assert response["content"] == "hello"
    assert model == _MODEL
    assert backend.calls == 1


async def test_unserialisable_response_is_not_cached() -> None:
    backend = _CountingChatBackend(
        {"content": "hello", "tool_calls": None, "_raw_sdk": _ProviderResult()}
    )
    client = _client(backend)

    await client.complete_chat(tier=_TIER, messages=_MESSAGES)
    await client.complete_chat(tier=_TIER, messages=_MESSAGES)

    assert backend.calls == 2


async def test_serialisable_response_is_still_cached() -> None:
    backend = _CountingChatBackend({"content": "hello", "tool_calls": None})
    client = _client(backend)

    first, _, _ = await client.complete_chat(tier=_TIER, messages=_MESSAGES)
    second, _, _ = await client.complete_chat(tier=_TIER, messages=_MESSAGES)

    assert backend.calls == 1
    assert second["content"] == first["content"] == "hello"


async def test_a_cached_text_reply_still_names_the_model_that_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The legacy text path must not cache the caller's (absent) model override."""
    from agentic_v2.settings import get_settings

    monkeypatch.setenv("AGENTIC_EK_PROVIDER", "0")
    get_settings.cache_clear()
    client = _client(_CountingChatBackend({"content": "hello"}))

    first = await client.complete("hi", tier=_TIER)
    second = await client.complete("hi", tier=_TIER)

    assert client.get_stats()["cache_entries"] == 1
    assert first[1] == second[1] == _MODEL
