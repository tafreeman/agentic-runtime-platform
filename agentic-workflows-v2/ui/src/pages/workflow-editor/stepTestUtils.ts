/**
 * Pure utilities for the replay-backed Step Test Drawer:
 * - Extracting `${steps.<dep>.outputs.<key>}` and `${inputs.<key>}` references
 * - Building seed JSON payloads from a historical run + session-pinned outputs
 * - Detecting missing referenced keys so the author gets a clear warning
 * - Extracting baseline step output and computing line-by-line JSON diffs
 */

import type { RunDetail } from "../../api/types";
import type { RawStep } from "../../components/editor/documentModel";

export interface StepInputReferences {
  /** Upstream step output references: `{ stepName, outputKey, inputKey }`. */
  stepOutputs: { stepName: string; outputKey: string; inputKey: string }[];
  /** Workflow-level input references: `{ workflowInputKey, inputKey }`. */
  workflowInputs: { workflowInputKey: string; inputKey: string }[];
}

export interface StepSeedPayload {
  workflow_inputs: Record<string, unknown>;
  steps: Record<string, Record<string, unknown>>;
}

export interface DiffLine {
  kind: "same" | "added" | "removed";
  text: string;
}

const STEP_OUTPUT_REF_RE = /\bsteps\.([a-zA-Z0-9_-]+)\.outputs\.([a-zA-Z0-9_-]+)/g;
const WORKFLOW_INPUT_REF_RE = /\binputs\.([a-zA-Z0-9_-]+)/g;

function collectStrings(value: unknown, key: string, out: { key: string; text: string }[]): void {
  if (typeof value === "string") {
    out.push({ key, text: value });
  } else if (Array.isArray(value)) {
    for (const item of value) {
      collectStrings(item, key, out);
    }
  } else if (typeof value === "object" && value !== null) {
    for (const [k, v] of Object.entries(value)) {
      collectStrings(v, k, out);
    }
  }
}

/** Extract referenced upstream step output keys and workflow input keys from a draft step. */
export function extractStepInputReferences(step: RawStep | null): StepInputReferences {
  if (!step) return { stepOutputs: [], workflowInputs: [] };
  const strings: { key: string; text: string }[] = [];

  if (typeof step.inputs === "object" && step.inputs !== null) {
    for (const [inputKey, val] of Object.entries(step.inputs as Record<string, unknown>)) {
      collectStrings(val, inputKey, strings);
    }
  }
  if (typeof step.when === "string" && step.when.trim()) {
    strings.push({ key: "when", text: step.when });
  }

  const seenStep = new Set<string>();
  const stepOutputs: StepInputReferences["stepOutputs"] = [];
  const seenWf = new Set<string>();
  const workflowInputs: StepInputReferences["workflowInputs"] = [];

  for (const { key, text } of strings) {
    STEP_OUTPUT_REF_RE.lastIndex = 0;
    let match: RegExpExecArray | null;
    while ((match = STEP_OUTPUT_REF_RE.exec(text)) !== null) {
      const stepName = match[1];
      const outputKey = match[2];
      if (!stepName || !outputKey) continue;
      const sig = `${stepName}.${outputKey}`;
      if (!seenStep.has(sig)) {
        seenStep.add(sig);
        stepOutputs.push({ stepName, outputKey, inputKey: key });
      }
    }

    WORKFLOW_INPUT_REF_RE.lastIndex = 0;
    while ((match = WORKFLOW_INPUT_REF_RE.exec(text)) !== null) {
      const workflowInputKey = match[1];
      if (!workflowInputKey) continue;
      if (!seenWf.has(workflowInputKey)) {
        seenWf.add(workflowInputKey);
        workflowInputs.push({ workflowInputKey, inputKey: key });
      }
    }
  }

  return { stepOutputs, workflowInputs };
}

/** Extract a step's output dict from a historical RunDetail record. */
export function extractBaselineStepOutput(
  runDetail: RunDetail | null | undefined,
  stepName: string | null | undefined
): Record<string, unknown> | null {
  if (!runDetail || !stepName) return null;
  const match = runDetail.steps.find((s) => s.step_name === stepName);
  if (!match) return null;
  const candidate = match.output;
  if (typeof candidate === "object" && candidate !== null && !Array.isArray(candidate)) {
    return candidate as Record<string, unknown>;
  }
  if (candidate !== undefined && candidate !== null) {
    return { value: candidate };
  }
  return null;
}

/** Build a merged seed payload from a historical run and session-pinned upstream outputs. */
export function buildSeedPayload(options: {
  runDetail: RunDetail | null | undefined;
  pinnedOutputs: Record<string, Record<string, unknown>>;
  selectedStepName: string;
  referencedSteps?: string[];
}): StepSeedPayload {
  const { runDetail, pinnedOutputs, selectedStepName, referencedSteps } = options;
  const workflow_inputs: Record<string, unknown> = {};
  const steps: Record<string, Record<string, unknown>> = {};

  if (runDetail) {
    const rawInputs =
      (runDetail as unknown as Record<string, unknown>).workflow_inputs ??
      (runDetail as unknown as Record<string, unknown>).inputs;
    if (typeof rawInputs === "object" && rawInputs !== null && !Array.isArray(rawInputs)) {
      Object.assign(workflow_inputs, rawInputs as Record<string, unknown>);
    }

    for (const stepRec of runDetail.steps) {
      if (!stepRec.step_name || stepRec.step_name === selectedStepName) continue;
      if (referencedSteps && referencedSteps.length > 0 && !referencedSteps.includes(stepRec.step_name)) {
        continue;
      }
      if (
        typeof stepRec.output === "object" &&
        stepRec.output !== null &&
        !Array.isArray(stepRec.output)
      ) {
        steps[stepRec.step_name] = { ...(stepRec.output as Record<string, unknown>) };
      }
    }
  }

  // Overlay session-pinned upstream step outputs on top of historical run outputs
  for (const [stepName, outputs] of Object.entries(pinnedOutputs)) {
    if (stepName === selectedStepName) continue;
    steps[stepName] = { ...outputs };
  }

  return { workflow_inputs, steps };
}

/** Return human-readable expressions referenced by the draft step that are missing from the seed payload. */
export function findMissingReferences(
  step: RawStep | null,
  seed: StepSeedPayload | null
): string[] {
  if (!step) return [];
  const refs = extractStepInputReferences(step);
  const missing: string[] = [];

  for (const ref of refs.stepOutputs) {
    const stepData = seed?.steps?.[ref.stepName];
    if (
      !stepData ||
      typeof stepData !== "object" ||
      !(ref.outputKey in stepData) ||
      stepData[ref.outputKey] === undefined
    ) {
      missing.push(`steps.${ref.stepName}.outputs.${ref.outputKey}`);
    }
  }

  for (const ref of refs.workflowInputs) {
    const wfInputs = seed?.workflow_inputs;
    if (
      !wfInputs ||
      typeof wfInputs !== "object" ||
      !(ref.workflowInputKey in wfInputs) ||
      wfInputs[ref.workflowInputKey] === undefined
    ) {
      missing.push(`inputs.${ref.workflowInputKey}`);
    }
  }

  return missing;
}

/** Parse user-edited JSON text into a normalized StepSeedPayload. */
export function parseSeedJson(
  text: string
): { ok: true; payload: StepSeedPayload } | { ok: false; error: string } {
  const trimmed = text.trim();
  if (!trimmed) {
    return { ok: true, payload: { workflow_inputs: {}, steps: {} } };
  }
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return { ok: false, error: "Seed JSON must be an object." };
    }
    const obj = parsed as Record<string, unknown>;
    // Support both explicit `{ workflow_inputs, steps }` and shorthand `{ parse_code: { ... } }`
    const hasExplicitEnvelope =
      ("steps" in obj && typeof obj.steps === "object" && obj.steps !== null) ||
      ("workflow_inputs" in obj &&
        typeof obj.workflow_inputs === "object" &&
        obj.workflow_inputs !== null);

    if (hasExplicitEnvelope) {
      const wfInputs =
        typeof obj.workflow_inputs === "object" &&
        obj.workflow_inputs !== null &&
        !Array.isArray(obj.workflow_inputs)
          ? (obj.workflow_inputs as Record<string, unknown>)
          : {};
      const stepsMap: Record<string, Record<string, unknown>> = {};
      if (
        typeof obj.steps === "object" &&
        obj.steps !== null &&
        !Array.isArray(obj.steps)
      ) {
        for (const [k, v] of Object.entries(obj.steps as Record<string, unknown>)) {
          if (typeof v === "object" && v !== null && !Array.isArray(v)) {
            stepsMap[k] = v as Record<string, unknown>;
          }
        }
      }
      return { ok: true, payload: { workflow_inputs: wfInputs, steps: stepsMap } };
    }

    const stepsMap: Record<string, Record<string, unknown>> = {};
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v === "object" && v !== null && !Array.isArray(v)) {
        stepsMap[k] = v as Record<string, unknown>;
      }
    }
    return { ok: true, payload: { workflow_inputs: {}, steps: stepsMap } };
  } catch (err) {
    return {
      ok: false,
      error: err instanceof Error ? err.message : "Invalid JSON",
    };
  }
}

/** Format a JSON value stably with 2-space indentation for diffing. */
export function formatJsonForDiff(value: unknown): string {
  return JSON.stringify(value ?? {}, null, 2);
}

/** Compute a simple LCS line-by-line diff between baseline and candidate text. */
export function computeLineDiff(baseline: string, candidate: string): DiffLine[] {
  const a = baseline.split("\n");
  const b = candidate.split("\n");
  const m = a.length;
  const n = b.length;

  // Guard against huge payloads (fallback to simple replace diff)
  if (m * n > 250_000) {
    return [
      ...a.map((text): DiffLine => ({ kind: "removed", text })),
      ...b.map((text): DiffLine => ({ kind: "added", text })),
    ];
  }

  const dp: number[][] = Array.from({ length: m + 1 }, () =>
    new Array<number>(n + 1).fill(0)
  );
  const cell = (r: number, c: number): number => dp[r]?.[c] ?? 0;

  for (let i = m - 1; i >= 0; i -= 1) {
    const row = dp[i];
    if (!row) continue;
    for (let j = n - 1; j >= 0; j -= 1) {
      row[j] =
        a[i] === b[j]
          ? cell(i + 1, j + 1) + 1
          : Math.max(cell(i + 1, j), cell(i, j + 1));
    }
  }

  const lines: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    const lineA = a[i] ?? "";
    const lineB = b[j] ?? "";
    if (lineA === lineB) {
      lines.push({ kind: "same", text: lineA });
      i += 1;
      j += 1;
    } else if (cell(i + 1, j) >= cell(i, j + 1)) {
      lines.push({ kind: "removed", text: lineA });
      i += 1;
    } else {
      lines.push({ kind: "added", text: lineB });
      j += 1;
    }
  }
  while (i < m) {
    lines.push({ kind: "removed", text: a[i] ?? "" });
    i += 1;
  }
  while (j < n) {
    lines.push({ kind: "added", text: b[j] ?? "" });
    j += 1;
  }
  return lines;
}
