import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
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

function parseStatusParam(raw: string | null): StatusFilter {
  if (raw && (STATUS_FILTERS as readonly string[]).includes(raw)) {
    return raw as StatusFilter;
  }
  return "all";
}

function parseDateRangeParam(raw: string | null): DateRangeFilter {
  if (raw && (DATE_RANGE_FILTERS as readonly string[]).includes(raw)) {
    return raw as DateRangeFilter;
  }
  return "all";
}

function parseWorkflowParam(raw: string | null): string {
  const trimmed = raw?.trim() ?? "";
  if (!trimmed || trimmed === "all") return "all";
  return trimmed;
}

function parseQueryParam(raw: string | null): string {
  const trimmed = raw?.trim() ?? "";
  return trimmed;
}

function computeWorkflowNames(
  runs: RunSummary[] | undefined,
  summaryWorkflows?: string[],
  activeWorkflow?: string,
): string[] {
  const names = new Set<string>(summaryWorkflows ?? []);
  if (activeWorkflow && activeWorkflow !== "all") {
    names.add(activeWorkflow);
  }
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
  const [searchParams, setSearchParams] = useSearchParams();
  const filter = parseStatusParam(searchParams.get("status"));
  const workflowFilter = parseWorkflowParam(searchParams.get("workflow"));
  const dateRange = parseDateRangeParam(searchParams.get("range"));
  const urlQuery = parseQueryParam(searchParams.get("q"));

  const [query, setQuery] = useState(urlQuery);
  const [debouncedQuery, setDebouncedQuery] = useState(urlQuery);
  const lastSyncedUrlQueryRef = useRef(urlQuery);

  // Sync external URL changes (e.g., browser Back/Forward navigation) back into
  // local search input state without clobbering in-progress typing.
  useEffect(() => {
    if (urlQuery !== lastSyncedUrlQueryRef.current) {
      lastSyncedUrlQueryRef.current = urlQuery;
      setQuery(urlQuery);
      setDebouncedQuery(urlQuery);
    }
  }, [urlQuery]);

  const syncQueryParam = useCallback(
    (trimmed: string) => {
      lastSyncedUrlQueryRef.current = trimmed;
      const current = parseQueryParam(searchParams.get("q"));
      if (current === trimmed && (trimmed !== "" || !searchParams.has("q"))) {
        return;
      }
      setSearchParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          if (trimmed) {
            next.set("q", trimmed);
          } else {
            next.delete("q");
          }
          return next;
        },
        { replace: true },
      );
    },
    [searchParams, setSearchParams],
  );

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setDebouncedQuery("");
      if (lastSyncedUrlQueryRef.current !== "") {
        syncQueryParam("");
      }
      return;
    }
    if (trimmed === debouncedQuery && trimmed === lastSyncedUrlQueryRef.current) {
      return;
    }
    const timer = globalThis.setTimeout(() => {
      setDebouncedQuery(trimmed);
      syncQueryParam(trimmed);
    }, 200);
    return () => globalThis.clearTimeout(timer);
  }, [query, debouncedQuery, syncQueryParam]);

  const setFilter = useCallback(
    (nextStatus: StatusFilter) => {
      const sanitized = parseStatusParam(nextStatus);
      const current = parseStatusParam(searchParams.get("status"));
      if (current === sanitized && (sanitized !== "all" || !searchParams.has("status"))) {
        return;
      }
      setSearchParams((previous) => {
        const next = new URLSearchParams(previous);
        if (sanitized === "all") {
          next.delete("status");
        } else {
          next.set("status", sanitized);
        }
        return next;
      });
    },
    [searchParams, setSearchParams],
  );

  const setWorkflowFilter = useCallback(
    (nextWorkflow: string) => {
      const sanitized = parseWorkflowParam(nextWorkflow);
      const current = parseWorkflowParam(searchParams.get("workflow"));
      if (current === sanitized && (sanitized !== "all" || !searchParams.has("workflow"))) {
        return;
      }
      setSearchParams((previous) => {
        const next = new URLSearchParams(previous);
        if (sanitized === "all") {
          next.delete("workflow");
        } else {
          next.set("workflow", sanitized);
        }
        return next;
      });
    },
    [searchParams, setSearchParams],
  );

  const setDateRange = useCallback(
    (nextRange: DateRangeFilter) => {
      const sanitized = parseDateRangeParam(nextRange);
      const current = parseDateRangeParam(searchParams.get("range"));
      if (current === sanitized && (sanitized !== "all" || !searchParams.has("range"))) {
        return;
      }
      setSearchParams((previous) => {
        const next = new URLSearchParams(previous);
        if (sanitized === "all") {
          next.delete("range");
        } else {
          next.set("range", sanitized);
        }
        return next;
      });
    },
    [searchParams, setSearchParams],
  );

  const clearQuery = useCallback(() => {
    setQuery("");
    setDebouncedQuery("");
    syncQueryParam("");
  }, [syncQueryParam]);

  const since = useMemo<string | undefined>(() => {
    if (dateRange === "all") return undefined;
    return new Date(Date.now() - DATE_RANGE_MS[dateRange]).toISOString();
  }, [dateRange]);

  const workflowNames = useMemo(
    () => computeWorkflowNames(runs, summaryWorkflows, workflowFilter),
    [runs, summaryWorkflows, workflowFilter],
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
        onRemove: clearQuery,
      });
    }
    return items;
  }, [
    filter,
    workflowFilter,
    dateRange,
    trimmedQuery,
    setFilter,
    setWorkflowFilter,
    setDateRange,
    clearQuery,
  ]);

  const hasActiveFilters = activeFilters.length > 0;

  const clearFilters = useCallback(() => {
    setQuery("");
    setDebouncedQuery("");
    lastSyncedUrlQueryRef.current = "";
    if (
      !searchParams.has("status") &&
      !searchParams.has("workflow") &&
      !searchParams.has("range") &&
      !searchParams.has("q")
    ) {
      return;
    }
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      next.delete("status");
      next.delete("workflow");
      next.delete("range");
      next.delete("q");
      return next;
    });
  }, [searchParams, setSearchParams]);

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
    clearQuery,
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
