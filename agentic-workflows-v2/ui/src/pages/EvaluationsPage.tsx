import { Fragment, type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowUpRight, ChevronDown, ChevronRight, Link2, Search, X } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { evaluateRun } from "../api/client";
import type { RunDetail, RunSummary } from "../api/types";
import { useRunDetail, useRuns } from "../hooks/useRuns";
import { useApiAvailability } from "../hooks/useApiAvailability";
import { describeApiError, formatApiError } from "../lib/apiErrors";
import BTopBar from "../components/layout/BTopBar";
import { LiveStatus } from "../components/el/LiveStatus";
import StatusBadge from "../components/common/StatusBadge";
import BAsciiBar from "../components/common/BAsciiBar";
import EmptyState from "../components/states/EmptyState";
import NoData from "../components/states/NoData";
import InlineError from "../components/states/InlineError";
import EvaluationRubricAccordion from "../components/evaluations/EvaluationRubricAccordion";
import RunComparePanel from "../components/evaluations/RunComparePanel";
import SearchableRunPicker, {
  filterRunsByQuery,
  shortRunId,
} from "../components/evaluations/SearchableRunPicker";
import {
  gradeColorClass,
  gradeLetter,
  isPassingScore,
  scoreToPercent,
} from "../lib/grades";

/** Semantic BAsciiBar colors used for score thresholds. */
type BarColor = "success" | "warning" | "danger";

/** Ledger band chrome shared across the screen: 8px radius, hairline, surface. */
const BAND_CLASS = "rounded-lg border border-el-divider bg-el-surface";

/** Letter-grade tier scale shown beside the scorecard grade. */
const TIER_SCALE = ["S", "A", "B", "C", "D", "F"] as const;

/** Default number of evaluation history rows shown per page. */
const HISTORY_PAGE_SIZE = 10;

/**
 * Pass/review/fail for a run, preferring grade over raw percent — as a
 * shared status-marker value ("passed" / "review" / "failed").
 */
function passStatusFor(
  grade: string | null | undefined,
  pct: number,
): "passed" | "review" | "failed" {
  if (grade) {
    // Same pass rule as isPassingScore (S/A/B pass).
    if (grade === "S" || grade === "A" || grade === "B") return "passed";
    if (grade === "C") return "review";
    return "failed";
  }
  return pct >= 75 ? "passed" : "failed";
}

/** Threshold-based bar color: green ≥75%, amber ≥50%, else red. */
function rateBarColor(ratio: number): BarColor {
  if (ratio >= 0.75) return "success";
  if (ratio >= 0.5) return "warning";
  return "danger";
}

/** Convert a full RunDetail payload into a RunSummary row when it has an evaluation score. */
function runDetailToSummary(
  detail: RunDetail,
  fallbackFilename: string,
): RunSummary | null {
  const evalData = detail.extra?.evaluation;
  const score = evalData?.weighted_score ?? evalData?.overall_score ?? null;
  if (score == null) return null;
  return {
    filename: fallbackFilename,
    run_id: detail.run_id ?? null,
    workflow_name: detail.workflow_name ?? null,
    status: detail.status ?? null,
    success_rate: detail.success_rate ?? null,
    total_duration_ms: detail.total_duration_ms ?? null,
    step_count: detail.step_count ?? null,
    failed_step_count: detail.failed_step_count ?? null,
    start_time: detail.start_time ?? null,
    end_time: detail.end_time ?? null,
    evaluation_score: score,
    evaluation_grade: evalData?.grade ?? null,
  };
}

type ActionDrawer = "evaluate" | "compare";

const HEADER_BTN_BASE =
  "focus-ring inline-flex min-h-9 items-center justify-center rounded-md px-3.5 py-1.5 text-xs font-medium transition-colors";
const HEADER_BTN_PRIMARY =
  `${HEADER_BTN_BASE} bg-el-action text-el-action-ink hover:bg-el-action/90`;
const HEADER_BTN_PRIMARY_ACTIVE =
  `${HEADER_BTN_PRIMARY} ring-2 ring-el-accent ring-offset-1 ring-offset-el-canvas`;
const HEADER_BTN_SECONDARY_BASE =
  `${HEADER_BTN_BASE} border bg-el-surface text-el-ink`;
const HEADER_BTN_SECONDARY =
  `${HEADER_BTN_SECONDARY_BASE} border-el-control-border hover:bg-el-subtle`;
const HEADER_BTN_SECONDARY_ACTIVE =
  `${HEADER_BTN_SECONDARY_BASE} border-el-accent-strong hover:bg-el-accent-soft`;

export default function EvaluationsPage() {
  const {
    data: runs,
    isLoading,
    isError,
    error,
    refetch,
    hasNextPage = false,
    fetchNextPage,
    isFetchingNextPage = false,
    totalMatched,
  } = useRuns();
  const [searchParams, setSearchParams] = useSearchParams();
  const runParam = searchParams.get("run");
  const [expandedFilename, setExpandedFilename] = useState<string | null>(null);
  const [dismissedBannerRun, setDismissedBannerRun] = useState<string | null>(
    null,
  );
  const [selectedRunFilename, setSelectedRunFilename] = useState<string | null>(
    null,
  );
  const [activeDrawer, setActiveDrawer] = useState<ActionDrawer | null>(null);
  const [evaluateQuery, setEvaluateQuery] = useState("");
  const [historyQuery, setHistoryQuery] = useState("");
  const [historyPage, setHistoryPage] = useState(1);
  const lastSyncedRunRef = useRef<string | null>(null);
  const queryClient = useQueryClient();
  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const apiDownReasonId = useId();
  // A failed refetch keeps the last good list; only a failure with nothing to
  // show replaces the page body.
  const loadFailure = isError ? describeApiError(error) : null;

  const evaluatedRuns = useMemo(
    () => (runs ?? []).filter((r) => r.evaluation_score != null),
    [runs],
  );

  const loadedRunMatch = useMemo(
    () =>
      runParam
        ? ((runs ?? []).find(
            (r) => r.filename === runParam || r.run_id === runParam,
          ) ?? null)
        : null,
    [runs, runParam],
  );

  const shouldFetchDeepLink = Boolean(
    runParam && !isLoading && runs !== undefined && !loadedRunMatch,
  );

  const deepLinkQuery = useRunDetail(
    shouldFetchDeepLink ? (runParam ?? undefined) : undefined,
  );

  const deepLinkedRun = useMemo(() => {
    if (!shouldFetchDeepLink || !runParam || !deepLinkQuery.data) return null;
    const summary = runDetailToSummary(deepLinkQuery.data, runParam);
    if (!summary) return null;
    // Deduplicate if a loaded run already matches the resolved run_id or filename.
    const alreadyLoaded = (runs ?? []).some(
      (r) =>
        r.filename === summary.filename ||
        (summary.run_id != null && r.run_id === summary.run_id),
    );
    return alreadyLoaded ? null : summary;
  }, [shouldFetchDeepLink, runParam, deepLinkQuery.data, runs]);

  const tableEvaluatedRuns = useMemo(
    () => (deepLinkedRun ? [deepLinkedRun, ...evaluatedRuns] : evaluatedRuns),
    [deepLinkedRun, evaluatedRuns],
  );

  useEffect(() => {
    if (!runParam) {
      if (lastSyncedRunRef.current !== null) {
        lastSyncedRunRef.current = null;
        setExpandedFilename(null);
      }
      return;
    }
    const matchIndex = tableEvaluatedRuns.findIndex(
      (r) => r.filename === runParam || r.run_id === runParam,
    );
    if (matchIndex === -1) return;
    const matchedRun = tableEvaluatedRuns[matchIndex]!;
    if (lastSyncedRunRef.current === runParam) {
      // Keep the accordion open if a later page replaces the fallback filename
      // with the canonical filename from the paginated list.
      if (expandedFilename === runParam && matchedRun.filename !== runParam) {
        setExpandedFilename(matchedRun.filename);
      }
      return;
    }
    lastSyncedRunRef.current = runParam;
    setExpandedFilename(matchedRun.filename);
    setHistoryPage(Math.floor(matchIndex / HISTORY_PAGE_SIZE) + 1);
  }, [runParam, tableEvaluatedRuns, expandedFilename]);

  const clearRunParam = () => {
    lastSyncedRunRef.current = null;
    setExpandedFilename(null);
    setDismissedBannerRun(null);
    setSearchParams(
      (prev) => {
        const updated = new URLSearchParams(prev);
        updated.delete("run");
        return updated;
      },
      { replace: true },
    );
  };

  const handleLoadMoreRuns = () => {
    if (typeof fetchNextPage === "function") {
      void fetchNextPage();
    }
  };

  const toggleExpandedRun = (filename: string) => {
    const next = expandedFilename === filename ? null : filename;
    lastSyncedRunRef.current = next;
    setExpandedFilename(next);
    setSearchParams(
      (prev) => {
        const updated = new URLSearchParams(prev);
        if (next) {
          updated.set("run", next);
        } else {
          updated.delete("run");
        }
        return updated;
      },
      { replace: true },
    );
  };

  const filteredEvaluatedRuns = useMemo(
    () => filterRunsByQuery(tableEvaluatedRuns, historyQuery),
    [tableEvaluatedRuns, historyQuery],
  );

  const totalHistoryPages = Math.max(
    1,
    Math.ceil(filteredEvaluatedRuns.length / HISTORY_PAGE_SIZE),
  );
  const currentHistoryPage = Math.min(historyPage, totalHistoryPages);
  const historyStartIndex = (currentHistoryPage - 1) * HISTORY_PAGE_SIZE;
  const pagedEvaluatedRuns = useMemo(
    () =>
      filteredEvaluatedRuns.slice(
        historyStartIndex,
        historyStartIndex + HISTORY_PAGE_SIZE,
      ),
    [filteredEvaluatedRuns, historyStartIndex],
  );

  const evalMutation = useMutation({
    mutationFn: (filename: string) => evaluateRun(filename),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["runs"] });
      queryClient.invalidateQueries({ queryKey: ["run-evaluation"] });
    },
  });

  const closeDrawer = () => {
    setActiveDrawer(null);
    evalMutation.reset();
  };

  const toggleDrawer = (drawer: ActionDrawer) => {
    const next = activeDrawer === drawer ? null : drawer;
    if (next !== "evaluate") {
      evalMutation.reset();
    }
    setActiveDrawer(next);
  };

  const handleSelectRun = (filename: string | null) => {
    setSelectedRunFilename(filename);
    evalMutation.reset();
  };

  // Score histogram — 20 buckets 0..100
  const histogram = useMemo(() => {
    const buckets = new Array<number>(20).fill(0);
    evaluatedRuns.forEach((r) => {
      const normalized = scoreToPercent(r.evaluation_score) ?? 0;
      const idx = Math.min(19, Math.max(0, Math.floor(normalized / 5)));
      buckets[idx] = (buckets[idx] ?? 0) + 1;
    });
    return buckets;
  }, [evaluatedRuns]);
  const maxBucket = Math.max(1, ...histogram);

  const histogramMeta = useMemo(() => {
    let failCount = 0;
    let reviewCount = 0;
    let passCount = 0;
    const nonZeroBuckets: Array<{
      index: number;
      range: string;
      count: number;
      band: "failing" | "review" | "passing";
    }> = [];

    histogram.forEach((count, i) => {
      const mid = i * 5 + 2.5;
      let band: "failing" | "review" | "passing";
      if (mid < 50) {
        failCount += count;
        band = "failing";
      } else if (mid < 75) {
        reviewCount += count;
        band = "review";
      } else {
        passCount += count;
        band = "passing";
      }
      if (count > 0) {
        nonZeroBuckets.push({
          index: i,
          range: `${i * 5}–${i * 5 + 5}`,
          count,
          band,
        });
      }
    });

    const total = evaluatedRuns.length;
    const summary = `Score distribution across ${total} evaluated ${total === 1 ? "run" : "runs"}: ${passCount} passing (75–100), ${reviewCount} review (50–74), ${failCount} failing (0–49).`;
    return { summary, nonZeroBuckets };
  }, [histogram, evaluatedRuns.length]);

  // Pass rate by workflow — pass = S/A/B grade or normalized score ≥ 75
  // (shared isPassingScore handles the 0..1 vs 0..100 normalization).
  const workflowPassRate = useMemo(() => {
    const map = new Map<string, { total: number; pass: number }>();
    evaluatedRuns.forEach((r) => {
      const key = r.workflow_name ?? "unknown";
      const entry = map.get(key) ?? { total: 0, pass: 0 };
      entry.total += 1;
      if (isPassingScore(r.evaluation_grade, r.evaluation_score)) {
        entry.pass += 1;
      }
      map.set(key, entry);
    });
    return Array.from(map.entries()).map(([name, v]) => ({
      name,
      rate: v.pass / v.total,
      total: v.total,
    }));
  }, [evaluatedRuns]);

  // Mean score across evaluated runs, surfaced as the scorecard headline grade.
  const overall = useMemo(() => {
    if (evaluatedRuns.length === 0) return { pct: 0, grade: "—" };
    const sum = evaluatedRuns.reduce(
      (acc, r) => acc + (scoreToPercent(r.evaluation_score) ?? 0),
      0,
    );
    const pct = sum / evaluatedRuns.length;
    return { pct, grade: gradeLetter(null, pct) ?? "—" };
  }, [evaluatedRuns]);

  const loadedRunCount = runs?.length ?? 0;
  const scopeCountText =
    totalMatched != null
      ? `${evaluatedRuns.length} graded in latest ${loadedRunCount} of ${totalMatched} runs`
      : `${evaluatedRuns.length} graded in latest ${loadedRunCount} runs`;

  let deepLinkBanner: ReactNode = null;
  if (runParam && !isLoading && runs !== undefined) {
    if (shouldFetchDeepLink && deepLinkQuery.isLoading) {
      deepLinkBanner = (
        <div
          role="status"
          aria-label="Linked run status"
          className="flex flex-col gap-3 rounded-lg border border-el-divider border-l-4 border-l-el-ink bg-el-surface px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex items-center gap-2.5 text-el-ink">
            <Link2 aria-hidden="true" className="size-4 flex-none text-el-muted" />
            <span>
              Loading linked run{" "}
              <span className="font-mono font-medium">{runParam}</span>…
            </span>
          </div>
          <button
            type="button"
            onClick={clearRunParam}
            className="focus-ring self-start rounded text-xs font-medium text-el-muted hover:text-el-ink sm:self-auto"
          >
            Dismiss
          </button>
        </div>
      );
    } else if (deepLinkedRun && dismissedBannerRun !== runParam) {
      const displayId = deepLinkedRun.run_id ?? runParam;
      deepLinkBanner = (
        <div
          role="status"
          aria-label="Linked run status"
          className="flex flex-col gap-3 rounded-lg border border-el-divider border-l-4 border-l-el-ink bg-el-surface px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex items-center gap-2.5 text-el-ink">
            <Link2 aria-hidden="true" className="size-4 flex-none text-el-muted" />
            <span>
              Linked run{" "}
              <span className="font-mono font-medium">{displayId}</span> is older
              than the latest{" "}
              <span className="tabular-nums">{loadedRunCount}</span> runs — loaded
              directly from history.
            </span>
          </div>
          <div className="flex items-center gap-4 flex-none">
            <Link
              to={`/runs/${encodeURIComponent(deepLinkedRun.filename)}`}
              className="focus-ring rounded font-medium text-el-ink hover:underline"
            >
              Open run
            </Link>
            <button
              type="button"
              onClick={() => setDismissedBannerRun(runParam)}
              className="focus-ring rounded font-medium text-el-muted hover:text-el-ink"
            >
              Dismiss
            </button>
          </div>
        </div>
      );
    } else if (
      (loadedRunMatch && loadedRunMatch.evaluation_score == null) ||
      (shouldFetchDeepLink && deepLinkQuery.data && !deepLinkedRun)
    ) {
      const targetFilename = loadedRunMatch?.filename ?? runParam;
      const displayId =
        loadedRunMatch?.run_id ?? deepLinkQuery.data?.run_id ?? runParam;
      deepLinkBanner = (
        <div
          role="status"
          aria-label="Linked run status"
          className="flex flex-col gap-3 rounded-lg border border-el-divider border-l-4 border-l-el-warning bg-el-surface px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex items-center gap-2.5 text-el-ink">
            <Link2 aria-hidden="true" className="size-4 flex-none text-el-muted" />
            <span>
              Linked run{" "}
              <span className="font-mono font-medium">{displayId}</span> has not
              been evaluated yet.
            </span>
          </div>
          <div className="flex items-center gap-4 flex-none">
            <Link
              to={`/runs/${encodeURIComponent(targetFilename)}`}
              className="focus-ring rounded font-medium text-el-ink hover:underline"
            >
              Open run
            </Link>
            <button
              type="button"
              onClick={clearRunParam}
              className="focus-ring rounded font-medium text-el-muted hover:text-el-ink"
            >
              Dismiss
            </button>
          </div>
        </div>
      );
    } else if (shouldFetchDeepLink && deepLinkQuery.isError) {
      const errInfo = describeApiError(deepLinkQuery.error);
      const isNotFound =
        /404|not found/i.test(String(deepLinkQuery.error)) ||
        /not found/i.test(errInfo.summary);
      deepLinkBanner = (
        <div
          role="status"
          aria-label="Linked run status"
          className="flex flex-col gap-3 rounded-lg border border-el-divider border-l-4 border-l-el-danger bg-el-surface px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex items-center gap-2.5 text-el-ink">
            <Link2 aria-hidden="true" className="size-4 flex-none text-el-muted" />
            <span>
              {isNotFound ? (
                <>
                  Linked run{" "}
                  <span className="font-mono font-medium">{runParam}</span> was
                  not found — it may have been deleted or the link is invalid.
                </>
              ) : (
                <>
                  Could not load linked run{" "}
                  <span className="font-mono font-medium">{runParam}</span>:{" "}
                  {errInfo.summary}.
                </>
              )}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-3 flex-none">
            <Link
              to={`/runs/${encodeURIComponent(runParam)}`}
              className="focus-ring rounded font-medium text-el-ink hover:underline"
            >
              Open run
            </Link>
            {hasNextPage && (
              <button
                type="button"
                disabled={isFetchingNextPage}
                onClick={handleLoadMoreRuns}
                className="focus-ring rounded-md border border-el-control-border bg-el-surface px-2.5 py-1 text-xs font-medium text-el-ink transition-colors hover:bg-el-subtle disabled:cursor-not-allowed disabled:opacity-45"
              >
                {isFetchingNextPage ? "Loading…" : "Load more runs"}
              </button>
            )}
            <button
              type="button"
              onClick={clearRunParam}
              className="focus-ring rounded font-medium text-el-muted hover:text-el-ink"
            >
              Dismiss
            </button>
          </div>
        </div>
      );
    }
  }

  let pickerEmptyText = "runs unavailable";
  if (isLoading) pickerEmptyText = "loading runs…";
  else if (runs) pickerEmptyText = "no runs yet — run a workflow, then score it here";

  let mainContent: ReactNode;
  if (isLoading) {
    mainContent = (
      <div className="flex justify-center p-12 text-xs text-el-muted">
        Loading evaluations...
      </div>
    );
  } else if (loadFailure && !runs) {
    // The shell's offline banner already announces an unreachable API; keep
    // this to a quiet note instead of a second alert.
    mainContent = loadFailure.unreachable ? (
      <p className="py-6 text-center text-xs text-el-muted">
        Evaluations can't load while the API is unreachable.
      </p>
    ) : (
      <InlineError
        message={`failed to load evaluations: ${formatApiError(error)}`}
        onRetry={() => refetch()}
      />
    );
  } else if (tableEvaluatedRuns.length === 0) {
    mainContent = (
      <EmptyState
        entity="evaluated runs"
        action={
          <div className="flex flex-wrap items-center justify-center gap-3">
            {hasNextPage && (
              <button
                type="button"
                disabled={isFetchingNextPage}
                onClick={handleLoadMoreRuns}
                className="focus-ring rounded-md border border-el-control-border bg-el-surface px-3 py-1.5 text-xs font-medium text-el-ink transition-colors hover:bg-el-subtle disabled:cursor-not-allowed disabled:opacity-45"
              >
                {isFetchingNextPage ? "Loading…" : "Load more runs"}
              </button>
            )}
            <Link
              to="/workflows"
              className="focus-ring inline-flex min-h-9 items-center text-xs font-medium text-el-ink underline underline-offset-2 hover:text-el-accent-strong"
            >
              Run a workflow with evaluation →
            </Link>
          </div>
        }
      />
    );
  } else {
    const gradeAccent = gradeColorClass(overall.grade);
    mainContent = (
      <>
        {/* Scorecard + side panels */}
        <div className="grid grid-cols-1 gap-[18px] lg:grid-cols-[1.1fr_1fr]">
          {/* Scorecard: big letter grade + tier scale + distribution dimensions */}
          <section className={BAND_CLASS} aria-label="scorecard">
            <div className="flex items-baseline justify-between gap-3 p-[20px] pb-0">
              <h2 className="m-0 font-sans text-[15px] font-semibold text-el-ink">Scorecard</h2>
              <span className="text-xs tabular-nums text-el-muted">
                {hasNextPage
                  ? scopeCountText
                  : `${evaluatedRuns.length} runs scored · automated grading`}
              </span>
            </div>

            <div className="flex items-center gap-5 p-[20px]">
              <div
                className={`flex h-24 w-24 flex-none flex-col items-center justify-center rounded-lg border border-current bg-el-subtle ${gradeAccent}`}
              >
                <span className="font-display text-[48px] font-bold leading-none">
                  {overall.grade}
                </span>
                <span className="mt-0.5 text-micro text-el-secondary tabular-nums">
                  {overall.pct.toFixed(1)}
                </span>
              </div>
              <div className="flex-1">
                <div className="text-[14px] font-semibold text-el-ink">
                  Multidimensional score
                </div>
                <p className="mt-1.5 text-micro leading-relaxed text-el-muted">
                  {hasNextPage
                    ? "Average score across loaded graded runs. Grades S, A, and B pass."
                    : "Average score across all graded runs. Grades S, A, and B pass."}
                </p>
                <div aria-label="Grade tiers" className="mt-3 flex gap-1.5">
                  {TIER_SCALE.map((letter) => (
                    <span
                      key={letter}
                      className={`flex h-6 w-6 items-center justify-center rounded-md border border-current text-micro font-semibold ${gradeColorClass(letter)}`}
                    >
                      {letter}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            {/* Score distribution — 20 buckets */}
            <div className="border-t border-el-divider-soft p-[20px]">
              <div className="mb-3 flex items-baseline justify-between gap-3">
                <h3 className="m-0 font-sans text-xs font-semibold text-el-ink">Score distribution</h3>
                <span className="text-micro text-el-muted">20 buckets of 5 points</span>
              </div>
              <div
                role="img"
                aria-label={histogramMeta.summary}
                className="flex h-20 items-end gap-[3px]"
              >
                {histogram.map((c, i) => {
                  const h = (c / maxBucket) * 100;
                  const mid = i * 5 + 2.5;
                  let color: string;
                  // Same thresholds as the pass-rate bars: <50 fail,
                  // 50–75 needs review, ≥75 pass.
                  if (mid < 50) {
                    color = "bg-el-danger";
                  } else if (mid < 75) {
                    color = "bg-el-warning";
                  } else {
                    color = "bg-el-success";
                  }
                  return (
                    <div
                      key={`histogram-${i}-${c}`}
                      aria-hidden="true"
                      className="flex h-full flex-1 flex-col justify-end"
                      title={`${i * 5}–${i * 5 + 5}: ${c} run${c === 1 ? "" : "s"}`}
                    >
                      {c > 0 ? (
                        <div className={color} style={{ height: `${h}%` }} />
                      ) : (
                        <div className="h-[2px] bg-el-divider-soft" />
                      )}
                    </div>
                  );
                })}
              </div>
              <ul className="sr-only" aria-label="Score distribution buckets">
                {histogramMeta.nonZeroBuckets.map((bucket) => (
                  <li key={bucket.index}>
                    {bucket.range}: {bucket.count} {bucket.count === 1 ? "run" : "runs"} ({bucket.band})
                  </li>
                ))}
              </ul>
              <div
                aria-hidden="true"
                className="mt-2 flex justify-between text-micro tabular-nums text-el-muted"
              >
                <span>0</span>
                <span>50</span>
                <span>100</span>
              </div>
            </div>
          </section>

          {/* Side column: pass rate by workflow */}
          <div className="flex flex-col gap-[18px]">
            <section
              className={`${BAND_CLASS} p-[18px]`}
              aria-label="pass rate by workflow"
            >
              <h2 className="m-0 mb-1 font-sans text-[15px] font-semibold text-el-ink">
                Pass rate by workflow
              </h2>
              <div className="mb-3 text-xs text-el-muted">
                Pass = grade S, A or B; ungraded runs pass at 75 or more
              </div>
              {workflowPassRate.length === 0 && (
                <div className="text-xs text-el-muted">no data</div>
              )}
              <div className="space-y-2">
                {workflowPassRate.map((w) => (
                  <div key={w.name}>
                    <div className="flex items-center justify-between gap-2 text-micro text-el-secondary">
                      <span className="truncate font-mono">{w.name}</span>
                      <span className="flex-none tabular-nums">
                        {(w.rate * 100).toFixed(0)}%{" "}
                        <span className="text-el-muted">of {w.total}</span>
                      </span>
                    </div>
                    <div className="mt-0.5">
                      <BAsciiBar
                        value={w.rate}
                        width={22}
                        color={rateBarColor(w.rate)}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        </div>

        {/* Recent evaluations table */}
        <section className={BAND_CLASS} aria-label="recent evaluations">
          <div className="flex flex-col gap-3 border-b border-el-divider-soft p-[18px] pb-3 sm:flex-row sm:items-center sm:justify-between">
            <h2 className="m-0 font-sans text-[15px] font-semibold text-el-ink">
              Recent evaluations
            </h2>
            <div className="relative w-full sm:w-60">
              <Search
                size={14}
                aria-hidden="true"
                className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-el-muted"
              />
              <input
                type="text"
                value={historyQuery}
                onChange={(e) => {
                  setHistoryQuery(e.target.value);
                  setHistoryPage(1);
                }}
                placeholder="Filter evaluations..."
                aria-label="Filter evaluations by workflow or run ID"
                className="focus-ring h-8 min-h-0 w-full rounded-md border border-el-control-border bg-el-subtle pr-2.5 pl-8 text-xs text-el-ink placeholder:text-el-muted focus:bg-el-surface"
              />
            </div>
          </div>
          {/* relative: sr-only (absolute) header text must be contained by
              the scroller, or it escapes and widens the page on phones. */}
          <div className="relative overflow-x-auto">
            <table className="w-full text-micro">
              <thead>
                <tr className="border-b border-el-divider text-left text-micro font-semibold uppercase tracking-[0.5px] text-el-muted">
                  <th className="px-3 py-2">Workflow</th>
                  <th className="w-[60px] px-3 py-2 text-right">Score</th>
                  <th className="w-[160px] px-3 py-2">
                    <span className="sr-only">Score bar</span>
                  </th>
                  <th className="w-[60px] px-3 py-2">Grade</th>
                  <th className="w-[96px] px-3 py-2">Result</th>
                  <th className="w-[110px] px-3 py-2">When</th>
                  <th className="w-[88px] px-3 py-2 text-right">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {pagedEvaluatedRuns.length === 0 ? (
                  <tr>
                    <td
                      colSpan={7}
                      className="px-3 py-6 text-center text-xs text-el-muted"
                    >
                      No evaluations match &ldquo;{historyQuery.trim()}&rdquo;
                    </td>
                  </tr>
                ) : (
                  pagedEvaluatedRuns.map((run) => {
                    const pct = scoreToPercent(run.evaluation_score) ?? 0;
                    const grade = run.evaluation_grade;
                    const passStatus = passStatusFor(grade, pct);
                    const isExpanded = expandedFilename === run.filename;
                    const isDeepLinkedRow =
                      deepLinkedRun != null &&
                      run.filename === deepLinkedRun.filename;

                    return (
                      <Fragment key={run.filename}>
                        <tr
                          className={`cursor-pointer border-b border-el-divider-soft transition-colors hover:bg-el-subtle ${
                            isDeepLinkedRow ? "bg-el-subtle/70" : ""
                          }`}
                          onClick={() => toggleExpandedRun(run.filename)}
                        >
                          <td className="truncate px-3 py-2 font-mono text-el-ink">
                            <span className="inline-flex items-center gap-2">
                              {isDeepLinkedRow && (
                                <span
                                  aria-hidden="true"
                                  className="h-1.5 w-1.5 flex-none rounded-full bg-el-ink"
                                />
                              )}
                              <span>{run.workflow_name}</span>
                            </span>
                          </td>
                          <td className="px-3 py-2 text-right tabular-nums text-el-ink">
                            {pct.toFixed(1)}
                          </td>
                          <td className="px-3 py-2">
                            <BAsciiBar
                              value={Math.max(0, Math.min(1, pct / 100))}
                              width={20}
                              color={rateBarColor(pct / 100)}
                            />
                          </td>
                          <td className="px-3 py-2">
                            <span
                              className={`font-display font-semibold ${gradeColorClass(grade)}`}
                            >
                              {gradeLetter(grade, run.evaluation_score) ?? "—"}
                            </span>
                          </td>
                          <td className="px-3 py-2">
                            <StatusBadge status={passStatus} />
                          </td>
                          <td className="px-3 py-2 text-el-muted">
                            {run.start_time
                              ? new Date(run.start_time).toLocaleString(
                                  undefined,
                                  {
                                    month: "short",
                                    day: "numeric",
                                    hour: "numeric",
                                    minute: "2-digit",
                                  },
                                )
                              : "—"}
                          </td>
                          <td className="px-3 py-2 text-right">
                            <Link
                              to={`/runs/${run.filename}`}
                              aria-label={`Open run ${run.run_id ?? run.filename}`}
                              title="Open full run page"
                              className="focus-ring inline-flex min-h-9 min-w-9 items-center justify-center rounded-md text-el-secondary hover:bg-el-hover hover:text-el-ink"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <ArrowUpRight aria-hidden="true" className="size-4" />
                            </Link>
                            <button
                              type="button"
                              className="focus-ring ml-1 inline-flex min-h-9 min-w-9 items-center justify-center rounded-md text-el-secondary transition-colors hover:bg-el-hover hover:text-el-ink"
                              aria-label={`Rubric for ${run.workflow_name ?? run.filename}`}
                              aria-expanded={isExpanded}
                              onClick={(e) => {
                                e.stopPropagation();
                                toggleExpandedRun(run.filename);
                              }}
                            >
                              {isExpanded ? (
                                <ChevronDown aria-hidden="true" className="size-4" />
                              ) : (
                                <ChevronRight aria-hidden="true" className="size-4" />
                              )}
                            </button>
                          </td>
                        </tr>
                        {isExpanded && (
                          <tr>
                            <td
                              colSpan={7}
                              className="border-b border-el-divider-soft bg-el-subtle px-3 py-2"
                            >
                              <EvaluationRubricAccordion
                                filename={run.filename}
                              />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-el-divider-soft bg-el-subtle/40 px-[18px] py-3 text-xs text-el-muted">
            <span className="tabular-nums">
              {filteredEvaluatedRuns.length === 0
                ? hasNextPage
                  ? `Showing 0 of 0 loaded · ${loadedRunCount}${totalMatched != null ? ` of ${totalMatched}` : ""} runs fetched`
                  : "Showing 0 of 0"
                : hasNextPage
                  ? `Showing ${historyStartIndex + 1}–${Math.min(
                      historyStartIndex + HISTORY_PAGE_SIZE,
                      filteredEvaluatedRuns.length,
                    )} of ${filteredEvaluatedRuns.length} loaded · ${loadedRunCount}${totalMatched != null ? ` of ${totalMatched}` : ""} runs fetched`
                  : `Showing ${historyStartIndex + 1}–${Math.min(
                      historyStartIndex + HISTORY_PAGE_SIZE,
                      filteredEvaluatedRuns.length,
                    )} of ${filteredEvaluatedRuns.length}`}
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={currentHistoryPage <= 1}
                onClick={() => setHistoryPage((p) => Math.max(1, p - 1))}
                className="focus-ring rounded-md border border-el-control-border bg-el-surface px-2.5 py-1 text-xs text-el-ink transition-colors hover:bg-el-subtle disabled:cursor-not-allowed disabled:opacity-45"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={currentHistoryPage >= totalHistoryPages}
                onClick={() =>
                  setHistoryPage((p) => Math.min(totalHistoryPages, p + 1))
                }
                className="focus-ring rounded-md border border-el-control-border bg-el-surface px-2.5 py-1 text-xs text-el-ink transition-colors hover:bg-el-subtle disabled:cursor-not-allowed disabled:opacity-45"
              >
                Next
              </button>
              {hasNextPage && (
                <button
                  type="button"
                  disabled={isFetchingNextPage}
                  onClick={handleLoadMoreRuns}
                  className="focus-ring ml-1 rounded-md border border-el-control-border bg-el-surface px-2.5 py-1 text-xs font-medium text-el-ink transition-colors hover:bg-el-subtle disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {isFetchingNextPage ? "Loading…" : "Load more runs"}
                </button>
              )}
            </div>
          </div>
        </section>
      </>
    );
  }

  const evalMatchesSelection =
    selectedRunFilename != null &&
    evalMutation.variables === selectedRunFilename;

  const scoredRun =
    evalMatchesSelection && evalMutation.isSuccess
      ? (runs?.find((r) => r.filename === evalMutation.variables) ?? null)
      : null;
  const scoredRunWorkflow =
    evalMutation.data?.workflow_name ?? scoredRun?.workflow_name ?? null;
  const scoredRunShortId =
    evalMatchesSelection && evalMutation.variables
      ? shortRunId({
          run_id: evalMutation.data?.run_id ?? scoredRun?.run_id ?? null,
          filename: evalMutation.data?.filename ?? evalMutation.variables,
        })
      : null;
  const scoredRunLabel = scoredRunWorkflow
    ? `${scoredRunWorkflow} · ${scoredRunShortId}`
    : scoredRunShortId;

  const evalSuccessMessage =
    evalMatchesSelection && evalMutation.isSuccess
      ? evalMutation.data?.evaluation
        ? `Scored ${evalMutation.data.evaluation.weighted_score.toFixed(1)} · ${evalMutation.data.evaluation.grade}${scoredRunLabel ? ` (${scoredRunLabel})` : ""}`
        : `Scored — refresh to see details${scoredRunLabel ? ` (${scoredRunLabel})` : ""}`
      : null;

  const showEvalError = evalMatchesSelection && evalMutation.isError;

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="evaluations" />

      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-6xl space-y-[18px] p-6">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h1 className="font-display text-[28px] font-semibold tracking-[-0.5px] text-el-ink">
                Evaluations
              </h1>
              <p className="mt-1 text-xs text-el-muted">
                {runs && hasNextPage ? (
                  <>
                    <span className="tabular-nums">{scopeCountText}</span> ·
                    automated grading across workflows
                  </>
                ) : (
                  <>
                    <span className="tabular-nums">
                      {runs ? evaluatedRuns.length : <NoData />}
                    </span>{" "}
                    runs scored · automated grading across workflows
                  </>
                )}
              </p>
            </div>
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                aria-expanded={activeDrawer === "evaluate"}
                onClick={() => toggleDrawer("evaluate")}
                className={
                  activeDrawer === "evaluate"
                    ? HEADER_BTN_PRIMARY_ACTIVE
                    : HEADER_BTN_PRIMARY
                }
              >
                Evaluate run
              </button>
              <button
                type="button"
                aria-expanded={activeDrawer === "compare"}
                onClick={() => toggleDrawer("compare")}
                className={
                  activeDrawer === "compare"
                    ? HEADER_BTN_SECONDARY_ACTIVE
                    : HEADER_BTN_SECONDARY
                }
              >
                Compare runs
              </button>
            </div>
          </div>

          <LiveStatus tone="status" className="sr-only">
            {evalSuccessMessage}
          </LiveStatus>

          {/* Elevated action drawer: Evaluate run / Compare runs above Scorecard */}
          <section
            className={`relative overflow-hidden ${BAND_CLASS}`}
            aria-label="evaluation actions"
            hidden={activeDrawer === null}
          >
            {/* The page's single accent emphasis: a rail on the actions band. */}
            <div
              className="absolute inset-x-0 top-0 h-[3px] bg-el-accent"
              aria-hidden="true"
            />
            <div className="flex items-center justify-between border-b border-el-divider-soft px-5 pt-3.5 pb-2.5">
              <h2 className="m-0 font-sans text-xs font-semibold uppercase tracking-wider text-el-muted">
                {activeDrawer === "compare" ? "Compare runs" : "Evaluate run"}
              </h2>
              <button
                type="button"
                onClick={closeDrawer}
                aria-label={
                  activeDrawer === "compare"
                    ? "Close compare runs panel"
                    : "Close evaluate run panel"
                }
                className="focus-ring inline-flex h-6 w-6 items-center justify-center rounded text-el-muted transition-colors hover:bg-el-subtle hover:text-el-ink"
              >
                <X aria-hidden="true" className="size-4" />
              </button>
            </div>

            <div hidden={activeDrawer !== "evaluate"}>
              <div className="space-y-3 p-4 sm:p-5">
                <div className="relative w-full sm:max-w-sm">
                  <Search
                    size={14}
                    aria-hidden="true"
                    className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-el-muted"
                  />
                  <input
                    type="text"
                    value={evaluateQuery}
                    onChange={(e) => setEvaluateQuery(e.target.value)}
                    placeholder="Search runs by workflow or ID…"
                    aria-label="Search runs by workflow or ID"
                    className="focus-ring h-8 min-h-0 w-full rounded-md border border-el-control-border bg-el-surface pr-2.5 pl-8 text-xs text-el-ink placeholder:text-el-muted"
                  />
                </div>
                <SearchableRunPicker
                  runs={runs ?? []}
                  query={evaluateQuery}
                  selectedFilename={selectedRunFilename}
                  emptyText={pickerEmptyText}
                  onSelect={handleSelectRun}
                  hasNextPage={hasNextPage}
                  isFetchingNextPage={isFetchingNextPage}
                  onLoadMore={handleLoadMoreRuns}
                  enableServerSearch
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-el-divider-soft bg-el-subtle/30 px-5 py-3">
                <div className="min-w-0 flex-1">
                  <p className="text-xs text-el-muted">
                    Uses the workflow&apos;s default rubric and the judge model
                    configured on the server.
                  </p>
                  {apiDown && (
                    <p
                      id={apiDownReasonId}
                      className="mt-1 text-micro text-el-muted"
                    >
                      {apiDownReason}
                    </p>
                  )}
                  {!apiDown &&
                    !selectedRunFilename &&
                    !evalMutation.isPending && (
                      <p className="mt-1 text-micro text-el-muted">
                        Pick a run to score it.
                      </p>
                    )}
                  {evalSuccessMessage && (
                    <div className="mt-1 text-micro text-el-success">
                      {evalSuccessMessage}
                    </div>
                  )}
                  {showEvalError && (
                    <div
                      role="alert"
                      className="mt-1 text-micro text-el-danger"
                    >
                      <span className="block">
                        Evaluation failed:{" "}
                        {describeApiError(evalMutation.error).summary}
                      </span>
                      <span className="block text-el-secondary">
                        {describeApiError(evalMutation.error).remedy}
                      </span>
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  disabled={
                    !selectedRunFilename || evalMutation.isPending || apiDown
                  }
                  onClick={() =>
                    selectedRunFilename &&
                    evalMutation.mutate(selectedRunFilename)
                  }
                  aria-describedby={apiDown ? apiDownReasonId : undefined}
                  className="focus-ring flex min-h-9 flex-none items-center justify-center rounded-md bg-el-action px-4 py-2 text-xs font-semibold text-el-action-ink transition-colors hover:bg-el-action/90 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {evalMutation.isPending ? "Scoring…" : "Evaluate run"}
                </button>
              </div>
            </div>

            {/* Stays mounted so Candidate A/B selections survive switching drawers. */}
            <div hidden={activeDrawer !== "compare"}>
              <RunComparePanel
                runs={runs ?? []}
                isOpen={activeDrawer === "compare"}
                hasNextPage={hasNextPage}
                isFetchingNextPage={isFetchingNextPage}
                onLoadMore={handleLoadMoreRuns}
                enableServerSearch
              />
            </div>
          </section>

          {deepLinkBanner}

          {loadFailure && runs && (
            <p className="text-xs text-el-muted" role="status">
              Showing the last loaded evaluations — refresh failed:{" "}
              {loadFailure.unreachable
                ? "the API is unreachable."
                : formatApiError(error)}
            </p>
          )}

          {mainContent}
        </div>
      </div>
    </div>
  );
}
