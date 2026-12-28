"""Prompt discovery service with LRU caching.

Fetches and caches prompt lists from MCP servers, invalidating on server
notifications.
"""

import logging
from typing import Any, ClassVar

from agentic_v2.integrations.mcp.discovery._base import _BaseDiscoveryService
from agentic_v2.integrations.mcp.protocol.client import McpProtocolClient
from agentic_v2.integrations.mcp.types import McpPromptDescriptor

logger = logging.getLogger(__name__)


class PromptDiscovery(_BaseDiscoveryService[McpPromptDescriptor]):
    """Service for discovering prompts from MCP servers.

    Features:
    - Fetches prompts/list from servers with prompt capability
    - LRU cache with TTL for performance
    - Automatic invalidation on notifications/prompts/list_changed
    - Thread-safe cache operations
    """

    _capability_attr: ClassVar[str] = "prompts"
    _rpc_method: ClassVar[str] = "prompts/list"
    _response_key: ClassVar[str] = "prompts"
    _notification_topic: ClassVar[str] = "notifications/prompts/list_changed"
    _item_label: ClassVar[str] = "prompt"
    _items_label: ClassVar[str] = "prompts"
    _item_id_key: ClassVar[str] = "name"

    def _parse_item(self, item_data: dict[str, Any]) -> McpPromptDescriptor:
        """Parse a raw prompt dictionary into an McpPromptDescriptor."""
        return McpPromptDescriptor(
            name=item_data["name"],
            description=item_data.get("description"),
            arguments=item_data.get("arguments", []),
        )

    async def discover_prompts(
        self,
        server_name: str,
        client: McpProtocolClient,
    ) -> list[McpPromptDescriptor]:
        """Discover prompts from an MCP server.

        Args:
            server_name: Server name (for cache key)
            client: Connected protocol client

        Returns:
            List of prompt descriptors

        Raises:
            RuntimeError: If server doesn't support prompts capability
        """
        return await self._discover(server_name, client)

    async def get_prompt(
        self,
        server_name: str,
        client: McpProtocolClient,
        prompt_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Get a specific prompt from an MCP server.

        Args:
            server_name: Server name (for logging)
            client: Connected protocol client
            prompt_name: Prompt name to retrieve
            arguments: Optional arguments for parameterized prompts

        Returns:
            Prompt content (structure varies by prompt)

        Raises:
            RuntimeError: If server doesn't support prompts
        """
        # Check capability
        if not client.capabilities or not client.capabilities.prompts:
            raise RuntimeError(f"Server {server_name} does not support prompts")

        logger.debug(f"Getting prompt {prompt_name} from {server_name}")
        try:
            params: dict[str, Any] = {"name": prompt_name}
            if arguments:
                params["arguments"] = arguments

            response: dict[str, Any] = await client.request(
                "prompts/get",
                params=params,
                timeout=30.0,
            )
            return response

        except Exception as e:
            logger.error(f"Failed to get prompt {prompt_name} from {server_name}: {e}")
            raise
