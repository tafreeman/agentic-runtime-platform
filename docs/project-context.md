# Project context

A compact orientation page for tools and contributors that need the working
rules before reading source. It avoids counts that become stale. For what the
repository contains, the package map, and entry points, see the
[project overview](project-overview.md).

## Architecture rules

- Keep package boundaries intact.
- The runtime and evaluation package consume `agentic-runtime-tools` as an installed
  package.
- Do not add source-path imports between packages.
- The native and LangGraph engines are both active.
- Native runs runtime-built `DAG` and `Pipeline` objects; LangGraph runs named
  YAML workflows by default. Their behavior is not identical in every case.
- Pydantic is the Python wire-format source of truth.
- Committed JSON Schemas generate the dashboard's TypeScript types.
- Secrets stay in environment variables or the secret-provider layer.
- File, shell, HTTP, and high-risk tool access must have explicit boundaries.
- Accepted ADRs are historical records; supersede them with a new ADR rather
  than rewriting the old decision.

## CLI commands

```text
agentic run
agentic compare
agentic orchestrate
agentic resume
agentic list
agentic validate
agentic serve
agentic version
agentic devex
```

There is no `agentic eval` command. Offline evaluation uses `agentic-v2-eval`;
server evaluation uses `/api/eval/*` and run evaluation routes. The default `run`
adapter is `langchain`. `agentic serve` defaults to port `8000`; the combined
development environment uses backend port `8010` and UI port `5173`.

## Configuration

Settings load from constructor overrides, environment variables, `.env`, and
model defaults in that order. Some credentials are read again at call time
through the secret-provider layer. Do not copy quotas or provider availability
into documentation.

## Where to find things

| Question | Source |
|---|---|
| How do I install and run it? | `docs/getting-started/` |
| What should a contributor run? | `CONTRIBUTING.md` |
| What commands exist? | `docs/cli-reference.md` |
| What are the package boundaries? | `docs/ARCHITECTURE.md` |
| What does the server expose? | `docs/api-contracts-runtime.md` |
| Which settings are current? | `.env.example` (safe template) and `docs/configuration.md` |
| What is not supported? | `docs/KNOWN_LIMITATIONS.md` |
| Which decisions were accepted? | `docs/adr/ADR-INDEX.md` |

Use current code, package manifests, the OpenAPI document, and CI workflows to
verify facts that can drift.
