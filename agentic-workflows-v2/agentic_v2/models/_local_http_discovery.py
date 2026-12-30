"""Shared HTTP probing and payload parsing helpers for local model discovery."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

logger = logging.getLogger(__name__)


def resolve_base_url(env_var: str, default_url: str) -> str:
    """Resolve a provider base URL from ``env_var`` with trailing slash stripped."""
    return os.environ.get(env_var, default_url).rstrip("/")


def probe_json(
    url: str,
    *,
    provider_label: str,
    timeout: float,
    http_get: Callable[..., Any],
) -> dict[str, Any] | None:
    """GET ``url`` via ``http_get`` and return a parsed JSON object, or ``None``."""
    try:
        response = http_get(url, timeout=timeout)
        response.raise_for_status()
        data = response.json()
    except Exception as exc:
        logger.debug("%s probe failed for %s: %s", provider_label, url, exc)
        return None
    return data if isinstance(data, dict) else None


def iter_model_entries(
    data: dict[str, Any],
    *,
    prefix: str,
    id_keys: Sequence[str],
) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Yield deduplicated ``(model_id, name, entry)`` tuples from a models payload."""
    entries = data.get("data") or data.get("models") or []
    if not isinstance(entries, list):
        return

    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = next(
            (
                value
                for key in id_keys
                if isinstance((value := entry.get(key)), str) and value
            ),
            None,
        )
        if name is None:
            continue
        model_id = name if name.startswith(prefix) else f"{prefix}{name}"
        if model_id in seen:
            continue
        seen.add(model_id)
        yield model_id, name, entry


__all__ = ["iter_model_entries", "probe_json", "resolve_base_url"]
