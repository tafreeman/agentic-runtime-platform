"""Model registry — all available LLM providers, models, and rate limits.

Auto-discovered May 2026. Update by running: python -m tools.llm.model_probe --discover --force

Usage:
    from tools.llm.model_registry import REGISTRY, working_models, models_by_capability

    for provider, info in working_models().items():
        print(provider, info["base_url"])

    chat_models = models_by_capability("chat")
"""

from __future__ import annotations

from ._registry_commercial import PROVIDERS as _COMMERCIAL
from ._registry_gemini import PROVIDERS as _GEMINI
from ._registry_github import PROVIDERS as _GITHUB
from ._registry_local import PROVIDERS as _LOCAL
from ._registry_nim import PROVIDERS as _NIM
from ._registry_schema import (
    CAP_RESEARCH_WEB,
    LIMIT_PER_ACCOUNT,
    NOTE_AIGALLERY_GPU,
    NOTE_FREE_TIER,
    NOTE_PREVIEW_LIMITS,
    NOTE_REASONING_FREE_TIER,
    _LM_STUDIO_BASE_URL,
    _LM_STUDIO_HOST,
    _LM_STUDIO_PORT,
    ModelEntry,
    ProviderEntry,
    RateLimit,
)

__all__ = [
    "CAP_RESEARCH_WEB",
    "LIMIT_PER_ACCOUNT",
    "NOTE_AIGALLERY_GPU",
    "NOTE_FREE_TIER",
    "NOTE_PREVIEW_LIMITS",
    "NOTE_REASONING_FREE_TIER",
    "REGISTRY",
    "ModelEntry",
    "ProviderEntry",
    "RateLimit",
    "_LM_STUDIO_BASE_URL",
    "_LM_STUDIO_HOST",
    "_LM_STUDIO_PORT",
    "models_by_capability",
    "rate_limit_summary",
    "working_models",
]

# ─────────────────────────────────────────────────────────────────────────────
# Registry definition
# Provider entries live in the ``_registry_*`` modules; the merge below keeps
# the original provider order (it drives ``rate_limit_summary`` output).
# ─────────────────────────────────────────────────────────────────────────────

REGISTRY: dict[str, ProviderEntry] = {
    **_GITHUB,
    **_GEMINI,
    **_NIM,
    **_LOCAL,
    **_COMMERCIAL,
}


# ─────────────────────────────────────────────────────────────────────────────
# Helper functions
# ─────────────────────────────────────────────────────────────────────────────


def working_models(capability: str | None = None) -> dict[str, list[ModelEntry]]:
    """Return {provider: [models]} for all working providers/models."""
    result: dict[str, list[ModelEntry]] = {}
    for provider, info in REGISTRY.items():
        if info.get("status") not in ("working", "trial"):
            continue
        models = [
            m
            for m in info.get("models", [])
            if m.get("status") in ("working", "trial")
            and (capability is None or m.get("capability") == capability)
        ]
        if models:
            result[provider] = models
    return result


def models_by_capability(capability: str) -> list[dict]:
    """Return flat list of {provider, base_url, auth_env, model_id, rate_limit}
    dicts."""
    out = []
    for provider, info in REGISTRY.items():
        for m in info.get("models", []):
            if m.get("capability") == capability and m.get("status") in (
                "working",
                "trial",
            ):
                out.append(
                    {
                        "provider": provider,
                        "base_url": info["base_url"],
                        "auth_env": info["auth_env"],
                        "model_id": m["id"],
                        "rate_limit": m.get("rate_limit", {}),
                        "note": m.get("note", ""),
                    }
                )
    return out


def rate_limit_summary() -> str:
    """Human-readable rate-limit matrix."""
    lines = [
        f"{'Provider':<20} {'Model':<55} {'Status':<18} {'RPM':>8} {'TPM':>12} {'RPD':>7} Notes",
        "-" * 130,
    ]
    for provider, info in REGISTRY.items():
        p_status = info.get("status", "unknown")
        for m in info.get("models", []):
            rl = m.get("rate_limit", {})
            rpm = str(rl.get("rpm", "—")).rjust(8)
            tpm = str(rl.get("tpm", "—")).rjust(12)
            rpd = str(rl.get("rpd", "—")).rjust(7)
            note = rl.get("note", m.get("note", ""))
            status = m.get("status", p_status)
            lines.append(
                f"{provider:<20} {m['id']:<55} {status:<18} {rpm} {tpm} {rpd}  {note}"
            )
    return "\n".join(lines)


if __name__ == "__main__":
    print(rate_limit_summary())
    print()
    print("=== Working chat models ===")
    for entry in models_by_capability("chat"):
        print(f"  [{entry['provider']}] {entry['model_id']}")
    print()
    print("=== Working embed models ===")
    for entry in models_by_capability("embed"):
        print(f"  [{entry['provider']}] {entry['model_id']}")
