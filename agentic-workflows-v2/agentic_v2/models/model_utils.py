"""Provider detection utilities and shared helpers for the LangChain model registry.

This module contains stateless utilities that operate on model ID strings, provider
environment variables, and transient-failure classification.  It has no dependency
on any LangChain package and can be imported without side effects.

Public API
----------
provider_prefix(model_id)
    Extract the provider prefix from a prefixed model ID string.

is_provider_available(provider)
    Return True when the required env vars for a provider are set.

is_model_available(model_id)
    Same check for one model: an Ollama Cloud model also needs OLLAMA_API_KEY.

lacks_ollama_cloud_key(model_id)
    Return True for an Ollama Cloud model when OLLAMA_API_KEY is unset.

is_retryable_model_error(exc)
    Heuristic: return True for transient provider / network errors.

claude_accepts_sampling(model_name)
    Return False for the Claude models that reject ``temperature``.

dedupe_keep_order(items)
    Deduplicate a list of strings while preserving first-seen order.

resolve_model_override(model_override)
    Resolve a model override string (supports ``env:VAR|fallback`` syntax).

PROVIDER_ENV_KEYS
    Mapping of provider name to list of env-var keys that gate it.

TRANSIENT_HTTP_STATUS_CODES
    Set of HTTP status codes treated as transient failures.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Provider gate — env-var keys required per provider
# ---------------------------------------------------------------------------

PROVIDER_ENV_KEYS: dict[str, list[str]] = {
    "gemini": ["GOOGLE_API_KEY", "GEMINI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY"],
    "openai": ["OPENAI_API_KEY"],
    "gh": ["GITHUB_TOKEN"],
    "nvidia": ["NVIDIA_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY"],
    "digitalocean": ["DIGITALOCEAN_TOKEN"],
    "mistral": ["MISTRAL_API_KEY"],
    "azure": ["AZURE_OPENAI_API_KEY"],
    "azure-foundry": ["AZURE_FOUNDRY_API_KEY"],
    "ollama": [],  # always available (local)
    "local": [],  # always available (ONNX)
    "onnx": [],  # always available (local onnxruntime-genai)
    "lmstudio": [],  # always available (local server)
    "local_api": [],  # always available (local server)
    # lemonade / docker-model-runner / foundry-local (ARP-IMPROVEMENTS F2) are
    # deliberately NOT registered here: this map means "routable" -- get_chat_model()
    # has no builder for those prefixes yet, so a discovered id would round-trip as
    # "available" but fail to build. They stay discovery-only (models/lemonade_discovery.py,
    # models/docker_model_runner_discovery.py, models/foundry_local_discovery.py) until
    # execution backends exist. See PR #281 review discussion.
}

# ---------------------------------------------------------------------------
# Transient failure constants
# ---------------------------------------------------------------------------

TRANSIENT_HTTP_STATUS_CODES: frozenset[int] = frozenset(
    {408, 409, 425, 429, 500, 502, 503, 504}
)

# ---------------------------------------------------------------------------
# Provider detection
# ---------------------------------------------------------------------------


def provider_prefix(model_id: str) -> str:
    """Extract the provider prefix from a model ID.

    Parameters
    ----------
    model_id:
        A prefixed model ID such as ``gh:openai/gpt-4o`` or ``ollama:qwen3:8b``.
        When no colon is present the string is treated as an Ollama model name.

    Returns
    -------
    The portion of *model_id* before the first colon, or ``"ollama"`` when no
    colon is present.

    Examples
    --------
    >>> provider_prefix("gh:openai/gpt-4o")
    'gh'
    >>> provider_prefix("gemini:gemini-2.0-flash")
    'gemini'
    >>> provider_prefix("qwen3:8b")
    'qwen3'
    """
    return model_id.split(":")[0] if ":" in model_id else "ollama"


def is_provider_available(provider: str) -> bool:
    """Check whether a provider's required environment variables are present.

    Parameters
    ----------
    provider:
        Provider name key as used in :data:`PROVIDER_ENV_KEYS`, e.g.
        ``"gemini"``, ``"anthropic"``, ``"gh"``.

    Returns
    -------
    ``True`` when at least one of the required env vars is non-empty, or when
    the provider has no env-var requirements (e.g. Ollama, local ONNX).
    ``False`` when all required vars are absent.
    """
    keys = PROVIDER_ENV_KEYS.get(provider, [])
    if not keys:
        return True  # ollama / local -- no key required
    return any(os.environ.get(k) for k in keys)


def lacks_ollama_cloud_key(model_id: str) -> bool:
    """Whether ``model_id`` is an Ollama Cloud model and ``OLLAMA_API_KEY`` is unset.

    The ``ollama`` provider itself needs no key, because it also serves local
    models. Without this check a tier chain that lists a cloud model would try
    it, and fail, before every other model.
    """
    from .ollama_discovery import ENV_API_KEY, has_cloud_suffix

    return (
        provider_prefix(model_id) == "ollama"
        and has_cloud_suffix(model_id)
        and not os.environ.get(ENV_API_KEY)
    )


def is_model_available(model_id: str) -> bool:
    """Check whether the environment variables that ``model_id`` needs are present."""
    return is_provider_available(
        provider_prefix(model_id)
    ) and not lacks_ollama_cloud_key(model_id)


def probe_available_providers() -> dict[str, bool]:
    """Probe which LLM providers have credentials configured."""
    return {prov: is_provider_available(prov) for prov in PROVIDER_ENV_KEYS}


# ---------------------------------------------------------------------------
# Claude request settings
# ---------------------------------------------------------------------------

SAMPLING_PARAMS: tuple[str, ...] = ("temperature", "top_p", "top_k")

# Matches both id styles: claude-3-5-haiku-20241022 and claude-haiku-4-5-20251001.
_CLAUDE_VERSION = re.compile(r"claude-(?:[a-z]+-)?(\d+)(?:[.-](\d{1,2}))?(?=[-@:]|$)")
_FIRST_CLAUDE_WITHOUT_SAMPLING = (4, 7)


def claude_accepts_sampling(model_name: str) -> bool:
    """Whether a Claude model accepts ``temperature``, ``top_p`` and ``top_k``.

    Claude 4.7 and later return HTTP 400 for a non-default value:
    https://platform.claude.com/docs/en/build-with-claude/thinking/reference/configuration
    An id with no readable version is treated as newer, because leaving these
    settings out is valid on every Claude model.
    """
    match = _CLAUDE_VERSION.match(model_name)
    if match is None:
        return False
    version = (int(match.group(1)), int(match.group(2) or 0))
    return version < _FIRST_CLAUDE_WITHOUT_SAMPLING


# ---------------------------------------------------------------------------
# Retryable error classification
# ---------------------------------------------------------------------------


def is_retryable_model_error(exc: Exception) -> bool:
    """Heuristic classification for transient model / provider failures.

    Returns ``True`` for errors that are likely transient and worth retrying:
    rate limits, timeouts, service unavailability, and connection resets.

    Parameters
    ----------
    exc:
        The exception to classify.

    Returns
    -------
    ``True`` when the error is classified as transient, ``False`` otherwise.
    """
    status_code: Any = getattr(exc, "status_code", None)
    if status_code is None:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
    try:
        if int(status_code) in TRANSIENT_HTTP_STATUS_CODES:
            return True
    except (TypeError, ValueError):
        pass

    cls = exc.__class__.__name__.lower()
    msg = str(exc).lower()

    if any(
        token in cls
        for token in (
            "ratelimit",
            "timeout",
            "apiconnection",
            "serviceunavailable",
            "temporar",
        )
    ):
        return True

    return any(
        token in msg
        for token in (
            "429",
            "too many requests",
            "rate limit",
            "quota exceeded",
            "resource exhausted",
            "temporarily unavailable",
            "service unavailable",
            "overloaded",
            "timeout",
            "timed out",
            "connection reset",
            "connection error",
            "upstream error",
            "try again later",
        )
    )


# ---------------------------------------------------------------------------
# List helpers
# ---------------------------------------------------------------------------


def dedupe_keep_order(items: list[str]) -> list[str]:
    """Return a deduplicated list preserving first-seen order.

    Empty strings and strings that consist solely of whitespace are discarded.

    Parameters
    ----------
    items:
        Input list of strings, may contain duplicates or blank entries.

    Returns
    -------
    A new list with duplicates removed, order preserved.
    """
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        val = (item or "").strip()
        if not val or val in seen:
            continue
        seen.add(val)
        out.append(val)
    return out


# ---------------------------------------------------------------------------
# Model override resolution
# ---------------------------------------------------------------------------


# Fragments that mark a name word as a credential or a connection string when
# they appear anywhere in it (APIKEY, PASSWORD, CONNECTION...).
_CREDENTIAL_ENV_FRAGMENTS = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSW",
    "PWD",
    "CRED",
    "COOKIE",
    "PRIVATE",
    "DSN",
    "URL",
    "CONN",
)
# Short credential words matched whole, so AUTHOR or DESIGN stay usable.
_CREDENTIAL_ENV_WORDS = frozenset(
    {"PASS", "AUTH", "CERT", "SAS", "SIG", "JWT", "SESSION", "URI"}
)
_MODEL_ENV_WORDS = frozenset({"MODEL", "MODELS"})


def is_model_override_env_name(env_key: str) -> bool:
    """Return True when an ``env:`` model override may read ``env_key``.

    A workflow can be edited through the API, so an unrestricted ``env:``
    reference would let its author name any server secret: the value would
    become the step's model id, be sent to the provider and be saved in the
    run record. Only variables named for a model qualify: an underscore-
    separated word ``MODEL`` (``REVIEW_MODEL``, ``TRIBUNAL_MODEL_BRIEF``) and
    nothing that marks a credential or connection string (``KEY``,
    ``APIKEY``, ``TOKEN``, ``PASSWORD``, ``DSN``, ``URL``, ``AUTH``...).
    """
    words = set(env_key.upper().split("_"))
    if not words & _MODEL_ENV_WORDS or words & _CREDENTIAL_ENV_WORDS:
        return False
    return not any(
        fragment in word for word in words for fragment in _CREDENTIAL_ENV_FRAGMENTS
    )


def resolve_model_override(model_override: str) -> str:
    """Resolve a model override string.

    Supported forms:

    - ``gh:openai/gpt-4o``          — returned as-is (direct model ID)
    - ``ollama:deepseek-r1``        — returned as-is (direct model ID)
    - ``env:VAR_NAME``              — required environment variable; raises if absent
    - ``env:VAR_NAME|gh:openai/gpt-4o-mini`` — env var with inline fallback
    - ``env:VAR_NAME|``              — optional env var: an empty string (no
      override) when it is unset, so normal tier routing applies

    Parameters
    ----------
    model_override:
        A model ID string or ``env:``-prefixed override expression.

    Returns
    -------
    The resolved model ID string, or ``""`` for an optional ``env:VAR|``
    override whose variable is unset (callers treat that as no override).

    Raises
    ------
    ValueError
        When the ``env:`` prefix is malformed, the variable is not named for a
        model (see :func:`is_model_override_env_name`), or the env var is
        absent and no fallback is provided.
    """
    if not model_override.startswith("env:"):
        return model_override

    raw = model_override[4:].strip()
    if not raw:
        raise ValueError("Invalid model override 'env:' (missing variable name).")

    if "|" in raw:
        env_key, fallback = raw.split("|", 1)
        env_key = env_key.strip()
        fallback = fallback.strip()
    else:
        env_key, fallback = raw, ""

    if not env_key:
        raise ValueError("Invalid model override: missing env var name.")
    if not is_model_override_env_name(env_key):
        raise ValueError(
            f"Model override cannot read environment variable '{env_key}': only a "
            "variable named for a model (a MODEL word, no KEY/TOKEN/SECRET-style "
            "word), such as REVIEW_MODEL, can supply a model id."
        )

    env_val = os.environ.get(env_key, "").strip()
    if env_val:
        return env_val
    if fallback or "|" in raw:
        return fallback

    raise ValueError(
        f"Model override requires environment variable '{env_key}', but it is not set."
    )
