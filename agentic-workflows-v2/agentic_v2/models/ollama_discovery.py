"""Live Ollama model discovery via the raw REST API (ADR-037).

Reads the native Ollama endpoints directly over ``httpx`` rather than through
the typed ``ollama`` client. The pinned client (0.6.1) drops the
``remote_model`` / ``remote_host`` / ``capabilities`` fields from its
``ListResponse`` model, and those are exactly what this module needs to
classify cloud models and surface capabilities — so we parse the raw JSON.

Sources probed (best-effort, in order):

- ``GET {OLLAMA_BASE_URL}/api/tags`` — local server. A signed-in local Ollama
  proxies cloud models here too, stamped with ``remote_host``/``remote_model``.
- ``GET {OLLAMA_BASE_URL}/api/ps``   — locally loaded models (``running`` flag).
- ``GET https://ollama.com/api/tags`` — hosted cloud catalog, only when
  ``OLLAMA_API_KEY`` is set (``Authorization: Bearer``).

Best-effort by design: any probe failure contributes no models, so callers
degrade to their static catalog rather than erroring. The API key is never
logged.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_LOCAL_HOST = "http://localhost:11434"
CLOUD_HOST = "https://ollama.com"
ENV_BASE_URL = "OLLAMA_BASE_URL"
ENV_API_KEY = "OLLAMA_API_KEY"
ENV_DISABLE_THINKING = "OLLAMA_DISABLE_THINKING"

_TAGS_PATH = "/api/tags"
_PS_PATH = "/api/ps"
_TIMEOUT_SECONDS = 5.0
_MODEL_PREFIX = "ollama:"
# Cloud models are published with either suffix form (e.g. ``glm-4.7:cloud``
# or ``gpt-oss:120b-cloud``); used only as a fallback when the authoritative
# ``remote_host``/``remote_model`` markers are absent.
_CLOUD_SUFFIXES = (":cloud", "-cloud")
_FALSEY_ENV_VALUES = frozenset({"0", "false", "no", "off"})


def has_cloud_suffix(model_name: str) -> bool:
    """Whether ``model_name`` carries a published Ollama Cloud suffix."""
    return model_name.endswith(_CLOUD_SUFFIXES)


def direct_api_name(model_name: str) -> str:
    """Return the name ollama.com's own API uses for ``model_name``.

    ``deepseek-v4.1-flash:1214-cloud`` is what the Ollama app and local daemon
    call the model; ollama.com lists it as ``deepseek-v4.1-flash:1214``
    (https://docs.ollama.com/cloud). A plain ``:cloud`` tag works on both.
    """
    return model_name.removesuffix("-cloud")


def ollama_think_setting() -> bool | None:
    """Return the ``think`` value to send with an Ollama request.

    ``False`` by default: a reasoning model's hidden reasoning counts against
    the same token limit as its answer, so on a long step it can end with an
    empty or cut-off answer. ``OLLAMA_DISABLE_THINKING`` set to
    ``0``/``false``/``no``/``off`` returns ``None``, which leaves the choice to
    the model. The NVIDIA counterpart is ``NVIDIA_DISABLE_THINKING``.
    """
    raw = os.environ.get(ENV_DISABLE_THINKING)
    if raw is not None and raw.strip().lower() in _FALSEY_ENV_VALUES:
        return None
    return False


@dataclass(frozen=True)
class OllamaModelInfo:
    """A single Ollama model discovered from a live ``/api/tags`` probe."""

    id: str  # provider-prefixed, e.g. "ollama:gpt-oss:120b-cloud"
    name: str  # raw upstream name, e.g. "gpt-oss:120b-cloud"
    cloud: bool
    capabilities: tuple[str, ...] = ()
    running: bool = False
    size: int | None = None
    remote_host: str | None = None
    # True when this record came from the local daemon's ``/api/tags`` (proxied
    # cloud models included), False for the hosted ollama.com catalog. Lets a
    # caller reuse one discovery pass as the local-name set instead of probing
    # ``/api/tags`` again; deliberately absent from :meth:`to_dict`.
    served_locally: bool = False

    def to_dict(self) -> dict[str, Any]:
        """JSON-serialisable view for API responses."""
        return {
            "id": self.id,
            "name": self.name,
            "cloud": self.cloud,
            "capabilities": list(self.capabilities),
            "running": self.running,
            "size": self.size,
            "remote_host": self.remote_host,
        }


def _get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any] | None:
    """GET ``url`` and return a parsed JSON object, or ``None`` on any failure."""
    try:
        response = httpx.get(url, headers=headers, timeout=_TIMEOUT_SECONDS)
        response.raise_for_status()
        data = response.json()
    except Exception as exc:
        logger.debug("Ollama probe failed for %s: %s", url, exc)
        return None
    return data if isinstance(data, dict) else None


def _list_field(data: dict[str, Any] | None, key: str) -> list[Any]:
    """Return ``data[key]`` when it is a list, else ``[]``.

    The payload is untrusted: ``{"models": 5}`` must yield no models, not a
    ``TypeError`` from iterating an int.
    """
    value = (data or {}).get(key)
    return value if isinstance(value, list) else []


def _is_cloud(entry: dict[str, Any], name: str) -> bool:
    """Classify a model as cloud-hosted.

    Prefers the authoritative ``remote_host``/``remote_model`` markers a
    signed-in local server stamps on proxied models; falls back to the
    published ``:cloud``/``-cloud`` name suffix.
    """
    if entry.get("remote_host") or entry.get("remote_model"):
        return True
    return has_cloud_suffix(name)


def _running_model_names(base_url: str) -> set[str]:
    """Return the set of model names currently loaded (``GET /api/ps``)."""
    data = _get_json(f"{base_url}{_PS_PATH}")
    if not data:
        return set()
    names: set[str] = set()
    for entry in _list_field(data, "models"):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or entry.get("model")
        if isinstance(name, str) and name:
            names.add(name)
    return names


def _parse_tags(
    data: dict[str, Any],
    running: set[str],
    *,
    force_cloud: bool = False,
    served_locally: bool = False,
) -> list[OllamaModelInfo]:
    """Map an ``/api/tags`` payload to :class:`OllamaModelInfo` records."""
    models: list[OllamaModelInfo] = []
    for entry in _list_field(data, "models"):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or entry.get("model")
        # The wire payload is untrusted: guard the type, not just truthiness, so
        # a malformed ``{"name": 123}`` degrades gracefully instead of raising.
        if not isinstance(name, str) or not name:
            continue
        # ``capabilities`` must be a list of non-empty strings; a bare string
        # would otherwise iterate character-by-character into garbage badges.
        raw_caps = entry.get("capabilities")
        capabilities = (
            tuple(cap for cap in raw_caps if isinstance(cap, str) and cap)
            if isinstance(raw_caps, list)
            else ()
        )
        size = entry.get("size")
        remote_host = entry.get("remote_host")
        models.append(
            OllamaModelInfo(
                id=name if name.startswith(_MODEL_PREFIX) else f"{_MODEL_PREFIX}{name}",
                name=name,
                cloud=force_cloud or _is_cloud(entry, name),
                capabilities=capabilities,
                running=name in running,
                size=size if isinstance(size, int) else None,
                remote_host=remote_host if isinstance(remote_host, str) else None,
                served_locally=served_locally,
            )
        )
    return models


# Cached ``/api/tags`` name set for the routing decision in
# ``build_ollama_model``: probing the daemon on every model build would add a
# network round-trip per step, so hits are memoised for a short window. The
# cache stores (expires_at, names); a failed probe caches an empty set so a
# down daemon costs one timeout per window, not one per build.
_LOCAL_TAGS_TTL_SECONDS = 60.0
# Keyed by daemon base URL, so a backend bound to a non-default daemon never
# reads another daemon's answer. ``None`` means empty (tests reset it so).
_local_tags_cache: dict[str, tuple[float, frozenset[str]]] | None = None


def local_model_names(base_url: str | None = None) -> frozenset[str]:
    """Return model names the daemon at ``base_url`` can serve right now (cached).

    ``base_url`` defaults to ``OLLAMA_BASE_URL`` (else the local default). Reads
    ``GET {base_url}/api/tags`` and caches the resulting name set per base URL
    for ``_LOCAL_TAGS_TTL_SECONDS``. Best-effort like the rest of this module:
    any probe failure yields (and caches) an empty set. Never raises.
    """
    global _local_tags_cache
    now = time.monotonic()
    host = (base_url or os.environ.get(ENV_BASE_URL, DEFAULT_LOCAL_HOST)).rstrip("/")
    # Snapshot the global before reading: another thread may rebind or clear
    # it between the lookup and the tuple access.
    cache = _local_tags_cache or {}
    hit = cache.get(host)
    if hit is not None and now < hit[0]:
        return hit[1]

    data = _get_json(f"{host}{_TAGS_PATH}")
    names: set[str] = set()
    for entry in _list_field(data, "models"):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or entry.get("model")
        if isinstance(name, str) and name:
            names.add(name)
    resolved = frozenset(names)
    _local_tags_cache = {**cache, host: (now + _LOCAL_TAGS_TTL_SECONDS, resolved)}
    return resolved


def name_is_listed(model_name: str, names: Iterable[str]) -> bool:
    """True when ``model_name`` matches one of the daemon tag ``names``.

    The matching rule behind :func:`is_served_locally`, split out so a caller
    that already holds a name set (one discovery pass) can apply it without
    another ``/api/tags`` probe. A bare request name also matches its
    ``:latest`` alias; matching is case-insensitive.
    """
    lowered = {name.lower() for name in names}
    requested = model_name.lower()
    return requested in lowered or f"{requested}:latest" in lowered


def is_served_locally(model_name: str, base_url: str | None = None) -> bool:
    """True when the daemon's ``/api/tags`` can serve ``model_name``.

    ``base_url`` names the daemon to ask (default: ``OLLAMA_BASE_URL``, else
    localhost); a backend bound to its own daemon must pass its own URL.

    Tag names are fully qualified (``qwen3-coder:30b``); a bare request name
    also matches its ``:latest`` alias, mirroring the daemon's own resolution.
    Matching is case-insensitive -- the daemon resolves ``Gemma4:31b`` and
    ``gemma4:31b`` to the same model, and locally pulled tags may carry mixed
    case (``hf.co/...Qwen3.6-27B-GGUF:Q8_0``).

    The single source of truth for "will this id actually stay local":
    :func:`agentic_v2.langchain.model_builders.build_ollama_model` uses it to
    decide whether to reroute to the account-bound ``https://ollama.com``
    cloud endpoint (ADR-051), and
    :func:`agentic_v2.models.model_registry.cost_lane_for` uses it so a
    curated ``"local"`` cost lane can't silently mean "actually cloud" under
    an ``AGENTIC_MAX_COST_LANE=local`` ceiling (ARP-IMPROVEMENTS F1) --
    both must agree, since they are answering the same question.
    """
    names = local_model_names() if base_url is None else local_model_names(base_url)
    return name_is_listed(model_name, names)


def discover_ollama_models() -> list[OllamaModelInfo]:
    """Discover Ollama models actually available right now (best-effort).

    Probes the local server (tags + ps) and, when ``OLLAMA_API_KEY`` is set,
    the hosted cloud catalog. Returns de-duplicated records in discovery order
    (local first, then cloud); the first occurrence of a given id wins. Never
    raises.
    """
    base_url = os.environ.get(ENV_BASE_URL, DEFAULT_LOCAL_HOST).rstrip("/")

    discovered: list[OllamaModelInfo] = []
    seen: set[str] = set()

    def _add(records: list[OllamaModelInfo]) -> None:
        for info in records:
            if info.id not in seen:
                seen.add(info.id)
                discovered.append(info)

    # Probe local /api/ps, local /api/tags, and (when keyed) hosted ollama.com
    # /api/tags concurrently so worst-case latency is a single timeout (~5s)
    # rather than the sum of all three requests. Merge stays local-first so
    # deduplication order is deterministic.
    api_key = os.environ.get(ENV_API_KEY)
    max_workers = 3 if api_key else 2
    running: set[str] = set()
    local_tags: dict[str, Any] | None = None
    cloud_tags: dict[str, Any] | None = None

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        running_future = executor.submit(_running_model_names, base_url)
        local_tags_future = executor.submit(_get_json, f"{base_url}{_TAGS_PATH}")
        cloud_tags_future = (
            executor.submit(
                _get_json,
                f"{CLOUD_HOST}{_TAGS_PATH}",
                {"Authorization": f"Bearer {api_key}"},
            )
            if api_key
            else None
        )

        try:
            running = running_future.result()
        except Exception as exc:  # defensive — _running_model_names is best-effort
            logger.debug("Ollama /api/ps probe failed: %s", exc, exc_info=True)
        try:
            local_tags = local_tags_future.result()
        except Exception as exc:  # defensive — _get_json is best-effort
            logger.debug("Ollama local /api/tags probe failed: %s", exc, exc_info=True)
        if cloud_tags_future is not None:
            try:
                cloud_tags = cloud_tags_future.result()
            except Exception as exc:  # defensive — _get_json is best-effort
                logger.debug(
                    "Ollama cloud /api/tags probe failed: %s", exc, exc_info=True
                )

    # Local server — includes proxied cloud models (remote_host) when signed in.
    if local_tags:
        _add(_parse_tags(local_tags, running, served_locally=True))

    # Hosted cloud catalog — only with an API key; /api/ps is local-only so the
    # running set does not apply.
    if cloud_tags:
        _add(_parse_tags(cloud_tags, set(), force_cloud=True))

    return discovered


__all__ = [
    "OllamaModelInfo",
    "discover_ollama_models",
    "is_served_locally",
    "local_model_names",
    "name_is_listed",
]
