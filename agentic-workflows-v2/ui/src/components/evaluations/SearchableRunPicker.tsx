import { useEffect, useMemo, useState } from "react";
import type { RunSummary } from "../../api/types";
import { useRuns } from "../../hooks/useRuns";
import { gradeColorClass, gradeLetter } from "../../lib/grades";
import { formatRelativeWhen } from "../../lib/runFormatters";

const SERVER_SEARCH_DEBOUNCE_MS = 250;

export { formatRelativeWhen as relativeWhen };

/** Short human-readable run identifier (6-char prefix, never raw filename as primary). */
export function shortRunId(run: Pick<RunSummary, "run_id" | "filename">): string {
  const raw = run.run_id?.trim() || run.filename.replace(/\.json$/i, "");
  return raw.slice(0, 6);
}

/**
 * Filter all loaded runs by workflow name, run ID, or filename (case-insensitive)
 * without imposing an arbitrary recency cap.
 */
export function filterRunsByQuery(
  runs: readonly RunSummary[],
  query: string,
  unscoredOnly = false,
): RunSummary[] {
  const base = unscoredOnly
    ? runs.filter((r) => r.evaluation_score == null)
    : runs;
  const q = query.trim().toLowerCase();
  if (!q) return [...base];
  return base.filter(
    (r) =>
      (r.workflow_name ?? "").toLowerCase().includes(q) ||
      (r.run_id ?? "").toLowerCase().includes(q) ||
      (r.filename ?? "").toLowerCase().includes(q),
  );
}

export interface SearchableRunPickerProps {
  readonly runs: readonly RunSummary[];
  readonly query: string;
  readonly selectedFilename: string | null;
  readonly onSelect: (filename: string | null) => void;
  readonly onSelectRun?: (run: RunSummary | null) => void;
  readonly blockedFilename?: string | null;
  readonly candidateSlot?: "A" | "B";
  readonly emptyText?: string;
  readonly unscoredOnly?: boolean;
  readonly onUnscoredOnlyChange?: (value: boolean) => void;
  readonly showUnscoredFilter?: boolean;
  readonly hasNextPage?: boolean;
  readonly isFetchingNextPage?: boolean;
  readonly onLoadMore?: () => void;
  readonly enableServerSearch?: boolean;
}

interface ServerSearchState {
  query: string;
  items: RunSummary[];
  isLoading: boolean;
}

/**
 * Mounted only when a debounced query has no local matches and older pages
 * exist on the server, avoiding unnecessary useRuns() calls when idle.
 */
function ServerRunSearchBridge({
  query,
  onStateChange,
}: Readonly<{
  query: string;
  onStateChange: React.Dispatch<React.SetStateAction<ServerSearchState | null>>;
}>) {
  const { data, isLoading, isFetching } = useRuns(undefined, {
    q: query,
    live: false,
  });

  useEffect(() => {
    const items = data ?? [];
    const loading = Boolean(isLoading || isFetching);
    onStateChange((prev) => {
      if (
        prev &&
        prev.query === query &&
        prev.isLoading === loading &&
        prev.items.length === items.length &&
        prev.items.every((item, idx) => item.filename === items[idx]?.filename)
      ) {
        return prev;
      }
      return { query, items, isLoading: loading };
    });
  }, [query, data, isLoading, isFetching, onStateChange]);

  return null;
}

/**
 * Reusable human-readable run picker shared by Evaluate and Compare actions.
 * Searches all loaded runs without a hard slice cap, falls back to a debounced
 * server search when no local matches exist, and displays workflow name, short
 * run ID, relative timestamp, and scored grade or Unscored badge.
 */
export default function SearchableRunPicker({
  runs,
  query,
  selectedFilename,
  onSelect,
  onSelectRun,
  blockedFilename = null,
  candidateSlot,
  emptyText = "No runs yet",
  unscoredOnly,
  onUnscoredOnlyChange,
  showUnscoredFilter = true,
  hasNextPage = false,
  isFetchingNextPage = false,
  onLoadMore,
  enableServerSearch = false,
}: SearchableRunPickerProps) {
  const [internalUnscoredOnly, setInternalUnscoredOnly] = useState(false);
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [serverSearchState, setServerSearchState] =
    useState<ServerSearchState | null>(null);
  const isUnscoredOnly = unscoredOnly ?? internalUnscoredOnly;
  const handleUnscoredChange = (next: boolean) => {
    if (onUnscoredOnlyChange) {
      onUnscoredOnlyChange(next);
    } else {
      setInternalUnscoredOnly(next);
    }
  };

  const trimmedQuery = query.trim();
  useEffect(() => {
    if (!trimmedQuery) {
      setDebouncedQuery("");
      setServerSearchState(null);
      return;
    }
    const timer = setTimeout(() => {
      setDebouncedQuery(trimmedQuery);
    }, SERVER_SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [trimmedQuery]);

  const localFilteredRuns = useMemo(
    () => filterRunsByQuery(runs, query, isUnscoredOnly),
    [runs, query, isUnscoredOnly],
  );

  const shouldSearchServer = Boolean(
    enableServerSearch &&
      hasNextPage &&
      debouncedQuery.length > 0 &&
      debouncedQuery === trimmedQuery &&
      localFilteredRuns.length === 0,
  );

  const activeServerState =
    shouldSearchServer && serverSearchState?.query === debouncedQuery
      ? serverSearchState
      : null;

  const serverFilteredRuns = useMemo(() => {
    if (!activeServerState) return [];
    return filterRunsByQuery(activeServerState.items, query, isUnscoredOnly);
  }, [activeServerState, query, isUnscoredOnly]);

  const isSearchingServer =
    shouldSearchServer && (activeServerState === null || activeServerState.isLoading);

  const displayedRuns =
    localFilteredRuns.length > 0 ? localFilteredRuns : serverFilteredRuns;

  const filterLabel = candidateSlot
    ? `Unscored only (Candidate ${candidateSlot})`
    : "Unscored only";

  let listBody: React.ReactNode;
  if (runs.length === 0 && displayedRuns.length === 0) {
    listBody = (
      <div className="px-3.5 py-4 text-xs text-el-muted">{emptyText}</div>
    );
  } else if (displayedRuns.length === 0 && isSearchingServer) {
    listBody = (
      <div className="px-3.5 py-4 text-xs text-el-muted">
        Searching older runs…
      </div>
    );
  } else if (displayedRuns.length === 0) {
    let noMatchMessage: string;
    if (isUnscoredOnly && trimmedQuery) {
      noMatchMessage = `No unscored runs match “${trimmedQuery}”`;
    } else if (isUnscoredOnly) {
      noMatchMessage = "All loaded runs have already been scored";
    } else {
      noMatchMessage = `No runs match “${trimmedQuery}”`;
    }
    listBody = (
      <div className="px-3.5 py-4 text-xs text-el-muted">{noMatchMessage}</div>
    );
  } else {
    listBody = (
      <div className="max-h-44 divide-y divide-el-divider-soft overflow-y-auto">
        {displayedRuns.map((r) => {
          const isSelected = selectedFilename === r.filename;
          const isBlocked =
            blockedFilename != null && r.filename === blockedFilename;
          const shortId = shortRunId(r);
          const isScored = r.evaluation_score != null;
          const grade = isScored
            ? gradeLetter(r.evaluation_grade, r.evaluation_score)
            : null;
          return (
            <button
              key={r.filename}
              type="button"
              aria-pressed={isSelected}
              disabled={isBlocked}
              onClick={() => {
                onSelect(isSelected ? null : r.filename);
                onSelectRun?.(isSelected ? null : r);
              }}
              className={`focus-ring-inset flex min-h-10 w-full items-center justify-between gap-3 px-3 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                isSelected
                  ? "bg-el-accent-soft text-el-ink shadow-[inset_2px_0_0_rgb(var(--el-accent-strong))]"
                  : "text-el-secondary hover:bg-el-subtle hover:text-el-ink"
              }`}
            >
              <span className="min-w-0">
                <span className="block truncate font-mono text-xs text-el-ink">
                  {r.workflow_name ?? "—"}{" "}
                  <span
                    className="text-el-muted"
                    title={r.run_id ?? r.filename}
                  >
                    · {shortId}
                  </span>
                </span>
                <span className="block text-micro tabular-nums text-el-muted">
                  {formatRelativeWhen(r.start_time)}
                </span>
              </span>
              {grade ? (
                <span
                  className={`flex-none rounded border border-current px-1.5 py-0.5 font-display text-micro font-semibold ${gradeColorClass(grade)}`}
                >
                  {grade}
                </span>
              ) : (
                <span className="flex-none rounded border border-el-divider bg-el-subtle px-1.5 py-0.5 text-micro font-medium text-el-muted">
                  Unscored
                </span>
              )}
              {candidateSlot ? (
                <span className="sr-only"> for candidate {candidateSlot}</span>
              ) : null}
            </button>
          );
        })}
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {shouldSearchServer && (
        <ServerRunSearchBridge
          query={debouncedQuery}
          onStateChange={setServerSearchState}
        />
      )}
      {showUnscoredFilter && (
        <label className="inline-flex cursor-pointer select-none items-center gap-2 text-xs text-el-secondary">
          <input
            type="checkbox"
            checked={isUnscoredOnly}
            onChange={(e) => handleUnscoredChange(e.target.checked)}
            aria-label={filterLabel}
            className="focus-ring h-3.5 w-3.5 rounded border-el-control-border accent-el-accent"
          />
          <span>Unscored only</span>
        </label>
      )}
      <div className="overflow-hidden rounded-md border border-el-divider bg-el-canvas">
        {listBody}
        {hasNextPage && onLoadMore && (
          <div className="flex items-center justify-between gap-2 border-t border-el-divider-soft bg-el-subtle/40 px-3 py-2">
            <span className="text-micro tabular-nums text-el-muted">
              {runs.length} runs loaded
            </span>
            <button
              type="button"
              disabled={isFetchingNextPage}
              onClick={() => onLoadMore()}
              className="focus-ring rounded-md border border-el-control-border bg-el-surface px-2.5 py-1 text-micro font-medium text-el-ink transition-colors hover:bg-el-subtle disabled:cursor-not-allowed disabled:opacity-45"
            >
              {isFetchingNextPage ? "Loading…" : "Load more runs"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
