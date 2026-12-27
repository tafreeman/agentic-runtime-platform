---
title: Quick start
description: Install the workspace, run the deterministic workflow, and inspect its result.
tags:
  - getting-started
---

# Quick start

This walkthrough verifies the CLI, workflow discovery, input validation,
dependency ordering, and result serialization, and it does not need a provider
credential.

## 1. Install

You need Python 3.11+, Node.js 22.22.2+, and npm (CI uses Node 22). An older
Node (20.19+ or 22.12+) is enough for `npm run dev` and `npm run build`, but
the UI test dependencies (Vitest 5, jsdom 30) need Node 22.22.2+, 24.15+, or
26+.

With [`just`](https://github.com/casey/just) on Linux, macOS, or Windows:

```bash
git clone https://github.com/tafreeman/agentic-runtime-platform.git
cd agentic-runtime-platform
just setup
```

The `just setup` command creates `.venv` and installs into it, but it does not
activate the environment in your shell. Run `source .venv/bin/activate` on Linux
or macOS, or `.\.venv\Scripts\Activate.ps1` in PowerShell.

Without `just`, follow the [manual setup](installation.md#manual-setup) instead.
Both ways install the root tools package first, then the runtime with the
`langchain` extra (the default adapter for named workflows), the evaluation
package, and the UI dependencies.

Once installation finishes, verify that the CLI works:

```bash
agentic version
agentic list workflows
```

## 2. Create the input file

The `agentic run --input` option accepts the path to a JSON file, not inline
JSON, and the deterministic workflow requires one string named `input_text`. The
repository ships a ready-made input at
`agentic-workflows-v2/tests/fixtures/deterministic_input.json` that you can
pass directly, or you can create your own:

Bash:

```bash
printf '{"input_text":"hello"}\n' > /tmp/agentic-input.json
```

PowerShell:

```powershell
'{"input_text":"hello"}' |
  Set-Content -Encoding ascii .\agentic-input.json
```

Use `-Encoding ascii` (or the shipped fixture) here, because Windows PowerShell
5.1 writes a byte-order mark (BOM) with `-Encoding utf8`, and the CLI rejects a
BOM-prefixed file with `Unexpected UTF-8 BOM`. PowerShell 7 does not add one.

## 3. Run the workflow

Bash:

```bash
AGENTIC_NO_LLM=1 agentic run test_deterministic \
  --input /tmp/agentic-input.json
```

PowerShell:

```powershell
$env:AGENTIC_NO_LLM = "1"
agentic run test_deterministic --input .\agentic-input.json
```

When the run succeeds, it ends with this status:

```text
Status: SUCCESS
```

The run also prints the workflow outputs, `processed_text` and `step_count`,
which come from its two tier-0 agent steps. `step1` reads and processes
`input_text`, and `step2` waits for `step1` and counts the processed
characters. Tier-0 agents run deterministic Python handlers on both execution
engines, so this workflow never calls a model. `AGENTIC_NO_LLM=1` is a
safeguard that replaces every model call with fixed placeholder text
(`PlaceholderChatModel` on the LangGraph path, a mock backend on the native
path). This protects you from an accidental provider call if you move on to an
LLM-backed workflow, but it does not test response quality. The command may log
input-mapping or tool-provider warnings while still completing successfully.

To see what happened at each step, add `--verbose`, which prints the execution
plan and step result table:

```bash
agentic run test_deterministic \
  --input /tmp/agentic-input.json \
  --verbose
```

## 4. Save the result

To keep a record of the run, use `--output` to write a JSON summary of it. A
relative path works the same way in every shell:

```bash
agentic run test_deterministic \
  --input /tmp/agentic-input.json \
  --output result.json
```

PowerShell:

```powershell
agentic run test_deterministic `
  --input .\agentic-input.json `
  --output .\result.json
```

Whichever engine ran, the file holds the CLI summary, not the full
`WorkflowResult` model:

- `workflow_name`;
- `status`, lowercase (for example `success`);
- `outputs`, the workflow's declared outputs (`processed_text` and
  `step_count` for `test_deterministic`);
- `steps`, a map of step name to `status`, `outputs`, and `error`;
- `errors`; and
- `elapsed_seconds`.

The file does not include model fields such as `run_id`, `overall_status`,
`step_results`, and `final_output`. You can inspect the result with:

```bash
python -c "import json; d=json.load(open('result.json')); print(d['status'], d['outputs'])"
```

PowerShell:

```powershell
(Get-Content .\result.json -Raw | ConvertFrom-Json) | Select-Object status, outputs
```

## 5. Check both adapters

Named workflows run on LangGraph by default, so your first run did not touch
the native engine. Run the same definition through it with:

```bash
agentic run test_deterministic \
  --input /tmp/agentic-input.json \
  --adapter native
```

Or run both in one command and compare them:

```bash
agentic compare test_deterministic \
  --input /tmp/agentic-input.json \
  --adapters native,langchain
```

Both runs should succeed, and if either side fails, `agentic compare` exits
non-zero.

## 6. Confirm the approval gate fails closed

High-impact tools (`shell`, `file_write`, `build_app`, `http_post`, and others)
need approval from a registered `ApprovalProvider`. A fresh installation
registers none, so the call is denied before the tool body runs. To check this,
run the following from the repository root with the environment active:

```bash
python -m pytest agentic-workflows-v2/tests/test_approval_gates.py -k fails_closed -q
```

The tools the gate covers today are listed in
[Known limitations section 4.3](../KNOWN_LIMITATIONS.md).

## 7. Validate another workflow

Validation checks a workflow's schema, step references, and LangGraph
compilation without calling a provider:

```bash
agentic validate code_review --verbose
agentic run code_review --dry-run
```

Do not use placeholder mode as proof that an LLM-backed workflow produces valid
business output, because the placeholder is fixed text. Workflows that require
JSON, source code, tool calls, or typed artifacts can therefore fail or produce
unresolved outputs by design.

With no model configured and `AGENTIC_NO_LLM` unset, `agentic run code_review`
ends with `Status: FAILED` and exits 1, because every model step in the shipped
workflows declares an output contract that placeholder text cannot meet. On the
native engine, a step of your own without a contract keeps its placeholder, and
the run reports `Status: DEGRADED` and exits 1. See
[Known limitations](../KNOWN_LIMITATIONS.md) section 2.2.

When you are ready for a real model-backed run:

1. copy `.env.example` to `.env`;
2. set one supported provider credential;
3. unset `AGENTIC_NO_LLM`; and
4. supply the inputs required by the selected workflow.

[Configuration](../configuration.md) lists the credential for each provider,
and [No-LLM mode](../NO_LLM_MODE.md) covers what placeholder text does and does
not test.

## 8. Open the dashboard

On Windows, `just dev` starts the backend and the UI, and `just dev-stop` stops
both of them. Without `just`, use two terminals with the environment active.

Terminal 1:

```bash
AGENTIC_NO_LLM=1 agentic serve --port 8010 --no-open
```

PowerShell:

```powershell
$env:AGENTIC_NO_LLM = "1"
agentic serve --port 8010 --no-open
```

Terminal 2:

```bash
npm --prefix agentic-workflows-v2/ui run dev
```

Once both are running, the UI is at `http://127.0.0.1:5173` and the API is at
`http://127.0.0.1:8010` (OpenAPI at `/docs`). Vite proxies `/api` and `/ws` to
port 8010 by default, but `agentic serve` itself defaults to port 8000, so pass
`--port 8010` to match the proxy. The [five-minute demo](../DEMO.md) walks you
through the dashboard.

## Next

- [CLI reference](../cli-reference.md)
- [First workflow](first-workflow.md)
- [Workflow reference](../workflows/index.md)
- [Architecture](../ARCHITECTURE.md)
