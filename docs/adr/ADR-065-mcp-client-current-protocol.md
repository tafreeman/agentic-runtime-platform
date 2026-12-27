# ADR-065: The MCP Client Speaks Current MCP and Streamable HTTP

- **Status:** Proposed (merging this record accepts it)
- **Date:** 2026-12-27
- **Related:** ADR-047 (structural tool approval gate), ADR-058 (Claude subscription backend)

## Context

The client in `agentic_v2/integrations/mcp/` asks every server for protocol version
2024-11-05 and connects over stdio or WebSocket. Both choices are now a problem:

- Remote MCP servers use streamable HTTP, which the client cannot speak. An entry with
  `type: http` was parsed as a WebSocket entry and always failed to connect.
- The current specification is [2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/changelog).
  It removes the `initialize` handshake and HTTP sessions, and each request carries its
  own version and capabilities. A server that supports only this version rejects us.
- Most servers still use the handshake versions, 2024-11-05 to 2025-11-25, and they must
  keep working.

There were two ways to get there: move to the official Python SDK, or extend our client.

| Question | Official SDK 2.x | Extend our client |
| --- | --- | --- |
| Current and older protocols | Yes, `Client(mode="auto")` | About 250 lines for the part we use |
| Dependencies | `mcp` 2.x brings `httpx2`, `starlette`, `uvicorn`, `sse-starlette`, `pyjwt` and `python-multipart` | None, because `httpx` is a base dependency |
| Effect on other extras | The lock has `claude-agent-sdk` 0.2.121, which requires `mcp<2`, so the `claude` extra has to move first | None |
| SSRF guard | Needs a custom `httpx2` transport that dials the checked address | Same `pin_request_target` call as the other HTTP tools |
| WebSocket | Not in SDK 2.x, so we keep our own transport beside it or drop the feature | Unchanged |
| Upkeep | The SDK follows the specification | We follow it ourselves |
| OAuth, change subscriptions, client input requests | Included | Not included |

## Decision

1. **Extend our client now.** The change stays inside the protocol and transport layers,
   adds no dependency and leaves the `claude` extra alone. `McpProtocolClient` stays the
   only class that discovery and the adapters see, so the SDK can replace what is behind
   it later without touching them.
2. **Ask for the current protocol first.** `initialize()` sends `server/discover` at
   2026-07-28. A server that answers with a version we know is used without a handshake.
   Any other answer, or no answer within ten seconds, means an older server, and the
   client performs the `initialize` handshake at 2025-11-25 and accepts any handshake
   version back. These are the detection rules in the
   [specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning).
3. **Do not lose servers that exit on the first question.** Some older servers stop when
   the first message is not `initialize`. When the connection closes during the first
   question, the connection manager retries with the handshake alone.
4. **Add `transports/http.py`.** It sends each message as one POST and reads a JSON or an
   event-stream answer. For older servers it keeps the session id and ends the session
   on close. For the current protocol it adds the required `Mcp-Method`, `Mcp-Name` and
   `Mcp-Param-*` headers, and drops a tool whose header annotations are invalid.
5. **Guard every request.** Each POST passes the shared SSRF guard and dials the address
   that the guard checked. Redirects are refused, and proxy settings in the environment
   are ignored. Private and loopback addresses stay blocked unless
   `AGENTIC_BLOCK_PRIVATE_IPS=false`, as they are for WebSocket.
6. **Declare no client capabilities.** The runtime has no way to answer a server that asks
   for user input or a model call, so a result that asks for input is an error.

## Consequences

- `type: http` in `.mcp.json` now means streamable HTTP. `type: sse` is treated the same
  way, because the older HTTP+SSE transport is deprecated and is not implemented.
- Connecting to an older server costs one extra message, and up to ten seconds with one
  that ignores the question.
- We own the wire code. There have been five protocol versions since November 2024, so
  each new version needs a check here.
- The client does not open change subscriptions, resume a broken stream, sign in with
  OAuth or read past the first page of a list. Lists refresh after five minutes, and a
  broken stream fails that one request.

Move to the SDK when we need OAuth or client input requests, or when the next protocol
version changes the transport again. The `claude` extra has to allow `mcp` 2.x first,
which newer `claude-agent-sdk` releases do.
