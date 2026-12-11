---
title: Deep Dive — agentic-v2-eval
description: Implementation-level behavior of the agentic-v2-eval package that its task guides do not cover — score extraction, aggregation, hard gates, defaults, and known limitations.
tags:
  - evaluation
  - deep-dive
---

# agentic-v2-eval: deep dive

Scope: `agentic-v2-eval/src/agentic_v2_eval/`. This page covers behavior you
need when extending the package or debugging a score. For the component
overview, see [Architecture](architecture-eval.md). For usage, see
[Runners](evaluation/runners.md), [Judges](evaluation/judge.md),
[Rubrics](evaluation/rubrics.md), and [Datasets](evaluation/datasets.md).

Static scoring is deterministic for the same inputs. An LLM judge is not,
even with a fixed prompt and temperature.

`agentic-tools` is a declared dependency, but the LLM adapter and the dataset
bridge import it only on first use. The runtime imports `LLMClientProtocol`
and optional scoring helpers; this package never imports the runtime.

---

## Protocols (`interfaces.py`)

**`LLMClientProtocol`** (`@runtime_checkable`) requires one method:

```python
def generate_text(
    self,
    model_name: str,
    prompt: str,
    temperature: float = 0.1,
    max_tokens: int = 1000,
    **kwargs: Any,
) -> str: ...
```

The `agentic-tools` `LLMClient` and test fakes satisfy it without importing
anything from the package.

**`Evaluator`** (a Protocol here, an abstract class in `evaluators/base.py`)
defines `evaluate(output, expected=None, **kwargs) -> dict[str, Any]`. The
returned dict must include `score: float` and `passed: bool`.

`EvaluatorRegistry` is a class-level `dict`. `register("name")` stores the class
under the lowercased key, `get(name)` is case-insensitive, and
`list_available()` returns the names.

---

## Scorer

`scorer.py` has three classes: `Criterion` (`name`, `weight`, `description`,
`min_value`, `max_value`; default weight 1.0, default range 0.0-1.0),
`ScoringResult`, and `Scorer`.

`Scorer` takes a YAML path, a `Path`, or a dict with a `"criteria"` list.
Entries that are not mappings, or that lack a `name`, are silently skipped.

`score(results: dict[str, float])` handles each criterion in turn:

1. Look up `results[criterion.name]`; record it in `missing_criteria` if absent.
2. Clamp to `[min_value, max_value]`.
3. Normalize: `(value - min_value) / (max_value - min_value)`, or the raw value
   when the range is zero or negative.
4. Add `weight * normalized` to the weighted sum.

`weighted_score = weighted_sum / total_weight`, in `[0.0, 1.0]`.
`total_score` is the unweighted mean of the normalized scores.
`criterion_scores` holds the clamped raw values. `validate_results(results)`
returns the missing names without scoring.

---

## Evaluators

### `LLMEvaluator`

A dataclass with `model_id`, `system_prompt`, `prompt_template`, `choices`,
`llm_client`, and `seed` (default 0). It replaces `{{variable}}` placeholders
from `kwargs`, prefixes the system prompt with `"System: "`, and calls the
client with `temperature=0.0` and the configured seed.

**Score extraction.** It first looks for an exact match of a choice label on the
last line (stripped, lowercased). Failing that, it looks for a contained match
in the last three lines. With no match, the score is `0.0` and `passed` is
`False`. The raw response is always returned as `raw_response`. Write prompts
that end with the choice label alone.

`QualityEvaluator` uses the same extraction.

### `PatternEvaluator`

`PatternScore` has 17 fields. The ones that need explaining:

- `overall_universal` is the sum of PIF, POI, PC, CA, SRC, and IR (maximum 30).
  PR is a gate only and is not in the sum.
- `overall_pattern` is the sum of the pattern-specific dimensions, and
  `combined_score = overall_universal + overall_pattern`.
- `pass_rate` is the fraction of judge runs that returned parseable JSON.
- `confidence` is the median confidence across successful runs.

`_load_pattern_data()` runs at import and fills the judge prompt, instructions,
score fields, phases, and state machines from `rubrics/prompt_pattern.yaml`. If
loading fails, the module continues with empty dicts and a warning, and
`score_pattern()` raises `ValueError` for any pattern it does not know.

`score_pattern()` escapes brace characters in the prompt content and model
output so they cannot inject into the judge's format string. It runs the judge
`runs` times, parses each reply with `_parse_json_response` (which strips
Markdown code fences), and logs and skips replies that do not parse.

**Aggregation and gates.** `_aggregate_scores()` takes the median per
dimension across successful runs. The hard gates apply to those medians, not to
single runs: POI at least 4, PC at least 4, CA at least 4, and PR at least 0.75
(PR is on a 0-1 scale). Failure messages from all runs are deduplicated with
order kept.

### `QualityEvaluator`

`LLMEvaluatorDefinition` holds `name`, `system_prompt`, `prompt_template`,
`choices`, and `model_id` (default `"gh:gpt-4o"`).
`evaluate(definition, inputs, output, model_override)` fills the template with
`inputs` plus `completion=output` and calls the client at temperature 0.0.

`_load_definitions()` builds the five built-in definitions from
`rubrics/quality.yaml` at import. The only supported `choices_type` is
`"standard_5_point"`. The shipped YAML sets no `model_id`, so every built-in
definition uses the `gh:gpt-4o` default. See the limitations below.

### `StandardEvaluator`

`StandardScore` has 12 fields: per-dimension `scores` (0-10), `overall_score`
(the plain mean), `grade`, `passed`, `improvements` (up to 5, deduplicated in
insertion order), and `confidence` (median judge confidence).

`score_prompt()` handles input as follows:

- **Truncation.** Input over 18,000 characters keeps the first 16,000 and the
  last 1,000, joined by a truncation marker.
- **Judge calls.** It calls the judge `runs` times, keeps parseable JSON
  replies, and takes the median per dimension.
- **Grade.** A at 90% of 10 or more, B at 80%, C at 70%, D at 60%, F below.
  `passed` means `overall_score >= 7.0`.

The judge must return only a JSON object, without Markdown fences. The schema
is in [Judges](evaluation/judge.md).

---

## Runners

`BatchRunner`, `StreamingRunner`, and `AsyncStreamingRunner` live in
`runners/`; usage is in [Runners](evaluation/runners.md). Behavior that is easy
to miss:

- `BatchRunner.run()` calls `on_progress(current, total)` after every case,
  failures included. `run_batch_evaluation()` returns only the successful
  results.
- `StreamingRunner.iter_results()` swallows evaluator exceptions with a
  warning unless `continue_on_error=False`.
- `AsyncStreamingRunner` (default `max_concurrency=5`) wraps each case in a task
  whose `_eval_one()` returns `(True, value)` or `(False, exception)`. It
  drains completed tasks with `asyncio.wait(FIRST_COMPLETED)` once the pending
  set reaches `max_concurrency`, so results arrive in completion order. It
  accepts sync and async evaluators and sync or async iterables.

---

## Reporters

| Config class | Fields |
|---|---|
| `JsonReportConfig` | `indent=2`, `include_metadata`, `include_timestamp`, `sort_keys` |
| `MarkdownReportConfig` | `title`, `include_toc`, `include_timestamp`, `include_summary`, `max_results_in_table=100` |
| `HtmlReportConfig` | `title`, `include_styles`, `include_timestamp`, `include_summary`, `score_thresholds=(0.5, 0.8)` |

- `calculate_summary(results, include_min_max)` returns `mean_<field>` (and
  optionally `min_` and `max_`) for numeric fields, plus `count`.
- The JSON report is `{metadata, results, summary}`. It serializes
  non-JSON types with `default=str`, writes UTF-8, and creates parent
  directories.
- The Markdown table uses the sorted union of result keys, truncates list or
  dict cells at 50 characters, escapes `|`, and appends `*Showing N of M
  results*` past `max_results_in_table`.
- The HTML report classifies only int and float cells (`score-high`,
  `score-medium`, `score-low`) and escapes every user-controlled string.

---

## Rubrics, datasets, adapter, and sandbox

- **`rubrics/__init__.py`.** `load_rubric(name)` reads `RUBRICS_DIR/<name>.yaml`
  with `yaml.safe_load` and raises `FileNotFoundError` listing the available
  names. `list_rubrics()` returns the sorted stems. `get_rubric_path(name)`
  returns the path. `DEFAULT`, `AGENT`, `CODE`, and `PATTERN` are name constants.
- **`datasets.py`.** `_ensure_imports()` imports the benchmark modules once,
  and a module-level `__getattr__` re-exports their names lazily.
  `load_benchmark()` filters by `language` and `difficulty` in Python after
  loading, tolerating benchmarks that lack those fields. `get_registry()`
  returns a fresh `BenchmarkRegistry()`.
- **`adapters/llm_client.py`.** `LLMClientAdapter` imports
  `tools.llm.llm_client.LLMClient` in its constructor, so the package imports
  where `agentic-tools` is not on `sys.path`.
- **`sandbox/local.py`.** `LocalSubprocessSandbox` extends `Sandbox` and runs
  `subprocess.run` in a temporary (or caller-supplied) root. Safe mode checks
  the executable name and scans the command line against `BLOCKED_COMMANDS`
  (word-boundary matches). It rejects a `cwd` outside the root and raises
  `ValueError` from `read_file` and `write_file` for escaping paths.
  `TimeoutExpired` comes back as an error `ExecutionResult`, not an exception.

---

## Rubric YAML format

```yaml
name: "My Rubric"          # optional
version: "1.0"             # optional
description: "..."         # optional

criteria:
  - name: Accuracy         # required; the key in the results dict
    weight: 0.5            # default 1.0
    description: "..."
    min_value: 0.0         # default 0.0
    max_value: 1.0         # default 1.0
    levels:                # optional descriptors, for humans
      5: "Perfect"
      4: "Good"
    hard_gate: true        # used by pattern.yaml
    minimum: 4             # hard-gate minimum

thresholds:                # optional
  pass: 0.70
  excellent: 0.90
  warning: 0.50

metadata:                  # optional, free-form
  author: "..."
```

`Scorer` requires only `criteria[].name`. The other fields are advisory or are
read by specific evaluators. Shipped rubrics are in
`agentic_v2_eval/rubrics/`; see [Rubrics](evaluation/rubrics.md).

---

## Known limitations

1. **`safe_mode` is text scanning, not syscall interception.** Obfuscated code
   can bypass it. Use Docker for stronger isolation.
2. **`PatternEvaluator` and `StandardEvaluator` default to one judge run.** More
   runs can reduce the effect of one unusual reply but raise cost. Repeated calls
   do not establish that the judge is valid.
3. **`QualityEvaluator.evaluate()` returns `0.0` when the LLM call raises.** It
   reports the exception with `print()`, not a structured logger, so a failed
   call looks like a low score. Log the exception in your wrapper if you need to
   tell them apart. The same `print()` reports a failed `quality.yaml` load.
4. **The built-in quality definitions default to `gh:gpt-4o`.** GitHub Models was
   retired upstream, so an explicit `gh:` model id fails at the network (see
   [Configuration](configuration.md#model-providers)). Pass `model_override` to
   `evaluate()`.
5. **Dataset loading needs `agentic-tools` installed and importable.** The lazy
   import defers the failure to first use. Call `list_benchmarks()` early in
   setup to check.
