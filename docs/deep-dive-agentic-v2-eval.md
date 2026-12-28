---
title: Deep Dive — agentic-v2-eval
description: Implementation-level behavior of the agentic-v2-eval package that its task guides do not cover — score extraction, aggregation, hard gates, defaults, and known limitations.
tags:
  - evaluation
  - deep-dive
---

# agentic-v2-eval: deep dive

This page covers the behavior of `agentic-v2-eval/src/agentic_v2_eval/` that you
need when you extend the package or debug a score. The component overview is in
[Architecture](architecture-eval.md), and usage instructions are in
[Runners](evaluation/runners.md), [Judges](evaluation/judge.md),
[Rubrics](evaluation/rubrics.md), and [Datasets](evaluation/datasets.md).

Static scoring is deterministic for the same inputs, but an LLM judge is not,
even with a fixed prompt and temperature.

`agentic-runtime-tools` is a declared dependency, but the LLM adapter and the
dataset bridge import it only when they are first used. This package and the
runtime never import each other, and a test in each one keeps it that way.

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

Because the protocol is structural, both the `agentic-runtime-tools` `LLMClient` and
the test fakes satisfy it without importing anything from the evaluation package.

**`Evaluator`** is a Protocol here and an abstract class in
`evaluators/base.py`. It defines
`evaluate(output, expected=None, **kwargs) -> dict[str, Any]`, and the returned
dict must include `score: float` and `passed: bool`.

`EvaluatorRegistry` is a class-level `dict` that maps names to evaluator
classes. `register("name")` stores the class under the lowercased key,
`get(name)` is case-insensitive, and `list_available()` returns the registered
names.

---

## Scorer

The `scorer.py` module defines three classes, `Criterion`, `ScoringResult`, and
`Scorer`. A `Criterion` has a `name`, `weight`, `description`, `min_value`, and
`max_value`, with a default weight of 1.0 and a default range of 0.0-1.0.

You can construct a `Scorer` from a YAML path, a `Path` object, or a dictionary
with a `"criteria"` list. The scorer silently skips entries that are not mappings
or that lack a `name`.

`score(results: dict[str, float])` handles each criterion in turn:

1. Look up `results[criterion.name]`; record it in `missing_criteria` if absent.
2. Clamp to `[min_value, max_value]`.
3. Normalize: `(value - min_value) / (max_value - min_value)`, or the raw value
   when the range is zero or negative.
4. Add `weight * normalized` to the weighted sum.

The final result is `weighted_score = weighted_sum / total_weight`, which falls
within `[0.0, 1.0]`, while `total_score` is the unweighted mean of the
normalized scores and `criterion_scores` holds the clamped raw values. If you
only want to check completeness, `validate_results(results)` returns the missing
criterion names without scoring anything.

---

## Evaluators

### `LLMEvaluator`

`LLMEvaluator` is a dataclass whose configuration fields are `model_id`,
`system_prompt`, `prompt_template`, `choices`, `llm_client`, and `seed`, which
defaults to 0. During evaluation, it substitutes values from `kwargs` for the
`{{variable}}` placeholders, prefixes the system prompt with `"System: "`, and
calls the client with `temperature=0.0` and the configured seed.

**Score extraction.** `match_choice()` first looks for an exact match of a
configured choice label on the last line of the response, after stripping and
lowercasing that line. Failing that, it searches the last line, and then the last
three lines, for labels as whole words. It ignores a rating scale such as `/5`,
and it accepts a label only when exactly one appears, so write your evaluation
prompts so that the response ends with the choice label alone.

With no match, the evaluator assigns a score of `0.0` and sets `passed` to
`False`, and every reply is returned as `raw_response`. A client call that raises
also scores `0.0`, and the result carries the message in `error` instead.

`QualityEvaluator` uses the same extraction.

### `PatternEvaluator`

`PatternScore` has 17 fields, and these are the ones that need explaining:

- `overall_universal` is the sum of PIF, POI, PC, CA, SRC, and IR (maximum 30).
  PR is used only as a gate, so it is not included in the sum.
- `overall_pattern` is the sum of the pattern-specific dimensions, and
  `combined_score = overall_universal + overall_pattern`.
- `pass_rate` is the fraction of judge runs that returned parseable JSON.
- `confidence` is the median confidence across successful runs.

`_load_pattern_data()` runs at import time and loads the judge
prompt, instructions, score fields, phases, and state machines from
`rubrics/prompt_pattern.yaml`. If loading fails, the module continues with empty
dictionaries and a warning, and `score_pattern()` raises `ValueError` for any
pattern that it does not know.

`score_pattern()` escapes the brace characters in the prompt content and the
model output so that they cannot inject into the judge's format string. It then
runs the judge `runs` times and parses each reply with `_parse_json_response`,
which strips Markdown code fences. Replies that do not parse are logged and
skipped.

**Aggregation and gates.** `_aggregate_scores()` takes the median for each
dimension across the successful runs, and the hard gates apply to those medians
rather than to single runs. POI, PC, and CA must each be at least 4, and PR must
be at least 0.75 on its 0-1 scale. Failure messages from all runs are
deduplicated, and their original order is kept.

### `QualityEvaluator`

Each `LLMEvaluatorDefinition` holds a `name`, `system_prompt`,
`prompt_template`, `choices`, and an optional `model_id`.
`evaluate(definition, inputs, output, model_override)` fills the
template with `inputs` plus `completion=output` and calls the client at
temperature 0.0.

`_load_definitions()` builds the five built-in definitions from
`rubrics/quality.yaml` at import time, and every one uses the 1-5
`STANDARD_CHOICES` scale. The shipped YAML sets no `model_id`, so you choose the
judge for every built-in definition, as described next.

### Choosing the judge model

`PatternEvaluator`, `QualityEvaluator` and `StandardEvaluator` have no built-in
judge, because scores from two different judges are not comparable and a hosted
model can be retired. They use the first model they find in this order:

1. the model you pass to the call (`model`, or `model_override` for
   `QualityEvaluator`);
2. the definition's `model_id` (`QualityEvaluator` only);
3. the client's `default_model`, which you set with
   `create_llm_client(model="ollama:llama3.2")`.

When none of them names a model, the call raises `ValueError` before it sends
anything.

### `StandardEvaluator`

`StandardScore` has 12 fields, which include the per-dimension `scores` (0-10),
the `overall_score` (a plain mean), `grade`, and `passed`. It also records up to
5 `improvements`, deduplicated in insertion order, and a `confidence` value that
is the median judge confidence.

`score_prompt()` handles input as follows:

- **Truncation.** Input over 18,000 characters keeps the first 16,000 and the
  last 1,000, joined by a truncation marker.
- **Judge calls.** It calls the judge `runs` times, keeps parseable JSON
  replies, and takes the median per dimension.
- **Grade.** A at 90% of 10 or more, B at 80%, C at 70%, D at 60%, F below.
  `passed` means `overall_score >= 7.0`.

The judge prompt asks for only a JSON object. If the reply wraps it in a Markdown
code fence or adds text around it, the parser still extracts the object. The
expected response schema is in [Judges](evaluation/judge.md).

---

## Runners

The `BatchRunner`, `StreamingRunner`, and `AsyncStreamingRunner` classes are
defined in `runners/`, and [Runners](evaluation/runners.md) describes how to use
them. The following behavior is easy to miss:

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
  where `agentic-runtime-tools` is not on `sys.path`.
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

`Scorer` requires only `criteria[].name`, while the other fields are advisory or
are read by specific evaluators. The shipped rubrics are in
`agentic_v2_eval/rubrics/`, and [Rubrics](evaluation/rubrics.md) describes them.

---

## Known limitations

1. **`safe_mode` is text scanning, not syscall interception.** Obfuscated code
   can bypass it, so use Docker for stronger isolation.
2. **`PatternEvaluator` and `StandardEvaluator` default to one judge run.** More
   runs can reduce the effect of one unusual reply but raise cost. Repeated calls
   do not establish that the judge is valid.
3. **A failed judge call is handled differently by each evaluator.**
   `QualityEvaluator.evaluate()` logs the exception and raises it again.
   `LLMEvaluator` returns a `0.0` score with an `error` field. `PatternEvaluator`
   and `StandardEvaluator` report the failed run with `print()` and skip it. A
   reply with no usable choice label still scores `0.0` in `QualityEvaluator`, so
   it looks the same as the lowest rating.
4. **A `gh:` judge still passes the model check but cannot answer.** GitHub Models
   was retired upstream, so an explicit `gh:` model id fails at the network (see
   [Configuration](configuration.md#model-providers)). Name a model from another
   provider.
5. **Dataset loading needs `agentic-runtime-tools` installed and importable.** The
   lazy import defers the failure to first use, so call `list_benchmarks()` early
   in setup to check.
