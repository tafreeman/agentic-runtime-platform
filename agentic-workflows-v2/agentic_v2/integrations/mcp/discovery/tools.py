"""Tool discovery service with LRU caching.

Fetches and caches tool lists from MCP servers, invalidating on server
notifications.
"""

from typing import Any, ClassVar

from agentic_v2.integrations.mcp.discovery._base import _BaseDiscoveryService
from agentic_v2.integrations.mcp.protocol.client import McpProtocolClient
from agentic_v2.integrations.mcp.types import McpToolDescriptor


class ToolDiscovery(_BaseDiscoveryService[McpToolDescriptor]):
    """Service for discovering tools from MCP servers.

    Features:
    - Fetches tools/list from servers with tool capability
    - LRU cache with TTL for performance
    - Automatic invalidation on notifications/tools/list_changed
    - Thread-safe cache operations
    """

    _capability_attr: ClassVar[str] = "tools"
    _rpc_method: ClassVar[str] = "tools/list"
    _response_key: ClassVar[str] = "tools"
    _notification_topic: ClassVar[str] = "notifications/tools/list_changed"
    _item_label: ClassVar[str] = "tool"
    _items_label: ClassVar[str] = "tools"
    _item_id_key: ClassVar[str] = "name"

    def _parse_item(self, item_data: dict[str, Any]) -> McpToolDescriptor:
        """Parse a raw tool dictionary into an McpToolDescriptor."""
        return McpToolDescriptor(
            name=item_data["name"],
            description=item_data.get("description"),
            input_schema=item_data.get("inputSchema", {}),
        )

    async def discover_tools(
        self,
        server_name: str,
        client: McpProtocolClient,
    ) -> list[McpToolDescriptor]:
        """Discover tools from an MCP server.

        Args:
            server_name: Server name (for cache key)
            client: Connected protocol client

        Returns:
            List of tool descriptors

        Raises:
            RuntimeError: If server doesn't support tools capability
        """
        return await self._discover(server_name, client)
