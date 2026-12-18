import type {
  DAGResponse,
  RunDetail,
  StepResult,
  StepStatus,
} from "../../../api/types";

export type EvalTone = "pass" | "review" | "fail";

/** Step states for the DAG, built from a finished run's recorded steps. */
export function buildStepStates(runSteps: StepResult[]) {
  return new Map(
    runSteps.map((s) => [
      s.step_name,
      {
        // status on the wire is `string`; cast to the known enum union.
        status: s.status as StepStatus,
        // duration_ms can be null for incomplete steps; coerce to undefined.
        durationMs: s.duration_ms ?? undefined,
        modelUsed: s.model_used ?? undefined,
        tokensUsed: s.tokens_used ?? undefined,
        modelInferred: s.metadata?.model_inferred === true,
      },
    ])
  );
}

/** An edge counts once its source succeeded and its target has started. */
export function recordedEdgeCounts(
  dag: DAGResponse | undefined,
  runSteps: StepResult[]
): Map<string, number> {
  const counts = new Map<string, number>();
  if (!dag) return counts;
  for (const edge of dag.edges) {
    const source = runSteps.find((s) => s.step_name === edge.source);
    const target = runSteps.find((s) => s.step_name === edge.target);
    if (!source || !target) continue;
    if (source.status !== "success") continue;
    if (target.status === "pending") continue;

    counts.set(`${edge.source}->${edge.target}`, 1);
  }
  return counts;
}

/**
 * Step success as a 0-100 percentage. A rate over zero recorded steps (or a
 * missing/NaN rate) has no underlying data: null, not a fabricated 0.
 */
export function successPercentOf(run: RunDetail): number | null {
  const hasSuccessRate =
    typeof run.success_rate === "number" &&
    Number.isFinite(run.success_rate) &&
    (run.step_count ?? 0) > 0;
  if (!hasSuccessRate) return null;
  return run.success_rate <= 1 ? run.success_rate * 100 : run.success_rate;
}

export interface ReplayState {
  blocked: boolean;
  title: string;
  /** Visible reason whenever replay is unavailable; API down wins. */
  disabledReason: string | undefined;
}

/**
 * Replay is only offered when it can succeed: older run logs captured no
 * `inputs`, and replaying those against a workflow with required inputs fails
 * server-side validation after the fact. The DAG response carries the
 * declared input schema, so block the doomed case up front. When the DAG
 * hasn't loaded, stay enabled — the server still validates.
 */
export function replayStateOf(
  run: RunDetail,
  dag: DAGResponse | undefined,
  apiDown: boolean,
  apiDownReason: string | undefined
): ReplayState {
  const capturedInputs = (run.inputs ?? {}) as Record<string, unknown>;
  const missingRequiredInputs = (dag?.inputs ?? [])
    .filter(
      (input) =>
        input.required && input.default == null && !(input.name in capturedInputs)
    )
    .map((input) => input.name);
  const blocked = missingRequiredInputs.length > 0;
  const blockedReason = blocked
    ? `run log has no captured value for required input${
        missingRequiredInputs.length > 1 ? "s" : ""
      }: ${missingRequiredInputs.join(", ")}`
    : undefined;
  const title =
    blockedReason ?? "Start a new run with this run's captured inputs";
  let disabledReason: string | undefined;
  if (apiDown) disabledReason = apiDownReason;
  else if (blockedReason) {
    disabledReason = `Replay unavailable: ${blockedReason}.`;
  }
  return { blocked, title, disabledReason };
}

/** Evaluation score normalised to 0..1, or null when not scored. */
export function evalPctOf(weightedScore: number | undefined): number | null {
  return weightedScore === undefined
    ? null
    : Math.max(0, Math.min(1, weightedScore / 100));
}

/** Choose the evaluation tone from a normalized 0..1 score. */
export function evalToneFor(evalPct: number | null): EvalTone {
  if (evalPct !== null && evalPct > 0.75) return "pass";
  if (evalPct !== null && evalPct > 0.5) return "review";
  return "fail";
}
