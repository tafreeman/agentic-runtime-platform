---
title: CLI reference
description: Current agentic command paths, inputs, defaults, and exit behavior.
tags:
  - reference
  - cli
---

# CLI reference

The `agentic` command is installed by the `agentic-workflows-v2` package, which
depends on the root `agentic-runtime-tools` package, so install
`agentic-runtime-tools` first. From the repository root:

```bash
python -m pip install -e . -c ci-constraints.txt
python -m pip install -e "./agentic-workflows-v2[server,langchain]" -c ci-constraints.txt
agentic --help
```

The `langchain` extra provides the default engine and is needed by
`agentic validate`, and the `server` extra is needed by `agentic serve`. When
its extra is missing, each of those two commands exits 1 and prints an install
command that works from the repository root, such as
`pip install -e './agentic-workflows-v2[langchain]'`.

Run commands from the repository root or pass explicit paths, because relative
workflow paths, input files, output files and checkpoint directories are
resolved from the current directory.

## Command map

| Command | Purpose |
|---|---|
| `agentic run` | Run a named or path-based YAML workflow |
| `agentic compare` | Run one workflow through multiple execution adapters |
| `agentic orchestrate` | Placeholder, hidden from `--help`: prints a notice and exits 1 (dynamic orchestration is not exposed through the CLI yet) |
| `agentic resume` | Read a saved execution checkpoint and report changed files |
| `agentic list` | List workflows, agents, tools, or execution adapters |
| `agentic validate` | Validate a workflow without running it |
| `agentic serve` | Start the FastAPI server (and the built UI, if `ui/dist` exists) |
| `agentic version` | Print the installed `agentic-workflows-v2` version |
| `agentic devex` | Run development checks |

## `agentic run`

```text
agentic run [OPTIONS] WORKFLOW
```

`WORKFLOW` is either the name of a built-in workflow such as `code_review` or a
path to a YAML file of your own, so you can run a custom workflow without
adding it to the package.

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--input`, `-i` | path | none | JSON file containing workflow inputs |
| `--output`, `-o` | path | none | Write the run result as JSON |
| `--dry-run` | flag | off | Validate and print the execution plan without running steps |
| `--verbose`, `-v` | flag | off | Print step-level details |
| `--adapter`, `-a` | text | `langchain` | Use `langchain` or `native` |
| `--log/--no-log` | flag | on | Save a JSON log of the run under `runs/default/` in the repository root |

The log holds each step's input, output, model and errors, in the same format
the app writes for its own runs, and the command prints the file's path.

The input option takes the path to a JSON file whose keys match the inputs that
the workflow declares:

```bash
agentic run code_review --input review-input.json --adapter native
```

`--output` writes a JSON summary with the same shape for both adapters (it is
not the full `WorkflowResult` model, so there is no `final_output` or
`overall_status` key):

| Key | Contents |
|---|---|
| `workflow_name` | Workflow that ran |
| `status` | Lowercase overall status, for example `success`, `failed` or `degraded` |
| `outputs` | The workflow's declared outputs |
| `steps` | Map of step name to `status`, `outputs`, and `error` |
| `errors` | List of error messages |
| `elapsed_seconds` | Wall-clock duration |

The command exits 1 when the workflow cannot be loaded or run, or when the
run's overall status is `failed` or `degraded`, and exits 0 otherwise. A run is
`degraded` when it finished but one or more steps returned placeholder output
because no model answered. The CLI names those steps, so you know which part of
the result is not real output. Only a native-engine step without an output
contract can degrade a run, because a step with a contract fails instead. With
`AGENTIC_NO_LLM=1` placeholders are expected and the run keeps its normal
status. For how the server reports this, see
[Known limitations](KNOWN_LIMITATIONS.md) section 2.2.

## `agentic compare`

```text
agentic compare [OPTIONS] WORKFLOW
```

`WORKFLOW` is the name of a built-in workflow, and unlike `agentic run`, this
command rejects a path to a YAML file.

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--input`, `-i` | path | required | JSON input file used for every adapter |
| `--adapters` | comma-separated text | `native,langchain` | Adapter names to run |

```bash
agentic compare code_review \
  --input review-input.json \
  --adapters native,langchain
```

The command prints status, step count and elapsed time for each adapter, and
exits 1 if any adapter's run is `failed` or `degraded`, because a one-sided
result is not a valid comparison. A failed row does not show why, so if the
`langchain` row fails, first check that the `langchain` extra is installed.

## `agentic orchestrate`

```text
agentic orchestrate [OPTIONS] TASK
```

`TASK` is a text description, but the command is currently a stub. It prints
that dynamic orchestration is not exposed through the default LangGraph
workflow path yet, points to `agentic run <workflow>`, and exits with status 1
without planning or running anything, whatever the options or `AGENTIC_NO_LLM`
setting. The options below are accepted but unused, and the orchestrator itself
is available from Python, as the [Pattern catalog](PATTERN_CATALOG.md) shows.

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--max-parallel`, `--max-steps` | integer | `3` | Maximum number of steps dispatched at the same time |
| `--verbose`, `-v` | flag | off | Print planning and execution details |

Use `agentic run <workflow>` for YAML-defined workflows.

## `agentic resume`

```text
agentic resume [OPTIONS] NAME
```

`NAME` is the checkpoint file name without its `.json` extension, and the
command loads `<checkpoint-dir>/<NAME>.json`.

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--checkpoint-dir` | path | `.agentic_checkpoints` | Directory containing checkpoint JSON files |
| `--fork` | text | none | After loading, branch an in-memory fork with this name and print its run id |

```bash
agentic resume my_run --checkpoint-dir ./checkpoints
agentic resume my_run --checkpoint-dir ./checkpoints --fork experiment_a
```

The command restores an `ExecutionContext`, compares tracked files with their
saved state, and reports which files changed, so you can add that notice to the
prompt of a resumed session. It does not restore a model's hidden conversation
state. `--fork` only calls `ExecutionContext.fork_session` and prints the new
run id, and the CLI does not write a checkpoint for the fork or continue the
run. Exit status is 1 when the checkpoint file is missing or cannot be
restored.

## `agentic list`

```text
agentic list [COMPONENT_TYPE]
```

`COMPONENT_TYPE` is one of:

- `workflows` (default)
- `agents`
- `tools` (needs the `langchain` extra; without it the list is empty)
- `adapters` (always names both engines, even when the `langchain` extra is
  missing)

```bash
agentic list
agentic list tools
```

## `agentic validate`

```text
agentic validate [OPTIONS] WORKFLOW
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--verbose`, `-v` | flag | off | Print workflow counts and the execution plan |
| `--strict` | flag | off | Exit 1 on warnings too, such as a step input that names an undeclared output |

Validation runs in two stages, and the second runs only when the first passes. A
structural lint checks YAML syntax, required fields and the step references in
`depends_on` and step inputs, and it needs no extras. The required fields are
`name` and `steps` for the workflow, and `name`, `agent` and `description` for
each step. Without `--strict`, warnings are printed and do not change the exit
status. The command then loads the
full workflow configuration and compiles it through LangGraph without calling a
provider, which is why that stage requires the `langchain` extra even when you
intend to run the workflow with the native adapter.

```bash
agentic validate code_review --verbose
agentic validate ./workflows/custom.yaml --strict
```

The command does not check for every dependency cycle, for wrong names in the
top-level `outputs` block, or for mistakes in the `evaluation` block.

## `agentic serve`

```text
agentic serve [OPTIONS]
```

| Option | Type | Default | Meaning |
|---|---|---|---|
| `--port`, `-p` | integer | `8000` | HTTP port |
| `--dev` | flag | off | Enable server auto-reload |
| `--no-open` | flag | off | Do not open a browser |

```bash
agentic serve --port 8010 --dev --no-open
```

The repository's `just dev` launcher uses backend port `8010` and Vite port
`5173`, while the standalone CLI uses port `8000` unless you override it. The
server binds to `127.0.0.1` only, so other machines cannot reach it without a
proxy in front, and it needs the `server` extra, which you install with
`python -m pip install -e "./agentic-workflows-v2[server]" -c ci-constraints.txt`.
Unless you pass `--no-open`, it also opens `http://localhost:<port>` in your
browser. When `agentic-workflows-v2/ui/dist` exists (after
`npm --prefix agentic-workflows-v2/ui run build`), the server also serves the
dashboard from the same address.

## `agentic version`

```bash
agentic version
```

Prints one line, `agentic-workflows-v2 version <version>`, and nothing about the environment.

## `agentic devex`

### Port checks

```bash
agentic devex port-guard --backend-port 8010 --frontend-port 5173
```

The command's built-in defaults are `8012` and `5174`, which differ from the
`8010` and `5173` that `just dev` uses, so pass the ports explicitly when you
check the standard development launcher. It exits 1 if either port is in use.

### Workspace tests

```bash
agentic devex workspace-test-runner
agentic devex workspace-test-runner --coverage
agentic devex workspace-test-runner --package agentic-workflows-v2
```

| Option | Default | Meaning |
|---|---|---|
| `--skip-integration` / `--no-skip-integration` | skip | Exclude or include tests marked `integration` |
| `--coverage` / `--no-coverage` | no coverage | Add coverage reporting |
| `--package` | all | Limit the run to `agentic-workflows-v2`, `agentic-v2-eval`, or `tools` |

### Workflow linter

```bash
agentic devex workflow-linter code_review
agentic devex workflow-linter ./workflow.yaml --strict
```

Without `--strict` the linter drops warnings and exits 1 only on errors, and
with it warnings count as violations too, so a workflow that has only warnings
fails the check.

## Environment behavior

- Settings are read from process environment variables and the repository
  `.env` file. See [Configuration](configuration.md).
- `AGENTIC_NO_LLM=1` installs fixed-response model substitutes for both
  execution engines, but it does not install missing optional packages.
- Named YAML runs default to `langchain`; runtime-generated DAGs use the native
  engine.
- Paths are relative to the shell's current directory.

## Getting help

Every group and command supports `--help`:

```bash
agentic --help
agentic run --help
agentic devex workspace-test-runner --help
```

Typer's generated help is the source of truth for the options of the version
you have installed, while this page describes the command behavior in the
current repository, so check `--help` first if the two disagree.
