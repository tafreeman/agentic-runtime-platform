import { useMemo, useRef } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  bulkCancelRuns,
  bulkDeleteRuns,
  listRuns,
  listRunsPage,
  getRunDetail,
  getRunsSummary,
  getRunEvaluationDetail,
  type ListRunsPage,
} from "../api/client";
import type { BulkRunActionResponse, RunSummary } from "../api/types";

let runsTotalCacheEpoch = 0;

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
  const filterKey = JSON.stringify([workflow, limit, status, q, since, until]);
  const lastKnownTotalRef = useRef<{
    key: string;
    epoch: number;
    total: number | undefined;
  }>({
    key: "",
    epoch: -1,
    total: undefined,
  });

  const query = useInfiniteQuery<ListRunsPage>({
    queryKey: ["runs", workflow, limit, status, q, since, until],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam }) => {
      if (typeof listRunsPage === "function") {
        const isCursorFetch = typeof pageParam === "string";
        const hasKnownTotal =
          lastKnownTotalRef.current.key === filterKey &&
          lastKnownTotalRef.current.epoch === runsTotalCacheEpoch &&
          lastKnownTotalRef.current.total !== undefined;
        const includeTotal = !isCursorFetch && !hasKnownTotal;
        const page = await listRunsPage({
          workflow,
          limit,
          cursor: isCursorFetch ? pageParam : undefined,
          status,
          q,
          since,
          until,
          ...(includeTotal ? {} : { includeTotal: false }),
        });
        if (typeof page.totalMatched === "number") {
          lastKnownTotalRef.current = {
            key: filterKey,
            epoch: runsTotalCacheEpoch,
            total: page.totalMatched,
          };
          return page;
        }
        if (
          lastKnownTotalRef.current.key === filterKey &&
          lastKnownTotalRef.current.epoch === runsTotalCacheEpoch &&
          lastKnownTotalRef.current.total !== undefined
        ) {
          return { ...page, totalMatched: lastKnownTotalRef.current.total };
        }
        return page;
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
  const pageTotal = pages?.reduceRight<number | undefined>(
    (found, page) =>
      found !== undefined
        ? found
        : typeof page.totalMatched === "number"
          ? page.totalMatched
          : undefined,
    undefined,
  );
  const totalMatched =
    pageTotal ??
    (lastKnownTotalRef.current.key === filterKey
      ? lastKnownTotalRef.current.total
      : undefined);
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

export function useBulkCancelRuns() {
  const queryClient = useQueryClient();
  return useMutation<BulkRunActionResponse, Error, string[]>({
    mutationFn: (runIds) => bulkCancelRuns(runIds),
    // Settled, not success: a failed later batch still leaves earlier ones applied.
    onSettled: async () => {
      runsTotalCacheEpoch += 1;
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["runs"] }),
        queryClient.invalidateQueries({ queryKey: ["runs-summary"] }),
      ]);
    },
  });
}

export function useBulkDeleteRuns() {
  const queryClient = useQueryClient();
  return useMutation<BulkRunActionResponse, Error, string[]>({
    mutationFn: (filenames) => bulkDeleteRuns(filenames),
    // Settled, not success: a failed later batch still leaves earlier ones applied.
    onSettled: async () => {
      runsTotalCacheEpoch += 1;
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["runs"] }),
        queryClient.invalidateQueries({ queryKey: ["runs-summary"] }),
      ]);
    },
  });
}
