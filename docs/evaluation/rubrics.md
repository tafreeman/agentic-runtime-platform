---
title: Rubrics
description: Load bundled rubrics and calculate weighted scores.
tags:
  - evaluation
---

# Rubrics

A scoring rubric names the values that you expect in an evaluation result and
assigns a relative weight to each one. `Scorer` normalizes every supplied value
to the range `0.0`–`1.0`, applies the configured weights, and returns a
weighted aggregate score for the whole result.

Rubric names and result keys are case-sensitive, so spell them exactly as the
rubric defines them.

## Bundled files

The evaluation package ships with the following YAML configuration files:

| Rubric | Contents | Used by |
| --- | --- | --- |
| `default` | `Accuracy`, `Completeness`, `Efficiency` | `Scorer` and the CLI default |
| `agent` | Six agent-output criteria | `Scorer` |
| `code` | Five code-output criteria | `Scorer` |
| `coding_standards` | Eight repository coding-standard criteria | `Scorer` |
| `pattern` | Six pattern-execution criteria and hard-gate metadata | `Scorer` or custom gates |
| `quality` | Prompt templates for five quality definitions | `QualityEvaluator` |
| `prompt_standard` | Prompt template for five-dimension prompt review | `StandardEvaluator` |
| `prompt_pattern` | Prompt templates and rules for named agentic patterns | `PatternEvaluator` |

You can pass a file directly to `Scorer` only if it defines a `criteria` list.
The `quality`, `prompt_standard`, and `prompt_pattern` files instead provide
configuration for evaluators that call a language model.

You can also list the available rubric files and load one of them
programmatically at runtime:

```python
from agentic_v2_eval.rubrics import list_rubrics, load_rubric

print(list_rubrics())
rubric = load_rubric("agent")
```

## Scoring

```python
from agentic_v2_eval import Scorer
from agentic_v2_eval.rubrics import load_rubric

scorer = Scorer(load_rubric("default"))
result = scorer.score(
    {
        "Accuracy": 0.90,
        "Completeness": 0.80,
        "Efficiency": 0.75,
    }
)

print(result.weighted_score)
print(result.total_score)
print(result.criterion_scores)
print(result.missing_criteria)
```

The returned result object exposes the following fields:

| Field | Meaning |
| --- | --- |
| `weighted_score` | Weighted aggregate across all rubric criteria |
| `total_score` | Unweighted mean across all rubric criteria |
| `criterion_scores` | Supplied values after clamping |
| `missing_criteria` | Rubric criteria absent from the result |

A missing criterion receives no points, but its weight remains in the
denominator, which lowers both of the aggregate scores.

## Normalization

Normalization converts raw measurements on different numerical ranges into
comparable values. Each criterion may define:

```yaml
- name: Correctness
  description: The result satisfies the stated requirements.
  weight: 0.7
  min_value: 0
  max_value: 10
```

`Scorer`:

1. converts the supplied value to `float`;
2. clamps it to the configured range;
3. normalizes it with
   `(value - min_value) / (max_value - min_value)`; and
4. applies the criterion weight.

If you omit `min_value` and `max_value`, they default to `0.0` and `1.0`
respectively.

The scorer divides the weighted total by the sum of the configured weights.
Your weights therefore do not need to sum to `1.0`, although normalized weights
are easier to review.

## Thresholds

Several of the bundled scoring rubrics also include descriptive `thresholds`
metadata, as shown in the following configuration example:

```yaml
thresholds:
  pass: 0.70
  excellent: 0.90
  warning: 0.50
```

`Scorer.score()` does not apply these thresholds automatically. Your calling
code must compare `weighted_score` with the intended threshold, or you can use
the explicit `--fail-under` option of the command-line interface.

```powershell
agentic-v2-eval evaluate .\results.json --fail-under 0.80
```

The command exits with status code `2` when the average weighted score is below
the requested threshold, so an automated pipeline can detect the failure.

## Custom rubric

```yaml
name: Release review
version: "1.0"
criteria:
  - name: Correctness
    description: Required behavior is present and tested.
    weight: 0.6
    min_value: 0
    max_value: 1

  - name: Safety
    description: Required security and failure controls are present.
    weight: 0.4
    min_value: 0
    max_value: 1
```

Once you have saved the file, you can load your custom rubric from Python:

```python
from agentic_v2_eval import Scorer

scorer = Scorer("release-rubric.yaml")
```

Alternatively, you can supply the same rubric file from the command line:

```powershell
agentic-v2-eval evaluate .\results.json `
  --rubric .\release-rubric.yaml `
  --output .\scored.json
```

Before you rely on a rubric as a release gate, complete these checks:

- define how each raw value is produced;
- keep criterion names identical across producers and the rubric;
- test missing, invalid, minimum, and maximum values;
- choose a threshold from representative data rather than intuition; and
- store the rubric revision with the evaluation result.
