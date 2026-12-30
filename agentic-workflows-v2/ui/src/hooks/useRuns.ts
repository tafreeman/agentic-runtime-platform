import { useMemo } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import {
  listRuns,
  listRunsPage,
  getRunDetail,
  getRunsSummary,
  getRunEvaluationDetail,
  type ListRunsPage,
} from "../api/client";
import type { RunSummary } from "../api/types";

export interface UseRunsOptions {
  /**
   * Auto-refresh ("live tail") — polls every 5s when true (the default,
   * preserving historical behavior). Automatically pauses when viewing pages
   * beyond page 1 or when a date-range filter is active so older loaded pages
   * are never reset.
   */
  live?: boolean;
  limit?: number;
  status?: string;
  q?: string;
  since?: string;
  until?: string;
}

export function useRuns(workflow?: string, options?: UseRunsOptions) {
  const live = options?.live ?? true;
  const limit = options?.limit ?? 50;
  const status = options?.status && options.status !== "all" ? options.status : undefined;
  const q = options?.q?.trim() || undefined;
  const since = options?.since || undefined;
  const until = options?.until || undefined;
  const hasDateFilter = Boolean(since || until);

  const query = useInfiniteQuery<ListRunsPage>({
    queryKey: ["runs", workflow, limit, status, q, since, until],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam }) => {
      if (typeof listRunsPage === "function") {
        return listRunsPage({
          workflow,
          limit,
          cursor: typeof pageParam === "string" ? pageParam : undefined,
          status,
          q,
          since,
          until,
        });
      }
      const items = await listRuns(workflow, limit);
      return { items, nextCursor: null, totalMatched: items.length };
    },
    getNextPageParam: (lastPage) => lastPage.nextCursor ?? undefined,
    refetchInterval: (qState) => {
      if (!live || hasDateFilter) return false;
      const pageCount = qState.state.data?.pages.length ?? 0;
      return pageCount <= 1 ? 5000 : false;
    },
    refetchIntervalInBackground: false,
  });

  const flatRuns = useMemo<RunSummary[] | undefined>(() => {
    const pages = query.data?.pages;
    if (!pages) return undefined;
    const seen = new Set<string>();
    const merged: RunSummary[] = [];
    for (const page of pages) {
      for (const run of page.items) {
        if (!seen.has(run.filename)) {
          seen.add(run.filename);
          merged.push(run);
        }
      }
    }
    return merged;
  }, [query.data]);

  const pages = query.data?.pages;
  const lastPage = pages?.at(-1);
  const totalMatched = lastPage?.totalMatched;
  const pageCount = pages?.length ?? 0;
  const livePaused = live && (hasDateFilter || pageCount > 1);

  return {
    ...query,
    data: flatRuns,
    totalMatched,
    nextCursor: lastPage?.nextCursor ?? null,
    livePaused,
  };
}

export function useRunDetail(filename: string | undefined) {
  return useQuery({
    queryKey: ["run", filename],
    queryFn: () => getRunDetail(filename!),
    enabled: !!filename,
  });
}

export interface UseRunsSummaryOptions {
  workflow?: string;
  q?: string;
  since?: string;
  until?: string;
}

export function useRunsSummary(
  workflowOrOptions?: string | UseRunsSummaryOptions,
) {
  const options: UseRunsSummaryOptions =
    typeof workflowOrOptions === "string"
      ? { workflow: workflowOrOptions }
      : (workflowOrOptions ?? {});
  const workflow = options.workflow || undefined;
  const q = options.q?.trim() || undefined;
  const since = options.since || undefined;
  const until = options.until || undefined;
  const hasFilterOptions = Boolean(q || since || until);

  return useQuery({
    queryKey: ["runs-summary", workflow, q, since, until],
    queryFn: () =>
      hasFilterOptions
        ? getRunsSummary({ workflow, q, since, until })
        : getRunsSummary(workflow),
  });
}

export function useRunEvaluationDetail(filename: string | undefined) {
  return useQuery({
    queryKey: ["run-evaluation", filename],
    queryFn: () => getRunEvaluationDetail(filename!),
    enabled: !!filename,
  });
}
