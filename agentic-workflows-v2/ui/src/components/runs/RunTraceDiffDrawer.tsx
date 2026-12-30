import { useEffect, useId, useMemo, useState } from "react";
import {
  ArrowLeftRight,
  ChevronDown,
  ChevronRight,
  X,
} from "lucide-react";
import { useRunDetail } from "../../hooks/useRuns";
import { computeLineDiff, formatJsonForDiff, type DiffLine } from "../../lib/lineDiff";
import StatusBadge, { statusMeta, STATUS_TONE_TEXT } from "../common/StatusBadge";
import InlineError from "../states/InlineError";
import { Button } from "../ui/button";
import { ScrollableRegion } from "../ui/scrollable-region";
import { Switch } from "../ui/switch";
import {
  computeRunTraceDiff,
  formatDurationDelta,
  formatDurationMs,
  formatTier,
  formatTokens,
  formatTokensDelta,
  type AlignedStepDiff,
} from "./traceDiffModel";

export interface RunTraceDiffDrawerProps {
  /** Baseline run filename or run ID (left / Run A). */
  readonly runA: string;
  /** Candidate run filename or run ID (right / Run B). */
  readonly runB: string;
  /** Reverses Run A and Run B. */
  readonly onSwap: () => void;
  /** Closes the trace diff drawer. */
  readonly onClose: () => void;
}

type StepPayloadTab = "output" | "input" | "error";
type DiffLayout = "unified" | "split";

function deltaToneClass(delta: number | null): string {
  if (delta == null || delta === 0) return "text-el-muted";
  return delta > 0 ? "text-el-danger" : "text-el-success";
}

function formatModelAndTier(
  model: string | null | undefined,
  tier: number | null | undefined
): string {
  const m = model ?? "—";
  const t = formatTier(tier);
  return t ? `${m} (${t})` : m;
}

function presenceBadge(step: AlignedStepDiff): { label: string; className: string } {
  if (step.presence === "only_a") {
    return {
      label: "Only in A",
      className: "bg-el-danger-soft text-el-danger",
    };
  }
  if (step.presence === "only_b") {
    return {
      label: "Only in B",
      className: "bg-el-success-soft text-el-success",
    };
  }
  if (step.hasChanges) {
    return {
      label: "Changed",
      className: "bg-el-accent-soft text-el-accent-strong",
    };
  }
  return {
    label: "Unchanged",
    className: "border border-el-divider bg-el-subtle text-el-muted",
  };
}

interface SplitRow {
  left: DiffLine | null;
  right: DiffLine | null;
}

/** Pair consecutive removed/added lines side-by-side for Split view. */
function buildSplitRows(diffLines: readonly DiffLine[]): SplitRow[] {
  const rows: SplitRow[] = [];
  let i = 0;
  while (i < diffLines.length) {
    const line = diffLines[i]!;
    if (line.kind === "same") {
      rows.push({ left: line, right: line });
      i += 1;
      continue;
    }
    const removed: DiffLine[] = [];
    const added: DiffLine[] = [];
    while (i < diffLines.length && diffLines[i]!.kind !== "same") {
      const cur = diffLines[i]!;
      if (cur.kind === "removed") removed.push(cur);
      else added.push(cur);
      i += 1;
    }
    const count = Math.max(removed.length, added.length);
    for (let k = 0; k < count; k += 1) {
      rows.push({
        left: removed[k] ?? null,
        right: added[k] ?? null,
      });
    }
  }
  return rows;
}

interface StepDiffBodyProps {
  readonly step: AlignedStepDiff;
}

function StepDiffBody({ step }: StepDiffBodyProps) {
  const defaultTab: StepPayloadTab = step.outputChanged
    ? "output"
    : step.errorChanged
      ? "error"
      : step.inputChanged
        ? "input"
        : "output";
  const [activeTab, setActiveTab] = useState<StepPayloadTab>(defaultTab);
  const [diffLayout, setDiffLayout] = useState<DiffLayout>("unified");

  const statusMetaA = step.stepA ? statusMeta(step.stepA.status) : null;
  const statusMetaB = step.stepB ? statusMeta(step.stepB.status) : null;

  const durA = formatDurationMs(step.stepA?.duration_ms);
  const durB = formatDurationMs(step.stepB?.duration_ms);
  const durDelta = formatDurationDelta(step.durationDeltaMs);

  const tokA = formatTokens(step.stepA?.tokens_used);
  const tokB = formatTokens(step.stepB?.tokens_used);
  const tokDelta = formatTokensDelta(step.tokensDelta);

  const modelA = formatModelAndTier(step.stepA?.model_used, step.stepA?.tier);
  const modelB = formatModelAndTier(step.stepB?.model_used, step.stepB?.tier);

  const diffLines = useMemo(() => {
    if (activeTab === "error") {
      const errA = step.stepA?.error ?? "";
      const errB = step.stepB?.error ?? "";
      if (!errA && !errB) return [];
      return computeLineDiff(errA, errB);
    }
    if (activeTab === "input") {
      const aText = step.stepA ? formatJsonForDiff(step.stepA.input) : "";
      const bText = step.stepB ? formatJsonForDiff(step.stepB.input) : "";
      return computeLineDiff(aText, bText);
    }
    const aText = step.stepA ? formatJsonForDiff(step.stepA.output) : "";
    const bText = step.stepB ? formatJsonForDiff(step.stepB.output) : "";
    return computeLineDiff(aText, bText);
  }, [activeTab, step]);

  const splitRows = useMemo(
    () => (diffLayout === "split" ? buildSplitRows(diffLines) : []),
    [diffLayout, diffLines]
  );

  const tabs: Array<{ id: StepPayloadTab; label: string; changed: boolean }> = [
    { id: "output", label: "Output", changed: step.outputChanged },
    { id: "input", label: "Input", changed: step.inputChanged },
    { id: "error", label: "Error", changed: step.errorChanged },
  ];

  return (
    <div
      data-testid={`step-diff-body-${step.key}`}
      className="border-t border-el-divider"
    >
      {/* Metadata strip */}
      <div className="grid grid-cols-2 gap-y-2 border-b border-el-divider bg-el-surface px-4 py-2.5 sm:grid-cols-[0.95fr_1.6fr_1.1fr_1.1fr]">
        <div className="flex flex-col pr-3 sm:border-r sm:border-el-divider-soft">
          <span className="font-mono text-micro text-el-muted">Status</span>
          <span className="mt-0.5 text-xs font-medium">
            <span className={statusMetaA ? STATUS_TONE_TEXT[statusMetaA.tone] : "text-el-muted"}>
              {statusMetaA?.label ?? "—"}
            </span>
            <span className="mx-1 text-el-muted">→</span>
            <span className={statusMetaB ? STATUS_TONE_TEXT[statusMetaB.tone] : "text-el-muted"}>
              {statusMetaB?.label ?? "—"}
            </span>
          </span>
        </div>

        <div className="flex min-w-0 flex-col sm:border-r sm:border-el-divider-soft sm:px-3">
          <span className="font-mono text-micro text-el-muted">Model / Tier</span>
          <span
            className="mt-0.5 break-words font-mono text-xs text-el-ink"
            title={`${modelA} → ${modelB}`}
          >
            {modelA === modelB ? modelA : `${modelA} → ${modelB}`}
          </span>
        </div>

        <div className="flex flex-col pr-3 sm:border-r sm:border-el-divider-soft sm:px-3">
          <span className="font-mono text-micro text-el-muted">Duration</span>
          <span className="mt-0.5 font-mono text-xs tabular-nums text-el-ink">
            {durA} → {durB}
            {durDelta ? (
              <span className={`ml-1 ${deltaToneClass(step.durationDeltaMs)}`}>
                ({durDelta})
              </span>
            ) : null}
          </span>
        </div>

        <div className="flex flex-col sm:pl-3">
          <span className="font-mono text-micro text-el-muted">Tokens</span>
          <span className="mt-0.5 font-mono text-xs tabular-nums text-el-ink">
            {tokA} → {tokB}
            {tokDelta ? (
              <span className={`ml-1 ${deltaToneClass(step.tokensDelta)}`}>
                ({tokDelta})
              </span>
            ) : null}
          </span>
        </div>
      </div>

      {/* Payload tabs + Unified/Split view switch */}
      <div className="flex items-center justify-between gap-2 border-b border-el-divider bg-el-surface px-4">
        <div role="tablist" aria-label={`${step.stepName} payload diff`} className="flex items-center gap-4">
          {tabs.map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setActiveTab(tab.id)}
                className={`focus-ring border-b-2 py-2 text-xs transition-colors ${
                  isActive
                    ? "border-el-accent-strong font-semibold text-el-accent-strong"
                    : "border-transparent text-el-muted hover:text-el-ink"
                }`}
              >
                {tab.label}
                {tab.changed ? " (diff)" : ""}
              </button>
            );
          })}
        </div>

        <div className="flex items-center rounded-md border border-el-divider bg-el-subtle p-0.5 text-micro">
          <button
            type="button"
            aria-pressed={diffLayout === "unified"}
            onClick={() => setDiffLayout("unified")}
            className={`focus-ring rounded px-2 py-0.5 font-medium transition-colors ${
              diffLayout === "unified"
                ? "bg-el-surface text-el-ink shadow-xs"
                : "text-el-muted hover:text-el-ink"
            }`}
          >
            Unified
          </button>
          <button
            type="button"
            aria-pressed={diffLayout === "split"}
            onClick={() => setDiffLayout("split")}
            className={`focus-ring rounded px-2 py-0.5 font-medium transition-colors ${
              diffLayout === "split"
                ? "bg-el-surface text-el-ink shadow-xs"
                : "text-el-muted hover:text-el-ink"
            }`}
          >
            Split
          </button>
        </div>
      </div>

      {/* Diff content */}
      <div className="bg-el-surface p-3">
        {activeTab === "error" && diffLines.length === 0 ? (
          <div className="rounded-md border border-el-divider bg-el-sunken px-3 py-2.5 font-mono text-xs text-el-muted">
            No errors recorded for this step in either run.
          </div>
        ) : diffLayout === "unified" ? (
          <ScrollableRegion
            aria-label={`${step.stepName} unified diff`}
            data-testid={`step-diff-lines-${step.key}`}
            className="max-h-80 overflow-auto rounded-md border border-el-divider bg-el-sunken py-1 font-mono text-xs leading-5"
          >
            {diffLines.map((line, idx) => (
              <div
                key={`${idx}-${line.kind}`}
                className={`whitespace-pre px-2.5 py-0.5 ${
                  line.kind === "removed"
                    ? "bg-el-danger-soft text-el-danger"
                    : line.kind === "added"
                      ? "bg-el-success-soft text-el-success"
                      : "text-el-muted"
                }`}
              >
                {line.kind === "removed"
                  ? `- ${line.text}`
                  : line.kind === "added"
                    ? `+ ${line.text}`
                    : `  ${line.text}`}
              </div>
            ))}
          </ScrollableRegion>
        ) : (
          <ScrollableRegion
            aria-label={`${step.stepName} split diff`}
            data-testid={`step-diff-split-${step.key}`}
            className="max-h-80 overflow-auto rounded-md border border-el-divider bg-el-sunken font-mono text-xs leading-5"
          >
            <div className="grid grid-cols-2 border-b border-el-divider bg-el-subtle px-2 py-1 text-micro font-semibold text-el-muted">
              <span>Run A (baseline)</span>
              <span className="border-l border-el-divider pl-2">Run B (candidate)</span>
            </div>
            {splitRows.map((row, idx) => (
              <div
                key={idx}
                className="grid grid-cols-2 border-b border-el-divider-soft/50 last:border-b-0"
              >
                <div
                  className={`whitespace-pre-wrap break-all px-2 py-0.5 ${
                    row.left?.kind === "removed"
                      ? "bg-el-danger-soft text-el-danger"
                      : "text-el-muted"
                  }`}
                >
                  {row.left
                    ? `${row.left.kind === "removed" ? "- " : "  "}${row.left.text}`
                    : ""}
                </div>
                <div
                  className={`whitespace-pre-wrap break-all border-l border-el-divider px-2 py-0.5 ${
                    row.right?.kind === "added"
                      ? "bg-el-success-soft text-el-success"
                      : "text-el-muted"
                  }`}
                >
                  {row.right
                    ? `${row.right.kind === "added" ? "+ " : "  "}${row.right.text}`
                    : ""}
                </div>
              </div>
            ))}
          </ScrollableRegion>
        )}
      </div>
    </div>
  );
}

export default function RunTraceDiffDrawer({
  runA,
  runB,
  onSwap,
  onClose,
}: RunTraceDiffDrawerProps) {
  const queryA = useRunDetail(runA);
  const queryB = useRunDetail(runB);
  const [changedOnly, setChangedOnly] = useState(false);
  const [expandedKeys, setExpandedKeys] = useState<ReadonlySet<string>>(new Set());
  const changedOnlyId = useId();

  const traceDiff = useMemo(() => {
    if (!queryA.data || !queryB.data) return null;
    return computeRunTraceDiff(queryA.data, queryB.data);
  }, [queryA.data, queryB.data]);

  // Auto-expand the fork point step (or first changed step) when a new pair loads.
  useEffect(() => {
    if (!traceDiff) return;
    const defaultStep =
      traceDiff.steps.find((s) => s.isForkPoint) ??
      traceDiff.steps.find((s) => s.hasChanges) ??
      traceDiff.steps[0];
    setExpandedKeys(defaultStep ? new Set([defaultStep.key]) : new Set());
  }, [runA, runB, Boolean(traceDiff)]);

  const toggleExpanded = (key: string) => {
    setExpandedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const labelA = queryA.data?.run_id ?? runA;
  const labelB = queryB.data?.run_id ?? runB;
  const roleA = traceDiff?.forkRelation.roleA;
  const roleB = traceDiff?.forkRelation.roleB;
  const subtitle = `A: ${labelA}${roleA ? ` (${roleA})` : ""} vs B: ${labelB}${roleB ? ` (${roleB})` : ""}`;

  const isLoading = queryA.isLoading || queryB.isLoading;
  const hasError = queryA.isError || queryB.isError;

  const visibleSteps = useMemo(() => {
    if (!traceDiff) return [];
    return changedOnly
      ? traceDiff.steps.filter((s) => s.hasChanges)
      : traceDiff.steps;
  }, [traceDiff, changedOnly]);

  const summary = traceDiff?.summary;
  const summaryDurDelta = formatDurationDelta(summary?.durationDeltaMs);
  const summaryTokDelta = formatTokensDelta(summary?.tokensDelta);

  return (
    <div
      role="region"
      aria-label="Trace diff"
      data-testid="run-trace-diff-drawer"
      className="flex h-full flex-col overflow-hidden bg-el-canvas"
    >
      {/* Drawer Header */}
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-el-divider bg-el-surface px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2
            className="font-display text-[18px] font-semibold text-el-ink"
            style={{ letterSpacing: "-0.3px" }}
          >
            Trace diff
          </h2>
          <p
            data-testid="trace-diff-subtitle"
            title={subtitle}
            className="mt-0.5 truncate font-mono text-xs tabular-nums text-el-muted"
          >
            {subtitle}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onSwap}
            className="h-8"
          >
            <ArrowLeftRight aria-hidden="true" className="size-3.5" />
            <span>Swap A/B</span>
          </Button>

          <div className="flex items-center gap-2 pl-1">
            <label
              htmlFor={changedOnlyId}
              className="cursor-pointer select-none text-xs text-el-secondary"
            >
              Changed steps only
            </label>
            <Switch
              id={changedOnlyId}
              checked={changedOnly}
              onCheckedChange={setChangedOnly}
              size="sm"
            />
          </div>

          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={onClose}
            aria-label="Close trace diff"
            title="Close (Esc)"
            className="h-8 w-8 flex-none"
          >
            <X aria-hidden="true" />
          </Button>
        </div>
      </header>

      {/* Body */}
      {isLoading ? (
        <div className="flex flex-1 items-center justify-center p-6 text-xs text-el-muted">
          Loading runs for comparison…
        </div>
      ) : hasError ? (
        <div className="flex flex-1 items-center justify-center p-6">
          <InlineError
            className="w-full max-w-md"
            message="Couldn't load one or both runs for comparison."
            error={queryA.error ?? queryB.error}
            onRetry={() => {
              if (queryA.isError) void queryA.refetch();
              if (queryB.isError) void queryB.refetch();
            }}
          />
        </div>
      ) : !traceDiff || !summary ? (
        <div className="flex flex-1 items-center justify-center p-6 text-xs text-el-muted">
          Run data unavailable.
        </div>
      ) : (
        <>
          {/* Ruled Run-Level Summary Delta Strip */}
          <div
            data-testid="trace-diff-summary"
            className="grid grid-cols-2 gap-y-2 border-b border-el-divider bg-el-subtle/60 px-4 py-2.5 sm:grid-cols-4"
          >
            <div className="flex flex-col pr-3 sm:border-r sm:border-el-divider">
              <span className="font-mono text-micro text-el-muted">Status</span>
              <div className="mt-0.5 flex flex-wrap items-center gap-1 text-xs">
                <StatusBadge status={summary.statusA} />
                <span className="text-el-muted">→</span>
                <StatusBadge status={summary.statusB} />
              </div>
            </div>

            <div className="flex flex-col sm:border-r sm:border-el-divider sm:px-3">
              <span className="font-mono text-micro text-el-muted">Duration</span>
              <span className="mt-0.5 font-mono text-xs tabular-nums text-el-ink">
                {formatDurationMs(summary.durationMsA)} →{" "}
                {formatDurationMs(summary.durationMsB)}
                {summaryDurDelta ? (
                  <span className={`ml-1 ${deltaToneClass(summary.durationDeltaMs)}`}>
                    ({summaryDurDelta})
                  </span>
                ) : null}
              </span>
            </div>

            <div className="flex flex-col pr-3 sm:border-r sm:border-el-divider sm:px-3">
              <span className="font-mono text-micro text-el-muted">Tokens</span>
              <span className="mt-0.5 font-mono text-xs tabular-nums text-el-ink">
                {formatTokens(summary.tokensA)} → {formatTokens(summary.tokensB)}
                {summaryTokDelta ? (
                  <span className={`ml-1 ${deltaToneClass(summary.tokensDelta)}`}>
                    ({summaryTokDelta})
                  </span>
                ) : null}
              </span>
            </div>

            <div className="flex flex-col sm:pl-3">
              <span className="font-mono text-micro text-el-muted">Steps</span>
              <span className="mt-0.5 font-mono text-xs tabular-nums text-el-ink">
                {summary.stepCountA} → {summary.stepCountB}{" "}
                <span className="text-el-muted">
                  ({summary.changedStepCount} changed)
                </span>
              </span>
              <span className="font-mono text-micro tabular-nums text-el-muted">
                Failed:{" "}
                <span
                  className={
                    summary.failedStepCountA > 0 ? "text-el-danger" : "text-el-secondary"
                  }
                >
                  {summary.failedStepCountA}
                </span>
                {" → "}
                <span
                  className={
                    summary.failedStepCountB > 0 ? "text-el-danger" : "text-el-secondary"
                  }
                >
                  {summary.failedStepCountB}
                </span>
              </span>
            </div>
          </div>

          {/* Aligned Steps List */}
          <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto p-4">
            {visibleSteps.length === 0 ? (
              <div className="rounded-lg border border-el-divider bg-el-surface px-4 py-8 text-center text-xs text-el-muted">
                {changedOnly && traceDiff.steps.length > 0 ? (
                  <div className="space-y-2">
                    <p>All {traceDiff.steps.length} steps are identical between Run A and Run B.</p>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setChangedOnly(false)}
                    >
                      Show all steps
                    </Button>
                  </div>
                ) : (
                  <p>No steps recorded in either run.</p>
                )}
              </div>
            ) : (
              visibleSteps.map((step) => {
                const isExpanded = expandedKeys.has(step.key);
                const badge = presenceBadge(step);
                const durA = formatDurationMs(step.stepA?.duration_ms);
                const durB = formatDurationMs(step.stepB?.duration_ms);
                const durDelta = formatDurationDelta(step.durationDeltaMs);
                const tokDelta = formatTokensDelta(step.tokensDelta);

                return (
                  <div
                    key={step.key}
                    data-testid={`trace-diff-step-${step.key}`}
                    className="overflow-hidden rounded-lg border border-el-divider bg-el-surface"
                  >
                    <button
                      type="button"
                      aria-expanded={isExpanded}
                      onClick={() => toggleExpanded(step.key)}
                      className={`focus-ring flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-el-hover ${
                        isExpanded ? "bg-el-subtle/50" : ""
                      }`}
                    >
                      <div className="flex min-w-0 flex-wrap items-center gap-2">
                        {isExpanded ? (
                          <ChevronDown aria-hidden="true" className="size-4 flex-none text-el-ink" />
                        ) : (
                          <ChevronRight aria-hidden="true" className="size-4 flex-none text-el-muted" />
                        )}
                        <span className="truncate font-mono text-xs font-medium text-el-ink">
                          {step.stepName}
                        </span>
                        <span
                          className={`inline-flex items-center rounded px-1.5 py-0.5 font-mono text-micro font-medium ${badge.className}`}
                        >
                          {badge.label}
                        </span>
                        {step.isForkPoint ? (
                          <span className="inline-flex items-center rounded border border-el-accent-strong bg-el-surface px-1.5 py-0.5 font-mono text-micro font-medium text-el-accent-strong">
                            Fork point
                          </span>
                        ) : null}
                        {step.statusChanged ? (
                          <span className="font-mono text-micro text-el-muted">
                            {step.stepA?.status ?? "—"} → {step.stepB?.status ?? "—"}
                          </span>
                        ) : null}
                      </div>

                      <div className="flex flex-none items-center gap-2 font-mono text-xs tabular-nums">
                        <span className="text-el-secondary">
                          {durA} → {durB}
                        </span>
                        {durDelta ? (
                          <span className={deltaToneClass(step.durationDeltaMs)}>
                            ({durDelta})
                          </span>
                        ) : null}
                        {tokDelta && step.tokensDelta !== 0 ? (
                          <span className="hidden text-el-muted sm:inline">
                            ({tokDelta} tok)
                          </span>
                        ) : null}
                      </div>
                    </button>

                    {isExpanded ? <StepDiffBody step={step} /> : null}
                  </div>
                );
              })
            )}
          </div>
        </>
      )}
    </div>
  );
}
