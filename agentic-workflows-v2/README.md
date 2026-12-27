# Agentic Workflows v2

`agentic-workflows-v2` is the repository's workflow runtime, which loads a workflow
definition, executes its steps, and serves the results. It provides:

- a typed Python package named `agentic_v2`;
- YAML workflow definitions;
- native and LangGraph execution engines;
- the `agentic` command-line interface;
- a FastAPI backend; and
- a React dashboard in `ui/`.

Named YAML workflows run on the LangGraph engine by default. Pass
`--adapter native` to run them on the native engine instead, which is also the engine
that executes the `DAG` and `Pipeline` objects you build in Python.

## Install

The supported contributor setup starts at the repository root:

```text
just setup
```

That command creates the root `.venv`, installs all Python workspace packages
in editable mode, and installs the dashboard dependencies. The current
`justfile` uses PowerShell, so use the central manual installation guide on other
operating systems.

To install only this package, change to `agentic-workflows-v2` and install the
root `agentic-runtime-tools` package first, because this package depends on it:

```text
python -m pip install -e ..
python -m pip install -e ".[dev,server,langchain]"
```

The optional extras add the dependencies for each feature, so install only the ones
you use:

| Extra | Adds |
|---|---|
| `dev` | Test, lint and type-check tools, plus the `llm`, `langchain` and `media` extras of `agentic-runtime-tools` |
| `server` | FastAPI backend and Uvicorn |
| `langchain` | LangGraph engine, the default for named YAML workflows, and its provider packages |
| `ek` | ExecutionKit integration |
| `eval` | Agentic EvalKit integration |
| `tracing` | OpenTelemetry exporters and metrics support |
| `claude` | Claude SDK adapters |
| `devex` | Process and port-management helpers |
| `mcp` | MCP client library, which needs `websockets` even for stdio servers |
| `redis` | Redis replay store and shared circuit-breaker state |
| `sqlite` | SQLite replay store |
| `postgres` | PostgreSQL LangGraph checkpoints |
| `swe-ab` | `pandas`, for the `evals/swe_ab` study |

## Run a workflow

You can check your installation without any provider credentials, using a deterministic
workflow. From the repository root:

```powershell
$env:AGENTIC_NO_LLM = "1"
.\.venv\Scripts\agentic.exe run test_deterministic `
  --input agentic-workflows-v2\tests\fixtures\deterministic_input.json
```

This runs a deterministic test workflow and does not call a model provider.
The default adapter for `run` is `langchain`, so select the native engine
explicitly when needed:

```text
agentic run test_deterministic --input <input.json> --adapter native
```

Other common commands:

```text
agentic list workflows
agentic validate code_review
agentic compare test_deterministic --input <input.json>
agentic run code_review --dry-run
agentic version
```

The `--input` value is a path to a JSON file, not inline JSON. See the
[CLI reference](../docs/cli-reference.md) for all commands and exit behavior.

To run a workflow from Python, load it with
`adapters.workflows.load_workflow(adapter, name)` and then call
`await adapters.workflows.execute_workflow(adapter, definition, inputs)`.
Each adapter loads its own definition format, and execution uses the contents of
that object. LangChain accepts `WorkflowConfig`, while native accepts
`WorkflowDefinition`, `DAG`, or `Pipeline` through its engine. When you call an
engine directly, pass workflow data as `workflow_inputs`, which keeps input names
separate from controls such as `thread_id` and `on_update`.

## Start the backend and dashboard

From the repository root:

```text
just dev
```

This starts:

- FastAPI at `http://127.0.0.1:8010`;
- the Vite development server at `http://127.0.0.1:5173`; and
- API and WebSocket proxies from Vite to FastAPI.

Use `just dev-stop` to stop both processes.

To run only the backend from this directory:

```text
python -m uvicorn agentic_v2.server.app:app --host 127.0.0.1 --port 8010
```

The packaged `agentic serve` command also starts the backend, but its default
port is `8000`.

## Workflow definitions

The production examples live in `agentic_v2/workflows/definitions/`:

| Workflow | Demonstrates |
|---|---|
| `app_improvement_review` | Review an application through several lenses and rank improvements |
| `bug_resolution` | Analyze, implement, test, and review a fix |
| `code_review` | Parallel review followed by synthesis |
| `conditional_branching` | Route execution from a condition |
| `consensus_review` | Combine multiple review perspectives |
| `fullstack_generation` | Coordinate backend and frontend generation |
| `iterative_review` | Repeat a review step until an exit condition |
| `plan_tribunal` | Multi-judge research and vote over proposed plans |

`test_deterministic` and `test_workflow` are test fixtures, which are useful for
smoke tests but are not production examples.

Workflow names resolve against the definitions packaged with `agentic_v2`, so to run a
definition of your own, give the CLI a direct path to a `.yaml` or `.yml` file, or pass
a custom `definitions_dir` to `WorkflowLoader` or `WorkflowRunner` from Python.

See [Workflows](docs/WORKFLOWS.md) for the inputs each definition accepts, and
[Workflow authoring](../docs/WORKFLOW_AUTHORING.md) for the YAML format and expression
syntax.

## Project map

| Path | Purpose |
|---|---|
| `agentic_v2/agents/` | Agent definitions and model-backed execution |
| `agentic_v2/engine/` | Native execution engine |
| `agentic_v2/langchain/` | LangGraph execution engine |
| `agentic_v2/contracts/` | Stable request, result, and event models |
| `agentic_v2/workflows/` | Workflow loading, validation, and definitions |
| `agentic_v2/server/` | FastAPI application and routes |
| `tests/` | Runtime and server tests |
| `ui/` | React dashboard |
| `scripts/` | Contract generation and local utilities |

See [Repository map](docs/REPO_MAP.md) for a more detailed package guide.

## Configuration

Copy the root `.env.example` to `.env` and set only the providers and features
you use. Important behavior:

- `AGENTIC_NO_LLM=1` prevents provider calls and returns deterministic
  placeholder output.
- `AGENTIC_MODEL_TIER_1` through `AGENTIC_MODEL_TIER_5` override model routing.
- `AGENTIC_API_KEY` protects `/api/*` except public health and documentation
  paths.
- `AGENTIC_CORS_ORIGINS` sets the browser origin allowlist.
- `AGENTIC_TRACING=true` enables tracing when the `tracing` extra is installed.
- `AGENTIC_TOOL_RECORD_DIR=<path>` enables opt-in per-run tool-call recording
  (`<dir>/<run_id>/tool_calls.jsonl`, EvalKit `tool-call-record.v1` schema; see
  [ADR-063](../docs/adr/ADR-063-opt-in-tool-call-recording.md)). It is unset by
  default. Recorded files intentionally store **unredacted** tool arguments and
  results (written `0600` on POSIX and ignored by `.gitignore`) so trajectory
  detectors can inspect full command lines and URLs. Treat the recording
  directory as sensitive and never commit its contents.
- `AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES` caps recorded result payloads before
  trailing `...[truncated N chars]` truncation (default `1048576` / 1 MiB;
  arguments are never truncated).

The full variable reference, including OIDC, replay, checkpoint, and
tool-boundary settings, is in [Configuration](../docs/configuration.md).

## Step-scoring evidence

To enable the EvalKit bridge, install the `eval` extra from this directory with
`python -m pip install -e ".[eval]"`, because the package is not on PyPI.
Step scoring reports `unavailable` until a trusted deterministic grader supplies
evidence for every weighted criterion, so nonempty output alone earns no score.
The runtime owns its rubric files, and this path does not need `agentic-v2-eval`.

To supply that evidence, application code can pass a `grader` callback to
`build_step_scoring_listener`. The callback receives the step name, agent type, and
output text and returns criterion names mapped to
`CriterionEvidence(score, evidence)`, where each score must be finite and between
zero and one. `exact_match_evidence(expected, actual)` checks literal equality only,
so it does not establish broader quality, and no model judge is enabled.

The default server listener has no grader configured. Its
`metadata.step_scores` records `status`, `reason`, and `output_present`, and
unavailable observations have null `weighted_score` and `passed` and are
excluded from `avg_score`. These diagnostics do not approve tools or route
workflows. Do not interpret an unavailable result as a pass.

## Development checks

Before you open a pull request, run the broad checks from the repository root:

```text
just test
just docs
pre-commit run --all-files
```

During iteration, use the smallest relevant command:

```text
python -m pytest agentic-workflows-v2/tests -q
npm --prefix agentic-workflows-v2/ui test
npm --prefix agentic-workflows-v2/ui run build
```

Changes to Pydantic wire contracts require regenerated JSON Schemas and
TypeScript types, using the commands in the root
[contributor guide](../CONTRIBUTING.md#change-generated-contracts).

## More documentation

- [Architecture](../docs/ARCHITECTURE.md)
- [Getting started](../docs/getting-started/index.md)
- [Runtime API](../docs/api-contracts-runtime.md)
- [Retrieval migration](../docs/adr/ADR-057-remove-rag-package.md)
- [Known limitations](../docs/KNOWN_LIMITATIONS.md)
- [Package development guide](docs/DEVELOPMENT.md)

## License

MIT. See the repository's [LICENSE](../LICENSE).
