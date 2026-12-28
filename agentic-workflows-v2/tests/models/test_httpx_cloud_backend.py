"""Tests for the client lifecycle and response parsing the cloud backends share."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from agentic_v2.models.backends_cloud import (
    AnthropicBackend,
    AzureFoundryBackend,
    AzureOpenAIBackend,
    GeminiBackend,
    GitHubModelsBackend,
    OpenAIBackend,
)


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
