---
title: Agentic Runtime Platform
description: Documentation for the workflow runtime, server, UI, and evaluation package.
hide:
  - toc
---

# Agentic Runtime Platform

Agentic Runtime Platform runs YAML-defined AI workflows. Each workflow is a
directed acyclic graph: steps declare their inputs, outputs, and dependencies;
the runtime schedules ready steps, runs independent work concurrently, and
prevents downstream steps from using failed or missing outputs.

You get a Python runtime and CLI, a FastAPI server, a React dashboard, an
evaluation package, and shared model utilities. You can develop locally without
provider credentials, although real model calls need them.

[Run the quick start](getting-started/quickstart.md){ .md-button .md-button--primary }
[Read the architecture](ARCHITECTURE.md){ .md-button }
[Check known limitations](KNOWN_LIMITATIONS.md){ .md-button }

## Quick start

With [`uv`](https://docs.astral.sh/uv/) (recommended, cross-platform):

```bash
git clone https://github.com/tafreeman/agentic-runtime-platform.git
cd agentic-runtime-platform
uv sync --all-packages --all-extras
npm --prefix agentic-workflows-v2/ui install
```

For this setup, prefix the `agentic` commands below with `uv run` to use the
workspace virtual environment.

Or with [`just`](https://github.com/casey/just) (Linux, macOS, and Windows):

```bash
git clone https://github.com/tafreeman/agentic-runtime-platform.git
cd agentic-runtime-platform
just setup
```

After `just setup`, activate `.venv`: use `source .venv/bin/activate` on
Linux or macOS, or `.\.venv\Scripts\Activate.ps1` in PowerShell.

Create a JSON input file and run the deterministic workflow:

```bash
printf '{"input_text":"Hello World"}\n' > /tmp/agentic-input.json
AGENTIC_NO_LLM=1 agentic run test_deterministic \
  --input /tmp/agentic-input.json
```

PowerShell:

```powershell
'{"input_text":"Hello World"}' |
  Set-Content -Encoding ascii .\agentic-input.json
$env:AGENTIC_NO_LLM = "1"
agentic run test_deterministic --input .\agentic-input.json
```

Expected result: `Status: SUCCESS`. The input option takes a file path, not
inline JSON. `AGENTIC_NO_LLM=1` replaces model calls with a fixed response, so
it checks workflow structure and event streaming, not response quality. See the
[detailed quick start](getting-started/quickstart.md).

## Choose a starting point

| Goal | Read |
|---|---|
| Install the runtime or UI | [Installation](getting-started/installation.md) |
| Learn every CLI command | [CLI reference](cli-reference.md) |
| Write a YAML workflow | [First workflow](getting-started/first-workflow.md) |
| Understand engine behavior | [Architecture](ARCHITECTURE.md) |
| Integrate with the API | [Runtime API contracts](api-contracts-runtime.md) |
| Configure providers and security | [Configuration](configuration.md) |
| Switch engines, cap model cost, wire approvals, score output | [Integration recipes](getting-started/adapter-recipes.md) |
| Evaluate workflow output | [Evaluation architecture](architecture-eval.md) |
| Deploy or troubleshoot the service | [Operations](operations/index.md) |
| Contribute a change | [Contributing](CONTRIBUTING.md) |

## How a run works

```mermaid
flowchart LR
    D["YAML definition"] --> L["Loader and validation"]
    L --> G["Step graph"]
    G --> E{"Execution adapter"}
    E -->|native| N["Native DAG executor"]
    E -->|langchain| LC["LangGraph adapter"]
    N --> R["Model router and tools"]
    LC --> R
    R --> O["Run result and events"]
    O --> U["CLI, API, and dashboard"]
    O --> V["Evaluation"]
```

Named YAML workflows default to the LangGraph adapter. Pass
`--adapter native` for the built-in DAG engine. Runtime-generated `DAG` and
`Pipeline` objects use the native engine. Both engines remain supported. See
the [project overview](project-overview.md) for capabilities and the repository
map.

## Repository numbers

<div class="stat-strip" markdown>
<div class="stat-item">
  <div class="stat-value">84%</div>
  <div class="stat-label">Coverage gate, CI-enforced</div>
</div>
<div class="stat-item">
  <div class="stat-value">58</div>
  <div class="stat-label">ADRs</div>
</div>
<div class="stat-item">
  <div class="stat-value">8</div>
  <div class="stat-label">Production workflows</div>
</div>
</div>

The ADR and workflow counts are generated from the source tree by
`scripts/generate_doc_stats.py`, and CI fails if they drift. The coverage gate
is the `fail_under` value in `agentic-workflows-v2/pyproject.toml`. It covers
the runtime package except the modules that need the `ek` or `claude` extra
(see [Known limitations](KNOWN_LIMITATIONS.md)).

58 architecture decision records capture accepted, rejected, superseded, and
proposed choices. The [ADR index](adr/ADR-INDEX.md) is the source of truth for
their status. For test results, see the
[CI workflow](https://github.com/tafreeman/agentic-runtime-platform/actions/workflows/ci.yml).

## Scope and limitations

The repository includes controls for serious development and testing, but a
deployment still needs operator decisions:

- configure API-key or OIDC authentication;
- place shared rate limiting at the edge for multiple replicas;
- choose durable stores for run records and replay data;
- register an approval provider for approval-required tools (those calls are
  denied until one is registered);
- apply network-level egress controls for high-assurance environments;
- run provider-specific integration tests for every configured provider.

Review [Known limitations](KNOWN_LIMITATIONS.md),
[Security hardening](operations/security-hardening.md), and
[Deployment](deployment-guide.md) before exposing the service.
