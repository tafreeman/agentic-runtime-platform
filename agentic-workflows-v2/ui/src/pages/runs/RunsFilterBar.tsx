import { useId, type RefObject } from "react";
import { Link } from "react-router-dom";
import { ChevronDown, Download, Search, X } from "lucide-react";
import { LiveStatus } from "../../components/el/LiveStatus";
import { Button } from "../../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../../components/ui/dropdown-menu";
import {
  formatAriaKeyShortcuts,
  useShortcutMode,
} from "../../hooks/useShortcutMode";
import type { RunExportFormat } from "../../api/client";
import type { RunSummary } from "../../api/types";
import {
  DATE_RANGE_FILTERS,
  DATE_RANGE_LABEL,
  STATUS_FILTERS,
  STATUS_FILTER_LABEL,
  type ActiveFilterItem,
  type DateRangeFilter,
  type RunCounts,
  type StatusFilter,
} from "./useRunsFilters";

const selectClass =
  "focus-ring rounded-md border border-el-control-border bg-el-raised px-2 py-1.5 text-xs text-el-ink";

export interface RunsFilterBarProps {
  runs: RunSummary[] | undefined;
  counts: RunCounts;
  hasScopedCounts?: boolean;
  totalMatched?: number;
  filter: StatusFilter;
  onFilterChange: (next: StatusFilter) => void;
  workflowFilter: string;
  onWorkflowFilterChange: (next: string) => void;
  workflowNames: string[];
  dateRange?: DateRangeFilter;
  onDateRangeChange?: (next: DateRangeFilter) => void;
  liveTail: boolean;
  livePaused?: boolean;
  onLiveTailChange: (next: boolean) => void;
  apiDown: boolean;
  isExporting?: boolean;
  onExport?: (format: RunExportFormat) => void;
  query: string;
  onQueryChange: (next: string) => void;
  onClearQuery?: () => void;
  filteredCount: number;
  inputRef: RefObject<HTMLInputElement | null>;
  activeFilters?: readonly ActiveFilterItem[];
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
}

function statusOptionText(
  status: StatusFilter,
  runs: RunSummary[] | undefined,
  counts: RunCounts,
  hasScopedCounts: boolean,
  totalMatched: number | undefined,
  activeFilter: StatusFilter,
): string {
  if (!hasScopedCounts && !runs) return STATUS_FILTER_LABEL[status];
  if (status === "all") {
    if (counts.all !== undefined) {
      return `${STATUS_FILTER_LABEL[status]} · ${counts.all}`;
    }
    const count =
      activeFilter === "all" && totalMatched !== undefined
        ? totalMatched
        : (runs?.length ?? 0);
    return `${STATUS_FILTER_LABEL[status]} · ${count}`;
  }
  return `${STATUS_FILTER_LABEL[status]} · ${counts[status] ?? 0}`;
}

export default function RunsFilterBar({
  runs,
  counts,
  hasScopedCounts = false,
  totalMatched,
  filter,
  onFilterChange,
  workflowFilter,
  onWorkflowFilterChange,
  workflowNames,
  dateRange = "all",
  onDateRangeChange,
  liveTail,
  livePaused = false,
  onLiveTailChange,
  apiDown,
  isExporting = false,
  onExport,
  query,
  onQueryChange,
  onClearQuery,
  filteredCount,
  inputRef,
  activeFilters = [],
  hasActiveFilters = false,
  onClearFilters,
}: RunsFilterBarProps) {
  const triggerReasonId = useId();
  const [shortcutMode] = useShortcutMode();
  const effectiveTotal = totalMatched ?? filteredCount;
  const exportDisabled = apiDown || isExporting || effectiveTotal === 0;
  const showMatchBadge = Boolean(query.trim()) || hasActiveFilters;

  function handleClearSearch(): void {
    if (onClearQuery) {
      onClearQuery();
    } else {
      onQueryChange("");
    }
    inputRef.current?.focus();
  }

  return (
    <>
      {/* Filter row — status/workflow/date selects, live tail, export, trigger run */}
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
                {statusOptionText(
                  f,
                  runs,
                  counts,
                  hasScopedCounts,
                  totalMatched,
                  filter,
                )}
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

        <label className="flex items-center text-micro text-el-muted">
          <span className="sr-only">date range filter</span>
          <select
            value={dateRange}
            onChange={(e) => onDateRangeChange?.(e.target.value as DateRangeFilter)}
            aria-label="Filter by date range"
            className={selectClass}
          >
            {DATE_RANGE_FILTERS.map((range) => (
              <option key={range} value={range}>
                {DATE_RANGE_LABEL[range]}
              </option>
            ))}
          </select>
        </label>

        {/* The whole 36px label is the hit target for the checkbox. */}
        <label
          className="flex min-h-9 cursor-pointer items-center gap-2 text-xs text-el-secondary"
          title={
            livePaused
              ? "Live tail is paused while viewing older pages or a date filter"
              : undefined
          }
        >
          <input
            type="checkbox"
            role="switch"
            checked={liveTail}
            onChange={(e) => onLiveTailChange(e.target.checked)}
            aria-label="Live tail"
            className="focus-ring size-4 accent-el-action"
          />
          <span>
            Live tail
            {livePaused ? (
              <span className="ml-1 text-micro text-el-muted">(paused)</span>
            ) : null}
          </span>
        </label>

        <div className="ml-auto flex items-center gap-2">
          {onExport && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={exportDisabled}
                  title={
                    effectiveTotal === 0 && !apiDown && !isExporting
                      ? "No matching runs to export"
                      : undefined
                  }
                  className="h-9"
                >
                  <Download aria-hidden="true" className="size-3.5" />
                  <span>{isExporting ? "Exporting…" : "Export"}</span>
                  <ChevronDown aria-hidden="true" className="size-3.5" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-40">
                <DropdownMenuItem onSelect={() => onExport("csv")}>
                  Export CSV
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => onExport("json")}>
                  Export JSON
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )}

          {/* Runs start from /workflows. While the API is down the action
              is disabled with a visible reason, matching the dashboard's
              "New run" and the shell banner ("run actions are disabled"). */}
          {apiDown ? (
            <>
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
            </>
          ) : (
            <Button asChild size="sm" className="h-9">
              <Link to="/workflows">Trigger run</Link>
            </Button>
          )}
        </div>
      </div>

      {/* Compact active-filter bar with removable chips and Clear filters */}
      {hasActiveFilters && activeFilters.length > 0 && (
        <div
          className="flex flex-wrap items-center gap-2"
          aria-label="Active filters"
        >
          {activeFilters.map((item) => (
            <span
              key={item.key}
              className="inline-flex items-center gap-1.5 rounded-md border border-el-divider bg-el-raised px-2.5 py-1 text-micro font-medium text-el-ink"
            >
              <span>{item.label}</span>
              <button
                type="button"
                onClick={item.onRemove}
                aria-label={`Remove ${item.label} filter`}
                className="focus-ring inline-flex size-4 items-center justify-center rounded-sm text-el-muted transition-colors hover:text-el-ink"
              >
                <X aria-hidden="true" className="size-3" />
              </button>
            </span>
          ))}
          {onClearFilters && (
            <button
              type="button"
              onClick={onClearFilters}
              className="focus-ring ml-1 rounded-sm px-1.5 py-1 text-micro font-medium text-el-muted transition-colors hover:text-el-ink"
            >
              Clear filters
            </button>
          )}
        </div>
      )}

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
          {showMatchBadge
            ? `${effectiveTotal} match${effectiveTotal === 1 ? "" : "es"}`
            : ""}
        </LiveStatus>
        {query.length > 0 && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={handleClearSearch}
            className="focus-ring inline-flex size-5 flex-none items-center justify-center rounded-sm text-el-muted transition-colors hover:text-el-ink"
          >
            <X aria-hidden="true" className="size-3.5" />
          </button>
        )}
      </div>
    </>
  );
}
