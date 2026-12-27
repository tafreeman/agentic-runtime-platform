"""MCP tools for workflow steps, on both engines.

A step names a tool as ``mcp_<server>_<tool>``. :func:`load_mcp_tools` finds it
on a server from ``.mcp.json`` and wraps it as a runtime ``BaseTool``, so every
call passes the approval gate. Using a server at all needs approval as well,
because a stdio server is a command that the configuration names. See ADR-066.
"""

from __future__ import annotations

import asyncio
import atexit
import logging
import re
import threading
from collections.abc import Coroutine, Sequence
from typing import Any, TypeVar
from urllib.parse import urlsplit

from agentic_v2.governance import approval
from agentic_v2.integrations.mcp.adapters.tool_adapter import McpToolAdapter
from agentic_v2.integrations.mcp.config import McpConfigLoader
from agentic_v2.integrations.mcp.discovery.tools import ToolDiscovery
from agentic_v2.integrations.mcp.error_envelope import ToolResultEnvelope
from agentic_v2.integrations.mcp.protocol.client import (
    McpProtocolClient,
    McpProtocolError,
)
from agentic_v2.integrations.mcp.runtime.manager import McpConnectionManager
from agentic_v2.integrations.mcp.types import McpServerConfig, McpToolDescriptor
from agentic_v2.settings import is_agentic_no_llm_enabled
from agentic_v2.tools.base import BaseTool, ToolResult

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

_CLOSE_TIMEOUT_SEC = 10.0


class McpToolUnavailableError(ValueError):
    """Raised when a step names an MCP tool that it cannot have."""


def _safe(name: str) -> str:
    """Return *name* with only the characters that model providers accept."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


class McpWorkflowTool(BaseTool):
    """One tool of an MCP server. Every call needs approval."""

    def __init__(self, server: McpServerConfig, descriptor: McpToolDescriptor) -> None:
        super().__init__()
        self._server = server
        self._descriptor = descriptor

    @property
    def name(self) -> str:
        return _safe(f"mcp_{self._server.name}_{self._descriptor.name}")

    @property
    def description(self) -> str:
        return self._descriptor.description or (
            f"Tool '{self._descriptor.name}' from MCP server '{self._server.name}'"
        )

    @property
    def parameters(self) -> dict[str, Any]:
        """The top-level parameters, for display. ``input_schema`` is complete."""
        schema = self._descriptor.input_schema
        required = schema.get("required") or ()
        return {
            name: {
                **(spec if isinstance(spec, dict) else {}),
                "required": name in required,
            }
            for name, spec in (schema.get("properties") or {}).items()
        }

    @property
    def input_schema(self) -> dict[str, Any]:
        """The server's JSON Schema, unchanged."""
        return self._descriptor.input_schema or {"type": "object"}

    @property
    def requires_approval(self) -> bool:
        return True

    def validate_parameters(self, **kwargs: Any) -> tuple[bool, str | None]:
        """Leave the check to :meth:`execute`, which uses the whole schema."""
        return True, None

    async def execute(self, **kwargs: Any) -> ToolResult:
        """Call the tool on its server."""
        envelope = await _on_connection_loop(
            _connections().call(self._server, self._descriptor.name, kwargs)
        )
        if envelope.is_error:
            return ToolResult(
                success=False,
                error=envelope.text,
                tool_name=self.name,
                metadata={"retryable": envelope.is_retryable},
            )
        return ToolResult(success=True, data=envelope.text, tool_name=self.name)


async def load_mcp_tools(names: Sequence[str]) -> list[BaseTool]:
    """Return the MCP tools that a step names, asking before a server is used.

    Args:
        names: Tool names from the step's ``tools:`` list. All must start with
            ``mcp_``.

    Returns:
        One tool per name, or none while ``AGENTIC_NO_LLM`` is on, because the
        placeholder model calls no tools.

    Raises:
        McpToolUnavailableError: If a server is not configured, not approved or
            not reachable, or does not have the tool.
    """
    if not names or is_agentic_no_llm_enabled():
        return []
    connections = _connections()
    tools: dict[str, BaseTool] = {}
    for name in names:
        server = connections.find_server(name)
        await _require_server_approval(server, connections)
        try:
            offered = await _on_connection_loop(connections.list_tools(server))
        except Exception as e:
            raise McpToolUnavailableError(
                f"Cannot use MCP tool '{name}': {type(e).__name__}: {e}"
            ) from e
        matches = [
            tool
            for tool in (McpWorkflowTool(server, descriptor) for descriptor in offered)
            if tool.name == _safe(name)
        ]
        if len(matches) != 1:
            problem = "has no tool" if not matches else "has more than one tool"
            raise McpToolUnavailableError(
                f"MCP server '{server.name}' {problem} that is named '{name}'. "
                f"It offers {len(offered)} tools."
            )
        tools[matches[0].name] = matches[0]
    return list(tools.values())


def close_mcp_connections() -> None:
    """Disconnect every server and stop the background thread."""
    global _shared
    with _shared_lock:
        connections, _shared = _shared, None
    if connections:
        connections.close()


# ---------------------------------------------------------------------------
# Approval for using a server
# ---------------------------------------------------------------------------


class _ServerGate:
    """What the approval gate inspects before a server is used."""

    requires_approval = True


def _describe(server: McpServerConfig) -> dict[str, Any]:
    """Return what an operator needs to judge *server*, without its secrets."""
    if server.stdio:
        return {
            "command": server.stdio.command,
            "args": server.stdio.args,
            "env": sorted(server.stdio.env or {}),
        }
    remote = server.http or server.websocket
    if remote is None:
        return {}
    url = urlsplit(remote.url)
    shown = url._replace(netloc=url.netloc.rpartition("@")[2], query="", fragment="")
    return {"url": shown.geturl(), "headers": sorted(remote.headers or {})}


async def _require_server_approval(
    server: McpServerConfig, connections: _Connections
) -> None:
    """Ask the approval provider about *server*, once per configuration.

    Raises:
        McpToolUnavailableError: If the answer is no, or nobody can answer.
    """
    key = server.model_dump_json()
    if key in connections.approved:
        return
    gate_name = f"mcp_server:{server.name}"
    outcome = await approval.evaluate_tool_approval(
        tool=_ServerGate(),
        tool_name=gate_name,
        tool_args=_describe(server),
        call_id=gate_name,
        agent_or_step=None,
    )
    if not outcome.allowed:
        raise McpToolUnavailableError(
            f"MCP server '{server.name}' was not used: {outcome.error_message}"
        )
    connections.approved.add(key)


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------


class _Connections:
    """The MCP connections of this process, on their own event loop.

    A connection belongs to the loop that opened it, while steps run on
    several: the native engine's loop, and a short-lived one for each sync
    LangGraph call. The coroutines here therefore run only on ``loop``.
    """

    def __init__(self) -> None:
        self.approved: set[str] = set()
        self._servers = McpConfigLoader().get_enabled()
        self._manager = McpConnectionManager()
        self._discovery = ToolDiscovery()
        self._clients: dict[str, McpProtocolClient] = {}
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self.loop.run_forever, name="mcp-connections", daemon=True
        )
        self._thread.start()

    def find_server(self, tool_name: str) -> McpServerConfig:
        """Return the configured server that *tool_name* belongs to.

        Raises:
            McpToolUnavailableError: If no enabled server matches.
        """
        # The longest name wins, so "mcp_git_hub_x" goes to "git_hub" over "git".
        for server in sorted(self._servers, key=lambda s: len(s.name), reverse=True):
            if _safe(tool_name).startswith(_safe(f"mcp_{server.name}_")):
                return server
        known = ", ".join(sorted(server.name for server in self._servers)) or "none"
        raise McpToolUnavailableError(
            f"There is no enabled MCP server for tool '{tool_name}'. "
            f"Enabled in .mcp.json: {known}."
        )

    async def list_tools(self, server: McpServerConfig) -> list[McpToolDescriptor]:
        """Return the tools that *server* offers now."""
        _, tools = await self._connect(server)
        return tools

    async def call(
        self, server: McpServerConfig, tool: str, arguments: dict[str, Any]
    ) -> ToolResultEnvelope:
        """Call *tool*, connecting again first if the server stopped."""
        client, tools = await self._connect(server)
        for descriptor in tools:
            if descriptor.name == tool:
                adapter = McpToolAdapter(server.name, descriptor, client)
                return await adapter.execute_envelope(arguments)
        return ToolResultEnvelope.failure(
            f"MCP server '{server.name}' no longer offers '{tool}'"
        )

    async def _connect(
        self, server: McpServerConfig
    ) -> tuple[McpProtocolClient, list[McpToolDescriptor]]:
        """Return a live connection and its tools.

        A server that has stopped can still look connected until the first
        request, so a listing that finds the connection closed is tried again
        on a new one. A tool call is never repeated.
        """
        try:
            return await self._connect_once(server)
        except McpProtocolError:
            client = self._clients.get(server.name)
            if client is None or client.is_initialized:
                raise
        return await self._connect_once(server)

    async def _connect_once(
        self, server: McpServerConfig
    ) -> tuple[McpProtocolClient, list[McpToolDescriptor]]:
        client = await self._manager.connect(server)
        if self._clients.get(server.name) is not client:
            # A new connection may be to a server that has changed.
            self._clients[server.name] = client
            self._discovery.invalidate_cache(server.name)
            self._discovery.register_client_notification_handlers(server.name, client)
        return client, await self._discovery.discover_tools(server.name, client)

    def close(self) -> None:
        """Disconnect every server and stop the loop."""
        future = asyncio.run_coroutine_threadsafe(
            self._manager.disconnect_all(), self.loop
        )
        try:
            future.result(_CLOSE_TIMEOUT_SEC)
        except Exception:
            logger.warning("Could not close every MCP connection", exc_info=True)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(_CLOSE_TIMEOUT_SEC)


_shared: _Connections | None = None
_shared_lock = threading.Lock()


def _connections() -> _Connections:
    """Return this process's connections, reading ``.mcp.json`` on first use."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = _Connections()
        return _shared


async def _on_connection_loop(coroutine: Coroutine[Any, Any, _T]) -> _T:
    """Run *coroutine* on the connections' loop and wait for it from this one."""
    future = asyncio.run_coroutine_threadsafe(coroutine, _connections().loop)
    return await asyncio.wrap_future(future)


atexit.register(close_mcp_connections)
