# Shared tools package

The repository root installs the `agentic-runtime-tools` Python package from
`tools/`, which holds the model client, discovery and probe scripts, local-model
helpers and benchmark code that the other two packages share. Use it to send a one-off
request to a model, check which providers respond on your machine, or run a
small model comparison before you change the runtime's routing.

`agentic-runtime-tools` and the `agentic_v2` runtime route providers separately, so
a model setting that changes one does not change the other.

GitHub retired GitHub Models upstream on 2026-07-30. Several of these tools
still name `gh:` models as defaults or examples, and those calls now fail, so
pass another provider's model explicitly.

## Choose a guide

| Task | Guide |
| --- | --- |
| Send one text request through the shared provider client | [LLM client](llm-client.md) |
| Find and run a local ONNX model | [Local models](local-models.md) |
| Use Phi Silica through Windows AI | [Windows AI](windows-ai.md) |
| Check which configured models respond | [Model probing](model-probing.md) |
| Inspect provider limits and rank probe results | [Provider limits](provider-limits.md) |
| Compare models or run coding benchmarks | [Benchmarks](benchmarks.md) |

## Package map

| Path | Purpose |
| --- | --- |
| `tools/llm/llm_client.py` | Static text-generation facade |
| `tools/llm/provider_adapters.py` | Provider-specific calls |
| `tools/llm/model_probe.py` | Availability checks and probe cache |
| `tools/llm/probe_discovery.py` | Provider discovery |
| `tools/llm/model_inventory.py` | Inventory assembly |
| `tools/llm/local_model.py` | ONNX Runtime GenAI wrapper |
| `tools/llm/windows_ai.py` | Windows AI bridge wrapper |
| `tools/llm/model_bakeoff.py` | Small cross-model comparison |
| `tools/llm/check_provider_limits.py` | Provider metadata checks |
| `tools/llm/rank_models.py` | Ranking from probe and limit files |
| `tools/agents/benchmarks/` | Benchmark definitions, loaders, runners, and evaluation helpers |
| `tools/core/` | Configuration, errors, response cache, prompt storage, and utilities |

## Install

From the repository root:

```powershell
python -m pip install -e .
```

The root package requires Python 3.11 or newer, and the base install leaves out
the optional clients. Name an extra when you need one, as in
`python -m pip install -e ".[llm]"`:

| Extra | Installs | Needed for |
| --- | --- | --- |
| `llm` | `anthropic`, `openai` | Claude, OpenAI, and Azure OpenAI calls |
| `langchain` | `langchain-core` | The repository analyzer |
| `media` | `numpy` | Local image and audio work |

A few features need packages that no extra declares:

- Local ONNX models need the `onnxruntime-genai` package that matches your
  hardware.
- The provider-limit checker needs `requests`.
- Gemini calls need `google-generativeai`.

The repository-wide setup command installs the root package, both workspace
packages and the dashboard's npm dependencies:

```powershell
just setup
```

The current `justfile` uses PowerShell recipes. On Linux or macOS, follow the
manual commands in [Installation](../getting-started/installation.md).

## Keep results reproducible

Provider catalogs and limits change without a repository change, so a saved
probe or benchmark only describes the moment it ran. When you keep a result,
record:

- the exact model identifier
- the provider endpoint and model revision, when available
- the prompt or task revision
- the temperature and output limit
- the probe or benchmark timestamp
- whether remote providers were enabled
- the generated JSON result file
