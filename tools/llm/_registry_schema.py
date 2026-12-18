"""Type schema and shared constants for the model registry.

Split out of ``model_registry`` (which re-exports every name here).
"""

from __future__ import annotations

from typing import TypedDict

# ─────────────────────────────────────────────────────────────────────────────
# Type schema
# ─────────────────────────────────────────────────────────────────────────────


class RateLimit(TypedDict, total=False):
    rpm: int | None  # requests per minute
    tpm: int | None  # tokens per minute
    rpd: int | None  # requests per day
    tpd: int | None  # tokens per day
    note: str


class ModelEntry(TypedDict, total=False):
    id: str  # API model id (pass directly to provider)
    capability: str  # chat | embed | vision | code | tts | image | rerank | safety
    status: str  # working | billing_needed | rpm_exhausted | no_deployments | trial
    context_k: int | None  # context window in K tokens (where known)
    rate_limit: RateLimit
    note: str


class ProviderEntry(TypedDict, total=False):
    base_url: str
    auth_env: str  # env var(s) for API key (comma-sep if multiple)
    status: str  # working | billing_needed | no_deployments
    models: list[ModelEntry]
    note: str


# ─────────────────────────────────────────────────────────────────────────────
# Duplicated string constants (extracted to satisfy DRY / SonarQube S1192)
# ─────────────────────────────────────────────────────────────────────────────

LIMIT_PER_ACCOUNT = "per account"
NOTE_FREE_TIER = "free tier applies"
NOTE_REASONING_FREE_TIER = "reasoning; free tier applies"
NOTE_PREVIEW_LIMITS = "preview; limits not published"
CAP_RESEARCH_WEB = "research/web-grounded"
NOTE_AIGALLERY_GPU = "aigallery catalog — GPU variant, needs download"

# ─────────────────────────────────────────────────────────────────────────────
# Local-inference endpoint constants
# 172.30.240.1 is the WSL2 host-gateway IP used to reach LM Studio running on
# the Windows host from inside a WSL/Docker network. Not a routable address.
# ─────────────────────────────────────────────────────────────────────────────

_LM_STUDIO_HOST = "172.30.240.1"
_LM_STUDIO_PORT = 12340
_LM_STUDIO_BASE_URL = f"http://{_LM_STUDIO_HOST}:{_LM_STUDIO_PORT}"
