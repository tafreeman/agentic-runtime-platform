import { useEffect, useId, type RefObject } from "react";
import { Link } from "react-router-dom";
import { Search } from "lucide-react";
import { LiveStatus } from "../../components/el/LiveStatus";
import { Button } from "../../components/ui/button";
import { useLiveAnnouncer } from "../../hooks/useLiveAnnouncer";
import {
  formatAriaKeyShortcuts,
  useShortcutMode,
} from "../../hooks/useShortcutMode";
import type { RunSummary } from "../../api/types";
import {
  STATUS_FILTERS,
  STATUS_FILTER_LABEL,
  type RunCounts,
  type StatusFilter,
} from "./useRunsFilters";

const selectClass =
  "focus-ring rounded-md border border-el-control-border bg-el-raised px-2 py-1.5 text-xs text-el-ink";

/** Debounce window for live-region announcements during rapid run search typing. */
const FILTER_ANNOUNCE_DEBOUNCE_MS = 300;

export interface RunsFilterBarProps {
  runs: RunSummary[] | undefined;
  counts: RunCounts;
  filter: StatusFilter;
  onFilterChange: (next: StatusFilter) => void;
  workflowFilter: string;
  onWorkflowFilterChange: (next: string) => void;
  workflowNames: string[];
  liveTail: boolean;
  onLiveTailChange: (next: boolean) => void;
  apiDown: boolean;
  query: string;
  onQueryChange: (next: string) => void;
  filteredCount: number;
  inputRef: RefObject<HTMLInputElement | null>;
}

function statusOptionText(
  status: StatusFilter,
  runs: RunSummary[] | undefined,
  counts: RunCounts,
): string {
  if (!runs) return STATUS_FILTER_LABEL[status];
  const count = status === "all" ? runs.length : counts[status];
  return `${STATUS_FILTER_LABEL[status]} · ${count}`;
}

export default function RunsFilterBar({
  runs,
  counts,
  filter,
  onFilterChange,
  workflowFilter,
  onWorkflowFilterChange,
  workflowNames,
  liveTail,
  onLiveTailChange,
  apiDown,
  query,
  onQueryChange,
  filteredCount,
  inputRef,
}: RunsFilterBarProps) {
  const triggerReasonId = useId();
  const { announce } = useLiveAnnouncer();

  useEffect(() => {
    if (!query) return;
    announce(`${filteredCount} match${filteredCount === 1 ? "" : "es"}`, {
      politeness: "polite",
      debounceMs: FILTER_ANNOUNCE_DEBOUNCE_MS,
    });
  }, [query, filteredCount, announce]);

  const [shortcutMode] = useShortcutMode();
  return (
    <>
      {/* Filter row — status/workflow selects, live tail, trigger run */}
      <div className="flex flex-wrap items-center gap-2.5">
        <label className="flex items-center text-micro text-el-muted">
          <span className="sr-only">status filter</span>
          <select
            value={filter}
            onChange={(e) => onFilterChange(e.target.value as StatusFilter)}
            aria-label="Filter by status"
            className={selectClass}
          >
            {STATUS_FILTERS.map((f) => (
              <option key={f} value={f}>
                {statusOptionText(f, runs, counts)}
              </option>
            ))}
          </select>
        </label>

        <label className="flex items-center text-micro text-el-muted">
          <span className="sr-only">workflow filter</span>
          <select
            value={workflowFilter}
            onChange={(e) => onWorkflowFilterChange(e.target.value)}
            aria-label="Filter by workflow"
            className={selectClass}
          >
            <option value="all">All workflows</option>
            {workflowNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>

        {/* The whole 36px label is the hit target for the checkbox. */}
        <label className="flex min-h-9 cursor-pointer items-center gap-2 text-xs text-el-secondary">
          <input
            type="checkbox"
            role="switch"
            checked={liveTail}
            onChange={(e) => onLiveTailChange(e.target.checked)}
            aria-label="Live tail"
            className="focus-ring size-4 accent-el-action"
          />
          Live tail
        </label>

        {/* Runs start from /workflows. While the API is down the action
            is disabled with a visible reason, matching the dashboard's
            "New run" and the shell banner ("run actions are disabled"). */}
        {apiDown ? (
          <div className="ml-auto flex items-center gap-2.5">
            <p id={triggerReasonId} className="text-micro text-el-muted">
              New runs are unavailable while the API is unreachable.
            </p>
            <Button
              type="button"
              size="sm"
              disabled
              aria-describedby={triggerReasonId}
              className="h-9"
            >
              Trigger run
            </Button>
          </div>
        ) : (
          <Button asChild size="sm" className="ml-auto h-9">
            <Link to="/workflows">Trigger run</Link>
          </Button>
        )}
      </div>

      {/* Search — the ring is drawn on the wrapper (focus-within) so it
          encloses the "/" glyph; the input's own outline is suppressed
          only because the wrapper's full-strength ring replaces it. */}
      <div className="flex items-center gap-2 rounded-md border border-el-control-border bg-el-raised h-10 px-3 focus-within:ring-2 focus-within:ring-el-focus focus-within:ring-offset-2 focus-within:ring-offset-el-canvas">
        <Search aria-hidden="true" className="size-3.5 flex-none text-el-muted" />
        <input
          ref={inputRef}
          type="text"
          aria-label="Search runs by workflow name or run ID"
          aria-keyshortcuts={formatAriaKeyShortcuts("/", shortcutMode)}
          placeholder="Search by workflow or run ID…"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          className="min-h-0 flex-1 self-stretch bg-transparent text-xs text-el-ink outline-none placeholder:text-el-muted"
        />
        <LiveStatus
          as="span"
          tone="status"
          atomic
          className="text-micro tabular-nums text-el-muted"
        >
          {query
            ? `${filteredCount} match${filteredCount === 1 ? "" : "es"}`
            : ""}
        </LiveStatus>
      </div>
    </>
  );
}
