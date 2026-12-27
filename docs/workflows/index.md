---
title: Workflow reference
description: Each workflow definition shipped with Agentic Runtime Platform, with its pattern, steps, agents, inputs, outputs and a link to the source YAML.
tags:
  - workflow
---

# Workflow reference

The runtime ships example workflows and two deterministic test fixtures, each a
runnable YAML file under
[`agentic-workflows-v2/agentic_v2/workflows/definitions/`](https://github.com/tafreeman/agentic-runtime-platform/tree/main/agentic-workflows-v2/agentic_v2/workflows/definitions).
Use them as working examples of the workflow features they demonstrate, and
use the [Workflow Authoring Guide](../WORKFLOW_AUTHORING.md) for the complete
syntax reference.

## At a glance

| Workflow | Pattern | Typical use case |
|----------|---------|------------------|
| [`app_improvement_review`](#app_improvement_review) | Evidence-based fan-out / challenge / decision | Score an existing app and compare incremental improvement with clean-sheet alternatives |
| [`code_review`](#code_review) | Fan-out / fan-in | Review one file from several angles and combine the results |
| [`bug_resolution`](#bug_resolution) | Sequential with verification | Parse → root cause → fix → regression check → write-up |
| [`fullstack_generation`](#fullstack_generation) | Parallel sub-DAG with rework | Generate API, frontend and migrations in parallel, then tests, review and one round of rework |
| [`iterative_review`](#iterative_review) | Bounded loop with rework gate | Review and rework until the review approves or `loop_max` is reached |
| [`conditional_branching`](#conditional_branching) | Conditional fan-out with assembly | Choose quick or thorough review steps from input values |
| [`consensus_review`](#consensus_review) | Ensemble with majority vote | Three independent reviewers vote; summarize only on agreement |
| [`plan_tribunal`](#plan_tribunal) | Persona judges, research, two votes | Five judges research proposed plans, vote on a first candidate, rule on it and synthesize a ranked report |
| [`test_deterministic`](#test_deterministic) | Tier-0 only (no model) | Smoke test for the executor with no provider |
| [`test_workflow`](#test_workflow) | Tier-0 only (no model) | Fixture for server and evaluation tests |

The Pattern column names the main control-flow shape of each workflow, and the
section for each workflow below lists the steps, agents, inputs and outputs
behind that shape.

## `app_improvement_review`

This workflow builds a shared, evidence-cited inventory of an existing
application, then runs six independent reviews in parallel: architecture,
product/UX, reliability/security, delivery/maintainability, performance/cost,
and a clean-sheet rethink. A challenge step removes unsupported claims and
preserves disagreements before the workflow calculates a weighted current-state
score, ranks changes, and produces a phased roadmap with success metrics and
kill criteria. The inventory and review steps use only read-only tools
(`file_read`, `file_list`, `search_files` and `code_analyze`), and you must set
`AGENTIC_FILE_BASE_DIR` to the directory you want reviewed, because the file
tools refuse every read without it and also refuse paths outside it.

Run it with the default `langchain` adapter. The native adapter has no
`file_list` tool, so there the review steps find files under `app_path` only by
searching their contents.

- **Pattern:** Evidence baseline → six-way fan-out → challenge → score → roadmap
- **Steps:** `inventory_app` → (`architecture_lens` ‖ `product_ux_lens` ‖
  `reliability_security_lens` ‖ `delivery_maintainability_lens` ‖
  `performance_cost_lens` ‖ `reinvention_lens`) → `challenge_analysis` →
  `score_and_prioritize` → `build_roadmap` → `assemble_report`
- **Agents:** `tier2_app_analyst`, `tier2_delivery_analyst`,
  `tier2_performance_analyst`, `tier2_planner`, `tier2_product_analyst`,
  `tier3_app_synthesizer`, `tier3_architect`, `tier3_challenger`,
  `tier3_product_strategist`, `tier3_reliability_reviewer`
- **Inputs:** `app_path`, plus optional context, goal, change appetite, and score weights
- **Outputs:** current state, scorecard, recommended direction, ranked changes,
  roadmap, rethink options, evidence gaps, and a complete decision report
- **Rubric:** `app_improvement_review_v1`
- **Use it for:** deciding whether to improve, restructure, or rethink an
  existing application before implementation begins

To review the repository you are in, save an input file like this one, with
`app_path` set to the current directory:

```json
{
  "app_path": ".",
  "app_context": "Internal app used by support engineers",
  "improvement_goal": "Reduce time-to-resolution without weakening controls",
  "change_appetite": "balanced"
}
```

```powershell
agentic validate app_improvement_review
$env:AGENTIC_FILE_BASE_DIR = (Get-Location).Path
agentic run app_improvement_review --input .\app-review-input.json --output .\app-review-result.json
```

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/app_improvement_review.yaml){ .md-button }

## `code_review`

A tier-0 parser reads the source file, and then a style check and a complexity
analysis run in parallel on the parsed code. A tier-2 reviewer combines both
results into one review, and a tier-2 summarizer writes the final summary
unless `review_depth` is `quick`, in which case the run ends at the review.

- **Pattern:** Fan-out / fan-in
- **Steps:** `parse_code` → (`style_check` ‖ `complexity_analysis`) → `review_code` → `generate_summary`
- **Agents:** `tier0_parser`, `tier1_analyzer`, `tier1_linter`, `tier2_reviewer`, `tier2_summarizer`
- **Inputs:** `code_file`, `review_depth` (default `standard`)
- **Outputs:** `review`, `summary` (optional)
- **Rubric:** `code_review_v1`
- **Use it for:** combining several reviews of one file into one report

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/code_review.yaml){ .md-button }

## `bug_resolution`

This workflow takes a defect from report to proposed fix. Triage parses the
code file's structure without calling a model, root-cause analysis matches the
bug report against it, and the fix step generates a code patch. The
regression-check step then reviews the fix for likely regressions, and the
verification step writes the human-readable report, but when `resolution_depth`
is `quick` the workflow skips both of those steps and stops at the fix.

- **Pattern:** Sequential with verification
- **Steps:** `triage` → `root_cause_analysis` → `generate_fix` → `regression_check` → `generate_verification`
- **Agents:** `tier0_parser`, `tier1_analyzer`, `tier2_reviewer`, `tier2_summarizer`
- **Inputs:** `bug_report`, `code_file`, `resolution_depth` (default `standard`)
- **Outputs:** `root_cause`, `fix`, `verification_report` (optional)
- **Rubric:** `bug_resolution_v1`
- **Use it for:** tracing a reported defect through diagnosis, a proposed fix,
  regression checks, and a final report

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/bug_resolution.yaml){ .md-button }

## `fullstack_generation`

After an architecture step, three generators run in parallel for the API,
frontend and migrations, and the integration tests are generated once the API
and frontend exist. A reviewer then checks all four outputs. Unless the review
returns `APPROVED`, a rework step fixes the findings and `apply_rework` merges
the changed files over the generated ones, keeping any file the rework left
out. If the rework changed any code, the merged code is reviewed once more.
The final assembly step packages the merged code, and the workflow's
`review_report` is the latest review.

- **Pattern:** Parallel sub-DAG with rework
- **Steps:** `design_architecture` → (`generate_api` ‖ `generate_frontend` ‖ `generate_migrations`) → `generate_integration_tests` → `review_code` → `developer_rework` → `apply_rework` → `re_review_code` → `assemble_feature`
- **Agents:** `tier0_overlay`, `tier1_assembler`, `tier1_generator`, `tier2_coder`, `tier2_tester`, `tier3_architect`, `tier3_reviewer`
- **Inputs:** `feature_spec`, `tech_stack`
- **Outputs:** `feature_package` (optional), `review_report`, `all_code`
- **Rubric:** `fullstack_generation_v1`
- **Use it for:** testing a full-stack generation flow with parallel work,
  review, rework, and packaging

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/fullstack_generation.yaml){ .md-button }

## `iterative_review`

This workflow demonstrates `loop_until:` and `loop_max:`, which together bound
a review-rework cycle so it cannot loop forever. The review step runs again
until it approves the work or reaches `max_review_rounds` (default 2), and an
`escalation_notice` step runs when the loop ends without approval.

- **Pattern:** Bounded loop with rework gate
- **Steps:** `design` → `implement` → `review_rework_loop` (looped) → `escalation_notice` → `package`
- **Agents:** `tier1_assembler`, `tier2_coder`, `tier3_architect`, `tier3_reviewer`
- **Inputs:** `feature_spec`, `max_review_rounds`
- **Outputs:** `final_package`, `review_history`
- **Use it for:** limiting review and rework to a known number of rounds

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/iterative_review.yaml){ .md-button }

## `conditional_branching`

This workflow demonstrates the `when:` condition. After parsing requirements,
it runs only `quick_review` when `review_depth` is `quick`, and otherwise runs
the deep analysis and security scan. A deployment-readiness step is added when
`target_env` is `production` and the depth is not `quick`, and the final step
combines the outputs from whichever branches ran.

- **Pattern:** Conditional fan-out with assembly
- **Steps:** `parse_requirements` → (`quick_review` | `deep_analysis` | `security_scan` | `deployment_readiness`)* → `assemble_report`
- **Agents:** `tier1_assembler`, `tier2_coder`, `tier3_architect`, `tier3_reviewer`
- **Inputs:** `feature_spec`, `review_depth` (default `thorough`), `target_env` (default `development`)
- **Outputs:** `analysis_report`
- **Use it for:** selecting steps from input values without maintaining
  several similar workflow files

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/conditional_branching.yaml){ .md-button }

## `consensus_review`

A tier-0 step reads the code, three tier-2 reviewers judge it in parallel, and a
deterministic tier-0 agent then selects the majority verdict without calling a model. The
final summary runs only when the vote meets the `min_agreement` threshold,
which defaults to `0.66`, so a split vote skips the summary.

- **Pattern:** Ensemble with majority vote
- **Steps:** `read_code` → (`reviewer_a` ‖ `reviewer_b` ‖ `reviewer_c`) → `vote` →
  `summarize` (gated on `meets_threshold`)
- **Agents:** `tier0_consensus`, `tier0_parser`, `tier2_reviewer`,
  `tier2_summarizer`
- **Inputs:** `code_file`, `min_agreement`
- **Outputs:** `verdict`, `agreement`, `summary` (optional)
- **Use it for:** requiring agreement from several independent reviews before
  producing a summary

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/consensus_review.yaml){ .md-button }

## `plan_tribunal`

Five persona judges (verification, concurrency, pragmatist, governance,
adversary) review proposed implementation plans. A `brief` step reads the plan
documents and emits a candidate slate plus a shared domain brief. Each judge
then researches the slate against the repo and the web and proposes
alternatives the plans missed. An `extend_slate` step merges equivalent
alternatives into shared `ALT-` ids, and each judge names a first candidate
from that extended slate. A tier-0 vote picks the panel's first candidate, and
when it meets `min_agreement`, every judge rules APPROVE, REVISE or REJECT on
that one candidate, a second tier-0 vote tallies the rulings, and a synthesis
step writes the ranked report with dissent. A split ruling is reported with
`approval_met` false, never as a decision.

- **Pattern:** Persona judges, research, two votes
- **Steps:** `brief` → `research_*` ×5 → `extend_slate` → `verdict_*` ×5 →
  `vote_pick` → `ratify_*` ×5 → `vote_stance` → `synthesis` (the last three
  gated on `meets_threshold`)
- **Agents:** `tier0_consensus`, `tier2_analyst`, `tier2_researcher`,
  `tier2_reviewer`, `tier3_synthesizer`
- **Inputs:** `plan_paths`, `grounding_paths`, `focus`, `min_agreement` (default `0.6`)
- **Outputs:** `first_candidate`, `agreement`, `approval` (optional),
  `approval_met` (optional), `report` (optional)
- **Models:** each role reads `TRIBUNAL_MODEL_<ROLE>` (`BRIEF`, `SYNTHESIS`,
  `VERIFICATION`, `CONCURRENCY`, `PRAGMATIST`, `GOVERNANCE`, `ADVERSARY`);
  an unset variable uses normal tier routing
- **Adapter:** run it with the default langchain adapter. The native adapter
  ignores `model_override` and lacks the `file_list` and `web_search` tools, so
  its research steps cannot search the web
- **Use it for:** a multi-perspective, evidence-backed ranking of competing
  plans before committing to one

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/plan_tribunal.yaml){ .md-button }

## `test_deterministic`

The smallest workflow has two tier-0 steps, where `step1` echoes `input_text`
and `step2` counts the characters in that result. Both agents run deterministic
Python handlers on the native and LangGraph engines, so the workflow never
calls a model and needs no provider credentials. The fixture exercises the
executor, contract validator and run recorder, and it is the workflow the
[Quick Start](../getting-started/quickstart.md) page asks you to run first.

- **Pattern:** Tier-0 only (no model)
- **Steps:** `step1` → `step2`
- **Agents:** `tier0_counter`, `tier0_process`
- **Inputs:** `input_text` (required)
- **Outputs:** `processed_text`, `step_count`
- **Use it for:** checking a fresh installation without provider credentials

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/test_deterministic.yaml){ .md-button }

## `test_workflow`

A test fixture with the same two tier-0 steps as `test_deterministic` (process,
then count), except that `input_text` is optional and defaults to an empty
string, so server and evaluation tests can run it with no inputs at all.

- **Pattern:** Tier-0 only (no model)
- **Steps:** `step1` → `step2`
- **Agents:** `tier0_counter`, `tier0_process`
- **Inputs:** `input_text` (optional, default `""`)
- **Outputs:** `processed_text`, `step_count`
- **Use it for:** server and evaluation tests that need no input or provider
  credentials

[View YAML →](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/workflows/definitions/test_workflow.yaml){ .md-button }

## What to read next

- [Workflow Authoring Guide](../WORKFLOW_AUTHORING.md) has the full grammar
  reference for steps, expressions, conditionals, loops and tools.
- [Pattern Catalog](../PATTERN_CATALOG.md) describes reusable agentic patterns
  with worked examples.
- [First Workflow](../getting-started/first-workflow.md) walks you through
  writing your own definition.
- [Architecture: Runtime](../architecture-runtime.md) explains what the
  executor does with these definitions at runtime.
