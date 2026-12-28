<div align="center">

# Agentic Runtime Platform

Define multi-step AI workflows in YAML, run them, watch them, and score the results.

[![CI](https://github.com/tafreeman/agentic-runtime-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/tafreeman/agentic-runtime-platform/actions/workflows/ci.yml)
[![Nightly E2E](https://github.com/tafreeman/agentic-runtime-platform/actions/workflows/nightly.yml/badge.svg)](https://github.com/tafreeman/agentic-runtime-platform/actions/workflows/nightly.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
![coverage](https://img.shields.io/badge/coverage-84%25%20gated%20subset-brightgreen)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Documentation](https://img.shields.io/badge/docs-MkDocs-blue.svg)](https://tafreeman.github.io/agentic-runtime-platform/)

[Documentation](https://tafreeman.github.io/agentic-runtime-platform/) ·
[Quick start](https://tafreeman.github.io/agentic-runtime-platform/getting-started/quickstart/) ·
[Architecture](https://tafreeman.github.io/agentic-runtime-platform/ARCHITECTURE/) ·
[Known limitations](https://tafreeman.github.io/agentic-runtime-platform/KNOWN_LIMITATIONS/)

</div>

## What it is

Agentic Runtime Platform (ARP) is a Python and React project for building AI
workflows that need more than one step, such as a code review that parses a
file, analyzes it from two angles in parallel, and then combines the findings.
You describe the steps and their dependencies in a YAML file, and ARP runs them
in dependency order, sends each step to a suitable model, and records the run
so you can inspect it in the web dashboard. A separate evaluation package
scores the outputs.

When a step fails, the steps that depend on it do not run. ARP refuses to load
a workflow whose step input names a step that does not exist, and
`agentic validate` warns about an input that names an undeclared output,
because that is usually a typo.

Terms used on this page:

| Term | Meaning |
|---|---|
| Workflow | A YAML file that lists steps, their inputs, and their outputs. |
| DAG | Directed acyclic graph. The steps plus the "this step needs that one first" links between them, with no loops back. |
| LLM | Large language model, such as GPT, Claude, or Gemini. |
| Agent | The worker that carries out one step. Some agents run plain Python. Others call a model. |
| Tier | How capable (and costly) a model a step needs. Tier 0 runs plain Python with no model. Tiers 1 to 5 use larger models. |
| Engine (adapter) | The code that runs a workflow. ARP has two: a built-in "native" DAG engine, and an adapter for [LangGraph](https://github.com/langchain-ai/langgraph), a workflow library from the LangChain project. |
| Extra | An optional group of Python packages you add at install time, for example `[langchain]`. |

## Who it is for

- Developers who want to run multi-step LLM workflows on their own machine or
  server, and see each step's inputs, outputs, and errors.
- Architects who want a working reference for model routing, approval checks
  on risky tools, tracing, and evaluation.
- Anyone comparing two workflow engines on the same YAML definition.

ARP is a codebase you install and run yourself, not a hosted service, so read
[Known limitations](docs/KNOWN_LIMITATIONS.md) before you run it for other
people or for a long time.

## What it does

| Area | What you get |
|---|---|
| Workflow runtime | Loads YAML, checks inputs and runs independent steps at the same time. It waits on dependencies, supports conditional steps, bounded loops, retries and timeouts, and saves a run record. |
| Two engines | A native DAG engine with few dependencies and a LangGraph adapter, both behind one `ExecutionEngine` interface. `agentic run` uses LangGraph unless you pass `--adapter native`, so install the `langchain` extra or pass that flag. |
| Model routing | Picks a model by tier, tracks provider health, falls back to the next model in a chain, and pauses calls to a failing provider (a "circuit breaker"). |
| Tool controls | Each step lists the tools it may use. Risky tools (shell, file write or delete, HTTP POST, Python execution and app builds) need approval, and with no approver set up those calls are refused. |
| Server and dashboard | A FastAPI web server with live run events over SSE (server-sent events) and WebSocket, plus a React dashboard for workflows, runs, a workflow editor, model settings, datasets, and evaluations. |
| Evaluation | YAML scoring rubrics, objective metrics, batch and streaming runners, optional LLM-as-judge scoring (one model grades another model's output), and reports. |
| Integrations | OpenTelemetry tracing, Prometheus metrics, optional Redis for shared state, and an MCP (Model Context Protocol) client, so workflow steps can call tools on other servers after approval. |

Shipped workflows live in
[`agentic_v2/workflows/definitions`](agentic-workflows-v2/agentic_v2/workflows/definitions/).
They include `code_review`, `bug_resolution`, `fullstack_generation`,
`consensus_review`, `iterative_review`, `plan_tribunal`,
`app_improvement_review` and `conditional_branching`, along with two test
workflows, `test_deterministic` and `test_workflow`, that need no model. The
[workflow reference](docs/workflows/index.md) describes the inputs, steps and
outputs of each one.

## Quick start

### Requirements

- Python 3.11 or newer
- Node.js 22.22.2 or newer and npm, for the dashboard and its tests (CI uses
  Node 22)
- Git
- Optional: [`just`](https://github.com/casey/just) (Linux, macOS, and Windows;
  the `just dev*` recipes are Windows only).

You do not need any model credentials for the quick start, because its workflow
never calls a model.

### Install

The repository holds three Python packages, and none of them is on PyPI, so
install them from a clone. Install the root package (`agentic-runtime-tools`)
first, because the other two depend on it.

Linux or macOS, without `just`:

```bash
git clone https://github.com/tafreeman/agentic-runtime-platform.git
cd agentic-runtime-platform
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

Any system, with `just`:

```bash
git clone https://github.com/tafreeman/agentic-runtime-platform.git
cd agentic-runtime-platform
just setup
```

`just setup` runs the same installation into `.venv` but does not activate the
environment, so run `source .venv/bin/activate` on Linux or macOS, or
`.\.venv\Scripts\Activate.ps1` in PowerShell before you go on.

What gets installed:

- `ci-constraints.txt` pins the package versions CI uses, so your environment
  matches the one the tests run in.
- The `dev` extra adds the test and lint tools, plus the optional `openai`,
  `anthropic`, `langchain-core` and `numpy` packages that `tools/` uses.
- The `langchain` extra adds LangGraph and the provider packages the default
  engine needs. If you leave it out, the CLI prints an install hint, and you
  can add it from the repository root with:

  ```bash
  python -m pip install -e "./agentic-workflows-v2[langchain]" -c ci-constraints.txt
  ```

Check the install:

```bash
agentic version
agentic list workflows
```

[Installation](docs/getting-started/installation.md) lists every optional extra
and gives a PowerShell version of the manual steps.

### Run your first workflow

Your first run uses `test_deterministic`, a two-step workflow that needs no
model, so it checks the install without costing anything. `AGENTIC_NO_LLM=1` is
a safety switch, and any step that tries to call a model while it is set gets
fixed placeholder text instead of a real call.

Bash:

```bash
AGENTIC_NO_LLM=1 agentic run test_deterministic \
  --input agentic-workflows-v2/tests/fixtures/deterministic_input.json
```

PowerShell:

```powershell
$env:AGENTIC_NO_LLM = "1"
agentic run test_deterministic `
  --input agentic-workflows-v2/tests/fixtures/deterministic_input.json
```

When it works, the run ends with `Status: SUCCESS` and prints two outputs,
`processed_text` and `step_count`.

Notes:

- `--input` takes the path to a JSON file, not inline JSON.
  - If you write your own input file in Windows PowerShell 5.1, use
    `Set-Content -Encoding ascii`, because `-Encoding utf8` adds a byte-order
    mark that the CLI rejects.
- The [quick start guide](docs/getting-started/quickstart.md) also shows how
  to save the result to a file and read it.

### Try both engines

Named workflows run on the LangGraph engine by default, and `--adapter native`
switches to the native engine. The first command below runs the native engine
alone, and the second runs both so you can compare them:

```bash
agentic run test_deterministic \
  --input agentic-workflows-v2/tests/fixtures/deterministic_input.json \
  --adapter native

agentic compare test_deterministic \
  --input agentic-workflows-v2/tests/fixtures/deterministic_input.json \
  --adapters native,langchain
```

`agentic compare` prints a table with the status, step count and time for each
engine, and it exits with an error if either one failed.

### Open the dashboard

On Windows, `just dev` starts the server and the dashboard together, and
`just dev-stop` stops them. On other systems, start them yourself in two
terminals with the virtual environment active:

```bash
# Terminal 1: API server
AGENTIC_NO_LLM=1 agentic serve --port 8010 --no-open

# Terminal 2: dashboard
npm --prefix agentic-workflows-v2/ui run dev
```

Then open:

- Dashboard: `http://127.0.0.1:5173`
- API health check: `http://127.0.0.1:8010/api/health`
- API docs (OpenAPI): `http://127.0.0.1:8010/docs`

You do not have to build the dashboard to use the API. Until you build it with
`npm --prefix agentic-workflows-v2/ui run build`, the bare address
`http://127.0.0.1:8010/` serves a status page that links to `/docs`,
`/api/health` and `http://127.0.0.1:5173`. After the build, the server shows
the dashboard at that address too.

`agentic serve` uses port 8000 unless you pass `--port`, and the dashboard's
development server forwards API calls to port 8010, so pass `--port 8010`. Once
both are up, the [five-minute demo](docs/DEMO.md) walks you through a run in
the dashboard.

## Usage

### Main commands

| Command | What it does |
|---|---|
| `agentic run WORKFLOW --input FILE` | Run a built-in workflow by name, or a YAML file by path. Add `--adapter native`, `--output result.json`, `--dry-run`, or `--verbose`. |
| `agentic compare WORKFLOW --input FILE` | Run the same built-in workflow on several engines and compare status, step count, and time. |
| `agentic validate WORKFLOW` | Check a workflow without running it. Add `--strict` to fail on warnings, for use in CI. Needs the `langchain` extra. |
| `agentic list workflows` | List workflows. Also accepts `agents`, `tools`, or `adapters`. |
| `agentic serve` | Start the API server. It also serves the dashboard if you built it (`ui/dist`). Needs the `server` extra. |
| `agentic resume NAME` | Load a saved run checkpoint and report which tracked files changed since. |
| `agentic version` | Print the installed version. |
| `agentic devex ...` | Developer checks: port guard, workspace test runner, workflow linter. |
| `agentic orchestrate` | Not available yet. Prints a notice and exits with code 1. |

The table gives one line per command, and the
[CLI reference](docs/cli-reference.md) lists every option, default, and exit
code.

### Write a workflow

This is the shipped `test_deterministic` workflow, where `step2` waits for
`step1` and reads its output:

```yaml
name: test_deterministic
description: Simple deterministic workflow for testing (no LLM calls)
version: "1.0"

inputs:
  input_text:
    type: string
    description: Text to process
    required: true

outputs:
  processed_text:
    from: ${steps.step1.outputs.result}
  step_count:
    from: ${steps.step2.outputs.count}

steps:
  - name: step1
    agent: tier0_process
    description: Process input text (tier-0, no LLM)
    inputs:
      text: ${inputs.input_text}
    outputs:
      result: processed_text

  - name: step2
    agent: tier0_counter
    description: Count characters (tier-0, no LLM)
    depends_on: [step1]
    inputs:
      text: ${steps.step1.outputs.result}
    outputs:
      count: count_value
```

How to read it:

- `inputs` are the values a caller passes in, and top-level `outputs` are what
  the run returns.
- Each step names an `agent`, and the `tier0_` prefix means it runs plain
  Python.
- `depends_on` makes a step wait for another step, so `step2` starts only after
  `step1` succeeds.
- `${inputs.NAME}` reads a workflow input, and `${steps.STEP.outputs.KEY}`
  reads an earlier step's output.

To build your own, follow
[First workflow](docs/getting-started/first-workflow.md), then use the
[workflow authoring guide](docs/WORKFLOW_AUTHORING.md) for the full schema. These
two commands check a file and show its execution plan before you run it for
real:

```bash
agentic validate ./my-workflow.yaml
agentic run ./my-workflow.yaml --input my-input.json --dry-run
```

### Use a real model

1. Copy the settings template with `cp .env.example .env` (PowerShell:
   `Copy-Item .env.example .env`).
2. Set the key for one provider, for example `OPENAI_API_KEY` or
   `ANTHROPIC_API_KEY`.
3. Unset `AGENTIC_NO_LLM`, because placeholder text replaces every model call
   while it is set.
4. Run a workflow and pass the inputs it needs.

Do not commit `.env`, since it holds your provider credentials. The
[configuration reference](docs/configuration.md) lists the runtime settings,
including authentication and storage.

### Use it from Python

You can also skip the CLI and call the engines, model router and approval
system directly from Python.
[Integration recipes](docs/getting-started/adapter-recipes.md) has runnable
examples for switching engines, building a DAG in code, capping model cost,
registering an approver and scoring output.

## Supported model providers

| Provider | Main setting | Engines |
|---|---|---|
| OpenAI | `OPENAI_API_KEY` | Both |
| Anthropic | `ANTHROPIC_API_KEY` | Both |
| Google Gemini | `GEMINI_API_KEY` (LangGraph also reads `GOOGLE_API_KEY`) | Both |
| NVIDIA NIM | `NVIDIA_API_KEY` (or `NVIDIA_BASE_URL` for self-hosted) | Both |
| OpenRouter | `OPENROUTER_API_KEY` | Both |
| Ollama (local models) | `OLLAMA_BASE_URL` | Both |
| Azure OpenAI | `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT` | Both |
| Azure AI Foundry | `AZURE_FOUNDRY_API_KEY`, `AZURE_FOUNDRY_ENDPOINT` | Both |
| Mistral La Plateforme | `MISTRAL_API_KEY` | LangGraph only |
| DigitalOcean Serverless Inference | `DIGITALOCEAN_TOKEN` | LangGraph only |

"LangGraph only" means the native engine has no backend for that provider and
fails if you ask for it.

For Ollama models, ARP tries your local Ollama first. When the model is not on
your machine and `OLLAMA_API_KEY` is set, ARP sends the request to Ollama Cloud
instead, so leave `OLLAMA_API_KEY` unset if you want requests to stay local.
With the key set, tiers 2 to 4 try DeepSeek V4.1 Flash on Ollama Cloud before any
other provider, and each call uses credits from your Ollama plan.

## How it fits with other tools

- **LangGraph and LangChain:** the default engine, installed with the
  `langchain` extra.
- **OpenTelemetry and Prometheus:** tracing and metrics, installed with the
  `tracing` extra, with local collector configs in [`otel/`](otel/).
- **Redis:** optional shared circuit-breaker state and stored run events across
  server copies, installed with the `redis` extra.
- **MCP servers:** with the `mcp` extra, a
  [workflow step can call tools](docs/WORKFLOW_AUTHORING.md#mcp-tools) on servers
  that you list in `.mcp.json`, over stdio, streamable HTTP or WebSocket. Nothing
  starts until you register an approval provider. Your own Python code can also use the
  [MCP client](agentic-workflows-v2/agentic_v2/integrations/mcp/README.md) to
  read resources and fetch prompts.
- **ExecutionKit and agentic-evalkit:** optional packages from PyPI, added
  with the `ek` and `eval` extras.
- **Docker:** `docker-compose.yml` runs the backend, the frontend, an
  OpenTelemetry collector and Jaeger, and deployment examples are in
  [`infra/`](infra/).

## Limitations and known gaps

These are the gaps you are most likely to hit, and the full list, with
workarounds, is in [Known limitations](docs/KNOWN_LIMITATIONS.md).

- **LangGraph is the default engine**, so `agentic run` needs the `langchain`
  extra unless you pass `--adapter native`, `agentic compare` needs it unless
  you pass `--adapters native`, and `agentic validate` always needs it.
- **A saved API run can say `success` without a model.** The shipped workflows
  fail when no model answers, but on the native engine a step with no output
  contract returns placeholder text instead. The CLI then prints
  `Status: DEGRADED` and exits with code 1, and the server's live
  `workflow_end` event says `degraded`, but the saved run keeps the status
  `success` and lists the steps under `extra.degraded_steps`. With
  `AGENTIC_NO_LLM=1` placeholders are expected and nothing is flagged.
- **No-LLM mode tests the plumbing only**, because `AGENTIC_NO_LLM=1` returns
  fixed text. It does not test answer quality, structured output or tool
  choice, and workflows that expect JSON or code from a model can fail in this
  mode. See [No-LLM mode](docs/NO_LLM_MODE.md).
- **Approvals are code-only**, which means risky tools are refused until you
  register an approver in Python, and the dashboard has no approve or reject
  button yet.
- **Security is off by default**, so API authentication stays disabled until
  you set `AGENTIC_API_KEY` or turn on OIDC (token-based single sign-on).
  Without authentication, any caller can choose any tenant with the
  `X-Tenant-ID` header.
- **Rate limits are per process.** Each server copy keeps its own count, so if
  you run several copies, put a shared limiter in front of them.
- **`execute_python` is not a sandbox.** It blocks some risky code by
  pattern, but the child process keeps the server's file and network access.
- **The SSRF guard is not a full boundary.** SSRF (server-side request forgery)
  tricks a server into calling internal addresses, and the guard blocks private
  and loopback addresses, but you still need network-level egress rules against
  hostile DNS.
- **CI does not call real providers**, so a green build does not prove that
  every provider accepts current requests.

## Project status

- `main` is well ahead of the last tag, `v0.3.0`, and that tag has no GitHub
  release, so the releases page still shows `v0.1.0`.
- The project is in active development, and the package versions are
  `agentic-workflows-v2` 0.1.0, `agentic-runtime-tools` 0.1.0 and
  `agentic-v2-eval` 0.3.0. The next platform release is planned as
  `v0.4.0-rc.1` (see [`release-manifest.toml`](release-manifest.toml) and the
  [changelog](CHANGELOG.md)).
- CI enforces an 84% coverage floor (lines and branches) on the runtime, and
  only the modules that need the `ek` or `claude` extra sit outside that
  number. For current test results, see the
  [CI runs](https://github.com/tafreeman/agentic-runtime-platform/actions/workflows/ci.yml).
- Design decisions are written down as ADRs (architecture decision records)
  in [`docs/adr/`](docs/adr/ADR-INDEX.md).

## Repository layout

```text
agentic-runtime-platform/
├── agentic-workflows-v2/
│   ├── agentic_v2/           # Runtime, CLI, server, model providers, MCP client
│   ├── tests/                # Runtime tests
│   └── ui/                   # React + Vite dashboard
├── agentic-v2-eval/          # Evaluation package (rubrics, runners, reports)
├── tools/                    # Shared provider and benchmark helpers (agentic-runtime-tools)
├── tests/e2e/                # Tests that span packages
├── docs/                     # Documentation site and ADRs
├── examples/                 # Example scripts (some need a provider; see examples/README.md)
├── datasets/                 # Evaluation fixtures
├── infra/                    # Deployment examples
├── load/                     # k6 load tests and saved results
├── otel/                     # Local tracing and metrics config
├── proofs/                   # Lean 4 proofs about the scheduler
└── scripts/                  # Repo checks, eval gate, doc generators
```

Keep package boundaries intact, and read [Architecture](docs/ARCHITECTURE.md)
and the related ADR before adding an import across packages.

## Development

Run these tests and checks from the repository root with the virtual
environment active:

```bash
python -m pytest agentic-workflows-v2/tests -q   # runtime tests
python -m pytest agentic-v2-eval/tests -q        # evaluation package tests
python -m pytest tests/e2e -q                    # cross-package tests
npm --prefix agentic-workflows-v2/ui test        # dashboard unit tests
npm --prefix agentic-workflows-v2/ui run build   # type-check and build the dashboard
pre-commit run --all-files                       # format, lint, type, and secret checks
python agentic-workflows-v2/scripts/check_docs_refs.py
python scripts/check-doc-drift.py
python scripts/generate_doc_stats.py --check
```

`just test` runs the four test commands, and `just docs` runs the last three.

To watch the approval gate refuse risky tools when no approver is set:

```bash
python -m pytest agentic-workflows-v2/tests/test_approval_gates.py -k fails_closed -v
```

The branch, commit, and pull request rules are in
[Contributing](CONTRIBUTING.md).

## Documentation

| I want to | Read |
|---|---|
| Install and run one workflow | [Quick start](docs/getting-started/quickstart.md) |
| See every install option and extra | [Installation](docs/getting-started/installation.md) |
| Look up a CLI command | [CLI reference](docs/cli-reference.md) |
| Write a workflow | [First workflow](docs/getting-started/first-workflow.md), [Workflow authoring](docs/WORKFLOW_AUTHORING.md) |
| Understand how it works | [Architecture](docs/ARCHITECTURE.md) |
| Call the HTTP or WebSocket API | [API contracts](docs/api-contracts-runtime.md) |
| Configure providers and security | [Configuration](docs/configuration.md), [Security hardening](docs/operations/security-hardening.md) |
| Work on the dashboard | [UI architecture](docs/architecture-ui.md) |
| Score outputs | [Evaluation overview](docs/architecture-eval.md) |
| Deploy and operate | [Operations](docs/operations/index.md) |
| See load-test evidence | [Load and shared-state evidence](docs/flagship.md) |
| Check known gaps | [Known limitations](docs/KNOWN_LIMITATIONS.md) |
| Look up a term | [Glossary](docs/GLOSSARY.md) |
| Read design decisions | [ADR index](docs/adr/ADR-INDEX.md) |

If you find a security issue, report it privately as described in the
[security policy](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE).
