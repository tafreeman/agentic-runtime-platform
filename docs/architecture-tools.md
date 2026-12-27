# Architecture: agentic-runtime-tools

`agentic-runtime-tools` is the shared utility layer of the monorepo. It provides
a multi-provider LLM client, a disk-backed response cache, model probing and
discovery, a model bakeoff runner, a benchmark and LLM-as-judge framework, an
error taxonomy, and script bootstrap helpers.

The repo-root `pyproject.toml` defines the package (`agentic-runtime-tools`) and is
also the `uv` workspace root, and there is no `tools/pyproject.toml`. The members
`agentic-workflows-v2` and `agentic-v2-eval` declare `agentic-runtime-tools` as a
workspace dependency, while the dependency ranges live in the root
`pyproject.toml` and `uv.lock`.

This page explains how its parts fit together, so to learn how to use the
package, start with the [tools guides](tools/index.md) instead.

The central design combines a **static facade, provider adapters, and a shared
disk cache**. Callers never build a client object, and instead call
`LLMClient.generate_text(model_name, prompt)`, which picks a backend from the
prefix of the model name.

---

## Dependency diagram

```mermaid
graph TD
    subgraph workspace["agentic-runtime-tools (tools/, defined by the repo-root pyproject.toml)"]
        core["tools/core\nconfig · errors · cache\nresponse_cache · prompt_db"]
        llm["tools/llm\nLLMClient · provider_adapters\nModelProbe · model_inventory\nbakeoff · rank_models"]
        bench["tools/agents/benchmarks\nBenchmarkRunner · llm_evaluator\nevaluation_pipeline · registry"]
        core --> llm
        core --> bench
        llm --> bench
    end

    awv2["agentic-workflows-v2\n(runtime + server)"]
    eval["agentic-v2-eval\n(evaluation framework)"]

    workspace --> awv2
    workspace --> eval

    awv2 -.->|"langchain/model_builders (legacy local: builder)\nimports LLMClient"| llm
    awv2 -.->|"server/datasets reads\nbenchmark datasets + loader"| bench
    eval -.->|"adapters/llm_client wraps LLMClient"| llm
    eval -.->|"datasets bridges the\nbenchmark registry"| bench
```

The file-level map of `tools/` is in the [package map](tools/index.md#package-map).

---

## LLM client

```python
from tools.llm.llm_client import LLMClient

response = LLMClient.generate_text(
    model_name="ollama:llama3",
    prompt="Explain Kahn's algorithm.",
    system_instruction="You are a concise technical writer.",  # optional
    temperature=0.7,                                           # default
    max_tokens=4096,                                           # default
)
```

`LLMClient` is a pure static-method facade with no instance state, so thread
safety belongs to the `ResponseCache`, which holds a `threading.Lock` on every
read and write.

### Call flow

```text
LLMClient.generate_text(model_name, prompt, ...)
  1. ResponseCache.get(sha256_key)  -> hit: return the cached string
  2. miss: apply the remote-provider gate
  3. dispatch on the model-name prefix (provider_adapters.py)
       local:* · ollama:* · windows-ai:* · azure-foundry:* · azure-openai:*
       gh:* · openai:* · gemini:* · claude:*   (bare gpt*, gemini*, claude* are inferred)
  4. ResponseCache.set(sha256_key, response)
```

[Shared LLM client](tools/llm-client.md#model-names) has the prefix table, the
credentials, and the notes for each provider. The provider credentials that the
runtime uses are in [Configuration](configuration.md#model-providers).

### Remote-provider gate

OpenAI, Anthropic, Gemini, and the Azure variants are **disabled by default**,
so local development and CI cannot spend money by accident, and calling one
without `PROMPTEVAL_ALLOW_REMOTE=1` raises `RuntimeError`. The `local:`,
`ollama:`, `windows-ai:`, and `gh:` prefixes skip the gate. The `gh:` prefix
still makes a remote, token-backed call, and GitHub Models was retired upstream
on 2026-07-30, so `gh:` calls now fail
([ADR-016](adr/ADR-016-github-token-as-default-e2e-llm.md)). The gate is not
authorization, budget control, or network isolation, as
[Remote-provider gate](tools/llm-client.md#remote-provider-gate) explains.

---

## Response cache

| Property | Value |
|----------|-------|
| Key | SHA-256 of the model, system prompt, and prompt content (callers fold temperature and `max_tokens` into the prompt content) |
| TTL | 24 hours (configurable) |
| Storage | `~/.cache/prompts-eval/responses/<first-2-hex>/<sha256_hex>.json` plus `cache_index.json` |
| Size limit | `MAX_CACHE_SIZE_MB = 500` is defined but not enforced; entries expire by TTL only (`cleanup_expired()`) |
| Switch | `PROMPTS_CACHE_ENABLED` (default `1`; `0` disables); re-read on every call |

When the cache is enabled, `generate_text()` checks it first and stores every
successful response.

!!! warning "Known defect"
    `llm_client.py` imports the cache as top-level modules (`from cache import ...`),
    and `core/cache.py` does `from response_cache import ...`. Those names resolve
    only when `tools/core` is itself on `sys.path`. In a normal editable install
    the import raises `ImportError`. `generate_text()` catches it and treats it as
    "caching unavailable", so the cache is silently skipped even though
    `PROMPTS_CACHE_ENABLED` defaults to on.

---

## Model probing and bakeoff

`ModelProbe` (`tools/llm/model_probe.py`) checks that a model is usable before
an evaluation run, so an unavailable model is found early. It sends a minimal
request instead of a real job and caches the result for 1 hour after a success,
24 hours after a permanent error, and 5 minutes after a transient error.
[Model probing](tools/model-probing.md) covers those lifetimes, the CLI, and the
Python API. `discover_all_models()` scans every configured provider, and
`build_inventory(active_probes=False)` in `model_inventory.py` builds a passive
and optionally active capability inventory.

`model_bakeoff.py` runs a repeatable capability comparison across the discovered
models and recommends values for `DEEP_RESEARCH_SMALL_MODEL` and
`DEEP_RESEARCH_HEAVY_MODEL`. Each task scores 0-100 from weighted checks, minus
a latency penalty of `min(elapsed_s, 120) * 0.15`. The runner writes JSON and
Markdown reports to `reports/model-bakeoff`, and `--out-dir` overrides that
location. See [Benchmarks](tools/benchmarks.md).

## Benchmark infrastructure

`tools/agents/benchmarks/` is an LLM-as-judge framework that works without the
bakeoff. `evaluate_with_llm()` in `llm_evaluator.py` scores output on five
weighted dimensions (Completeness, Correctness, Quality, Specificity,
Alignment) from 0.0 to 10.0. Consumers set their own acceptance thresholds,
and the shared package imposes no global coverage or source-quality gate.

---

## Error taxonomy

`tools.core.errors` defines the `ErrorCode` `StrEnum`, two membership sets, and
the heuristic classifier `classify_error()`, which maps an error message to a
code and says whether a retry is worthwhile.

| Code | Meaning | Retryable |
|------|---------|-----------|
| `SUCCESS` | No error | n/a |
| `UNAVAILABLE_MODEL` | Model not found or not loaded | No |
| `PERMISSION_DENIED` | Access denied (401/403) or the remote gate | No |
| `RATE_LIMITED` | Provider rate limit (429) | Yes |
| `TIMEOUT` | Request exceeded its timeout | Yes |
| `PARSE_ERROR` | Could not parse the LLM response JSON | Yes |
| `FILE_NOT_FOUND` | Required file path missing | No |
| `INVALID_INPUT` | Input failed validation | No |
| `NETWORK_ERROR` | DNS, connection, or network failure | Yes |
| `INTERNAL_ERROR` | Unexpected error | No |

```python
from tools.core.errors import classify_error, ErrorCode

code, should_retry = classify_error("Rate limit exceeded")
# (ErrorCode.RATE_LIMITED, True)
```

Provider failures from `LLMClient` surface as `LLMClientError`, which
[Errors](tools/llm-client.md#errors) describes.

---

## Core configuration

`tools.core.config.default_config` reads the model settings from the environment
at import time, so you set them before the first import:

```python
from tools.core.config import default_config

default_config.models.generator_model   # GEN_MODEL, default "gpt-4o-mini"
default_config.models.reviewer_model    # REV_MODEL
default_config.models.refiner_model     # REF_MODEL
default_config.models.generator_temp    # 0.7
default_config.models.reviewer_temp     # 0.0
default_config.models.refiner_temp      # 0.5
```

## Testing

Tests in `tools/tests/` are fully mocked, so they make no live LLM calls, and the
root pytest configuration registers the `slow` and `e2e` markers.

```bash
python -m pytest tools/tests/ -v
```

`tools/tests/test_llm_client.py` shows the `unittest.mock.patch` pattern.
