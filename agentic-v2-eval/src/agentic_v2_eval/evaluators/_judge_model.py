"""Choose the model that acts as judge for an evaluation call."""

from __future__ import annotations

from agentic_v2_eval.interfaces import LLMClientProtocol


def resolve_judge_model(model: str | None, llm_client: LLMClientProtocol) -> str:
    """Return the judge model for a call, or fail before anything is sent.

    There is no built-in default. Scores from two judges are not comparable,
    so the caller names the judge instead of inheriting one that can be
    retired or swapped underneath a stored result.

    Args:
        model: Model named by the caller or by an evaluator definition.
        llm_client: Client whose ``default_model`` applies when ``model`` is
            empty. ``LLMClientAdapter`` has one; other clients may not.

    Raises:
        ValueError: If neither names a model.
    """
    client_default = getattr(llm_client, "default_model", None)
    chosen = model or (client_default if isinstance(client_default, str) else None)
    if not chosen:
        raise ValueError(
            "No judge model given. Pass a provider-qualified id to the evaluator "
            "(for example 'ollama:<model>' or 'openai:<model>'), or set "
            "default_model on the LLM client."
        )
    return chosen
