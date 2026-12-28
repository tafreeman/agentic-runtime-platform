import { useMemo } from "react";
import type { RunSummary } from "../../api/types";
import StatusBadge from "../common/StatusBadge";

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
): RunSummary[] {
  const q = query.trim().toLowerCase();
  if (!q) return [...runs];
  return runs.filter(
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
}

/**
 * Reusable human-readable run picker shared by Evaluate and Compare actions.
 * Searches all loaded runs without a hard slice cap and displays workflow name,
 * short run ID, relative timestamp, and status badge instead of raw filenames.
 */
export default function SearchableRunPicker({
  runs,
  query,
  selectedFilename,
  onSelect,
  blockedFilename = null,
  candidateSlot,
  emptyText = "No runs yet",
}: SearchableRunPickerProps) {
  const filteredRuns = useMemo(
    () => filterRunsByQuery(runs, query),
    [runs, query],
  );

  if (runs.length === 0) {
    return (
      <div className="px-4 py-4 text-xs text-el-muted">{emptyText}</div>
    );
  }

  if (filteredRuns.length === 0) {
    return (
      <div className="px-4 py-4 text-xs text-el-muted">
        No runs match &ldquo;{query.trim()}&rdquo;
      </div>
    );
  }

  return (
    <div className="max-h-52 divide-y divide-el-divider-soft overflow-y-auto">
      {filteredRuns.map((r) => {
        const isSelected = selectedFilename === r.filename;
        const isBlocked = blockedFilename != null && r.filename === blockedFilename;
        const shortId = shortRunId(r);
        return (
          <button
            key={r.filename}
            type="button"
            aria-pressed={isSelected}
            disabled={isBlocked}
            onClick={() => onSelect(isSelected ? null : r.filename)}
            className={`focus-ring-inset flex min-h-10 w-full items-center justify-between gap-3 px-4 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
              isSelected
                ? "bg-el-accent-soft text-el-ink shadow-[inset_2px_0_0_rgb(var(--el-accent-strong))]"
                : "text-el-secondary hover:bg-el-subtle hover:text-el-ink"
            }`}
          >
            <span className="flex min-w-0 items-center gap-2.5">
              <span className="truncate font-mono text-xs text-el-ink">
                {r.workflow_name ?? "—"}
              </span>
              <span
                className="flex-none rounded-sm border border-el-divider bg-el-subtle px-1.5 py-0.5 font-mono text-micro text-el-muted"
                title={r.run_id ?? r.filename}
              >
                {shortId}
              </span>
            </span>
            <span className="flex flex-none items-center gap-3">
              <span className="text-micro tabular-nums text-el-muted">
                {relativeWhen(r.start_time)}
              </span>
              <StatusBadge status={r.status} className="flex-none" />
            </span>
            {candidateSlot ? (
              <span className="sr-only"> for candidate {candidateSlot}</span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
