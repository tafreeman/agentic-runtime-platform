import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Loader2,
  Pin,
  PinOff,
  Play,
  SkipForward,
  Trash2,
} from "lucide-react";
import {
  getRunDetail,
  listRuns,
  replayWorkflowStep,
  streamRunEvents,
} from "../../api/client";
import type {
  RunSummary,
  StepReplayStreamEvent,
  StepStatus,
  StepTestResult,
} from "../../api/types";
import type { RawDocument, RawStep } from "../../components/editor/documentModel";
import { Button } from "../../components/ui/button";
import { PANEL_CLASS } from "./styles";
import {
  buildSeedPayload,
  computeLineDiff,
  extractBaselineStepOutput,
  extractStepInputReferences,
  findMissingReferences,
  formatJsonForDiff,
  parseSeedJson,
} from "./stepTestUtils";

type SeedMode = "from_run" | "manual_json";
type OutputViewMode = "diff" | "raw_json";

interface StreamLogItem {
  id: string;
  label: string;
  tone: "info" | "success" | "warning" | "error";
  elapsedSec?: number;
}

export interface StepTestDrawerProps {
  workflowName: string;
  draftDocument: RawDocument | null;
  draftSource: string;
  mode: "visual" | "yaml";
  selectedStep: RawStep | null;
  apiDown: boolean;
  pinnedOutputs: Record<string, Record<string, unknown>>;
  lastStepTestResults: Record<string, StepTestResult>;
  onPinOutput: (stepName: string, outputs: Record<string, unknown>) => void;
  onUnpinOutput: (stepName: string) => void;
  onClearAllPins: () => void;
  onRecordResult: (stepName: string, result: StepTestResult) => void;
}

function formatRunOptionLabel(run: RunSummary): string {
  const id = run.run_id ?? run.filename;
  const status = run.status ? ` · ${run.status}` : "";
  if (!run.start_time) return `Run ${id}${status}`;
  const diffMs = Date.now() - new Date(run.start_time).getTime();
  if (Number.isNaN(diffMs) || diffMs < 0) return `Run ${id}${status}`;
  const mins = Math.floor(diffMs / 60_000);
  const age =
    mins < 1
      ? "just now"
      : mins < 60
        ? `${mins}m ago`
        : mins < 1440
          ? `${Math.floor(mins / 60)}h ago`
          : `${Math.floor(mins / 1440)}d ago`;
  return `Run ${id} (${age})${status}`;
}

function formatSeconds(ms: number | undefined): string {
  if (ms == null || Number.isNaN(ms)) return "0.00s";
  return `${(ms / 1000).toFixed(2)}s`;
}

export default function StepTestDrawer({
  workflowName,
  draftDocument,
  draftSource,
  mode,
  selectedStep,
  apiDown,
  pinnedOutputs,
  lastStepTestResults,
  onPinOutput,
  onUnpinOutput,
  onClearAllPins,
  onRecordResult,
}: Readonly<StepTestDrawerProps>) {
  const stepName =
    typeof selectedStep?.name === "string" ? selectedStep.name : null;

  const [isCollapsed, setIsCollapsed] = useState(false);
  const [seedMode, setSeedMode] = useState<SeedMode>("from_run");
  const [outputView, setOutputView] = useState<OutputViewMode>("diff");
  const [selectedRunFilename, setSelectedRunFilename] = useState<string>("");
  const [evaluateWhen, setEvaluateWhen] = useState<boolean>(true);
  const [seedJsonText, setSeedJsonText] = useState<string>("{}");
  const [hasManualEdit, setHasManualEdit] = useState<boolean>(false);

  const [isRunning, setIsRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const [streamLog, setStreamLog] = useState<StreamLogItem[]>([]);
  const [liveStatus, setLiveStatus] = useState<StepStatus | null>(null);
  const [liveModel, setLiveModel] = useState<string | null>(null);
  const [liveDurationMs, setLiveDurationMs] = useState<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const runsQuery = useQuery({
    queryKey: ["step-test-runs", workflowName],
    queryFn: () => listRuns(workflowName, 20),
    enabled: Boolean(workflowName) && !apiDown,
    staleTime: 15_000,
  });

  const recentRuns = runsQuery.data ?? [];

  // Default to the most recent run when available and in "from_run" mode.
  useEffect(() => {
    const firstRun = recentRuns[0];
    if (seedMode === "from_run" && !selectedRunFilename && firstRun) {
      setSelectedRunFilename(firstRun.filename);
    }
  }, [recentRuns, seedMode, selectedRunFilename]);

  const selectedRunSummary = useMemo(
    () => recentRuns.find((r) => r.filename === selectedRunFilename) ?? null,
    [recentRuns, selectedRunFilename]
  );

  const runDetailQuery = useQuery({
    queryKey: ["step-test-run-detail", selectedRunFilename],
    queryFn: () => getRunDetail(selectedRunFilename),
    enabled: Boolean(selectedRunFilename) && !apiDown,
    staleTime: 60_000,
  });

  const referencedSteps = useMemo(() => {
    const refs = extractStepInputReferences(selectedStep);
    return Array.from(new Set(refs.stepOutputs.map((r) => r.stepName)));
  }, [selectedStep]);

  const autoSeedPayload = useMemo(() => {
    if (!stepName) return { workflow_inputs: {}, steps: {} };
    return buildSeedPayload({
      runDetail: seedMode === "from_run" ? runDetailQuery.data : null,
      pinnedOutputs,
      selectedStepName: stepName,
      referencedSteps,
    });
  }, [stepName, seedMode, runDetailQuery.data, pinnedOutputs, referencedSteps]);

  // Reset manual edit flag when switching selected step or source run.
  useEffect(() => {
    setHasManualEdit(false);
    setRunError(null);
  }, [stepName, selectedRunFilename, seedMode]);

  // Keep textarea synchronized with hydrated seed when not manually edited.
  useEffect(() => {
    if (hasManualEdit) return;
    const displayObj =
      Object.keys(autoSeedPayload.workflow_inputs).length > 0
        ? autoSeedPayload
        : autoSeedPayload.steps;
    setSeedJsonText(JSON.stringify(displayObj, null, 2));
  }, [autoSeedPayload, hasManualEdit]);

  // Cleanup SSE stream on unmount
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const parsedSeed = useMemo(() => parseSeedJson(seedJsonText), [seedJsonText]);

  const missingKeys = useMemo(
    () =>
      findMissingReferences(
        selectedStep,
        parsedSeed.ok ? parsedSeed.payload : null
      ),
    [selectedStep, parsedSeed]
  );

  const baselineOutput = useMemo(
    () => extractBaselineStepOutput(runDetailQuery.data, stepName),
    [runDetailQuery.data, stepName]
  );

  const currentResult: StepTestResult | null = stepName
    ? (lastStepTestResults[stepName] ?? null)
    : null;

  const isCurrentStepPinned = Boolean(stepName && stepName in pinnedOutputs);
  const pinnedNames = Object.keys(pinnedOutputs);
  const upstreamPinnedNames = pinnedNames.filter((n) => n !== stepName);

  const diffLines = useMemo(() => {
    if (!currentResult || !baselineOutput) return [];
    return computeLineDiff(
      formatJsonForDiff(baselineOutput),
      formatJsonForDiff(currentResult.outputs)
    );
  }, [baselineOutput, currentResult]);

  const handleRunStep = async () => {
    if (!stepName || !parsedSeed.ok || isRunning) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    const startedAt = performance.now();
    setIsRunning(true);
    setRunError(null);
    setLiveStatus("running");
    setLiveModel(null);
    setLiveDurationMs(null);

    const initialLogs: StreamLogItem[] = [];
    if (seedMode === "from_run" && selectedRunSummary) {
      initialLogs.push({
        id: "hydrate-run",
        label: `Hydrated from run ${selectedRunSummary.run_id ?? selectedRunSummary.filename}`,
        tone: "success",
        elapsedSec: 0.01,
      });
    }
    if (upstreamPinnedNames.length > 0) {
      initialLogs.push({
        id: "hydrate-pins",
        label: `Applied pinned outputs (${upstreamPinnedNames.join(", ")})`,
        tone: "success",
        elapsedSec: 0.02,
      });
    }
    setStreamLog(initialLogs);

    try {
      const response = await replayWorkflowStep(workflowName, stepName, {
        document: mode === "visual" ? draftDocument : null,
        yaml_text: mode === "yaml" ? draftSource : null,
        source_run_id:
          seedMode === "from_run" && selectedRunSummary
            ? (selectedRunSummary.run_id ?? selectedRunSummary.filename)
            : null,
        workflow_inputs: parsedSeed.payload.workflow_inputs,
        pinned_steps: pinnedOutputs,
        step_output_overrides: parsedSeed.payload.steps,
        evaluate_when: evaluateWhen,
      });

      const handleEvent = (ev: StepReplayStreamEvent) => {
        const elapsedSec = Math.max(0, (performance.now() - startedAt) / 1000);
        if (ev.type === "keepalive") return;

        if (ev.type === "step_start") {
          setLiveStatus("running");
          const inputKeys = ev.input ? Object.keys(ev.input) : [];
          setStreamLog((prev) => [
            ...prev,
            {
              id: `start-${prev.length}`,
              label:
                inputKeys.length > 0
                  ? `Started ${stepName} (${inputKeys.join(", ")})`
                  : `Started ${stepName}`,
              tone: "info",
              elapsedSec,
            },
          ]);
          return;
        }

        if (ev.type === "step_end") {
          const status = (ev.status ?? "success") as StepStatus;
          setLiveStatus(status);
          if (ev.model_used) setLiveModel(ev.model_used);
          if (typeof ev.duration_ms === "number") {
            setLiveDurationMs(ev.duration_ms);
          }

          const entries: StreamLogItem[] = [];
          if (status === "skipped") {
            entries.push({
              id: `skip-${Date.now()}`,
              label: `Skipped ${stepName} (when condition evaluated to false)`,
              tone: "warning",
              elapsedSec,
            });
          } else if (status === "failed") {
            entries.push({
              id: `fail-${Date.now()}`,
              label: ev.error ? `Failed: ${ev.error}` : `${stepName} failed`,
              tone: "error",
              elapsedSec,
            });
          } else {
            const label = ev.model_used
              ? `Invoked ${ev.model_used} (${formatSeconds(ev.duration_ms)})`
              : `Completed ${stepName} (${formatSeconds(ev.duration_ms)})`;
            entries.push({
              id: `end-${Date.now()}`,
              label,
              tone: "success",
              elapsedSec,
            });
          }

          if (ev.contract_diagnostics && ev.contract_diagnostics.length > 0) {
            entries.push({
              id: `contract-fail-${Date.now()}`,
              label: `Output contract failed (${ev.contract_diagnostics.length} issue${ev.contract_diagnostics.length === 1 ? "" : "s"})`,
              tone: "error",
              elapsedSec,
            });
          } else if (status === "success") {
            entries.push({
              id: `contract-ok-${Date.now()}`,
              label: "Output contract passed",
              tone: "success",
              elapsedSec,
            });
          }

          setStreamLog((prev) => [...prev, ...entries]);
          return;
        }

        if (ev.type === "workflow_end") {
          const finalResult: StepTestResult = ev.step_result ?? {
            step_name: stepName,
            status: (ev.status ?? "success") as StepStatus,
            outputs: (ev.outputs ?? {}) as Record<string, unknown>,
            resolved_inputs: {},
            contract_diagnostics: [],
            duration_ms:
              typeof ev.elapsed_seconds === "number"
                ? ev.elapsed_seconds * 1000
                : performance.now() - startedAt,
            error: ev.errors?.[0] ?? null,
          };
          setLiveStatus(finalResult.status);
          if (finalResult.model_used) setLiveModel(finalResult.model_used);
          setLiveDurationMs(finalResult.duration_ms);
          onRecordResult(stepName, finalResult);
          return;
        }

        if (ev.type === "error") {
          setLiveStatus("failed");
          setRunError(ev.error ?? "Step replay failed");
          setStreamLog((prev) => [
            ...prev,
            {
              id: `err-${prev.length}`,
              label: ev.error ?? "Step replay error",
              tone: "error",
              elapsedSec,
            },
          ]);
        }
      };

      await streamRunEvents(response.run_id, handleEvent, controller.signal);
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        const message =
          err instanceof Error ? err.message : "Failed to replay step";
        setRunError(message);
        setLiveStatus("failed");
        setStreamLog((prev) => [
          ...prev,
          {
            id: `catch-${prev.length}`,
            label: message,
            tone: "error",
            elapsedSec: (performance.now() - startedAt) / 1000,
          },
        ]);
      }
    } finally {
      setIsRunning(false);
    }
  };

  const handlePinCurrentOutput = () => {
    if (!stepName || !currentResult) return;
    if (isCurrentStepPinned) {
      onUnpinOutput(stepName);
    } else {
      onPinOutput(stepName, currentResult.outputs);
    }
  };

  const displayDurationMs =
    liveDurationMs ?? currentResult?.duration_ms ?? null;
  const displayModel = liveModel ?? currentResult?.model_used ?? null;
  const displayStatus = liveStatus ?? currentResult?.status ?? null;

  return (
    <section
      data-testid="step-test-drawer"
      aria-label="Step Test Drawer"
      className={`col-span-full flex flex-col overflow-hidden ${PANEL_CLASS}`}
    >
      {/* Drawer Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-el-divider px-4 py-2.5">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setIsCollapsed((c) => !c)}
            aria-expanded={!isCollapsed}
            aria-label={isCollapsed ? "Expand step test drawer" : "Collapse step test drawer"}
            className="rounded p-1 text-el-muted transition-colors hover:bg-el-hover hover:text-el-ink focus-ring"
          >
            {isCollapsed ? (
              <ChevronUp aria-hidden="true" className="size-4" />
            ) : (
              <ChevronDown aria-hidden="true" className="size-4" />
            )}
          </button>
          <span className="font-display text-sm font-semibold text-el-ink">
            Step Test Drawer
          </span>
          {stepName && (
            <>
              <span className="text-el-muted">·</span>
              <span className="font-mono text-xs font-medium text-el-info">
                {stepName}
              </span>
            </>
          )}
          {pinnedNames.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-md bg-el-info-soft px-2 py-0.5 font-mono text-[11px] font-medium text-el-info">
              <Pin aria-hidden="true" className="size-3" />
              {pinnedNames.length} pinned
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          {pinnedNames.length > 0 && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={onClearAllPins}
              className="h-8 text-xs text-el-muted hover:text-el-ink"
            >
              <Trash2 aria-hidden="true" className="size-3.5" />
              Clear all pins
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            onClick={() => void handleRunStep()}
            disabled={!stepName || apiDown || isRunning || !parsedSeed.ok}
            aria-busy={isRunning}
            className="h-8"
          >
            {isRunning ? (
              <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />
            ) : (
              <Play aria-hidden="true" className="size-3.5" />
            )}
            {isRunning ? "Running…" : "Run step"}
          </Button>
        </div>
      </div>

      {/* 3-Pane Drawer Body */}
      {!isCollapsed && (
        <div
          data-testid="step-test-drawer-body"
          className="grid min-h-[290px] grid-cols-1 divide-y divide-el-divider lg:grid-cols-3 lg:divide-x lg:divide-y-0"
        >
          {/* Left Pane: Seed source */}
          <div className="flex min-h-0 flex-col gap-2.5 p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-el-muted">
                Seed source
              </span>
              <div
                role="group"
                aria-label="Seed source mode"
                className="inline-flex rounded-md border border-el-divider bg-el-canvas p-0.5"
              >
                <button
                  type="button"
                  onClick={() => setSeedMode("from_run")}
                  aria-pressed={seedMode === "from_run"}
                  className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                    seedMode === "from_run"
                      ? "bg-el-surface text-el-ink shadow-xs"
                      : "text-el-muted hover:text-el-ink"
                  }`}
                >
                  From run
                </button>
                <button
                  type="button"
                  onClick={() => setSeedMode("manual_json")}
                  aria-pressed={seedMode === "manual_json"}
                  className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                    seedMode === "manual_json"
                      ? "bg-el-surface text-el-ink shadow-xs"
                      : "text-el-muted hover:text-el-ink"
                  }`}
                >
                  Manual JSON
                </button>
              </div>
            </div>

            {seedMode === "from_run" && (
              <select
                aria-label="Select baseline run"
                value={selectedRunFilename}
                onChange={(e) => setSelectedRunFilename(e.target.value)}
                disabled={runsQuery.isLoading || recentRuns.length === 0}
                className="w-full rounded-md border border-el-control-border bg-el-canvas px-2.5 py-1.5 font-mono text-xs text-el-ink focus-ring"
              >
                {recentRuns.length === 0 ? (
                  <option value="">No prior runs for {workflowName}</option>
                ) : (
                  recentRuns.map((run) => (
                    <option key={run.filename} value={run.filename}>
                      {formatRunOptionLabel(run)}
                    </option>
                  ))
                )}
              </select>
            )}

            {/* Pinned upstream output chips */}
            {upstreamPinnedNames.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-el-muted">Pinned:</span>
                {upstreamPinnedNames.map((pinnedName) => (
                  <span
                    key={pinnedName}
                    className="inline-flex items-center gap-1 rounded border border-el-info/40 bg-el-info-soft px-1.5 py-0.5 font-mono text-[11px] text-el-info"
                  >
                    <Pin aria-hidden="true" className="size-2.5" />
                    {pinnedName}
                    <button
                      type="button"
                      onClick={() => onUnpinOutput(pinnedName)}
                      aria-label={`Unpin ${pinnedName}`}
                      className="ml-0.5 rounded hover:text-el-ink"
                    >
                      <PinOff aria-hidden="true" className="size-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}

            {/* evaluate_when toggle */}
            <label className="flex cursor-pointer items-center gap-2 text-xs text-el-ink">
              <input
                type="checkbox"
                checked={evaluateWhen}
                onChange={(e) => setEvaluateWhen(e.target.checked)}
                className="size-3.5 rounded border-el-divider accent-el-info"
              />
              <span>
                Evaluate <code className="font-mono text-[11px]">when</code>{" "}
                condition
              </span>
            </label>

            {/* Missing reference warning */}
            {missingKeys.length > 0 && (
              <div
                role="alert"
                data-testid="seed-missing-keys-warning"
                className="flex items-start gap-2 rounded-md border border-el-warning/40 bg-el-warning-soft px-2.5 py-2 text-xs text-el-warning"
              >
                <AlertTriangle
                  aria-hidden="true"
                  className="mt-0.5 size-3.5 flex-none"
                />
                <div className="min-w-0">
                  <div className="font-medium">
                    Missing seed keys referenced by {stepName}:
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] break-all">
                    {missingKeys.join(", ")}
                  </div>
                </div>
              </div>
            )}

            {/* Editable JSON seed payload */}
            <textarea
              aria-label="Seed JSON payload"
              value={seedJsonText}
              onChange={(e) => {
                setSeedJsonText(e.target.value);
                setHasManualEdit(true);
              }}
              spellCheck={false}
              rows={8}
              className="min-h-[140px] w-full flex-1 resize-y rounded-md border border-el-control-border bg-el-canvas p-2.5 font-mono text-xs leading-relaxed text-el-ink focus-ring"
            />
            {!parsedSeed.ok && (
              <p role="alert" className="font-mono text-xs text-el-danger">
                Invalid JSON: {parsedSeed.error}
              </p>
            )}
          </div>

          {/* Center Pane: Live stream */}
          <div className="flex min-h-0 flex-col gap-2.5 p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-el-muted">
                Live stream
              </span>
              <div className="flex items-center gap-2 font-mono text-xs">
                {displayModel && (
                  <span className="truncate rounded bg-el-subtle px-1.5 py-0.5 text-[11px] text-el-ink">
                    {displayModel}
                  </span>
                )}
                {displayDurationMs != null && (
                  <span className="text-el-info">
                    {formatSeconds(displayDurationMs)} total
                  </span>
                )}
              </div>
            </div>

            {displayStatus && (
              <div className="flex items-center gap-2 text-xs">
                <span className="text-el-muted">Status:</span>
                <span
                  data-testid="step-test-status"
                  className={`inline-flex items-center rounded px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                    displayStatus === "success"
                      ? "bg-el-success-soft text-el-success"
                      : displayStatus === "failed"
                        ? "bg-el-danger-soft text-el-danger"
                        : displayStatus === "skipped"
                          ? "bg-el-warning-soft text-el-warning"
                          : "bg-el-info-soft text-el-info"
                  }`}
                >
                  {displayStatus}
                </span>
              </div>
            )}

            <div className="flex-1 space-y-2 overflow-y-auto font-mono text-xs">
              {streamLog.length === 0 ? (
                <div className="rounded-md border border-dashed border-el-divider p-3 text-el-muted">
                  {stepName
                    ? `Click Run step to execute ${stepName} with the hydrated seed payload.`
                    : "Select a step node on the graph to test it."}
                </div>
              ) : (
                streamLog.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-start gap-2 rounded-md border border-el-divider bg-el-canvas p-2"
                  >
                    {item.tone === "success" && (
                      <CheckCircle2
                        aria-hidden="true"
                        className="mt-0.5 size-3.5 flex-none text-el-info"
                      />
                    )}
                    {item.tone === "error" && (
                      <AlertCircle
                        aria-hidden="true"
                        className="mt-0.5 size-3.5 flex-none text-el-danger"
                      />
                    )}
                    {item.tone === "warning" && (
                      <SkipForward
                        aria-hidden="true"
                        className="mt-0.5 size-3.5 flex-none text-el-warning"
                      />
                    )}
                    {item.tone === "info" && (
                      <Loader2
                        aria-hidden="true"
                        className={`mt-0.5 size-3.5 flex-none text-el-info ${
                          isRunning ? "animate-spin" : ""
                        }`}
                      />
                    )}
                    <div className="flex min-w-0 flex-1 items-start justify-between gap-2">
                      <span className="break-words text-el-ink">
                        {item.label}
                      </span>
                      {item.elapsedSec != null && (
                        <span className="shrink-0 text-el-muted">
                          {item.elapsedSec.toFixed(2)}s
                        </span>
                      )}
                    </div>
                  </div>
                ))
              )}
              {runError && (
                <div
                  role="alert"
                  className="rounded-md border border-el-danger/40 bg-el-danger-soft p-2 text-el-danger"
                >
                  {runError}
                </div>
              )}
            </div>
          </div>

          {/* Right Pane: Output diff vs baseline */}
          <div className="flex min-h-0 flex-col gap-2.5 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-el-muted">
                Output diff vs baseline
              </span>
              <div className="flex items-center gap-1.5">
                {currentResult && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={handlePinCurrentOutput}
                    className={`h-7 px-2 text-xs ${
                      isCurrentStepPinned
                        ? "border-el-info bg-el-info-soft text-el-info"
                        : ""
                    }`}
                  >
                    {isCurrentStepPinned ? (
                      <>
                        <PinOff aria-hidden="true" className="size-3" />
                        Unpin
                      </>
                    ) : (
                      <>
                        <Pin aria-hidden="true" className="size-3" />
                        Pin output
                      </>
                    )}
                  </Button>
                )}
                <div
                  role="group"
                  aria-label="Output view mode"
                  className="inline-flex rounded-md border border-el-divider bg-el-canvas p-0.5"
                >
                  <button
                    type="button"
                    onClick={() => setOutputView("diff")}
                    aria-pressed={outputView === "diff"}
                    className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                      outputView === "diff"
                        ? "bg-el-surface text-el-ink shadow-xs"
                        : "text-el-muted hover:text-el-ink"
                    }`}
                  >
                    Diff
                  </button>
                  <button
                    type="button"
                    onClick={() => setOutputView("raw_json")}
                    aria-pressed={outputView === "raw_json"}
                    className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                      outputView === "raw_json"
                        ? "bg-el-surface text-el-ink shadow-xs"
                        : "text-el-muted hover:text-el-ink"
                    }`}
                  >
                    Raw JSON
                  </button>
                </div>
              </div>
            </div>

            {/* Skipped notice */}
            {currentResult?.status === "skipped" && (
              <div
                data-testid="step-test-skipped-notice"
                className="flex items-center gap-2 rounded-md border border-el-warning/40 bg-el-warning-soft px-2.5 py-2 text-xs text-el-warning"
              >
                <SkipForward aria-hidden="true" className="size-3.5 flex-none" />
                <span>
                  Step was skipped because its{" "}
                  <code className="font-mono">when</code> expression evaluated
                  to false.
                </span>
              </div>
            )}

            {/* Contract diagnostics */}
            {currentResult &&
              currentResult.contract_diagnostics.length > 0 && (
                <div
                  data-testid="step-test-contract-diagnostics"
                  className="space-y-1 rounded-md border border-el-danger/40 bg-el-danger-soft p-2.5 text-xs text-el-danger"
                >
                  <div className="font-semibold">Contract diagnostics</div>
                  <ul className="list-disc space-y-0.5 pl-4 font-mono text-[11px]">
                    {currentResult.contract_diagnostics.map((diag, idx) => (
                      <li key={idx}>
                        {diag.artifact ?? diag.field ?? "output"}:{" "}
                        {diag.message ?? diag.code ?? JSON.stringify(diag)}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

            {/* Diff or Raw JSON viewer */}
            <div className="min-h-[140px] flex-1 overflow-auto rounded-md border border-el-divider bg-el-canvas p-2.5 font-mono text-xs leading-relaxed">
              {!currentResult ? (
                <div className="text-el-muted">
                  Run the selected step to inspect output JSON, contract
                  diagnostics, and diff against the baseline run.
                </div>
              ) : outputView === "diff" && baselineOutput ? (
                <div data-testid="step-test-diff-view" className="space-y-0.5">
                  {diffLines.map((line, idx) => (
                    <div
                      key={idx}
                      className={
                        line.kind === "removed"
                          ? "rounded bg-el-danger-soft px-1.5 text-el-danger"
                          : line.kind === "added"
                            ? "rounded bg-el-info-soft px-1.5 text-el-info"
                            : "px-1.5 text-el-muted"
                      }
                    >
                      {line.kind === "removed"
                        ? `- ${line.text}`
                        : line.kind === "added"
                          ? `+ ${line.text}`
                          : `  ${line.text}`}
                    </div>
                  ))}
                </div>
              ) : (
                <div data-testid="step-test-raw-json-view">
                  {outputView === "diff" && !baselineOutput && (
                    <div className="mb-2 text-[11px] text-el-muted">
                      No baseline output for {stepName} in the selected run —
                      showing raw JSON.
                    </div>
                  )}
                  <pre className="whitespace-pre-wrap text-el-ink">
                    {formatJsonForDiff(currentResult.outputs)}
                  </pre>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
