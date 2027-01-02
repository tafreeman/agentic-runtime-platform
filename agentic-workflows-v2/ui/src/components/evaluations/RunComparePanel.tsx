import { useEffect, useId, useMemo, useState } from "react";
import { ChevronDown, X } from "lucide-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { compareRuns, listEvaluationRubrics } from "../../api/client";
import type {
  EvalCandidateSummary,
  EvalComparisonResponse,
  RunSummary,
} from "../../api/types";
import BPill from "../common/BPill";
import StatusBadge from "../common/StatusBadge";
import { LiveStatus } from "../el/LiveStatus";
import NoData from "../states/NoData";
import { useApiAvailability } from "../../hooks/useApiAvailability";
import { describeApiError } from "../../lib/apiErrors";
import { gradeColorClass, gradeLetter, scoreToPercent } from "../../lib/grades";
import SearchableRunPicker, { shortRunId } from "./SearchableRunPicker";

const CUSTOM_RUBRIC_VALUE = "__custom__";

/** Null-safe fixed-point score for the delta table ("—" when absent). */
function formatScore(score: number | null): string {
  if (score == null || Number.isNaN(score)) return "—";
  return score.toFixed(1);
}

/** Sign-prefixed delta ("+1.5" / "-2.0"), "—" when absent. */
function formatDelta(delta: number | null): string {
  if (delta == null || Number.isNaN(delta)) return "—";
  return `${delta > 0 ? "+" : ""}${delta.toFixed(1)}`;
}

/** Delta = A − B, so a positive delta means candidate A did better. */
function deltaColorClass(delta: number | null): string {
  if (delta == null || delta === 0) return "text-el-muted";
  return delta > 0 ? "text-el-success" : "text-el-danger";
}

/** Color for one side's score cell: green on the better side, red on worse. */
function sideColorClass(delta: number | null, side: "a" | "b"): string {
  if (delta == null || delta === 0) return "text-el-ink";
  const better = delta > 0 ? "a" : "b";
  return side === better ? "text-el-success" : "text-el-danger";
}

/** Compact label for a pinned candidate chip (workflow · shortId · grade/Unscored). */
function formatCandidateChipLabel(run: RunSummary): string {
  const workflow = run.workflow_name ?? "—";
  const shortId = shortRunId(run);
  const scoreLabel =
    run.evaluation_score != null
      ? (gradeLetter(run.evaluation_grade, run.evaluation_score) ?? "Scored")
      : "Unscored";
  return `${workflow} · ${shortId} · ${scoreLabel}`;
}

/** One candidate picker column (A or B) with pinned summary chip and independent search. */
function RunPickerColumn({
  slot,
  runs,
  query,
  onQueryChange,
  selected,
  blockedFilename,
  onSelect,
  hasNextPage,
  isFetchingNextPage,
  onLoadMore,
  enableServerSearch,
}: Readonly<{
  slot: "A" | "B";
  runs: RunSummary[];
  query: string;
  onQueryChange: (value: string) => void;
  selected: string | null;
  blockedFilename: string | null;
  onSelect: (filename: string | null) => void;
  hasNextPage?: boolean;
  isFetchingNextPage?: boolean;
  onLoadMore?: () => void;
  enableServerSearch?: boolean;
}>) {
  const [resolvedRun, setResolvedRun] = useState<RunSummary | null>(null);
  const selectedRun = useMemo(() => {
    if (!selected) return null;
    return (
      runs.find((r) => r.filename === selected) ??
      (resolvedRun?.filename === selected ? resolvedRun : null)
    );
  }, [runs, selected, resolvedRun]);

  const chipStyle =
    slot === "A"
      ? "border-el-accent/30 bg-el-accent-soft text-el-accent-strong"
      : "border-el-control-border bg-el-subtle text-el-ink";

  return (
    <div className="min-w-0 space-y-2.5">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-el-ink">
          Candidate {slot}
        </span>
      </div>

      {selectedRun && (
        <div
          data-testid={`pinned-candidate-${slot.toLowerCase()}`}
          className="flex flex-wrap gap-1.5"
        >
          <span
            className={`inline-flex max-w-full items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium ${chipStyle}`}
          >
            <span className="truncate font-mono">
              {formatCandidateChipLabel(selectedRun)}
            </span>
            <button
              type="button"
              onClick={() => onSelect(null)}
              aria-label={`Remove Candidate ${slot}`}
              className="focus-ring inline-flex h-4 w-4 flex-none items-center justify-center rounded hover:bg-black/10"
            >
              <X aria-hidden="true" className="size-3" />
            </button>
          </span>
        </div>
      )}

      <input
        type="text"
        value={query}
        onChange={(event) => onQueryChange(event.target.value)}
        placeholder={`Search Candidate ${slot}...`}
        aria-label={`Search Candidate ${slot}`}
        className="focus-ring h-8 w-full rounded-md border border-el-control-border bg-el-surface px-2.5 text-xs text-el-ink placeholder:text-el-muted focus:border-el-focus"
      />

      <SearchableRunPicker
        runs={runs}
        query={query}
        selectedFilename={selected}
        blockedFilename={blockedFilename}
        candidateSlot={slot}
        emptyText="No runs yet"
        onSelect={onSelect}
        onSelectRun={setResolvedRun}
        hasNextPage={hasNextPage}
        isFetchingNextPage={isFetchingNextPage}
        onLoadMore={onLoadMore}
        enableServerSearch={enableServerSearch}
      />
    </div>
  );
}

/** Header card for one scored candidate; the winner carries the accent rule. */
function CandidateCard({
  slot,
  candidate,
  isWinner,
}: Readonly<{
  slot: "a" | "b";
  candidate: EvalCandidateSummary;
  isWinner: boolean;
}>) {
  const pct = scoreToPercent(candidate.weighted_score);
  const letter = gradeLetter(candidate.grade, candidate.weighted_score);
  return (
    <div
      data-testid={`candidate-${slot}`}
      className={`rounded-md border bg-el-subtle p-3 ${
        isWinner ? "border-el-accent-strong" : "border-el-divider"
      }`}
    >
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-el-secondary">
          Candidate {slot.toUpperCase()}
        </span>
        {isWinner && <BPill tone="clay">winner</BPill>}
      </div>
      <div className="mt-1.5 truncate font-display text-[13px] font-semibold text-el-ink">
        {candidate.workflow_name ?? "—"}
      </div>
      <div className="truncate font-mono text-micro text-el-muted">
        {candidate.run_id ?? candidate.filename}
      </div>
      <div className="mt-2 flex items-center gap-3">
        <span
          className={`font-display text-[20px] font-semibold leading-none ${gradeColorClass(letter)}`}
        >
          {letter ?? <NoData />}
        </span>
        <span className="font-mono text-micro text-el-ink tabular-nums">
          {pct == null ? <NoData /> : pct.toFixed(1)}
        </span>
        <StatusBadge status={candidate.passed ? "passed" : "failed"} />
      </div>
    </div>
  );
}

/** Comparison payload: candidate strip + per-criterion delta table. */
function ComparisonResult({
  result,
}: Readonly<{ result: EvalComparisonResponse }>) {
  const isTie = result.winner === "tie";
  return (
    <div data-testid="compare-result" className="mt-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-el-muted">
        <span>
          <span className="font-semibold text-el-ink">Result</span> · rubric{" "}
          <span className="font-mono">{result.rubric_id}</span>
        </span>
        <span className="flex items-center gap-2">
          Δ weighted{" "}
          <span
            className={`tabular-nums ${deltaColorClass(result.weighted_score_delta)}`}
          >
            {formatDelta(result.weighted_score_delta)}
          </span>
          {isTie && <BPill tone="dim">tie</BPill>}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-[18px] sm:grid-cols-2">
        <CandidateCard
          slot="a"
          candidate={result.candidate_a}
          isWinner={result.winner === "a"}
        />
        <CandidateCard
          slot="b"
          candidate={result.candidate_b}
          isWinner={result.winner === "b"}
        />
      </div>

      <div className="relative overflow-x-auto rounded-lg border border-el-divider bg-el-subtle">
        <table className="w-full font-mono text-micro">
          <thead>
            <tr className="border-b border-el-divider text-left font-sans text-micro font-semibold uppercase tracking-[0.5px] text-el-muted">
              <th className="px-3 py-2">Criterion</th>
              <th className="w-[80px] px-3 py-2 text-right">A</th>
              <th className="w-[80px] px-3 py-2 text-right">B</th>
              <th className="w-[80px] px-3 py-2 text-right">Δ (A−B)</th>
            </tr>
          </thead>
          <tbody>
            {result.criteria_deltas.map((d) => (
              <tr key={d.criterion} className="border-b border-el-divider-soft">
                <td className="truncate px-3 py-2 text-el-ink">
                  {d.criterion}
                </td>
                <td
                  className={`px-3 py-2 text-right tabular-nums ${sideColorClass(d.delta, "a")}`}
                >
                  {formatScore(d.score_a)}
                </td>
                <td
                  className={`px-3 py-2 text-right tabular-nums ${sideColorClass(d.delta, "b")}`}
                >
                  {formatScore(d.score_b)}
                </td>
                <td
                  data-testid={`delta-${d.criterion}`}
                  className={`px-3 py-2 text-right tabular-nums ${deltaColorClass(d.delta)}`}
                >
                  {formatDelta(d.delta)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/**
 * "Compare runs" panel for the Evaluations page: pick two recorded runs with
 * independent search and pinned summary chips, choose a registered rubric (or
 * Default rubric), score both head-to-head (POST /api/eval/compare), and render
 * the winner strip plus a per-criterion delta table.
 */
export default function RunComparePanel({
  runs,
  query = "",
  isOpen = true,
  hasNextPage = false,
  isFetchingNextPage = false,
  onLoadMore,
  enableServerSearch = false,
}: Readonly<{
  runs: RunSummary[];
  /** Optional initial query seed for standalone callers/tests. */
  query?: string;
  /** Whether the compare drawer is currently visible; closing resets stale results. */
  isOpen?: boolean;
  /** Whether additional older run pages can be loaded from the server. */
  hasNextPage?: boolean;
  /** Whether the next page of runs is currently loading. */
  isFetchingNextPage?: boolean;
  /** Callback to load the next page of runs. */
  onLoadMore?: () => void;
  /** Enable debounced server search fallback when local picker matches are empty. */
  enableServerSearch?: boolean;
}>) {
  const [runA, setRunA] = useState<string | null>(null);
  const [runB, setRunB] = useState<string | null>(null);
  const [queryA, setQueryA] = useState(query);
  const [queryB, setQueryB] = useState(query);
  const [rubricSelection, setRubricSelection] = useState("");
  const [customRubricId, setCustomRubricId] = useState("");
  const [selectionChanged, setSelectionChanged] = useState(false);
  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const apiDownReasonId = useId();
  const rubricSelectId = useId();

  const rubricsQuery = useQuery({
    queryKey: ["eval-rubrics"],
    queryFn: () =>
      typeof listEvaluationRubrics === "function"
        ? listEvaluationRubrics()
        : Promise.resolve({ rubrics: [] }),
    staleTime: 5 * 60_000,
    enabled: !apiDown,
  });
  const registeredRubrics = rubricsQuery.data?.rubrics ?? [];

  const compareMutation = useMutation({ mutationFn: compareRuns });
  const { reset: resetCompareMutation } = compareMutation;

  useEffect(() => {
    if (!isOpen) {
      resetCompareMutation();
      setSelectionChanged(false);
    }
  }, [isOpen, resetCompareMutation]);

  const resetForInputChange = () => {
    if (compareMutation.data || compareMutation.isError) {
      setSelectionChanged(true);
    }
    resetCompareMutation();
  };

  const handleSelectRunA = (filename: string | null) => {
    if (filename !== runA) {
      resetForInputChange();
    }
    setRunA(filename);
  };

  const handleSelectRunB = (filename: string | null) => {
    if (filename !== runB) {
      resetForInputChange();
    }
    setRunB(filename);
  };

  const handleRubricSelectionChange = (value: string) => {
    if (value !== rubricSelection) {
      resetForInputChange();
    }
    setRubricSelection(value);
  };

  const handleCustomRubricIdChange = (value: string) => {
    if (value !== customRubricId) {
      resetForInputChange();
    }
    setCustomRubricId(value);
  };

  // All loaded runs, grouped by workflow so same-workflow candidates sit
  // together (stable sort preserves API recency within each workflow group).
  const pickerRuns = useMemo(
    () =>
      runs.toSorted((x, y) =>
        (x.workflow_name ?? "~").localeCompare(y.workflow_name ?? "~"),
      ),
    [runs],
  );

  const canCompare =
    runA != null && runB != null && !compareMutation.isPending && !apiDown;

  const resolvedRubricId =
    rubricSelection === CUSTOM_RUBRIC_VALUE
      ? customRubricId.trim() || null
      : rubricSelection.trim() || null;

  const compareMatchesSelection =
    compareMutation.variables != null &&
    compareMutation.variables.run_a === runA &&
    compareMutation.variables.run_b === runB &&
    (compareMutation.variables.rubric_id ?? null) === resolvedRubricId;

  const compareFailure =
    compareMatchesSelection && compareMutation.isError
      ? describeApiError(compareMutation.error)
      : null;

  const compareResult = compareMatchesSelection ? compareMutation.data : null;

  const handleCompare = () => {
    if (!runA || !runB) return;
    setSelectionChanged(false);
    compareMutation.mutate({
      run_a: runA,
      run_b: runB,
      rubric_id: resolvedRubricId,
    });
  };

  return (
    <div className="p-4 sm:p-5">
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_240px]">
        <RunPickerColumn
          slot="A"
          runs={pickerRuns}
          query={queryA}
          onQueryChange={setQueryA}
          selected={runA}
          blockedFilename={runB}
          onSelect={handleSelectRunA}
          hasNextPage={hasNextPage}
          isFetchingNextPage={isFetchingNextPage}
          onLoadMore={onLoadMore}
          enableServerSearch={enableServerSearch}
        />
        <RunPickerColumn
          slot="B"
          runs={pickerRuns}
          query={queryB}
          onQueryChange={setQueryB}
          selected={runB}
          blockedFilename={runA}
          onSelect={handleSelectRunB}
          hasNextPage={hasNextPage}
          isFetchingNextPage={isFetchingNextPage}
          onLoadMore={onLoadMore}
          enableServerSearch={enableServerSearch}
        />

        <div className="flex flex-col justify-between gap-4 lg:border-l lg:border-el-divider-soft lg:pl-5">
          <div className="space-y-2">
            <label
              htmlFor={rubricSelectId}
              className="block text-xs font-semibold text-el-ink"
            >
              Rubric
            </label>
            <div className="relative">
              <select
                id={rubricSelectId}
                value={rubricSelection}
                onChange={(event) =>
                  handleRubricSelectionChange(event.target.value)
                }
                className="focus-ring w-full appearance-none rounded-md border border-el-control-border bg-el-surface py-2 pr-8 pl-3 text-xs text-el-ink focus:border-el-focus"
              >
                <option value="">Default rubric</option>
                {registeredRubrics.map((rubric) => (
                  <option key={rubric.id} value={rubric.id}>
                    {rubric.label}
                  </option>
                ))}
                <option value={CUSTOM_RUBRIC_VALUE}>Custom rubric ID…</option>
              </select>
              <ChevronDown
                aria-hidden="true"
                className="pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2 text-el-muted"
              />
            </div>

            {rubricSelection === CUSTOM_RUBRIC_VALUE && (
              <input
                type="text"
                value={customRubricId}
                onChange={(event) =>
                  handleCustomRubricIdChange(event.target.value)
                }
                placeholder="Enter custom rubric ID"
                aria-label="Custom rubric ID"
                className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface px-2.5 py-1.5 font-mono text-micro text-el-ink placeholder:text-el-muted focus:border-el-focus"
              />
            )}
          </div>

          <div>
            <button
              type="button"
              disabled={!canCompare}
              onClick={handleCompare}
              aria-describedby={apiDown ? apiDownReasonId : undefined}
              className="focus-ring flex min-h-9 w-full items-center justify-center rounded-md bg-el-action px-3 py-2 text-xs font-semibold text-el-action-ink transition-colors hover:bg-el-action/90 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {compareMutation.isPending ? "Comparing…" : "Compare runs"}
            </button>
            {apiDown && (
              <p id={apiDownReasonId} className="mt-2 text-micro text-el-muted">
                {apiDownReason}
              </p>
            )}
            {selectionChanged &&
              !apiDown &&
              runA != null &&
              runB != null &&
              !compareMutation.isPending &&
              !compareResult &&
              !compareFailure && (
                <p className="mt-2 text-micro text-el-muted">
                  Selection changed — click Compare runs to score this pair.
                </p>
              )}
            <LiveStatus tone="status">
              {compareMutation.isPending && (
                <div className="mt-2 text-micro text-el-muted">
                  Scoring both runs under one rubric…
                </div>
              )}
            </LiveStatus>
            {compareFailure && (
              <div role="alert" className="mt-2 text-micro text-el-danger">
                <span className="block">
                  Comparison failed: {compareFailure.summary}
                </span>
                <span className="block text-el-secondary">
                  {compareFailure.remedy}
                </span>
              </div>
            )}
          </div>
        </div>
      </div>

      {compareResult && <ComparisonResult result={compareResult} />}
    </div>
  );
}
