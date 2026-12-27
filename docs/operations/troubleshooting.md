# Troubleshooting

Start with the symptom, confirm the cause, and then change one setting at a time
so you know which change fixed it. For behavior that is intentionally
unsupported, see [Known limitations](../KNOWN_LIMITATIONS.md).

## Collect basic state

On Windows, the development scripts can report their process and port state:

```text
just dev-status
agentic devex port-guard --backend-port 8010 --frontend-port 5173
```

You can also check the backend on its own through its two health routes:

```powershell
Invoke-RestMethod http://127.0.0.1:8010/api/health
Invoke-RestMethod http://127.0.0.1:8010/api/health/ready
```

The `/api/health` endpoint confirms that the process is running, while
`/api/health/ready` also checks the required dependencies you have configured,
including Redis when a Redis URL is set.

When you report a problem, include these details so that someone else can
reproduce it:

- the exact command;
- the complete error message and exit code;
- Python, Node, and package versions;
- the selected adapter;
- whether the workflow is deterministic or provider-backed; and
- the smallest input that reproduces the problem.

Before you send the report, remove credentials, prompts containing private data,
and sensitive tool output.

## Installation and startup

### `agentic` is not found

Activate the repository environment with `source .venv/bin/activate` on Linux or
macOS. In PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Or call the executable directly:

```powershell
.\.venv\Scripts\agentic.exe version
```

If `.venv` does not exist, run `just setup`, or without `just` follow the
[manual installation guide](../getting-started/installation.md#manual-setup).

### `ModuleNotFoundError: agentic_v2`

The runtime package is not installed in the active Python environment. From the
repository root, install the root package first and then the runtime:

```text
python -m pip install -e . -c ci-constraints.txt
python -m pip install -e "./agentic-workflows-v2[dev,server,langchain]" -c ci-constraints.txt
```

The order matters, because the root package, `agentic-runtime-tools`, is not on
PyPI, so `pip` cannot find it if you install the runtime alone.

### LangGraph or LangChain extra is missing

The default `agentic run` adapter is `langchain`, so install its extra:

```text
python -m pip install -e "./agentic-workflows-v2[langchain]" -c ci-constraints.txt
```

For a workflow that supports it, select the native engine instead:

```text
agentic run <workflow> --input <input.json> --adapter native
```

### Port 8010 or 5173 is in use

Identify the owner before stopping anything:

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8010,5173 |
  Select-Object LocalPort, OwningProcess
Get-Process -Id <pid>
```

Stop the process only after confirming that it belongs to the development
environment:

```powershell
Stop-Process -Id <pid>
```

The standalone `agentic serve` command defaults to port `8000`, while
`just dev` uses backend port `8010` and dashboard port `5173`.

### Sanitization initialization fails

The server fails closed when the sanitization layer cannot initialize, so fix the
startup error or the missing dependency. Setting `AGENTIC_SANITIZER_FAIL_OPEN=1`
bypasses sanitization and is only suitable for isolated debugging, so do not use
it on an exposed service.

## Authentication and request limits

### HTTP 401

When `AGENTIC_API_KEY` is set, send the same value with either:

```text
Authorization: Bearer <key>
X-API-Key: <key>
```

The health and API-documentation routes remain public. If OIDC is enabled, check
that the issuer, audience, and JWKS settings are correct, as described in
[Configuration](../configuration.md#http-authentication).

### HTTP 429

Two independent limits return this status, and each has its own settings:

- the normal per-IP request limit, configured by
  `AGENTIC_RATE_LIMIT_DEFAULT`; and
- the failed-authentication lockout, configured by the
  `AGENTIC_AUTH_LOCKOUT_*` variables.

Inspect the response body and the server log to find out which limit rejected the
request, and honor `Retry-After` rather than retrying immediately. The disable
flags are meant for tests or for a deployment risk you have explicitly accepted,
so they are not a normal fix.

The authentication failure counters are held in-process, so replicas do not share
them, and there is currently no Redis-backed authentication lockout. Account for
that limit in your deployment design, because Redis support elsewhere in the
runtime does not make this counter global.

## Workflow execution

### `--input` does not parse

`agentic run --input` expects a path to a JSON file and does not accept inline
JSON, so save the input to a file first:

```text
agentic run test_deterministic --input .\input.json
```

### Workflow is not found

List the packaged workflows and check the name you typed against them:

```text
agentic list workflows
```

For a custom workflow, pass the path to its `.yaml` or `.yml` file directly, and
validate it before you run it:

```text
agentic validate .\workflows\my_workflow.yaml
agentic devex workflow-linter .\workflows\my_workflow.yaml --strict
```

### A step is skipped after another step fails

The runtime skips dependent steps when a prerequisite fails, so look for the
first `FAILED` step in graph order. Later `SKIPPED` results are usually
consequences of that failure rather than independent failures.

### The native and LangGraph results differ

Check the workflow capability response or `agentic compare` output. Conditional
edges, retry policy, budgets, and other native features may not have matching
LangGraph behavior, so use the adapter required by the workflow rather than
assuming the engines are interchangeable.

### Execution reaches its timeout

Inspect the per-step durations and provider retries in the saved run. Raise a
timeout only after you have confirmed the expected worst-case duration, and
otherwise fix the step that is slow or retrying.

## Model providers

### A run ends `FAILED` with "is a placeholder, not a result"

No model answered the step, so the native engine put placeholder text in its
output and the step's output contract rejected it. Set a provider credential, or
start your local Ollama server. For a flow test without a model, set
`AGENTIC_NO_LLM=1`, which has [its own limits](../NO_LLM_MODE.md).

### No model is available for a tier

Confirm that the process received the intended provider variable and that the
configured model exists for that account. With the backend running, this probe
repeats the provider check and returns the resulting tier-to-model mapping:

```powershell
Invoke-RestMethod http://127.0.0.1:8010/api/models/probe
```

For deterministic development, use `AGENTIC_NO_LLM=1`, which proves the runtime
flow but not provider access or output quality.

### Provider returns 401 or 403

Check that the credential is active, has no surrounding whitespace, and is
allowed to use the requested model. Do not print the key while debugging.

### Provider returns 429

Honor the provider's retry guidance and inspect the router's fallback result. Do
not copy rate or quota values from documentation, because provider limits depend
on your current account and can change.

## File, shell, and code tools

### File or Git tool says `AGENTIC_FILE_BASE_DIR` is not set

File and Git tools reject operations when this boundary is missing, so set
`AGENTIC_FILE_BASE_DIR` to the absolute directory the tool may access.

### Shell command is not allowed

The shell tool runs only the commands listed in `AGENTIC_SHELL_ALLOWED_COMMANDS`,
a comma-separated list of command basenames that you should keep as small as
possible:

```powershell
$env:AGENTIC_SHELL_ALLOWED_COMMANDS = "git,python"
```

### Code execution blocks an import

The local code runner uses a best-effort denylist, which is not a security
sandbox. Code execution requires approval, and the child process retains the file
and network permissions of its operating-system user. Run only trusted code in a
local environment, and do not use approval or the denylist as a substitute for
isolation. See [Known limitations](../KNOWN_LIMITATIONS.md).

## Dashboard

### The page loads but API calls fail

Confirm that FastAPI is on port `8010`. If it is running somewhere else,
set `VITE_API_PROXY_TARGET` before you start Vite:

```powershell
$env:VITE_API_PROXY_TARGET = "http://127.0.0.1:9000"
npm --prefix agentic-workflows-v2/ui run dev
```

### WebSocket is rejected with 403

Add the dashboard's exact origin to `AGENTIC_CORS_ORIGINS`, and do not include a
trailing slash.

### TypeScript types no longer match Python

Regenerate the JSON Schemas, then the TypeScript types, and rebuild the UI from
`agentic-workflows-v2`:

```text
python -m scripts.generate_ts_types
npm --prefix ui run generate:types
npm --prefix ui run build
```

Review and commit the generated JSON Schemas and TypeScript together, because CI
fails when either one is stale.

## Tracing

If no spans arrive at your collector, work through these checks in order:

1. confirm `AGENTIC_TRACING=true` in the server process;
2. confirm the `tracing` extra is installed;
3. confirm the OTLP protocol matches the endpoint;
4. check network access from the server to the collector; and
5. inspect startup logs for the tracing initialization result.

Prompts, outputs, and tool arguments are excluded by default, so their absence
from a span is not a fault. Only set `AGENTIC_TRACE_SENSITIVE=true` in a trusted
environment with an approved data handling policy.

## Tests and documentation

- **Generated contract check fails.** Regenerate both sides as shown in the
  Dashboard section above, because the committed schemas are part of the API
  contract.
- **Documentation reference check fails.** Run the documentation checks listed
  in [Contributing](../CONTRIBUTING.md#run-checks). `check_docs_refs.py` reports
  missing local targets, and `generate_doc_stats.py --check` reports stale
  generated counts. Run the generator without `--check` only when the repository
  facts have changed and the documentation should be updated.
- **MkDocs strict build fails.** Install the dependencies used by
  `.github/workflows/docs.yml`, run `mkdocs build --strict`, and fix every
  missing page, broken link, invalid navigation entry, or plugin error. Do not
  hide a content error by disabling strict mode.

## Windows notes

- Use `npm run <script>` or `npm exec -- <command>` instead of relying on
  `npx`.
- Use `pathlib.Path` in Python and quote paths that contain spaces.
- Run the PowerShell development scripts from PowerShell, not through Git Bash
  quoting.
- If script execution is blocked, review the organization's execution policy, and
  do not weaken a managed security policy without approval.

## More help

- [Configuration](../configuration.md)
- [Security hardening](security-hardening.md)
- [Runtime API](../api-contracts-runtime.md)
- [Contributor guide](../CONTRIBUTING.md)
- [GitHub issues](https://github.com/tafreeman/agentic-runtime-platform/issues)
