"""Registry entries for NVIDIA NIM providers.

Split out of ``model_registry``; entries are unchanged and the facade merges
them back in the original provider order.
"""

from __future__ import annotations

from ._registry_schema import LIMIT_PER_ACCOUNT, ProviderEntry

PROVIDERS: dict[str, ProviderEntry] = {
    # ── NVIDIA NIM ────────────────────────────────────────────────────────────
    # 123 models; 40 RPM per account, 2 accounts = 80 RPM combined
    # No rate-limit headers returned; limits enforced server-side silently
    "nvidia_nim": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "auth_env": "NVIDIA_NIM_API_KEY,NVIDIA_NIM_API_KEY_0",
        "status": "working",
        "note": "2 accounts. 40 RPM per account = 80 RPM combined. No rate-limit headers. 123 models.",
        "models": [
            # ── Flagship chat ──────────────────────────────────────────────────
            {
                "id": "nvidia/llama-3.1-nemotron-ultra-253b-v1",
                "capability": "chat",
                "status": "working",
                "rate_limit": {
                    "rpm": 40,
                    "note": "per account; 2 accounts = 80 RPM combined",
                },
            },
            {
                "id": "nvidia/llama-3.3-nemotron-super-49b-v1.5",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/llama-3.1-nemotron-70b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            # Tier-1 replacement for the retired meta/llama-3.1-8b-instruct
            # (HTTP 410 since 2026-08-26); chat-verified 2026-10-11.
            {
                "id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            # Tier 2-3 and tier 4-5 replacements for the retired
            # deepseek-ai/deepseek-v4-flash and -pro (HTTP 410 since
            # 2026-08-07); chat-verified 2026-10-11.
            {
                "id": "z-ai/glm-5.3-flash",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "z-ai/glm-5.3",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "meta/llama-3.3-70b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "meta/llama-3.1-70b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "meta/llama-3.2-3b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "meta/llama-4-maverick-17b-128e-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "mistralai/mistral-large-3-675b-instruct-2512",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "mistralai/mistral-large",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "mistralai/mistral-medium-3.5-128b",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "mistralai/mixtral-8x22b-v0.1",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "mistralai/ministral-14b-instruct-2512",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "qwen/qwen3.5-397b-a17b",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "qwen/qwen3.5-122b-a10b",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "qwen/qwen3-next-80b-a3b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "google/gemma-4-31b-it",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "google/gemma-3-12b-it",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "microsoft/phi-4-mini-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "microsoft/phi-3.5-moe-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/nemotron-4-340b-instruct",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "moonshotai/kimi-k2.6",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            # ── Embedding ──────────────────────────────────────────────────────
            {
                "id": "nvidia/nv-embedqa-e5-v5",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/nv-embedqa-mistral-7b-v2",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/llama-nemotron-embed-1b-v2",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/nv-embed-v1",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/nv-embedcode-7b-v1",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "snowflake/arctic-embed-l",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            # ── Vision ─────────────────────────────────────────────────────────
            {
                "id": "meta/llama-3.2-11b-vision-instruct",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "meta/llama-3.2-90b-vision-instruct",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "microsoft/phi-3-vision-128k-instruct",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/llama-3.1-nemotron-nano-vl-8b-v1",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "microsoft/phi-4-multimodal-instruct",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            # ── Code ───────────────────────────────────────────────────────────
            {
                "id": "qwen/qwen3-coder-480b-a35b-instruct",
                "capability": "code",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "mistralai/codestral-22b-instruct-v0.1",
                "capability": "code",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "deepseek-ai/deepseek-coder-6.7b-instruct",
                "capability": "code",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "bigcode/starcoder2-15b",
                "capability": "code",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "ibm/granite-34b-code-instruct",
                "capability": "code",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "google/codegemma-1.1-7b",
                "capability": "code",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            # ── Safety / guard ─────────────────────────────────────────────────
            {
                "id": "meta/llama-guard-4-12b",
                "capability": "safety",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
            {
                "id": "nvidia/llama-3.1-nemoguard-8b-content-safety",
                "capability": "safety",
                "status": "working",
                "rate_limit": {"rpm": 40, "note": LIMIT_PER_ACCOUNT},
            },
        ],
    },
}
