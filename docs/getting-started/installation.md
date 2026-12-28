---
title: Installation
description: Install the Python workspace, optional runtime features, and the React dashboard.
tags:
  - getting-started
---

# Installation

This page installs the platform from a clone of the repository, which contains
three Python packages and one Node application:

| Path | Package | Purpose |
|---|---|---|
| repository root | `agentic-runtime-tools` | Shared model and benchmark utilities |
| `agentic-workflows-v2/` | `agentic-workflows-v2` | Runtime, CLI, and server |
| `agentic-v2-eval/` | `agentic-v2-eval` | Rubrics, evaluators, runners, and reporters |
| `agentic-workflows-v2/ui/` | private npm package | React dashboard |

Use Python 3.11 or newer and Node.js 22.22.2 or newer (CI uses Node 22).

## Full development setup

This setup installs all three Python packages, the test tools, and the
dashboard. Start by cloning the repository:

```bash
git clone https://github.com/tafreeman/agentic-runtime-platform.git
cd agentic-runtime-platform
```

With [`just`](https://github.com/casey/just) on Linux, macOS, or Windows, one
command creates `.venv`, installs all of the Python packages, and installs the
UI dependencies:

```bash
just setup
```

The `just setup` command installs into `.venv` but does not activate it in your
shell, so activate it before you use the `agentic` command. On Linux or macOS:

```bash
source .venv/bin/activate
```

In PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

If you do not have `just`, use the manual setup below.

To confirm that the installation worked, run:

```bash
agentic version
agentic list workflows
npm --prefix agentic-workflows-v2/ui run build
```

## Manual setup

These commands do the same installation as `just setup`, so use them from the
repository root when you do not have `just` or want different extras.

### Bash

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . -c ci-constraints.txt
python -m pip install \
  -e "./agentic-workflows-v2[dev,server,langchain,tracing]" \
  -c ci-constraints.txt
python -m pip install -e "./agentic-v2-eval[dev]" -c ci-constraints.txt
npm --prefix agentic-workflows-v2/ui install
```

### PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e . -c ci-constraints.txt
python -m pip install `
  -e "./agentic-workflows-v2[dev,server,langchain,tracing]" `
  -c ci-constraints.txt
python -m pip install -e "./agentic-v2-eval[dev]" -c ci-constraints.txt
npm --prefix agentic-workflows-v2/ui install
```

Install the root package first, because both child packages depend on
`agentic-runtime-tools`. None of the three packages is on PyPI, so `pip` cannot
download it for you.

The `ci-constraints.txt` file is generated from `uv.lock`, and using it keeps your
local dependency versions aligned with CI.

The root package installs only `pyyaml`, `aiohttp`, and `pydantic`. Its larger
dependencies are extras:

| Root extra | Adds |
|---|---|
| `llm` | `anthropic` and `openai` |
| `langchain` | `langchain-core` |
| `media` | `numpy` |

The `dev` extra of `agentic-workflows-v2` and of `agentic-v2-eval` asks for all
three, so the commands above install them. Without `dev`, add the ones you need,
for example `python -m pip install -e ".[llm]" -c ci-constraints.txt`.

## Runtime extras

Extras are optional groups of dependencies, declared in
`agentic-workflows-v2/pyproject.toml`.

| Extra | Use it for |
|---|---|
| `dev` | pytest, coverage, Ruff, Black, mypy, test fakes, and schema tools |
| `server` | FastAPI, Uvicorn, multipart uploads, rate limiting, and JWT verification |
| `langchain` | The default adapter for named YAML workflows and LangGraph compilation during validation |
| `tracing` | OpenTelemetry SDK, OTLP exporters, Prometheus exporter, and client |
| `ek` | ExecutionKit integration |
| `eval` | The `agentic-evalkit` scoring bridge ([ADR-042](../adr/ADR-042-agentic-evalkit-adoption.md)) |
| `swe-ab` | `pandas`, used to build SWE-bench cases for `agentic-workflows-v2/evals/swe_ab` |
| `devex` | Process inspection used by development commands |
| `mcp` | The MCP client, which workflow steps need to call MCP tools |
| `redis` | Redis-backed shared state and replay storage |
| `sqlite` | Async SQLite support |
| `postgres` | PostgreSQL LangGraph checkpointer |
| `claude` | Claude Agent SDK integration |

To add one, include it in the same editable install command, as this example
does with `redis`:

```bash
python -m pip install \
  -e "./agentic-workflows-v2[dev,server,langchain,tracing,redis]" \
  -c ci-constraints.txt
```

A missing optional package causes a failure only when you select its feature, not
when the base runtime is imported. For example, if you request the PostgreSQL
checkpointer without the `postgres` extra, the runtime raises an install hint.

The `langchain` extra is the one most people miss, because named workflows
use the LangGraph engine by default. Without it, `agentic run` (with no
`--adapter native`) and `agentic validate` stop with an install hint, and
`agentic compare` shows the `langchain` row as failed and exits 1. The command,
from the repository root, is:

```bash
python -m pip install -e "./agentic-workflows-v2[langchain]" -c ci-constraints.txt
```

## Verify with a deterministic run

Run the `test_deterministic` workflow as shown in the
[quick start](quickstart.md), which does not call a model. Setting
`AGENTIC_NO_LLM=1` also protects you if you continue with an LLM-backed
workflow before you have configured provider credentials.

## Provider configuration

To use a real model, copy the environment template and set only the providers you
intend to use:

```bash
cp .env.example .env
```

PowerShell:

```powershell
Copy-Item .env.example .env
```

The variable for each provider (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, and so
on) is listed in [Configuration](../configuration.md#model-providers), along
with model overrides, endpoint settings, authentication, storage, and security
controls. Do not commit `.env` or provider credentials.

## Dashboard

Once the UI dependencies are installed, you can start the dashboard on Windows
with:

```bash
just dev
```

On any system, you can start the two processes yourself in separate terminals.

Terminal 1:

```bash
agentic serve --port 8010 --dev --no-open
```

Terminal 2:

```bash
npm --prefix agentic-workflows-v2/ui run dev
```

Then open `http://127.0.0.1:5173`, where Vite proxies `/api` and `/ws` to the
server on `http://127.0.0.1:8010`.

To serve the dashboard without Vite, build the production UI:

```bash
npm --prefix agentic-workflows-v2/ui run build
```

When `ui/dist` exists, the FastAPI application can serve that build from the
same origin as the API.

## PowerShell bootstrap

The runtime package also includes a Windows setup script that installs the
dependencies, builds the UI, and runs a workflow smoke check:

```powershell
.\agentic-workflows-v2\scripts\setup-dev.ps1
```

Run it from the repository root, and add `-SkipFrontend` to skip the UI or
`-SkipSmokeTest` to skip its workflow smoke check.

## Evaluation package

The full setup also installs the evaluation package, and you can verify that
its command works with:

```bash
agentic-v2-eval --help
python -m agentic_v2_eval --help
```

See [Evaluation architecture](../architecture-eval.md) and
[evaluation runners](../evaluation/runners.md) before supplying result files.

## Pre-commit hooks

If you plan to commit changes, install the hooks and run them once:

```bash
pre-commit install --install-hooks
pre-commit run --all-files
```

The hooks run Black, Ruff with import sorting, docformatter, detect-secrets, and
strict mypy for the evaluation package source. CI also runs pydocstyle on
selected runtime modules, which the local hook does not do, so see
[Contributing](../CONTRIBUTING.md) for the full pre-review checklist.

## Next steps

- [Quick start](quickstart.md)
- [CLI reference](../cli-reference.md)
- [First workflow](first-workflow.md)
- [Development guide](../development-guide.md)
