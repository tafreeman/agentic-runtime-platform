# Architecture

This page explains how responsibility is divided across the repository and how a
workflow request moves through the runtime, so you know where to make a change.
The linked deep dives cover the implementation detail.

## Repository boundaries

| Area | Path | Owns |
|---|---|---|
| Shared Python code | repository root and `tools/` | Provider clients, benchmark utilities, and shared helpers |
| Runtime | `agentic-workflows-v2/` | Workflow loading, execution, agents, model routing, CLI, and server |
| Dashboard | `agentic-workflows-v2/ui/` | Browser UI for workflows, models, runs, and evaluations |
| Evaluation package | `agentic-v2-eval/` | Offline rubrics, evaluators, runners, metrics, and reports |

The root Python project installs as `agentic-runtime-tools`, and the runtime and
evaluation packages declare it as a dependency. They should import the installed
package rather than reach into the `tools/` source tree through relative path
manipulation.

The runtime and `agentic-v2-eval` use separate evaluation implementations:

- `agentic_v2/scoring/` scores saved runs for the runtime API and dashboard;
- `agentic-v2-eval` is a reusable offline package that consumes structured
  results.

The two implementations can exchange JSON data, so neither package needs to
import the other one.

## Request and execution flow

```mermaid
flowchart LR
    CLI["CLI"] --> ADAPTER["Adapter registry"]
    UI["Dashboard"] --> API["FastAPI"]
    CLIENT["Other clients"] --> API
    API --> ADAPTER
    ADAPTER --> NATIVE["Native engine"]
    ADAPTER --> GRAPH["LangGraph adapter"]
    NATIVE --> AGENT["Agents and tools"]
    GRAPH --> AGENT
    AGENT --> ROUTER["Model router"]
    ROUTER --> PROVIDER["Model providers"]
    NATIVE --> RESULT["Typed run result"]
    GRAPH --> RESULT
    RESULT --> STORE["Run storage"]
    STORE --> SCORE["Runtime scoring"]
    RESULT -. "JSON input" .-> EVAL["Offline evaluation package"]
```

The normal path is:

1. the CLI or API loads and validates a workflow;
2. the adapter registry selects `native` or `langchain`;
3. the engine schedules steps whose dependencies are complete;
4. a step invokes an agent, a deterministic tool, or both;
5. model-backed agents ask the router for an available model;
6. the engine emits typed events and builds a typed result; and
7. the server saves the result for later inspection or evaluation.

## Execution engines

The repository intentionally keeps two execution engines, and each one serves a
different kind of caller:

| Engine | Use |
|---|---|
| `native` | Kahn's-algorithm DAG executor with no LangGraph dependency; the engine for runtime-built `DAG` and `Pipeline` objects |
| `langchain` | LangGraph execution of named YAML workflows; the default for `agentic run` and `POST /api/run` |

The two engines do not behave identically in every case, for example in failure
propagation and in the tools registered for a step, so check engine support
instead of inferring it. `GET /api/adapters` lists the registered engines, and
`agentic compare` runs both adapters against the same input so you can compare
their behavior. The `/api/workflows/{name}/capabilities` route only reports the
input and output declarations that dataset matching uses, so it says nothing
about engine support.

`AdapterRegistry` is the component that discovers execution engines. At server
startup it validates the adapter selected by `AGENTIC_DEFAULT_ADAPTER`, so a
missing optional dependency is reported before the server accepts any work.

See [ADR-001](adr/ADR-001-002-003-architecture-decisions.md) and
[ADR-020](adr/ADR-020-langchain-adapter-eager-validation.md).

## Workflow and agent configuration

Named workflows are YAML files, so you can change what one does without editing
the engine that runs it. Each file defines:

- their input schema;
- steps and dependencies;
- the agent or deterministic role for each step;
- optional tools, persona, model settings, observers, and conditions; and
- output selection.

The loader turns this YAML into typed definitions and rejects invalid
dependencies and cycles. The runtime keeps model selection separate from
workflow structure, so a step requests a tier or a model, and the router then
resolves that request using environment pins, saved UI settings, provider
availability, health, and fallback chains.

Personas, which describe how an agent should behave, are Markdown prompt assets
under `agentic_v2/prompts/` rather than Python agent classes. See
[Workflow authoring](WORKFLOW_AUTHORING.md) and [Agents](deep-dive-agents.md).

## API and event contracts

Pydantic models under `agentic_v2/contracts/`, together with selected server
models, define the public wire format that API clients receive. The committed
JSON Schemas and the generated TypeScript types come from those models in this
order:

```text
Pydantic models -> committed JSON Schemas -> generated TypeScript
```

The dashboard imports the generated TypeScript instead of maintaining a separate
handwritten copy of the same types. CI regenerates these artifacts and fails when
they differ from the Python source.

Ordinary HTTP requests follow REST conventions, and workflow execution can also
stream over these transports:

- WebSocket for interactive execution and reconnect;
- server-sent events for chat and live run events; and
- normal HTTP for run creation and later retrieval.

The server applies authentication, rate limiting, sanitization, and CORS
(cross-origin resource sharing) at its boundary. See
[Runtime API contracts](api-contracts-runtime.md),
[Data models](data-models-runtime.md), and
[ADR-014](adr/ADR-014-pydantic-wire-format.md).

## Model routing

`SmartModelRouter` maps a requested capability tier to a model that is currently
available. It tracks provider health, observes retry guidance, applies
cooldowns, and tries the configured fallbacks when a model cannot be used. Redis
can share circuit-breaker state across workers, but when it is not configured or
cannot be used, routing state stays local to each process.

Provider credentials stay in environment variables or in the configured secret
provider. Saved UI settings may select endpoints and models, but they do not
return secret values.

See [Runtime architecture](architecture-runtime.md) and
[Configuration](configuration.md#model-providers).

## Persistence and shared state

Each kind of data has its own storage backend, and some of them are local to one
process:

| Data | Default behavior | Optional durable or shared behavior |
|---|---|---|
| Saved workflow runs | JSON files | Deployment-specific mounted storage |
| WebSocket replay | Configured replay store | SQLite or Redis |
| LangGraph checkpoints | In-memory (`MemorySaver`) | PostgreSQL via `AGENTIC_CHECKPOINTER_URL`, or a checkpointer injected by the caller |
| Model-router circuit state | Process-local | Redis |
| Authentication lockouts | Process-local | No shared backend |
| UI provider and tier settings | `.agentic_ui_settings.json` at the repository root (override with `AGENTIC_UI_SETTINGS_PATH`) | No remote settings backend |

Do not assume that configuring Redis makes every type of state shared between
workers, because authentication lockouts and saved UI settings have no shared
backend. See [Configuration](configuration.md#redis-and-replay-storage) for the
settings that select each backend.

## Core protocols

If you want to extend the runtime, start with the structural `typing.Protocol`
contracts in `agentic_v2/core/protocols.py`, which are the main extension points.

| Protocol | Responsibility |
|---|---|
| `ExecutionEngine` | Execute a compiled workflow |
| `SupportsStreaming` | Emit incremental execution events |
| `SupportsCheckpointing` | Save and resume execution state |
| `AgentProtocol` | Run one agent step and return a typed result |
| `ToolProtocol` | Invoke a tool exposed to an agent |
| `DetectorProtocol` | Inspect untrusted content |
| `MiddlewareProtocol` | Process an HTTP request and response |
| `VerifierProtocol` | Decide whether a step result is acceptable |
| `ExecutionContextLike` | Describe the execution context the other contracts take as `ctx`, so `core/` needs no import from `engine/` |

An implementation satisfies one of these contracts by having the matching
methods, so it does not need to inherit from a base class.
`scripts/check-doc-drift.py` checks that every protocol in the source remains
listed here.

## Where to read next

| Topic | Document |
|---|---|
| Runtime modules and execution | [Runtime architecture](architecture-runtime.md) |
| Dashboard state and components | [UI architecture](architecture-ui.md) |
| Offline evaluation | [Evaluation architecture](architecture-eval.md) |
| Shared tools | [Tools architecture](architecture-tools.md) |
| Package integration | [Integration architecture](integration-architecture.md) |
| Deployment | [Deployment guide](deployment-guide.md) |
| Design decisions | [ADR index](adr/ADR-INDEX.md) |

ADRs (architecture decision records) are a historical record of why each design
was chosen, so do not rewrite an accepted ADR to describe a later design. Add a
new ADR that supersedes it instead, and update the index.
