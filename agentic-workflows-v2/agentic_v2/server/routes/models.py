"""Model provider discovery and probe endpoint.

Provides ``GET /api/models/probe`` which re-runs the provider availability
check and returns the current tier-to-model mapping so clients can inspect
which backends are active without restarting the server.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from ...models.local_discovery import (
    LmStudioLoadError,
    LmStudioUnavailableError,
    discover_lmstudio_catalog,
    load_lmstudio_model,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["models"])


class LmStudioLoadRequest(BaseModel):
    """Request to load one model already present in LM Studio's library."""

    model: str = Field(min_length=1, max_length=512)

    @field_validator("model")
    @classmethod
    def validate_model(cls, value: str) -> str:
        """Trim the id and reject control characters before forwarding JSON."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("model must not be blank")
        if any(ord(character) < 32 for character in normalized):
            raise ValueError("model must not contain control characters")
        return normalized


class LmStudioLoadResponse(BaseModel):
    """Stable ARP response for a native LM Studio model-load operation."""

    model: str
    status: Literal["loaded", "already_loaded"]
    instance_id: str | None = None
    load_time_seconds: float | None = None
    running: bool = True


@router.get(
    "/models/probe",
    responses={
        500: {"description": "Internal Server Error"},
        503: {"description": "Service Unavailable"},
    },
)
async def probe_models() -> dict[str, Any]:
    """Re-probe available LLM providers and return current tier defaults.

    Runs the same availability check as server startup so tier defaults
    reflect the current environment (useful after rotating API keys or
    bringing up a new local provider).
    """
    try:
        from ...langchain.models import (
            enumerate_known_models,
            probe_and_update_tier_defaults,
        )
        from ...models.cloud_discovery import discover_cloud_models
        from ...settings import is_agentic_no_llm_enabled

        langchain_models = sys.modules.get("agentic_v2.langchain.models")

        def _probe() -> dict[str, Any]:
            # Run cloud, Ollama, LM Studio, and ONNX discovery concurrently in a
            # bounded pool inside this worker thread so the async event loop is
            # never blocked and worst-case latency is bounded to the single
            # slowest probe (~8s) rather than their sum. The single cloud
            # listing is shared between registry drift detection and catalog
            # enumeration.
            no_llm = is_agentic_no_llm_enabled()
            sig = inspect.signature(enumerate_known_models)
            can_prefetch_local = (
                langchain_models is not None
                and {"ollama_models", "lmstudio_models", "onnx_models"}.issubset(
                    sig.parameters
                )
                and hasattr(langchain_models, "discover_ollama_models")
                and hasattr(langchain_models, "discover_lmstudio_models")
                and hasattr(langchain_models, "discover_onnx_models")
            )

            if langchain_models is not None and can_prefetch_local:
                tasks: dict[str, Any] = {
                    "ollama": langchain_models.discover_ollama_models,
                    "lmstudio": langchain_models.discover_lmstudio_models,
                    "onnx": langchain_models.discover_onnx_models,
                }
                if not no_llm:
                    tasks["cloud"] = discover_cloud_models

                discovered: dict[str, Any] = {}
                with ThreadPoolExecutor(max_workers=len(tasks)) as executor:
                    futures = {name: executor.submit(fn) for name, fn in tasks.items()}
                    for name, future in futures.items():
                        try:
                            discovered[name] = future.result()
                        except Exception as exc:  # defensive — probes are best-effort
                            logger.debug(
                                "Model probe %s discovery failed: %s",
                                name,
                                exc,
                                exc_info=True,
                            )
                            discovered[name] = []

                cloud_listing = None if no_llm else discovered.get("cloud", [])
                result = probe_and_update_tier_defaults(cloud_listing=cloud_listing)
                result["models"] = enumerate_known_models(
                    cloud_listing=cloud_listing,
                    ollama_models=discovered.get("ollama", []),
                    lmstudio_models=discovered.get("lmstudio", []),
                    onnx_models=discovered.get("onnx", []),
                )
                return result

            cloud_listing = None if no_llm else discover_cloud_models()
            result = probe_and_update_tier_defaults(cloud_listing=cloud_listing)
            result["models"] = enumerate_known_models(cloud_listing=cloud_listing)
            return result

        summary = await asyncio.to_thread(_probe)
        summary["no_llm_mode"] = is_agentic_no_llm_enabled()
        logger.info(
            "On-demand model probe complete: available=%s, models=%d",
            summary["available_providers"],
            len(summary["models"]),
        )
        return summary
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"LangChain extras not installed — cannot probe models: {exc}",
        ) from exc
    except Exception as exc:
        logger.exception("Model probe failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post(
    "/models/lmstudio/load",
    response_model=LmStudioLoadResponse,
    responses={
        404: {"description": "Model is not in the downloaded LM Studio library"},
        409: {"description": "The server lacks the native v1 load API"},
        502: {"description": "LM Studio rejected the load request"},
        503: {"description": "LM Studio is unavailable"},
    },
)
async def load_lmstudio(request: LmStudioLoadRequest) -> LmStudioLoadResponse:
    """Load one discovered LM Studio chat model into memory.

    The discovery guard prevents this route from becoming an arbitrary model
    loader: only chat-capable models returned by the configured LM Studio
    library can be loaded. Already-loaded models are an idempotent success.
    When discovery fell back to a pre-v1 API, loading is rejected up front —
    POSTing the v1 load endpoint at such a server would only 404.
    """
    key = request.model.removeprefix("lmstudio:")
    full_id = f"lmstudio:{key}"
    catalog = await asyncio.to_thread(discover_lmstudio_catalog)
    info = next((item for item in catalog.models if item.id == full_id), None)
    if info is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"{full_id} was not found in the configured LM Studio chat library"
            ),
        )
    if info.running:
        return LmStudioLoadResponse(model=full_id, status="already_loaded")
    if not catalog.supports_load:
        raise HTTPException(
            status_code=409,
            detail=(
                "The LM Studio server does not expose the native v1 load API "
                f"(discovered via {catalog.api!r}); load the model in the "
                "LM Studio app instead"
            ),
        )

    try:
        result = await asyncio.to_thread(load_lmstudio_model, key)
    except LmStudioUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LmStudioLoadError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    instance_id = result.get("instance_id")
    load_time_seconds = result.get("load_time_seconds")
    return LmStudioLoadResponse(
        model=full_id,
        status="loaded",
        instance_id=instance_id if isinstance(instance_id, str) else None,
        load_time_seconds=(
            float(load_time_seconds)
            if isinstance(load_time_seconds, (int, float))
            else None
        ),
    )
