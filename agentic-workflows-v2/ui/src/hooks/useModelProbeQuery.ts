import { useCallback } from "react";
import {
  useIsFetching,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { probeModels } from "../api/client";
import { useApiAvailability } from "./useApiAvailability";

export const MODEL_PROBE_QUERY_KEY = ["model-probe"] as const;
export const MODEL_PROBE_STALE_TIME_MS = 60_000;

export const MODEL_CONTEXT_QUERY_KEYS = [
  MODEL_PROBE_QUERY_KEY,
  ["tier-settings"],
  ["model-packs"],
  ["provider-settings"],
  ["hardware-override"],
  ["model-recommendations"],
] as const;

const MODEL_CONTEXT_ROOT_KEYS: ReadonlySet<string> = new Set(
  MODEL_CONTEXT_QUERY_KEYS.map((key) => key[0]),
);

export interface UseModelProbeQueryOptions {
  /** Override whether the probe runs automatically (e.g. collapsed panels). */
  enabled?: boolean;
  /** Override cache freshness window in milliseconds (default: 60s). */
  staleTime?: number;
}

/**
 * Shared `["model-probe"]` query used across `/models?tab=packs`, `/settings`,
 * and `/playground`. Enabled on mount by default unless the backend API is
 * currently unreachable, with a 60s `staleTime` so rapid route switches reuse
 * cached probe data without duplicate requests.
 */
export function useModelProbeQuery(options: UseModelProbeQueryOptions = {}) {
  const { apiDown, checking } = useApiAvailability();
  const enabled = (options.enabled ?? true) && !apiDown && !checking;

  return useQuery({
    queryKey: MODEL_PROBE_QUERY_KEY,
    queryFn: probeModels,
    enabled,
    staleTime: options.staleTime ?? MODEL_PROBE_STALE_TIME_MS,
  });
}

/**
 * Invalidates every model, provider, tier, pack, and hardware query so
 * mutations and top-bar `rescan` actions keep `/models`, `/settings`, and
 * `/playground` consistent regardless of navigation order.
 */
export function invalidateModelContext(
  queryClient: QueryClient,
): Promise<void[]> {
  return Promise.all(
    MODEL_CONTEXT_QUERY_KEYS.map((queryKey) =>
      queryClient.invalidateQueries({ queryKey }),
    ),
  );
}

/**
 * Returns true while any query belonging to the model context is actively
 * fetching, so top-bar `rescan` controls reflect full refetch progress.
 */
export function useIsModelContextFetching(): boolean {
  return (
    useIsFetching({
      predicate: (query) => {
        const rootKey = query.queryKey[0];
        return (
          typeof rootKey === "string" && MODEL_CONTEXT_ROOT_KEYS.has(rootKey)
        );
      },
    }) > 0
  );
}

export interface ModelContextRescanState {
  busy: boolean;
  rescan: () => void;
}

/**
 * Combines model-context fetching state, an optional page-local busy flag,
 * and a stable `rescan` callback that invalidates all model-context queries.
 */
export function useModelContextRescan(
  extraBusy = false,
): ModelContextRescanState {
  const queryClient = useQueryClient();
  const contextFetching = useIsModelContextFetching();
  const rescan = useCallback(() => {
    void invalidateModelContext(queryClient);
  }, [queryClient]);

  return {
    busy: extraBusy || contextFetching,
    rescan,
  };
}
