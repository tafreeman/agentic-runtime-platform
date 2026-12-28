"""Regression tests for shared ``_HttpxCloudBackend`` lifecycle and extraction.

Verifies:
- ``_HttpxCloudBackend`` stays module-private and non-dataclass.
- All six cloud backends inherit shared ``_get_client()``, ``close()``, and
  ``complete()`` behavior while preserving exact dataclass field order and
  provider-specific headers / base URLs.
- ``GitHubModelsBackend`` and ``OpenAIBackend`` reuse ``_extract_openai_chat()``
  and safely handle empty ``choices`` and null ``content`` / ``usage`` fields.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import httpx
import pytest

from agentic_v2.models import backends_cloud
from agentic_v2.models.backends_base import LLMBackend
from agentic_v2.models.backends_cloud import (
    AnthropicBackend,
    AzureFoundryBackend,
    AzureOpenAIBackend,
    GeminiBackend,
    GitHubModelsBackend,
    NvidiaBackend,
    OpenAIBackend,
    OpenRouterBackend,
    _HttpxCloudBackend,
)


class TestHttpxCloudBackendStructure:
    """Guardrail checks on visibility, inheritance, and dataclass signatures."""

    def test_base_is_private_and_not_dataclass(self) -> None:
        assert "_HttpxCloudBackend" not in backends_cloud.__all__
        assert not dataclasses.is_dataclass(_HttpxCloudBackend)
        assert issubclass(_HttpxCloudBackend, LLMBackend)

    @pytest.mark.parametrize(
        "cls",
        (
            GitHubModelsBackend,
            OpenAIBackend,
            AnthropicBackend,
            GeminiBackend,
            AzureOpenAIBackend,
            AzureFoundryBackend,
        ),
    )
    def test_cloud_backends_inherit_shared_lifecycle(self, cls: type[Any]) -> None:
        assert issubclass(cls, _HttpxCloudBackend)
        assert "_get_client" not in cls.__dict__
        assert "close" not in cls.__dict__
        if cls is OpenAIBackend:
            assert "complete" in cls.__dict__
        else:
            assert "complete" not in cls.__dict__

    def test_openai_subclasses_remain_intact(self) -> None:
        assert issubclass(NvidiaBackend, OpenAIBackend)
        assert issubclass(OpenRouterBackend, OpenAIBackend)

    @pytest.mark.parametrize(
        "cls,expected_fields",
        [
            (GitHubModelsBackend, ("token", "base_url", "timeout", "_client")),
            (OpenAIBackend, ("api_key", "base_url", "timeout", "_client")),
            (
                AnthropicBackend,
                ("api_key", "base_url", "timeout", "api_version", "_client"),
            ),
            (GeminiBackend, ("api_key", "base_url", "timeout", "_client")),
            (
                AzureOpenAIBackend,
                ("api_key", "endpoint", "api_version", "timeout", "_client"),
            ),
            (
                AzureFoundryBackend,
                ("api_key", "endpoint", "api_version", "timeout", "_client"),
            ),
        ],
    )
    def test_dataclass_field_order_unchanged(
        self, cls: type, expected_fields: tuple[str, ...]
    ) -> None:
        actual = tuple(f.name for f in dataclasses.fields(cls))
        assert actual == expected_fields


class TestHttpxCloudBackendClientLifecycle:
    """Verify lazy client creation, reuse, headers, base URLs, and cleanup."""

    async def test_client_reused_while_open_and_recreated_after_close(self) -> None:
        backend = GitHubModelsBackend(token="gh-tok")
        first = await backend._get_client()
        second = await backend._get_client()
        assert first is second
        assert first.headers["authorization"] == "Bearer gh-tok"
        assert first.headers["content-type"] == "application/json"

        await backend.close()
        assert first.is_closed

        # Calling close() again when already closed is a no-op.
        await backend.close()

        recreated = await backend._get_client()
        assert recreated is not first
        assert not recreated.is_closed
        await backend.close()

    async def test_gemini_sets_no_default_client_headers(self) -> None:
        backend = GeminiBackend(api_key="gem-key")
        client = await backend._get_client()
        try:
            assert "x-goog-api-key" not in client.headers
            assert "authorization" not in client.headers
            assert "content-type" not in client.headers
            assert backend._client_base_url() == backend.base_url
            assert str(client.base_url).rstrip("/") == backend.base_url.rstrip("/")
        finally:
            await backend.close()

    @pytest.mark.parametrize(
        "cls,endpoint",
        [
            (AzureOpenAIBackend, "https://r.openai.azure.com///"),
            (AzureFoundryBackend, "https://r.services.ai.azure.com/models/"),
        ],
    )
    async def test_azure_backends_strip_trailing_slashes_from_base_url(
        self, cls: type[AzureOpenAIBackend | AzureFoundryBackend], endpoint: str
    ) -> None:
        backend = cls(api_key="az-key", endpoint=endpoint)
        assert backend._client_base_url() == endpoint.rstrip("/")
        client = await backend._get_client()
        try:
            assert str(client.base_url).rstrip("/") == endpoint.rstrip("/")
            assert client.headers["api-key"] == "az-key"
            assert client.headers["content-type"] == "application/json"
        finally:
            await backend.close()

    async def test_anthropic_sets_provider_headers(self) -> None:
        backend = AnthropicBackend(api_key="ant-key", api_version="2023-06-01")
        client = await backend._get_client()
        try:
            assert client.headers["x-api-key"] == "ant-key"
            assert client.headers["anthropic-version"] == "2023-06-01"
            assert client.headers["content-type"] == "application/json"
        finally:
            await backend.close()


class TestSharedCompleteAndOpenAIExtraction:
    """Verify inherited complete() and unified _extract_openai_chat() guards."""

    async def test_shared_complete_wraps_prompt_and_returns_content(self) -> None:
        seen: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            import json

            seen.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "hello"}, "finish_reason": "stop"}
                    ],
                    "model": "gpt-4o-mini",
                    "usage": {"total_tokens": 5},
                },
            )

        backend = GitHubModelsBackend(token="gh-tok")
        backend._client = httpx.AsyncClient(
            base_url=backend.base_url, transport=httpx.MockTransport(handler)
        )
        try:
            text = await backend.complete("gh:openai/gpt-4o-mini", "say hi")
            assert text == "hello"
            assert seen[0]["messages"] == [{"role": "user", "content": "say hi"}]
        finally:
            await backend.close()

    @pytest.mark.parametrize(
        "payload",
        [
            {"choices": [], "model": "m", "usage": None},
            {"choices": [{"message": {"content": None}}], "model": "m", "usage": None},
            {"choices": None, "model": "m"},
        ],
    )
    @pytest.mark.parametrize("provider", ["github", "openai"])
    async def test_openai_compatible_backends_guard_empty_choices_and_nulls(
        self, provider: str, payload: dict[str, Any]
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload)

        backend: GitHubModelsBackend | OpenAIBackend
        model: str
        if provider == "github":
            backend = GitHubModelsBackend(token="gh-tok")
            model = "gh:openai/gpt-4o-mini"
        else:
            backend = OpenAIBackend(api_key="sk-test")
            model = "openai:gpt-4o-mini"

        backend._client = httpx.AsyncClient(
            base_url=backend.base_url, transport=httpx.MockTransport(handler)
        )
        try:
            result = await backend.complete_chat(
                model, [{"role": "user", "content": "hi"}]
            )
            assert result["content"] == ""
            assert result["tool_calls"] is None
            assert result["usage"] == {}
            assert result["model"] == "m"
        finally:
            await backend.close()
