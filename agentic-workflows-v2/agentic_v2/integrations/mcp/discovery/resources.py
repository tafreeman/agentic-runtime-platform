"""Resource discovery service with LRU caching.

Fetches and caches resource lists from MCP servers, invalidating on
server notifications.
"""

import logging
from typing import Any, ClassVar

from agentic_v2.integrations.mcp.discovery._base import _BaseDiscoveryService
from agentic_v2.integrations.mcp.protocol.client import McpProtocolClient
from agentic_v2.integrations.mcp.types import McpResourceDescriptor

logger = logging.getLogger(__name__)


class ResourceDiscovery(_BaseDiscoveryService[McpResourceDescriptor]):
    """Service for discovering resources from MCP servers.

    Features:
    - Fetches resources/list from servers with resource capability
    - LRU cache with TTL for performance
    - Automatic invalidation on notifications/resources/list_changed
    - Thread-safe cache operations
    """

    _capability_attr: ClassVar[str] = "resources"
    _rpc_method: ClassVar[str] = "resources/list"
    _response_key: ClassVar[str] = "resources"
    _notification_topic: ClassVar[str] = "notifications/resources/list_changed"
    _item_label: ClassVar[str] = "resource"
    _items_label: ClassVar[str] = "resources"
    _item_id_key: ClassVar[str] = "uri"

    def _parse_item(self, item_data: dict[str, Any]) -> McpResourceDescriptor:
        """Parse a raw resource dictionary into an McpResourceDescriptor."""
        return McpResourceDescriptor(
            uri=item_data["uri"],
            name=item_data.get("name"),
            description=item_data.get("description"),
            mime_type=item_data.get("mimeType"),
        )

    async def discover_resources(
        self,
        server_name: str,
        client: McpProtocolClient,
    ) -> list[McpResourceDescriptor]:
        """Discover resources from an MCP server.

        Args:
            server_name: Server name (for cache key)
            client: Connected protocol client

        Returns:
            List of resource descriptors

        Raises:
            RuntimeError: If server doesn't support resources capability
        """
        return await self._discover(server_name, client)

    async def read_resource(
        self,
        server_name: str,
        client: McpProtocolClient,
        uri: str,
    ) -> dict[str, Any]:
        """Read a specific resource from an MCP server.

        Args:
            server_name: Server name (for logging)
            client: Connected protocol client
            uri: Resource URI to read

        Returns:
            Resource contents (structure varies by resource)

        Raises:
            RuntimeError: If server doesn't support resources
        """
        # Check capability
        if not client.capabilities or not client.capabilities.resources:
            raise RuntimeError(f"Server {server_name} does not support resources")

        logger.debug(f"Reading resource {uri} from {server_name}")
        try:
            response: dict[str, Any] = await client.request(
                "resources/read",
                params={"uri": uri},
                timeout=60.0,  # Resources can be large
            )
            return response

        except Exception as e:
            logger.error(f"Failed to read resource {uri} from {server_name}: {e}")
            raise
