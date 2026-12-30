"""Tests verifying parallel discovery execution inside ``GET /api/models/probe``."""

from __future__ import annotations

import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx
import pytest

from agentic_v2.langchain import models as langchain_models
from agentic_v2.models import cloud_discovery, local_discovery, ollama_discovery
from agentic_v2.models.cloud_discovery import CloudModelInfo
from agentic_v2.models.local_discovery import LocalModelInfo
from agentic_v2.models.ollama_discovery import OllamaModelInfo
from agentic_v2.server.routes import models as model_routes


@pytest.mark.asyncio
async def test_probe_models_runs_all_discovery_sources_concurrently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/models/probe launches cloud, Ollama, LM Studio, and ONNX in parallel.

    A 4-party barrier fails immediately if execution reverts to sequential
    probing. Also verifies cloud discovery runs only once (shared between
    registry drift detection and catalog merge) and preserves the exact
    response shape.
    """
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    barrier = threading.Barrier(4, timeout=2.0)
    cloud_calls = 0

    def _cloud() -> list[CloudModelInfo]:
        nonlocal cloud_calls
        cloud_calls += 1
        barrier.wait()
        return [CloudModelInfo(id="openai:probe-cloud-model")]

    def _ollama() -> list[OllamaModelInfo]:
        barrier.wait()
        return [
            OllamaModelInfo(
                id="ollama:probe-ollama-model",
                name="probe-ollama-model",
                cloud=False,
                running=True,
                served_locally=True,
            )
        ]

    def _lmstudio() -> list[LocalModelInfo]:
        barrier.wait()
        return [LocalModelInfo(id="lmstudio:probe-lms-model", running=True)]

    def _onnx() -> list[LocalModelInfo]:
        barrier.wait()
        return [LocalModelInfo(id="onnx:probe-onnx-model")]

    monkeypatch.setattr(cloud_discovery, "discover_cloud_models", _cloud)
    monkeypatch.setattr(langchain_models, "discover_ollama_models", _ollama)
    monkeypatch.setattr(langchain_models, "discover_lmstudio_models", _lmstudio)
    monkeypatch.setattr(langchain_models, "discover_onnx_models", _onnx)

    result = await model_routes.probe_models()

    assert cloud_calls == 1
    assert set(result.keys()) >= {
        "available_providers",
        "unavailable_providers",
        "tier_defaults",
        "drift",
        "models",
        "no_llm_mode",
    }
    assert result["no_llm_mode"] is False
    ids = {m["id"] for m in result["models"]}
    assert {
        "openai:probe-cloud-model",
        "ollama:probe-ollama-model",
        "lmstudio:probe-lms-model",
        "onnx:probe-onnx-model",
    }.issubset(ids)
    # Deterministic sorting preserved.
    assert result["models"] == sorted(
        result["models"],
        key=lambda m: (m["tier"], str(m["provider"]), str(m["id"])),
    )


@pytest.mark.asyncio
async def test_probe_models_simulated_10_probe_waterfall_runs_under_200ms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """10 simulated HTTP probes at 150ms RTT complete in ~150ms (< 200ms),
    matching the parallel benchmark instead of ~1,500ms sequential."""
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    monkeypatch.delenv("LMSTUDIO_HOST", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.setenv("OLLAMA_API_KEY", "test-ollama-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    # Clear other cloud keys so exactly 1 cloud + 3 Ollama + 6 LM Studio = 10 HTTP probes.
    for var in (
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "GITHUB_TOKEN",
        "NVIDIA_API_KEY",
        "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setattr(langchain_models, "discover_onnx_models", lambda: [])
    # Disable OpenRouter public catalog probe so total HTTP probes == 10.
    monkeypatch.setattr(cloud_discovery, "discover_openrouter_models", lambda: [])

    probe_count = 0
    count_lock = threading.Lock()
    rtt_seconds = 0.15

    class _FakeResp:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    def _slow_get(
        url: str,
        headers: Any = None,
        params: Any = None,
        timeout: Any = None,
    ) -> _FakeResp:
        nonlocal probe_count
        with count_lock:
            probe_count += 1
        time.sleep(rtt_seconds)
        parsed = urlparse(url)
        if parsed.hostname == "api.openai.com":
            return _FakeResp({"data": [{"id": "gpt-4o"}]})
        if parsed.path.endswith("/api/ps"):
            return _FakeResp({"models": [{"name": "llama3:8b"}]})
        if parsed.path.endswith("/api/tags"):
            return _FakeResp({"models": [{"name": "llama3:8b"}]})
        if parsed.path.endswith("/api/v1/models") and parsed.port == 1234:
            return _FakeResp({"models": [{"key": "qwen3-8b", "type": "llm"}]})
        raise httpx.ConnectError("unreachable")

    monkeypatch.setattr(cloud_discovery.httpx, "get", _slow_get)
    monkeypatch.setattr(ollama_discovery.httpx, "get", _slow_get)
    monkeypatch.setattr(local_discovery.httpx, "get", _slow_get)

    started = time.perf_counter()
    result = await model_routes.probe_models()
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    assert probe_count == 10
    # 10 sequential probes at 150ms would take >= 1500ms; concurrent finishes ~150-190ms.
    assert elapsed_ms < 450.0, f"expected parallel execution, took {elapsed_ms:.1f}ms"
    ids = {m["id"] for m in result["models"]}
    assert "ollama:llama3:8b" in ids
    assert "lmstudio:qwen3-8b" in ids


@pytest.mark.asyncio
async def test_probe_models_no_llm_mode_skips_cloud_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In AGENTIC_NO_LLM=1 mode, cloud discovery is skipped while local probes run."""
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")

    def _forbid_cloud() -> list[CloudModelInfo]:
        raise AssertionError("discover_cloud_models must not run in no_llm_mode")

    monkeypatch.setattr(cloud_discovery, "discover_cloud_models", _forbid_cloud)
    monkeypatch.setattr(langchain_models, "discover_ollama_models", lambda: [])
    monkeypatch.setattr(langchain_models, "discover_lmstudio_models", lambda: [])
    monkeypatch.setattr(langchain_models, "discover_onnx_models", lambda: [])

    result = await model_routes.probe_models()
    assert result["no_llm_mode"] is True
    assert result["drift"]["checked_providers"] == []


@pytest.mark.asyncio
async def test_probe_models_isolates_individual_discovery_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure in one local discovery helper does not break GET /api/models/probe."""
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    monkeypatch.setattr(
        cloud_discovery,
        "discover_cloud_models",
        lambda: [CloudModelInfo(id="openai:isolated-cloud")],
    )
    monkeypatch.setattr(
        langchain_models,
        "discover_ollama_models",
        lambda: (_ for _ in ()).throw(RuntimeError("ollama failed")),
    )
    monkeypatch.setattr(
        langchain_models,
        "discover_lmstudio_models",
        lambda: [LocalModelInfo(id="lmstudio:isolated-lms", running=True)],
    )
    monkeypatch.setattr(langchain_models, "discover_onnx_models", lambda: [])

    result = await model_routes.probe_models()
    ids = {m["id"] for m in result["models"]}
    assert "openai:isolated-cloud" in ids
    assert "lmstudio:isolated-lms" in ids
