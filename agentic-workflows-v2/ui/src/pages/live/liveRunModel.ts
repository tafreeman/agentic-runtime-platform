import type { DAGResponse } from "../../api/types";
import type {
  StepState,
  WorkflowStreamState,
} from "../../hooks/useWorkflowStream";

type StreamStatus = WorkflowStreamState["workflowStatus"];
type StreamEvent = WorkflowStreamState["events"][number];

export function formatElapsed(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

/** Map a persisted run-record status onto a terminal stream status, if any. */
export function terminalRecordStatus(
  status: string | null | undefined,
): StreamStatus | null {
  const normalized = status?.trim().toLowerCase();
  if (normalized === "success" || normalized === "completed" || normalized === "ok") {
    return "completed";
  }
  if (normalized === "cancelled" || normalized === "canceled") {
    return "cancelled";
  }
  if (normalized === "failed" || normalized === "error") {
    return "failed";
  }
  return null;
}

/** Run ids look like `<workflow>-<8 hex>`; strip the trailing suffix. */
export function inferWorkflowName(runId: string | undefined): string | undefined {
  if (!runId) return undefined;
  const lastDash = runId.lastIndexOf("-");
  if (lastDash <= 0) return undefined;
  return runId.slice(0, lastDash);
}

export function isActiveStatus(status: StreamStatus): boolean {
  return (
    status === "connecting" || status === "running" || status === "evaluating"
  );
}

/**
 * Defensively settle any in-flight `running` steps to `cancelled` and clear
 * `needsApproval` flags once a workflow reaches `cancelled`.
 */
export function reconcileCancelledStepStates(
  prev: Map<string, StepState>,
): Map<string, StepState> {
  let changed = false;
  const next = new Map(prev);
  for (const [stepName, state] of next) {
    if (state.status === "running" || state.needsApproval) {
      next.set(stepName, {
        ...state,
        status: state.status === "running" ? "cancelled" : state.status,
        needsApproval: false,
      });
      changed = true;
    }
  }
  return changed ? next : prev;
}

/**
 * Traversal count per `source->target` edge: an edge counts each time its
 * target starts after its source already finished successfully.
 */
export function liveEdgeCounts(
  dag: DAGResponse | undefined,
  events: StreamEvent[],
): Map<string, number> {
  if (!dag) return new Map<string, number>();

  const counts = new Map<string, number>();
  const incoming = new Map<string, string[]>();
  for (const edge of dag.edges) {
    const key = `${edge.source}->${edge.target}`;
    incoming.set(edge.target, [...(incoming.get(edge.target) ?? []), edge.source]);
    counts.set(key, 0);
  }

  const completedSuccess = new Set<string>();
  for (const event of events) {
    if (
      (event.type === "step_end" || event.type === "step_complete") &&
      event.status === "success"
    ) {
      completedSuccess.add(event.step);
    }

    if (event.type === "step_start") {
      for (const source of incoming.get(event.step) ?? []) {
        if (!completedSuccess.has(source)) continue;
        const edgeId = `${source}->${event.step}`;
        counts.set(edgeId, (counts.get(edgeId) ?? 0) + 1);
      }
    }
  }

  return counts;
}

export function countFinishedSteps(stepStates: Map<string, StepState>): number {
  let count = 0;
  if (stepStates) {
    for (const [, state] of stepStates) {
      if (
        state.status === "success" ||
        state.status === "failed" ||
        state.status === "skipped"
      )
        count++;
    }
  }
  return count;
}

export function findRunningStep(
  stepStates: Map<string, StepState>,
): string | null {
  if (!stepStates || stepStates.size === 0) return null;
  for (const [name, state] of stepStates) {
    if (state.status === "running") return name;
  }
  return null;
}

/** Earliest step start time in epoch ms, or null if no step has started. */
export function earliestStartMs(
  stepStates: Map<string, StepState>,
): number | null {
  let earliest: number | null = null;
  for (const [, state] of stepStates) {
    if (!state.startTime) continue;
    const t = new Date(state.startTime).getTime();
    if (!Number.isNaN(t) && (earliest === null || t < earliest)) earliest = t;
  }
  return earliest;
}

/**
 * Run-header subtitle suffix (" · <pattern> · <engine> engine"), built only
 * from data the DAG response actually carries.
 * DESIGN-GAP: the live wire exposes no workflow pattern or execution engine,
 * so this is empty in practice today.
 */
export function runMetaParts(dag: DAGResponse | undefined): string[] {
  const parts: string[] = [];
  const meta = dag as { pattern?: string | null; engine?: string | null } | undefined;
  const pattern = meta?.pattern?.trim();
  const engine = meta?.engine?.trim();
  if (pattern) parts.push(pattern);
  if (engine) parts.push(`${engine} engine`);
  return parts;
}
