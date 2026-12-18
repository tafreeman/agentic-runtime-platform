"""Registry entries for GitHub Models providers.

Split out of ``model_registry``; entries are unchanged and the facade merges
them back in the original provider order.
"""

from __future__ import annotations

from ._registry_schema import (
    LIMIT_PER_ACCOUNT,
    NOTE_FREE_TIER,
    NOTE_REASONING_FREE_TIER,
    ProviderEntry,
)

PROVIDERS: dict[str, ProviderEntry] = {
    # ── GitHub Models ─────────────────────────────────────────────────────────
    # Two GitHub accounts configured → double per-account quota
    # Endpoint: still on deprecated Azure domain (sunset Oct 2025, still live May 2026)
    # New domain github.models.ai not yet reachable via Python urllib (SSL SNI issue)
    "github_models": {
        "base_url": "https://models.inference.ai.azure.com",
        "auth_env": "GITHUB_TOKEN,GITHUB_TOKEN_0",
        "status": "working",
        "note": "Model inventory includes current OpenAI, reasoning, and local-provider candidates.",
        "models": [
            # ── OpenAI via GitHub ───────────────────────────────────────────────
            {
                "id": "openai/gpt-4o-mini",
                "capability": "chat",
                "status": "working",
                "rate_limit": {
                    "rpm": 20_000,
                    "tpm": 2_000_000,
                    "note": LIMIT_PER_ACCOUNT,
                },
            },
            {
                "id": "openai/gpt-4o",
                "capability": "chat",
                "status": "working",
                "rate_limit": {
                    "rpm": 60_000,
                    "tpm": 10_000_000,
                    "note": LIMIT_PER_ACCOUNT,
                },
            },
            {
                "id": "openai/gpt-4.1",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "openai/gpt-4.1-mini",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "openai/gpt-4.1-nano",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "openai/gpt-5",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "openai/gpt-5-chat",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "openai/gpt-5-mini",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "openai/gpt-5-nano",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "openai/o1",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "openai/o1-mini",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "openai/o1-preview",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "openai/o3",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "openai/o3-mini",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "openai/o4-mini",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            # ── Meta Llama via GitHub ───────────────────────────────────────────
            {
                "id": "meta/meta-llama-3.1-8b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "meta/meta-llama-3.1-405b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "meta/llama-3.3-70b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "meta/llama-4-maverick-17b-128e-instruct-fp8",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "meta/llama-4-scout-17b-16e-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "meta/llama-3.2-11b-vision-instruct",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "meta/llama-3.2-90b-vision-instruct",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            # ── Microsoft via GitHub ────────────────────────────────────────────
            {
                "id": "microsoft/phi-4",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "microsoft/phi-4-mini-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "microsoft/phi-4-mini-reasoning",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "microsoft/phi-4-reasoning",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "microsoft/phi-4-multimodal-instruct",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "microsoft/mai-ds-r1",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            # ── Mistral via GitHub ──────────────────────────────────────────────
            {
                "id": "mistral-ai/mistral-small-2503",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "mistral-ai/mistral-medium-2505",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "mistral-ai/ministral-3b",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "mistral-ai/codestral-2501",
                "capability": "code",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            # ── DeepSeek via GitHub ─────────────────────────────────────────────
            {
                "id": "deepseek/deepseek-r1",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "deepseek/deepseek-r1-0528",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_REASONING_FREE_TIER},
            },
            {
                "id": "deepseek/deepseek-v3-0324",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            # ── xAI via GitHub ──────────────────────────────────────────────────
            {
                "id": "xai/grok-3",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "xai/grok-3-mini",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            # ── Cohere / AI21 via GitHub ────────────────────────────────────────
            {
                "id": "cohere/cohere-command-a",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "cohere/cohere-command-r-08-2024",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "cohere/cohere-command-r-plus-08-2024",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "ai21-labs/ai21-jamba-1.5-large",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            # ── Legacy embed via GitHub (from previous registry) ────────────────
            {
                "id": "text-embedding-3-small",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "text-embedding-3-large",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "Cohere-embed-v3-english",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
            {
                "id": "Cohere-embed-v3-multilingual",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"note": NOTE_FREE_TIER},
            },
        ],
    },
}
