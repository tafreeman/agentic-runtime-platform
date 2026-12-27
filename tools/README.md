# Shared Python tools

`tools` is the repository-level `agentic-runtime-tools` package. It contains
utilities shared by the runtime, evaluation package, and standalone maintenance
commands.

Install it from the repository root:

```powershell
python -m pip install -e .
```

The base install is small. Add extras for the parts that need more: `llm` for
the Anthropic and OpenAI clients, `langchain` for the repository analyzer, and
`media` for local image and audio work, as in `pip install -e ".[llm,media]"`.

## Package areas

| Directory | Purpose |
| --- | --- |
| `core/` | Shared configuration, errors, caching, and encoding |
| `llm/` | Provider clients, local-model discovery, probing, and comparisons |
| `agents/benchmarks/` | Benchmark registry, loaders, runner, and evaluators |
| `agents/repo_analyzer/` | LangChain agent and tools that analyze a repository |

The LLM utilities cover remote providers and local servers, and availability
depends on installed extras, credentials, network access, and local services, so
a provider listed in code is not necessarily configured on the current machine.

## Commands

Run command modules from the repository root:

```powershell
python -m tools.llm.model_probe --help
python -m tools.llm.model_bakeoff --help
python -m tools.llm.rank_models --help
python -m tools.llm.check_provider_limits --help
python -m tools.agents.benchmarks.runner --help
```

`python -m tools.llm.model_inventory` builds a passive capability inventory, while
`model_probe` is the tool for live discovery.

Some commands contact model providers, download datasets, or write reports.
Inspect `--help`, start with a small limit, and keep secrets and private data
out of prompts and generated artifacts.

## Detailed guides

- [LLM client](../docs/tools/llm-client.md)
- [Local models](../docs/tools/local-models.md)
- [Model probing](../docs/tools/model-probing.md)
- [Model and agent benchmarks](../docs/tools/benchmarks.md)
- [Provider limit heuristics](../docs/tools/provider-limits.md)
