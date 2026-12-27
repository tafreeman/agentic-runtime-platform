---
title: Runtime evaluation gates
description: Understand runtime scores, criterion floors, hard gates, and pass thresholds.
tags:
  - evaluation
---

# Runtime evaluation gates

Runtime evaluation turns a completed workflow result into a score, a letter
grade and a pass or fail decision, so you can gate a release on floors and hard
gates as well as the score. It is separate from the `agentic-v2-eval` CLI, which
scores numeric JSON values with a package rubric.

The scoring rules on this page come from
`agentic-workflows-v2/agentic_v2/scoring/evaluation_scoring.py`, so check that
file when a result does not match what you expected.

## When evaluation runs

The server evaluates a workflow run when you start it with dataset-backed
evaluation settings, and it rescores a saved run when you call
`POST /api/runs/{filename}/evaluate`. Either way the result is stored in the run
record under `extra.evaluation`, which you can read back with this route:

```text
GET /api/runs/{filename}/evaluation
```

## Decision order

The runtime works through these steps in order, so a criterion floor or a hard
gate applied near the end can override the grade that the weighted score
produced:

1. Resolve the rubric ID, weights, criteria and scoring profile.
2. Calculate objective criterion scores from the workflow result and expected
   data.
3. Calculate advisory similarity and efficiency signals.
4. Call the runtime `LLMJudge`, when one is configured.
5. Combine the available layers into a weighted score from 0 to 100.
6. Assign a letter grade.
7. Apply criterion floors.
8. Apply hard gates and the pass threshold.

The pass threshold comes from `evaluation.scoring.pass_threshold` on the same
0 to 100 scale, and the runtime uses `70.0` when that setting is missing or
cannot be read as a number.

## Hard gates

| Gate | Pass condition |
| --- | --- |
| `required_outputs_present` | Every required workflow output resolves to a usable value |
| `overall_status_success` | The workflow result status is `SUCCESS` |
| `no_critical_step_failures` | No step result has status `FAILED` |
| `release_build_verified` | No release-build step failed or reported a false `ready_for_release` value |
| `schema_contract_valid` | The evaluation payload has the required fields and types |
| `dataset_workflow_compatible` | The selected sample provides inputs compatible with the workflow |
| `integrity_clean` | No integrity step failed, and no integrity output reports a `suspect` or `exploit` severity, a false `integrity_clean` value or any flags |

Hard-gate enforcement is on by default (`enforce_hard_gates=True`), and while
it is on any failed hard gate sets the grade to `F` and makes `passed` false,
whatever the weighted score.

A release-build step is one whose name starts with `build_verify_release` or
`release_build_verify`. An integrity step is one whose name starts with
`integrity_check` or `tier0_integrity`, or whose output holds
`integrity_clean`, `integrity_severity` or `integrity_report`, and the runtime
also checks the workflow's final output for those integrity fields. Both gates
pass when a workflow has no such step, so workflows written before these gates
existed are not affected.

## Criterion floors

A workflow criterion may declare a `critical_floor`, which is the lowest
normalized score from 0 to 1 that the criterion can have before it blocks a
pass:

```yaml
evaluation:
  rubric_id: code_review_v1
  criteria:
    - name: correctness_rubric
      definition: Required behavior is correct.
      weight: 0.50
      critical_floor: 0.70
      formula_id: zero_one
```

A criterion score below its floor is listed in `floor_violations`, which stops the
evaluation from passing and lowers a grade of `A`, `B` or `C` to `D`. That way a strong
weighted total cannot hide a failure in one criterion that the workflow treats as
required. The runtime also applies two floors that you do not declare, which are
0.70 for `correctness` or `correctness_rubric`, and 0.80 for the first of
`safety_validation`, `validation`, `safety` or `code_quality` that the rubric scores.

## Rubric resolution

Weights are resolved from lowest to highest priority, so a source later in this
list overrides the same criterion's weight from an earlier one. A named scoring
profile replaces the whole weight set rather than single criteria. The order is:

1. `evaluation.scoring.weights` in the runtime evaluation configuration
2. the workflow's named scoring profile
3. `weight` on each inline workflow criterion
4. the workflow's explicit `evaluation.weights` mapping

If a workflow declares criteria, inherited weights for criteria it does not
declare are removed. The resolved weights must be positive and sum to `1.0`
within `0.01`, and the runtime raises an error instead of scoring when they do
not.

The built-in fallback weights are:

| Criterion | Weight |
| --- | ---: |
| `correctness` | 0.50 |
| `code_quality` | 0.25 |
| `efficiency` | 0.15 |
| `documentation` | 0.10 |

Do not compare results from different rubric versions, weight sets or
efficiency SLO (service-level objective) bands as though they used the same
scale, because each of those changes what a given score means.

## Optional judge

The judge is optional by default, so environments without model keys can
still score runs. If the judge is absent or fails, the evaluation continues on
the objective and advisory layers and the payload records `judge_skipped`,
`judge_skip_reason` and `judge_skip_code`.

Set this configuration when evaluation must fail rather than continue without
a judge:

```yaml
evaluation:
  scoring:
    judge_required: true
```

With `judge_required: true`, an unavailable or failed judge raises
`JudgeRequiredError`, and what the server does next depends on where the
evaluation ran. On a live run it keeps the run record, so a completed workflow
does not drop out of run history over a scoring policy, and it reports the
error on the run's event stream. On `POST /api/runs/{filename}/evaluate` it
returns HTTP 422 instead.

See [model-backed judges](judge.md) for calibration and interpretation.

## Pass logic

With hard-gate enforcement enabled:

```text
passed =
  weighted_score >= pass_threshold
  and no criterion floor violations
  and all hard gates passed
```

Disabling hard-gate enforcement removes only the final hard-gate condition, so
criterion floors and the score threshold still decide `passed`.

## Result fields

The evaluation payload includes these fields:

- rubric ID and version
- criterion scores and weights
- objective, advisory and judge layer details
- weighted score and overall score
- grade and whether it was capped
- pass threshold and final `passed` value
- hard-gate results and failures
- criterion floor violations
- judge metadata, or the reason the judge was skipped

Build automation on these structured fields, not on display text.

## Release use

Before you use an evaluation as a release gate, work through these steps, so
that a pass means the same thing from one release to the next:

1. Fix the workflow, dataset, rubric, provider, judge prompt, and model
   versions.
2. Validate the threshold against representative accepted and rejected cases.
3. Exercise every hard-gate failure.
4. Make judge failure policy explicit.
5. Store the full payload, not only the final score.
6. Require human review for high-impact decisions.

For simple numeric file scoring in CI, use the evaluation package's
`--fail-under` option instead, which exits with code 2 when the average
weighted score falls below the value you pass:

```powershell
agentic-v2-eval evaluate .\results.json --fail-under 0.80
```
