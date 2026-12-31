import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import {
  useBulkCancelRuns,
  useBulkDeleteRuns,
  useRuns,
  useRunsSummary,
} from "../hooks/useRuns";
import { useHotkeys } from "../hooks/useHotkeys";
import { hasOpenOverlay, isInOverlay } from "../components/el/keyboardGuards";
import { formatShortcutHint, useShortcutMode } from "../hooks/useShortcutMode";
import { useApiAvailability } from "../hooks/useApiAvailability";
import {
  exportRuns,
  triggerBlobDownload,
  type RunExportFormat,
} from "../api/client";
import BTopBar from "../components/layout/BTopBar";
import Scoreline from "../components/common/Scoreline";
import { toastFailure } from "../components/common/toastError";
import InlineError from "../components/states/InlineError";
import NoData from "../components/states/NoData";
import RunDetailPanel from "../components/runs/RunDetailPanel";
import RunTraceDiffDrawer from "../components/runs/RunTraceDiffDrawer";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../components/ui/alert-dialog";
import { Button } from "../components/ui/button";
import type { BulkRunActionResponse, RunSummary } from "../api/types";
import {
  STATUS_FILTER_LABEL,
  useRunsFilters,
  type StatusFilter,
} from "./runs/useRunsFilters";
import RunsFilterBar from "./runs/RunsFilterBar";
import RunsTableSection from "./runs/RunsTableSection";
import BulkActionToolbar from "./runs/BulkActionToolbar";
import BulkResultBanner, {
  type BulkActionBannerState,
} from "./runs/BulkResultBanner";

interface BulkCancelSnapshot {
  targetIds: string[];
  skippedNonActiveCount: number;
}

/** True when focus sits on a control that handles Enter itself. */
function isInteractiveFocus(el: Element | null): boolean {
  if (!el || el === document.body || el === document.documentElement) return false;
  const tag = el.tagName.toLowerCase();
  return (
    tag === "input" ||
    tag === "textarea" ||
    tag === "select" ||
    tag === "button" ||
    tag === "a" ||
    (el as HTMLElement).isContentEditable
  );
}

function formatAvgDuration(avgMs: number | null | undefined): ReactNode {
  if (avgMs == null || !Number.isFinite(avgMs)) return <NoData />;
  return avgMs >= 1000 ? `${(avgMs / 1000).toFixed(1)}s` : `${Math.round(avgMs)}ms`;
}

function formatScopeFacetList(facets: readonly string[]): string {
  if (facets.length === 0) return "";
  if (facets.length === 1) return facets[0]!;
  if (facets.length === 2) return `${facets[0]} and ${facets[1]}`;
  return `${facets.slice(0, -1).join(", ")}, and ${facets[facets.length - 1]}`;
}

function buildScorelineScopeLabel(
  serverWorkflow: string | undefined,
  since: string | undefined,
  debouncedQuery: string,
  statusFilter: StatusFilter,
): string {
  const facets: string[] = [];
  if (serverWorkflow) facets.push("workflow");
  if (since) facets.push("date");
  if (debouncedQuery) facets.push("search");

  const base =
    facets.length > 0
      ? `Filtered scope · ${formatScopeFacetList(facets)}`
      : "All runs";

  if (statusFilter !== "all") {
    return `${base} · table narrowed to ${STATUS_FILTER_LABEL[statusFilter].toLowerCase()}`;
  }
  return base;
}

function isRunActive(run: RunSummary): boolean {
  const status = (run.status ?? "").trim().toLowerCase();
  return status === "running" || status === "pending" || status === "in_progress";
}

function isRunFailed(run: RunSummary): boolean {
  const status = (run.status ?? "").trim().toLowerCase();
  return status === "failed" || status === "error";
}

function formatBulkSelectionBreakdown(selectedRuns: readonly RunSummary[]): string {
  let active = 0;
  let failed = 0;
  for (const run of selectedRuns) {
    if (isRunActive(run)) active += 1;
    else if (isRunFailed(run)) failed += 1;
  }
  const parts: string[] = [];
  if (active > 0) parts.push(`${active} active`);
  if (failed > 0) parts.push(`${failed} failed`);
  return parts.join(", ");
}

function notifyBulkResult(
  verb: "Cancelled" | "Deleted",
  result: BulkRunActionResponse,
): void {
  const parts: string[] = [];
  if (result.succeeded_count > 0) {
    parts.push(
      `${verb} ${result.succeeded_count} run${result.succeeded_count === 1 ? "" : "s"}`,
    );
  }
  if (result.skipped_count > 0) {
    parts.push(`${result.skipped_count} skipped`);
  }
  if (result.failed_count > 0) {
    parts.push(`${result.failed_count} failed`);
  }
  const message =
    parts.length > 0 ? `${parts.join(", ")}.` : `No runs were ${verb.toLowerCase()}.`;

  if (result.failed_count > 0) {
    toast.warning(message);
  } else if (result.succeeded_count > 0) {
    toast.success(message);
  } else {
    toast.info(message);
  }
}

export default function RunsPage() {
  const [liveTail, setLiveTail] = useState(true);
  const [isExporting, setIsExporting] = useState(false);
  const [cancelSnapshot, setCancelSnapshot] = useState<BulkCancelSnapshot | null>(
    null,
  );
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [bulkResultBanner, setBulkResultBanner] =
    useState<BulkActionBannerState | null>(null);
  const { data: summary } = useRunsSummary();
  const { apiDown } = useApiAvailability();
  const bulkCancelMutation = useBulkCancelRuns();
  const bulkDeleteMutation = useBulkDeleteRuns();
  const [shortcutMode] = useShortcutMode();
  const filterHint = formatShortcutHint("/", shortcutMode);
  const inspectorId = useId();
  const [selected, setSelected] = useState<RunSummary | null>(null);
  const [selectedRuns, setSelectedRuns] = useState<RunSummary[]>([]);
  const [comparePair, setComparePair] = useState<{ runA: string; runB: string } | null>(null);
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const compareButtonRef = useRef<HTMLButtonElement>(null);
  const compareReturnFocusRef = useRef<HTMLElement | null>(null);
  const diffAsideRef = useRef<HTMLElement>(null);

  // Maintain filter state first so server-side queries receive active filters.
  const [serverRuns, setServerRuns] = useState<RunSummary[] | undefined>(undefined);
  const {
    filter,
    setFilter,
    workflowFilter,
    setWorkflowFilter,
    dateRange,
    setDateRange,
    since,
    query,
    setQuery,
    clearQuery,
    debouncedQuery,
    workflowNames,
    filtered,
    counts,
    emptyMessage,
    hasActiveFilters,
    activeFilters,
    clearFilters,
  } = useRunsFilters(serverRuns, summary?.workflows);

  const serverWorkflow = workflowFilter === "all" ? undefined : workflowFilter;
  const hasScopedSummaryFilters = Boolean(
    serverWorkflow || debouncedQuery || since,
  );
  const { data: scopedSummaryData } = useRunsSummary(
    hasScopedSummaryFilters
      ? {
          workflow: serverWorkflow,
          q: debouncedQuery || undefined,
          since,
        }
      : undefined,
  );
  const scopedSummary = hasScopedSummaryFilters ? scopedSummaryData : summary;
  const statusCounts = scopedSummary
    ? {
        all: scopedSummary.total_runs ?? 0,
        success: scopedSummary.success ?? 0,
        failed: scopedSummary.failed ?? 0,
        running: scopedSummary.running ?? 0,
        cancelled: scopedSummary.cancelled ?? 0,
      }
    : counts;

  const runQueryOptions = {
    live: liveTail,
    ...(filter !== "all" ? { status: filter } : {}),
    ...(debouncedQuery ? { q: debouncedQuery } : {}),
    ...(since ? { since } : {}),
  };

  const {
    data: runs,
    isLoading,
    isError,
    error,
    refetch,
    totalMatched,
    hasNextPage,
    fetchNextPage,
    isFetchingNextPage,
    livePaused,
  } = useRuns(serverWorkflow, runQueryOptions);

  useEffect(() => {
    setServerRuns(runs);
  }, [runs]);

  // Keep checked rows synchronized with the latest loaded run list so deleted
  // rows drop out and status changes (e.g. running -> cancelled) stay accurate.
  useEffect(() => {
    if (!runs) return;
    const byFilename = new Map(runs.map((r) => [r.filename, r]));
    setSelectedRuns((prev) => {
      if (prev.length === 0) return prev;
      let changed = false;
      const next: RunSummary[] = [];
      for (const item of prev) {
        const updated = byFilename.get(item.filename);
        if (!updated) {
          changed = true;
          continue;
        }
        if (updated !== item) changed = true;
        next.push(updated);
      }
      return changed ? next : prev;
    });
  }, [runs]);

  async function handleExport(format: RunExportFormat): Promise<void> {
    setIsExporting(true);
    try {
      const result = await exportRuns(format, {
        workflow: serverWorkflow,
        status: filter !== "all" ? filter : undefined,
        q: query.trim() || undefined,
        since,
      });
      triggerBlobDownload(result.blob, result.filename);
      if (result.truncated) {
        toast.warning(
          `Export capped at 5,000 runs (${result.totalMatched?.toLocaleString() ?? "more"} matched). Narrow filters for a complete export.`,
        );
      } else {
        const exportedCount = result.totalMatched ?? filtered.length;
        toast.success(
          `Exported ${exportedCount.toLocaleString()} run${exportedCount === 1 ? "" : "s"} as ${format.toUpperCase()}.`,
        );
      }
    } catch (err) {
      toastFailure(err);
    } finally {
      setIsExporting(false);
    }
  }

  // Keep the keyboard cursor in range whenever the filtered set shrinks/grows
  // (e.g. a status filter or search query change), so `j`/`k` never point past
  // the end of the visible rows.
  useEffect(() => {
    setCursor((c) => Math.min(c, Math.max(0, filtered.length - 1)));
  }, [filtered.length]);

  // Selecting a run opens the inspector aside. (The CLI has no command for
  // browsing or inspecting recorded runs, so the CLI strip shows no
  // equivalent for this page rather than an invented one.)
  function selectRun(run: RunSummary, index: number): void {
    setComparePair(null);
    setSelected(run);
    setCursor(index);
  }

  function toggleSelectRun(run: RunSummary): void {
    setSelectedRuns((prev) => {
      if (prev.some((r) => r.filename === run.filename)) {
        return prev.filter((r) => r.filename !== run.filename);
      }
      return [...prev, run];
    });
  }

  function toggleSelectAllRuns(): void {
    const filteredFilenames = new Set(filtered.map((r) => r.filename));
    setSelectedRuns((prev) => {
      const allFilteredSelected =
        filtered.length > 0 &&
        filtered.every((r) => prev.some((s) => s.filename === r.filename));
      if (allFilteredSelected) {
        return prev.filter((r) => !filteredFilenames.has(r.filename));
      }
      const existing = new Set(prev.map((r) => r.filename));
      const additions = filtered.filter((r) => !existing.has(r.filename));
      return [...prev, ...additions];
    });
  }

  function swapCompareSelection(): void {
    if (selectedRuns.length !== 2) return;
    const [first, second] = selectedRuns;
    setSelectedRuns([second!, first!]);
    setComparePair((pair) =>
      pair &&
      ((pair.runA === first!.filename && pair.runB === second!.filename) ||
        (pair.runA === second!.filename && pair.runB === first!.filename))
        ? { runA: pair.runB, runB: pair.runA }
        : pair,
    );
  }

  function swapComparePair(): void {
    if (!comparePair) return;
    const currentPair = comparePair;
    setComparePair((prev) => (prev ? { runA: prev.runB, runB: prev.runA } : prev));
    setSelectedRuns((prev) => {
      if (prev.length !== 2) return prev;
      const [first, second] = prev;
      if (first!.filename === currentPair.runA && second!.filename === currentPair.runB) {
        return [second!, first!];
      }
      return prev;
    });
  }

  function clearSelection(): void {
    setSelectedRuns([]);
  }

  function openCompareDrawer(runA: string, runB: string): void {
    const active = document.activeElement;
    compareReturnFocusRef.current =
      active instanceof HTMLElement && active !== document.body ? active : null;
    setComparePair({ runA, runB });
  }

  function closeCompareDrawer(): void {
    setComparePair(null);
    requestAnimationFrame(() => {
      const target = compareReturnFocusRef.current;
      compareReturnFocusRef.current = null;
      // "Compare with parent" sits in the inspector, which unmounts while the
      // drawer is open, so the button to return to is a new element.
      const parentButton = asideRef.current?.querySelector<HTMLElement>(
        "[data-compare-with-parent]",
      );
      if (target?.isConnected) {
        target.focus();
      } else if (parentButton) {
        parentButton.focus();
      } else if (compareButtonRef.current?.isConnected) {
        compareButtonRef.current.focus();
      } else {
        inputRef.current?.focus();
      }
    });
  }

  function openCompareSelected(): void {
    if (selectedRuns.length !== 2) return;
    setSelected(null);
    openCompareDrawer(selectedRuns[0]!.filename, selectedRuns[1]!.filename);
  }

  const activeSelectedRuns = selectedRuns.filter(isRunActive);
  const deletableSelectedRuns = selectedRuns.filter((run) => !isRunActive(run));
  const isBulkMutating =
    bulkCancelMutation.isPending || bulkDeleteMutation.isPending;

  function openBulkCancelDialog(): void {
    if (activeSelectedRuns.length === 0 || apiDown || isBulkMutating) return;
    setCancelSnapshot({
      targetIds: activeSelectedRuns.map((run) => run.run_id ?? run.filename),
      skippedNonActiveCount: selectedRuns.length - activeSelectedRuns.length,
    });
  }

  function applyBulkResultBanner(
    action: "cancel" | "delete",
    result: BulkRunActionResponse,
  ): void {
    const hasIssues =
      (result.skipped?.length ?? 0) > 0 ||
      (result.failed?.length ?? 0) > 0 ||
      result.skipped_count > 0 ||
      result.failed_count > 0;
    setBulkResultBanner(hasIssues ? { action, result } : null);
  }

  async function handleConfirmBulkCancel(): Promise<void> {
    if (
      !cancelSnapshot ||
      cancelSnapshot.targetIds.length === 0 ||
      apiDown ||
      isBulkMutating
    ) {
      return;
    }
    const { targetIds } = cancelSnapshot;
    setCancelSnapshot(null);
    try {
      const result = await bulkCancelMutation.mutateAsync(targetIds);
      applyBulkResultBanner("cancel", result);
      notifyBulkResult("Cancelled", result);
      if (result.failed_count > 0) {
        const failedIds = new Set(result.failed.map((item) => item.id));
        setSelectedRuns((prev) =>
          prev.filter((run) => failedIds.has(run.run_id ?? run.filename)),
        );
      } else {
        setSelectedRuns([]);
      }
    } catch (err) {
      toastFailure(err);
    }
  }

  async function handleConfirmBulkDelete(): Promise<void> {
    if (deletableSelectedRuns.length === 0 || apiDown || isBulkMutating) return;
    // Send only what the dialog said would go. An active run can finish between
    // the click and the request, and the server would then delete it too.
    const targetFilenames = deletableSelectedRuns.map((run) => run.filename);
    setDeleteDialogOpen(false);
    try {
      const result = await bulkDeleteMutation.mutateAsync(targetFilenames);
      applyBulkResultBanner("delete", result);
      notifyBulkResult("Deleted", result);
      const deletedIds = new Set(result.succeeded.map((item) => item.id));
      if (selected && deletedIds.has(selected.filename)) {
        setSelected(null);
      }
      if (
        comparePair &&
        (deletedIds.has(comparePair.runA) || deletedIds.has(comparePair.runB))
      ) {
        setComparePair(null);
      }
      if (result.failed_count > 0) {
        const failedIds = new Set(result.failed.map((item) => item.id));
        setSelectedRuns((prev) => prev.filter((run) => failedIds.has(run.filename)));
      } else {
        setSelectedRuns([]);
      }
    } catch (err) {
      toastFailure(err);
    }
  }

  const loadedFailedRuns = (() => {
    if (!bulkResultBanner || !runs) return [];
    const failedIds = new Set(
      (bulkResultBanner.result.failed ?? []).map((item) => item.id),
    );
    if (failedIds.size === 0) return [];
    return runs.filter(
      (run) =>
        failedIds.has(run.filename) ||
        (run.run_id != null && failedIds.has(run.run_id)),
    );
  })();

  function handleSelectFailedRuns(): void {
    if (loadedFailedRuns.length === 0) return;
    setSelectedRuns(loadedFailedRuns);
  }

  // Below md the inspector replaces the list (a full-width detail view, not a
  // 46vw sliver). Focus follows it in, and returns to the row's inspect
  // button on close, so keyboard and screen-reader users are never dropped
  // on <body> when the list unmounts/remounts.
  const asideRef = useRef<HTMLElement>(null);
  const lastInspectedRef = useRef<string | null>(null);
  useEffect(() => {
    const narrow = globalThis.matchMedia?.("(max-width: 767px)").matches ?? false;
    if (selected) {
      lastInspectedRef.current = selected.filename;
      if (narrow) asideRef.current?.focus();
      return;
    }
    const last = lastInspectedRef.current;
    lastInspectedRef.current = null;
    if (!last || !narrow) return;
    const trigger = Array.from(
      document.querySelectorAll<HTMLButtonElement>("[data-inspect-run]"),
    ).find((el) => el.dataset.inspectRun === last);
    trigger?.focus();
  }, [selected]);

  useHotkeys({
    next: () => setCursor((c) => Math.min(c + 1, Math.max(0, filtered.length - 1))),
    prev: () => setCursor((c) => Math.max(c - 1, 0)),
    filter: () => inputRef.current?.focus(),
    escape: () => {
      if (hasOpenOverlay() || isInOverlay(document.activeElement)) return;
      if (comparePair) {
        closeCompareDrawer();
      } else {
        setSelected(null);
      }
    },
  });

  // `↵` inspects the j/k cursor row. Bound directly (not via useHotkeys,
  // which has no "enter"/"inspect" action). It stands down whenever focus is
  // on a real control — an input, or a row's own inspect button / link, which
  // activates natively on Enter. A ref holds the latest handler so the
  // listener itself is registered once, not rebound on every cursor change.
  const inspectFocusedRef = useRef<() => void>(() => {});
  inspectFocusedRef.current = () => {
    const row = filtered[cursor];
    if (row) selectRun(row, cursor);
  };

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent): void {
      if (e.key !== "Enter") return;
      if (isInteractiveFocus(document.activeElement)) return;
      inspectFocusedRef.current();
    }
    globalThis.addEventListener("keydown", onKeyDown);
    return () => globalThis.removeEventListener("keydown", onKeyDown);
  }, []);

  // KPI values: bind to scopedSummary (or global summary when unfiltered).
  // While a scoped summary is still loading, keep <NoData /> placeholders
  // rather than showing stale global totals or fabricated zeros.
  const totalRuns = hasScopedSummaryFilters
    ? scopedSummary?.total_runs
    : (scopedSummary?.total_runs ?? runs?.length);
  const passing = hasScopedSummaryFilters
    ? scopedSummary?.success
    : (scopedSummary?.success ?? (runs ? counts.success : undefined));
  const failing = hasScopedSummaryFilters
    ? scopedSummary?.failed
    : (scopedSummary?.failed ?? (runs ? counts.failed : undefined));
  const avgDuration = formatAvgDuration(
    totalRuns === 0 ? null : scopedSummary?.avg_duration_ms,
  );
  const scorelineScopeLabel = buildScorelineScopeLabel(
    serverWorkflow,
    since,
    debouncedQuery,
    filter,
  );

  const sidePanelOpen = Boolean(selected || comparePair);
  const selectedFilenames = selectedRuns.map((r) => r.filename);
  const selectionBreakdown = formatBulkSelectionBreakdown(selectedRuns);

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="runs" />

      <div className="flex min-h-0 flex-1">
        <div
          className={`flex h-full min-w-0 flex-1 flex-col ${
            sidePanelOpen ? "hidden md:flex" : ""
          }`}
        >
          <div className="min-h-0 flex-1 overflow-y-auto">
            <div className="mx-auto max-w-5xl space-y-4 p-6">
              {/* Header */}
              <div>
                <h1
                  className="font-display text-[28px] font-semibold text-el-ink"
                  style={{ letterSpacing: "-0.5px" }}
                >
                  Runs
                </h1>
                {/* The list endpoint caps at 50 rows; the summary carries the
                    real total — say so instead of presenting the window as
                    "total". */}
                <p className="mt-1 text-xs text-el-muted">
                  {hasActiveFilters ? (
                    <>
                      Showing{" "}
                      <span className="tabular-nums">
                        {runs ? filtered.length : <NoData />}
                      </span>{" "}
                      of{" "}
                      <span className="tabular-nums">
                        {runs ? (totalMatched ?? filtered.length) : <NoData />}
                      </span>{" "}
                      matching runs
                    </>
                  ) : (
                    <>
                      Showing{" "}
                      <span className="tabular-nums">
                        {runs ? runs.length : <NoData />}
                      </span>{" "}
                      of{" "}
                      <span className="tabular-nums">
                        {totalRuns ?? <NoData />}
                      </span>{" "}
                      recorded runs
                    </>
                  )}
                  {filterHint && (
                    <>
                      {" "}· filter with{" "}
                      <kbd className="rounded-sm border border-el-divider px-1 font-mono text-micro text-el-ink">
                        {filterHint}
                      </kbd>
                    </>
                  )}
                </p>
              </div>

              {/* Evidence scoreline (§11.1) — ruled columns, no KPI cards. */}
              <div className="space-y-1.5">
                <p
                  data-testid="runs-scoreline-scope"
                  className="text-xs text-el-muted"
                >
                  {scorelineScopeLabel}
                </p>
                <Scoreline
                  label="run statistics"
                  items={[
                    { label: "Total runs", value: totalRuns ?? <NoData /> },
                    { label: "Passing", value: passing ?? <NoData /> },
                    { label: "Failed", value: failing ?? <NoData /> },
                    { label: "Avg duration", value: avgDuration },
                  ]}
                />
              </div>

              <RunsFilterBar
                runs={runs}
                counts={statusCounts}
                hasScopedCounts={scopedSummary !== undefined}
                totalMatched={totalMatched}
                filter={filter}
                onFilterChange={setFilter}
                workflowFilter={workflowFilter}
                onWorkflowFilterChange={setWorkflowFilter}
                workflowNames={workflowNames}
                dateRange={dateRange}
                onDateRangeChange={setDateRange}
                liveTail={liveTail}
                livePaused={livePaused}
                onLiveTailChange={setLiveTail}
                apiDown={apiDown}
                isExporting={isExporting}
                onExport={(fmt) => void handleExport(fmt)}
                query={query}
                onQueryChange={setQuery}
                onClearQuery={clearQuery}
                filteredCount={filtered.length}
                inputRef={inputRef}
                activeFilters={activeFilters}
                hasActiveFilters={hasActiveFilters}
                onClearFilters={clearFilters}
              />

              {/* Error (non-blocking — stale rows may still be shown below).
                  While the API is down the shell banner owns the message. */}
              {isError && !apiDown && (
                <InlineError
                  message="Couldn't load runs."
                  error={error}
                  onRetry={() => void refetch()}
                />
              )}

              <RunsTableSection
                isLoading={isLoading}
                runs={filtered}
                selectedFilename={comparePair ? null : (selected?.filename ?? null)}
                cursor={cursor}
                emptyMessage={emptyMessage}
                inspectorId={inspectorId}
                onSelectRun={selectRun}
                onFocusRow={setCursor}
                selectedFilenames={selectedFilenames}
                onToggleSelect={toggleSelectRun}
                onToggleSelectAll={toggleSelectAllRuns}
                compact={sidePanelOpen}
                hasActiveFilters={hasActiveFilters}
                onClearFilters={clearFilters}
              />

              {!isLoading && runs !== undefined && hasNextPage && (
                <div className="flex items-center justify-end pt-1">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={isFetchingNextPage}
                    onClick={() => void fetchNextPage()}
                  >
                    {isFetchingNextPage ? "Loading…" : "Load more"}
                  </Button>
                </div>
              )}
            </div>
          </div>

          {/* Inline per-run result banner when a bulk action has skipped/failed items */}
          {bulkResultBanner && (
            <BulkResultBanner
              banner={bulkResultBanner}
              loadedFailedCount={loadedFailedRuns.length}
              onSelectFailed={handleSelectFailedRuns}
              onDismiss={() => setBulkResultBanner(null)}
            />
          )}

          {/* Contextual sticky bulk action bar when 1+ runs are checked */}
          {selectedRuns.length > 0 && (
            <BulkActionToolbar
              selectedRuns={selectedRuns}
              activeSelectedCount={activeSelectedRuns.length}
              deletableSelectedCount={deletableSelectedRuns.length}
              selectionBreakdown={selectionBreakdown}
              apiDown={apiDown}
              isBulkMutating={isBulkMutating}
              isCancelling={bulkCancelMutation.isPending}
              isDeleting={bulkDeleteMutation.isPending}
              compareButtonRef={compareButtonRef}
              onClear={clearSelection}
              onSwap={swapCompareSelection}
              onCompare={openCompareSelected}
              onRequestBulkCancel={openBulkCancelDialog}
              onRequestBulkDelete={() => setDeleteDialogOpen(true)}
            />
          )}

          <AlertDialog
            open={cancelSnapshot !== null}
            onOpenChange={(open) => {
              if (!open && !bulkCancelMutation.isPending) {
                setCancelSnapshot(null);
              }
            }}
          >
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>
                  Stop {cancelSnapshot?.targetIds.length ?? 0} active run
                  {cancelSnapshot?.targetIds.length === 1 ? "" : "s"}?
                </AlertDialogTitle>
                <AlertDialogDescription>
                  This will stop {cancelSnapshot?.targetIds.length ?? 0} active run
                  {cancelSnapshot?.targetIds.length === 1 ? "" : "s"}. Any
                  in-progress steps will be stopped and remaining steps will be
                  skipped.
                  {cancelSnapshot && cancelSnapshot.skippedNonActiveCount > 0
                    ? ` ${cancelSnapshot.skippedNonActiveCount} non-active run${
                        cancelSnapshot.skippedNonActiveCount === 1 ? "" : "s"
                      } will be skipped.`
                    : ""}
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel disabled={bulkCancelMutation.isPending}>
                  Keep running
                </AlertDialogCancel>
                <AlertDialogAction
                  variant="destructive"
                  disabled={bulkCancelMutation.isPending || apiDown}
                  onClick={() => void handleConfirmBulkCancel()}
                >
                  Stop {cancelSnapshot?.targetIds.length ?? 0} run
                  {cancelSnapshot?.targetIds.length === 1 ? "" : "s"}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>
                  Delete {deletableSelectedRuns.length} run
                  {deletableSelectedRuns.length === 1 ? "" : "s"}?
                </AlertDialogTitle>
                <AlertDialogDescription>
                  Deleted run files cannot be recovered.
                  {activeSelectedRuns.length > 0
                    ? ` ${activeSelectedRuns.length} active run${
                        activeSelectedRuns.length === 1 ? "" : "s"
                      } will be skipped and must be cancelled before deleting.`
                    : ""}
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel disabled={bulkDeleteMutation.isPending}>
                  Cancel
                </AlertDialogCancel>
                <AlertDialogAction
                  variant="destructive"
                  disabled={bulkDeleteMutation.isPending}
                  onClick={() => void handleConfirmBulkDelete()}
                >
                  Delete {deletableSelectedRuns.length} run
                  {deletableSelectedRuns.length === 1 ? "" : "s"}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>

        {/* Trace diff drawer — wide right-side comparison panel */}
        {comparePair && (
          <aside
            ref={diffAsideRef}
            aria-label="Run trace diff"
            tabIndex={-1}
            className="w-full flex-none overflow-hidden bg-el-canvas focus:outline-hidden md:w-[min(740px,54vw)] md:border-l md:border-el-divider"
          >
            <RunTraceDiffDrawer
              runA={comparePair.runA}
              runB={comparePair.runB}
              onSwap={swapComparePair}
              onClose={closeCompareDrawer}
            />
          </aside>
        )}

        {/* Inspector aside — mirrors the design kit's master–detail Inspector:
            appears only once a run is selected (the table keeps its full seven
            columns until then), closes on Esc or [x]. */}
        {selected && !comparePair && (
          <aside
            ref={asideRef}
            id={inspectorId}
            aria-label="Run inspector"
            // Programmatic focus target only (narrow-screen hand-off above).
            tabIndex={-1}
            className="w-full flex-none overflow-hidden bg-el-canvas focus:outline-hidden md:w-[min(520px,46vw)] md:border-l md:border-el-divider"
          >
            <RunDetailPanel
              // A new run gets a new panel: its selected step, tab and replay
              // result belong to the run they were made on.
              key={selected.filename}
              filename={selected.filename}
              onClose={() => setSelected(null)}
              onCompareWithParent={(parentRunId, currentFilename) =>
                openCompareDrawer(parentRunId, currentFilename)
              }
            />
          </aside>
        )}
      </div>
    </div>
  );
}
