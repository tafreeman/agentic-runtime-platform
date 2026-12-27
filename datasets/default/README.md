# Default golden evaluation dataset

This directory contains committed workflow results used by the deterministic
evaluation gate, a check that fails when a saved result scores below its threshold:

```powershell
$env:AGENTIC_NO_LLM = "1"
python scripts/eval_gate.py `
  --cases datasets/default/golden_cases.json `
  --threshold 0.80
```

The command scores with the runtime's `CriterionScorer`
(`agentic_v2/scoring/criterion_aggregation.py`), but it does not call a
model or rerun the workflow engine, because it scores stable fields in the saved JSON.

## Contents

| File | Purpose |
| --- | --- |
| `golden_cases.json` | Case IDs, workflow names, rubric names, expected steps, live-test inputs, file paths, and thresholds. |
| `code_review_output.json` | Five-step `code_review` result captured with `AGENTIC_NO_LLM=1`. |
| `bug_resolution_output.json` | Five-step `bug_resolution` result captured with `resolution_depth="standard"`. |
| `consensus_review_output.json` | One read of the code, three parallel reviews, a deterministic vote, and a conditional summary. |
| `fullstack_generation_output.json` | Eight-step full-stack generation result, including review and conditional rework. |

The dataset covers four production workflow definitions, so
`app_improvement_review`, `conditional_branching`, `iterative_review` and
`plan_tribunal` are not represented.

## What the gate scores

`scripts/eval_gate.py` derives five values from each saved result:

| Criterion | Weight | Derivation |
| --- | ---: | --- |
| Correctness | 0.30 | `success_rate / 100` |
| Completeness | 0.20 | Fraction of expected steps with `status == "success"` |
| Code Quality | 0.20 | Fraction of required `code_metrics` keys on a step named `parse_code` |
| Efficiency | 0.15 | Full credit when `total_retries == 0` |
| Security | 0.15 | Full credit when no step has a non-empty `error_type` |

The values are passed to the packaged `code` rubric. The gate fails when:

- a case or golden file cannot be loaded;
- a rubric criterion is missing; or
- the weighted score is below the effective threshold.

The effective threshold is the larger of the command-line threshold and the
case's own threshold, so a case cannot lower the bar set on the command line.

## Known scoring limitation

The Code Quality derivation looks only for a step named `parse_code`.
`code_review` has that step but the other three workflows do not, so those cases
receive `0.0` for Code Quality even when an equivalent step emits valid metrics.

This limits their maximum score to `0.80`, which is also their committed
threshold, so they have no room to lose a point anywhere else. Do not lower
thresholds to hide a regression. Changing the derivation requires reviewing every
existing case because it changes the baseline.

Code Quality checks the presence of metric keys, not their numeric values, so it
detects a result-schema regression but does not measure the quality of the input
program.

## Relationship to workflow regression tests

The deterministic gate scores saved results and does not verify that the
current engine can reproduce them. `agentic-workflows-v2/tests/test_golden_workflow.py`
covers the engine path for `code_review`, so keep both checks:

- the workflow test detects engine-output drift;
- the evaluation gate detects scoring and dataset drift.

## Server-side use

The FastAPI dataset loader also reads `golden_output_path`, but for a different
purpose:

- it resolves the path relative to the dataset manifest;
- it rejects absolute paths and paths outside an allowed dataset root;
- it extracts and null-strips the golden's `final_output`;
- it stores that value as `golden_output_text` for token-overlap scoring; and
- it records a metadata error instead of failing the whole dataset when the
  golden cannot be read.

The server and `eval_gate.py` do not apply the same transformation, so a case may
pass the deterministic gate while server-side golden loading is degraded.
Tests for both consumers are required when changing this format.

## Updating a golden

Do not hand-edit a saved result. Regenerate it from a real run instead, so the file
still shows what the engine produced:

1. Run the named workflow on the native engine with `AGENTIC_NO_LLM=1`.
2. Use the same inputs recorded in `golden_cases.json`.
3. Remove volatile fields:
   `start_time`, `end_time`, `workflow_id`, `total_duration_ms`, and
   per-step `duration_ms`.
4. Save the normalized result over the matching `*_output.json` file.
5. For `code_review`, update
   `agentic-workflows-v2/tests/golden/code_review_output.json` through its
   documented `--update-golden` test flow first, then copy that result here.
6. Run the deterministic gate.
7. Run the workflow golden test.
8. Review the JSON diff. Explain every changed step, status, output, or score
   in the pull request.

Change `expected_criteria` or a threshold only when intended behavior changed
and the new value has independent review.

## Live gate

`scripts/eval_gate.py --live` reruns cases through the native adapter and scores
the results. It is separate from the key-free committed-golden gate, which is a
scorer regression gate: it checks the scoring path, not model output. `--live`
needs a configured provider credential (`OLLAMA_API_KEY` counts). A run whose
steps return the `llm_unavailable` placeholder fails its case, because the
structural score cannot tell a placeholder from a real reply. `--require-live`
turns a skipped run (no key, or `AGENTIC_NO_LLM` set) into a failure; the
nightly CI run uses it. The CI schedule and trigger rules are defined in
`.github/workflows/eval-package-ci.yml`.

The structural score alone let a run pass with steps that "succeeded" and
returned nothing, so `--live` also checks what the steps produced. A case
fails when an expected step in the median run leaves a declared output empty,
or generates a `.py` file that does not compile or a `.json` file that does
not parse. Outputs a step's `output_contracts` mark `required: false` are not
counted. Each case also lists, pass or fail, tool calls the approval gate
denied, tool loops that hit their round limit, and answers cut off at
`max_tokens`. In CI the same list goes to the job summary.

More fullstack cases live in `../fullstack/`.

The committed results here were captured under `AGENTIC_NO_LLM=1`, so
`code_review_output.json` holds placeholder agent output and fails by design when
replayed through `--live`.
