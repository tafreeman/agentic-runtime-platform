# Development without a model provider

Set `AGENTIC_NO_LLM=1` to develop without a provider key. It replaces the
runtime's normal native and LangChain model clients with deterministic
placeholder implementations, which means those clients never call a model
provider.

Use this mode to test workflow structure, scheduling, events, persistence, and
the user interface flow, but do not use it to test what the output means or how
a provider behaves.

## Enable it

Bash:

```bash
export AGENTIC_NO_LLM=1
agentic run test_deterministic \
  --input agentic-workflows-v2/tests/fixtures/deterministic_input.json
```

PowerShell:

```powershell
$env:AGENTIC_NO_LLM = "1"
.\.venv\Scripts\agentic.exe run test_deterministic `
  --input agentic-workflows-v2\tests\fixtures\deterministic_input.json
```

The `test_deterministic` workflow contains two tier-0 agent steps, and in the
current native and LangGraph execution paths those agents run deterministic
echo/count handlers without entering a model-client loop. The workflow finishes
with `Status: SUCCESS` and returns the declared `processed_text` and
`step_count` outputs, which makes it the preferred adapter smoke test.

Agents at tier 1 and higher still use placeholder clients in this mode, and a
step that must return code rejects the placeholder. Two shipped workflows,
`iterative_review` and `fullstack_generation`, therefore end with
`Status: FAILED` here.
Depending on the client path, the placeholder output may be a fixed text value
or a small mapping such as:

```text
{"placeholder": true, "reason": "llm_unavailable"}
```

## What it covers

- the shared native `LLMClientWrapper`;
- LangChain chat-model construction;
- normal CLI and API paths that use those clients;
- WebSocket and server-sent event plumbing for placeholder responses; and
- deterministic orchestration fallback where implemented.

The LangChain adapter still requires you to install the `langchain`
extra, because its graph and message types must be importable:

```text
python -m pip install -e "./agentic-workflows-v2[langchain]" -c ci-constraints.txt
```

## What it does not prove

Placeholder mode does not test:

- provider credentials, permissions, availability, or quotas;
- model routing against live provider catalogs;
- structured JSON or Pydantic output from a model;
- tool calls selected by a model;
- token-by-token streaming;
- `non_empty`, `present`, and `label` step contracts, which are skipped because
  placeholder text holds no report or verdict (`code_artifact` contracts still
  apply);
- content quality or evaluation quality;
- latency, retry, fallback, or cost behavior; or
- provider SDK request and response compatibility.

The mode is also unsuitable for production deployments, shared deployments, and
capacity or performance tests.

Placeholder output is deterministic for the execution path you select, but its
shape is not a substitute for a real provider response. A step that requires a
specific model schema may therefore fail honestly or take a fallback path, and
that is not evidence that the same step will fail with a configured model.

## Independent features

Setting `AGENTIC_NO_LLM` does not turn every AI-related component into a
placeholder, so check these cases separately:

- `agentic-v2-eval` can run deterministic rubric and metric scoring without a
  key, but its LLM-backed evaluators still need an injected live or fake client.
- Examples or integrations that call a provider SDK directly may have their own
  credential gates. Before you assume this flag covers a path, confirm that it
  uses the shared runtime client.

## Dashboard use

Set the variable in the shell that starts the backend:

```powershell
$env:AGENTIC_NO_LLM = "1"
just dev
```

Each placeholder response is emitted as one chunk, so this mode
tests event delivery but does not test gradual token-by-token streaming.

## Disable it

To return to live model clients, remove the environment variable and start a new
process. In PowerShell:

```powershell
Remove-Item Env:AGENTIC_NO_LLM
```

In Bash:

```bash
unset AGENTIC_NO_LLM
```

Long-running Python processes cache both the configuration settings and the
shared model client, so if a test or notebook deliberately changes the flag
after the imports have run, reset both caches:

```python
from agentic_v2.models.client import reset_client
from agentic_v2.settings import get_settings

get_settings.cache_clear()
reset_client()
```

Normal applications should restart the process instead of changing mode while it
is running.

## Accepted values

The settings parser ignores case. It treats `1`, `true`, `yes`, and `on` as
true, and it treats `0`, `false`, `no`, `off`, and an empty value as false.
