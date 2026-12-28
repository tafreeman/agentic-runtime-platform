---
title: Model-backed judges
description: Configure, run, and interpret the runtime and evaluation-package judges.
tags:
  - evaluation
---

# Model-backed judges

A model-backed judge asks one model to score another model's output, which
makes review cheaper and easier to repeat than scoring every result by hand. A
judge's score is still a model's opinion rather than ground truth, so read it
alongside the objective checks described in [runtime evaluation gates](gating.md).

The repository contains two separate judge systems, one inside the runtime and
one in the evaluation package:

| System | Location | Purpose |
| --- | --- | --- |
| Runtime `LLMJudge` | `agentic_v2/scoring/judge.py` | Score a workflow result against anchored criteria |
| Evaluation-package evaluators | `agentic_v2_eval/evaluators/` | Score choices, quality dimensions, prompts, and named reasoning patterns |

The `agentic-v2-eval evaluate` CLI does not call either of them, because that
command only applies a numeric YAML rubric to values already in a JSON file.

## Runtime judge

`LLMJudge` takes a candidate output, an optional expected output, one or more
criteria with names, definitions and anchors from 1 to 5, and an optional
second candidate for an order-consistency check.

It needs a configured runtime model client or an injected `response_provider`,
which is a callable that returns the judge's reply and lets you test without a
provider, as the example below does. When you pass no `model`, it uses the
`judge_default` entry in the model registry, which is `nvidia:z-ai/glm-5.3-flash`
today. Temperature defaults to `0.1` and is clamped to the range `0.0` to
`0.1`, and `max_tokens` defaults to `1200`.

```python
from agentic_v2.scoring.judge import LLMJudge

def fixed_response(**_):
    return {
        "criteria": [
            {
                "name": "correctness",
                "score": 4,
                "evidence": "The required behavior is present.",
            }
        ]
    }

judge = LLMJudge(
    model="test:fixed",
    model_version="fixed-1",
    response_provider=fixed_response,
)

result = judge.evaluate(
    candidate_output="The implementation returns a sorted copy.",
    expected_output="Return a sorted copy without changing the input.",
    criteria=[
        {
            "name": "correctness",
            "definition": "Does the output meet the requirement?",
            "scale": {
                "1": "Does not meet it",
                "3": "Partly meets it",
                "5": "Fully meets it",
            },
        }
    ],
)

print(result.normalized_score)
```

The judge works through these steps on every call, and a reply that fails
step 3 raises `ValueError` instead of returning a partial score:

1. Shuffle criterion order from a seed to reduce position bias. Unless you
   pass `seed`, it is built from the candidate, the expected output and the
   prompt version, so the same input gets the same order.
2. Request strict JSON.
3. Reject a reply that leaves out a criterion, gives a score outside 1 to 5, or
   has a result without a name, a numeric score or an evidence string.
4. Map scores from 1 to 5 onto `0.0` to `1.0`.
5. Return the mean of those scores.

When you supply `pairwise_reference_output`, the judge scores both presentation
orders and checks the second reply by the same rules in step 3. It then reports
each criterion whose raw scores differ by more than 1 point, a limit that is
fixed in the code rather than configurable. The check shows whether the order of
presentation changed the score, but it does not show that either candidate is
correct.

The result records the judge model, model version, prompt version,
temperature, criterion evidence and pairwise consistency fields, so you can
tell later which judge setup produced a given score.

## Evaluation-package judges

Every evaluation-package judge receives an injected client that implements
`generate_text(...)`, so provider setup and credentials stay in your code and
outside the package.

### `LLMEvaluator`

`LLMEvaluator` sends your prompt to the judge model and maps its reply to one of
the choices you define, each of which pairs a label with a score:

```python
from agentic_v2_eval.evaluators import (
    LLMEvaluator,
    STANDARD_CHOICES,
)

class FixedClient:
    def generate_text(self, **_):
        return "4"

evaluator = LLMEvaluator(
    model_id="test:fixed",
    system_prompt="Score the response from 1 to 5.",
    prompt_template="Response:\n{{completion}}\n\nScore:",
    choices=STANDARD_CHOICES,
    llm_client=FixedClient(),
    seed=0,
)

result = evaluator.evaluate("A complete response")
print(result["score"])  # 0.75
```

The built-in choices map `1`, `2`, `3`, `4` and `5` to `0.0`, `0.25`, `0.5`,
`0.75` and `1.0`. Matching first looks for a final line that is exactly a
label. Failing that, it searches the last line and then the last three lines
for labels as whole words, ignores a scale such as "/5" or "out of 10", and
accepts a label only when exactly one appears. So a reply such as "5 out of 10"
matches `5`, and a reply that names two labels matches none. Write prompts that
ask for only the label on the final line, so the reply is never ambiguous.
When no label matches, or the call fails, the score is `0.0`, the same score as
a reply of `1`, so check the `label` and `details` fields to tell them apart.

### `QualityEvaluator`

`QualityEvaluator` loads five definitions from `quality.yaml`:

- `COHERENCE`
- `FLUENCY`
- `RELEVANCE`
- `GROUNDEDNESS`
- `SIMILARITY`

Call `evaluate(definition, inputs, output, model_override=None)`, which returns
one float between `0.0` and `1.0`. A reply with no matching label returns
`0.0`, but a failed provider call raises its exception, so catch it if you score
many outputs. The built-in definitions name no judge, so pass `model_override`
or set `default_model` on the client, and a call with neither raises
`ValueError`.

### `StandardEvaluator`

`StandardEvaluator.score_prompt()` rates a prompt's clarity, effectiveness,
structure, specificity and completeness, and it returns a `StandardScore` on a
scale from 0 to 10.

```python
from agentic_v2_eval import StandardEvaluator

evaluator = StandardEvaluator(llm_client)  # any client with generate_text()
score = evaluator.score_prompt(
    prompt_name="reviewer",
    prompt_content=prompt_text,
    model="ollama:llama3",
    runs=1,
    temperature=0.1,
)
```

Pass `model`, or set `default_model` on the client, because there is no built-in
judge and a call with neither raises `ValueError`. The default is one run, and
when `runs` is greater than one the evaluator takes the median for each
dimension to reduce variance between runs.

### `PatternEvaluator`

`PatternEvaluator.score_pattern()` checks one of the patterns defined in
`prompt_pattern.yaml`: `react`, `cove`, `reflexion`, or `rag`.

It returns a `PatternScore` with universal scores, pattern-specific scores,
hard-gate results, parse success counts and judge metadata. The default is one
run, and the judge model is chosen the same way as for `StandardEvaluator`.

## Using judge scores responsibly

- Keep the judge prompt and model version with the result.
- Calibrate against human-scored examples from the intended domain.
- Use more than one run when score variance matters.
- Test position, verbosity and style bias.
- Treat parse failures and provider failures separately from low-quality
  answers.
- Do not use a judge score as the only approval for a high-impact action.
- Do not claim the judge exposes or audits a model's private reasoning.

The runtime server exposes recorded evaluation data at
`GET /api/runs/{filename}/evaluation`, and [production gating](gating.md)
explains how runtime scores become pass or fail decisions.
