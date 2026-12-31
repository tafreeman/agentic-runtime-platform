/**
 * Shared run display formatters for timestamps, short run IDs, and durations.
 *
 * Keeping these helpers in one module prevents relative-time label drift
 * ("just now" vs "now"), ensures server clock skew is consistently clamped to
 * zero across console views, and avoids duplicated short-ID / seconds logic.
 */

import type { RunSummary } from "../api/types";

export interface RelativeWhenOptions {
  /** String returned when the timestamp is missing or unparseable. Defaults to `"—"`. */
  fallback?: string;
  /** Reference timestamp in epoch milliseconds. Defaults to `Date.now()`. */
  now?: number;
}

/**
 * Format an ISO timestamp as a compact relative age ("just now", "12s ago",
 * "5m ago", "2h ago", "3d ago"). Negative clock skew (a server timestamp
 * slightly ahead of the client clock) is clamped to zero so it reads
 * "just now" instead of a negative duration.
 */
export function formatRelativeWhen(
  iso: string | null | undefined,
  options?: RelativeWhenOptions,
): string {
  const fallback = options?.fallback ?? "—";
  if (!iso) return fallback;
  const time = new Date(iso).getTime();
  if (Number.isNaN(time)) return fallback;
  const now = options?.now ?? Date.now();
  const s = Math.max(0, Math.floor((now - time) / 1000));
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

/**
 * Extract up to 10 characters from the final delimiter-separated segment of a
 * run's `run_id` (falling back to `filename`).
 */
export function shortId(
  run: Pick<RunSummary, "filename"> & { run_id?: RunSummary["run_id"] },
): string {
  const id = run.run_id ?? run.filename;
  const parts = id.split(/[-_/]/);
  return (parts.at(-1) ?? id).slice(0, 10);
}

/**
 * Format a duration in milliseconds as seconds with two decimal places
 * (e.g. `1380` -> `"1.38s"`). Returns `"0.00s"` for missing or `NaN` inputs.
 */
export function formatSeconds(ms: number | null | undefined): string {
  if (ms == null || Number.isNaN(ms)) return "0.00s";
  return `${(ms / 1000).toFixed(2)}s`;
}
