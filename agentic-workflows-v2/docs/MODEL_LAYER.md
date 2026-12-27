# Model routing and discovery

The runtime separates three questions:

1. Which model should a tier or step request?
2. Is the matching provider configured?
3. Can that exact model answer a request now?

The tier registry answers the first question and provider probing helps with the
second, but only a real model call answers the third. Keep the three apart when you
diagnose a run, because a configured provider can still fail its first call.

## Model IDs

Give each model ID a provider prefix, which tells the runtime which client to use:

```text
gh:openai/gpt-4o
openai:gpt-4.1
anthropic:claude-sonnet-4-6
gemini:gemini-2.5-flash
nvidia:openai/gpt-oss-20b
openrouter:publisher/model
mistral:mistral-medium-latest
ollama:qwen3:8b
lmstudio:publisher/model
onnx:path/to/model
```

Supported prefixes differ between execution paths, so check the path you run on. The
LangChain model builder
supports GitHub Models, OpenAI, NVIDIA, OpenRouter, DigitalOcean, Mistral,
Anthropic, Gemini, NotebookLM-as-Gemini, Azure OpenAI, Azure AI Foundry, Ollama,
LM Studio, local API, `onnx:`, and its `local:` ONNX builder. The native backend
does not serve `digitalocean:` or `mistral:`.

Two prefixes mean different things on each path:

- `claude:` uses the Anthropic API key on LangChain, and a Claude subscription
  sign-in on the native backend.
- `local:` loads an ONNX model on LangChain, and routes to Ollama on the native
  backend.

## Curated tier registry

`agentic_v2/config/defaults/model_registry.yaml` owns:

- model IDs and providers;
- tier membership;
- ordered fallback chains;
- per-agent defaults;
- known token prices.

Availability and health are runtime facts, while tier placement and pricing are
reviewed configuration. Discovery may add catalog entries for display, but it
does not automatically promote them into a tier chain.

## Resolution order

For the LangChain path, `get_model_candidates_for_tier()` builds candidates in
this order:

1. the step's `model_override`;
2. `AGENTIC_MODEL_TIER_<n>`;
3. the saved UI setting for that tier;
4. the current probed tier default;
5. the registry fallback chain, which ends in the tier's local Ollama model.

Nothing is appended after the local model, so a failover never leaves the local
lane on its last attempt. GitHub Models was retired upstream on 2026-07-30
(ADR-016): no chain routes to `gh:`, and a `GITHUB_TOKEN` no longer adds backup
candidates. An explicit `gh:` id still builds, then fails at the network.

The builder removes duplicate and quarantined entries and skips fallback candidates
whose provider does not appear configured. `AGENTIC_MAX_COST_LANE` sets a cost
ceiling that also filters candidates.

A step override may read an environment variable, with a fallback after the `|`:

```yaml
model_override: env:REVIEW_MODEL|ollama:qwen3:8b
```

Without the fallback, a missing environment variable raises a configuration
error.

## Provider configuration

The availability gate checks for configuration, not network liveness, so passing it
does not mean that the provider answers:

| Provider | Availability input |
| --- | --- |
| Gemini | `GOOGLE_API_KEY` or `GEMINI_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| GitHub Models (retired upstream) | `GITHUB_TOKEN` |
| NVIDIA | `NVIDIA_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |
| Mistral | `MISTRAL_API_KEY` |
| DigitalOcean | `DIGITALOCEAN_TOKEN` |
| Azure OpenAI | `AZURE_OPENAI_API_KEY` |
| Azure AI Foundry | `AZURE_FOUNDRY_API_KEY` |
| Ollama, LM Studio, local API, local ONNX | No key required by the gate |

The Azure providers also need their endpoint variables, and native clients can accept
more aliases, such as `GH_TOKEN`. See the repository
[configuration reference](../../docs/configuration.md) for the complete
environment contract.

A local provider can therefore be marked available while its process is stopped, and
a cloud key that is present can be expired or lack access to a model.

## Provider probe

`GET /api/models/probe`:

1. checks provider configuration;
2. performs bounded, best-effort model discovery;
3. checks the curated registry for retired IDs;
4. updates process-local tier defaults;
5. returns provider status, tier defaults, drift information, discovered
   models, and the no-LLM flag.

Discovery currently covers:

- local and cloud Ollama catalogs;
- LM Studio's model catalog;
- ONNX model directories;
- OpenAI, Anthropic, Gemini, GitHub Models, NVIDIA, OpenRouter, and Mistral
  catalogs.

Cloud calls are skipped in no-LLM mode. If one discovery source fails, the catalog
degrades to the remaining static or discovered entries rather than failing as a
whole.

The response is a snapshot, so it is not a durable model inventory and does not
prove inference succeeds.

## Local discovery

### Ollama

Local discovery uses `OLLAMA_BASE_URL`, defaulting to
`http://localhost:11434`, and reads `/api/tags` and `/api/ps`. Setting
`OLLAMA_API_KEY` also enables the Ollama cloud catalog and cloud-routed calls.

### LM Studio

`LMSTUDIO_HOST` selects the server. When it is unset, discovery tries port `1234`
and then `12340`, and it sends `LM_API_TOKEN` when that is configured.

`POST /api/models/lmstudio/load` loads a discovered, chat-capable library
model when the LM Studio server exposes its native load API. It does not load
an arbitrary path or download a missing model.

### ONNX

Discovery looks for files named *genai_config.json* below roots configured with
`ONNX_MODEL_DIR` or `AIGALLERY_CACHE`. The native backend requires
`onnxruntime-genai`.

## Hardware recommendations

Use `/api/model-finder/*` to estimate which models fit your machine. It is separate
from provider discovery, and it profiles local hardware and ranks a static model
catalog for fit.

Routes include:

```text
GET    /api/model-finder/profile
GET    /api/model-finder/profile-override
PUT    /api/model-finder/profile-override
DELETE /api/model-finder/profile-override
GET    /api/model-finder/recommendations
```

A recommendation is a hardware-fit estimate, not proof that the model is
installed or runnable.

## Test an exact model

`POST /api/chat` sends the supplied conversation to one exact model through
the LangChain builder, and it returns provider failures as categorized stream
events. Request validation may return HTTP 422, while errors after streaming starts
remain in the stream.

Use this route to test credentials and liveness. Do not treat a successful
probe listing as the same result.

## No-LLM mode

`AGENTIC_NO_LLM=1` routes the shared native and LangChain model clients to a
deterministic placeholder and skips cloud discovery.

This flag does not automatically disable every independent AI integration in
the repository, because standalone benchmark tools and other explicit clients have
their own configuration. Keep network-denial tests around workflows that must be
fully offline.

## ExecutionKit boundary

`AGENTIC_EK_PROVIDER` controls the optional ExecutionKit-backed client path and
defaults to enabled. The `[ek]` package extra supplies `executionkit`.

This flag changes how a selected model call executes, but it does not own model
discovery or tier selection. Set `AGENTIC_EK_PROVIDER=0` to use the legacy
client path while you diagnose that integration.

## Source map

| Concern | Source |
| --- | --- |
| Tier registry | `agentic_v2/config/defaults/model_registry.yaml` |
| Tier selection and LangChain dispatch | `agentic_v2/langchain/models.py` |
| Provider gate and override parsing | `agentic_v2/langchain/model_utils.py` |
| Provider-specific LangChain builders | `agentic_v2/langchain/model_builders.py` |
| Native backends | `agentic_v2/models/backends*.py` |
| Local discovery | [Ollama discovery source](../agentic_v2/models/ollama_discovery.py), [other local discovery source](../agentic_v2/models/local_discovery.py) |
| Cloud discovery | `agentic_v2/models/cloud_discovery.py` |
| Probe and LM Studio load routes | `agentic_v2/server/routes/models.py` |
| Hardware-fit routes | `agentic_v2/server/routes/model_finder.py` |
| Exact-model chat | `agentic_v2/server/routes/chat.py` |
