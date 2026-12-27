# Development guide

Use this guide for the normal loop of editing, running, and testing the code on
your machine. For review and change-management rules, see
[Contributing](CONTRIBUTING.md).

## Set up

You need Python 3.11 or newer, Node.js 22.22.2 or newer (CI uses Node 22), and
Git. [`just`](https://github.com/casey/just) runs the repository's recipes on
Linux, macOS, and Windows, but the `just dev*` recipes and the `.ps1` scripts
are for Windows with PowerShell. Docker, Redis, PostgreSQL, provider credentials,
and telemetry services are optional unless the feature you are testing needs
them.

With `just`, from the repository root:

```text
just setup
```

Activate `.venv` (`source .venv/bin/activate`, or
`.\.venv\Scripts\Activate.ps1` in PowerShell), and then install the hooks:

```text
python -m pip install pre-commit
pre-commit install --install-hooks
```

Without `just`, use the
[manual installation steps](getting-started/installation.md#manual-setup).
Copy `.env.example` to `.env`, which Git ignores, only when your work needs
runtime configuration, and set only the providers and features you use. See
[Configuration](configuration.md) for the current variables and how they are
loaded.

## Start the development services

On Windows, one recipe starts both the backend and the dashboard:

```text
just dev
```

| Service | Default |
|---|---|
| FastAPI | `http://127.0.0.1:8010` |
| Vite dashboard | `http://127.0.0.1:5173` |
| Vite hot-module WebSocket | port `5183` |

The health endpoints are `/api/health` and `/api/health/ready`, and the API
documentation is at `/docs`. You can manage the running processes with:

```text
just dev-status
just dev-reload
just dev-stop
```

The scripts write logs under `agentic-workflows-v2/.run-logs/`.

On Linux or macOS, or when you want the two processes in separate terminals, run
one of these commands in each:

```text
python -m uvicorn agentic_v2.server.app:app --host 127.0.0.1 --port 8010 --reload
npm --prefix agentic-workflows-v2/ui run dev
```

The second command assumes that the UI dependencies are already installed. If the
backend is not on port `8010`, set `VITE_API_PROXY_TARGET` before you start
Vite. You can also start only the backend with `agentic serve`, which defaults to
port `8000`, so pass `--port 8010` to match the dashboard proxy.

## Verify a local run

Before you debug a provider, run the deterministic workflow from the
[quick start](getting-started/quickstart.md). A successful result verifies the
local runtime behavior, but it does not prove provider access, streaming quality,
retry behavior, or structured model output. Before a deliberate
provider test, remove placeholder mode:

```powershell
Remove-Item Env:AGENTIC_NO_LLM
```

## CLI during development

```text
agentic list workflows
agentic list agents
agentic list tools
agentic list adapters
agentic validate <workflow-name-or-yaml-path>
agentic run <workflow> --input <input.json>
agentic compare <workflow> --input <input.json>
agentic serve --port 8010 --no-open
```

For `run` and `compare`, the input is the path to a JSON file. The
[CLI reference](cli-reference.md) lists the flags, defaults, and exit behavior.

## Choose the right test

Run the smallest relevant suite while you edit:

```text
python -m pytest agentic-workflows-v2/tests -q
python -m pytest agentic-v2-eval/tests -q
python -m pytest tools/tests -q
python -m pytest tests/e2e -q
npm --prefix agentic-workflows-v2/ui test
```

You can narrow each suite further to one file, a set of markers, or one test:

```text
python -m pytest agentic-workflows-v2/tests/test_<area>.py -q
python -m pytest agentic-workflows-v2/tests -m "not slow and not e2e" -q
npm --prefix agentic-workflows-v2/ui test -- <test-name>
```

Registered Python markers vary by package:

| Marker | Use |
|---|---|
| `slow` | Long-running local checks |
| `e2e` | Cross-package end-to-end checks (registered in the root `pyproject.toml` for `tests/e2e/`) |
| `integration` | External or multi-component integration checks |

Before you add a marker, check the package's `pyproject.toml`, and do not invent
an unregistered marker to skip a test.

## Coverage

The runtime and evaluation packages each configure a coverage floor, so check
yours before you push. The backticks here continue a line in PowerShell:

```text
python -m pytest agentic-workflows-v2/tests `
  --cov=agentic_v2 `
  --cov-report=term-missing

python -m pytest agentic-v2-eval/tests `
  --cov=agentic_v2_eval `
  --cov-report=term-missing
```

The UI thresholds are in `agentic-workflows-v2/ui/vitest.config.ts`, and this
command checks them:

```text
npm --prefix agentic-workflows-v2/ui run test:coverage
```

`just test` runs the runtime, evaluation, cross-package, and UI unit suites in
sequence. [Coding standards](CODING_STANDARDS.md#tests) lists the floors.

## Build the dashboard

```text
npm --prefix agentic-workflows-v2/ui run build
```

This command runs the TypeScript project build and writes the production bundle
to `agentic-workflows-v2/ui/dist/`, which FastAPI serves when it exists. The Vite
development server can hide import-path mistakes that the production bundle
rejects, so always run the build after you rename TypeScript files or change
imports.

## Format, lint, and type-check

Run all configured hooks with `pre-commit run --all-files`. The hooks are the
source of truth for formatter and linter versions; they include Black, Ruff,
docformatter, mypy, and secret detection. For focused Ruff, Black, and mypy
commands, including the exact mypy flags CI uses, see
[Contributing](CONTRIBUTING.md#match-the-checks-to-what-you-changed).

Python public interfaces should be typed and use Pydantic v2 APIs (see
[Coding standards](CODING_STANDARDS.md#python)).

## Change a wire contract or documentation

[Contributing](CONTRIBUTING.md#change-generated-contracts) describes how to
regenerate the committed schemas and TypeScript types. Do not hand-edit generated
files, because the CI drift job repeats the generation and fails if the committed
outputs are stale. The documentation checks are listed under
[Run checks](CONTRIBUTING.md#run-checks).

## Optional services

The root Compose file can start the backend, frontend, OpenTelemetry collector
(OTLP gRPC on port 4317, HTTP on 4318), and Jaeger:

```text
docker compose up --build backend frontend otel-collector jaeger
```

Stop it with `docker compose down --remove-orphans`. Redis, SQLite, PostgreSQL,
MCP, Claude SDK, and tracing dependencies are installed through runtime extras,
so see [Installation](getting-started/installation.md#runtime-extras) before you
test one of those paths.

## Common development problems

- If the CLI is missing, activate `.venv` or call its executable directly.
- If ports are busy, identify the owning process before stopping it.
- If only a provider-backed test fails, inspect provider configuration before
  changing engine code.
- If native and LangGraph differ, check workflow capabilities, because the
  engines do not support every feature equally.
- If generated UI types fail, regenerate Python schemas first and TypeScript
  second.
- On Windows, use `npm run` or `npm exec --` instead of relying on `npx`
  through Git Bash.

See [Troubleshooting](operations/troubleshooting.md) for detailed diagnostics.
