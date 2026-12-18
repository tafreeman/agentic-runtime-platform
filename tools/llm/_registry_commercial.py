"""Registry entries for direct commercial (Anthropic, OpenAI, Azure OpenAI) providers.

Split out of ``model_registry``; entries are unchanged and the facade merges
them back in the original provider order.
"""

from __future__ import annotations

from ._registry_schema import ProviderEntry

PROVIDERS: dict[str, ProviderEntry] = {
    # ── Anthropic ─────────────────────────────────────────────────────────────
    # Model listing works; completions blocked — both keys have $0 credits
    "anthropic": {
        "base_url": "https://api.anthropic.com",
        "auth_env": "ANTHROPIC_API_KEY,ANTHROPIC_API_KEY_0",
        "status": "billing_needed",
        "note": "Both keys authenticated; $0 credit balance on org. Add credits to use.",
        "models": [
            {"id": "claude-opus-4-7", "capability": "chat", "status": "billing_needed"},
            {"id": "claude-opus-4-6", "capability": "chat", "status": "billing_needed"},
            {
                "id": "claude-opus-4-5-20251101",
                "capability": "chat",
                "status": "billing_needed",
            },
            {
                "id": "claude-opus-4-20250514",
                "capability": "chat",
                "status": "billing_needed",
            },
            {
                "id": "claude-opus-4-1-20250805",
                "capability": "chat",
                "status": "billing_needed",
            },
            {
                "id": "claude-sonnet-4-6",
                "capability": "chat",
                "status": "billing_needed",
            },
            {
                "id": "claude-sonnet-4-5-20250929",
                "capability": "chat",
                "status": "billing_needed",
            },
            {
                "id": "claude-sonnet-4-20250514",
                "capability": "chat",
                "status": "billing_needed",
            },
            {
                "id": "claude-haiku-4-5-20251001",
                "capability": "chat",
                "status": "billing_needed",
            },
        ],
    },
    # ── OpenAI Direct ─────────────────────────────────────────────────────────
    # Model listing works; completions blocked until billing/quota is configured.
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "auth_env": "OPENAI_API_KEY",
        "status": "billing_needed",
        "note": "API key detected; configure billing or quota before using completions.",
        "models": [
            {"id": "gpt-4o-mini", "capability": "chat", "status": "billing_needed"},
            {"id": "gpt-4o", "capability": "chat", "status": "billing_needed"},
            {"id": "gpt-4.1", "capability": "chat", "status": "billing_needed"},
            {"id": "o1-mini", "capability": "chat", "status": "billing_needed"},
            {"id": "o3-mini", "capability": "chat", "status": "billing_needed"},
            {"id": "o4-mini", "capability": "chat", "status": "billing_needed"},
        ],
    },
    # ── Azure OpenAI ──────────────────────────────────────────────────────────
    # Key valid; 306 catalog models visible; no deployments created yet
    "azure_openai": {
        "base_url": "https://afaifoundry-resource.openai.azure.com/openai",
        "auth_env": "AZURE_OPENAI_API_KEY_0,AZURE_OPENAI_ENDPOINT_0",
        "status": "no_deployments",
        "note": "Key valid. 306 catalog models. No deployments created — use Azure Portal.",
        "models": [],  # Populated after deployments are created
    },
}
