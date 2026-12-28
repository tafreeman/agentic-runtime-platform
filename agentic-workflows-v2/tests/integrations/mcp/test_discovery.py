"""Unit tests for shared MCP discovery service behavior."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from cachetools import TTLCache

from agentic_v2.integrations.mcp.discovery import (
    PromptDiscovery,
    ResourceDiscovery,
    ToolDiscovery,
)
from agentic_v2.integrations.mcp.discovery._base import _BaseDiscoveryService
from agentic_v2.integrations.mcp.types import McpCapabilities


def _make_client(
    *,
    capabilities: McpCapabilities | None = None,
    response: dict[str, Any] | None = None,
    side_effect: Any = None,
) -> MagicMock:
    """Create a mock McpProtocolClient with capability and notification hooks."""
    client = MagicMock()
    client.capabilities = capabilities
    client.request = AsyncMock(return_value=response or {}, side_effect=side_effect)
    handlers: dict[str, Callable[[dict[str, Any]], None]] = {}

    def register_handler(
        method: str, handler: Callable[[dict[str, Any]], None]
    ) -> None:
        handlers[method] = handler

    client.register_notification_handler = MagicMock(side_effect=register_handler)
    client._handlers = handlers
    return client


DISCOVERY_CASES = [
    pytest.param(
        ToolDiscovery,
        "discover_tools",
        "tools",
        "tools/list",
        "notifications/tools/list_changed",
        {"tools": [{"name": "echo", "description": "Echo", "inputSchema": {}}]},
        {"tools": [{"name": "echo_v2", "description": "Echo v2", "inputSchema": {}}]},
        {"tools": [{"bad": "entry"}, {"name": "valid"}]},
        lambda item: item.name,
        id="tools",
    ),
    pytest.param(
        ResourceDiscovery,
        "discover_resources",
        "resources",
        "resources/list",
        "notifications/resources/list_changed",
        {"resources": [{"uri": "demo://a", "name": "a", "mimeType": "text/plain"}]},
        {"resources": [{"uri": "demo://b", "name": "b", "mimeType": "text/plain"}]},
        {"resources": [{"bad": "entry"}, {"uri": "demo://valid"}]},
        lambda item: item.uri,
        id="resources",
    ),
    pytest.param(
        PromptDiscovery,
        "discover_prompts",
        "prompts",
        "prompts/list",
        "notifications/prompts/list_changed",
        {"prompts": [{"name": "greet", "description": "Greet", "arguments": []}]},
        {"prompts": [{"name": "greet_v2", "description": "Greet v2", "arguments": []}]},
        {"prompts": [{"bad": "entry"}, {"name": "valid"}]},
        lambda item: item.name,
        id="prompts",
    ),
]


@pytest.mark.parametrize(
    (
        "service_cls",
        "discover_method",
        "capability_name",
        "rpc_method",
        "notification_topic",
        "payload_1",
        "payload_2",
        "partial_payload",
        "id_getter",
    ),
    DISCOVERY_CASES,
)
class TestSharedDiscoveryBehavior:
    """Verify shared caching, reconnect, invalidation, and error behavior."""

    def test_inherits_base_and_exposes_ttl_cache(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
    ) -> None:
        service = service_cls()
        assert isinstance(service, _BaseDiscoveryService)
        assert isinstance(service._cache, TTLCache)
        assert service.CACHE_MAX_SIZE == 100
        assert service.CACHE_TTL_SECONDS == 300

    async def test_same_client_returns_cached_list_object(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
    ) -> None:
        service = service_cls()
        caps = McpCapabilities(**{capability_name: True})
        client = _make_client(capabilities=caps, response=payload_1)

        discover = getattr(service, discover_method)
        first = await discover("srv", client)
        second = await discover("srv", client)

        assert second is first
        client.request.assert_awaited_once_with(rpc_method, timeout=30.0)

    async def test_new_client_reconnect_refreshes_cache(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
    ) -> None:
        service = service_cls()
        caps = McpCapabilities(**{capability_name: True})
        client_1 = _make_client(capabilities=caps, response=payload_1)
        client_2 = _make_client(capabilities=caps, response=payload_2)

        discover = getattr(service, discover_method)
        first = await discover("srv", client_1)
        second = await discover("srv", client_2)

        assert second is not first
        assert [id_getter(x) for x in first] != [id_getter(x) for x in second]
        client_1.request.assert_awaited_once_with(rpc_method, timeout=30.0)
        client_2.request.assert_awaited_once_with(rpc_method, timeout=30.0)
        # Subsequent call with client_2 hits the refreshed cache.
        assert await discover("srv", client_2) is second
        client_2.request.assert_awaited_once()

    async def test_list_changed_notification_invalidates_only_target_server(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
    ) -> None:
        service = service_cls()
        caps = McpCapabilities(**{capability_name: True})
        client_a = _make_client(capabilities=caps, side_effect=[payload_1, payload_2])
        client_b = _make_client(capabilities=caps, response=payload_1)

        service.register_client_notification_handlers("srv_a", client_a)
        assert notification_topic in client_a._handlers

        discover = getattr(service, discover_method)
        first_a = await discover("srv_a", client_a)
        first_b = await discover("srv_b", client_b)

        # Trigger notification on srv_a.
        client_a._handlers[notification_topic]({})

        assert "srv_a" not in service._cache
        assert "srv_b" in service._cache

        refreshed_a = await discover("srv_a", client_a)
        assert refreshed_a is not first_a
        assert [id_getter(x) for x in refreshed_a] != [id_getter(x) for x in first_a]
        # srv_b remains cached.
        assert await discover("srv_b", client_b) is first_b
        client_b.request.assert_awaited_once()

    async def test_invalidate_cache_and_invalidate_all(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
    ) -> None:
        service = service_cls()
        caps = McpCapabilities(**{capability_name: True})
        client_a = _make_client(capabilities=caps, response=payload_1)
        client_b = _make_client(capabilities=caps, response=payload_1)

        discover = getattr(service, discover_method)
        await discover("srv_a", client_a)
        await discover("srv_b", client_b)

        service.invalidate_cache("srv_a")
        assert "srv_a" not in service._cache
        assert "srv_b" in service._cache

        # Invalidating a missing server is a no-op.
        service.invalidate_cache("nonexistent")

        service.invalidate_all()
        assert len(service._cache) == 0

    @pytest.mark.parametrize("capabilities", [None, McpCapabilities()])
    async def test_missing_or_disabled_capability_raises_exact_runtime_error(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
        capabilities: McpCapabilities | None,
    ) -> None:
        service = service_cls()
        client = _make_client(capabilities=capabilities, response=payload_1)
        discover = getattr(service, discover_method)

        with pytest.raises(
            RuntimeError,
            match=f"^Server my_srv does not support {capability_name}$",
        ):
            await discover("my_srv", client)

    async def test_malformed_items_are_skipped_with_warning(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        service = service_cls()
        caps = McpCapabilities(**{capability_name: True})
        client = _make_client(capabilities=caps, response=partial_payload)

        discover = getattr(service, discover_method)
        with caplog.at_level("WARNING"):
            items = await discover("srv", client)

        assert len(items) == 1
        assert "Failed to parse" in caplog.text

    async def test_rpc_error_is_reraised_and_not_cached(
        self,
        service_cls: type[_BaseDiscoveryService[Any]],
        discover_method: str,
        capability_name: str,
        rpc_method: str,
        notification_topic: str,
        payload_1: dict[str, Any],
        payload_2: dict[str, Any],
        partial_payload: dict[str, Any],
        id_getter: Callable[[Any], str],
    ) -> None:
        service = service_cls()
        caps = McpCapabilities(**{capability_name: True})
        client = _make_client(capabilities=caps, side_effect=ConnectionError("boom"))
        discover = getattr(service, discover_method)

        with pytest.raises(ConnectionError, match="boom"):
            await discover("srv", client)

        assert "srv" not in service._cache


async def test_read_resource_preserves_capability_check_and_timeout() -> None:
    service = ResourceDiscovery()
    no_caps_client = _make_client(capabilities=McpCapabilities(resources=False))
    with pytest.raises(RuntimeError, match="^Server srv does not support resources$"):
        await service.read_resource("srv", no_caps_client, "demo://note")

    client = _make_client(
        capabilities=McpCapabilities(resources=True),
        response={"contents": [{"text": "hello"}]},
    )
    result = await service.read_resource("srv", client, "demo://note")
    assert result == {"contents": [{"text": "hello"}]}
    client.request.assert_awaited_once_with(
        "resources/read", params={"uri": "demo://note"}, timeout=60.0
    )


async def test_get_prompt_preserves_capability_check_and_timeout() -> None:
    service = PromptDiscovery()
    no_caps_client = _make_client(capabilities=McpCapabilities(prompts=False))
    with pytest.raises(RuntimeError, match="^Server srv does not support prompts$"):
        await service.get_prompt("srv", no_caps_client, "greet")

    client = _make_client(
        capabilities=McpCapabilities(prompts=True),
        response={"messages": [{"role": "user", "content": {"text": "hi"}}]},
    )
    result = await service.get_prompt("srv", client, "greet", arguments={"who": "Ann"})
    assert result == {"messages": [{"role": "user", "content": {"text": "hi"}}]}
    client.request.assert_awaited_once_with(
        "prompts/get",
        params={"name": "greet", "arguments": {"who": "Ann"}},
        timeout=30.0,
    )
