"""Shared base class for MCP discovery services.

Provides TTL-cached listing with client-identity invalidation on reconnect,
capability validation, per-item parsing, and notification-driven cache
invalidation.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Generic, TypeVar

from cachetools import TTLCache

from agentic_v2.integrations.mcp.protocol.client import McpProtocolClient

logger = logging.getLogger(__name__)

T = TypeVar("T")


class _BaseDiscoveryService(ABC, Generic[T]):
    """Package-private base class for MCP discovery services.

    Subclasses configure capability, RPC, logging, and notification metadata
    via class attributes and implement :meth:`_parse_item` to convert raw
    server dictionaries into typed descriptors.
    """

    # Cache and RPC configuration
    CACHE_MAX_SIZE: ClassVar[int] = 100
    CACHE_TTL_SECONDS: ClassVar[int] = 300  # 5 minutes TTL as fallback
    LIST_TIMEOUT_SECONDS: ClassVar[float] = 30.0

    # Subclass configuration
    _capability_attr: ClassVar[str]
    _rpc_method: ClassVar[str]
    _response_key: ClassVar[str]
    _notification_topic: ClassVar[str]
    _item_label: ClassVar[str]
    _items_label: ClassVar[str]
    _item_id_key: ClassVar[str] = "name"

    def __init__(self) -> None:
        """Initialize discovery service with a TTL cache keyed by server name."""
        self._cache: TTLCache[str, tuple[McpProtocolClient, list[T]]] = TTLCache(
            maxsize=self.CACHE_MAX_SIZE,
            ttl=self.CACHE_TTL_SECONDS,
        )

    @abstractmethod
    def _parse_item(self, item_data: dict[str, Any]) -> T:
        """Parse a single raw item dictionary into a typed descriptor."""

    async def _discover(
        self,
        server_name: str,
        client: McpProtocolClient,
    ) -> list[T]:
        """Discover descriptors from an MCP server with client-aware caching.

        Args:
            server_name: Server name (for cache key and logging)
            client: Connected protocol client

        Returns:
            List of parsed descriptors

        Raises:
            RuntimeError: If server doesn't support the required capability
        """
        # Check capability
        if not client.capabilities or not getattr(
            client.capabilities, self._capability_attr, False
        ):
            raise RuntimeError(
                f"Server {server_name} does not support {self._capability_attr}"
            )

        # Check cache. A new connection lists again: the server may have
        # changed, and the HTTP transport learns its headers from the listing.
        entry: tuple[McpProtocolClient, list[T]] | None = self._cache.get(server_name)
        if entry is not None:
            cached_client, cached = entry
            if cached_client is client:
                logger.debug(f"Using cached {self._items_label} for {server_name}")
                return cached

        # Fetch from server
        logger.info(f"Fetching {self._items_label} from {server_name}")
        try:
            response = await client.request(
                self._rpc_method, timeout=self.LIST_TIMEOUT_SECONDS
            )
            items_data = response.get(self._response_key, [])

            # Parse into descriptors
            items: list[T] = []
            for item_data in items_data:
                try:
                    items.append(self._parse_item(item_data))
                except Exception as e:
                    item_id = (
                        item_data.get(self._item_id_key, "unknown")
                        if isinstance(item_data, dict)
                        else "unknown"
                    )
                    logger.warning(f"Failed to parse {self._item_label} {item_id}: {e}")

            # Cache result alongside the client identity
            self._cache[server_name] = (client, items)
            logger.info(
                f"Discovered {len(items)} {self._items_label} from {server_name}"
            )

            return items

        except Exception as e:
            logger.error(f"Failed to fetch {self._items_label} from {server_name}: {e}")
            raise

    def invalidate_cache(self, server_name: str) -> None:
        """Invalidate cached descriptors for a server.

        Called when server sends its list_changed notification.

        Args:
            server_name: Server to invalidate
        """
        if server_name in self._cache:
            del self._cache[server_name]
            logger.info(f"Invalidated {self._item_label} cache for {server_name}")

    def invalidate_all(self) -> None:
        """Clear all cached descriptors."""
        self._cache.clear()
        logger.info(f"Cleared all {self._item_label} caches")

    def register_client_notification_handlers(
        self,
        server_name: str,
        client: McpProtocolClient,
    ) -> None:
        """Register notification handlers for cache invalidation.

        Args:
            server_name: Server name
            client: Protocol client to register handlers on
        """

        def on_list_changed(params: dict[str, Any]) -> None:
            logger.info(
                f"{self._items_label.capitalize()} changed notification from {server_name}"
            )
            self.invalidate_cache(server_name)

        client.register_notification_handler(self._notification_topic, on_list_changed)
        logger.debug(
            f"Registered {self._item_label} notification handler for {server_name}"
        )
