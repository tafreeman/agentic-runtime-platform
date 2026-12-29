"""Live model discovery for Docker Model Runner.

ARP-IMPROVEMENTS F2: Docker Model Runner was previously unprobed --
``enumerate_known_models`` covered cloud, Ollama, LM Studio, and ONNX only.
Reads the native REST API directly over ``httpx``, mirroring
:mod:`agentic_v2.models.ollama_discovery`'s best-effort shape (any probe
failure contributes no models; never raises).

Source probed:

- ``GET {DOCKER_MODEL_RUNNER_BASE_URL}/engines/v1/models`` -- default
  ``http://localhost:12434``. OpenAI-compatible-shaped listing (``{"data":
  [{"id": ...}, ...]}``).

**A model listed here is not necessarily a model that loads.** Docker's
bundled llama.cpp does not recognise every architecture it lists -- e.g.
``muse-glimmer`` appears in the catalog and fails at load with
``unknown model architecture: 'muse-glimmer'``
(``agentic-workflows-v2/evals/swe_ab/docs/MODEL-PROBE-GUIDE.md`` #4a). This
module only reports the listing; callers needing "does it actually answer"
should complete a real chat call (see the ``verify`` mode on
:func:`agentic_v2.models.discovery_snapshot.discover_all_models`).

The exact response schema was not re-verified against a live instance as part
of this change (this session has no access to one); the parser tolerates a
``models`` list as a fallback to the documented ``data`` shape so a shape
drift degrades to "no models found" rather than raising.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from ._local_http_discovery import iter_model_entries, probe_json, resolve_base_url

DEFAULT_BASE_URL = "http://localhost:12434"
ENV_BASE_URL = "DOCKER_MODEL_RUNNER_BASE_URL"

_MODELS_PATH = "/engines/v1/models"
_TIMEOUT_SECONDS = 5.0
_MODEL_PREFIX = "docker-model-runner:"
_ID_KEYS = ("id", "name")


@dataclass(frozen=True)
class DockerModelRunnerInfo:
    """A single model discovered from a live Docker Model Runner probe."""

    id: str  # provider-prefixed, e.g. "docker-model-runner:nemotron-3.5-lightning"
    name: str  # raw upstream model id

    def to_dict(self) -> dict[str, Any]:
        """JSON-serialisable view for API responses."""
        return {"id": self.id, "name": self.name}


def _parse_models(data: dict[str, Any]) -> list[DockerModelRunnerInfo]:
    return [
        DockerModelRunnerInfo(id=model_id, name=name)
        for model_id, name, _entry in iter_model_entries(
            data, prefix=_MODEL_PREFIX, id_keys=_ID_KEYS
        )
    ]


def discover_docker_model_runner_models() -> list[DockerModelRunnerInfo]:
    """Discover models Docker Model Runner currently lists (best-effort).

    Returns an empty list when the engine is unreachable, misconfigured,
    or its response does not match the shapes this parser tolerates. A
    listed model is not proven to load -- see the module docstring.
    Never raises.
    """
    url = f"{resolve_base_url(ENV_BASE_URL, DEFAULT_BASE_URL)}{_MODELS_PATH}"
    data = probe_json(
        url,
        provider_label="Docker Model Runner",
        timeout=_TIMEOUT_SECONDS,
        http_get=httpx.get,
    )
    if not data:
        return []
    return _parse_models(data)


__all__ = ["DockerModelRunnerInfo", "discover_docker_model_runner_models"]
