---
title: Getting started
description: Choose the shortest setup path for running, authoring, or integrating Agentic Runtime Platform.
tags:
  - getting-started
---

# Getting started

Pick the section below that matches the work you want to do. The system
requirements and the installation commands are in
[Installation](installation.md), so start there if you have not set up the
workspace yet.

## Run an existing workflow

Start with the [quick start](quickstart.md) to verify the runtime without
provider credentials. You will install the workspace, create a JSON input file,
run the deterministic workflow, and inspect the result. Setting
`AGENTIC_NO_LLM=1` lets you run an LLM-backed workflow without provider calls,
but it returns fixed placeholder text, so it checks control flow rather than
model quality.

## Write a workflow

Start with [your first workflow](first-workflow.md), which shows you how to
define steps, dependencies, inputs, and outputs in YAML. After that, continue
with:

- [Workflow authoring](../WORKFLOW_AUTHORING.md) for the full schema;
- [Workflow reference](../workflows/index.md) for the shipped definitions; and
- [Pattern catalog](../PATTERN_CATALOG.md) for branching, fan-in, loops, and
  review patterns.

## Run the server and dashboard

After [installation](installation.md) on Windows, run `just dev`, which starts
FastAPI on `http://127.0.0.1:8010` and Vite on `http://127.0.0.1:5173`, with the
UI proxying `/api` and `/ws` to the backend. You can use `just dev-status` to
inspect the processes and `just dev-stop` to stop them. On Linux or macOS, use
the [two-terminal commands](installation.md#dashboard) instead. Once both are
running, the [five-minute demo](../DEMO.md) walks you through the dashboard.

## Integrate the platform

| Need | Reference |
|---|---|
| CLI commands and exit behavior | [CLI reference](../cli-reference.md) |
| HTTP, SSE, and WebSocket routes | [API contracts](../api-contracts-runtime.md) |
| Environment variables | [Configuration](../configuration.md) |
| Runtime and package boundaries | [Architecture](../ARCHITECTURE.md) |
| Runnable Python examples for engines, cost caps, approvals, and scoring | [Integration recipes](adapter-recipes.md) |
| Authentication and tool controls | [Security hardening](../operations/security-hardening.md) |
| Deployment gaps and workarounds | [Known limitations](../KNOWN_LIMITATIONS.md) |

If a command fails, use the [troubleshooting guide](../operations/troubleshooting.md)
and check [known limitations](../KNOWN_LIMITATIONS.md) before opening an issue.
