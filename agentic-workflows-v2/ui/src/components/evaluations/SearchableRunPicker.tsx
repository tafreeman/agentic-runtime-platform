import { useMemo, useState } from "react";
import type { RunSummary } from "../../api/types";
import { gradeColorClass, gradeLetter } from "../../lib/grades";

/** Short human-readable run identifier (6-char prefix, never raw filename as primary). */
export function shortRunId(run: Pick<RunSummary, "run_id" | "filename">): string {
  const raw = run.run_id?.trim() || run.filename.replace(/\.json$/i, "");
  return raw.slice(0, 6);
}

/** Relative "12m ago" label for the human-readable run picker. */
export function relativeWhen(iso: string | null | undefined): string {
  if (!iso) return "—";
  const time = new Date(iso).getTime();
  if (Number.isNaN(time)) return "—";
  // Clamp server clock skew: a slightly-future start reads "now", not "-12s ago".
  const s = Math.max(0, Math.floor((Date.now() - time) / 1000));
  if (s < 5) return "now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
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
  readonly blockedFilename?: string | null;
  readonly candidateSlot?: "A" | "B";
  readonly emptyText?: string;
  readonly unscoredOnly?: boolean;
  readonly onUnscoredOnlyChange?: (value: boolean) => void;
  readonly showUnscoredFilter?: boolean;
}

/**
 * Reusable human-readable run picker shared by Evaluate and Compare actions.
 * Searches all loaded runs without a hard slice cap and displays workflow name,
 * short run ID, relative timestamp, and scored grade or Unscored badge.
 */
export default function SearchableRunPicker({
  runs,
  query,
  selectedFilename,
  onSelect,
  blockedFilename = null,
  candidateSlot,
  emptyText = "No runs yet",
  unscoredOnly,
  onUnscoredOnlyChange,
  showUnscoredFilter = true,
}: SearchableRunPickerProps) {
  const [internalUnscoredOnly, setInternalUnscoredOnly] = useState(false);
  const isUnscoredOnly = unscoredOnly ?? internalUnscoredOnly;
  const handleUnscoredChange = (next: boolean) => {
    if (onUnscoredOnlyChange) {
      onUnscoredOnlyChange(next);
    } else {
      setInternalUnscoredOnly(next);
    }
  };

  const filteredRuns = useMemo(
    () => filterRunsByQuery(runs, query, isUnscoredOnly),
    [runs, query, isUnscoredOnly],
  );

  const filterLabel = candidateSlot
    ? `Unscored only (Candidate ${candidateSlot})`
    : "Unscored only";

  let listBody: React.ReactNode;
  if (runs.length === 0) {
    listBody = (
      <div className="px-3.5 py-4 text-xs text-el-muted">{emptyText}</div>
    );
  } else if (filteredRuns.length === 0) {
    const trimmed = query.trim();
    let noMatchMessage: string;
    if (isUnscoredOnly && trimmed) {
      noMatchMessage = `No unscored runs match “${trimmed}”`;
    } else if (isUnscoredOnly) {
      noMatchMessage = "All loaded runs have already been scored";
    } else {
      noMatchMessage = `No runs match “${trimmed}”`;
    }
    listBody = (
      <div className="px-3.5 py-4 text-xs text-el-muted">{noMatchMessage}</div>
    );
  } else {
    listBody = (
      <div className="max-h-44 divide-y divide-el-divider-soft overflow-y-auto">
        {filteredRuns.map((r) => {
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
              onClick={() => onSelect(isSelected ? null : r.filename)}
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
                  {relativeWhen(r.start_time)}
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
      </div>
    </div>
  );
}
