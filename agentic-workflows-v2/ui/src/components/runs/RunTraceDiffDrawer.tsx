import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useInRouterContext } from "react-router-dom";
import {
  ArrowDown,
  ArrowLeftRight,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  TriangleAlert,
  X,
} from "lucide-react";
import { useRunDetail } from "../../hooks/useRuns";
import {
  annotateLineNumbers,
  computeLineDiff,
  foldUnchangedLines,
  formatJsonForDiff,
  type NumberedDiffLine,
} from "../../lib/lineDiff";
import StatusBadge, { statusMeta, STATUS_TONE_TEXT } from "../common/StatusBadge";
import InlineError from "../states/InlineError";
import { Button } from "../ui/button";
import { ScrollableRegion } from "../ui/scrollable-region";
import { Switch } from "../ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";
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

function RunLink({ to, children }: { readonly to: string; readonly children: ReactNode }) {
  const inRouter = useInRouterContext();
  const className = "focus-ring rounded-xs text-el-select hover:underline";
  if (inRouter) {
    return (
      <Link to={to} className={className}>
        {children}
      </Link>
    );
  }
  return (
    <a href={to} className={className}>
      {children}
    </a>
  );
}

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
  left: NumberedDiffLine | null;
  right: NumberedDiffLine | null;
}

/** Pair consecutive removed/added lines side-by-side for Split view. */
function buildSplitRows(diffLines: readonly NumberedDiffLine[]): SplitRow[] {
  const rows: SplitRow[] = [];
  let i = 0;
  while (i < diffLines.length) {
    const line = diffLines[i]!;
    if (line.kind === "same") {
      rows.push({ left: line, right: line });
      i += 1;
      continue;
    }
    const removed: NumberedDiffLine[] = [];
    const added: NumberedDiffLine[] = [];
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
  readonly diffLayout: DiffLayout;
}

function StepDiffBody({ step, diffLayout }: StepDiffBodyProps) {
  const defaultTab: StepPayloadTab = step.outputChanged
    ? "output"
    : step.errorChanged
      ? "error"
      : step.inputChanged
        ? "input"
        : "output";
  const [activeTab, setActiveTab] = useState<StepPayloadTab>(defaultTab);
  const [showFullPayload, setShowFullPayload] = useState(false);
  const [expandedFolds, setExpandedFolds] = useState<ReadonlySet<string>>(new Set());

  const handleTabChange = (tab: StepPayloadTab) => {
    setActiveTab(tab);
    setShowFullPayload(false);
    setExpandedFolds(new Set());
  };

  const expandFold = (foldId: string) => {
    setExpandedFolds((prev) => {
      const next = new Set(prev);
      next.add(foldId);
      return next;
    });
  };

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

  const numberedDiffLines = useMemo(() => {
    if (activeTab === "error") {
      const errA = step.stepA?.error ?? "";
      const errB = step.stepB?.error ?? "";
      if (!errA && !errB) return [];
      return annotateLineNumbers(computeLineDiff(errA, errB));
    }
    if (activeTab === "input") {
      const aText = step.stepA ? formatJsonForDiff(step.stepA.input) : "";
      const bText = step.stepB ? formatJsonForDiff(step.stepB.input) : "";
      return annotateLineNumbers(computeLineDiff(aText, bText));
    }
    const aText = step.stepA ? formatJsonForDiff(step.stepA.output) : "";
    const bText = step.stepB ? formatJsonForDiff(step.stepB.output) : "";
    return annotateLineNumbers(computeLineDiff(aText, bText));
  }, [activeTab, step]);

  const isIdenticalPayload =
    numberedDiffLines.length > 0 && numberedDiffLines.every((l) => l.kind === "same");

  const diffSegments = useMemo(
    () => foldUnchangedLines(numberedDiffLines),
    [numberedDiffLines]
  );

  const tabs: Array<{ id: StepPayloadTab; label: string; changed: boolean }> = [
    { id: "output", label: "Output", changed: step.outputChanged },
    { id: "input", label: "Input", changed: step.inputChanged },
    { id: "error", label: "Error", changed: step.errorChanged },
  ];

  const activeTabLabel = tabs.find((t) => t.id === activeTab)?.label ?? "Payload";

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

      {/* Payload tabs */}
      <Tabs
        value={activeTab}
        onValueChange={(value) => handleTabChange(value as StepPayloadTab)}
        className="gap-0"
      >
        <div className="flex items-center justify-between gap-2 border-b border-el-divider bg-el-surface px-4">
          <TabsList
            aria-label={`${step.stepName} payload diff`}
            className="flex items-center gap-2 border-b-0"
          >
            {tabs.map((tab) => (
              <TabsTrigger
                key={tab.id}
                value={tab.id}
                className="h-auto flex-none px-1.5 py-2 text-xs font-normal text-el-muted hover:text-el-ink data-[state=active]:border-el-accent-strong data-[state=active]:font-semibold data-[state=active]:text-el-accent-strong"
              >
                {tab.label}
                {tab.changed ? " (diff)" : ""}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>

        {/* Diff content */}
        {tabs.map((tab) => (
          <TabsContent
            key={tab.id}
            value={tab.id}
            className="bg-el-surface p-3 focus-ring-inset data-[state=inactive]:hidden"
          >
            {tab.id !== activeTab ? null : activeTab === "error" && numberedDiffLines.length === 0 ? (
              <div className="rounded-md border border-el-divider bg-el-surface-sunken px-3 py-2.5 font-mono text-xs text-el-muted">
                No errors recorded for this step in either run.
              </div>
            ) : isIdenticalPayload && !showFullPayload ? (
              <div
                data-testid={`step-diff-identical-${step.key}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-el-divider bg-el-surface-sunken px-3 py-2"
              >
                <span className="font-mono text-xs text-el-muted">
                  {activeTabLabel} is identical in both runs ({numberedDiffLines.length}{" "}
                  {numberedDiffLines.length === 1 ? "line" : "lines"})
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setShowFullPayload(true)}
                  className="h-7 shrink-0 text-xs"
                >
                  Show full payload
                </Button>
              </div>
            ) : diffLayout === "unified" ? (
              <ScrollableRegion
                aria-label={`${step.stepName} unified diff`}
                data-testid={`step-diff-lines-${step.key}`}
                className="max-h-80 overflow-auto rounded-md border border-el-divider bg-el-surface-sunken py-1 font-mono text-xs leading-5"
              >
                {diffSegments.map((segment, segIdx) => {
                  if (segment.kind === "fold" && !expandedFolds.has(segment.id)) {
                    return (
                      <button
                        key={segment.id}
                        type="button"
                        data-testid={`diff-fold-${segment.id}`}
                        onClick={() => expandFold(segment.id)}
                        className="focus-ring grid w-full grid-cols-[44px_1fr] border-y border-el-divider-soft bg-el-subtle/70 text-left font-mono text-xs leading-5 transition-colors hover:bg-el-hover"
                      >
                        <span className="select-none border-r border-el-divider-soft px-2 py-0.5 text-right text-el-faint">
                          …
                        </span>
                        <span className="px-2.5 py-0.5 font-medium text-el-select">
                          … Show {segment.lines.length} unchanged{" "}
                          {segment.lines.length === 1 ? "line" : "lines"} …
                        </span>
                      </button>
                    );
                  }
                  return segment.lines.map((line, idx) => {
                    const lineNo = line.kind === "removed" ? line.lineA : line.lineB;
                    return (
                      <div
                        key={`${segIdx}-${idx}-${line.kind}`}
                        className={`grid grid-cols-[44px_1fr] ${
                          line.kind === "removed"
                            ? "bg-el-danger-soft text-el-danger"
                            : line.kind === "added"
                              ? "bg-el-success-soft text-el-success"
                              : "text-el-muted"
                        }`}
                      >
                        <span
                          aria-hidden="true"
                          className={`select-none border-r border-el-divider-soft px-2 py-0.5 text-right tabular-nums ${
                            line.kind === "same" ? "text-el-faint" : ""
                          }`}
                        >
                          {lineNo ?? ""}
                        </span>
                        <span className="whitespace-pre px-2.5 py-0.5">
                          {line.kind === "removed"
                            ? `- ${line.text}`
                            : line.kind === "added"
                              ? `+ ${line.text}`
                              : `  ${line.text}`}
                        </span>
                      </div>
                    );
                  });
                })}
              </ScrollableRegion>
            ) : (
              <ScrollableRegion
                aria-label={`${step.stepName} split diff`}
                data-testid={`step-diff-split-${step.key}`}
                className="max-h-80 overflow-auto rounded-md border border-el-divider bg-el-surface-sunken font-mono text-xs leading-5"
              >
                <div className="grid grid-cols-2 border-b border-el-divider bg-el-subtle px-2 py-1 text-micro font-semibold text-el-muted">
                  <span>Run A (baseline)</span>
                  <span className="border-l border-el-divider pl-2">Run B (candidate)</span>
                </div>
                {diffSegments.map((segment, segIdx) => {
                  if (segment.kind === "fold" && !expandedFolds.has(segment.id)) {
                    return (
                      <button
                        key={segment.id}
                        type="button"
                        data-testid={`diff-fold-${segment.id}`}
                        onClick={() => expandFold(segment.id)}
                        className="focus-ring flex w-full items-center justify-center border-y border-el-divider-soft bg-el-subtle/70 px-3 py-1 text-center font-mono text-xs font-medium text-el-select transition-colors hover:bg-el-hover"
                      >
                        … Show {segment.lines.length} unchanged{" "}
                        {segment.lines.length === 1 ? "line" : "lines"} …
                      </button>
                    );
                  }
                  const rows = buildSplitRows(segment.lines);
                  return rows.map((row, idx) => (
                    <div
                      key={`${segIdx}-${idx}`}
                      className="grid grid-cols-2 border-b border-el-divider-soft/50 last:border-b-0"
                    >
                      <div
                        className={`grid grid-cols-[36px_1fr] ${
                          row.left?.kind === "removed"
                            ? "bg-el-danger-soft text-el-danger"
                            : "text-el-muted"
                        }`}
                      >
                        <span
                          aria-hidden="true"
                          className={`select-none border-r border-el-divider-soft px-1.5 py-0.5 text-right tabular-nums ${
                            row.left?.kind === "removed" ? "" : "text-el-faint"
                          }`}
                        >
                          {row.left?.lineA ?? ""}
                        </span>
                        <span className="whitespace-pre-wrap break-all px-2 py-0.5">
                          {row.left
                            ? `${row.left.kind === "removed" ? "- " : "  "}${row.left.text}`
                            : ""}
                        </span>
                      </div>
                      <div
                        className={`grid grid-cols-[36px_1fr] border-l border-el-divider ${
                          row.right?.kind === "added"
                            ? "bg-el-success-soft text-el-success"
                            : "text-el-muted"
                        }`}
                      >
                        <span
                          aria-hidden="true"
                          className={`select-none border-r border-el-divider-soft px-1.5 py-0.5 text-right tabular-nums ${
                            row.right?.kind === "added" ? "" : "text-el-faint"
                          }`}
                        >
                          {row.right?.lineB ?? ""}
                        </span>
                        <span className="whitespace-pre-wrap break-all px-2 py-0.5">
                          {row.right
                            ? `${row.right.kind === "added" ? "+ " : "  "}${row.right.text}`
                            : ""}
                        </span>
                      </div>
                    </div>
                  ));
                })}
              </ScrollableRegion>
            )}
          </TabsContent>
        ))}
      </Tabs>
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
  const [diffLayout, setDiffLayout] = useState<DiffLayout>("unified");
  const [expandedKeys, setExpandedKeys] = useState<ReadonlySet<string>>(new Set());
  const [activeChangedIdx, setActiveChangedIdx] = useState(0);
  const changedOnlyId = useId();
  const initializedPairRef = useRef<string | null>(null);
  const stepRefs = useRef<Map<string, HTMLDivElement>>(new Map());

  // Canonical unordered pair key: identical across A/B swaps, distinct for new run pairs.
  const pairKey = useMemo(() => [runA, runB].sort().join("\0"), [runA, runB]);

  const traceDiff = useMemo(() => {
    if (!queryA.data || !queryB.data) return null;
    return computeRunTraceDiff(queryA.data, queryB.data);
  }, [queryA.data, queryB.data]);

  // Auto-expand the fork point step (or first changed step) only when a different run pair loads.
  useEffect(() => {
    if (!traceDiff) return;
    if (initializedPairRef.current === pairKey) return;
    initializedPairRef.current = pairKey;
    const defaultStep =
      traceDiff.steps.find((s) => s.isForkPoint) ??
      traceDiff.steps.find((s) => s.hasChanges) ??
      traceDiff.steps[0];
    const initialChangedIdx = defaultStep
      ? traceDiff.steps
          .filter((s) => s.hasChanges)
          .findIndex((s) => s.key === defaultStep.key)
      : -1;
    setExpandedKeys(defaultStep ? new Set([defaultStep.key]) : new Set());
    setActiveChangedIdx(initialChangedIdx >= 0 ? initialChangedIdx : 0);
  }, [pairKey, traceDiff]);

  const labelA = queryA.data?.run_id ?? runA;
  const labelB = queryB.data?.run_id ?? runB;
  const roleA = traceDiff?.forkRelation.roleA;
  const roleB = traceDiff?.forkRelation.roleB;
  const subtitleA = `A: ${labelA}${roleA ? ` (${roleA})` : ""}`;
  const subtitleB = `B: ${labelB}${roleB ? ` (${roleB})` : ""}`;
  const subtitle = `${subtitleA} vs ${subtitleB}`;

  const workflowA = queryA.data?.workflow_name?.trim() || null;
  const workflowB = queryB.data?.workflow_name?.trim() || null;
  const hasWorkflowMismatch = Boolean(workflowA && workflowB && workflowA !== workflowB);

  const isLoading = queryA.isLoading || queryB.isLoading;
  const hasError = queryA.isError || queryB.isError;

  const visibleSteps = useMemo(() => {
    if (!traceDiff) return [];
    return changedOnly
      ? traceDiff.steps.filter((s) => s.hasChanges)
      : traceDiff.steps;
  }, [traceDiff, changedOnly]);

  const changedSteps = useMemo(
    () => visibleSteps.filter((s) => s.hasChanges),
    [visibleSteps]
  );

  const clampedChangedIdx =
    changedSteps.length > 0
      ? Math.min(Math.max(activeChangedIdx, 0), changedSteps.length - 1)
      : 0;
  const activeChangedStepKey =
    changedSteps.length > 0 ? (changedSteps[clampedChangedIdx]?.key ?? null) : null;

  const toggleExpanded = (key: string) => {
    setExpandedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
    const changedIdx = changedSteps.findIndex((s) => s.key === key);
    if (changedIdx >= 0) {
      setActiveChangedIdx(changedIdx);
    }
  };

  const expandAll = () => {
    setExpandedKeys(new Set(visibleSteps.map((s) => s.key)));
  };

  const collapseAll = () => {
    setExpandedKeys(new Set());
  };

  const jumpToChangedStep = (delta: -1 | 1) => {
    if (changedSteps.length === 0) return;
    const nextIdx =
      (clampedChangedIdx + delta + changedSteps.length) % changedSteps.length;
    setActiveChangedIdx(nextIdx);
    const target = changedSteps[nextIdx]!;
    setExpandedKeys((prev) => {
      if (prev.has(target.key)) return prev;
      const next = new Set(prev);
      next.add(target.key);
      return next;
    });
    stepRefs.current.get(target.key)?.scrollIntoView?.({
      block: "nearest",
      behavior: "smooth",
    });
  };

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
            <RunLink to={`/runs/${encodeURIComponent(runA)}`}>{subtitleA}</RunLink>{" "}
            <span className="text-el-muted">vs</span>{" "}
            <RunLink to={`/runs/${encodeURIComponent(runB)}`}>{subtitleB}</RunLink>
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

      {/* Workflow mismatch warning */}
      {hasWorkflowMismatch ? (
        <div
          role="status"
          data-testid="workflow-mismatch-warning"
          className="flex items-center gap-2 border-b border-el-divider bg-el-warning-soft px-4 py-1.5 font-mono text-xs text-el-warning"
        >
          <TriangleAlert aria-hidden="true" className="size-3.5 flex-none" />
          <span className="truncate">
            Workflows differ:{" "}
            <strong className="font-semibold text-el-ink">{workflowA}</strong> vs{" "}
            <strong className="font-semibold text-el-ink">{workflowB}</strong>
          </span>
        </div>
      ) : null}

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

          {/* Step-Navigation Toolbar */}
          {visibleSteps.length > 0 ? (
            <div
              data-testid="trace-diff-toolbar"
              className="flex flex-wrap items-center justify-between gap-2 border-b border-el-divider bg-el-canvas px-4 py-2"
            >
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={expandAll}
                  className="h-7 px-2 font-mono text-micro text-el-secondary hover:text-el-ink"
                >
                  Expand all
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={collapseAll}
                  className="h-7 px-2 font-mono text-micro text-el-secondary hover:text-el-ink"
                >
                  Collapse all
                </Button>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                <div
                  role="group"
                  aria-label="Diff layout"
                  data-testid="trace-diff-layout-toggle"
                  className="inline-flex items-center rounded-md border border-el-control-border bg-el-subtle p-0.5 text-micro"
                >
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

                <div className="flex items-center gap-2">
                  <span
                    data-testid="trace-diff-changed-counter"
                    className="font-mono text-micro tabular-nums text-el-muted"
                  >
                    {changedSteps.length > 0
                      ? `${clampedChangedIdx + 1} of ${changedSteps.length} changed`
                      : "0 changed"}
                  </span>
                  <div className="flex items-center gap-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={changedSteps.length === 0}
                      onClick={() => jumpToChangedStep(-1)}
                      className="h-7 px-2 font-mono text-micro"
                    >
                      <ArrowUp aria-hidden="true" className="size-3" />
                      <span>Prev diff</span>
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={changedSteps.length === 0}
                      onClick={() => jumpToChangedStep(1)}
                      className="h-7 px-2 font-mono text-micro"
                    >
                      <span>Next diff</span>
                      <ArrowDown aria-hidden="true" className="size-3" />
                    </Button>
                  </div>
                </div>
              </div>
            </div>
          ) : null}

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
                const isActiveChangedStep = activeChangedStepKey === step.key;
                const badge = presenceBadge(step);
                const durA = formatDurationMs(step.stepA?.duration_ms);
                const durB = formatDurationMs(step.stepB?.duration_ms);
                const durDelta = formatDurationDelta(step.durationDeltaMs);
                const tokDelta = formatTokensDelta(step.tokensDelta);
                const rowStatusA = step.stepA ? statusMeta(step.stepA.status) : null;
                const rowStatusB = step.stepB ? statusMeta(step.stepB.status) : null;

                return (
                  <div
                    key={step.key}
                    ref={(el) => {
                      if (el) stepRefs.current.set(step.key, el);
                      else stepRefs.current.delete(step.key);
                    }}
                    data-testid={`trace-diff-step-${step.key}`}
                    data-active-diff={isActiveChangedStep ? "true" : undefined}
                    className={`overflow-hidden rounded-lg border bg-el-surface transition-colors ${
                      isActiveChangedStep
                        ? "border-el-select border-l-4 border-l-el-select"
                        : "border-el-divider"
                    }`}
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
                          <ChevronDown
                            aria-hidden="true"
                            className={`size-4 flex-none ${
                              isActiveChangedStep ? "text-el-select" : "text-el-ink"
                            }`}
                          />
                        ) : (
                          <ChevronRight
                            aria-hidden="true"
                            className={`size-4 flex-none ${
                              isActiveChangedStep ? "text-el-select" : "text-el-muted"
                            }`}
                          />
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
                          <span className="font-mono text-micro font-medium">
                            <span
                              className={
                                rowStatusA
                                  ? STATUS_TONE_TEXT[rowStatusA.tone]
                                  : "text-el-muted"
                              }
                            >
                              {rowStatusA?.label ?? "—"}
                            </span>
                            <span className="mx-1 text-el-muted">→</span>
                            <span
                              className={
                                rowStatusB
                                  ? STATUS_TONE_TEXT[rowStatusB.tone]
                                  : "text-el-muted"
                              }
                            >
                              {rowStatusB?.label ?? "—"}
                            </span>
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
                          <span
                            className={`hidden sm:inline ${deltaToneClass(step.tokensDelta)}`}
                          >
                            ({tokDelta} tok)
                          </span>
                        ) : null}
                      </div>
                    </button>

                    {isExpanded ? (
                      <StepDiffBody key={pairKey} step={step} diffLayout={diffLayout} />
                    ) : null}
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
