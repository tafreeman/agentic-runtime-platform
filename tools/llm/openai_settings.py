"""Request settings that OpenAI's Chat Completions models accept.

The GPT-6 models reason by default. While they do, OpenAI says to leave out
``temperature``, ``top_p`` and log probabilities, and GPT-6 Luna takes tools on
Chat Completions only with reasoning off. ``max_tokens`` is deprecated, and some
reasoning models reject it.

https://developers.openai.com/api/docs/guides/deployment-checklist
https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

NO_REASONING = "none"

_SAMPLING = frozenset({"temperature", "top_p", "logprobs", "top_logprobs"})
_REASONS_BY_DEFAULT = re.compile(r"o\d|gpt-(?:[6-9]|\d{2,})\b")
# The GPT-6 models whose reasoning can be turned off. Leaving a model out is
# safe: its sampling settings are dropped instead.
_REASONING_CAN_BE_OFF = ("gpt-6-luna", "gpt-6.1-terra")


def openai_chat_settings(model: str, settings: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``settings`` as OpenAI's Chat Completions accepts them.

    Reasoning is turned off where the model allows it, so ``temperature`` and
    tools keep working. A ``reasoning_effort`` in ``settings`` wins.

    Args:
        model: Bare OpenAI model id, without a provider prefix.
        settings: Optional request fields, such as ``temperature``.
    """
    accepted = dict(settings)
    if "max_tokens" in accepted:
        limit = accepted.pop("max_tokens")
        accepted.setdefault("max_completion_tokens", limit)
    if not _REASONS_BY_DEFAULT.match(model):
        return accepted
    if model.startswith(_REASONING_CAN_BE_OFF):
        accepted.setdefault("reasoning_effort", NO_REASONING)
    if accepted.get("reasoning_effort") == NO_REASONING:
        return accepted
    return {name: value for name, value in accepted.items() if name not in _SAMPLING}
