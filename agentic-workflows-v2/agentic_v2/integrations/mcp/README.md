# MCP client library

This package implements a Model Context Protocol (MCP) client for Python code in the
runtime package, so your code can call tools that a separate server provides. It can
load server configuration, connect over stdio, streamable HTTP or WebSocket, discover
capabilities, call tools, and control output size.

Workflow steps use this client when they name an MCP tool, as
[Workflow authoring](../../../../docs/WORKFLOW_AUTHORING.md#mcp-tools) explains. The rest
of this page is for Python code that uses the client directly, without the approval gate.

Install the `mcp` extra first, because the connection manager imports the WebSocket
transport and needs `websockets` even if you never use one. From the
repository root:

```powershell
python -m pip install -e . -e "./agentic-workflows-v2[mcp]"
```

## Supported transports

| Configuration type | Current behavior |
| --- | --- |
| `stdio` | Starts a subprocess and exchanges JSON-RPC messages |
| `http` | Sends each message as an HTTP POST to a streamable HTTP endpoint |
| `ws` | Connects to a `ws://` or `wss://` endpoint |

For a server with a URL, the scheme picks the transport: `ws://` and `wss://` mean
WebSocket, whatever the type says. `sse` is read as `http`, because the older HTTP+SSE
transport is deprecated and not implemented.

A stdio or HTTP message can be at most 16 MiB.

### Where HTTP and WebSocket requests may go

Both transports check the address with the runtime's SSRF guard and then connect to the
address that was checked. Private and loopback addresses are blocked, so set
`AGENTIC_BLOCK_PRIVATE_IPS=false` to use a server on your own machine or network. Cloud
metadata addresses stay blocked. HTTP redirects are refused, and proxy settings in the
environment are ignored.

### Protocol versions

The client works with servers from protocol version `2024-11-05` up to `2026-07-28`. It
asks for `2026-07-28` first, which has no handshake. A server that lacks it gets the
`initialize` handshake instead, at `2025-11-25` or the older version it answers with.

A server that ignores the first question costs ten seconds. The handshake times out after
30 seconds, and the manager then retries with a new connection. `client.protocol_version`
says which version is in use. [ADR-065](../../../../docs/adr/ADR-065-mcp-client-current-protocol.md)
explains these choices.

The client does not sign in with OAuth, resume a broken event stream, open a
`subscriptions/listen` stream or answer a server that asks for user input. It reads only
the first page of a tool, resource or prompt list.

## Configuration

Servers are declared in JSON, and the loader reads two files in this order:

1. the user file `~/.mcp.json`;
2. the workspace file `.mcp.json`.

Workspace entries replace user entries with the same server name. This example
declares one server for each supported transport:

```json
{
  "servers": {
    "workspace_files": {
      "type": "stdio",
      "command": "npx",
      "args": [
        "-y",
        "@modelcontextprotocol/server-filesystem",
        "C:\\work\\allowed-data"
      ],
      "enabled": true
    },
    "remote_ws": {
      "type": "ws",
      "url": "wss://mcp.example.com/socket",
      "headers": {
        "Authorization": "Bearer ${MCP_TOKEN}"
      },
      "enabled": false
    },
    "remote_http": {
      "type": "http",
      "url": "https://mcp.example.com/mcp",
      "headers": {
        "Authorization": "Bearer ${MCP_TOKEN}"
      },
      "enabled": false
    }
  }
}
```

Variable expansion accepts `${NAME}`, `${env:NAME}`, and `${input:NAME}`, and
missing values remain unexpanded and produce a warning. Do not commit tokens
or other credentials to `.mcp.json`.

A stdio server inherits only basic system variables, not your API keys, so put any
other variable it needs in the entry's `env` object.

Once the file is in place, load the enabled configurations:

```python
from agentic_v2.integrations.mcp import McpConfigLoader

loader = McpConfigLoader(workspace_root=r"C:\work\project")
configs = loader.get_enabled()
```

Invalid server entries are logged and skipped, so check the returned list instead
of assuming every configured server loaded.

## Connect and discover tools

With a configuration loaded, connect to the server, ask it which tools it offers, and
wrap one in an adapter you can call:

```python
from agentic_v2.integrations.mcp.adapters import McpToolAdapter
from agentic_v2.integrations.mcp.discovery import ToolDiscovery
from agentic_v2.integrations.mcp.runtime.manager import McpConnectionManager

manager = McpConnectionManager()
discovery = ToolDiscovery()

try:
    config = configs[0]
    client = await manager.connect(config)
    tools = await discovery.discover_tools(config.name, client)

    adapter = McpToolAdapter(
        server_name=config.name,
        tool_descriptor=tools[0],
        client=client,
    )
    result_text = await adapter.execute({"path": "README.md"})
finally:
    await manager.disconnect_all()
```

Discovery checks the capabilities that the server declared when you connected, and
tool, resource, and prompt lists use a five-minute cache. A server that uses the
handshake can announce list changes, so register each discovery service's notification
handlers. Over HTTP those announcements arrive only with the answer to a request.

## Tool result contract

`McpToolAdapter` wraps a remote tool in a model-facing interface. It:

- prefixes the local name as `mcp_<server>_<tool>`;
- preserves the server's input JSON Schema;
- applies a 120-second default call timeout;
- formats text, image metadata, and resource content;
- distinguishes a valid empty result from an error;
- converts protocol and tool failures into model-facing error text.

Use `execute_envelope()` when the caller needs structured error fields:

```python
envelope = await adapter.execute_envelope(arguments)
if envelope.is_error:
    print(envelope.error_category, envelope.is_retryable)
```

The adapter catches call failures so they can be returned to a model, but connection
and discovery methods can still raise, so handle those at the integration boundary.

## Resources and prompts

The discovery package also provides:

- `ResourceDiscovery.discover_resources()` and `read_resource()`;
- `PromptDiscovery.discover_prompts()` and `get_prompt()`;
- `McpResourceAdapter` meta-tools for listing and reading resources;
- `McpPromptAdapter` for retrieving a configured prompt.

Treat all remote content as untrusted input, because a server capability declaration
does not establish source trust or authorize a tool action.

## Large outputs

Two helpers deal with results that are too large to return to a model.
`ContextBudgetGuard` estimates size at roughly four characters per token, with a
default limit of 25,000 tokens that you can change with `MAX_MCP_OUTPUT_TOKENS`.
`McpOutputStorage` can save large text or binary results below
`.temp/mcp-outputs/` and return a workspace-relative pointer. The caller must
invoke these helpers, because `McpToolAdapter` does not automatically move every large
result to disk.

Output files may contain sensitive remote data, so apply workspace access
controls and an explicit retention policy.

## Package layout

| Directory | Responsibility |
| --- | --- |
| `transports/` | Stdio, streamable HTTP and WebSocket I/O |
| `protocol/` | Protocol versions, JSON-RPC messages, and timeouts |
| `runtime/` | Connection lifecycle, retry backoff, and auth suppression |
| `discovery/` | Tools, resources, and prompts |
| `adapters/` | Model-facing capability wrappers |
| `results/` | Context limits and disk-backed output |
| `config.py` | `.mcp.json` parsing and variable expansion |
| `workflow_tools.py` | MCP tools for workflow steps, behind the approval gate |
| `error_envelope.py` | Structured tool-result failures |

## Test

From the repository root:

```powershell
python -m pytest agentic-workflows-v2/tests/integrations/mcp -q
```

The tests use mocks, fixtures, and small local servers on this machine. Add an explicit opt-in
boundary before introducing tests that start external servers or use credentials.
