import { useEffect, useMemo, useState } from "react";
import type { RunSummary } from "../../api/types";

export type StatusFilter = "all" | "success" | "failed" | "running" | "cancelled";

export const STATUS_FILTERS: readonly StatusFilter[] = [
  "all",
  "success",
  "failed",
  "running",
  "cancelled",
];

/** Option text per status filter — the shared status words (§11.3). */
export const STATUS_FILTER_LABEL: Record<StatusFilter, string> = {
  all: "All statuses",
  success: "Success",
  failed: "Failed",
  running: "Running",
  cancelled: "Cancelled",
};

export type DateRangeFilter = "all" | "24h" | "7d" | "30d";

export const DATE_RANGE_FILTERS: readonly DateRangeFilter[] = [
  "all",
  "24h",
  "7d",
  "30d",
];

export const DATE_RANGE_LABEL: Record<DateRangeFilter, string> = {
  all: "Any time",
  "24h": "Last 24h",
  "7d": "Last 7d",
  "30d": "Last 30d",
};

const DATE_RANGE_MS: Record<Exclude<DateRangeFilter, "all">, number> = {
  "24h": 24 * 60 * 60 * 1000,
  "7d": 7 * 24 * 60 * 60 * 1000,
  "30d": 30 * 24 * 60 * 60 * 1000,
};

export interface RunCounts {
  all?: number;
  success: number;
  failed: number;
  running: number;
  cancelled?: number;
}

export interface ActiveFilterItem {
  key: "status" | "workflow" | "dateRange" | "query";
  label: string;
  onRemove: () => void;
}

function normalizeStatus(status: string | null | undefined): string {
  const s = (status ?? "").trim().toLowerCase();
  return s === "canceled" ? "cancelled" : s;
}

function matchesStatus(run: RunSummary, filter: StatusFilter): boolean {
  if (filter === "all") return true;
  const s = normalizeStatus(run.status);
  if (filter === "running") {
    return s === "running" || s === "in_progress";
  }
  if (filter === "failed") {
    return s === "failed" || s === "error";
  }
  if (filter === "success") {
    return s === "success" || s === "completed";
  }
  return s === filter;
}

function matchesQuery(run: RunSummary, q: string): boolean {
  if (!q) return true;
  const wf = (run.workflow_name ?? "").toLowerCase();
  const id = (run.run_id ?? run.filename ?? "").toLowerCase();
  return wf.includes(q) || id.includes(q);
}

function computeWorkflowNames(
  runs: RunSummary[] | undefined,
  summaryWorkflows?: string[],
): string[] {
  const names = new Set<string>(summaryWorkflows ?? []);
  for (const r of runs ?? []) {
    if (r.workflow_name) names.add(r.workflow_name);
  }
  return [...names].sort((a, b) => a.localeCompare(b));
}

function computeCounts(runs: RunSummary[] | undefined): RunCounts {
  const all = runs ?? [];
  return {
    success: all.filter((r) => {
      const s = normalizeStatus(r.status);
      return s === "success" || s === "completed";
    }).length,
    failed: all.filter((r) => {
      const s = normalizeStatus(r.status);
      return s === "failed" || s === "error";
    }).length,
    running: all.filter((r) => {
      const s = normalizeStatus(r.status);
      return s === "running" || s === "in_progress";
    }).length,
    cancelled: all.filter((r) => normalizeStatus(r.status) === "cancelled").length,
  };
}

function computeEmptyMessage(
  runs: RunSummary[] | undefined,
  query: string,
  filter: StatusFilter,
  workflowFilter: string,
  dateRange: DateRangeFilter,
): string {
  if (runs === undefined) return "runs couldn't be loaded";
  const activeParts: string[] = [];
  if (filter !== "all") {
    activeParts.push(`Status: ${STATUS_FILTER_LABEL[filter]}`);
  }
  if (workflowFilter !== "all") {
    activeParts.push(`Workflow: ${workflowFilter}`);
  }
  if (dateRange !== "all") {
    activeParts.push(`Date: ${DATE_RANGE_LABEL[dateRange]}`);
  }
  const trimmedQuery = query.trim();
  if (trimmedQuery) {
    activeParts.push(`Search: "${trimmedQuery}"`);
  }
  if (runs.length === 0 && activeParts.length === 0) {
    return "No runs yet · select a workflow to start";
  }
  return `No runs match ${activeParts.join(", ")}`;
}

export function useRunsFilters(
  runs: RunSummary[] | undefined,
  summaryWorkflows?: string[],
) {
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [workflowFilter, setWorkflowFilter] = useState("all");
  const [dateRange, setDateRange] = useState<DateRangeFilter>("all");
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setDebouncedQuery("");
      return;
    }
    const timer = globalThis.setTimeout(() => setDebouncedQuery(trimmed), 200);
    return () => globalThis.clearTimeout(timer);
  }, [query]);

  const since = useMemo<string | undefined>(() => {
    if (dateRange === "all") return undefined;
    return new Date(Date.now() - DATE_RANGE_MS[dateRange]).toISOString();
  }, [dateRange]);

  const workflowNames = useMemo(
    () => computeWorkflowNames(runs, summaryWorkflows),
    [runs, summaryWorkflows],
  );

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
  const emptyMessage = computeEmptyMessage(
    runs,
    query,
    filter,
    workflowFilter,
    dateRange,
  );

  const trimmedQuery = query.trim();
  const activeFilters = useMemo<ActiveFilterItem[]>(() => {
    const items: ActiveFilterItem[] = [];
    if (filter !== "all") {
      items.push({
        key: "status",
        label: `Status: ${STATUS_FILTER_LABEL[filter]}`,
        onRemove: () => setFilter("all"),
      });
    }
    if (workflowFilter !== "all") {
      items.push({
        key: "workflow",
        label: `Workflow: ${workflowFilter}`,
        onRemove: () => setWorkflowFilter("all"),
      });
    }
    if (dateRange !== "all") {
      items.push({
        key: "dateRange",
        label: `Date: ${DATE_RANGE_LABEL[dateRange]}`,
        onRemove: () => setDateRange("all"),
      });
    }
    if (trimmedQuery) {
      items.push({
        key: "query",
        label: `Search: "${trimmedQuery}"`,
        onRemove: () => {
          setQuery("");
          setDebouncedQuery("");
        },
      });
    }
    return items;
  }, [filter, workflowFilter, dateRange, trimmedQuery]);

  const hasActiveFilters = activeFilters.length > 0;

  function clearFilters(): void {
    setFilter("all");
    setWorkflowFilter("all");
    setDateRange("all");
    setQuery("");
    setDebouncedQuery("");
  }

  return {
    filter,
    setFilter,
    workflowFilter,
    setWorkflowFilter,
    dateRange,
    setDateRange,
    since,
    query,
    setQuery,
    debouncedQuery,
    workflowNames,
    filtered,
    counts,
    emptyMessage,
    hasActiveFilters,
    activeFilters,
    clearFilters,
  };
}
