# ADR-066: Workflow Steps Can Call MCP Tools

- **Status:** Proposed (merging this record accepts it)
- **Date:** 2026-12-27
- **Related:** ADR-047 (structural tool approval gate), ADR-041 (approval timeout), ADR-065 (MCP client protocol and HTTP)

## Context

The runtime has an MCP client, but no workflow can use it. A step already has two
controls on its tools: the `tools:` list in the YAML, and the approval gate, which denies
a high-impact call when nothing is registered to approve it. MCP tools should go through
both, on the native engine and on LangGraph, without a second set of rules.

Two things make an MCP tool different from a built-in one:

- **We do not know what it does.** The server supplies the name, the description and the
  schema, and the call runs code or reaches data that we do not control.
- **Listing the tools already runs something.** A stdio server is a command from
  `.mcp.json`, and the loader reads that file from the current folder. If a workflow
  could start a server freely, a cloned repository could run any command by shipping a
  workflow and a `.mcp.json`.

## Decision

1. **A step names each MCP tool** as `mcp_<server>_<tool>` in its `tools:` list. A step
   without a list never gets one, even when an approval provider is registered.
2. **Every MCP call needs approval.** The wrapper is a `BaseTool` with
   `requires_approval` fixed to true, so the gate from ADR-047 runs before each call and
   denies it when no provider is registered.
3. **Using a server needs approval too.** Before the runtime starts or contacts a server
   for a workflow, it asks the same provider about `mcp_server:<server>`, and shows the
   command or the URL. It asks once per process for each server configuration. With no
   provider registered, nothing starts.
4. **A step fails when a named MCP tool is not available**, and the error says why. The
   native engine only logs a warning for an unknown built-in tool, but a step that was
   written around a remote tool would then answer without it.
5. **One background thread owns the connections.** The native engine is async and the
   LangGraph tools are sync, so both hand their requests to one event loop. A server that
   stopped is connected again on the next call.
6. **The model sees the server's JSON Schema unchanged**, and arguments are checked
   against it before the call. On LangGraph the result is treated like web content, so it
   is withheld when the injection check fails. The native engine already checks every
   tool result.

## Consequences

- A policy that approves by name needs two entries, for example
  `PolicyApprovalProvider(frozenset({"mcp_server:files", "mcp_files_read"}))`.
- There is no dashboard prompt for these approvals yet. Until there is, an operator
  registers a provider in code, as for every other gated tool.
- With `AGENTIC_NO_LLM=1` no server is contacted, because the placeholder model calls no
  tools.
- `GET /api/tools` does not list MCP tools, because that would mean starting the servers.
- The approval request shows a server's arguments and URL, so secrets belong in `env` or
  `headers`. Those are shown by name only.

## Alternatives considered

- **Add MCP tools to the global tool registry.** Steps without a `tools:` list would then
  be offered every MCP tool as soon as a provider is registered.
- **A setting that lists the servers workflows may use.** It would be a second allowlist
  next to the approval gate, with its own rules to learn.
- **Trust read-only hints from the server.** The specification says these hints come from
  the server and must not be trusted unless the server is.
