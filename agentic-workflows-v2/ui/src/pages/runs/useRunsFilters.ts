import { useMemo, useState } from "react";
import type { RunSummary } from "../../api/types";

export type StatusFilter = "all" | "success" | "failed" | "running";

export const STATUS_FILTERS: readonly StatusFilter[] = [
  "all",
  "success",
  "failed",
  "running",
];

/** Option text per status filter — the shared status words (§11.3). */
export const STATUS_FILTER_LABEL: Record<StatusFilter, string> = {
  all: "All statuses",
  success: "Success",
  failed: "Failed",
  running: "Running",
};

export interface RunCounts {
  success: number;
  failed: number;
  running: number;
}

function matchesStatus(run: RunSummary, filter: StatusFilter): boolean {
  if (filter === "all") return true;
  if (filter === "running") {
    return run.status === "running" || run.status === "in_progress";
  }
  return run.status === filter;
}

function matchesQuery(run: RunSummary, q: string): boolean {
  if (!q) return true;
  const wf = (run.workflow_name ?? "").toLowerCase();
  const id = (run.run_id ?? run.filename ?? "").toLowerCase();
  return wf.includes(q) || id.includes(q);
}

function computeWorkflowNames(runs: RunSummary[] | undefined): string[] {
  const names = new Set<string>();
  for (const r of runs ?? []) {
    if (r.workflow_name) names.add(r.workflow_name);
  }
  return [...names].sort((a, b) => a.localeCompare(b));
}

function computeCounts(runs: RunSummary[] | undefined): RunCounts {
  const all = runs ?? [];
  return {
    success: all.filter((r) => r.status === "success").length,
    failed: all.filter((r) => r.status === "failed" || r.status === "error").length,
    running: all.filter((r) => r.status === "running" || r.status === "in_progress").length,
  };
}

function computeEmptyMessage(
  runs: RunSummary[] | undefined,
  query: string,
  filter: StatusFilter,
): string {
  if (runs === undefined) return "runs couldn't be loaded";
  if (runs.length === 0) return "No runs yet · select a workflow to start";
  return `no runs match "${query || filter}"`;
}

export function useRunsFilters(runs: RunSummary[] | undefined) {
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [workflowFilter, setWorkflowFilter] = useState("all");
  const [query, setQuery] = useState("");

  const workflowNames = useMemo(() => computeWorkflowNames(runs), [runs]);

  const filtered = useMemo(() => {
    const all = runs ?? [];
    const q = query.toLowerCase().trim();
    return all.filter(
      (r) =>
        matchesStatus(r, filter) &&
        (workflowFilter === "all" || r.workflow_name === workflowFilter) &&
        matchesQuery(r, q),
    );
  }, [runs, filter, workflowFilter, query]);

  const counts = useMemo(() => computeCounts(runs), [runs]);
  const emptyMessage = computeEmptyMessage(runs, query, filter);

  return {
    filter,
    setFilter,
    workflowFilter,
    setWorkflowFilter,
    query,
    setQuery,
    workflowNames,
    filtered,
    counts,
    emptyMessage,
  };
}
