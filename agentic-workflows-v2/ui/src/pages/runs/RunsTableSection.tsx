import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import DurationDisplay from "../../components/common/DurationDisplay";
import StatusBadge from "../../components/common/StatusBadge";
import { Button } from "../../components/ui/button";
import { Checkbox } from "../../components/ui/checkbox";
import { gradeColorClass, gradeLetter } from "../../lib/grades";
import type { RunSummary } from "../../api/types";

/** Dense in-row link: visually small, ::after widens the hit area to ≥36px. */
const ROW_LINK_HIT = "relative after:absolute after:-inset-x-1 after:-inset-y-3";
/** Same vertical expansion for the row's inspect button (no horizontal bleed). */
const ROW_ID_HIT = "relative after:absolute after:inset-x-0 after:-inset-y-3";

const SKELETON_KEYS = ["sk-0", "sk-1", "sk-2", "sk-3", "sk-4"] as const;

function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "—";
  // Clamp: a start time slightly ahead of this machine's clock (server skew)
  // reads "just now", never a negative "-12s ago".
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

function runId(run: RunSummary): string {
  return run.run_id ?? run.filename;
}

function shortId(run: RunSummary): string {
  const id = runId(run);
  const parts = id.split(/[-_/]/);
  return (parts.at(-1) ?? id).slice(0, 10);
}

function rowRailClass(
  isSelected: boolean,
  isCompareChecked: boolean,
  isFocused: boolean
): string {
  // State-bearing rail: accent-strong (plain accent is
  // under 3:1 on the light canvas, doc §4.2).
  if (isSelected || isCompareChecked) return "bg-el-accent-strong";
  if (isFocused) return "bg-el-faint";
  return "bg-transparent";
}

interface WorkflowCellProps {
  workflowName: string | null | undefined;
  compact: boolean;
}

function WorkflowCell({ workflowName, compact }: WorkflowCellProps) {
  if (!workflowName) return <>—</>;
  if (compact) return <span className="truncate font-mono">{workflowName}</span>;
  return (
    <Link
      to={`/workflows/${encodeURIComponent(workflowName)}`}
      onClick={(e) => e.stopPropagation()}
      className={`focus-ring min-w-0 rounded-sm font-mono underline-offset-2 hover:text-el-accent-strong hover:underline ${ROW_LINK_HIT}`}
    >
      <span className="block truncate">{workflowName}</span>
    </Link>
  );
}

interface RunsTableRowProps {
  run: RunSummary;
  index: number;
  gridCols: string;
  compact: boolean;
  isSelected: boolean;
  isCompareChecked: boolean;
  compareDisabled: boolean;
  isFocused: boolean;
  inspectorId: string;
  onSelectRun: (run: RunSummary, index: number) => void;
  onFocusRow: (index: number) => void;
  onToggleCompare?: (run: RunSummary) => void;
}

function RunsTableRow({
  run,
  index,
  gridCols,
  compact,
  isSelected,
  isCompareChecked,
  compareDisabled,
  isFocused,
  inspectorId,
  onSelectRun,
  onFocusRow,
  onToggleCompare,
}: RunsTableRowProps) {
  const grade = gradeLetter(run.evaluation_grade, run.evaluation_score);
  const scoreClass = gradeColorClass(grade);
  const id = runId(run);

  return (
    <div
      role="row"
      aria-current={isSelected ? "true" : undefined}
      onClick={() => onSelectRun(run, index)}
      className={`relative grid cursor-pointer ${gridCols} min-h-14 items-center gap-3 border-b border-el-divider-soft px-[18px] py-[13px] text-xs transition-colors last:border-b-0 hover:bg-el-hover ${
        isSelected
          ? "bg-el-subtle"
          : isCompareChecked
            ? "bg-el-accent-soft/50"
            : ""
      }`}
    >
      {/* Selection/focus indicator: inset rail — vermilion
          when selected or checked for compare, faint ink when merely the j/k cursor. */}
      <span
        aria-hidden="true"
        className={`absolute inset-y-0 left-0 w-0.5 ${rowRailClass(isSelected, isCompareChecked, isFocused)}`}
      />
      {/* RUN — optional compare checkbox plus the row's primary control (inspect)
          and deep link to the full page. The id truncates inside the button
          (min-w-0 + flex-1); no overflow clipping on the cell, which would clip
          the ::after hit areas back to the 16px text box. */}
      <div role="cell" className="flex min-w-0 items-center gap-2">
        {onToggleCompare ? (
          <span
            onClick={(e) => e.stopPropagation()}
            className="relative z-10 flex flex-none items-center"
          >
            <Checkbox
              checked={isCompareChecked}
              disabled={compareDisabled}
              aria-label={`Select run ${id} for comparison`}
              title={
                compareDisabled
                  ? "Select up to 2 runs to compare"
                  : isCompareChecked
                    ? `Remove ${id} from comparison`
                    : `Select ${id} for comparison`
              }
              onCheckedChange={() => onToggleCompare(run)}
            />
          </span>
        ) : null}
        <button
          type="button"
          aria-label={`Inspect run ${id}`}
          data-inspect-run={run.filename}
          aria-expanded={isSelected}
          aria-controls={isSelected ? inspectorId : undefined}
          title={id}
          onFocus={() => onFocusRow(index)}
          onClick={(e) => {
            e.stopPropagation();
            onSelectRun(run, index);
          }}
          className={`focus-ring min-w-0 flex-1 rounded-sm text-left font-mono text-micro text-el-ink underline-offset-2 hover:underline ${ROW_ID_HIT}`}
        >
          <span className="block truncate">{id}</span>
        </button>
        <Link
          to={`/runs/${encodeURIComponent(run.filename)}`}
          onClick={(e) => e.stopPropagation()}
          aria-label={`Open run ${shortId(run)}`}
          title="Open full run page"
          className="focus-ring relative inline-flex size-6 flex-none items-center justify-center rounded-sm text-el-muted after:absolute after:inset-x-0 after:-inset-y-2 hover:text-el-accent-strong"
        >
          <ArrowUpRight aria-hidden="true" className="size-3.5" />
        </Link>
      </div>
      <div role="cell" className="flex min-w-0 items-baseline text-el-ink">
        <WorkflowCell workflowName={run.workflow_name} compact={compact} />
      </div>
      <div role="cell" className="min-w-0">
        <StatusBadge status={run.status} />
      </div>
      <div role="cell" className="text-right tabular-nums text-el-secondary">
        <DurationDisplay ms={run.total_duration_ms} />
      </div>
      {!compact && (
        <>
          <div role="cell" className="text-right tabular-nums text-el-secondary">
            {run.step_count ?? "—"}
            {run.failed_step_count ? (
              <span className="text-el-danger">
                /{run.failed_step_count}
                <span className="sr-only"> failed</span>
              </span>
            ) : null}
          </div>
          <div role="cell" className={`text-center font-semibold ${scoreClass}`}>
            {grade ?? "—"}
          </div>
          <div role="cell" className="text-right text-micro tabular-nums text-el-muted">
            {formatWhen(run.start_time)}
          </div>
        </>
      )}
    </div>
  );
}

export interface RunsTableSectionProps {
  isLoading: boolean;
  runs: RunSummary[];
  selectedFilename: string | null;
  cursor: number;
  emptyMessage: string;
  inspectorId: string;
  onSelectRun: (run: RunSummary, index: number) => void;
  onFocusRow: (index: number) => void;
  /** Filenames currently checked for two-run comparison (max 2). */
  compareFilenames?: readonly string[];
  /** Toggles a run in/out of the two-run comparison selection. */
  onToggleCompare?: (run: RunSummary) => void;
  /** Forces the compact 4-column layout when a side drawer (e.g. trace diff) is open. */
  compact?: boolean;
  /** Whether any filter or search query is currently active. */
  hasActiveFilters?: boolean;
  /** Resets all active filters and search query. */
  onClearFilters?: () => void;
}

export default function RunsTableSection({
  isLoading,
  runs,
  selectedFilename,
  cursor,
  emptyMessage,
  inspectorId,
  onSelectRun,
  onFocusRow,
  compareFilenames = [],
  onToggleCompare,
  compact: compactOverride,
  hasActiveFilters = false,
  onClearFilters,
}: RunsTableSectionProps) {
  if (isLoading) {
    return (
      <div className="space-y-[2px]">
        {SKELETON_KEYS.map((skKey) => (
          <div
            key={skKey}
            className="h-12 animate-pulse rounded-md border border-el-divider bg-el-surface"
          />
        ))}
      </div>
    );
  }

  const compact = compactOverride ?? selectedFilename !== null;
  const compareSet = new Set(compareFilenames);
  const compareFull = compareSet.size >= 2;
  // Column order mirrors the design kit's runs table (RUN first, WHEN last);
  // the grid narrows to the four identity columns while the inspector or trace
  // diff drawer is open. Narrow viewports scroll the table horizontally inside
  // its own box (never the page); the min-width keeps every column legible.
  const gridCols = compact
    ? "min-w-[380px] grid-cols-[minmax(125px,1fr)_minmax(72px,0.75fr)_84px_56px]"
    : "min-w-[680px] grid-cols-[minmax(150px,1fr)_1.4fr_92px_76px_56px_56px_72px]";

  return (
    <div
      role="table"
      aria-label="Runs"
      aria-rowcount={runs.length + 1}
      // relative: keeps sr-only (absolute) cell text inside the
      // horizontal scroller instead of widening the page.
      className="relative overflow-x-auto rounded-lg border border-el-divider bg-el-surface"
    >
      {/* Column headers — RUN-first order per the design kit; narrows
          when a run is selected, mirroring the row grid swap below. */}
      <div role="rowgroup">
        <div
          role="row"
          className={`grid ${gridCols} gap-3 border-b border-el-divider px-[18px] py-[11px] text-micro font-semibold uppercase tracking-[0.8px] text-el-muted`}
        >
          <span role="columnheader">Run</span>
          <span role="columnheader">Workflow</span>
          <span role="columnheader">Status</span>
          <span role="columnheader" className="text-right">Duration</span>
          {!compact && (
            <>
              {/* DESIGN-GAP: design ref shows SPANS/ROUTE columns; the
                  runs list exposes step counts and eval grade instead,
                  so Steps/Score stand in until the backend surfaces
                  span totals and route data. */}
              <span role="columnheader" className="text-right">Steps</span>
              <span role="columnheader" className="text-center">Score</span>
              <span role="columnheader" className="text-right">When</span>
            </>
          )}
        </div>
      </div>

      <div role="rowgroup">
        {runs.length === 0 ? (
          <div role="row">
            <div
              role="cell"
              className="flex flex-col items-center justify-center gap-3 px-[18px] py-10 text-center text-xs text-el-muted"
            >
              <span>{emptyMessage}</span>
              {hasActiveFilters && onClearFilters && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={onClearFilters}
                >
                  Clear filters
                </Button>
              )}
            </div>
          </div>
        ) : (
          runs.map((run, index) => {
            const isCompareChecked = compareSet.has(run.filename);
            return (
              <RunsTableRow
                key={run.filename}
                run={run}
                index={index}
                gridCols={gridCols}
                compact={compact}
                isSelected={selectedFilename === run.filename}
                isCompareChecked={isCompareChecked}
                compareDisabled={compareFull && !isCompareChecked}
                isFocused={index === cursor}
                inspectorId={inspectorId}
                onSelectRun={onSelectRun}
                onFocusRow={onFocusRow}
                onToggleCompare={onToggleCompare}
              />
            );
          })
        )}
      </div>
    </div>
  );
}
