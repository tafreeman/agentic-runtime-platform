# Project overview

Agentic Runtime Platform is a monorepo for defining, running, observing, and
evaluating multi-step AI workflows. This page shows what each part does and
where its code lives, so you know where to look before you change something.

## What the repository contains

| Area | Path | Purpose |
|---|---|---|
| Shared tools | repository root and `tools/` | Provider clients, benchmark helpers, cache, and shared errors |
| Runtime | `agentic-workflows-v2/` | Workflow loader, execution engines, agents, tools, model routing, CLI, and server |
| Dashboard | `agentic-workflows-v2/ui/` | Browser interface for workflows, models, runs, and evaluations |
| Evaluation | `agentic-v2-eval/` | Offline scoring, metrics, evaluators, runners, and reports |
| Cross-package tests | `tests/e2e/` | Verify public behavior across package boundaries |

The repository root installs as the `agentic-runtime-tools` Python package,
while `agentic-workflows-v2` and `agentic-v2-eval` are separate workspace
members.

## Main capabilities

### Workflow runtime

The runtime takes a YAML definition through loading, execution, and a saved
result:

- Load typed workflow definitions from YAML, and validate their inputs,
  dependencies, conditions, and graph structure.
- Run compatible workflows through either the native engine or LangGraph, and
  resume supported runs from checkpoints.
- Route model-backed steps by tier, provider availability, and fallback policy.
- Invoke approved tools and deterministic tier-0 steps.
- Emit typed events and save typed run results.

### Server and dashboard

The server exposes the runtime over HTTP, and the dashboard is a browser client
for it:

- REST API for workflows, models, settings, runs, datasets, and evaluations.
- WebSocket execution with replay support, and server-sent events for chat and
  live run streams.
- Browser views for workflow editing, live execution, model configuration, run
  history, datasets, and evaluations.
- API-key and optional OIDC authentication.
- CORS, rate limiting, sanitization, audit logging, and tool boundaries.

These controls reduce risk, but they do not make every deployment secure by
default. If you expose the service, you still need to set up authentication,
network, storage, secret, and tool-policy configuration deliberately.

### Evaluation

There are two evaluation paths, one for saved runs and one for results you
already have on disk:

- the runtime server scores saved runs for the API and dashboard;
- `agentic-v2-eval` scores structured results offline with rubrics, metrics,
  batch runners, and JSON, Markdown, or HTML reports.

The two paths exchange data, but they do not share an internal implementation.

## Execution engines

| Engine | Role |
|---|---|
| `native` | Dependency-light Kahn's-algorithm DAG executor; runs runtime-built `DAG` and `Pipeline` objects |
| `langchain` | Compiles named YAML workflows to LangGraph; the default for `agentic run` and `POST /api/run` |

The CLI defaults to `langchain` for named workflow runs, but the native engine
is not deprecated or replaced. When engine compatibility matters, use
`agentic compare` to check it and `GET /api/adapters` to see what is
registered.

## Technology

| Area | Main technology |
|---|---|
| Python packages | Python 3.11+, hatchling, Pydantic v2 |
| Runtime API | FastAPI and Uvicorn |
| Workflow adapter | LangGraph as an optional runtime extra |
| Dashboard | React 19, TypeScript 7, Vite 8, TanStack Query, XYFlow |
| Tests | pytest, Vitest, and Playwright |
| Documentation | MkDocs Material |
| Telemetry | Optional OpenTelemetry and OTLP |
| Containers | Docker and Docker Compose |
| Automation | GitHub Actions |

The lockfile and package manifests are the source of truth for exact dependency
versions.

## Repository map

```text
agentic-runtime-platform/
|-- pyproject.toml                 root agentic-runtime-tools package and workspace
|-- tools/                         shared Python source
|-- agentic-workflows-v2/
|   |-- agentic_v2/
|   |   |-- adapters/              engine discovery and wrappers
|   |   |-- agents/                agent classes and orchestration
|   |   |-- cli/                   Typer CLI
|   |   |-- contracts/             public request, result, and event models
|   |   |-- core/                  protocols, memory, and common errors
|   |   |-- engine/                native DAG and pipeline execution
|   |   |-- governance/            approval and escalation
|   |   |-- integrations/          telemetry and MCP
|   |   |-- langchain/             LangGraph compilation and execution
|   |   |-- models/                model routing, health, and provider state
|   |   |-- prompts/               persona prompt assets
|   |   |-- scoring/               runtime run scoring and judge logic
|   |   |-- security/              request and egress controls
|   |   |-- server/                FastAPI, routes, streaming, replay, persistence
|   |   |-- tools/                 runtime tools
|   |   `-- workflows/             loader and bundled YAML definitions
|   |-- tests/                     runtime and server tests
|   `-- ui/                        React dashboard
|-- agentic-v2-eval/
|   |-- src/agentic_v2_eval/       offline evaluation package
|   `-- tests/
|-- tests/e2e/                     cross-package tests
|-- docs/                          maintained documentation and ADRs
|-- examples/                      small Python examples
|-- infra/                         deployment configuration
`-- otel/                          telemetry collector configuration
```

The tree leaves out some smaller runtime subpackages. To start reading the
code, begin with one of these entry points: the `agentic` CLI is
`agentic_v2.cli:main`, and the FastAPI app is `agentic_v2.server.app:app`
(factory `create_app`). The native executor is
`agentic_v2.engine.dag_executor:DAGExecutor`, and the adapter registry is
`agentic_v2.adapters.registry:AdapterRegistry`. The model router is
`agentic_v2.models.smart_router:SmartModelRouter`, and the offline evaluation
CLI is `agentic-v2-eval`.

## Current boundaries and limits

- Provider-backed behavior requires current credentials and provider access,
  and live provider evaluation is separate from the default unit-test path.
- `AGENTIC_NO_LLM=1` is a deterministic development mode, not a provider
  integration test.
- Native and LangGraph execution do not support every feature equally.
- Some state is process-local even when Redis is configured.

This is the short version, and the maintained list is
[Known limitations](KNOWN_LIMITATIONS.md).

## Where to go next

The [home page](index.md) has a reading list sorted by task, and if you are new
to the project, you should read [Contributor onboarding](ONBOARDING.md). The
[ADR index](adr/ADR-INDEX.md) lists the accepted, rejected, and superseded
decisions.
