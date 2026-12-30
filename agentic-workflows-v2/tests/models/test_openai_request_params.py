"""Both engines send OpenAI's reasoning models only the settings they accept.

https://developers.openai.com/api/docs/guides/deployment-checklist
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

TOOLS = [{"type": "function", "function": {"name": "lookup", "parameters": {}}}]


@pytest.fixture(autouse=True)
def _fake_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)


async def _native_payload(backend: Any, model: str, **kwargs: Any) -> dict[str, Any]:
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    backend._get_client = AsyncMock(return_value=client)
    await backend.complete_chat(
        model,
        [{"role": "user", "content": "hi"}],
        max_tokens=50,
        temperature=0.2,
        **kwargs,
    )
    payload: dict[str, Any] = client.post.await_args.kwargs["json"]
    return payload


async def test_native_tool_call_turns_reasoning_off() -> None:
    """Chat Completions takes tools on this model only with reasoning off."""
    from agentic_v2.models.backends_cloud import OpenAIBackend

    payload = await _native_payload(OpenAIBackend(), "openai:gpt-6-luna", tools=TOOLS)
    assert payload["reasoning_effort"] == "none"
    assert payload["max_completion_tokens"] == 50
    assert "max_tokens" not in payload
    assert payload["tools"] == TOOLS


async def test_native_leaves_sampling_out_when_reasoning_stays_on() -> None:
    from agentic_v2.models.backends_cloud import OpenAIBackend

    payload = await _native_payload(OpenAIBackend(), "openai:gpt-6.2-sol", top_p=0.9)
    assert {"temperature", "top_p"}.isdisjoint(payload)


async def test_other_openai_compatible_servers_are_unchanged() -> None:
    from agentic_v2.models.backends_cloud import OpenRouterBackend

    payload = await _native_payload(OpenRouterBackend(), "openrouter:openai/gpt-6-luna")
    assert payload["max_tokens"] == 50
    assert payload["temperature"] == 0.2
    assert "reasoning_effort" not in payload


def _langchain_payload(model: str, params: dict[str, Any] | None) -> dict[str, Any]:
    pytest.importorskip("langchain_openai")
    from agentic_v2.langchain.model_builders import build_openai_model
    from agentic_v2.langchain.models import apply_model_params

    chat = apply_model_params(build_openai_model(model, 0.2), params)
    payload: dict[str, Any] = chat._get_request_payload([("user", "hi")])
    return payload


def test_langchain_turns_reasoning_off_and_keeps_temperature() -> None:
    payload = _langchain_payload("gpt-6-luna", {"max_tokens": 50})
    assert payload["reasoning_effort"] == "none"
    assert payload["temperature"] == 0.2
    assert payload["max_completion_tokens"] == 50


def test_langchain_leaves_sampling_out_when_reasoning_stays_on() -> None:
    payload = _langchain_payload("gpt-6.2-sol", {"top_p": 0.9, "temperature": 0.1})
    assert {"temperature", "top_p"}.isdisjoint(payload)


def test_langchain_keeps_sampling_for_older_models() -> None:
    payload = _langchain_payload("gpt-4o", {"top_p": 0.9})
    assert payload["temperature"] == 0.2
    assert payload["top_p"] == 0.9
