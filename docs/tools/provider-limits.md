# Provider checks and model ranking

Two scripts add detail to a model-discovery report, so you can see which
providers answered and which ones the repository would try first:

- `check_provider_limits.py` makes small requests to each configured provider
  or local server.
- `rank_models.py` applies a fixed repository preference order to the probe and
  check results.

Despite the first script's name, most checks do not return a real generation
quota, because they only list models, read rate-limit headers or confirm that
a key is set. Use provider consoles and response headers for quota and billing decisions.

## Install the extra dependency

The checker imports `requests`, which the root package does not declare, and
exits with code `1` when it is missing:

```powershell
python -m pip install requests
```

`python-dotenv` is optional. When it is installed, the checker loads a local
`.env` file, and without it the calling process must already hold the provider
settings in its environment.

## Run the pipeline

### 1. Discover models

```powershell
python -m tools.llm.model_probe `
  --discover `
  --output .\runs\probe-output.json
```

### 2. Check configured providers

```powershell
python .\tools\llm\check_provider_limits.py `
  --probe-file .\runs\probe-output.json `
  --out .\runs\provider-checks.json
```

Always pass `--probe-file`, because the script's default, `filename.json`, is a
development placeholder rather than the file that discovery writes.

The checker currently handles:

| Provider | Request or result |
| --- | --- |
| GitHub | `GET https://api.github.com/rate_limit` |
| OpenAI or compatible base URL | `GET /v1/models` and selected limit headers |
| Anthropic | `GET /v1/models` and returned model count |
| Gemini | Records that a key is present; no quota request |
| LM Studio | `GET /api/v1/models` |
| Ollama | `GET /api/tags` |
| Local OpenAI-compatible server | `GET /v1/models` |

The GitHub request reports GitHub REST API limits only, and because GitHub
Models was retired upstream on 2026-07-30, this check says nothing about model
access.

Each configured check records an HTTP result or an error, and providers with
no configuration are left out of `checked` rather than reported as failures.

### 3. Produce the fixed ranking

```powershell
python .\tools\llm\rank_models.py `
  --probe-file .\runs\probe-output.json `
  --limits-file .\runs\provider-checks.json `
  --out .\runs\model-ranking.json
```

Always pass all three paths, because the defaults are development file names.
A limits file that cannot be loaded only logs a warning, so the ranking still
runs, but without any check evidence behind it.

## What the ranking means

The script assigns fixed provider scores:

| Provider | Fixed score when included |
| --- | ---: |
| Local ONNX | 100 |
| AI Toolkit | 95 |
| LM Studio | 90 |
| Ollama when reachable | 85 |
| OpenAI | 80 |
| GitHub Models | 70 |
| Anthropic | 60 |
| Gemini | 50 |
| Ollama when its check fails | 30 |

These numbers encode one preference. Local availability comes first, then
reachable local APIs, then authenticated cloud providers. They are not measured
quality, latency, price, security or reliability scores.

Discovery always reports a `github_models` group, so the ranking still lists
GitHub Models at 70 with the reason "Good fallback for gh: models" even though
the service is retired, and you should skip that entry.

The output also writes fixed recommendations, such as
`best_capability_paid: openai` and `fallback_catalog: github_models`. They are
hard-coded, not benchmark findings, and the GitHub one points at the retired
service. Use [benchmarks](benchmarks.md) when your choice depends on task
performance.

## Configuration read by the checker

| Provider | Settings |
| --- | --- |
| GitHub | `GITHUB_TOKEN` or `GH_TOKEN` |
| OpenAI | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL` or `OPENAI_API_BASE` |
| Anthropic | `ANTHROPIC_API_KEY` or `ANTHROPIC_API_KEY_0` |
| Gemini | `GEMINI_API_KEY` or `GOOGLE_API_KEY` |
| LM Studio | `LMSTUDIO_HOST`, optional `LM_API_TOKEN` |
| Ollama | `OLLAMA_HOST` |
| Local compatible server | `LOCAL_AI_API_BASE_URL` or `OPENAI_BASE_URL` |

The script does not write credential values on purpose. Provider responses
and error messages can still hold details about your environment, so review
the generated files before you publish them.

## Exit behavior

Both scripts return `0` when they finish and `2` when the probe file cannot be
loaded, and the checker also returns `1` when the `requests` dependency is
missing.

A failed provider request is recorded in the output and does not make
`check_provider_limits.py` fail, so check the `checked.<provider>.error` and
`ok` fields before you use the result.

## Recommended use

Use the pipeline to answer these questions:

- Which providers were configured at this time?
- Which local catalog endpoints responded?
- Which model lists were returned?
- Which providers would the repository's fixed local-first heuristic prefer?

Do not use it alone to answer the following questions, because the pipeline
measures neither quality nor cost:

- Which model is best for this workload?
- How much quota remains for inference?
- Which provider is cheapest or safest?
- Whether a model will remain available during a release.

Record the three JSON files and their timestamp with any decision, because
provider availability changes over time.
