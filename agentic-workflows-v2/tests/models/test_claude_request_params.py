"""Requests to Claude models that reject sampling parameters.

Claude 4.7 and later return HTTP 400 for a non-default ``temperature``,
``top_p`` or ``top_k``, and their replies can start with a thinking block:
https://platform.claude.com/docs/en/build-with-claude/thinking/reference/configuration
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

SAMPLING = {"temperature", "top_p", "top_k"}


@pytest.fixture(autouse=True)
def _fake_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")


@pytest.mark.parametrize(
    ("model", "accepted"),
    [
        ("claude-3-5-haiku-20241022", True),
        ("claude-sonnet-4-20250514", True),
        ("claude-haiku-4-5-20251001", True),
        ("claude-opus-4-6", True),
        ("claude-opus-4-7", False),
        ("claude-opus-5", False),
        ("claude-haiku-5-5", False),
        # An id this code has never seen is newer than the cutoff.
        ("claude-newfamily-7", False),
    ],
)
def test_sampling_cutoff_is_claude_4_7(model: str, accepted: bool) -> None:
    from agentic_v2.models.model_utils import claude_accepts_sampling

    assert claude_accepts_sampling(model) is accepted


async def _native_payload(model: str) -> dict[str, Any]:
    from agentic_v2.models.backends_cloud import AnthropicBackend

    response = MagicMock()
    response.json.return_value = {"content": [], "stop_reason": "end_turn"}
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    backend = AnthropicBackend()
    backend._get_client = AsyncMock(return_value=client)  # type: ignore[method-assign]
    await backend.complete_chat(
        model, [{"role": "user", "content": "hi"}], temperature=0.2, top_p=0.9
    )
    payload: dict[str, Any] = client.post.await_args.kwargs["json"]
    return payload


async def test_native_backend_omits_sampling_for_new_claude() -> None:
    payload = await _native_payload("anthropic:claude-sonnet-5-6")
    assert SAMPLING.isdisjoint(payload)


async def test_native_backend_keeps_sampling_for_old_claude() -> None:
    payload = await _native_payload("anthropic:claude-sonnet-4-6")
    assert payload["temperature"] == 0.2


def _langchain_payload(model: str, params: dict[str, Any] | None = None) -> str:
    """Return the request LangChain would send, as text.

    The library may put sampling parameters at the top level or in
    ``extra_body``, so the tests look for the names anywhere in the request.
    """
    pytest.importorskip("langchain_anthropic")
    from agentic_v2.langchain.model_builders import build_anthropic_model
    from agentic_v2.langchain.models import apply_model_params

    chat = apply_model_params(build_anthropic_model(model, 0.2), params)
    return str(chat._get_request_payload([("user", "hi")]))


def test_langchain_omits_sampling_for_new_claude() -> None:
    sent = _langchain_payload("claude-sonnet-5-6", {"top_p": 0.9})
    assert not [name for name in SAMPLING if name in sent]


def test_langchain_keeps_sampling_for_old_claude() -> None:
    assert "'temperature': 0.2" in _langchain_payload("claude-sonnet-4-6")


def test_langchain_leaves_room_to_think_for_a_model_it_does_not_know() -> None:
    """Thinking counts toward the output limit, and the library's fallback for an
    unknown id is 4,096 tokens."""
    pytest.importorskip("langchain_anthropic")
    from agentic_v2.langchain.model_builders import build_anthropic_model

    chat = build_anthropic_model("claude-newfamily-7", 0.0)
    assert chat.max_tokens >= 16_384


def test_thinking_blocks_stay_out_of_the_step_text() -> None:
    pytest.importorskip("langchain_core")
    from langchain_core.messages import AIMessage

    from agentic_v2.langchain.graph_io import extract_agent_response_text

    message = AIMessage(
        content=[
            {"type": "thinking", "thinking": "", "signature": "abc"},
            {"type": "redacted_thinking", "data": "xyz"},
            {"type": "text", "text": '{"answer": 1}'},
        ]
    )
    assert extract_agent_response_text({"messages": [message]}) == '{"answer": 1}'
