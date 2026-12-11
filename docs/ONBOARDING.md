# Contributor onboarding

A path from a clean checkout to a verified workflow run and your first change.
Each step links to the page that owns the details.

## What is in this repository

| Path | Purpose |
|---|---|
| repository root and `tools/` | Shared `agentic-tools` Python package |
| `agentic-workflows-v2/` | Workflow runtime, CLI, and FastAPI server |
| `agentic-workflows-v2/ui/` | React dashboard |
| `agentic-v2-eval/` | Rubrics, evaluators, runners, and reports |
| `tests/e2e/` | Checks that cross package boundaries |
| `docs/` | Maintained guides, reference material, and ADRs |

The runtime has two execution engines. `native` implements the
platform-specific DAG behavior. `langchain` compiles compatible workflows to
LangGraph and is the default for `agentic run`. Use `agentic compare` to check
whether both produce compatible results; not every native-only feature is
supported by the LangGraph adapter. The [project overview](project-overview.md)
has the full repository map.

## 1. Install the workspace

You need Python 3.11 or newer, Node.js 22.22.2 or newer, Git, and PowerShell for
the repository's `just` recipes. Provider keys are optional. From the repository
root on Windows:

```text
just setup
```

On Linux and macOS, or on Windows without `just`, follow the
[manual installation commands](getting-started/installation.md#manual-setup).
Then verify the entry points:

```text
agentic version
agentic list workflows
agentic-v2-eval --version
```

If the virtual environment is not activated, call the executable directly in
PowerShell: `.\.venv\Scripts\agentic.exe version`.

## 2. Run a workflow without a provider

Follow the [quick start](getting-started/quickstart.md). It runs
`test_deterministic` with `AGENTIC_NO_LLM=1` and expects `Status: SUCCESS`. This
confirms workflow discovery, JSON input loading, dependency ordering, and result
construction. It does not test a provider. `--input` always takes a JSON file
path. For every command, see the [CLI reference](cli-reference.md).

## 3. Start the backend and dashboard

Run `just dev` on Windows, or start the two processes manually. Ports, health
endpoints, and lifecycle commands are in the
[development guide](development-guide.md#start-the-development-services).

## 4. Understand one workflow

Start with
`agentic-workflows-v2/agentic_v2/workflows/definitions/test_deterministic.yaml`.
It has two tier-0 agent steps. Tier-0 agents run deterministic Python handlers on
both engines, so this workflow never calls a model, with or without
`AGENTIC_NO_LLM=1`.

Then read `code_review.yaml`:

1. the workflow declares an input schema;
2. each step names an agent and its dependencies;
3. the loader validates the graph;
4. the selected engine schedules ready steps;
5. agents return typed step results;
6. the runtime combines them into a `WorkflowResult`.

For syntax and feature support, use [Workflow authoring](WORKFLOW_AUTHORING.md),
the [first workflow tutorial](getting-started/first-workflow.md),
[Runtime architecture](architecture-runtime.md), and the
[ADR index](adr/ADR-INDEX.md).

## 5. Configure a provider only when needed

Copy `.env.example` to `.env` and set the credential for the one provider you
intend to use. The variable for each provider is listed in
[Configuration](configuration.md#model-providers). With the backend running,
probe the current routing:

```powershell
Invoke-RestMethod http://127.0.0.1:8010/api/models/probe
```

A successful deterministic run is a runtime smoke test, not proof that live
inference works.

## 6. Run an evaluation

The evaluation package scores structured results. It does not run a workflow
for you. Create `results.json`:

```json
[
  {
    "Accuracy": 0.9,
    "Completeness": 0.8,
    "Efficiency": 0.75
  }
]
```

Score it with the bundled default rubric:

```text
agentic-v2-eval evaluate results.json --output scored.json
agentic-v2-eval report scored.json --format markdown --output report.md
```

Use `--fail-under <0.0-1.0>` when a script or CI job should fail below a
threshold. See the
[evaluation package README](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-v2-eval/README.md)
for its exit codes and Python API.

## 7. Make a change

Keep changes within their package unless the architecture explicitly requires
a cross-package dependency. Paths in this table are relative to
`agentic-workflows-v2/` unless stated otherwise.

| Change | Start here |
|---|---|
| Workflow YAML | `agentic_v2/workflows/definitions/` |
| Runtime execution | `agentic_v2/engine/` |
| Model routing | `agentic_v2/models/` |
| API route | `agentic_v2/server/routes/` |
| Dashboard page | `ui/src/pages/` |
| Evaluation logic | `agentic-v2-eval/src/agentic_v2_eval/` |
| Shared provider or benchmark code | `tools/` |
| Persona prompt | `agentic_v2/prompts/` |

Add a focused regression test beside the package you change. If a Pydantic
wire contract changes, regenerate its JSON Schema and TypeScript types as
described in [Contributing](CONTRIBUTING.md#change-generated-contracts).

## 8. Validate before review

Use the narrow test commands in the [development guide](development-guide.md#choose-the-right-test)
while editing. Before requesting review, run the checks in
[Contributing](CONTRIBUTING.md#run-checks), which also covers the branch,
commit, and pull request rules.

## Common problems

| Problem | Check |
|---|---|
| `agentic` is not found | Activate `.venv` or call its executable directly |
| A named workflow is missing | Run `agentic list workflows`; pass a YAML path for a custom file |
| `--input` fails to parse | Pass a file path containing valid JSON |
| The dashboard has network errors | Confirm the backend is listening on `8010` |
| A model-backed step fails | Check its provider variable and use the dashboard Models page or `/api/models/probe` |
| Native works but LangGraph fails | Inspect workflow capabilities and adapter support |

See [Troubleshooting](operations/troubleshooting.md) for more. For security
reports, follow the
[security policy](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/SECURITY.md).
For usage questions, use
[support](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/SUPPORT.md).
