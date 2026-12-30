"""Model provider registry for the LangChain workflow engine.

Supported providers:
- GitHub Models          (prefix ``gh:``)            retired upstream 2026-07-30 (ADR-016)
- Ollama                 (prefix ``ollama:``)        local or remote Ollama
- OpenAI                 (prefix ``openai:``)        direct OpenAI API
- Anthropic              (prefix ``anthropic:`` / ``claude:``)
- Gemini                 (prefix ``gemini:``)
- NotebookLM alias       (prefix ``notebooklm:``)    routes to Gemini model
- Local ONNX             (prefix ``local:``)         via repo ``LLMClient``
- LM Studio              (prefix ``lmstudio:``)      via OpenAI-compatible API
- Local API              (prefix ``local-api:``)     via OpenAI-compatible API

Environment variables
---------------------
GITHUB_TOKEN
    Personal access token for the retired GitHub Models API. Only an explicit
    ``gh:`` model id reads it; no tier chain does.
OLLAMA_BASE_URL
    Override Ollama server URL (default: ``http://localhost:11434``).
OPENAI_API_KEY
    API key for OpenAI provider.
ANTHROPIC_API_KEY
    API key for Anthropic provider.
GOOGLE_API_KEY / GEMINI_API_KEY
    API key for Gemini provider.
NOTEBOOKLM_MODEL / NOTEBOOKLM_GEMINI_MODEL
    Optional default Gemini model used by ``notebooklm:`` alias.
AGENTIC_MODEL_TIER_{N}
    Force a specific model ID for tier N (e.g. ``AGENTIC_MODEL_TIER_2=gemini:gemini-helium``).
AGENTIC_MAX_COST_LANE
    ``local``, ``free``, or ``paid`` (default). Ceiling enforced by
    :func:`get_model_candidates_for_tier` against each candidate's curated
    :func:`agentic_v2.models.model_registry.cost_lane_for`: a candidate ranked
    above the ceiling is dropped, never merely reordered. Fails closed -- an
    uncurated model is treated as ``paid``. Raises
    :class:`agentic_v2.models.model_registry.CostLaneCeilingExceededError`
    rather than falling through to an unfiltered chain when every candidate is
    filtered out. See ARP-IMPROVEMENTS F1.
DEEP_RESEARCH_* (optional)
    Can be used with ``env:VAR|fallback`` per-step overrides in workflow YAML.

Implementation notes
--------------------
Builder functions live in :mod:`agentic_v2.langchain.model_builders`.
Provider detection utilities live in :mod:`agentic_v2.models.model_utils`.
Both are re-exported here so that ``from agentic_v2.langchain.models import X``
continues to work unchanged.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from ..models.router import FallbackChain, ModelRouter, ModelTier

from tools.llm.openai_settings import openai_chat_settings

from ..models.cloud_discovery import CloudModelInfo, discover_cloud_models
from ..models.local_discovery import (
    LocalModelInfo,
    discover_lmstudio_models,
    discover_onnx_models,
)
from ..models.model_utils import (
    PROVIDER_ENV_KEYS,
    SAMPLING_PARAMS,
    claude_accepts_sampling,
    dedupe_keep_order,
    is_model_available,
    is_provider_available,
    is_retryable_model_error,
    lacks_ollama_cloud_key,
    probe_available_providers,
    provider_prefix,
    resolve_model_override,
)
from ..models.ollama_discovery import OllamaModelInfo, discover_ollama_models
from ..models.price_annotation import annotate_price_labels
from .model_builders import (
    _resolve_notebooklm_model_name,
    build_anthropic_model,
    build_azure_foundry_model,
    build_azure_model,
    build_digitalocean_model,
    build_gemini_model,
    build_github_model,
    build_lmstudio_model,
    build_local_api_model,
    build_local_onnx_model,
    build_mistral_model,
    build_notebooklm_model,
    build_nvidia_model,
    build_ollama_model,
    build_onnx_model,
    build_openai_model,
    build_openrouter_model,
    build_placeholder_model,
)

logger = logging.getLogger(__name__)

# Model id literals now live in the curated registry
# (config/defaults/model_registry.yaml); the tier chains and defaults below are
# built from it via _build_tier_* (ADR-040).

# ---------------------------------------------------------------------------
# Load .env so API keys are available when invoked via uvicorn directly
# (the CLI entry point already does this, but server startup may bypass it)
# ---------------------------------------------------------------------------

try:
    from dotenv import load_dotenv as _load_dotenv

    for _p in Path(__file__).resolve().parents:
        _env = _p / ".env"
        if _env.is_file():
            _load_dotenv(_env, override=False)
            break
except ImportError:
    pass

# ---------------------------------------------------------------------------
# Tier chains + defaults — sourced from the curated model registry (ADR-040)
# ---------------------------------------------------------------------------
# The single source of truth is config/defaults/model_registry.yaml (shared with
# the native ModelRouter and the named-agent loader). _TIER_DEFAULTS is seeded
# from the first model in each chain and then refined in place at server startup
# by probe_and_update_tier_defaults().


def _build_tier_fallback_chains() -> dict[int, list[str]]:
    """Per-tier fallback chains, read from the curated model registry."""
    from ..models.model_registry import tier_chain

    return {tier: list(tier_chain(tier)) for tier in range(1, 6)}


def _build_tier_defaults(fallback_chains: dict[int, list[str]]) -> dict[int, str]:
    """Seed each tier's default with the first id in its chain (probe refines)."""
    return {tier: chain[0] for tier, chain in fallback_chains.items() if chain}


def _ultimate_fallback() -> str:
    """Last-resort model id when no tier default resolves (registry-sourced)."""
    from ..models.model_registry import special

    value = special("tier_ultimate_fallback")
    return value if isinstance(value, str) else "ollama:qwen3:8b"


_TIER_FALLBACK_CHAINS: dict[int, list[str]] = _build_tier_fallback_chains()
_TIER_DEFAULTS: dict[int, str] = _build_tier_defaults(_TIER_FALLBACK_CHAINS)

# NOTE: probe_and_update_tier_defaults() is intentionally NOT called here.
# It is called once from the FastAPI lifespan handler in server/app.py so that
# it runs at server startup only -- not on every test import, which would mutate
# global _TIER_DEFAULTS and cause test-order dependencies.

# ---------------------------------------------------------------------------
# Private aliases for backward compatibility
# (tests that imported the underscore-prefixed private names)
# ---------------------------------------------------------------------------

_provider_prefix = provider_prefix
_is_provider_available = is_provider_available
_dedupe_keep_order = dedupe_keep_order
_resolve_model_override = resolve_model_override

# ---------------------------------------------------------------------------
# Provider availability probe
# ---------------------------------------------------------------------------


def probe_and_update_tier_defaults(
    cloud_listing: Sequence[CloudModelInfo] | None = None,
) -> dict[str, Any]:
    """Probe providers and update ``_TIER_DEFAULTS`` to the best available model per
    tier.

    Called on module import and can be re-called at server startup to pick up
    env changes.  Also installs a health-checker on the native ``ModelRouter``
    so both engines benefit from the same availability data. ``cloud_listing``
    is threaded through to :func:`detect_registry_drift` so the probe route can
    share one cloud sweep with :func:`enumerate_known_models`.

    Returns a summary dict with provider availability and resolved tier defaults.
    """
    availability = probe_available_providers()

    available_providers = [p for p, ok in availability.items() if ok]
    unavailable_providers = [p for p, ok in availability.items() if not ok]

    # Configure the native engine router with the same env-var checker.
    _configure_native_router(availability)

    # Reconcile the curated registry against what each keyed provider actually
    # lists right now: quarantine retired pinned ids so neither engine routes to
    # them (ADR-040). Run BEFORE resolving tier defaults so a quarantined model is
    # never chosen as a default. No-op in no-LLM mode and for unkeyed providers.
    drift = detect_registry_drift(cloud_listing=cloud_listing)

    from ..models.model_registry import is_quarantined

    resolved: dict[int, str] = {}
    for tier, chain in _TIER_FALLBACK_CHAINS.items():
        for model_id in chain:
            if is_model_available(model_id) and not is_quarantined(model_id):
                resolved[tier] = model_id
                break
        else:
            resolved[tier] = _TIER_DEFAULTS.get(tier, chain[-1])

    _TIER_DEFAULTS.update(resolved)

    summary = {
        "available_providers": available_providers,
        "unavailable_providers": unavailable_providers,
        "tier_defaults": dict(_TIER_DEFAULTS),
        "drift": drift.to_dict(),
    }

    logger.info(
        "Model probe complete: available=%s, unavailable=%s",
        available_providers,
        unavailable_providers,
    )
    for tier, model_id in sorted(_TIER_DEFAULTS.items()):
        logger.info("  Tier %d -> %s", tier, model_id)

    return summary


@dataclass(frozen=True)
class DriftReport:
    """Result of probe-time registry drift detection (ADR-040)."""

    quarantined: tuple[str, ...] = ()
    missing_pricing: tuple[str, ...] = ()
    checked_providers: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, list[str]]:
        """Serialize to a plain dict for the probe API response (additive)."""
        return {
            "quarantined": list(self.quarantined),
            "missing_pricing": list(self.missing_pricing),
            "checked_providers": list(self.checked_providers),
        }


def _registry_strict_enabled() -> bool:
    """Whether ``AGENTIC_REGISTRY_STRICT`` makes drift fatal (default off)."""
    return os.environ.get("AGENTIC_REGISTRY_STRICT", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _max_cost_lane_ceiling() -> Literal["local", "free", "paid"]:
    """Read ``AGENTIC_MAX_COST_LANE`` (delegates to the shared implementation).

    Thin re-export kept so existing call sites/tests importing this name
    from ``langchain.models`` keep working; the canonical implementation --
    shared with the native engine's ``ModelRouter`` / ``SmartModelRouter`` so
    a ceiling set once applies regardless of engine -- lives in
    :func:`agentic_v2.models.model_registry.max_cost_lane_ceiling`.
    """
    from ..models.model_registry import max_cost_lane_ceiling

    return max_cost_lane_ceiling()


def detect_registry_drift(
    *,
    strict: bool | None = None,
    cloud_listing: Sequence[CloudModelInfo] | None = None,
) -> DriftReport:
    """Diff the curated registry against live provider listings; quarantine retired ids.

    For every curated model whose provider returned a live listing, if its id is
    no longer in that listing the model is QUARANTINED (dropped from routing by
    both engines) and logged at WARNING. A provider that returned nothing (no key
    or a failed probe) is skipped entirely -- a missing listing means "unknown",
    never "everything retired". Newly discovered ids are never auto-promoted into
    a chain (curated-for-judgments; see ADR-040).

    ``cloud_listing`` is a pre-fetched :func:`discover_cloud_models` result (the
    probe route shares one sweep between this drift pass and the catalog merge);
    ``None`` means fetch here, so standalone callers keep their old behavior.

    Skipped in no-LLM mode (no network). When ``strict`` (or
    ``AGENTIC_REGISTRY_STRICT``) is set and any id is quarantined, raises
    :class:`agentic_v2.models.model_registry.RegistryDriftError` so a CI/probe
    job fails loudly on a retired pinned id instead of only warning.
    """
    from ..models import model_registry as registry
    from ..settings import is_agentic_no_llm_enabled

    if is_agentic_no_llm_enabled():
        registry.clear_quarantine()
        return DriftReport()

    reg = registry.load_registry()
    # Snapshot quarantine before the network call; re-read after and union both
    # so quarantines added by a concurrent probe during discovery are not lost.
    prior_snapshot = registry.quarantined_ids()
    live_source = discover_cloud_models() if cloud_listing is None else cloud_listing
    live_ids = {info.id for info in live_source}
    checked_providers = {registry.provider_for(mid) for mid in live_ids}
    # Union: any id quarantined by a concurrent probe during the network window.
    all_prior = prior_snapshot | registry.quarantined_ids()

    # Retired among providers we actually got a listing for this round.
    newly_retired = sorted(
        m.id
        for m in reg.models
        if m.provider in checked_providers and m.id not in live_ids
    )
    # Preserve prior quarantines for providers we could NOT list this round
    # (no key / network / schema failure). Only a successful listing that
    # contains the id again un-quarantines it -- an inconclusive probe must not
    # make a retired id routable.
    preserved = sorted(
        mid for mid in all_prior if registry.provider_for(mid) not in checked_providers
    )
    quarantined = sorted(set(newly_retired) | set(preserved))
    missing_pricing = [
        m.id for m in reg.models if m.price_in is None or m.price_out is None
    ]

    # Swap the quarantine set atomically AFTER discovery completes. The previous
    # quarantine stays in force during the (up to ~8s) network window, so a
    # concurrent request can never route through an empty set mid-probe.
    registry.set_quarantine(quarantined)

    for mid in newly_retired:
        logger.warning(
            "model %s is no longer listed by provider %s; quarantined "
            "(dropped from routing) -- update model_registry.yaml",
            mid,
            registry.provider_for(mid),
        )

    strict_mode = _registry_strict_enabled() if strict is None else strict
    if strict_mode and newly_retired:
        raise registry.RegistryDriftError(
            f"model registry drift: retired pinned id(s) {newly_retired}"
        )

    return DriftReport(
        quarantined=tuple(quarantined),
        missing_pricing=tuple(missing_pricing),
        checked_providers=tuple(sorted(checked_providers)),
    )


def _merge_ollama_models(
    models: list[dict[str, Any]],
    discovered: Sequence[OllamaModelInfo] | None = None,
) -> frozenset[str]:
    """Enrich/append live Ollama discovery into ``models`` in place.

    Models already in the catalog get marked available and enriched with
    cloud / capability / running metadata from the raw ``/api/tags`` +
    ``/api/ps`` payloads; models absent from every tier chain are
    appended at tier 0 so the console reflects everything currently
    runnable.

    Returns the tag names the local daemon listed during this one discovery pass
    (empty when it listed none or was unreachable), so price annotation can
    answer "is this undiscovered id served locally?" without a second
    ``/api/tags`` probe -- and without a second timeout against a dead daemon.
    """
    resolved = discover_ollama_models() if discovered is None else discovered
    local_names = frozenset(info.name for info in resolved if info.served_locally)
    by_id = {info.id: info for info in resolved}
    catalog_ids = {m["id"] for m in models}
    for model in models:
        info = by_id.get(model["id"])
        if info is not None:
            model["available"] = True
            model["cloud"] = info.cloud
            model["capabilities"] = list(info.capabilities)
            model["running"] = info.running
    for info in resolved:
        if info.id in catalog_ids:
            continue
        models.append(
            {
                "id": info.id,
                "provider": provider_prefix(info.id),
                "tier": 0,
                "available": True,
                "cloud": info.cloud,
                "capabilities": list(info.capabilities),
                "running": info.running,
            }
        )
    return local_names


def _enrich_local_model(model: dict[str, Any], info: LocalModelInfo) -> None:
    """Mark a catalog ``model`` available and copy LM Studio / ONNX metadata."""
    model["available"] = True
    if info.running:
        model["running"] = True
    if info.capabilities:
        model["capabilities"] = list(info.capabilities)


def _merge_local_models(
    models: list[dict[str, Any]],
    *,
    lmstudio_models: Sequence[LocalModelInfo] | None = None,
    onnx_models: Sequence[LocalModelInfo] | None = None,
) -> None:
    """Enrich/append LM Studio + ONNX discovery into ``models`` in place.

    LM Studio's native API supplies the full downloaded library plus
    running / vision metadata; ONNX supplies filesystem-scanned folders.
    Catalog entries that are discovered get enriched; the rest are
    appended at tier 0 (ADR-038).
    """
    resolved_lmstudio = (
        discover_lmstudio_models() if lmstudio_models is None else lmstudio_models
    )
    resolved_onnx = discover_onnx_models() if onnx_models is None else onnx_models
    local_infos = [*resolved_lmstudio, *resolved_onnx]
    local_by_id = {info.id: info for info in local_infos}
    for model in models:
        info = local_by_id.get(model["id"])
        if info is not None:
            _enrich_local_model(model, info)
    known_ids = {m["id"] for m in models}
    for info in local_infos:
        if info.id in known_ids:
            continue
        known_ids.add(info.id)
        entry: dict[str, Any] = {
            "id": info.id,
            "provider": provider_prefix(info.id),
            "tier": 0,
            "available": True,
        }
        if info.running:
            entry["running"] = True
        if info.capabilities:
            entry["capabilities"] = list(info.capabilities)
        models.append(entry)


def _merge_cloud_models(
    models: list[dict[str, Any]],
    cloud_listing: Sequence[CloudModelInfo] | None = None,
) -> Sequence[CloudModelInfo]:
    """Append live cloud-provider listings as tier-0 catalog entries.

    A listing that advertises capabilities (Mistral's) has them copied onto its
    row as ``capabilities``, like the Ollama and LM Studio rows; rows for
    providers that publish none carry no ``capabilities`` key.

    Skipped entirely in no-LLM mode: every tier routes to the placeholder
    there, so a live listing would mislead and cost network (it also keeps the
    ``AGENTIC_NO_LLM=1`` unit suite hermetic). Availability reflects the key
    env — OpenRouter's public catalog entries honestly show False without the
    key still required for inference.
    ``cloud_listing`` is the probe route's pre-fetched sweep (shared with the
    drift pass); ``None`` means fetch here. Returns the listing merged (empty in
    no-LLM mode) so the caller can read its published prices without a re-fetch.
    """
    from ..settings import is_agentic_no_llm_enabled

    if is_agentic_no_llm_enabled():
        return ()
    listing = discover_cloud_models() if cloud_listing is None else cloud_listing
    known_ids = {m["id"] for m in models}
    for info in listing:
        if info.id in known_ids:
            continue
        known_ids.add(info.id)
        entry: dict[str, Any] = {
            "id": info.id,
            "provider": provider_prefix(info.id),
            "tier": 0,
            "available": is_provider_available(provider_prefix(info.id)),
        }
        if info.capabilities:
            entry["capabilities"] = list(info.capabilities)
        models.append(entry)
    return listing


def enumerate_known_models(
    cloud_listing: Sequence[CloudModelInfo] | None = None,
    *,
    ollama_models: Sequence[OllamaModelInfo] | None = None,
    lmstudio_models: Sequence[LocalModelInfo] | None = None,
    onnx_models: Sequence[LocalModelInfo] | None = None,
) -> list[dict[str, Any]]:
    """Return every tier-chain model plus live-discovered local/cloud models.

    Each entry carries the model id, its provider prefix, the lowest tier the
    model appears in (``0`` for live-discovered models not in any chain), and
    whether that provider currently has credentials configured. Unlike
    :func:`probe_and_update_tier_defaults` (which returns one resolved default
    per tier), this surfaces the *full* catalog plus whatever the local Ollama /
    LM Studio servers, the ONNX cache, and (when keyed) the Ollama cloud expose
    right now, so the console shows everything currently runnable — not just the
    static fallback chains.

    Every entry also carries ``price_label`` (``local`` / ``free`` / ``paid`` /
    ``unknown``) and ``price_reason``; a missing price is ``unknown``, never
    free (see :mod:`agentic_v2.models.price_label`).
    """
    from ..settings import is_agentic_no_llm_enabled

    lowest_tier: dict[str, int] = {}
    for tier, chain in _TIER_FALLBACK_CHAINS.items():
        for model_id in chain:
            existing = lowest_tier.get(model_id)
            if existing is None or tier < existing:
                lowest_tier[model_id] = tier

    models: list[dict[str, Any]] = [
        {
            "id": model_id,
            "provider": provider_prefix(model_id),
            "tier": tier,
            "available": is_model_available(model_id),
        }
        for model_id, tier in lowest_tier.items()
    ]

    no_llm = is_agentic_no_llm_enabled()
    resolved_ollama: Sequence[OllamaModelInfo] = (
        () if ollama_models is None else ollama_models
    )
    resolved_lmstudio: Sequence[LocalModelInfo] = (
        () if lmstudio_models is None else lmstudio_models
    )
    resolved_onnx: Sequence[LocalModelInfo] = () if onnx_models is None else onnx_models
    resolved_cloud: Sequence[CloudModelInfo] | None = () if no_llm else cloud_listing

    pending: dict[str, Callable[[], Sequence[Any]]] = {}
    if ollama_models is None:
        pending["ollama"] = discover_ollama_models
    if lmstudio_models is None:
        pending["lmstudio"] = discover_lmstudio_models
    if onnx_models is None:
        pending["onnx"] = discover_onnx_models
    if not no_llm and cloud_listing is None:
        pending["cloud"] = discover_cloud_models

    if pending:
        results: dict[str, Sequence[Any]] = {}
        with ThreadPoolExecutor(max_workers=len(pending)) as executor:
            futures = {name: executor.submit(probe) for name, probe in pending.items()}
            for name, future in futures.items():
                try:
                    results[name] = future.result()
                except Exception as exc:  # defensive — probes are best-effort
                    logger.debug(
                        "Model discovery probe %s failed: %s",
                        name,
                        exc,
                        exc_info=True,
                    )
                    results[name] = ()
        if "ollama" in results:
            resolved_ollama = results["ollama"]
        if "lmstudio" in results:
            resolved_lmstudio = results["lmstudio"]
        if "onnx" in results:
            resolved_onnx = results["onnx"]
        if "cloud" in results:
            resolved_cloud = results["cloud"]

    local_ollama_names = _merge_ollama_models(models, discovered=resolved_ollama)
    _merge_local_models(
        models,
        lmstudio_models=resolved_lmstudio,
        onnx_models=resolved_onnx,
    )
    listing = _merge_cloud_models(models, resolved_cloud)

    models = annotate_price_labels(models, listing, local_ollama_names)
    models.sort(key=lambda m: (m["tier"], str(m["provider"]), str(m["id"])))
    return models


def _make_env_health_checker(
    availability: dict[str, bool],
) -> Callable[[str], bool]:
    """Build a router health-checker closing over the probed availability map.

    The returned callable resolves a model ID to its provider prefix and reports
    availability from ``availability``, falling back to a live env-var probe for
    providers not present in the map.
    """

    def _env_health_checker(model_id: str) -> bool:
        p = provider_prefix(model_id)
        return availability.get(p, is_provider_available(p))

    return _env_health_checker


def _iter_default_chain_models(
    model_tier_enum: type[ModelTier],
    default_chains: dict[ModelTier, FallbackChain],
) -> Iterator[str]:
    """Yield every model ID in the default chains, skipping the no-LLM tier.

    Iterates tiers in enum order and each chain in priority order so the
    yield sequence matches the original nested-loop traversal.
    """
    for tier_enum in model_tier_enum:
        if tier_enum == model_tier_enum.TIER_0:
            continue
        chain = default_chains.get(tier_enum)
        if chain:
            yield from chain


def _premark_unavailable_models(
    router: ModelRouter,
    availability: dict[str, bool],
    model_tier_enum: type[ModelTier],
    default_chains: dict[ModelTier, FallbackChain],
) -> None:
    """Mark every default-chain model from an unavailable provider as unavailable.

    Lets the native router skip providers with no configured credentials
    instead of probing them at request time.
    """
    for provider, available in availability.items():
        if available:
            continue
        for model in _iter_default_chain_models(model_tier_enum, default_chains):
            if provider_prefix(model) == provider:
                router.mark_unavailable(model)


def _configure_native_router(availability: dict[str, bool]) -> None:
    """Set a health-checker on the native ModelRouter so it skips unavailable
    providers."""
    try:
        from ..models.router import get_router
    except ImportError:
        return

    router = get_router()
    router.set_health_checker(_make_env_health_checker(availability))

    # Pre-mark unavailable models so the router doesn't try them
    try:
        from ..models.router import DEFAULT_CHAINS, ModelTier
    except ImportError:
        return

    _premark_unavailable_models(router, availability, ModelTier, DEFAULT_CHAINS)

    logger.debug("Native ModelRouter configured with env-var health checker")


# ---------------------------------------------------------------------------
# Provider dispatch
# ---------------------------------------------------------------------------


# Prefix -> builder dispatch table. Each builder receives the model name
# (model_id with the prefix stripped) and the temperature.  Order matters
# only for documentation; matching strips the leading ``prefix``.
_PREFIX_BUILDERS: tuple[tuple[str, Any], ...] = (
    ("gh:", build_github_model),
    ("ollama:", build_ollama_model),
    ("openai:", build_openai_model),
    ("nvidia:", build_nvidia_model),
    ("openrouter:", build_openrouter_model),
    ("digitalocean:", build_digitalocean_model),
    ("mistral:", build_mistral_model),
    ("anthropic:", build_anthropic_model),
    ("claude:", build_anthropic_model),
    ("gemini:", build_gemini_model),
    # "azure-foundry:" MUST precede "azure:" for the same startswith() reason
    # as "local-api:" below.
    ("azure-foundry:", build_azure_foundry_model),
    ("azure:", build_azure_model),
    ("notebooklm:", build_notebooklm_model),
    # "local-api:" MUST precede "local:" — startswith() matches the first entry,
    # and "local:" is a prefix of "local-api:", so the longer prefix must win.
    ("local-api:", build_local_api_model),
    ("local:", build_local_onnx_model),
    ("lmstudio:", build_lmstudio_model),
    ("onnx:", build_onnx_model),
)

# Prefixes that are recognized provider namespaces.  A bare name that does not
# start with any of these is treated as an Ollama local model.
_KNOWN_PREFIXES: tuple[str, ...] = (
    "openai:",
    "nvidia:",
    "openrouter:",
    "digitalocean:",
    "mistral:",
    "azure:",
    "azure-foundry:",
    "local:",
    "windows-ai:",
    "anthropic:",
    "claude:",
    "gemini:",
    "notebooklm:",
    "lmstudio:",
    "local-api:",
    "onnx:",
)


def _build_model_by_prefix(model_id: str, temperature: float) -> Any | None:
    """Dispatch a prefixed model ID to its builder, or return None if unmatched."""
    if model_id == "notebooklm":
        return build_notebooklm_model("", temperature)

    for prefix, builder in _PREFIX_BUILDERS:
        if model_id.startswith(prefix):
            return builder(model_id[len(prefix) :], temperature)

    # Bare name without prefix -- treat as Ollama local model
    if not any(model_id.startswith(p) for p in _KNOWN_PREFIXES):
        return build_ollama_model(model_id, temperature)

    return None


def get_chat_model(model_id: str, temperature: float = 0.0) -> Any:
    """Resolve a model ID string to a LangChain ``BaseChatModel`` instance.

    Parameters
    ----------
    model_id:
        A prefixed model ID such as ``gh:openai/gpt-4o`` or
        ``ollama:qwen2.5-coder``.
    temperature:
        Sampling temperature passed to the model.

    Returns
    -------
    A LangChain ``BaseChatModel`` instance.

    Raises
    ------
    ValueError
        If the provider prefix is not supported.
    ImportError
        If the required LangChain integration package is not installed.
    """
    model_id = (model_id or "").strip()
    if not model_id:
        raise ValueError("Model ID must be a non-empty string.")

    from ..settings import is_agentic_no_llm_enabled

    if is_agentic_no_llm_enabled():
        return build_placeholder_model(temperature)

    model = _build_model_by_prefix(model_id, temperature)
    if model is not None:
        return model

    supported = ", ".join(prefix for prefix, _ in _PREFIX_BUILDERS)
    raise ValueError(
        f"Unsupported model provider in '{model_id}'. Supported prefixes: {supported}."
    )


def get_model_for_tier(
    tier: int,
    model_override: str | None = None,
    *,
    temperature: float = 0.0,
) -> Any:
    """Return a chat model for the given agent tier.

    Resolution order:
    1. ``model_override`` argument
    2. Env var ``AGENTIC_MODEL_TIER_{tier}``
    3. UI settings tier override (``agentic_v2.ui_settings``)
    4. Tier default from ``_TIER_DEFAULTS`` (set by probe)
    5. Walk the fallback chain trying each available provider
    """
    chain = get_model_candidates_for_tier(
        tier,
        model_override,
        include_unavailable=False,
    )
    last_err: Exception | None = None
    for model_id in chain:
        try:
            return get_chat_model(model_id, temperature)
        except (ValueError, ImportError) as exc:
            last_err = exc
            logger.debug("Fallback %s failed: %s", model_id, exc)
            continue

    raise ValueError(
        f"No available model for tier {tier}. Checked: {chain}. Last error: {last_err}"
    )


# Sampling params that can be applied post-construction. Field names differ by
# provider integration, so each logical param maps to candidate field names in
# priority order (e.g. ChatOllama exposes ``num_predict``, not ``max_tokens``).
_PARAM_FIELD_CANDIDATES: dict[str, tuple[str, ...]] = {
    "top_p": ("top_p",),
    "max_tokens": ("max_tokens", "max_completion_tokens", "num_predict"),
}


def _rejects_sampling(model: Any) -> bool:
    """Whether *model* is a Claude or OpenAI model that rejects sampling params."""
    llm_type = getattr(model, "_llm_type", "")
    if llm_type == "anthropic-chat":
        return not claude_accepts_sampling(model.model)
    if llm_type == "openai-chat":
        return "temperature" not in openai_chat_settings(
            model.model_name, {"temperature": 0.0}
        )
    return False


def apply_model_params(model: Any, params: dict[str, Any] | None) -> Any:
    """Return a copy of *model* with supported sampling params applied.

    Works generically across LangChain chat-model integrations: a param is
    applied only when the model class declares a matching Pydantic field, so
    unsupported params are skipped silently (e.g. the no-LLM placeholder).
    Sampling params are also skipped for the Claude and OpenAI models that
    reject them.
    """
    if not params:
        return model
    fields = getattr(type(model), "model_fields", None)
    if not fields:
        return model
    skip_sampling = _rejects_sampling(model)
    updates: dict[str, Any] = {}
    for param, value in params.items():
        if value is None or (skip_sampling and param in SAMPLING_PARAMS):
            continue
        for candidate in _PARAM_FIELD_CANDIDATES.get(param, (param,)):
            if candidate in fields:
                updates[candidate] = value
                break
    if not updates:
        return model
    return model.model_copy(update=updates)


def get_model_candidates_for_tier(
    tier: int,
    model_override: str | None = None,
    *,
    include_unavailable: bool = False,
    max_cost_lane: Literal["local", "free", "paid"] | None = None,
) -> list[str]:
    """Return ordered candidate model IDs for a tier, including fallbacks.

    Resolution order:
    1. Per-step ``model_override`` (resolved, supports ``env:VAR|fallback``)
    2. Env var ``AGENTIC_MODEL_TIER_{tier}``
    3. UI settings tier override (``agentic_v2.ui_settings``, set via the
       settings API / web UI)
    4. Probed tier default from ``_TIER_DEFAULTS``
    5. Tier fallback chain from ``_TIER_FALLBACK_CHAINS``, which ends in the
       tier's local tail; nothing is appended after it

    A cost-lane ceiling is then enforced (unless ``include_unavailable``):
    ``max_cost_lane`` when given, otherwise ``AGENTIC_MAX_COST_LANE``
    (default ``"paid"``, i.e. no filtering -- unchanged behavior). The
    ceiling drops candidates above it -- pinned entries included, so an
    explicit ``model_override`` cannot bypass it -- and raises
    :class:`agentic_v2.models.model_registry.CostLaneCeilingExceededError`
    if that empties an otherwise non-empty list, rather than silently
    returning nothing or falling through unfiltered (ARP-IMPROVEMENTS F1).
    """
    pinned: list[str] = []

    if model_override:
        resolved = resolve_model_override(model_override)
        if resolved:  # an optional ``env:VAR|`` override that is unset
            pinned.append(resolved)

    env_key = f"AGENTIC_MODEL_TIER_{tier}"
    env_val = (os.environ.get(env_key) or "").strip()
    if env_val:
        pinned.append(env_val)

    try:
        from ..ui_settings import tier_override_models

        pinned.extend(tier_override_models(tier))
    except Exception as exc:  # settings store must never break routing
        logger.debug("UI settings tier override unavailable: %s", exc)

    default_id = _TIER_DEFAULTS.get(tier, _TIER_DEFAULTS.get(2, _ultimate_fallback()))
    # Seeded from the chain, not chosen by the user, so it needs its key too.
    if default_id and (include_unavailable or not lacks_ollama_cloud_key(default_id)):
        pinned.append(default_id)

    fallback = list(_TIER_FALLBACK_CHAINS.get(tier, _TIER_FALLBACK_CHAINS.get(2, [])))

    ordered_pinned = dedupe_keep_order(pinned)
    ordered_fallback = dedupe_keep_order(fallback)
    if include_unavailable:
        return dedupe_keep_order(ordered_pinned + ordered_fallback)

    # Drop ids quarantined by drift detection (retired at provider; ADR-040).
    from ..models.model_registry import (
        apply_cost_lane_ceiling,
        is_quarantined,
    )

    ordered_pinned = [m for m in ordered_pinned if not is_quarantined(m)]
    filtered_fallback = [
        m for m in ordered_fallback if is_model_available(m) and not is_quarantined(m)
    ]
    candidates = dedupe_keep_order(ordered_pinned + filtered_fallback)

    # Filters pinned entries too -- an explicit model_override must not be
    # able to bypass the ceiling it exists to enforce.
    return apply_cost_lane_ceiling(
        candidates, ceiling=max_cost_lane, context=f"tier {tier}"
    )


# ---------------------------------------------------------------------------
# Re-exports for backward compatibility
# ---------------------------------------------------------------------------

__all__ = [
    # core dispatch
    "get_chat_model",
    "get_model_for_tier",
    "get_model_candidates_for_tier",
    # probe helpers
    "probe_available_providers",
    "probe_and_update_tier_defaults",
    "enumerate_known_models",
    "discover_ollama_models",
    # re-exported from model_builders
    "build_github_model",
    "build_openai_model",
    "build_nvidia_model",
    "build_openrouter_model",
    "build_digitalocean_model",
    "build_mistral_model",
    "build_anthropic_model",
    "build_azure_model",
    "build_azure_foundry_model",
    "build_gemini_model",
    "build_notebooklm_model",
    "build_ollama_model",
    "build_lmstudio_model",
    "build_local_api_model",
    "build_local_onnx_model",
    "build_onnx_model",
    "_resolve_notebooklm_model_name",
    # re-exported from model_utils
    "is_retryable_model_error",
    "provider_prefix",
    "is_provider_available",
    "dedupe_keep_order",
    "resolve_model_override",
    "PROVIDER_ENV_KEYS",
]
