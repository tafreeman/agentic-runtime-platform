# Model probing

Model probing sends a small request to each model you name, so you find a
missing key, a stopped server or a retired model before a long evaluation or
benchmark fails halfway. A successful probe is a point-in-time check, and a
later request to the same model can still fail.

## Check explicit models

```powershell
python -m tools.llm.model_probe `
  ollama:llama3 `
  local:phi4
```

Add `--output` to write the same report to a JSON file that you can keep with
your results:

```powershell
python -m tools.llm.model_probe `
  ollama:llama3 `
  local:phi4 `
  --output .\runs\probe-results.json
```

The command exits `0` when every selected model is usable and `1` when any
model fails or no model was selected, so a CI step can gate on the exit code
directly.

These options change which models the command probes and how it uses its cache:

| Option | Purpose |
| --- | --- |
| `--force` | Accepted, but the CLI does not apply it yet, so cached results are still used |
| `-v`, `--verbose` | Show probe diagnostics |
| `--cache-info` | Print cache statistics |
| `--clear-cache` | Remove cached probe entries |
| `--all-github` | Probe a fixed list of GitHub Models IDs, which now fail because the service is retired |
| `--all-local` | Probe five known local ONNX model keys |
| `--all-azure` | Probe the `azure-foundry:default` and `azure-openai:default` settings |
| `--all-ollama` | Probe the models that discovery finds in Ollama |
| `--all-aitk` | Probe the AI Toolkit models that discovery finds |

To get fresh results from the CLI, run `--clear-cache` first. Provider probes
can make network calls, use quota or start local model processes, so review
the selected options before you run them in CI.

## Use the Python API

```python
from tools.llm.model_probe import ModelProbe

probe = ModelProbe(use_cache=True, verbose=False)
result = probe.check_model("ollama:llama3")

print(result.usable)
print(result.provider)
print(result.error_code)
print(result.error_message)
print(result.cached)
```

`ProbeResult` contains these fields, which let you tell a missing credential
from a temporary outage that a retry may fix:

- `model` and `provider`
- `usable`
- normalized error code and message
- whether retry may help
- probe timestamp and duration
- whether the result came from cache

To keep only the models that pass, filter a candidate list:

```python
runnable = probe.filter_runnable(
    [
        "ollama:llama3",
        "local:phi4",
    ]
)
```

## Probe cache

The probe keeps results between runs in this persistent cache file:

```text
~/.cache/prompts-eval/model-probes/probe_cache.json
```

How long a cached result lasts depends on what the probe found:

| Result | Cache lifetime |
| --- | ---: |
| Success | 1 hour |
| Permission denied or unavailable model | 24 hours |
| Other failures, including rate limit or timeout | 5 minutes |

The process also keeps a session cache. When current availability matters,
pass `force_probe=True` to `check_model()` or `filter_runnable()`, or clear the
cache before you run the CLI, because a cached success is not evidence of
current health.

## Discover configured providers

```powershell
python -m tools.llm.model_probe `
  --discover `
  --output .\runs\model-discovery.json
```

Discovery checks these provider groups, in this order:

1. local ONNX
2. GitHub Models, retired upstream on 2026-07-30
3. local Ollama
4. Ollama Cloud
5. Azure Foundry
6. Azure OpenAI
7. OpenAI
8. Gemini
9. Anthropic
10. Windows AI
11. AI Toolkit
12. LM Studio
13. other local OpenAI-compatible servers
14. NVIDIA NIM
15. OpenRouter

Each group reports its own configured, available and error fields. Not every
provider can list its models, so "configured" and "model list returned" are
different outcomes. A file written with `--output` passes through
`redact_inventory()` first, which replaces values under sensitive keys with
`[REDACTED]`.

### Local endpoint defaults

| Provider | Default |
| --- | --- |
| Ollama | `http://localhost:11434` |
| LM Studio in this tool | `http://127.0.0.1:12340` |

Many LM Studio installations use port `1234`, so set `LMSTUDIO_HOST` (or
`LM_STUDIO_HOST`) when the default does not match your server. Discovery also
tries ports `12340`, `1234`, `5000`, `5001`, `8080` and `8081` for other
OpenAI-compatible servers, so do not run active discovery on an untrusted
network.

## Inventory

`tools.llm.model_inventory` builds a capability inventory from environment
variables and local files, and loads the repository `.env` for any variable the
process does not already have. Add `--active` to let it make a few network
calls, such as model listings, which can use quota:

```powershell
python -m tools.llm.model_inventory
python -m tools.llm.model_inventory --active
```

Use `model_probe --discover` for live discovery across every provider group,
because the inventory mostly reads configuration rather than calling each
provider.

## Interpret results

- `usable=true` means the probe's small check passed.
- A timeout may describe the probe limit rather than normal generation time.
- A listed model may still reject the caller's region, quota, input size, or
  requested feature.
- Local-file discovery does not prove that weights fit memory or that the
  execution provider is compatible.
- Provider catalogs can change without a repository change.

Save the JSON report, the exact command, the environment name and the timestamp
with any model-selection decision, so that someone can repeat the same check
later and compare.
