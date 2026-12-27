# Runtime architecture

Read this page before you change `agentic-workflows-v2`, because it shows how the
server, the two execution engines, the agent and model layers, and the safety
controls around them fit together. It covers the runtime package only, since the
React UI and the evaluation package have their own pages. For the
repository-wide view, start with [Architecture](ARCHITECTURE.md).

`agentic-workflows-v2` is the multi-agent workflow runtime of the platform. It
exposes a FastAPI HTTP and WebSocket server that accepts workflow requests,
dispatches them to one of two execution engines, and streams execution events
back to clients. It has four layers:

1. **Server**: FastAPI app with CORS, rate limiting, API-key auth, and prompt
   sanitization. See [Server internals](deep-dive-server.md).
2. **Adapter registry**: maps the names `native` and `langchain` to engines
   that implement the `ExecutionEngine` protocol.
3. **Execution engines**: a native DAG executor and a LangGraph compiler.
4. **Agents, tools, and model routing**: typed agent classes, built-in tools,
   and the model router.

## Package layout

```text
agentic-workflows-v2/
├── agentic_v2/
│   ├── server/          # FastAPI app, middleware, routes, WebSocket hub, replay store
│   ├── adapters/        # AdapterRegistry plus native and langchain adapter wrappers
│   ├── engine/          # Native DAG executor
│   ├── langchain/       # LangGraph compilation and execution (optional extra)
│   ├── agents/          # BaseAgent, concrete agents, orchestrator
│   ├── contracts/       # Pydantic models: results, events, messages, sanitization
│   ├── core/            # Protocols, memory, errors
│   ├── models/          # LLM backends, SmartModelRouter, Redis circuit state
│   ├── scoring/         # Scoring and judge domain (extracted from server/, ADR-032)
│   ├── evaluation/      # Score normalization formulas shared by scoring and the server
│   ├── governance/      # Approval gate and escalation sink
│   ├── security/        # URL guard
│   ├── utils/           # Path-safety helpers
│   ├── config/          # Packaged defaults (config/defaults/model_registry.yaml)
│   ├── prompts/         # Agent persona prompts (Markdown)
│   ├── tools/builtin/   # Built-in runtime tools
│   ├── workflows/       # YAML loader, run logger, definitions/
│   ├── middleware/      # Sanitization detectors
│   ├── integrations/    # OTEL tracing, metrics, MCP adapters
│   ├── cli/             # Typer CLI
│   └── devex/           # Developer commands (port guard, workflow linter, test runner)
├── tests/
└── ui/                  # React dashboard (separate build)
```

---

## Execution engines

The runtime keeps two execution engines, and both of them implement the
`ExecutionEngine` protocol from `core/protocols.py`. Named CLI and API runs
default to `langchain`.
[ADR-001](adr/ADR-001-002-003-architecture-decisions.md) records the decision,
and a later proposal to keep only the native engine
([ADR-031](adr/ADR-031-native-dag-single-engine.md)) was not adopted.

### Native DAG executor

Source: `engine/dag.py`, `engine/dag_executor.py`

In this engine, a workflow is a `DAG` of `StepDefinition` objects that are
connected by explicit `depends_on` edges. The scheduler tracks the in-degree of
each step at run time, following Kahn's algorithm:

- `asyncio.wait(FIRST_COMPLETED)` unblocks a downstream step the moment its
  last dependency finishes, instead of waiting for a whole wave.
- When a step fails, every transitive dependent is marked `SKIPPED` by
  breadth-first search and the executor carries on.
- `max_concurrency` (default 10) limits running tasks.
- A deadlock backstop is unreachable for a validated DAG. If it ever fires,
  the remaining steps are skipped with reason `"scheduler deadlock"` and the
  run fails ([ADR-060](adr/ADR-060-scheduler-guarantees-lean.md)).
- `DAG.validate()` detects cycles with a three-color depth-first search and
  reports the full path in `CycleDetectedError`.
- `DAGExecutor.execute(timeout=...)` runs the whole scheduling loop under
  `asyncio.timeout`, in addition to the per-step timeouts in `StepExecutor`. On
  expiry it cancels in-flight tasks, marks every running step `FAILED`,
  cascade-skips dependents, and sets the span attributes
  `workflow.timeout_exceeded` and `workflow.timeout_seconds`
  ([ADR-019](adr/ADR-019-dag-executor-top-level-timeout.md)).

```python
dag = DAG("my_workflow")
dag.add(StepDefinition("load_data", func=load_fn))
dag.add(StepDefinition("analyze", func=analyze_fn, depends_on=["load_data"]))
dag.add(StepDefinition("summarize", func=summarize_fn, depends_on=["load_data"]))
# "analyze" and "summarize" run in parallel after "load_data"
```

### LangGraph engine

Source: `langchain/` (adapter: `adapters/langchain/engine.py`)

This engine compiles a YAML workflow into a LangGraph `StateGraph` once and then
executes it with `graph.ainvoke()`, and each step becomes a node in that graph. A
step with several dependencies gets a waiting edge, so it runs only once, after
all of them have finished, which matches the behavior of the native executor
([ADR-062](adr/ADR-062-langgraph-join-once-semantics.md)).

- Checkpoints are in memory (`MemorySaver`) by default, PostgreSQL when
  `AGENTIC_CHECKPOINTER_URL` is set (`postgres` extra), or any checkpointer
  passed to `WorkflowRunner`.
- It honors the same `when:` conditions, `loop_until` loops, and per-step
  observers as the native path. ADR-062 lists the remaining differences, such
  as failure propagation.
- It needs the `langchain` extra (`pip install -e ".[langchain]"`), but imports
  are guarded, so the package still imports without it.

### Adapter registry

Source: `adapters/registry.py`

`AdapterRegistry` is a process-wide singleton, guarded by a `threading.Lock`,
that exposes `register()`, `get_adapter()`, `list_adapters()`, and
`validate_selected()`. Each engine package registers itself with the registry
when it is imported:

```python
get_registry().register("native", NativeEngine)        # adapters/native/__init__.py
get_registry().register("langchain", LangChainEngine)  # adapters/langchain/__init__.py

engine = get_registry().get_adapter("native")
result = await engine.execute(dag, ctx, on_update=broadcast_fn)
```

The registry caches one instance per adapter name, so repeated lookups return
the same engine. [Integration recipes](getting-started/adapter-recipes.md)
provides runnable examples for both engines.

At server startup, `validate_selected()` checks the adapter named by
`AGENTIC_DEFAULT_ADAPTER`, which defaults to `langchain`. If its extras
are missing, the server raises `ConfigurationError` with an installation hint
and refuses to start
([ADR-020](adr/ADR-020-langchain-adapter-eager-validation.md)).

---

## Server layer

Source: `agentic_v2/server/`

The server layer handles the HTTP interface, authentication, streaming, and
background dispatch. [Server internals](deep-dive-server.md)
covers the middleware order, authentication, sanitization, application lifespan,
and WebSocket hub. [Runtime API contracts](api-contracts-runtime.md) lists every
route.

A workflow execution request passes through the server in this order:

```text
POST /api/run
  -> middleware (CORS, rate limit, metrics, traceparent, sanitization, auth)
  -> workflows.run_workflow(): sanitize inputs, resolve adapter, load workflow
  -> background task _run_and_evaluate()
  -> AdapterRegistry.get_adapter(name) -> engine.execute(..., on_update=broadcast)
  -> ConnectionManager.broadcast(run_id, event)
       -> WebSocket clients (WS /ws/execution/{run_id})
       -> SSE listeners (GET /api/runs/{run_id}/stream)
  -> RunLogger.save_run(result)   # JSON on disk
```

The HTTP response returns immediately with `{"run_id": "...", "status": "pending"}`,
while execution continues in a FastAPI background task (`BackgroundTasks.add_task`) on the server's event loop.

When `ui/dist/index.html` exists, a catch-all route serves the compiled React
application, so client-side routing works without per-route server
configuration. Otherwise, requests for unmatched paths return `404`.

---

## Agents layer

Source: `agentic_v2/agents/`

Every agent subclasses `BaseAgent[TInput, TOutput]`, which manages the LLM
client, message history, tool dispatch, logging and OpenTelemetry spans. The
concrete agents are `CoderAgent`, `ReviewerAgent`, `ArchitectAgent`, `TestAgent`,
and `OrchestratorAgent`.

Agents declare their capabilities through mixin classes (`CodeGenerationMixin`,
`CodeReviewMixin`, `TestGenerationMixin`, `OrchestrationMixin`,
`SelfReflectionMixin`), and the orchestrator scores those capabilities against
each subtask. Its planning helpers in `orchestrator_planning.py` also support the
`AGENTIC_NO_LLM` deterministic task decomposition path.

Personas are Markdown prompt files in `agentic_v2/prompts/`, which are loaded
when the agent starts and used as system prompt context.
[Agents](deep-dive-agents.md) covers the extension contract.

---

## Models layer

Source: `agentic_v2/models/`

### Smart router and tiers

`smart_router.py` is the central dispatch point for LLM calls, and it selects a
provider and model for a numeric capability level called `ModelTier`
(`models/router.py`):

| Tier | Intended use |
|------|-------------|
| `TIER_0` | No LLM; deterministic tools |
| `TIER_1` | Small models (1-3B parameters): fast, cheap |
| `TIER_2` | Medium models (7-14B) |
| `TIER_3` | Large models (32B+) |
| `TIER_4` | Cloud models |
| `TIER_5` | Premium cloud models |

The fallback chain for each tier comes from the curated registry in
`config/defaults/model_registry.yaml`, which `models/model_registry.py` loads and
caches ([ADR-040](adr/ADR-040-curated-model-registry.md)). The `tier_chain(tier)`
function returns the ordered chain for a tier, and
`ModelRouter.register_chain()` (`models/router.py`) can override it. The same
registry also records cost lanes and prices.

[Configuration](configuration.md#model-providers) lists the provider credentials
and endpoint variables. The shared `LLMClient` in `agentic-runtime-tools` is a
separate client, which is described in
[Integration architecture](integration-architecture.md#runtime-imports-from-tools).

### Circuit breaker and fallback

- **Circuit breaker.** Each backend counts consecutive failures, and a backend
  over the threshold is unavailable for a cool-down window. State can be shared
  across workers through Redis (`models/redis_state.py`) and falls back to
  in-process state.
- **Fallback chains.** If the primary provider is unavailable or errors, the
  router tries the next one in the tier's chain.
- **Retry.** Individual calls retry transient errors (rate limits, timeouts)
  with exponential backoff before the breaker engages.

### ExecutionKit seam (ADR-023)

The LLM contracts of the runtime and of ExecutionKit (EK) meet at a single
integration seam, which is implemented with the `executionkit` package:

- The runtime has one backend interface: the `LLMBackend` ABC in
  `models/backends_base.py`, re-exported from `models/client.py`.
- The runtime bridges to EK's `LLMProvider` through `SmartRouterProvider`
  (`models/ek_provider.py`).
- `models/ek_adapters.py` is the only layer that translates between
  OpenAI-shaped backend dicts and EK's frozen value types.
- `AGENTIC_EK_PROVIDER` (default on) sends `LLMClientWrapper.complete()`
  through EK when the optional `executionkit` package is installed (the `[ek]`
  extra). Without the package the runtime uses its native dispatch.
  `AGENTIC_EK_PROVIDER=0` forces that legacy text-only branch as a rollback.

Budget, retry, and tool-path ownership rules are in
[ADR-023](adr/ADR-023-executionkit-runtime-contract-relationship.md).

---

## Tools layer

Source: `agentic_v2/tools/builtin/`

The tool layer denies high-risk operations by default. A workflow step must
allowlist shell, code execution, file writes and deletes, and outbound HTTP in
its `tools` block, while low-risk reads are allowed with path containment
enforced. Reviewing a workflow's YAML allowlist is enough to review what its
agents can do.

| Module | Description |
|--------|-------------|
| `build_ops.py` | Build and compile operations |
| `code_analysis.py` | Static code analysis helpers |
| `code_execution.py` | Python execution in a child process, denied by default. Its import denylist and POSIX resource limits are best effort, [not a sandbox](KNOWN_LIMITATIONS.md#412-execute_python-is-a-best-effort-denylist-not-a-sandbox) |
| `context_ops.py` | Execution-context read and write |
| `file_ops.py` | File read, write, delete, move; paths contained under `AGENTIC_FILE_BASE_DIR` |
| `git_ops.py` | Git status, diff, log; writes denied by default |
| `http_ops.py` | Outbound HTTP; blocks private IP ranges; enforces a timeout |
| `memory_ops.py` | Read and write the active memory store |
| `search_ops.py` | Code and text search; paths contained under `AGENTIC_FILE_BASE_DIR` |
| `shell_ops.py` | Shell commands; denied by default; `AGENTIC_SHELL_ALLOWED_COMMANDS` allowlist |
| `transform.py` | Data transformation helpers |
| `verify_fact.py` | Fact verification |

---

## Scoring package

Source: `agentic_v2/scoring/` (extracted from `server/` per
[ADR-032](adr/ADR-032-extract-scoring-package.md))

The scoring and judging code has no dependency on the FastAPI layer, because
`server/` imports from `scoring/` and the reverse never happens.

| Module | Description |
|--------|-------------|
| `eval_config.py` | Evaluation configuration loader (ADR-033) |
| `evaluation_scoring.py` | Aggregation and grading: weighted criterion scores, A-F grade bands |
| `judge.py` | LLM-as-judge with an anchored 1-5 rubric and positional-bias mitigation |
| `multidimensional_scoring.py` | Multi-axis scoring: correctness, quality, efficiency, documentation |
| `scoring_criteria.py` | Per-criterion 0-100 scores from execution signals |
| `scoring_profiles.py` | Named profiles (default, strict, lenient) with weight maps |
| `step_scoring.py` | Per-step scores from `StepResult` objects |
| `dataset_matching.py` | Heuristic mapping of dataset fields to workflow input schemas |
| `evalkit_bridge.py` | Bridge to the shared evalkit scoring primitives (ADR-042) |

This in-server scoring pipeline is independent of the offline `agentic-v2-eval`
package, as described in
[Integration architecture](integration-architecture.md#eval-and-runtime). The
evaluation gates and thresholds are documented in
[Runtime evaluation gates](evaluation/gating.md).

---

## Core protocols

`agentic_v2/core/protocols.py` defines `@runtime_checkable` structural
protocols (PEP 544), and [Architecture](ARCHITECTURE.md#core-protocols) lists
them in a table. Two implementation details belong here:

- `ExecutionEngine` is implemented by `DAGExecutor`, `PipelineExecutor`,
  `WorkflowExecutor`, and `LangChainEngine`.
- `MemoryStoreProtocol` (`core/memory.py`) is an async key-value store with
  search, and its only implementation is `InMemoryStore`. `MemoryStore` in
  `core/protocols.py` is a deprecated alias for the protocol.

---

## Streaming and concurrency

The runtime is async-first, from step scheduling to event delivery:

- **Event fan-out.** The execution coroutine hands each event to the connection
  manager, which sends it straight to every connected WebSocket and puts it on
  one `asyncio.Queue` per SSE listener, so listeners never share a queue.
- **WebSocket replay.** The handler keeps a per-run in-process deque
  (`maxlen=500`) as a hot cache and replays missed events to reconnecting
  clients. The replay store below is authoritative across restarts and workers.
- **Native DAG.** Ready steps run as tasks drained with
  `asyncio.wait(return_when=FIRST_COMPLETED)`, while the pipeline executor uses
  `asyncio.gather` or semaphore-bounded tasks for parallel groups.
- **No broker.** The core streaming path is in-process, so there is no Kafka or
  RabbitMQ to run. Redis is optional (below), and without it durable history
  comes from the persisted JSON run logs.

---

## Security controls

The security controls are applied in layers. [Server internals](deep-dive-server.md)
details how the server handles authentication, throttling, and sanitization, and
[Security hardening](operations/security-hardening.md) gives deployment guidance.

### Transport and authentication

- The app does not terminate TLS, so HTTPS is the deployment's job (reverse proxy
  or load balancer).
- API keys are compared with `secrets.compare_digest()`, and OIDC/JWT is available
  as well ([ADR-021](adr/ADR-021-jwt-oidc-authentication.md)).
- A per-IP auth throttle returns `429` for 300 seconds after 5 `401` failures
  in 60 seconds, and a global per-IP rate limit (default `60/minute`) uses
  `slowapi`. Both are in-process only, so multi-replica deployments do not share
  state ([ADR-018](adr/ADR-018-api-rate-limiting-and-auth-throttle.md)).
- CORS defaults are permissive for local development and must be restricted
  with `AGENTIC_CORS_ORIGINS` in production.

### Input sanitization

Inbound request bodies pass through the detector pipeline in
`agentic_v2/middleware/detectors/` before any route handler:

| Detector | What it catches |
|----------|----------------|
| Secret | API keys, tokens, private keys, connection strings |
| PII | Email addresses, phone numbers, national identifiers |
| Prompt injection | Instruction-override patterns such as "ignore previous instructions" |
| Unicode anomaly | Zero-width characters, directional overrides, BOM markers |
| Classification engine | Assigns `CLEAN`, `REDACTED`, `BLOCKED`, or `REQUIRES_APPROVAL` |

A `BLOCKED` request receives `422`, a malformed body receives `400`, and
`REDACTED` requests proceed with `[REDACTED]` markers. `POST /api/run` also
re-checks the workflow inputs and returns `400` for blocked values. The
middleware fails closed, which means it rejects a request it cannot check, unless
`AGENTIC_SANITIZER_FAIL_OPEN=1` overrides that.

### Runtime safety controls

| Control | Mechanism |
|---------|-----------|
| Path containment | File tools check that resolved paths stay under `AGENTIC_FILE_BASE_DIR`; all file operations are rejected when it is unset |
| `run_id` validation | Blocks path traversal, null bytes, and Unicode normalization bypass |
| Expression sandbox | The AST evaluator blocks `ast.Attribute` nodes, preventing `__class__.__mro__` escapes ([ADR-024](adr/ADR-024-expression-evaluator-ast-sandbox.md)) |
| Shell allowlist | `AGENTIC_SHELL_ALLOWED_COMMANDS` replaces substring blocklisting |
| Code-execution limits | Constrained `__import__`; `resource.setrlimit` memory and fork limits on POSIX |
| Subprocess hygiene | `minimal_subprocess_env()` strips API keys from child environments |
| Private IP blocking | Outbound HTTP rejects RFC 1918 ranges and loopback |
| Tool defaults | Every built-in tool module denies high-risk operations until a step allowlists them |
| Secret access | The `SecretProvider` abstraction centralizes secret reads; secrets are not passed in model configs or logs |

### Governance

Source: `agentic_v2/governance/`

Two policy gates run on the tool-execution path before the tool parameters are
validated:

- **Human-approval gate** (`approval.py`). It intercepts tool calls that need
  operator consent: a tool sets `requires_approval = True`,
  `Settings.agentic_require_tool_approval` is on, or the tool name is in
  `Settings.agentic_approval_required_tools`. It fails closed: when approval is
  required and no provider is registered, the call is denied. Built-in providers
  are `AutoApproveProvider`, `AutoDenyProvider`, `PolicyApprovalProvider`, and
  `CallbackApprovalProvider`; register one with `set_approval_provider()`. The
  engine tool loop, `BaseAgent` and every LangChain-native tool call
  `evaluate_tool_approval()`, which returns a typed `ApprovalOutcome`. Timeouts
  follow [ADR-041](adr/ADR-041-approval-gate-timeout.md).
- **Escalation sink** (`escalation.py`). It handles the handoff emitted when
  every agent in an orchestrator's fallback chain has failed a subtask.
  `HandoffSummary.from_exhausted_chain()` builds a summary with
  `failure_type`, `attempted_agents`, `partial_results`, and
  `suggested_next_action`. `route_handoff()` logs it at WARNING by default;
  `set_escalation_sink()` registers a custom sink. Sink failures are logged and
  never mask the original failure.

---

## Observability

- **Tracing** (`integrations/otel.py`). Opt in with `AGENTIC_TRACING=1`, and
  point it at any OTLP collector. The exporter reads
  `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_PROTOCOL`, and
  `OTEL_SERVICE_NAME` (default: gRPC to `http://localhost:4317`). `get_tracer()`
  returns `None` when tracing is off, and call sites guard with `if _tracer:`.
  Spans include `engine.execute` (the top-level workflow span) and
  `agent.<name>` (one per `BaseAgent.run()`), and `shutdown_tracing()` flushes
  them on server shutdown. `integrations/genai_attributes.py` holds the standard
  attribute names that these spans carry.
- **Metrics** (`integrations/metrics.py`). `AGENTIC_METRICS=1` enables a
  Prometheus-compatible `/metrics` endpoint, although the module is a no-op when
  `opentelemetry-exporter-prometheus` is not installed. `MetricsMiddleware`
  records request duration and count per route, method, and status.
  `TraceparentMiddleware` adds W3C `traceparent`, `tracestate`, and
  `Server-Timing` response headers.
- **Logging.** `LOG_FORMAT=json` emits newline-delimited JSON; the default is
  `text`.
- **Redis** (optional, `pip install -e ".[redis]"`). It serves two modules:
  `models/redis_state.py` (shared circuit-breaker state) and
  `server/replay_store.py` (durable event history). Without `REDIS_URL` the
  server starts and logs which backend it chose.

### Replay store

`server/replay_store.py` implements the `ReplayStore` protocol, which keeps run
events so a client that connects late can catch up.
`ConnectionManager.initialize_store()` chooses the backend at startup:

| Backend | Class | Selected when |
|---------|-------|---------------|
| Redis | `RedisReplayStore` | `REDIS_URL` is set and the `redis` package is installed |
| SQLite | `SqliteReplayStore` | `aiosqlite` is installed (no Redis) |
| In-memory | `InMemoryReplayStore` | Fallback; no dependencies |

All variables above are described in [Configuration](configuration.md).

---

## No-LLM mode

Setting `AGENTIC_NO_LLM=1` installs deterministic placeholders at the point where
each engine obtains its model. `get_client()` returns a `MockBackend` that echoes
structured JSON, and `get_chat_model()` returns a `PlaceholderChatModel` with
fixed responses, so both engines run end to end without provider credentials.
[No-LLM mode](NO_LLM_MODE.md) is meant for CI smoke tests and keyless local
development.

!!! note
    No-LLM mode is not a simulator, so evaluation runs need real provider keys.

---

## Design notes

- **Additive-only contracts.** Models in `contracts/` never remove or rename
  fields in ways that break persisted run logs or running clients, and new fields
  are optional with defaults. See [Data models](data-models-runtime.md).
- **Persistence.** Run results are JSON files, and the run-list API scans and
  filters their metadata in process, which is not designed for large-scale
  analytical queries. Other state backends are listed in
  [Architecture](ARCHITECTURE.md#persistence-and-shared-state).
- **Contract codegen.** Pydantic contracts generate the committed JSON Schemas
  and TypeScript types, and CI fails on drift; see
  [Data models](data-models-runtime.md#regenerate-typescript-contracts).

## Known gaps

- **Protocol typing.** `ExecutionEngine.execute()` still uses `Any` for
  `workflow` and `ctx` (engines accept different representations).
  `AgentProtocol.run()` uses `object` for input and output
  ([Migrations](MIGRATIONS.md)); `BaseAgent` is generic over `TInput` and
  `TOutput`, but the protocol does not enforce it. No protocol exists for
  `WorkflowLoader` or config validation.
- **Partial context bridging.** `LangChainEngine` passes `ctx` to
  `WorkflowRunner`, which merges the context's variables into the LangGraph
  `state["context"]` and writes safe final values back. Other
  `ExecutionContext` state (services, step tracking) is not shared with
  LangGraph runs.
- **Cached adapter instances.** `AdapterRegistry` caches instances, so
  configuration changes after first access need a registry reset. That is safe
  in production but forces `object.__new__()` workarounds in tests.
- **Large route module.** `server/routes/workflows.py` is the largest route
  module; evaluation and run-history routes are already split out.
- **Memory store.** `MemoryStoreProtocol` has only the in-memory
  `InMemoryStore`, so durable memory exists only as the file-backed memory tool
  (`AGENTIC_MEMORY_PATH`).
- **No plugin discovery.** Adapter and tool registration happens at import
  time, and there is no `entry_points` or directory scan.
