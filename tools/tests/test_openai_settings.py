"""Request settings for OpenAI's reasoning models.

GPT-6 models reject ``temperature`` unless their reasoning is off, and some
reasoning models reject ``max_tokens``:
https://developers.openai.com/api/docs/guides/deployment-checklist
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from tools.llm.openai_settings import openai_chat_settings


def test_output_limit_uses_the_name_every_openai_model_accepts() -> None:
    assert openai_chat_settings("gpt-4o", {"max_tokens": 50, "temperature": 0.2}) == {
        "max_completion_tokens": 50,
        "temperature": 0.2,
    }


def test_reasoning_is_off_where_the_model_allows_it() -> None:
    """Temperature and Chat Completions tools both need it off."""
    sent = openai_chat_settings("gpt-6-luna", {"temperature": 0.0})
    assert sent == {"temperature": 0.0, "reasoning_effort": "none"}


def test_a_chosen_effort_wins_and_drops_sampling() -> None:
    sent = openai_chat_settings(
        "gpt-6-luna", {"temperature": 0.0, "top_p": 0.9, "reasoning_effort": "low"}
    )
    assert sent == {"reasoning_effort": "low"}


@pytest.mark.parametrize("model", ["gpt-6.2-sol", "gpt-7-new", "o4-mini"])
def test_sampling_is_left_out_where_reasoning_stays_on(model: str) -> None:
    assert openai_chat_settings(model, {"temperature": 0.7}) == {}


def test_the_caller_keeps_its_own_settings_unchanged() -> None:
    settings = {"max_tokens": 50, "temperature": 0.2}
    openai_chat_settings("gpt-6-luna", settings)
    assert settings == {"max_tokens": 50, "temperature": 0.2}


def test_call_openai_sends_settings_the_new_model_accepts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tools.llm.provider_adapters import call_openai

    sent: dict[str, Any] = {}

    def create(**kwargs: Any) -> SimpleNamespace:
        sent.update(kwargs)
        message = SimpleNamespace(content="ok")
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    completions = SimpleNamespace(create=create)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setitem(
        sys.modules, "openai", SimpleNamespace(OpenAI=lambda **_: client)
    )
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")

    assert call_openai("gpt-6-luna", "hi", None, 0.2, 50) == "ok"
    assert "max_tokens" not in sent
    assert sent["max_completion_tokens"] == 50
    assert sent["reasoning_effort"] == "none"
