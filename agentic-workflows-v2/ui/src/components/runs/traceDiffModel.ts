import type { RunDetail, StepResult } from "../../api/types";
import { formatJsonForDiff } from "../../lib/lineDiff";

export type StepPresence = "both" | "only_a" | "only_b";

export interface AlignedStepDiff {
  readonly key: string;
  readonly stepName: string;
  readonly stepA: StepResult | null;
  readonly stepB: StepResult | null;
  readonly presence: StepPresence;
  readonly statusChanged: boolean;
  readonly modelChanged: boolean;
  readonly tierChanged: boolean;
  readonly durationDeltaMs: number | null;
  readonly tokensDelta: number | null;
  readonly inputChanged: boolean;
  readonly outputChanged: boolean;
  readonly errorChanged: boolean;
  readonly hasChanges: boolean;
  readonly isForkPoint: boolean;
}

export interface RunTraceSummaryDiff {
  readonly statusA: string;
  readonly statusB: string;
  readonly durationMsA: number | null;
  readonly durationMsB: number | null;
  readonly durationDeltaMs: number | null;
  readonly tokensA: number | null;
  readonly tokensB: number | null;
  readonly tokensDelta: number | null;
  readonly stepCountA: number;
  readonly stepCountB: number;
  readonly failedStepCountA: number;
  readonly failedStepCountB: number;
  readonly changedStepCount: number;
}

export interface ForkRelation {
  readonly roleA: string | null;
  readonly roleB: string | null;
  readonly forkStep: string | null;
}

export interface RunTraceDiff {
  readonly summary: RunTraceSummaryDiff;
  readonly forkRelation: ForkRelation;
  readonly steps: readonly AlignedStepDiff[];
}

function normalizeRunIdentifier(id: string | null | undefined): string | null {
  if (!id) return null;
  const trimmed = id.trim();
  if (!trimmed) return null;
  return trimmed.endsWith(".json") ? trimmed.slice(0, -5) : trimmed;
}

function parentRefOf(run: RunDetail): string | null {
  const fromRun =
    typeof run.extra?.forked_from_run === "string"
      ? run.extra.forked_from_run
      : null;
  const parentId =
    typeof run.extra?.parent_run_id === "string"
      ? run.extra.parent_run_id
      : null;
  return fromRun || parentId || null;
}

function forkStepOf(run: RunDetail): string | null {
  return typeof run.extra?.forked_from_step === "string" &&
    run.extra.forked_from_step.trim()
    ? run.extra.forked_from_step.trim()
    : null;
}

function sumTokens(steps: readonly StepResult[]): number | null {
  let hasAny = false;
  let total = 0;
  for (const step of steps) {
    if (typeof step.tokens_used === "number" && Number.isFinite(step.tokens_used)) {
      hasAny = true;
      total += step.tokens_used;
    }
  }
  return hasAny ? total : null;
}

function sumDuration(run: RunDetail): number | null {
  if (typeof run.total_duration_ms === "number" && Number.isFinite(run.total_duration_ms)) {
    return run.total_duration_ms;
  }
  let hasAny = false;
  let total = 0;
  for (const step of run.steps ?? []) {
    if (typeof step.duration_ms === "number" && Number.isFinite(step.duration_ms)) {
      hasAny = true;
      total += step.duration_ms;
    }
  }
  return hasAny ? total : null;
}

function countFailedSteps(run: RunDetail): number {
  if (typeof run.failed_step_count === "number" && Number.isFinite(run.failed_step_count)) {
    return run.failed_step_count;
  }
  return (run.steps ?? []).filter((s) => s.status === "failed").length;
}

/** Detect whether Run A and Run B have a direct parent/fork lineage relationship. */
export function detectForkRelation(runA: RunDetail, runB: RunDetail): ForkRelation {
  const idA = normalizeRunIdentifier(runA.run_id);
  const idB = normalizeRunIdentifier(runB.run_id);
  const parentOfB = normalizeRunIdentifier(parentRefOf(runB));
  const parentOfA = normalizeRunIdentifier(parentRefOf(runA));

  if (idA && parentOfB && idA === parentOfB) {
    const forkStep = forkStepOf(runB);
    return {
      roleA: "parent",
      roleB: forkStep ? `fork at ${forkStep}` : "fork",
      forkStep,
    };
  }
  if (idB && parentOfA && idB === parentOfA) {
    const forkStep = forkStepOf(runA);
    return {
      roleA: forkStep ? `fork at ${forkStep}` : "fork",
      roleB: "parent",
      forkStep,
    };
  }
  return { roleA: null, roleB: null, forkStep: null };
}

/** Align steps from Run A and Run B by `step_name` (and occurrence index if repeated). */
function alignSteps(
  stepsA: readonly StepResult[],
  stepsB: readonly StepResult[],
  forkStep: string | null
): AlignedStepDiff[] {
  const indexedA: Array<{ key: string; step: StepResult }> = [];
  const countA = new Map<string, number>();
  for (const step of stepsA) {
    const occ = countA.get(step.step_name) ?? 0;
    countA.set(step.step_name, occ + 1);
    const key = occ === 0 ? step.step_name : `${step.step_name}#${occ + 1}`;
    indexedA.push({ key, step });
  }

  const mapB = new Map<string, StepResult>();
  const orderB: Array<{ key: string; step: StepResult }> = [];
  const countB = new Map<string, number>();
  for (const step of stepsB) {
    const occ = countB.get(step.step_name) ?? 0;
    countB.set(step.step_name, occ + 1);
    const key = occ === 0 ? step.step_name : `${step.step_name}#${occ + 1}`;
    mapB.set(key, step);
    orderB.push({ key, step });
  }

  const matchedKeys = new Set<string>();
  const pairs: Array<{ key: string; stepName: string; stepA: StepResult | null; stepB: StepResult | null }> = [];

  for (const { key, step } of indexedA) {
    const matchB = mapB.get(key) ?? null;
    if (matchB) matchedKeys.add(key);
    pairs.push({ key, stepName: step.step_name, stepA: step, stepB: matchB });
  }

  for (const { key, step } of orderB) {
    if (!matchedKeys.has(key)) {
      pairs.push({ key, stepName: step.step_name, stepA: null, stepB: step });
    }
  }

  return pairs.map(({ key, stepName, stepA, stepB }) => {
    const presence: StepPresence =
      stepA && stepB ? "both" : stepA ? "only_a" : "only_b";

    const statusChanged = (stepA?.status ?? null) !== (stepB?.status ?? null);
    const modelChanged = (stepA?.model_used ?? null) !== (stepB?.model_used ?? null);
    const tierChanged = (stepA?.tier ?? null) !== (stepB?.tier ?? null);

    const durationDeltaMs =
      typeof stepA?.duration_ms === "number" && typeof stepB?.duration_ms === "number"
        ? stepB.duration_ms - stepA.duration_ms
        : null;

    const tokensDelta =
      typeof stepA?.tokens_used === "number" && typeof stepB?.tokens_used === "number"
        ? stepB.tokens_used - stepA.tokens_used
        : null;

    const inputChanged =
      presence !== "both" ||
      formatJsonForDiff(stepA?.input) !== formatJsonForDiff(stepB?.input);
    const outputChanged =
      presence !== "both" ||
      formatJsonForDiff(stepA?.output) !== formatJsonForDiff(stepB?.output);
    const errorChanged = (stepA?.error ?? "") !== (stepB?.error ?? "");

    const hasChanges =
      presence !== "both" ||
      statusChanged ||
      modelChanged ||
      tierChanged ||
      inputChanged ||
      outputChanged ||
      errorChanged;

    return {
      key,
      stepName,
      stepA,
      stepB,
      presence,
      statusChanged,
      modelChanged,
      tierChanged,
      durationDeltaMs,
      tokensDelta,
      inputChanged,
      outputChanged,
      errorChanged,
      hasChanges,
      isForkPoint: Boolean(forkStep && stepName === forkStep),
    };
  });
}

/** Compute the complete run-level and aligned step-level trace diff. */
export function computeRunTraceDiff(runA: RunDetail, runB: RunDetail): RunTraceDiff {
  const forkRelation = detectForkRelation(runA, runB);
  const stepsA = runA.steps ?? [];
  const stepsB = runB.steps ?? [];
  const steps = alignSteps(stepsA, stepsB, forkRelation.forkStep);

  const durationMsA = sumDuration(runA);
  const durationMsB = sumDuration(runB);
  const durationDeltaMs =
    durationMsA !== null && durationMsB !== null ? durationMsB - durationMsA : null;

  const tokensA = sumTokens(stepsA);
  const tokensB = sumTokens(stepsB);
  const tokensDelta =
    tokensA !== null && tokensB !== null ? tokensB - tokensA : null;

  const changedStepCount = steps.filter((s) => s.hasChanges).length;

  return {
    summary: {
      statusA: runA.status,
      statusB: runB.status,
      durationMsA,
      durationMsB,
      durationDeltaMs,
      tokensA,
      tokensB,
      tokensDelta,
      stepCountA: runA.step_count ?? stepsA.length,
      stepCountB: runB.step_count ?? stepsB.length,
      failedStepCountA: countFailedSteps(runA),
      failedStepCountB: countFailedSteps(runB),
      changedStepCount,
    },
    forkRelation,
    steps,
  };
}

/** Format a duration in milliseconds compactly (matching DurationDisplay). */
export function formatDurationMs(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return "—";
  const abs = Math.abs(ms);
  if (abs < 1000) return `${Math.round(ms)}ms`;
  if (abs < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(abs / 60_000);
  const seconds = Math.round((abs % 60_000) / 1000);
  const sign = ms < 0 ? "-" : "";
  return `${sign}${minutes}m ${seconds}s`;
}

/** Format a signed duration delta (e.g. "+1.3s", "-240ms", "0ms"). */
export function formatDurationDelta(deltaMs: number | null | undefined): string | null {
  if (deltaMs == null || !Number.isFinite(deltaMs)) return null;
  if (deltaMs === 0) return "0ms";
  const sign = deltaMs > 0 ? "+" : "-";
  return `${sign}${formatDurationMs(Math.abs(deltaMs))}`;
}

/** Format a token count with thousands separators. */
export function formatTokens(tokens: number | null | undefined): string {
  if (tokens == null || !Number.isFinite(tokens)) return "—";
  return Math.round(tokens).toLocaleString("en-US");
}

/** Format a signed token delta (e.g. "+1,770", "-120", "0"). */
export function formatTokensDelta(delta: number | null | undefined): string | null {
  if (delta == null || !Number.isFinite(delta)) return null;
  if (delta === 0) return "0";
  const sign = delta > 0 ? "+" : "-";
  return `${sign}${Math.round(Math.abs(delta)).toLocaleString("en-US")}`;
}

/** Format a tier integer (e.g. "T2") or null. */
export function formatTier(tier: number | null | undefined): string | null {
  if (tier == null || !Number.isFinite(tier)) return null;
  return `T${tier}`;
}
