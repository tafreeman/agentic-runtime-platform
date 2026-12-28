"""Compatibility path for the provider helpers that moved to ``agentic_v2.models``.

The code now lives in :mod:`agentic_v2.models.model_utils`, so the ``models``
package no longer imports from this higher-level package. This module keeps the
old import path working and re-exports the same objects.
"""

from __future__ import annotations

from ..models.model_utils import (
    PROVIDER_ENV_KEYS,
    dedupe_keep_order,
    is_model_available,
    is_provider_available,
    is_retryable_model_error,
    lacks_ollama_cloud_key,
    probe_available_providers,
    provider_prefix,
    resolve_model_override,
)

__all__ = [
    "PROVIDER_ENV_KEYS",
    "dedupe_keep_order",
    "is_model_available",
    "is_provider_available",
    "is_retryable_model_error",
    "lacks_ollama_cloud_key",
    "probe_available_providers",
    "provider_prefix",
    "resolve_model_override",
]
