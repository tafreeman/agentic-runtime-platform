# Shared LLM client

`tools.llm.llm_client.LLMClient` sends one prompt to one model and returns the
reply as a string, choosing the provider from the prefix of the model name. It
keeps no state between calls, which makes it suited to scripts, probes and
benchmarks that each need a single answer from a named model.

This client is separate from `agentic_v2.models`, and runtime workflows go
through the runtime model client and router instead of this class, so a change
here does not change how a workflow picks its model.

## Basic call

```python
from tools.llm.llm_client import LLMClient

text = LLMClient.generate_text(
    model_name="ollama:llama3",
    prompt="Explain the purpose of a circuit breaker.",
    system_instruction="Answer in plain language.",
    temperature=0.2,
    max_tokens=500,
)
```

`generate_text()` returns a string. Its defaults are `temperature=0.7` and
`max_tokens=4096`, but only the `local:`, `azure-openai:`, `azure-foundry:` and
OpenAI routes pass those two values to the provider. Ollama, GitHub Models,
Gemini and Claude ignore them, and Claude always requests 4,096 output tokens.

## Model names

| Pattern | Backend | Main configuration |
| --- | --- | --- |
| `local:<key>` | Local ONNX Runtime GenAI | Model under `~/.cache/aigallery` or a catalog path |
| `ollama:<model>` | Ollama `/api/generate` | `OLLAMA_HOST`, default `http://localhost:11434` |
| `windows-ai:<model>` | Windows AI / Phi Silica bridge | Compatible Windows device and bridge prerequisites |
| `gh:<model>` | `gh models run` subprocess | Retired upstream on 2026-07-30; calls now fail |
| `azure-openai:<deployment>` | Azure OpenAI SDK | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY` |
| `azure-openai:<slot>:<deployment>` | Numbered Azure OpenAI settings | `AZURE_OPENAI_ENDPOINT_<slot>`, `AZURE_OPENAI_API_KEY_<slot>` |
| `azure-foundry:<name>` | OpenAI-compatible Azure Foundry endpoint | `AZURE_FOUNDRY_API_KEY`, `AZURE_FOUNDRY_ENDPOINT_<n>` |
| `openai:<model>` | OpenAI SDK | `OPENAI_API_KEY` |
| `gemini:<model>` | Google Generative AI SDK | `GOOGLE_API_KEY` or `GEMINI_API_KEY` |
| `claude:<model>` | Anthropic SDK | `ANTHROPIC_API_KEY` or `CLAUDE_API_KEY` |

The client also infers a provider from plain names that contain `gpt`,
`gemini` or `claude`, but explicit prefixes are easier to review. Model names
and provider access change over time, so run [model probing](model-probing.md)
before a benchmark or release decision.

## Remote-provider gate

The shared client blocks OpenAI, Gemini, Claude, Azure OpenAI, and Azure
Foundry calls unless this flag is enabled:

```dotenv
PROMPTEVAL_ALLOW_REMOTE=1
```

The `local:`, `ollama:`, `windows-ai:` and `gh:` prefixes pass without the
flag, even though GitHub Models was a remote service, so the flag name does not
describe a network boundary. The gate also lets `aitk:` and `ai-toolkit:`
through, but the client has no route for those prefixes and raises
`LLMClientError` instead.

The gate exists to stop an accidental paid-provider call during prompt
evaluation. It does not provide authorization, budget enforcement or network
egress control.

## Provider notes

### GitHub Models

GitHub retired GitHub Models upstream on 2026-07-30, so this route no longer
returns model output. The code is still in place: `gh:<model>` runs
`gh models run <publisher/model>` with `GITHUB_TOKEN` removed from the
subprocess environment, after mapping short names such as `gpt-4o-mini` to full
catalog names.

This adapter returns failures as text that starts with `gh models error:`
instead of raising an exception, so check for that prefix before you treat the
string as model output. Its retry settings and their defaults are:

| Setting | Default |
| --- | --- |
| `PROMPTS_GH_RATE_LIMIT_STRATEGY` | `fallback` |
| `PROMPTS_GH_MAX_RETRIES` | `1` |
| `PROMPTS_GH_BASE_DELAY_SECONDS` | `2` |

### Ollama

```dotenv
OLLAMA_HOST=http://localhost:11434
OLLAMA_TIMEOUT_SECONDS=180
```

The adapter sends a non-streaming request to `/api/generate` with a timeout of
`OLLAMA_TIMEOUT_SECONDS`, and it folds any system instruction into the prompt
as `System:` and `User:` lines rather than sending a separate role. Confirm
that the requested model is already installed in Ollama before you call it.

### Azure OpenAI

For one endpoint:

```dotenv
AZURE_OPENAI_ENDPOINT=https://example.openai.azure.com/
AZURE_OPENAI_API_KEY=<secret>
AZURE_OPENAI_API_VERSION=2024-02-15-preview
```

The model name after `azure-openai:` is the Azure deployment name, which is not
always the same as the provider's base model name.

Numbered settings let you keep several Azure resources side by side. A name
such as `azure-openai:2:gpt-4o` reads `AZURE_OPENAI_ENDPOINT_2` and
`AZURE_OPENAI_API_KEY_2`, and an unnumbered name falls back to the `_0`
variables when the plain ones are unset.

### Azure Foundry

`azure-foundry:` names choose an endpoint variable. `1`, `phi4mini`, `phi4` and
`phi` read `AZURE_FOUNDRY_ENDPOINT_1`, `2` and `mistral` read
`AZURE_FOUNDRY_ENDPOINT_2`, and any other name reads
`AZURE_FOUNDRY_ENDPOINT_<name>` before falling back to slot 1. Every slot uses
the same `AZURE_FOUNDRY_API_KEY`.

### Hosted OpenAI, Gemini, and Claude

These paths require `PROMPTEVAL_ALLOW_REMOTE=1` and the provider credential.
The `openai` and `anthropic` SDKs come with the root package's `llm` extra
(`python -m pip install -e ".[llm]"`), and Gemini calls need
`google-generativeai`, which no extra installs.

## Local ONNX

Local names come from `tools.llm.local_models.LOCAL_MODELS`, and a key such as
`local:phi4mini` is resolved to a model folder under this cache directory:

```text
~/.cache/aigallery/
```

The selected model directory must contain an ONNX file. Before loading it, the
client runs the runtime's weight verifier when `agentic_v2` is importable. Set
`AGENTIC_STRICT_MODEL_VERIFY=1` to make a missing verifier or an unresolved
model path an error instead of a skipped check. See
[Local models](local-models.md) for setup and direct use.

## Errors

Exceptions raised while a provider call runs, including missing credentials
and missing SDKs, are wrapped in `LLMClientError`, which records the requested
model and keeps the original exception in `original_error`. The remote-provider
gate runs before that and raises a plain `RuntimeError`. Two routes return
failures as text instead of raising: GitHub Models (`gh models error:`) and
Windows AI (`[ERROR]`).

```python
from tools.llm.llm_client import LLMClient, LLMClientError

try:
    response = LLMClient.generate_text("ollama:missing-model", "Hello")
except LLMClientError as error:
    print(error.model)
    print(error.original_error)
```

Do not log prompts, credentials or complete provider responses by default,
because they can contain user data and secrets that should not reach a log
store.

## Response cache

The client imports a top-level module named `cache`, which resolves to
`tools/core/cache.py` only when `tools/core` is on `sys.path`. In a normal
install that import fails and caching stays off. When the cache does load, a
cached reply returns before the remote-provider gate runs, so set
`PROMPTS_CACHE_ENABLED=0` when every call must reach the provider.

A cache hit is not proof that a provider is currently available. Disable or
clear caches for availability probes and time-sensitive comparisons.

## Minimal LangChain adapter

`tools.llm.langchain_adapter.LangChainAdapter` exposes `predict()`,
`generate()`, and `__call__()` over `LLMClient`:

```python
from tools.llm.langchain_adapter import LangChainAdapter

model = LangChainAdapter("ollama:llama3")
print(model.predict("Summarize this change."))
```

This is a small compatibility shim, not the runtime's LangGraph execution
adapter. Test it against the exact LangChain version used by the caller.
