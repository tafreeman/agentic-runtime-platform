"""Local model LLM backend implementations.

Concrete backends for locally-hosted model servers and runtimes:

- ``OllamaBackend`` — Ollama local model server (http://localhost:11434),
  backed by the official ``ollama`` Python client (``ollama.AsyncClient``)
  rather than hand-rolled ``httpx`` requests (ADR-036).
- ``OnnxBackend``   — local ONNX models via onnxruntime-genai (CPU / NPU)

Ollama supports a wide variety of open-weight models including reasoning
models (qwen3, deepseek-r1, phi4-reasoning) whose chain-of-thought output
appears in the ``thinking`` field rather than ``response``/``content``.

``OnnxBackend`` runs quantized open-weight models (Phi-4, Mistral, ...)
directly through Microsoft's onnxruntime-genai. The native dependency is
imported lazily so it is only required when an ``onnx:`` model is actually
invoked — mirroring how ``OllamaBackend`` only needs a running server at
call time.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ollama

from .backends_base import LLMBackend
from .local_discovery import onnx_roots, parse_onnx_roots
from .secrets import get_first_secret

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------------------


def _arguments_map(arguments: Any) -> dict[str, Any]:
    """Return tool-call arguments as a map, or an empty one when they are not."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return {}
    return dict(arguments) if isinstance(arguments, Mapping) else {}


@dataclass
class OllamaBackend(LLMBackend):
    """Backend for Ollama local models, backed by the official ``ollama`` client.

    Wraps :class:`ollama.AsyncClient` instead of hand-rolling ``httpx``
    requests against ``/api/generate`` and ``/api/chat`` (ADR-036). The
    client speaks Ollama's native wire format, so protocol changes — new
    response fields, the ``thinking`` channel for reasoning models, and
    structured ``tool_calls`` — track the SDK rather than bespoke JSON
    parsing. The public surface is unchanged: the ``LLMBackend`` interface
    and the canonical ``complete_chat`` dict shape (ADR-023 Phase 3) are
    preserved; only the transport is swapped.

    ``base_url`` honours ``OLLAMA_BASE_URL`` (matching the LangChain Ollama
    builder), falling back to the local default. ``think`` set to ``True`` or
    ``False`` is sent as is; ``None`` (the default) uses
    :func:`~agentic_v2.models.ollama_discovery.ollama_think_setting`, which
    turns reasoning off unless ``OLLAMA_DISABLE_THINKING=0``.
    """

    base_url: str = field(
        default_factory=lambda: (
            get_first_secret("OLLAMA_BASE_URL", default="http://localhost:11434")
            or "http://localhost:11434"
        )
    )
    timeout: float = 300.0  # Local models can be slower
    think: bool | None = None
    _client: ollama.AsyncClient | None = field(default=None, repr=False)
    _cloud_client: ollama.AsyncClient | None = field(default=None, repr=False)
    _cloud_key: str | None = field(default=None, repr=False)

    def _get_client(self) -> ollama.AsyncClient:
        if self._client is None:
            self._client = ollama.AsyncClient(host=self.base_url, timeout=self.timeout)
        return self._client

    async def _client_for(self, model_name: str) -> ollama.AsyncClient:
        """Return the local client, or the ollama.com client for a cloud model.

        Same rule as the LangChain builder
        (:func:`agentic_v2.langchain.model_builders.build_ollama_model`,
        ADR-051): with ``OLLAMA_API_KEY`` set and the model not served by the
        local daemon, call the account-bound ``https://ollama.com`` API with
        bearer auth. Without this, a CI runner (no daemon) could never reach a
        cloud model on the native engine.
        """
        from .ollama_discovery import CLOUD_HOST, ENV_API_KEY, is_served_locally

        api_key = os.environ.get(ENV_API_KEY)
        if not api_key:
            return self._get_client()
        # Ask the daemon THIS backend talks to, not the process default. The
        # tags probe is a blocking HTTP call (cached per URL); keep it off the
        # loop.
        if await asyncio.to_thread(is_served_locally, model_name, self.base_url):
            return self._get_client()
        if self._cloud_client is None or self._cloud_key != api_key:
            # First use, or the key was rotated: never keep sending an old one.
            await self._close_client(self._cloud_client)
            self._cloud_client = ollama.AsyncClient(
                host=CLOUD_HOST,
                timeout=self.timeout,
                headers={"Authorization": f"Bearer {api_key}"},
            )
            self._cloud_key = api_key
            logger.debug("Using Ollama cloud for %s at %s", model_name, CLOUD_HOST)
        return self._cloud_client

    def _wire_name(self, model_name: str, client: ollama.AsyncClient) -> str:
        """Return the model name that ``client``'s host knows the model by."""
        from .ollama_discovery import direct_api_name

        return (
            direct_api_name(model_name) if client is self._cloud_client else model_name
        )

    def _resolve_think(self, model_name: str) -> bool | None:
        """Decide whether to request a separated ``thinking`` channel.

        Returns the backend-level ``think`` setting unchanged. This is the
        seam for per-model policy — e.g. enabling ``think`` only for known
        reasoning families (qwen3 / deepseek-r1 / phi4-reasoning), or
        degrading gracefully for models that reject the parameter. See
        ADR-036 (open decision: think policy).
        """
        if self.think is not None:
            return self.think
        from .ollama_discovery import ollama_think_setting

        return ollama_think_setting()

    @staticmethod
    def _tool_calls_to_dicts(message: Any) -> list[dict[str, Any]] | None:
        """Normalise SDK ``ToolCall`` objects to plain dicts (or ``None``).

        Preserves the historical ``complete_chat`` contract where
        ``tool_calls`` is a JSON-able ``list[dict]`` shaped as
        ``{"function": {"name", "arguments"}}``, or ``None`` when the turn
        made no tool calls.
        """
        tool_calls = getattr(message, "tool_calls", None)
        if not tool_calls:
            return None
        return [tool_call.model_dump() for tool_call in tool_calls]

    @staticmethod
    def _to_ollama_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Return *messages* with the arguments of earlier tool calls as maps.

        The engine keeps them as JSON text, the OpenAI form. The SDK
        accepts only a map, so every turn after a tool call was refused.
        """
        converted: list[dict[str, Any]] = []
        for message in messages:
            calls = message.get("tool_calls")
            if not calls:
                converted.append(message)
                continue
            converted.append(
                {
                    **message,
                    "tool_calls": [
                        {
                            "function": {
                                "name": call["function"]["name"],
                                "arguments": _arguments_map(
                                    call["function"].get("arguments")
                                ),
                            }
                        }
                        for call in calls
                    ],
                }
            )
        return converted

    async def complete(
        self,
        model: str,
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        **kwargs: Any,
    ) -> str:
        """Send a raw-prompt completion request to Ollama (``/api/generate``)."""
        # Strip provider prefix if present
        model_name = model.replace("ollama:", "")
        client = await self._client_for(model_name)

        try:
            response = await client.generate(
                model=self._wire_name(model_name, client),
                prompt=prompt,
                think=self._resolve_think(model_name),
                options={"num_predict": max_tokens, "temperature": temperature},
            )
        except ollama.ResponseError as exc:
            raise RuntimeError(f"Ollama API error: {exc}") from exc

        # Reasoning models (qwen3, deepseek-r1, phi4-reasoning) put their
        # chain-of-thought in ``thinking`` and may leave ``response`` empty.
        # Fall back to ``thinking`` content when ``response`` is blank.
        text = response.response or ""
        if not text.strip():
            text = response.thinking or ""
        return text

    async def complete_chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Send a chat completion request to Ollama (``/api/chat``).

        Returns the canonical dict shape (ADR-023 Phase 3): ``thinking`` is a
        separate top-level key and ``content`` carries only the answer text.
        The SDK exposes ``message.thinking`` and ``message.content`` directly,
        so no inline-marker fold-in is needed — reasoning-only turns keep an
        empty ``content`` and a populated ``thinking``.
        """
        # Strip provider prefix if present
        model_name = model.replace("ollama:", "")
        client = await self._client_for(model_name)

        try:
            response = await client.chat(
                model=self._wire_name(model_name, client),
                messages=self._to_ollama_messages(messages),
                tools=tools or None,
                think=self._resolve_think(model_name),
                options={"num_predict": max_tokens, "temperature": temperature},
            )
        except ollama.ResponseError as exc:
            raise RuntimeError(f"Ollama API error: {exc}") from exc

        message = response.message
        return {
            "content": message.content or "",
            "thinking": getattr(message, "thinking", None) or "",
            "tool_calls": self._tool_calls_to_dicts(message),
            # "length" means the answer was cut off at ``num_predict``.
            "finish_reason": "length" if response.done_reason == "length" else "stop",
            "model": model_name,
            "_raw_ollama": response.model_dump(),
        }

    @staticmethod
    async def _close_client(client: ollama.AsyncClient | None) -> None:
        """Release one SDK client's connection pool (no-op for ``None``)."""
        if client is None:
            return
        # ``ollama.AsyncClient`` owns an inner ``httpx.AsyncClient``; close it
        # so the connection pool is released. Guarded with getattr so a test
        # double without the inner client (or already closed) is a no-op.
        inner = getattr(client, "_client", None)
        if inner is not None and not getattr(inner, "is_closed", False):
            await inner.aclose()

    async def close(self) -> None:
        """Close the HTTP clients (local and cloud) owned by the Ollama SDK."""
        await self._close_client(self._client)
        await self._close_client(self._cloud_client)
        self._client = None
        self._cloud_client = None
        self._cloud_key = None


# ---------------------------------------------------------------------------
# ONNX (onnxruntime-genai)
# ---------------------------------------------------------------------------


def _load_onnxruntime_genai() -> Any:
    """Import onnxruntime-genai lazily.

    Kept behind a function so the heavy native dependency is only required
    when an ``onnx:`` model is actually invoked, and so tests can inject a
    stub module. Raises a clear, actionable error when the runtime is
    absent.
    """
    try:
        import onnxruntime_genai as og
    except ImportError as exc:  # pragma: no cover - exercised via stub injection
        raise RuntimeError(
            "onnxruntime-genai is not installed. Install it "
            "(pip install onnxruntime-genai) to use 'onnx:' models."
        ) from exc
    return og


def _verify_weights(path: str) -> None:
    """Run weight-integrity verification before the model folder is loaded.

    Honors ``AGENTIC_STRICT_MODEL_VERIFY``: strict mode raises
    ``ModelWeightVerificationError`` (a ``RuntimeError``); otherwise problems
    only log warnings. A path that does not exist is skipped.
    """
    from .weight_integrity import (
        ModelWeightVerificationError,
        _strict_model_verify_enabled,
        verify_model_weights,
    )

    model_path = Path(path)
    if not model_path.exists():
        return  # Nothing to hash; the runtime load reports the missing path.
    try:
        verify_model_weights(model_path)
    except ModelWeightVerificationError:
        raise
    except Exception as exc:
        if _strict_model_verify_enabled():
            raise
        logger.warning("Model weight verification skipped for %s: %s", path, exc)


@dataclass
class OnnxBackend(LLMBackend):
    """Backend for local ONNX models via onnxruntime-genai.

    Resolves models from a local cache directory (``ONNX_MODEL_DIR`` or
    ``AIGALLERY_CACHE``); a model string ``onnx:<folder>`` maps to
    ``<model_dir>/<folder>``. Loaded models are cached per directory and
    reused across calls.

    Generation is synchronous and CPU/NPU-bound, so it runs in a worker
    thread to keep the event loop responsive.
    """

    model_dir: str = field(
        default_factory=lambda: (
            get_first_secret("ONNX_MODEL_DIR", "AIGALLERY_CACHE", default="") or ""
        ),
    )
    max_tokens_cap: int = 4096
    # Most-recently-used models kept loaded; older ones are evicted so a
    # long-lived process cannot accumulate every model it has ever served.
    max_cached_models: int = 1
    # Cache of resolved path -> (og_module, model, tokenizer).
    _models: dict[str, tuple[Any, Any, Any]] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, compare=False, repr=False
    )
    # Held for a whole generation so cache eviction can never unload a model
    # another thread is still generating with (generation is serialized).
    _generation_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, compare=False, repr=False
    )

    def _candidate_roots(self) -> list[Path]:
        """Roots to resolve ``onnx:`` ids against (discovered == runnable).

        Honors an explicitly-set ``model_dir`` (parsed identically to the env
        spec — ``os.pathsep``-separated, ``~`` expanded, with the aigallery
        default appended); otherwise uses :func:`onnx_roots`. Either way the
        backend searches the *same* roots discovery scanned, so a model surfaced
        by the probe loads from the root it was found under.
        """
        if self.model_dir:
            return parse_onnx_roots(self.model_dir)
        return onnx_roots()

    def _resolve_path(self, model: str) -> str:
        name = model.removeprefix("onnx:")
        rel = Path(name)
        if not name or rel.is_absolute() or rel.drive or ".." in rel.parts:
            raise ValueError(
                f"Invalid ONNX model path (must be a relative folder): {name!r}"
            )
        roots = self._candidate_roots()
        shadow: Path | None = None
        for root in roots:
            candidate = root / rel
            if not candidate.exists():
                continue
            if not candidate.resolve().is_relative_to(root.resolve()):
                raise ValueError(f"ONNX model path escapes its root: {name!r}")
            if (candidate / "genai_config.json").is_file():
                return str(candidate)
            # An ordinary folder shadowing a model in a later root: keep
            # looking, and only fall back to it for a clear load-time error.
            shadow = shadow or candidate
        if shadow is not None:
            return str(shadow)
        # Not present under any root yet: return a deterministic, expanded path
        # under the first root so load errors point somewhere sensible and the
        # per-path model cache stays stable across calls.
        return str(roots[0] / rel) if roots else name

    def _get_model(self, model: str) -> tuple[Any, Any, Any]:
        path = self._resolve_path(model)
        with self._lock:
            cached = self._models.pop(path, None)
            if cached is None:
                model_dir = Path(path)
                if (
                    model_dir.exists()
                    and not (model_dir / "genai_config.json").is_file()
                ):
                    raise ValueError(
                        f"Not an onnxruntime-genai model folder (no genai_config.json): {path}"
                    )
                og = _load_onnxruntime_genai()
                _verify_weights(path)
                loaded = og.Model(path)
                tokenizer = og.Tokenizer(loaded)
                cached = (og, loaded, tokenizer)
            self._models[path] = cached  # re-insert: most recently used last
            while len(self._models) > max(1, self.max_cached_models):
                del self._models[next(iter(self._models))]
            return cached

    @staticmethod
    def _messages_to_prompt(messages: list[dict[str, Any]]) -> str:
        """Flatten chat messages into a generic role-tagged prompt.

        ONNX model folders ship their own chat template metadata, but
        the onnxruntime-genai Python surface does not apply it
        automatically. A simple, model-agnostic role layout keeps the
        backend usable across model families without hard-coding per-
        model templates.
        """
        parts: list[str] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content") or ""
            parts.append(f"<|{role}|>\n{content}")
        parts.append("<|assistant|>\n")
        return "\n".join(parts)

    def _generate_sync(
        self, model: str, prompt: str, max_tokens: int, temperature: float
    ) -> str:
        with self._generation_lock:
            return self._generate_locked(model, prompt, max_tokens, temperature)

    def _generate_locked(
        self, model: str, prompt: str, max_tokens: int, temperature: float
    ) -> str:
        og, loaded, tokenizer = self._get_model(model)
        input_tokens = tokenizer.encode(prompt)
        max_len = len(input_tokens) + min(max_tokens, self.max_tokens_cap)

        params = og.GeneratorParams(loaded)
        params.set_search_options(
            max_length=max_len,
            temperature=temperature,
        )

        generator = og.Generator(loaded, params)
        generator.append_tokens(input_tokens)

        while not generator.is_done():
            generator.generate_next_token()

        output = generator.get_sequence(0)
        # get_sequence returns the full sequence (prompt + completion);
        # decode only the newly generated tail.
        new_tokens = output[len(input_tokens) :]
        return str(tokenizer.decode(new_tokens))

    def generate_chat_sync(
        self,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> str:
        """Blocking chat completion for synchronous callers (e.g. LangChain)."""
        return self._generate_sync(
            model, self._messages_to_prompt(messages), max_tokens, temperature
        )

    async def complete(
        self,
        model: str,
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        **kwargs: Any,
    ) -> str:
        """Generate a completion from a raw prompt on a worker thread."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, self._generate_sync, model, prompt, max_tokens, temperature
        )

    async def complete_chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Generate a chat completion.

        Tool calling is not supported by the onnxruntime-genai surface, so
        ``tools`` is accepted for interface parity but ignored.
        """
        prompt = self._messages_to_prompt(messages)
        loop = asyncio.get_running_loop()
        content = await loop.run_in_executor(
            None, self._generate_sync, model, prompt, max_tokens, temperature
        )
        return {
            "content": content,
            "tool_calls": None,
            "finish_reason": "stop",
            "model": model.removeprefix("onnx:"),
        }


__all__ = ["OllamaBackend", "OnnxBackend"]
