# Integration architecture — Agentic Runtime Platform

This page shows how the packages talk to each other, so you can tell which
contract a change affects before you make it. It covers the boundary between each
pair of packages, the ports, and the path from a workflow run to the UI and to
offline evaluation.

---

## Package dependency map

```text
agentic-runtime-tools  ───────────────────────┐
    │                                         │
    │  imports (LLMClient, benchmarks)        │  imports (LLMClient, benchmarks, lazy)
    ▼                                         ▼
agentic-workflows-v2                  agentic-v2-eval
    │
    │  REST API + WebSocket
    ▼
agentic-workflows-v2/ui
```

In this diagram, dependencies point downward or sideways. `agentic-workflows-v2`
and `agentic-v2-eval` do not import each other, and a test in each package keeps
it that way, although `devex/workspace_test_runner.py` does name the evaluation
package. The UI has no Python imports, and it talks to the server over HTTP and
WebSocket only.

---

## Runtime and UI

### Transport

| Channel | Protocol | Path | Port |
|---|---|---|---|
| API requests | HTTP/JSON | `/api/*` | 8010 (backend); proxied from 5173 in dev |
| Run streaming | HTTP/SSE | `/api/runs/{run_id}/stream` | 8010 |
| Execution streaming | WebSocket | `/ws/execution/{run_id}` | 8010 |

[Runtime API contracts](api-contracts-runtime.md) lists every route.
Authentication is controlled by the `AGENTIC_API_KEY` environment variable, as
the [Deployment guide](deployment-guide.md) describes.

### Development proxy

During development, the Vite development server (`ui/vite.config.ts`) proxies
requests for `/api/` and `/ws/` to the backend, which is `http://localhost:8010`
by default. Set `VITE_API_PROXY_TARGET` if you want the frontend to use a remote
or Docker-hosted backend.

### Production static serving

When a production build exists in `agentic-workflows-v2/ui/dist/`, the FastAPI
server serves it directly. A `GET /assets/*` request returns the built files, and
every other path outside `/api/` falls through to `ui/dist/index.html` for
client-side routing. As a result, one `uvicorn` process can serve both the API
and the UI.

### Execution events

`POST /api/run` starts a run and returns a `run_id`, and the UI then connects to
`ws://host/ws/execution/{run_id}` to receive step lifecycle events. Each frame is
one member of the discriminated union in `agentic_v2/contracts/events.py`, which
is the single source of truth for the wire format
([ADR-014](adr/ADR-014-pydantic-wire-format.md)).
[Execution events](data-models-runtime.md#execution-events) lists the event types
and fields, and the WebSocket section of
[Runtime API contracts](api-contracts-runtime.md) gives the connection sequence.

The TypeScript mirror `ui/src/api/events.generated.ts` is generated from this
contract, and the `wire-format-drift` CI job blocks any divergence between the
two. The `useWorkflowStream` hook (`ui/src/hooks/useWorkflowStream.ts`) maps the
incoming events to React state.

---

## Runtime imports from Tools

The runtime package, `agentic-workflows-v2`, imports `agentic-runtime-tools` in
two modules.

| Location | Imports | Notes |
|---|---|---|
| `agentic_v2/langchain/model_builders.py` | `tools.llm.llm_client.LLMClient` | Lazy and error-guarded. It backs the legacy `local:` provider path, so the runtime works without the shared package unless a `local:` model is requested. `onnx:<folder>` ids use the runtime's own `OnnxBackend`. |
| `agentic_v2/server/datasets.py` | `BENCHMARK_DEFINITIONS` from `tools.agents.benchmarks.datasets`; `load_benchmark` from `tools.agents.benchmarks.loader` | Source of the repository datasets listed at `GET /api/eval/datasets`. `scoring/dataset_matching.py` uses heuristics to match a workflow to a dataset. |

## Eval imports from Tools

`agentic-v2-eval` declares `agentic-runtime-tools` as a dependency (`dependencies =
["pyyaml>=6.0", "agentic-runtime-tools"]`) but imports it lazily, so you can
import the evaluation package even where the tools package is not on `sys.path`.

- `agentic_v2_eval/adapters/llm_client.py`: `LLMClientAdapter` imports
  `tools.llm.llm_client.LLMClient` when it is constructed. If the import fails, it
  logs a warning and the evaluator needs an injected client.
- `agentic_v2_eval/datasets.py`: `_ensure_imports()` imports
  `tools.agents.benchmarks.datasets`, `loader`, and `registry` on first access.
  The eval package and the runtime server read the same benchmark definitions,
  so outputs can be compared against the same ground truth.

---

## Eval and runtime

The two packages have **no Python import relationship**. They meet at the data
level: the runtime writes run results as JSON files, by default under `runs/` in
the project root. `agentic-v2-eval evaluate` does not read those files
directly, because it takes a JSON list of per-criterion score objects (see
[Evaluation architecture](architecture-eval.md)), so you must convert a run file
first.

The separation is deliberate, because it lets the evaluation framework score
outputs from any source, for either offline analysis or CI batch scoring.

```text
[Runtime]   writes  runs/<timestamp>_<workflow>_<run_id>_<status>.json
[Converter] reads that file, writes results.json (a list of score dicts)
[Eval CLI]  agentic-v2-eval evaluate results.json  ->  reports/{run_id}.{json|md|html}
```

The runtime's own scoring is separate and does not depend on `agentic-v2-eval`.
`server/evaluation.py` orchestrates this scoring, and the transport-free
`agentic_v2/scoring/` package, which was extracted per ADR-032, implements it. It
runs when a `POST /api/run` request carries evaluation parameters.

---

## Shared dependencies

More than one package declares `pydantic`, `pyyaml`, `aiohttp`, and `anthropic`,
so their version ranges must stay compatible. The authoritative ranges are in the
`pyproject.toml` of each package and in `uv.lock`. Every package uses the
Pydantic v2 API (`model_dump()`, `model_validate()`, `model_fields`), and none
uses the v1 `.dict()` or `.parse_obj()` methods.

---

## Request lifecycle

1. The UI sends `POST /api/run`.
2. The sanitization middleware runs the secret, PII, injection, and Unicode
   detectors, and a blocked request gets `422` before any route handler runs.
3. `server/routes/workflows.py` validates inputs against the workflow schema,
   starts a background task in `server/execution.py`, and returns the `run_id`.
4. The task picks an engine through `adapters/registry.py` (`native`, which uses
   the DAG executor, or `langchain`). For each step it resolves the agent,
   assembles context and prompt, calls the model through
   `models/smart_router.py`, runs tools, and verifies the output.
5. Each step event is broadcast over WebSocket and SSE, and the UI updates the
   DAG node colors.
6. The result is saved as a JSON file under `runs/`. If the request asked for
   evaluation, `scoring/evaluation_scoring.py` and the judge in
   `scoring/judge.py` score it.
7. Offline, `agentic-v2-eval` can score exported results.

For more detail about the server side of this flow, see
[Runtime architecture](architecture-runtime.md#server-layer) and
[Server internals](deep-dive-server.md).

---

## OpenTelemetry tracing

OpenTelemetry tracing is disabled unless you set `AGENTIC_TRACING=1`, and
[Runtime architecture](architecture-runtime.md#observability) describes the span
names and exporter variables. The spans differ between the two engines, so check
which one a run used before you look for a span by name:

- The native path creates `engine.execute` and `agent.<name>` spans.
- The LangGraph path emits `workflow_start`, `workflow_end`, `step_start`, and
  `step_complete` trace events through the `TraceAdapter`. The OpenTelemetry
  adapter (`integrations/tracing.py`) turns them into workflow and step spans,
  with step spans parented to the workflow span.
- Workflow and agent spans carry the standard OpenTelemetry names, so tracing
  tools can recognize them: `gen_ai.operation.name`, `gen_ai.workflow.name` and
  `gen_ai.agent.name`. A failed agent also sets `error.type`. They follow
  [version 0.1.0 of the GenAI conventions](https://github.com/open-telemetry/semantic-conventions-genai/tree/v0.1.0),
  which can still change. Older attributes such as `workflow.name` stay.
- There are no dedicated `llm.call` or `tool.execute` spans, so no span carries a
  model name or token counts.
- Spans export over OTLP to `OTEL_EXPORTER_OTLP_ENDPOINT`, and the file
  `otel/otel-collector-config.yaml` configures a local OpenTelemetry Collector.
- Prompt text, LLM outputs, tool arguments and a failed agent's error message
  stay out of spans unless `AGENTIC_TRACE_SENSITIVE=1`.

---

## Ports

| Service | Port | Protocol | Notes |
|---|---|---|---|
| FastAPI backend | 8010 | HTTP / WebSocket | The dev-proxy default and the port used in these docs. `agentic serve` itself defaults to 8000, so pass `--port 8010` |
| Vite dev server | 5173 | HTTP | Frontend development |
| Vite hot-module reload | 5183 | WebSocket | Frontend development only |
| OTLP gRPC collector | 4317 | gRPC | Default OTLP endpoint |
| OTLP HTTP collector | 4318 | HTTP | With `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf` |

The allowed CORS origins default to `localhost` and `127.0.0.1` on ports 5173,
8000, and 8010, and you can override them with `AGENTIC_CORS_ORIGINS`. See
[Server internals](deep-dive-server.md#cors).
