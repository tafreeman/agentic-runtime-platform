---
title: Architecture — agentic-v2-eval
description: Architecture overview of the agentic-v2-eval evaluation framework — components, data flow, design decisions, and integration points.
tags:
  - evaluation
  - architecture
---

# Architecture: agentic-v2-eval

`agentic-v2-eval` is the offline evaluation package in the monorepo. It turns
structured metrics and model outputs into weighted scores and JSON, Markdown,
or HTML reports. It requires Python 3.11 or later; build, lint, type-check, and
coverage settings are in `agentic-v2-eval/pyproject.toml`.

It has four scoring paths:

1. **Rubric scoring**: YAML criteria with weights, applied by `Scorer`.
2. **LLM-as-judge**: choice-anchored prompts; the judge returns a normalized
   0-1 score per criterion.
3. **Structural pattern evaluation**: conformance checks for ReAct, CoVe,
   Reflexion, and RAG prompts, with hard-gate pass or fail conditions.
4. **Static metrics**: AST-based code quality, complexity, lint heuristics, and
   classification accuracy, with no LLM call.

Every evaluator depends only on `LLMClientProtocol`, a structural (duck-typed)
protocol. The test suite injects fakes that satisfy it and makes no live API
calls.

The package is a `uv` workspace member and declares `agentic-tools` as a
dependency. The concrete LLM adapter and the dataset bridge import it only when
used. The package never imports the runtime. The runtime imports the protocol
and uses the external EvalKit bridge and runtime-owned rubric resources for
optional step scoring (ADR-042, Slice C). It reports missing criterion
evidence as unavailable instead of as a numeric quality score.

For task-focused guides, see [Runners](evaluation/runners.md),
[Judges](evaluation/judge.md), [Rubrics](evaluation/rubrics.md),
[Datasets](evaluation/datasets.md), and [Gating](evaluation/gating.md). For
implementation details, see the [deep dive](deep-dive-agentic-v2-eval.md).

---

## Pipeline

```mermaid
graph LR
    subgraph Inputs["Inputs"]
        RUNS["Run artifacts<br/><i>runs/*.json from the runtime</i>"]
        DATASETS["Benchmark datasets<br/><i>tools.agents.benchmarks (lazy bridge)</i>"]
        RUBRICS["Rubrics<br/><i>rubrics/*.yaml</i>"]
    end

    subgraph Eval["agentic-v2-eval"]
        RUNNER["Runners<br/><i>BatchRunner · StreamingRunner · AsyncStreamingRunner</i>"]
        EVALS["Evaluators<br/><i>LLMEvaluator · PatternEvaluator · QualityEvaluator · StandardEvaluator</i>"]
        SCORER["Scorer<br/><i>YAML-rubric weighted scoring</i>"]
        METRICS["Metrics<br/><i>accuracy · performance · quality (no LLM)</i>"]
        REPORTERS["Reporters<br/><i>JSON · Markdown · HTML</i>"]
    end

    LLM["LLMClient<br/><i>agentic-tools, via LLMClientProtocol</i>"]
    REPORTS["Reports<br/><i>reports/*.{json,md,html}</i>"]

    RUNS --> RUNNER
    DATASETS --> RUNNER
    RUNNER --> EVALS
    EVALS -->|judge calls| LLM
    EVALS --> METRICS
    RUBRICS --> SCORER
    EVALS --> SCORER
    SCORER --> REPORTERS
    REPORTERS --> REPORTS
```

### Design decisions

- **Structural protocol at the LLM boundary.** `LLMClientProtocol` is a
  `@runtime_checkable` `typing.Protocol`. Any object with a matching
  `generate_text` method can be injected, so tests need no provider.
- **Rubrics load at construction.** A `Scorer` reads its rubric YAML when you
  build it, and accepts a path or a dict. The evaluator prompt files
  (`quality.yaml`, `prompt_standard.yaml`, `prompt_pattern.yaml`) load once,
  when `evaluators.quality`, `evaluators.standard`, and `evaluators.pattern`
  are imported (the package `__init__.py` imports them). A load failure prints
  a warning and leaves the affected definitions empty.
- **`EvaluatorRegistry` is a class-level dict.** Evaluators register at
  class-definition time with `@EvaluatorRegistry.register("name")`, so
  importing an evaluator module is enough to make it discoverable.
- **Median over repeated judge runs.** `PatternEvaluator` and
  `StandardEvaluator` can run the judge prompt several times and report the
  median. Both default to one run. More runs may damp one unusual response, but
  they add provider calls and do not make a judge deterministic.
- **No exceptions across task boundaries.** `AsyncStreamingRunner._eval_one`
  returns `tuple[Literal[True], R] | tuple[Literal[False], Exception]`, which
  keeps the runner fully typed under `mypy --strict`.

---

## Package layout

All source is under `agentic-v2-eval/src/agentic_v2_eval/`.

| Path | Contents |
|---|---|
| `__init__.py`, `__main__.py` | Public exports; CLI (`evaluate` and `report` subcommands) |
| `interfaces.py` | `LLMClientProtocol` and the `Evaluator` protocol |
| `scorer.py` | `Scorer`, `ScoringResult`: YAML-rubric weighted scoring |
| `evaluators/` | `base.py` (abstract `Evaluator`, `EvaluatorRegistry`), `llm.py`, `pattern.py`, `quality.py`, `standard.py` |
| `metrics/` | `accuracy.py`, `performance.py`, `quality.py` |
| `reporters/` | `json.py`, `markdown.py`, `html.py`, shared `_summary.py` |
| `rubrics/` | Scoring rubrics and judge-prompt YAML, plus `load_rubric()`, `list_rubrics()`, `get_rubric_path()` |
| `runners/` | `batch.py`, `streaming.py` |
| `sandbox/` | `base.py` (`Sandbox`, `ExecutionResult`), `local.py` (`LocalSubprocessSandbox`) |
| `adapters/llm_client.py` | Lazy bridge to the `agentic-tools` `LLMClient` |
| `datasets.py` | Lazy bridge to `tools.agents.benchmarks` |

---

## Evaluators

`LLMEvaluator` subclasses the abstract `Evaluator` and registers as `"llm"`.
`PatternEvaluator`, `QualityEvaluator`, and `StandardEvaluator` register under
`"pattern"`, `"quality"`, and `"standard"` but do not subclass it. They satisfy
the duck-typed protocol in `interfaces.py`, which is why `register()` accepts
`type[Any]`.

| Evaluator | Scores | Output |
|---|---|---|
| `LLMEvaluator` | One response against caller-defined choices (built-in 1-5 maps to 0.0-1.0) | `dict` with `score`, `passed`, `raw_response` |
| `QualityEvaluator` | One output on five dimensions, one judge call each | `float` per dimension |
| `StandardEvaluator` | A prompt template on five 0-10 dimensions | `StandardScore` with grade |
| `PatternEvaluator` | Whether a prompt or output follows an agentic pattern | `PatternScore` with hard-gate verdict |

Usage examples are in [Judges](evaluation/judge.md).

**`QualityEvaluator` dimensions** (definitions load from `rubrics/quality.yaml`):
`COHERENCE`, `FLUENCY`, `RELEVANCE`, `GROUNDEDNESS`, `SIMILARITY`. All use the
1-5 to 0.0-1.0 choice scale; the caller picks which to run.

**`StandardEvaluator` dimensions:** clarity, effectiveness, structure,
specificity, and completeness, each 0-10.

### `PatternEvaluator` dimensions

The judge prompt in `rubrics/prompt_pattern.yaml` scores seven universal
dimensions (0-5 each) plus three pattern-specific ones.

| Code | Universal dimension | Hard gate |
|------|-----------|-----------|
| PIF | Pattern Invocation Fidelity | No |
| POI | Phase Ordering Integrity | Yes (min 4) |
| PC | Phase Completeness | Yes (min 4) |
| CA | Constraint Adherence | Yes (min 4) |
| SRC | Self-Reference Correctness | No |
| PR | Pattern Robustness (0-1 scale) | Yes (min 0.75) |
| IR | Interference Resistance | No |

| Pattern | Dimensions |
|---------|-----------|
| ReAct | R1 Thought/Action Separation, R2 Observation Binding, R3 Termination Discipline |
| CoVe | C1 Verification Question Quality, C2 Evidence Independence, C3 Revision Delta |
| Reflexion | F1 Critique Specificity, F2 Memory Utilization, F3 Improvement Signal |
| RAG | G1 Retrieval Trigger Accuracy, G2 Evidence Grounding, G3 Citation Discipline |

---

## Scoring, runners, and reporters

**`Scorer`** clamps each input value to its criterion's `[min_value, max_value]`,
normalizes it to `[0, 1]`, and returns a weighted mean. Criteria missing from the
input are listed in `ScoringResult.missing_criteria` and do not fail the call.
See the [deep dive](deep-dive-agentic-v2-eval.md#scorer) for the exact formulas.

**Runners** are generic over test-case type `T` and result type `R` and take
any `Callable[[T], R]`. Usage and error behavior are in
[Runners](evaluation/runners.md).

| Runner | Model | Result order |
|---|---|---|
| `BatchRunner` | Sync, sequential; returns `BatchResult` | Submission order |
| `StreamingRunner` | Sync iterator | Submission order |
| `AsyncStreamingRunner` | Async, bounded by `asyncio.Semaphore(max_concurrency)`; takes sync or async evaluators | Completion order |

**Reporters** share `calculate_summary()` (mean, min, and max of numeric fields
plus a count). `JsonReporter`, `MarkdownReporter`, and `HtmlReporter` each have
a class API and a `generate_*_report(results, path)` function. The HTML output
is self-contained with embedded CSS and colors scores by configurable
`score_thresholds`.

**Metrics** need no LLM:

| Module | Functions |
|---|---|
| `metrics/accuracy.py` | `calculate_accuracy`, `calculate_precision_recall`, `calculate_f1_score`, `calculate_confusion_matrix` |
| `metrics/performance.py` | `execution_time_score`, `memory_usage_score`, `throughput_score`, `measure_time`, `benchmark`, `latency_percentiles` |
| `metrics/quality.py` | `code_quality_score`, `lint_score`, `complexity_score` (cyclomatic, via `ast.walk`) |

---

## Sandbox

`LocalSubprocessSandbox` runs commands in a subprocess with a configurable
timeout (default 30 seconds). With `safe_mode=True` (the default) it blocks 20
destructive or network-capable commands (for example `rm`, `curl`, `kill`) and
rejects any working directory or file path that resolves outside the sandbox
root.

!!! warning
    `safe_mode` scans command text. It is not syscall interception and not
    container isolation. For stronger isolation, run the evaluator inside a
    Docker image.

---

## Dataset bridge

`datasets.py` is a lazy facade over `tools.agents.benchmarks`; the benchmark
modules import on first access, not at package import. It needs `agentic-tools`
to be importable. The benchmark list and loader usage are in
[Datasets](evaluation/datasets.md).

## CLI

The entry point is `python -m agentic_v2_eval` or the `agentic-v2-eval` console
script, with two subcommands:

```bash
python -m agentic_v2_eval evaluate results.json --rubric rubrics/code.yaml --output scored.json
python -m agentic_v2_eval report results.json --format html --output report.html   # markdown is the default
```

`evaluate` reads a JSON list of result dicts, or an object with a `"results"`
list, scores each dict against the rubric, and prints the average weighted
score. It never calls an LLM. To score with a judge, build an evaluator in
Python.

## Server-side integration

`agentic-workflows-v2` runs its own evaluation pipeline, separate from this
package. The integration point is `GET /api/runs/{filename}/evaluation`. See
[Runtime evaluation gates](evaluation/gating.md) for the pipeline, scoring
profiles, and hard gates.

## Public API

The top-level `__init__.py` exports:

| Symbol | Description |
|--------|-------------|
| `COHERENCE`, `FLUENCY`, `GROUNDEDNESS`, `RELEVANCE`, `SIMILARITY` | Quality-dimension `LLMEvaluatorDefinition` objects (`None` if `rubrics/quality.yaml` fails to load) |
| `Evaluator` | Protocol: `evaluate(output, expected, **kwargs) -> dict` |
| `EvaluatorRegistry` | Registry; register with `@EvaluatorRegistry.register("name")` |
| `LLMClientProtocol` | Protocol: `generate_text(model_name, prompt, temperature, max_tokens) -> str` |
| `LLMEvaluatorDefinition` | Quality-evaluator configuration: prompts, choices, model |
| `PatternEvaluator`, `PatternScore` | Pattern conformance evaluator and its result |
| `QualityEvaluator` | Five-dimension output quality evaluator |
| `Scorer`, `ScoringResult` | YAML-rubric scoring engine and its result |
| `StandardEvaluator`, `StandardScore` | Prompt quality evaluator and its result |
| `__version__` | Package version |

## Testing

```bash
cd agentic-v2-eval
pip install -e ".[dev]"
python -m pytest tests/ -v
python -m pytest tests/ --cov=agentic_v2_eval --cov-report=term-missing
python -m pytest tests/ -m "not integration"     # skip tests that need an LLM
mypy --strict src/agentic_v2_eval/
ruff check src/agentic_v2_eval/
```

The test suite uses `asyncio_mode = "auto"` and a coverage floor enforced by
`fail_under` in `pyproject.toml`.
