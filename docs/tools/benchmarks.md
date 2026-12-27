# Model and agent benchmarks

The repository has two separate benchmark tools, one for picking a model and
one for running task datasets:

- `tools.llm.model_bakeoff` compares a small set of models on four fixed prompts.
- `tools.agents.benchmarks.runner` runs task datasets through a model or an
  agent workflow.

Use the model bakeoff to choose a model for local development. Use the
benchmark runner when you need task-level results, and read its limits below
first, because only the direct single-model path works today.

## Model bakeoff

Start with a dry run, which probes and selects models and prints the runnable
ones without sending any benchmark prompt:

```powershell
python -m tools.llm.model_bakeoff --dry-run
```

Then run the four built-in tasks against the models you want to compare:

```powershell
python -m tools.llm.model_bakeoff `
  --models ollama:llama3.2 ollama:qwen2.5-coder `
  --out-dir reports/model-bakeoff
```

The tasks cover workflow selection, architecture, implementation planning, and
a short Python coding exercise. Scoring checks response structure, required
terms, call success, and latency. It does not execute generated code or prove
that an answer is correct. Treat the ranking as a quick comparison, not a
release-quality evaluation.

By default, discovery looks for `local_onnx`, `ollama`, `ai_toolkit`, and
`openai` providers. Remote OpenAI, Gemini, and Anthropic calls remain disabled
unless you pass `--allow-remote`.

These options control which models run and how the run is reported:

```text
--providers <comma-separated names>
--models <model IDs>
--max-models-per-provider <count>
--max-models <count>
--temperature <number>
--max-tokens <count>
--force-probe
--include-openai-local
--allow-remote
--write-env <path>
```

Each completed run writes timestamped JSON and Markdown reports. `--write-env`
also writes suggested `DEEP_RESEARCH_*` and `AGENTIC_MODEL_TIER_*` values to
the file you name, and because it replaces that whole file, point it at a new
file rather than your `.env`. The suggestions come only from this small bakeoff, so
review them before you use them.

## Task benchmark runner

List the registered datasets without calling a model:

```powershell
python -m tools.agents.benchmarks.runner --list
```

The current registry includes these dataset IDs, the same ones that the
evaluation package lists:

- `swe-bench`, `swe-bench-verified`, and `swe-bench-lite`
- `humaneval` and `humaneval-plus`
- `mbpp` and `mbpp-sanitized`
- `codeclash`
- `custom-local`

Run a small sample first, and always pass `--model` and `--workflow`, because
there is no default model and the default workflow does not work today:

```powershell
python -m tools.agents.benchmarks.runner `
  --benchmark humaneval `
  --model ollama:qwen2.5-coder `
  --limit 5 `
  --workflow single-agent
```

Without `--model`, the run stops with a configuration error before it loads any
tasks. Running the command with no arguments starts an interactive prompt
instead of a run, so scripts and CI jobs should always pass `--benchmark` and
the options above.

Configuration validation accepts the prefixes `gh:`, `local:`, `ollama:`,
`aitk:`, `openai:` and `anthropic:`. The runner sends tasks through the shared
`LLMClient`, which has no route for `aitk:` or `anthropic:`, so use `local:`,
`ollama:` or `openai:`, and set `PROMPTEVAL_ALLOW_REMOTE=1` for `openai:`. A
valid prefix does not mean the provider, credentials or model are available.

The `--workflow` choices behave like this, and only the direct path produces
results today:

- `single-agent` sends each task directly to the selected model, although the
  runner still prints a "not yet implemented" warning for it.
- `multi-agent` is the default, but it imports
  `tools.agents.multi_agent_orchestrator`, which is not in the repository, so
  the run fails before the first task.
- `react` and `chain-of-thought` are not implemented yet. The runner prints a
  warning and falls back to the same direct call as `single-agent`.

Each task is then scored by an LLM evaluator that uses the same model as the
task, on a 0 to 10 scale, so each model grades its own answers, and a weak model
is also a weak grader.

### Presets

Inspect the presets before you run one, because each preset sets the benchmark
and workflow for you, and `local-dev` sets the model too:

```powershell
python -m tools.agents.benchmarks.runner --presets
```

The current presets are `quick-test`, `swe-bench-eval`, `local-dev` and
`full-eval`. All four use the `multi-agent` workflow, so none of them runs as
shipped, and all but `local-dev` also need `--model`. `--model`, `--benchmark`
and `--limit` override a preset, but `--workflow` does not. Until the
orchestrator exists, copy a preset's settings into a `BenchmarkConfig` with
`workflow="single-agent"` (see the Python API below).

Presets can download large datasets, such as 50 SWE-bench Lite tasks, and make
network calls, so check provider access, cost and dataset size first.

### Results

Every run creates `results/benchmark_runs/<benchmark>_<timestamp>/` at the
repository root. `BenchmarkConfig.output_dir` is not used. The directory holds
`results_summary.json` and, when available, per-task output, evaluation and
workflow files.

`--output <path>` writes an additional copy of the returned results JSON and
does not replace the timestamped run directory.

On the direct path, task success only means the model returned non-empty
text, and evaluator scores are model judgments rather than test results.
Before you use results for a release decision, work through these checks:

1. Confirm that the expected tasks loaded.
2. Inspect failed and empty outputs.
3. Record the exact model, workflow and configuration.
4. Review the generated task artifacts.
5. Repeat important comparisons to measure variance.

## Python API

```python
from tools.agents.benchmarks import BenchmarkConfig
from tools.agents.benchmarks.runner import run_benchmark

config = BenchmarkConfig(
    benchmark_id="custom-local",
    model="ollama:qwen2.5-coder",
    workflow="single-agent",
    limit=3,
)

results = run_benchmark(config)
print(results["summary"])
```

Validate programmatic configurations with
`BenchmarkRegistry.validate_config(config)` before you run them. The runner
does not enforce `timeout_seconds`, `parallel` or `max_workers`, and the CLI
`--timeout` flag has no effect, so a slow model can hold a task for as long as
its provider allows.

## Safety and reproducibility

- A benchmark can download datasets or send prompts to model providers.
- Do not include secrets, customer data or private source code in prompts.
- Keep generated reports out of commits unless they are intentional evidence.
- Record model versions and local server configuration alongside results.
- Do not compare scores from different task sets or evaluator settings as if
  they were the same experiment.
