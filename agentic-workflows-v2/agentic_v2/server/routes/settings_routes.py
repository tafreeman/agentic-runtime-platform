"""Runtime settings routes: provider endpoints and model tier configuration.

* ``GET/PUT /api/settings/providers`` -- user-managed provider endpoint
  entries (OpenAI, Anthropic, GitHub Models, Ollama, Foundry Local, custom
  OpenAI-compatible endpoints). Secrets are referenced by environment
  variable name only; the credential itself is never accepted or returned.
* ``GET/PUT /api/settings/tiers`` -- model tier reranking overrides and
  model capability tags, layered over ``model_registry.yaml``.

State persists in the JSON store managed by :mod:`agentic_v2.ui_settings`.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import time
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime
from functools import wraps
from typing import Any, ParamSpec, TypeVar, get_args
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import ValidationError

from ...security.url_guard import pin_request_target, validate_url_pinned
from ...ui_settings import (
    KNOWN_MODEL_CAPABILITIES,
    ModelPack,
    ModelPackRef,
    ProviderConfig,
    ProviderType,
    UiSettings,
    api_key_env_binding_error,
    get_model_pack,
    is_valid_api_key_env,
    latest_model_pack,
    load_ui_settings,
    save_ui_settings,
)
from ...workflows.run_logger import RunLogger
from ..io_pool import run_blocking_io
from ..models_settings import (
    ModelPackCreateRequest,
    ModelPackDependenciesResponse,
    ModelPackDuplicateRequest,
    ModelPackExportResponse,
    ModelPackImportRequest,
    ModelPackListResponse,
    ModelPackUpdateRequest,
    ModelPackValidationResponse,
    ProviderProbeResponse,
    ProviderSettingsResponse,
    ProviderSettingsUpdateRequest,
    TierChainModel,
    TierModelInfo,
    TierSettingsResponse,
    TierSettingsUpdateRequest,
)
from ..pack_validation import validate_pack_issues

logger = logging.getLogger(__name__)
router = APIRouter(tags=["settings"])
run_logger = RunLogger()

_P = ParamSpec("_P")
_R = TypeVar("_R")
_settings_write_lock = asyncio.Lock()


def _one_write_at_a_time(
    handler: Callable[_P, Awaitable[_R]],
) -> Callable[_P, Coroutine[Any, Any, _R]]:
    """Run settings changes one by one.

    Each handler loads the whole store, changes one part and saves it all. Both
    steps await, so two changes at once would otherwise drop the first one.
    """

    @wraps(handler)
    async def locked(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        async with _settings_write_lock:
            return await handler(*args, **kwargs)

    return locked


#: 422 detail for a credential-shaped ``api_key_env`` (write-side hardening;
#: reads stay lenient via the load-time sanitizer in ``agentic_v2.ui_settings``).
_API_KEY_ENV_DETAIL = (
    "api_key_env must be an environment variable NAME "
    "(e.g. OLLAMA_API_KEY), never the credential itself"
)


def _env_configured_providers() -> list[str]:
    """Providers currently usable through environment credentials."""
    from ...models.model_utils import PROVIDER_ENV_KEYS, is_provider_available

    return sorted(
        provider for provider in PROVIDER_ENV_KEYS if is_provider_available(provider)
    )


@router.get("/settings/providers", response_model=ProviderSettingsResponse)
async def get_provider_settings() -> ProviderSettingsResponse:
    """Return user-configured provider endpoints and known provider types."""
    settings = await run_blocking_io(load_ui_settings)
    return ProviderSettingsResponse(
        providers=settings.providers,
        provider_types=list(get_args(ProviderType)),
        env_configured_providers=_env_configured_providers(),
    )


@router.put(
    "/settings/providers",
    response_model=ProviderSettingsResponse,
    responses={
        422: {"description": "Invalid provider configuration"},
        503: {"description": "Settings store is not writable"},
    },
)
@_one_write_at_a_time
async def put_provider_settings(
    request: ProviderSettingsUpdateRequest,
) -> ProviderSettingsResponse:
    """Replace the provider endpoint list.

    Writes are strict about ``api_key_env``: it must be an environment
    variable NAME, so a raw credential pasted into the field is rejected
    before it can be persisted (and later echoed) by the settings store.
    """
    for provider in request.providers:
        if provider.api_key_env is not None and not is_valid_api_key_env(
            provider.api_key_env
        ):
            raise HTTPException(status_code=422, detail=_API_KEY_ENV_DETAIL)
        binding_error = api_key_env_binding_error(provider)
        if binding_error is not None:
            raise HTTPException(status_code=422, detail=binding_error)
    current = await run_blocking_io(load_ui_settings)
    try:
        updated = UiSettings(
            version=current.version,
            providers=request.providers,
            tier_overrides=current.tier_overrides,
            model_capabilities=current.model_capabilities,
            model_packs=current.model_packs,
            active_model_pack=current.active_model_pack,
            workflow_model_packs=current.workflow_model_packs,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await run_blocking_io(_save_or_503, updated)
    return ProviderSettingsResponse(
        providers=updated.providers,
        provider_types=list(get_args(ProviderType)),
        env_configured_providers=_env_configured_providers(),
    )


def _is_ip_literal_host(url: str) -> bool:
    """Return True when ``url``'s host is an IP address, not a DNS name."""
    try:
        ipaddress.ip_address(urlparse(url).hostname or "")
    except ValueError:
        return False
    return True


def _provider_probe_endpoint(provider: ProviderConfig) -> str | None:
    """Return the safe discovery endpoint for a configured provider."""
    if not provider.base_url:
        return None
    suffix = "api/tags" if provider.type == "ollama" else "models"
    return urljoin(f"{provider.base_url}/", suffix)


def _provider_error_category(exc: Exception) -> tuple[str, str]:
    """Classify connection failures without exposing credentials or payloads."""
    if isinstance(exc, httpx.TimeoutException):
        return "timeout", "The provider did not respond before the probe timeout."
    if isinstance(exc, httpx.ConnectError):
        return "connection", "The provider endpoint could not be reached."
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in {401, 403}:
            return "authentication", "The provider rejected its configured credential."
        if status == 404:
            return "endpoint", "The provider discovery endpoint was not found."
        return "provider", f"The provider returned HTTP {status}."
    return "unknown", "The provider probe failed."


def _probe_builtin_provider(provider_type: str) -> tuple[bool, int]:
    """Probe one built-in provider without touching unrelated providers.

    Returns ``(available, discovered_model_count)`` using only the matching
    cloud or local discovery helper. Respects ``no_llm_mode`` for cloud
    providers and never exposes credentials.
    """
    from ...models.cloud_discovery import discover_cloud_provider_models
    from ...models.foundry_local_discovery import discover_foundry_local_models
    from ...models.local_discovery import (
        discover_lmstudio_models,
        discover_onnx_models,
    )
    from ...models.model_utils import PROVIDER_ENV_KEYS, is_provider_available
    from ...models.ollama_discovery import discover_ollama_models
    from ...settings import is_agentic_no_llm_enabled

    provider_name = "gh" if provider_type == "gh" else provider_type
    if provider_name == "ollama":
        return True, len(discover_ollama_models())
    if provider_name == "lmstudio":
        return True, len(discover_lmstudio_models())
    if provider_name == "onnx":
        return True, len(discover_onnx_models())
    if provider_name == "foundry_local":
        discovered_foundry = discover_foundry_local_models()
        return bool(discovered_foundry), len(discovered_foundry)

    available = provider_name in PROVIDER_ENV_KEYS and is_provider_available(
        provider_name
    )
    if not available or is_agentic_no_llm_enabled():
        return available, 0
    return available, len(discover_cloud_provider_models(provider_name))


@router.post(
    "/settings/providers/{provider_id}/probe",
    response_model=ProviderProbeResponse,
    responses={404: {"description": "Provider not found"}},
)
async def probe_provider(provider_id: str) -> ProviderProbeResponse:
    """Test one saved provider without accepting or returning a raw secret."""
    settings = await run_blocking_io(load_ui_settings)
    provider = next(
        (item for item in settings.providers if item.id == provider_id), None
    )
    if provider is None:
        raise HTTPException(status_code=404, detail="Provider not found")

    started = time.perf_counter()
    checked_at = datetime.now(UTC)
    endpoint = _provider_probe_endpoint(provider)
    if endpoint is None:
        # Built-in providers without a custom base_url run a targeted probe for
        # just this provider instead of sweeping all cloud and local backends.
        try:
            available, discovered_count = await asyncio.to_thread(
                _probe_builtin_provider, provider.type
            )
            return ProviderProbeResponse(
                provider_id=provider.id,
                status="available" if available else "unavailable",
                checked_at=checked_at,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                discovered_model_count=discovered_count,
                error_category=None if available else "configuration",
                detail=(
                    "Provider responded to the runtime probe."
                    if available
                    else "The provider is saved but its deployment credential is unavailable."
                ),
            )
        except HTTPException as exc:
            return ProviderProbeResponse(
                provider_id=provider.id,
                status="error",
                checked_at=checked_at,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                error_category="runtime_probe",
                detail=str(exc.detail),
            )
        except Exception as exc:
            logger.exception(
                "Targeted provider probe failed for %s: %s", provider.id, exc
            )
            return ProviderProbeResponse(
                provider_id=provider.id,
                status="error",
                checked_at=checked_at,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                error_category="runtime_probe",
                detail="The provider probe failed.",
            )

    # A store written before the binding rule may still pair a server
    # credential with a custom endpoint: refuse to probe rather than send it.
    binding_error = api_key_env_binding_error(provider)
    if binding_error is not None:
        return ProviderProbeResponse(
            provider_id=provider.id,
            status="error",
            checked_at=checked_at,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            error_category="configuration",
            detail=binding_error,
        )

    # Shared SSRF guard (same policy module as the HTTP tools). Private/LAN
    # endpoints are a legitimate feature here (local Ollama, LM Studio), so
    # the private-IP block is opted out — but cloud metadata endpoints stay
    # always-blocked. Checked before the credential header is built so a
    # blocked URL never sees the bearer token and never leaves the process.
    # The request then dials the address the guard checked: a second DNS
    # lookup by the client could be answered with a metadata address.
    guard_error, pinned_ip = await asyncio.to_thread(
        validate_url_pinned, endpoint, block_private=False
    )
    if guard_error is not None:
        return ProviderProbeResponse(
            provider_id=provider.id,
            status="error",
            checked_at=checked_at,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            error_category="connection",
            detail=guard_error,
        )

    # No pin for a host name means the guard's lookup failed. Letting the
    # client resolve the name itself would reopen the rebinding window, so
    # only an IP-literal host may go ahead unpinned.
    if pinned_ip is None and not _is_ip_literal_host(endpoint):
        return ProviderProbeResponse(
            provider_id=provider.id,
            status="error",
            checked_at=checked_at,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            error_category="connection",
            detail="Could not resolve the provider host.",
        )

    request_url, host_header, extensions = pin_request_target(endpoint, pinned_ip)
    headers: dict[str, str] = {}
    if host_header is not None:
        headers["Host"] = host_header
    if provider.api_key_env:
        credential = os.environ.get(provider.api_key_env)
        if credential:
            headers["Authorization"] = f"Bearer {credential}"
    try:
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
            response = await client.get(
                request_url, headers=headers, extensions=extensions
            )
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict):
            # Same outcome as a body that is not JSON at all.
            raise ValueError("provider discovery reply is not a JSON object")
        entries = payload.get("models", payload.get("data", []))
        discovered_count = len(entries) if isinstance(entries, list) else 0
        return ProviderProbeResponse(
            provider_id=provider.id,
            status="available",
            checked_at=checked_at,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            discovered_model_count=discovered_count,
            detail="Provider discovery endpoint responded successfully.",
        )
    except (httpx.HTTPError, ValueError) as exc:
        category, detail = _provider_error_category(exc)
        return ProviderProbeResponse(
            provider_id=provider.id,
            status="error",
            checked_at=checked_at,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            error_category=category,
            detail=detail,
        )


def _tier_settings_response(settings: UiSettings) -> TierSettingsResponse:
    """Assemble the tier configuration view from registry + overrides."""
    from ...models.model_registry import load_registry

    registry = load_registry()
    tiers: list[TierChainModel] = []
    for tier in range(6):
        default_chain = list(registry.tiers.get(tier, ()))
        override = list(settings.tier_overrides.get(tier, []))
        effective = override + [m for m in default_chain if m not in override]
        tiers.append(
            TierChainModel(
                tier=tier,
                default_chain=default_chain,
                override=override,
                effective=effective,
            )
        )

    models: list[TierModelInfo] = []
    registry_ids: set[str] = set()
    for model in registry.models:
        registry_ids.add(model.id)
        override_caps = settings.model_capabilities.get(model.id)
        models.append(
            TierModelInfo(
                id=model.id,
                provider=model.provider,
                capabilities=(
                    list(override_caps)
                    if override_caps is not None
                    else [model.capability]
                ),
                capability_overridden=override_caps is not None,
            )
        )
    # Validation also accepts global overrides for models discovered only by a
    # provider probe. Expose those overrides so the pack builder can distinguish
    # them from provider-reported tags that validation does not use.
    for model_id, capabilities in sorted(settings.model_capabilities.items()):
        if model_id not in registry_ids:
            models.append(
                TierModelInfo(
                    id=model_id,
                    provider=model_id.partition(":")[0],
                    capabilities=list(capabilities),
                    capability_overridden=True,
                )
            )

    return TierSettingsResponse(
        tiers=tiers,
        models=models,
        known_capabilities=list(KNOWN_MODEL_CAPABILITIES),
    )


@router.get("/settings/tiers", response_model=TierSettingsResponse)
async def get_tier_settings() -> TierSettingsResponse:
    """Return tier rankings, model capability tags, and override state."""
    settings = await run_blocking_io(load_ui_settings)
    return _tier_settings_response(settings)


@router.put(
    "/settings/tiers",
    response_model=TierSettingsResponse,
    responses={
        422: {"description": "Invalid tier configuration"},
        503: {"description": "Settings store is not writable"},
    },
)
@_one_write_at_a_time
async def put_tier_settings(request: TierSettingsUpdateRequest) -> TierSettingsResponse:
    """Update tier reranking overrides and capability tags.

    Semantics are merge-per-key: only tiers/models present in the request
    change; an empty list clears that tier's or model's override.
    """
    current = await run_blocking_io(load_ui_settings)
    tier_overrides = dict(current.tier_overrides)
    for tier, chain in request.tier_overrides.items():
        cleaned = [m.strip() for m in chain if m.strip()]
        if cleaned:
            tier_overrides[tier] = cleaned
        else:
            tier_overrides.pop(tier, None)

    known_capabilities = set(KNOWN_MODEL_CAPABILITIES)
    model_capabilities = dict(current.model_capabilities)
    for model_id, capabilities in request.model_capabilities.items():
        cleaned = [c.strip() for c in capabilities if c.strip()]
        unknown = sorted(set(cleaned) - known_capabilities)
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Unknown capabilities for {model_id!r}: {unknown}. "
                    f"Known: {sorted(known_capabilities)}."
                ),
            )
        if cleaned:
            model_capabilities[model_id] = cleaned
        else:
            model_capabilities.pop(model_id, None)

    try:
        updated = UiSettings(
            version=current.version,
            providers=current.providers,
            tier_overrides=tier_overrides,
            model_capabilities=model_capabilities,
            model_packs=current.model_packs,
            active_model_pack=current.active_model_pack,
            workflow_model_packs=current.workflow_model_packs,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await run_blocking_io(_save_or_503, updated)
    return _tier_settings_response(updated)


def _pack_ref(pack: ModelPack) -> ModelPackRef:
    return ModelPackRef(id=pack.id, version=pack.version)


def _pack_list_response(settings: UiSettings) -> ModelPackListResponse:
    return ModelPackListResponse(
        packs=sorted(settings.model_packs, key=lambda item: (item.name, -item.version)),
        active=settings.active_model_pack,
        workflow_bindings=settings.workflow_model_packs,
    )


def _require_pack(ref: ModelPackRef, settings: UiSettings) -> ModelPack:
    pack = get_model_pack(ref, settings)
    if pack is None:
        raise HTTPException(
            status_code=404,
            detail=f"Model pack {ref.id!r} version {ref.version} was not found.",
        )
    return pack


def _derived_tier_chains(source: str, settings: UiSettings) -> dict[int, list[str]]:
    if source not in {"effective", "defaults"}:
        return {}
    tiers = _tier_settings_response(settings).tiers
    return {
        tier.tier: list(tier.effective if source == "effective" else tier.default_chain)
        for tier in tiers
        if (tier.effective if source == "effective" else tier.default_chain)
    }


def _validate_pack(
    pack: ModelPack, settings: UiSettings
) -> ModelPackValidationResponse:
    available = set(_env_configured_providers())
    available.update(
        provider.type for provider in settings.providers if provider.enabled
    )
    issues = validate_pack_issues(pack, settings, available_providers=available)
    return ModelPackValidationResponse(
        ref=_pack_ref(pack),
        valid=not any(issue.severity == "error" for issue in issues),
        issues=issues,
        candidate_chains=pack.tier_chains,
    )


@router.get("/settings/model-packs", response_model=ModelPackListResponse)
async def list_model_packs() -> ModelPackListResponse:
    """List every immutable model-pack version and current bindings."""
    settings = await run_blocking_io(load_ui_settings)
    return _pack_list_response(settings)


@router.post(
    "/settings/model-packs",
    response_model=ModelPack,
    status_code=201,
    responses={409: {"description": "Pack ID already exists"}},
)
@_one_write_at_a_time
async def create_model_pack(request: ModelPackCreateRequest) -> ModelPack:
    """Create a pack from explicit chains, effective routing, or defaults."""
    settings = await run_blocking_io(load_ui_settings)
    if latest_model_pack(request.id, settings) is not None:
        raise HTTPException(status_code=409, detail="Model pack ID already exists")
    chains = request.tier_chains or _derived_tier_chains(request.source, settings)
    allowed = request.allowed_providers or sorted(
        {
            model.split(":", 1)[0]
            for chain in chains.values()
            for model in chain
            if ":" in model
        }
    )
    try:
        pack = ModelPack(
            id=request.id,
            name=request.name,
            description=request.description,
            version=1,
            tier_chains=chains,
            allowed_providers=allowed,
            capability_requirements=request.capability_requirements,
            model_capabilities=request.model_capabilities,
            judge_model=request.judge_model,
            source=request.source,
        )
        updated = _updated(settings, model_packs=[*settings.model_packs, pack])
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await run_blocking_io(_save_or_503, updated)
    return pack


@router.put(
    "/settings/model-packs/{pack_id}",
    response_model=ModelPack,
    responses={404: {"description": "Pack not found"}},
)
@_one_write_at_a_time
async def version_model_pack(
    pack_id: str, request: ModelPackUpdateRequest
) -> ModelPack:
    """Append a new immutable version, inheriting omitted values."""
    settings = await run_blocking_io(load_ui_settings)
    previous = latest_model_pack(pack_id, settings)
    if previous is None:
        raise HTTPException(status_code=404, detail="Model pack not found")
    now = datetime.now(UTC)
    values = request.model_dump(exclude_unset=True)
    try:
        edited = previous.model_copy(
            update={
                **values,
                "version": previous.version + 1,
                "updated_at": now,
                "archived": False,
                "source": "explicit",
            }
        )
        pack: ModelPack = ModelPack.model_validate(edited.model_dump())
        updated = _updated(settings, model_packs=[*settings.model_packs, pack])
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await run_blocking_io(_save_or_503, updated)
    return pack


@router.post(
    "/settings/model-packs/{pack_id}/duplicate",
    response_model=ModelPack,
    status_code=201,
)
@_one_write_at_a_time
async def duplicate_model_pack(
    pack_id: str, request: ModelPackDuplicateRequest
) -> ModelPack:
    settings = await run_blocking_io(load_ui_settings)
    if request.source.id != pack_id:
        raise HTTPException(
            status_code=422, detail="Source pack ID does not match path"
        )
    source = _require_pack(request.source, settings)
    if latest_model_pack(request.new_id, settings) is not None:
        raise HTTPException(status_code=409, detail="Model pack ID already exists")
    now = datetime.now(UTC)
    duplicate: ModelPack = ModelPack.model_validate(
        {
            **source.model_dump(),
            "id": request.new_id,
            "name": request.name,
            "description": request.description or source.description,
            "version": 1,
            "created_at": now,
            "updated_at": now,
            "archived": False,
            "source": "duplicate",
        }
    )
    updated = _updated(settings, model_packs=[*settings.model_packs, duplicate])
    await run_blocking_io(_save_or_503, updated)
    return duplicate


@router.post(
    "/settings/model-packs/{pack_id}/validate",
    response_model=ModelPackValidationResponse,
)
async def validate_model_pack(
    pack_id: str, version: int = Query(..., ge=1)
) -> ModelPackValidationResponse:
    settings = await run_blocking_io(load_ui_settings)
    pack = _require_pack(ModelPackRef(id=pack_id, version=version), settings)
    return _validate_pack(pack, settings)


@router.post(
    "/settings/model-packs/{pack_id}/activate",
    response_model=ModelPackListResponse,
)
@_one_write_at_a_time
async def activate_model_pack(
    pack_id: str, version: int = Query(..., ge=1)
) -> ModelPackListResponse:
    settings = await run_blocking_io(load_ui_settings)
    ref = ModelPackRef(id=pack_id, version=version)
    pack = _require_pack(ref, settings)
    validation = _validate_pack(pack, settings)
    if pack.archived or not validation.valid:
        raise HTTPException(
            status_code=409, detail="Only a valid, active pack can be activated"
        )
    updated = _updated(settings, active_model_pack=ref.model_dump())
    await run_blocking_io(_save_or_503, updated)
    return _pack_list_response(updated)


@router.delete(
    "/settings/model-packs/active",
    response_model=ModelPackListResponse,
)
@_one_write_at_a_time
async def deactivate_model_pack() -> ModelPackListResponse:
    """Clear the global model-pack activation, restoring default routing.

    Counterpart to ``activate_model_pack``: ``active_model_pack=None`` is the
    supported default state, and clearing it is what the archive guard asks
    for ("Remove global activation ... before archiving."). Idempotent —
    succeeds with no change when nothing is active. Workflow bindings are
    untouched; clear those via the bindings routes.
    """
    settings = await run_blocking_io(load_ui_settings)
    updated = _updated(settings, active_model_pack=None)
    await run_blocking_io(_save_or_503, updated)
    return _pack_list_response(updated)


@router.put(
    "/settings/model-packs/{pack_id}/bindings/{workflow_name}",
    response_model=ModelPackListResponse,
)
@_one_write_at_a_time
async def bind_model_pack(
    pack_id: str, workflow_name: str, version: int = Query(..., ge=1)
) -> ModelPackListResponse:
    settings = await run_blocking_io(load_ui_settings)
    ref = ModelPackRef(id=pack_id, version=version)
    pack = _require_pack(ref, settings)
    if pack.archived:
        raise HTTPException(status_code=409, detail="Archived packs cannot be bound")
    if not _validate_pack(pack, settings).valid:
        raise HTTPException(
            status_code=409,
            detail="Only a valid pack can be bound to a workflow",
        )
    from ...langchain.config import list_workflows

    if workflow_name not in await run_blocking_io(list_workflows):
        raise HTTPException(status_code=404, detail="Workflow not found")
    bindings = {**settings.workflow_model_packs, workflow_name: ref}
    updated = _updated(settings, workflow_model_packs=bindings)
    await run_blocking_io(_save_or_503, updated)
    return _pack_list_response(updated)


@router.delete(
    "/settings/model-packs/bindings/{workflow_name}",
    response_model=ModelPackListResponse,
)
@_one_write_at_a_time
async def clear_model_pack_binding(workflow_name: str) -> ModelPackListResponse:
    settings = await run_blocking_io(load_ui_settings)
    bindings = dict(settings.workflow_model_packs)
    bindings.pop(workflow_name, None)
    updated = _updated(settings, workflow_model_packs=bindings)
    await run_blocking_io(_save_or_503, updated)
    return _pack_list_response(updated)


def _recent_pack_run_ids(ref: ModelPackRef) -> list[str]:
    return run_logger.recent_pack_run_ids(ref.id, ref.version)


def _pack_dependencies(
    ref: ModelPackRef,
    settings: UiSettings,
    *,
    recent_run_ids: list[str] | None = None,
) -> ModelPackDependenciesResponse:
    return ModelPackDependenciesResponse(
        ref=ref,
        globally_active=settings.active_model_pack == ref,
        workflows=sorted(
            name
            for name, binding in settings.workflow_model_packs.items()
            if binding == ref
        ),
        recent_run_ids=(
            recent_run_ids if recent_run_ids is not None else _recent_pack_run_ids(ref)
        ),
    )


@router.get(
    "/settings/model-packs/{pack_id}/dependencies",
    response_model=ModelPackDependenciesResponse,
)
async def model_pack_dependencies(
    pack_id: str, version: int = Query(..., ge=1)
) -> ModelPackDependenciesResponse:
    settings = await run_blocking_io(load_ui_settings)
    ref = ModelPackRef(id=pack_id, version=version)
    _require_pack(ref, settings)
    recent_run_ids = await run_blocking_io(
        run_logger.recent_pack_run_ids, ref.id, ref.version
    )
    return _pack_dependencies(ref, settings, recent_run_ids=recent_run_ids)


@router.post(
    "/settings/model-packs/{pack_id}/archive",
    response_model=ModelPack,
)
@_one_write_at_a_time
async def archive_model_pack(
    pack_id: str, version: int = Query(..., ge=1)
) -> ModelPack:
    settings = await run_blocking_io(load_ui_settings)
    ref = ModelPackRef(id=pack_id, version=version)
    pack = _require_pack(ref, settings)
    if settings.active_model_pack == ref or any(
        binding == ref for binding in settings.workflow_model_packs.values()
    ):
        raise HTTPException(
            status_code=409,
            detail="Remove global activation and workflow bindings before archiving.",
        )
    archived: ModelPack = pack.model_copy(
        update={"archived": True, "updated_at": datetime.now(UTC)}
    )
    packs = [
        archived if item.id == pack.id and item.version == pack.version else item
        for item in settings.model_packs
    ]
    updated = _updated(settings, model_packs=packs)
    await run_blocking_io(_save_or_503, updated)
    return archived


@router.get(
    "/settings/model-packs/{pack_id}/export",
    response_model=ModelPackExportResponse,
)
async def export_model_pack(
    pack_id: str, version: int = Query(..., ge=1)
) -> ModelPackExportResponse:
    settings = await run_blocking_io(load_ui_settings)
    pack = _require_pack(ModelPackRef(id=pack_id, version=version), settings)
    return ModelPackExportResponse(pack=pack)


@router.post(
    "/settings/model-packs/import",
    response_model=ModelPack,
    status_code=201,
)
async def import_model_pack(request: ModelPackImportRequest) -> ModelPack:
    pack_request = request.pack.model_copy(update={"source": "imported"})
    imported: ModelPack = await create_model_pack(pack_request)
    return imported


def _updated(settings: UiSettings, **fields: Any) -> UiSettings:
    """Return *settings* with *fields* replaced, re-validated as a whole."""
    updated: UiSettings = UiSettings.model_validate({**settings.model_dump(), **fields})
    return updated


def _save_or_503(settings: UiSettings) -> None:
    """Persist settings, translating filesystem failures to HTTP 503."""
    try:
        save_ui_settings(settings)
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"UI settings store is not writable: {exc}",
        ) from exc
